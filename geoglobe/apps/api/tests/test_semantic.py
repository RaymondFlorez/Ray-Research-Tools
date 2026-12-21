"""Semantic retrieval quality: does the configured model find documents by meaning?

Each question paraphrases one seed document while avoiding its key terms, which is
exactly where keyword (hashing) matching breaks down. Runs when the `semantic` extra is
installed and the model can be loaded (CI installs it; offline sandboxes skip).
"""

import pytest

from geoglobe_api.rag import build_seeded_service
from geoglobe_api.rag.embed import HashingEmbedder

PARAPHRASES = {
    "Where is the seabed widening as two plates drift away from each other?": "mid-atlantic-ridge",
    "Which mountain range is being pushed up by a subcontinent crashing into Asia?": "himalaya-collision",
    "Strike-slip fault that threatens Silicon Valley and LA": "san-andreas",
    "How does the capital of Japan prepare its buildings for tremors?": "tokyo-seismicity",
    "Horseshoe of volcanoes encircling the largest ocean": "ring-of-fire",
}


def _top1_hits(embedder) -> int:
    svc = build_seeded_service(embedder)
    return sum(svc.search(q, k=1)[0].doc_id == doc for q, doc in PARAPHRASES.items())


@pytest.fixture(scope="module")
def semantic():
    fastembed = pytest.importorskip("fastembed", reason="semantic extra not installed")
    del fastembed
    from geoglobe_api.rag.embed import FastEmbedEmbedder

    try:
        return FastEmbedEmbedder()
    except Exception as exc:  # model download blocked, no network, ...
        pytest.skip(f"embedding model unavailable: {exc}")


def test_semantic_model_finds_paraphrased_questions(semantic):
    assert semantic.dim == 384
    semantic_hits = _top1_hits(semantic)
    keyword_hits = _top1_hits(HashingEmbedder())
    print(f"top-1 on paraphrases: semantic {semantic_hits}/5, keyword {keyword_hits}/5")
    assert semantic_hits == 5
    assert keyword_hits < semantic_hits  # the reason this embedder exists
