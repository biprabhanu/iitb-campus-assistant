"""Offline tests for hybrid retrieval (ROADMAP B2): RRF, vector storage, filters, fallbacks,
and the pure-Python WordPiece tokenizer. A tiny concept embedder stands in for the ONNX model."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from campuspilot import config
from campuspilot.ingestion import db
from campuspilot.retrieval import embeddings as emb
from campuspilot.retrieval.tools import rrf_fuse, search_campus_docs
from campuspilot.retrieval.wordpiece import WordPieceTokenizer
from campuspilot.schemas.tools import SearchCampusDocsInput
from tests.data_helpers import add_html, add_source, make_source

# Words that mean the same thing share a dimension, so the fake model "knows" synonyms.
CONCEPTS = {
    "hostel": 0, "accommodation": 0, "housing": 0, "rooms": 0,
    "mess": 1, "food": 1, "meals": 1, "dining": 1,
    "exam": 2, "examinations": 2, "tests": 2,
    "library": 3, "books": 3,
}  # fmt: skip


class ConceptEmbedder:
    model_id = "fake-concepts"

    def __init__(self) -> None:
        self.queries: list[str] = []

    def _vec(self, text: str) -> list[float]:
        vec = [0.0] * 5
        for word in re.findall(r"[a-z]+", text.lower()):
            vec[CONCEPTS.get(word, 4)] += 1.0 if word in CONCEPTS else 0.05
        return emb.normalise(vec)

    def embed_documents(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        self.queries.append(text)
        return self._vec(text)


class BrokenEmbedder(ConceptEmbedder):
    def embed_query(self, text):
        raise RuntimeError("onnx session died")


def page(title: str, body: str) -> str:
    return f"<main><h1>{title}</h1><p>{body}</p></main>"


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(create=True)
    yield connection
    connection.close()


@pytest.fixture
def corpus(conn, tmp_path):
    """Three sources; only the hostel page is about accommodation, and it never says so."""
    raw = tmp_path / "raw"
    docs = [
        ("SRC-HOSTEL", "hostel", "Hostel allotment", "Freshers get hostel rooms in July."),
        ("SRC-MESS", "hostel", "Mess", "The mess serves meals and dining is in Hall 1."),
        ("SRC-EXAM", "academics", "Exams", "End semester examinations start in November."),
    ]
    for sid, category, title, body in docs:
        src = make_source(sid, category=category, title=title)
        add_source(conn, src)
        add_html(conn, src, f"https://x.test/{sid.lower()}", page(title, body), raw)
    return conn


def search(query: str, embedder=None, **kw):
    args = SearchCampusDocsInput(query=query, **kw)
    return search_campus_docs(args, embedder=embedder).hits


# ---------- fusion and storage ----------


def test_rrf_fuse_sums_reciprocal_ranks() -> None:
    fused = dict(rrf_fuse([[1, 2, 3], [3, 1]], k=60))
    assert fused[1] == pytest.approx(1 / 61 + 1 / 62)
    assert fused[3] == pytest.approx(1 / 63 + 1 / 61)
    assert fused[2] == pytest.approx(1 / 62)
    assert [i for i, _ in rrf_fuse([[1, 2, 3], [3, 1]], k=60)] == [1, 3, 2]
    assert rrf_fuse([]) == []


def test_pack_round_trip_and_normalise() -> None:
    vec = emb.normalise([3.0, 4.0])
    assert vec == pytest.approx([0.6, 0.8])
    assert emb.unpack(emb.pack(vec)) == pytest.approx(vec)
    assert emb.normalise([0.0, 0.0]) == [0.0, 0.0]


def test_embed_missing_chunks_is_incremental(corpus) -> None:
    embedder = ConceptEmbedder()
    assert emb.embed_missing_chunks(corpus, embedder) == (3, 0)
    assert emb.embed_missing_chunks(corpus, embedder) == (0, 3)
    corpus.execute("UPDATE chunks SET text = text || ' Updated.' WHERE id = 1")
    assert emb.embed_missing_chunks(corpus, embedder) == (1, 2)  # changed text is re-embedded
    assert emb.has_embeddings(corpus, embedder.model_id)
    assert not emb.has_embeddings(corpus, "another-model")


def test_dense_rank_skips_vectors_of_changed_text(corpus) -> None:
    embedder = ConceptEmbedder()
    emb.embed_missing_chunks(corpus, embedder)
    query = embedder.embed_query("accommodation")
    best = emb.dense_rank(corpus, query, embedder.model_id, 10)[0][0]
    corpus.execute("UPDATE chunks SET text = 'Different text now.' WHERE id = ?", (best,))
    corpus.commit()
    assert best not in [cid for cid, _ in emb.dense_rank(corpus, query, embedder.model_id, 10)]


def test_clear_index_drops_vectors(corpus) -> None:
    emb.embed_missing_chunks(corpus, ConceptEmbedder())
    db.clear_index(corpus)
    assert not emb.has_embeddings(corpus, ConceptEmbedder.model_id)


# ---------- search ----------


def test_hybrid_finds_a_paraphrase_that_bm25_misses(corpus) -> None:
    embedder = ConceptEmbedder()
    emb.embed_missing_chunks(corpus, embedder)
    hybrid = search("accommodation for newcomers", embedder)
    assert search("accommodation for newcomers") == []
    assert hybrid and hybrid[0].source_id == "SRC-HOSTEL"
    assert hybrid[0].score == pytest.approx(1 / 61)  # dense rank 1, absent from BM25


def test_dense_only_hit_from_a_scan_keeps_the_scan_flag(corpus) -> None:
    # C2 x B2: a chunk found only by the dense side still says it came from OCR.
    corpus.execute("UPDATE documents SET parser = 'pymupdf+ocr' WHERE url LIKE '%src-hostel%'")
    corpus.commit()
    embedder = ConceptEmbedder()
    emb.embed_missing_chunks(corpus, embedder)
    assert search("accommodation for newcomers") == []  # BM25 alone finds nothing
    [hit] = [h for h in search("accommodation for newcomers", embedder) if "hostel" in h.url]
    assert hit.from_scan is True
    others = [h for h in search("examinations mess", embedder) if "hostel" not in h.url]
    assert others and all(h.from_scan is False for h in others)


def test_hybrid_keeps_bm25_hits_and_fuses_scores(corpus) -> None:
    embedder = ConceptEmbedder()
    emb.embed_missing_chunks(corpus, embedder)
    bm25 = search("mess meals")
    hybrid = search("mess meals", embedder)
    assert bm25[0].source_id == hybrid[0].source_id == "SRC-MESS"
    assert hybrid[0].score == pytest.approx(1 / 61 + 1 / 61)  # first in both lists


def test_hybrid_applies_filters_to_dense_only_hits(corpus, tmp_path) -> None:
    embedder = ConceptEmbedder()
    off = make_source("SRC-LINK", category="hostel", handling="link_only")
    add_source(corpus, off)
    add_html(corpus, off, "https://x.test/link", page("Housing", "Housing rooms."), tmp_path / "r")
    emb.embed_missing_chunks(corpus, embedder)
    hits = search("accommodation", embedder)
    assert "SRC-LINK" not in {h.source_id for h in hits}  # link-only sources are never searched
    academic = search("accommodation housing exam", embedder, category="academics")
    assert [h.source_id for h in academic] == ["SRC-EXAM"]


def test_hybrid_without_vectors_is_plain_bm25(corpus) -> None:
    embedder = ConceptEmbedder()
    assert search("mess meals", embedder) == search("mess meals")
    assert embedder.queries == []  # no vectors in the index, so the query is not embedded


def test_embedder_failure_falls_back_to_bm25(corpus) -> None:
    emb.embed_missing_chunks(corpus, ConceptEmbedder())
    broken = BrokenEmbedder()
    assert search("mess meals", broken) == search("mess meals")


def test_hybrid_setting_without_model_dir_falls_back(corpus, monkeypatch) -> None:
    emb.embed_missing_chunks(corpus, ConceptEmbedder())
    bm25 = search("mess meals")
    monkeypatch.setenv("RETRIEVAL_MODE", "hybrid")
    config.get_settings.cache_clear()
    emb.load_embedder.cache_clear()
    assert config.get_settings().retrieval_mode == "hybrid"
    assert search("mess meals") == bm25
    emb.load_embedder.cache_clear()


def test_default_mode_is_bm25() -> None:
    settings = config.get_settings()
    assert settings.retrieval_mode == "bm25" and settings.embed_model_dir is None


# ---------- WordPiece ----------

VOCAB = [
    "[PAD]", "[UNK]", "[CLS]", "[SEP]", "hello", ",", "world", "!", "un", "##aff", "##able",
    "cafe", "ie", "61", "##1", "or", "-", "x",
]  # fmt: skip


@pytest.fixture
def wordpiece(tmp_path) -> WordPieceTokenizer:
    path = tmp_path / "tokenizer.json"
    data = {
        "model": {
            "type": "WordPiece",
            "unk_token": "[UNK]",
            "continuing_subword_prefix": "##",
            "max_input_chars_per_word": 100,
            "vocab": {t: i for i, t in enumerate(VOCAB)},
        }
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return WordPieceTokenizer.from_file(path)


def tokens(tok: WordPieceTokenizer, text: str) -> list[str]:
    return [VOCAB[i] for i in tok.encode(text)]


def test_wordpiece_basics(wordpiece) -> None:
    assert tokens(wordpiece, "Hello, WORLD!") == ["[CLS]", "hello", ",", "world", "!", "[SEP]"]
    assert tokens(wordpiece, "unaffable") == ["[CLS]", "un", "##aff", "##able", "[SEP]"]
    assert tokens(wordpiece, "Café") == ["[CLS]", "cafe", "[SEP]"]  # accents stripped
    assert tokens(wordpiece, "IE 611 or X-") == [
        "[CLS]", "ie", "61", "##1", "or", "x", "-", "[SEP]",
    ]  # fmt: skip
    assert tokens(wordpiece, " hello​") == ["[CLS]", "hello", "[SEP]"]  # private use, ZW
    assert tokens(wordpiece, "zzz " + "x" * 101) == ["[CLS]", "[UNK]", "[UNK]", "[SEP]"]


def test_wordpiece_truncates_and_pads(wordpiece) -> None:
    assert len(wordpiece.encode("hello " * 50, max_tokens=8)) == 8
    short, long = wordpiece.encode_batch(["hello", "hello world !"])
    assert short.ids == [2, 4, 3, 0, 0] and short.attention_mask == [1, 1, 1, 0, 0]
    assert long.attention_mask == [1] * 5 and long.type_ids == [0] * 5


def test_wordpiece_rejects_other_models(tmp_path) -> None:
    path = tmp_path / "tokenizer.json"
    path.write_text(json.dumps({"model": {"type": "BPE", "vocab": {}}}), encoding="utf-8")
    with pytest.raises(ValueError):
        WordPieceTokenizer.from_file(path)


# ---------- the real model, only when a developer points at it ----------


@pytest.mark.skipif(
    not os.environ.get("CAMPUSPILOT_TEST_EMBED_MODEL_DIR"),
    reason="set CAMPUSPILOT_TEST_EMBED_MODEL_DIR to a bge-small-en-v1.5 ONNX folder",
)
def test_onnx_embedder_ranks_the_relevant_passage_first() -> None:
    pytest.importorskip("onnxruntime")
    model = emb.OnnxEmbedder(Path(os.environ["CAMPUSPILOT_TEST_EMBED_MODEL_DIR"]), "bge-small")
    docs = model.embed_documents(
        ["Freshers are allotted hostel rooms at registration.", "The library opens at 9 am."]
    )
    query = model.embed_query("Where will new students stay?")
    assert len(query) == 384 and sum(x * x for x in query) == pytest.approx(1.0, abs=1e-4)
    sims = [sum(a * b for a, b in zip(query, d, strict=True)) for d in docs]
    assert sims[0] > sims[1]
