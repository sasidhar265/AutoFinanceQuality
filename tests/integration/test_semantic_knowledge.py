import os

import pytest

from app.core.config import Settings
from app.services import semantic_knowledge as semantic
from app.services.knowledge_agents import (
    KnowledgeDefinition,
    ReviewAction,
    RevisionAction,
    duplicate_candidates,
    published_context,
    published_fingerprint,
    store,
)


def config(directory):
    return Settings(
        _env_file=None,
        runtime_config_path=None,
        user_secrets_enabled=False,
        agent_profile="finance",
        knowledge_directory=directory,
        knowledge_semantic_enabled=True,
    )


def entry(text):
    return KnowledgeDefinition(
        name="Pricing reference",
        purpose="Review pricing assumptions",
        domain="Finance",
        profile="finance",
        stages=["test_cases"],
        source_reference="Guide",
        instructions="Review the supplied material only.",
        knowledge=text,
    )


def publish(repository, text):
    identifier = repository.draft(entry(text), "author")["id"]
    repository.review(
        identifier,
        ReviewAction(revision=1, note="Verified against source.", approve_reference_use=True),
        "reviewer",
    )
    repository.publish(identifier, 1, "publisher")
    return identifier


def test_semantic_mode_requires_file_storage_and_changes_cache_identity(tmp_path):
    with pytest.raises(ValueError, match="KNOWLEDGE_DIRECTORY"):
        config(None)
    settings = config(tmp_path)
    plain = settings.model_copy(update={"knowledge_semantic_enabled": False})
    assert published_fingerprint(settings) != published_fingerprint(plain)


def test_incremental_index_and_corrupt_cache_recovery(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    calls = []

    class Model:
        def encode(self, texts, **kwargs):
            calls.append(texts)
            result = np.zeros((len(texts), 384), dtype=np.float32)
            result[:, 0] = 1
            return result

    monkeypatch.setattr(semantic, "encoder", Model)
    monkeypatch.setattr(semantic, "chunks", lambda model, text: [text])
    docs = [{"source_id": "a", "knowledge": "first"}, {"source_id": "b", "knowledge": "second"}]

    def search():
        return semantic.similarities(tmp_path, "test", "stories", docs, "query")

    search()
    search()
    docs[1]["knowledge"] = "changed"
    search()
    assert calls == [["first", "second"], ["query"], ["query"], ["changed"], ["query"]]
    docs.pop()
    assert search() == {"a": 1.0}
    index = next((tmp_path / "indexes").glob("*.npz"))
    assert len(semantic._read(index)) == 1
    index.write_bytes(b"corrupt")
    search()
    assert calls[-2] == ["first"]


@pytest.mark.skipif(os.environ.get("RUN_LOCAL_MINILM") != "1", reason="Requires cached MiniLM")
def test_offline_semantic_retrieval_and_review(tmp_path):
    settings = config(tmp_path)
    repository = store(settings)
    text = "How much does the car cost?"
    identifier = publish(repository, text)
    publish(repository, "Keyboard navigation accessibility standards.")
    # Neither the query nor the draft is persisted in the embedding index.
    draft = repository.draft(entry("How expensive is this automobile?"), "editor")
    matches = duplicate_candidates(draft["id"], RevisionAction(revision=1), settings)
    assert len(matches) == 1 and identifier in matches[0]["source_id"]
    assert matches[0]["similarity"] >= 0.85
    query = "Automobile valuation"
    context = published_context(settings, "test_cases", query)
    assert text in context and "Keyboard" not in context and "expensive" not in context
    assert not published_context(settings, "stories", query)
    assert not published_context(
        settings.model_copy(update={"agent_profile": "other"}), "test_cases", query
    )
    repository.withdraw(identifier, 1, "publisher")
    assert not published_context(settings, "test_cases", query)


def test_disabled_model_access_fails_explicitly(tmp_path, monkeypatch):
    from app.services.knowledge_agents import KnowledgeAgentError

    settings = config(tmp_path)
    publish(store(settings), "A published reference for the quote process.")

    def missing(*args, **kwargs):
        raise OSError("model is not cached")

    monkeypatch.setattr("app.services.knowledge_agents.similarities", missing)
    with pytest.raises(KnowledgeAgentError, match="Semantic retrieval unavailable"):
        published_context(settings, "test_cases", "quote")


def test_passages_cover_end_of_long_entries():
    class Tokenizer:
        def encode(self, text, **kwargs):
            return text.split()

        def decode(self, ids):
            return " ".join(ids)

    class Model:
        tokenizer = Tokenizer()

    parts = semantic.chunks(Model(), " ".join(map(str, range(500))))
    assert len(parts) == 3
    assert parts[0].split()[-32:] == parts[1].split()[:32]
    assert parts[-1].endswith("499")
