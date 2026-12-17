"""Doc tools from CONTRACT section 4: search, official links, source listing and counts."""

from __future__ import annotations

import csv
import logging
import re
import sqlite3
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlparse

from campuspilot.config import get_settings
from campuspilot.ingestion.db import connect, resolve_db_path
from campuspilot.ingestion.ocr import is_scan_parser
from campuspilot.ingestion.registry import SourceRow, load_registry
from campuspilot.retrieval.embeddings import Embedder, dense_rank, has_embeddings, load_embedder
from campuspilot.schemas.chat import SourcePublic
from campuspilot.schemas.tools import (
    DocChunkHit,
    GetOfficialLinkInput,
    GetOfficialLinkOutput,
    OfficialLink,
    SearchCampusDocsInput,
    SearchCampusDocsOutput,
)

log = logging.getLogger("campuspilot.retrieval")

TIER1_BOOST = 1.25
MAX_CHUNKS_PER_DOC = 2
CANDIDATES = 100  # rows pulled from FTS before the per-document limit is applied
RRF_K = 60  # the usual reciprocal-rank-fusion constant (Cormack et al., 2009)

STOPWORDS = frozenset(
    {"a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "how"}
    | {"i", "in", "is", "it", "me", "my", "of", "on", "or", "the", "to", "was", "what", "when"}
    | {"where", "which", "who", "why", "will", "with", "you", "your", "about", "get", "have"}
    | {"has", "should", "not", "near"}
)

# Latest indexed document per URL, from enabled (ingest) sources only.
_LATEST_DOC = (
    "d.status='indexed' AND s.handling='ingest' "
    "AND d.id = (SELECT MAX(id) FROM documents"
    " WHERE source_id=d.source_id AND url=d.url AND status='indexed')"
)


def tokenize(text: str) -> list[str]:
    """Lowercase word tokens without stopwords. Operators, quotes and symbols are dropped."""
    tokens = [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOPWORDS]
    return list(dict.fromkeys(tokens))  # unique, keep order


def build_match_query(text: str) -> str:
    """Safe FTS5 query: every term quoted, joined with OR. Empty string if nothing is left."""
    return " OR ".join(f'"{t}"' for t in tokenize(text)[:20])


def _open_existing(db_path: Path | None) -> sqlite3.Connection | None:
    if not resolve_db_path(db_path).is_file():
        return None
    return connect(db_path)


_HIT_COLUMNS = """
        SELECT c.id AS chunk_id, c.document_id, c.heading_path, c.page, c.text, c.audience,
               d.url, d.title, d.fetched_at, d.published_at, d.parser,
               s.id AS source_id, s.title AS source_title, s.issuer, s.authority_tier, s.category"""
_HIT_JOINS = """
        JOIN documents d ON d.id = c.document_id
        JOIN sources s ON s.id = d.source_id"""


def _filters(args: SearchCampusDocsInput) -> tuple[str, list[object]]:
    sql, params = "", []
    if args.category:
        sql += " AND s.category = ?"
        params.append(args.category)
    if args.audience:
        sql += " AND (c.audience IS NULL OR c.audience = 'all' OR c.audience = ?)"
        params.append(args.audience)
    return sql, params


def search_campus_docs(
    args: SearchCampusDocsInput,
    db_path: Path | None = None,
    embedder: Embedder | None = None,
) -> SearchCampusDocsOutput:
    """BM25 search; with RETRIEVAL_MODE=hybrid, BM25 fused with dense vectors by RRF.

    `embedder` is for tests; normally it comes from settings. Hybrid falls back to BM25 when
    the index has no vectors for the model or the embedder cannot load.
    """
    match = build_match_query(args.query)
    if not match:
        return SearchCampusDocsOutput()
    conn = _open_existing(db_path)
    if conn is None:
        return SearchCampusDocsOutput()
    try:
        bm25 = _bm25_rows(conn, match, args)
        if embedder is None and get_settings().retrieval_mode == "hybrid":
            embedder = _configured_embedder()
        rows = None
        if embedder is not None and has_embeddings(conn, embedder.model_id):
            rows = _hybrid_rows(conn, bm25, args, embedder)
        if rows is None:
            rows = [(row, _score(row)) for row in sorted(bm25, key=_score, reverse=True)]
    except sqlite3.Error:
        return SearchCampusDocsOutput()  # e.g. empty or half-built DB
    finally:
        conn.close()

    hits: list[DocChunkHit] = []
    per_doc: dict[int, int] = {}
    seen_text: set[str] = set()  # the same PDF can be linked from two sources
    for row, score in rows:
        if row["text"] in seen_text:
            continue
        seen_text.add(row["text"])
        if per_doc.get(row["document_id"], 0) >= MAX_CHUNKS_PER_DOC:
            continue
        per_doc[row["document_id"]] = per_doc.get(row["document_id"], 0) + 1
        hits.append(_to_hit(row, score))
        if len(hits) >= args.k:
            break
    return SearchCampusDocsOutput(hits=hits)


def _bm25_rows(
    conn: sqlite3.Connection, match: str, args: SearchCampusDocsInput
) -> list[sqlite3.Row]:
    extra, params = _filters(args)
    sql = f"""{_HIT_COLUMNS}, bm25(chunks_fts, 1.0, 0.5, 0.5) AS rank
        FROM chunks_fts
        JOIN chunks c ON c.id = chunks_fts.rowid{_HIT_JOINS}
        WHERE chunks_fts MATCH ? AND {_LATEST_DOC}{extra}
        ORDER BY rank LIMIT ?"""  # noqa: S608 - the fragments are constants, values are bound
    return conn.execute(sql, [match, *params, CANDIDATES]).fetchall()


def _hybrid_rows(
    conn: sqlite3.Connection,
    bm25_rows: list[sqlite3.Row],
    args: SearchCampusDocsInput,
    embedder: Embedder,
) -> list[tuple[sqlite3.Row, float]] | None:
    """Fuse the BM25 order (tier boost included) with the dense order by reciprocal rank.

    None when the query cannot be embedded (the caller then uses BM25 alone)."""
    try:
        query_vec = embedder.embed_query(args.query)
    except Exception as exc:  # noqa: BLE001 - any runtime failure means "use BM25"
        log.warning("hybrid retrieval: query embedding failed (%s)", type(exc).__name__)
        return None
    dense = dense_rank(conn, query_vec, embedder.model_id, CANDIDATES)
    by_id = {row["chunk_id"]: row for row in bm25_rows}
    missing = [cid for cid, _ in dense if cid not in by_id]
    if missing:  # dense-only chunks still have to pass the same filters
        extra, params = _filters(args)
        marks = ",".join("?" * len(missing))
        sql = f"""{_HIT_COLUMNS}, 0.0 AS rank
            FROM chunks c{_HIT_JOINS}
            WHERE c.id IN ({marks}) AND {_LATEST_DOC}{extra}"""  # noqa: S608 - constants only
        for row in conn.execute(sql, [*missing, *params]).fetchall():
            by_id[row["chunk_id"]] = row
    bm25_order = [row["chunk_id"] for row in sorted(bm25_rows, key=_score, reverse=True)]
    dense_order = [cid for cid, _ in dense if cid in by_id]
    fused = rrf_fuse([bm25_order, dense_order])
    return [(by_id[cid], score) for cid, score in fused]


def rrf_fuse(rankings: list[list[int]], k: int = RRF_K) -> list[tuple[int, float]]:
    """Reciprocal rank fusion: score(id) = sum over lists of 1 / (k + rank), rank from 1.

    Ties keep the order in which ids were first seen (earlier lists first)."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


def _configured_embedder() -> Embedder | None:
    settings = get_settings()
    return load_embedder(settings.embed_model_dir, settings.embed_model_id)


def _score(row: sqlite3.Row) -> float:
    """Higher is better: negated BM25, boosted for tier 1 (the responsible office)."""
    score = -float(row["rank"])
    return score * TIER1_BOOST if row["authority_tier"] == 1 else score


def display_title(title: str | None, url: str, fallback: str) -> str:
    """A readable title. Some PDFs have no title, and the parser stored the URL instead;
    then we use the file name ("UG_RULE_BOOK.pdf" -> "UG RULE BOOK")."""
    if title and not title.startswith(("http://", "https://")):
        return title
    name = PurePosixPath(unquote(urlparse(url).path)).stem
    name = re.sub(r"[_\-]+", " ", name).strip()
    return name or fallback


def _to_hit(row: sqlite3.Row, score: float) -> DocChunkHit:
    return DocChunkHit(
        chunk_id=row["chunk_id"],
        source_id=row["source_id"],
        document_id=row["document_id"],
        title=display_title(row["title"], row["url"], row["source_title"]),
        issuer=row["issuer"],
        url=row["url"],
        heading_path=row["heading_path"] or "",
        page=row["page"],
        text=row["text"],
        audience=row["audience"],
        authority_tier=row["authority_tier"],
        category=row["category"],
        checked_at=row["fetched_at"],
        published_at=row["published_at"],
        from_scan=is_scan_parser(row["parser"]),
        score=score,
    )


# ---------- get_official_link ----------


def link_topic_tokens(topic: str) -> list[str]:
    """Tokens for a link lookup: `tokenize`, but a short all-caps code is kept even if it is a
    stopword, so "ME" (Mechanical Engineering) or "IT" still count. A topic written entirely in
    capitals ("WHERE IS THE ME OFFICE") keeps no stopwords, because there capitals carry no signal.
    """
    words = re.findall(r"[A-Za-z0-9]+", topic)
    keep_codes = not (len(words) > 1 and topic.upper() == topic)
    tokens = []
    for word in words:
        low = word.lower()
        is_code = keep_codes and 2 <= len(word) <= 4 and word.isupper()
        if low not in STOPWORDS or is_code:
            tokens.append(low)
    return list(dict.fromkeys(tokens))  # unique, keep order


def _stem(word: str) -> str:
    """Very small stemmer so 'complaints' matches 'complaint'."""
    for suffix in ("ing", "es", "s", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _stems(text: str) -> set[str]:
    return {_stem(t) for t in re.findall(r"[a-z0-9]+", text.lower())}


_LINKABLE_HANDLING = frozenset({"ingest", "link_only"})


def _link_score(topic_tokens: list[str], row: SourceRow) -> int:
    fields = [  # (text, weight)
        (row.title, 3),
        (row.category, 3),
        (row.notes, 2),
        (row.issuer, 1),
    ]
    stems = [_stem(t) for t in topic_tokens]
    score = 0
    for text, weight in fields:
        field_stems = _stems(text)
        score += weight * sum(1 for s in stems if s in field_stems)
    # Bonus when two neighbouring topic words appear next to each other in the title or notes.
    words = re.findall(r"[a-z0-9]+", f"{row.title} {row.notes}".lower())
    haystack = " ".join(_stem(w) for w in words)
    for a, b in zip(stems, stems[1:], strict=False):
        if f"{a} {b}" in haystack:
            score += 5
    return score


def get_official_link(
    args: GetOfficialLinkInput, registry_path: Path | None = None
) -> GetOfficialLinkOutput:
    """Look up portal/office links in data/sources/registry.csv.

    Reads the CSV directly (not the database), so links work on a fresh clone before
    anything has been ingested. Only approved rows are offered: `blocked` rows and proposed
    `needs_review` rows (not yet approved by a human) are never shown.
    """
    tokens = link_topic_tokens(args.topic)
    if not tokens:
        return GetOfficialLinkOutput()
    try:
        rows = [r for r in load_registry(registry_path) if r.handling in _LINKABLE_HANDLING]
    except (OSError, ValueError, csv.Error):  # missing or malformed registry: no links
        return GetOfficialLinkOutput()
    scored = [(_link_score(tokens, r), r) for r in rows]
    # Best score first; tier 1 before tier 2 on ties.
    scored = sorted((x for x in scored if x[0] > 0), key=lambda x: (-x[0], x[1].authority_tier))
    links = [
        OfficialLink(
            source_id=r.id,
            title=r.title,
            issuer=r.issuer,
            url=r.url,
            category=r.category,
            notes=r.notes or "",
        )
        for _, r in scored[:3]
    ]
    return GetOfficialLinkOutput(links=links)


# ---------- registry views ----------


def list_sources(db_path: Path | None = None) -> list[SourcePublic]:
    conn = _open_existing(db_path)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            """SELECT s.*, COUNT(DISTINCT d.id) AS n_docs, COUNT(c.id) AS n_chunks
                FROM sources s
                LEFT JOIN documents d ON d.source_id = s.id AND d.status='indexed'
                  AND d.id = (SELECT MAX(id) FROM documents
                    WHERE source_id=d.source_id AND url=d.url AND status='indexed')
                LEFT JOIN chunks c ON c.document_id = d.id
                GROUP BY s.id ORDER BY s.rowid"""
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [
        SourcePublic(
            id=r["id"],
            title=r["title"],
            issuer=r["issuer"],
            category=r["category"],
            url=r["url"],
            authority_tier=r["authority_tier"],
            audience=r["audience"],
            handling=r["handling"],
            status=r["status"] or "not_fetched",
            last_checked_at=r["last_checked_at"],
            documents=r["n_docs"],
            chunks=r["n_chunks"],
        )
        for r in rows
    ]


def count_indexed_sources(db_path: Path | None = None) -> int:
    """Number of enabled sources that have at least one indexed document."""
    conn = _open_existing(db_path)
    if conn is None:
        return 0
    try:
        return conn.execute(
            "SELECT COUNT(DISTINCT s.id) FROM sources s JOIN documents d ON d.source_id = s.id "
            "WHERE s.handling='ingest' AND d.status='indexed'"
        ).fetchone()[0]
    except sqlite3.Error:
        return 0
    finally:
        conn.close()
