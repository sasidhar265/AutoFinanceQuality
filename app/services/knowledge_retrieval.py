"""Exact and BM25 retrieval over a small, already approved and scoped corpus."""

import hashlib
import math
import re
from collections import Counter
from typing import Any


def digest(text: str) -> str:
    return hashlib.sha256(text.strip().encode()).hexdigest()


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def retrieve(
    documents: list[dict[str, Any]],
    query: str,
    limit: int = 5,
    *,
    semantic: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Prefer literal matches, then score unique query terms with BM25."""
    if not documents or not query.strip() or limit < 1:
        return []
    fields = ("name", "source_reference", "knowledge")
    query_hash = digest(query)
    terms = sorted(set(tokens(query)))
    corpus = [
        Counter(tokens(" ".join(doc[key] for key in (*fields, "purpose", "domain"))))
        for doc in documents
    ]
    frequencies = Counter(term for counts in corpus for term in counts)
    size = len(corpus)
    average = sum(counts.total() for counts in corpus) / size or 1
    ranked = []
    for doc, counts in zip(documents, corpus, strict=True):
        exact = any(digest(doc[key]) == query_hash for key in fields)
        k1, b = 1.2, 0.75
        norm = k1 * (1 - b + b * counts.total() / average)
        score = sum(
            math.log1p((size - frequencies[t] + 0.5) / (frequencies[t] + 0.5))
            * counts[t]
            * (k1 + 1)
            / (counts[t] + norm)
            for t in terms
            if t in counts
        )
        if exact or score:
            ranked.append((not exact, -score, doc["source_id"], doc))
    ranked.sort(key=lambda item: item[:3])
    if semantic is None:
        return [item[3] for item in ranked[:limit]]

    # Fuse ranks instead of comparing BM25 scores directly with cosine values.
    exact_ids = {item[2] for item in ranked if not item[0]}
    lexical = [item[2] for item in ranked]
    dense = sorted(
        (doc["source_id"] for doc in documents if semantic.get(doc["source_id"], 0) >= 0.45),
        key=lambda key: (-semantic[key], key),
    )
    fused: dict[str, float] = {}
    for channel in (lexical, dense):
        for rank, key in enumerate(channel, 1):
            fused[key] = fused.get(key, 0.0) + 1 / (60 + rank)
    by_id = {doc["source_id"]: doc for doc in documents}
    ordered = sorted(fused, key=lambda key: (key not in exact_ids, -fused[key], key))
    return [by_id[key] for key in ordered[:limit]]
