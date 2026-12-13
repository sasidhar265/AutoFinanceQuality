from app.services.knowledge_retrieval import retrieve


def document(identifier, knowledge):
    return {
        "source_id": identifier,
        "name": identifier,
        "knowledge": knowledge,
        "domain": "Finance",
        "source_reference": "Reference " + identifier,
        "purpose": "Review coverage",
    }


def test_exact_precedence_bm25_and_stable_ties():
    docs = [
        document("Z", "deposit"),
        document("B", "deposit deposit deposit"),
        document("A", "deposit deposit deposit"),
        document("N", "unrelated"),
    ]
    assert [d["name"] for d in retrieve(docs, "deposit")] == ["Z", "A", "B"]
    assert retrieve(docs, "DEPOSIT!", limit=1) == [docs[2]]
    assert retrieve(docs, "unseen") == []
    assert retrieve(docs, "") == []
    assert retrieve(docs, "Reference N")[0] == docs[-1]


def test_rare_terms_and_result_limit():
    docs = [document(str(i), "quote") for i in range(8)]
    docs.append(document("other", "arrears"))
    matches = retrieve(docs, "quote arrears")
    assert len(matches) == 5
    assert matches[0] == docs[-1]


def test_rank_fusion_prioritises_exact_then_agreement_and_filters_weak_matches():
    docs = [
        document("A", "lease"),
        document("B", "lease arrears"),
        document("C", "rent"),
        document("D", "keyboard"),
    ]
    semantic = {"C": 0.9, "B": 0.8, "D": 0.1, "withdrawn": 1.0}
    assert [d["name"] for d in retrieve(docs, "lease", semantic=semantic)] == ["A", "B", "C"]
    assert retrieve(docs, "unseen", semantic={"A": 0.44}) == []
