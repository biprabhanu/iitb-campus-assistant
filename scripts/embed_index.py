"""Add dense vectors for hybrid retrieval (ROADMAP B2) to an index DB.

    uv run --extra embed python ../../scripts/embed_index.py --model-dir <folder> [--db <path>]

<folder> holds `tokenizer.json` and `model.onnx` (or `model_quantized.onnx`) of
bge-small-en-v1.5; see docs/ARCHITECTURE.md "Hybrid retrieval". Only chunks without a vector,
or whose text changed, are embedded. Nothing is downloaded and no network is used.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "api"))

from campuspilot.config import get_settings  # noqa: E402
from campuspilot.ingestion import db  # noqa: E402
from campuspilot.retrieval.embeddings import OnnxEmbedder, embed_missing_chunks  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", type=Path, default=settings.campuspilot_db_path)
    parser.add_argument("--model-dir", type=Path, default=settings.embed_model_dir)
    parser.add_argument("--model-id", default=settings.embed_model_id)
    args = parser.parse_args(argv)
    if args.model_dir is None:
        print("Give --model-dir or set EMBED_MODEL_DIR.", file=sys.stderr)
        return 2
    if not args.db.is_file():
        print(f"No index at {args.db}.", file=sys.stderr)
        return 2
    embedder = OnnxEmbedder(args.model_dir.expanduser(), args.model_id)
    conn = db.connect(args.db)
    try:
        start = time.perf_counter()
        added, kept = embed_missing_chunks(conn, embedder)
    finally:
        conn.close()
    print(
        f"Embedded {added} chunks with {args.model_id} ({kept} already current) "
        f"in {time.perf_counter() - start:.1f} s."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
