"""Semantic search: vectors stay inside the scope, fusion works, and (with the real model) paraphrases are found."""

import random
from datetime import timedelta
from pathlib import Path

import pytest

from memoryd.embed import FastEmbedder, HashEmbedder
from memoryd.index import MemoryIndex
from memoryd.retrieval import IndexRetriever
from memoryd.scope import compile_scope

from .conftest import NOW
from .test_scope import random_exclusions, random_grant, random_moment

MODEL_CACHE = Path("~/.cache/memorylayer/models").expanduser()
real_model = pytest.mark.skipif(not any(MODEL_CACHE.glob("**/*.onnx")), reason="embedding model not downloaded")


def test_vector_search_never_leaves_the_scope(tmp_path):
    rng = random.Random(7)
    idx = MemoryIndex(tmp_path / "m.sqlite")
    moments = [random_moment(rng, i) for i in range(300)]
    idx.add(moments)
    emb = HashEmbedder()
    assert idx.embed_pending(emb) == idx.db.conn().execute("SELECT count(*) FROM chunks").fetchone()[0]
    for _ in range(100):
        g, ex = random_grant(rng), random_exclusions(rng)
        scope = compile_scope(g, NOW - timedelta(hours=g.max_lookback_hours), NOW, ex)
        allowed = idx.scope_ids(scope)
        hits = idx.vector_search(scope, emb.embed_query(rng.choice(["webhook deploy", "statement balance", "hello"])), emb.model, 1000, max_distance=2.0)
        assert {h.stored.id for h in hits} == allowed  # every in-scope chunk is ranked, nothing else
        dists = [h.score for h in hits]
        assert dists == sorted(dists)


def test_purge_removes_vectors_too(ienv):
    idx = ienv["index"]
    idx.embed_pending(HashEmbedder())
    from memoryd.policy import Exclusions

    idx.purge_excluded(Exclusions(apps=frozenset({"figma"})))
    orphans = idx.db.conn().execute("SELECT count(*) FROM chunk_vecs v LEFT JOIN chunks c ON c.id = v.chunk_id WHERE c.id IS NULL").fetchone()[0]
    assert orphans == 0


def test_hybrid_retrieval_is_scoped_and_recorded(ienv):
    emb = HashEmbedder()
    ienv["index"].embed_pending(emb)
    g = ienv["gate"]
    g.retriever = IndexRetriever(ienv["index"], emb)
    out = g.search_memory(ienv["tokens"]["cursor"], "coding_help", "webhook signature deploy", "last_7d")
    assert out["items"] and all(i["app"] in {"Code", "Terminal", "Google Chrome"} for i in out["items"])
    assert g.receipts.read()[-1]["retrieval"] == "index_hybrid"


@real_model
def test_paraphrases_are_found_and_unrelated_questions_get_nothing(ienv):
    emb = FastEmbedder()
    ienv["index"].embed_pending(emb)
    g = ienv["gate"]
    q = "my payment callback kept getting rejected"
    assert g.search_memory(ienv["tokens"]["cursor"], "coding_help", q, "last_7d")["items"] == []  # no shared keywords
    g.retriever = IndexRetriever(ienv["index"], emb)
    texts = " ".join(i["text"] for i in g.search_memory(ienv["tokens"]["cursor"], "coding_help", q, "last_7d")["items"])
    assert "SignatureVerificationError" in texts or "signature check" in texts
    assert "statement balance" not in texts and "Mom:" not in texts  # still only coding_help's scope
    assert g.search_memory(ienv["tokens"]["cursor"], "coding_help", "pizza recipe", "last_7d")["items"] == []
