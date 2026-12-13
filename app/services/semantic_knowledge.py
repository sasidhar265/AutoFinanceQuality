"""Offline sentence embeddings. The index contains only hashes and derived vectors."""

import os
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from typing import Any
from zipfile import BadZipFile

from filelock import FileLock

from app.services.knowledge_retrieval import digest

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "c9745ed1d9f207416be6d2e6f8de32d1f16199bf"
VERSION = f"hybrid-v1-{REVISION}"
_LOCK = RLock()


@lru_cache(maxsize=1)
def encoder() -> Any:
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(
        MODEL,
        revision=REVISION,
        device="cpu",
        local_files_only=True,
        trust_remote_code=False,
        model_kwargs={"use_safetensors": True},
    )


def chunks(model: Any, text: str) -> list[str]:
    """Keep overlapping passages within MiniLM's context window."""
    tokenizer = model.tokenizer
    ids = tokenizer.encode(text, add_special_tokens=False, verbose=False)
    if len(ids) <= 240:
        return [text]
    parts = []
    for start in range(0, len(ids), 208):
        parts.append(tokenizer.decode(ids[start : start + 240]))
        if start + 240 >= len(ids):
            break
    return parts


def _read(path: Path) -> dict[str, Any]:
    import numpy as np

    try:
        with np.load(path, allow_pickle=False) as archive:
            keys, values = archive["keys"], archive["vectors"]
            if (
                keys.ndim != 1
                or values.shape != (len(keys), 384)
                or not np.isfinite(values).all()
                or not np.allclose(np.linalg.norm(values, axis=1), 1, atol=1e-4)
            ):
                return {}
            return dict(zip(keys.tolist(), values, strict=True))
    except (OSError, ValueError, KeyError, BadZipFile, EOFError, TypeError):
        return {}


def _index(path: Path, passages: dict[str, str], model: Any) -> dict[str, Any]:
    import numpy as np

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with FileLock(str(path) + ".lock", timeout=60):
        cached = _read(path)
        if cached.keys() == passages.keys():
            return cached
        missing = [key for key in passages if key not in cached]
        if missing:
            vectors = model.encode(
                [passages[key] for key in missing],
                normalize_embeddings=True,
                show_progress_bar=False,
            )
            cached.update(zip(missing, vectors, strict=True))
        current = {key: cached[key] for key in passages}
        temp = NamedTemporaryFile(dir=path.parent, delete=False)
        try:
            with temp:
                np.savez(temp, keys=list(current), vectors=list(current.values()))
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)
        return current


def similarities(
    directory: Path,
    profile: str,
    stage: str,
    documents: list[dict[str, Any]],
    query: str,
    *,
    duplicates: bool = False,
) -> dict[str, float]:
    """Score only the supplied active publications. Never store query or draft vectors."""
    if not documents or not query.strip():
        return {}
    with _LOCK:
        import numpy as np

        model = encoder()
        passages: dict[str, str] = {}
        groups = {}
        for doc in documents:
            parts = chunks(model, doc["knowledge"])
            keys = [digest(part) for part in parts]
            passages.update(zip(keys, parts, strict=True))
            groups[doc["source_id"]] = keys
        path = directory / "indexes" / (digest(f"{VERSION}:{profile}:{stage}") + ".npz")
        index = _index(path, passages, model)
        queries = model.encode(
            chunks(model, query), normalize_embeddings=True, show_progress_bar=False
        )
        scores = {}
        for identifier, keys in groups.items():
            matrix = queries @ np.stack([index[key] for key in keys]).T
            if duplicates:
                # A shared paragraph alone should not flag a whole document as a duplicate.
                score = min(matrix.max(axis=0).mean(), matrix.max(axis=1).mean())
            else:
                score = matrix.max()
            scores[identifier] = float(score)
        return scores
