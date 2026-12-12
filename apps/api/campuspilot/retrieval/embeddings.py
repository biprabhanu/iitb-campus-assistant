"""Dense chunk embeddings for hybrid retrieval (ROADMAP B2).

Chunk vectors are computed once, offline (`scripts/embed_index.py`), and stored in the index DB
table `chunk_embeddings`. At question time only the query is embedded. onnxruntime and numpy are
the optional `embed` extra (the `pdf` extra already pulls them in), so the hosted image does not
need them; without them hybrid mode falls back to BM25. Tokenising is pure Python (wordpiece.py).

Vectors are L2-normalised float32, so cosine similarity is a plain dot product.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
from array import array
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from campuspilot.retrieval.wordpiece import WordPieceTokenizer

log = logging.getLogger("campuspilot.retrieval")

# bge models expect this prefix on queries (not on passages).
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
MAX_TOKENS = 512
BATCH = 16

TABLE_SQL = """CREATE TABLE IF NOT EXISTS chunk_embeddings (
  chunk_id INTEGER PRIMARY KEY, model TEXT NOT NULL, dim INTEGER NOT NULL,
  text_sha TEXT NOT NULL, vec BLOB NOT NULL)"""


class Embedder(Protocol):
    model_id: str

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalise(vec: Sequence[float]) -> list[float]:
    norm = sum(x * x for x in vec) ** 0.5
    return [x / norm for x in vec] if norm > 0 else [0.0 for _ in vec]


def pack(vec: Sequence[float]) -> bytes:
    return array("f", vec).tobytes()


def unpack(blob: bytes) -> list[float]:
    out = array("f")
    out.frombytes(blob)
    return out.tolist()


class OnnxEmbedder:
    """bge-small style encoder: CLS pooling, then L2 normalisation.

    `model_dir` holds `tokenizer.json` and `model.onnx` (or `model_quantized.onnx`).
    """

    def __init__(self, model_dir: Path, model_id: str, query_prefix: str = BGE_QUERY_PREFIX):
        import onnxruntime as ort  # optional extra: `uv sync --extra embed`

        onnx_path = next(
            (
                p
                for p in (model_dir / "model.onnx", model_dir / "model_quantized.onnx")
                if p.is_file()
            ),
            None,
        )
        if onnx_path is None or not (model_dir / "tokenizer.json").is_file():
            raise FileNotFoundError(f"no model.onnx/tokenizer.json in {model_dir}")
        self.model_id = model_id
        self.query_prefix = query_prefix
        self._tok = WordPieceTokenizer.from_file(model_dir / "tokenizer.json")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1  # small CPU host; one query at a time
        self._sess = ort.InferenceSession(str(onnx_path), opts, providers=["CPUExecutionProvider"])
        self._inputs = {i.name for i in self._sess.get_inputs()}

    def _encode(self, texts: Sequence[str]) -> list[list[float]]:
        import numpy as np

        out: list[list[float]] = []
        for start in range(0, len(texts), BATCH):
            enc = self._tok.encode_batch(list(texts[start : start + BATCH]), MAX_TOKENS)
            feeds = {
                "input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
                "token_type_ids": np.array([e.type_ids for e in enc], dtype=np.int64),
            }
            hidden = self._sess.run(None, {k: v for k, v in feeds.items() if k in self._inputs})[0]
            out.extend(normalise(row[0].tolist()) for row in hidden)  # CLS token
        return out

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._encode(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._encode([self.query_prefix + text])[0]


@lru_cache(maxsize=2)
def load_embedder(model_dir: Path | None, model_id: str) -> Embedder | None:
    """The configured embedder, or None (logged once) when the extra or the files are missing."""
    if model_dir is None:
        log.warning("hybrid retrieval: EMBED_MODEL_DIR is not set; using BM25 only")
        return None
    try:
        return OnnxEmbedder(model_dir, model_id)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        log.warning(
            "hybrid retrieval: embedder unavailable (%s); using BM25 only", type(exc).__name__
        )
        return None


# ---------- storage ----------


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(TABLE_SQL)


def has_embeddings(conn: sqlite3.Connection, model_id: str) -> bool:
    try:
        row = conn.execute(
            "SELECT 1 FROM chunk_embeddings WHERE model = ? LIMIT 1", (model_id,)
        ).fetchone()
    except sqlite3.Error:  # table missing (an index built before B2)
        return False
    return row is not None


def embed_missing_chunks(conn: sqlite3.Connection, embedder: Embedder) -> tuple[int, int]:
    """Embed chunks that have no vector for this model or whose text changed.

    Returns (embedded now, already up to date). Commits at the end.
    """
    ensure_table(conn)
    rows = conn.execute(
        "SELECT c.id, c.text, e.text_sha, e.model FROM chunks c "
        "LEFT JOIN chunk_embeddings e ON e.chunk_id = c.id"
    ).fetchall()
    todo = [
        (r[0], r[1] or "")
        for r in rows
        if r[3] != embedder.model_id or r[2] != text_sha(r[1] or "")
    ]
    for start in range(0, len(todo), 64):
        part = todo[start : start + 64]
        vecs = embedder.embed_documents([text for _, text in part])
        conn.executemany(
            "INSERT OR REPLACE INTO chunk_embeddings (chunk_id, model, dim, text_sha, vec) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (cid, embedder.model_id, len(v), text_sha(text), pack(v))
                for (cid, text), v in zip(part, vecs, strict=True)
            ],
        )
    conn.commit()
    return len(todo), len(rows) - len(todo)


def dense_rank(
    conn: sqlite3.Connection, query_vec: Sequence[float], model_id: str, limit: int
) -> list[tuple[int, float]]:
    """Chunk ids by cosine similarity, best first. Vectors whose chunk text changed are skipped."""
    rows = conn.execute(
        "SELECT e.chunk_id, e.text_sha, e.vec, c.text FROM chunk_embeddings e "
        "JOIN chunks c ON c.id = e.chunk_id WHERE e.model = ? AND e.dim = ?",
        (model_id, len(query_vec)),
    ).fetchall()
    scored = [
        (r[0], sum(a * b for a, b in zip(query_vec, unpack(r[2]), strict=True)))
        for r in rows
        if r[1] == text_sha(r[3] or "")
    ]
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:limit]
