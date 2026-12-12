#!/usr/bin/env python3
"""Change report between two index manifests (ROADMAP item C3).

Compares the manifest.json of the previous index release with a new one and lists which
documents were added, removed or changed (their content SHA-256 differs). Documents are matched
by (source id, URL). The report is informational: the exit code is 0 whatever changed, 2 if a
manifest cannot be read.

Usage:
  python scripts/index_changes.py --new dist/index/manifest.json [--old prev/manifest.json]
      [--format text|markdown|json]

Without --old (or if the file does not exist) every document counts as added, which is the case
for the first release.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

DocKey = tuple[str, str]  # (source id, document URL)


class ManifestError(ValueError):
    """The manifest file is missing required fields or is not valid JSON."""


@dataclass
class Manifest:
    tag: str
    docs: dict[DocKey, str]  # key -> sha256
    sources: set[str]


@dataclass
class ChangeReport:
    old_tag: str | None
    new_tag: str
    added: list[DocKey] = field(default_factory=list)
    removed: list[DocKey] = field(default_factory=list)
    changed: list[DocKey] = field(default_factory=list)
    unchanged: int = 0
    sources_added: list[str] = field(default_factory=list)
    sources_removed: list[str] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.removed or self.changed)

    def to_dict(self) -> dict:
        def docs(keys: list[DocKey]) -> list[dict[str, str]]:
            return [{"source_id": s, "url": u} for s, u in keys]

        return {
            "old_tag": self.old_tag,
            "new_tag": self.new_tag,
            "counts": {
                "added": len(self.added),
                "removed": len(self.removed),
                "changed": len(self.changed),
                "unchanged": self.unchanged,
            },
            "sources_added": self.sources_added,
            "sources_removed": self.sources_removed,
            "added": docs(self.added),
            "removed": docs(self.removed),
            "changed": docs(self.changed),
        }


def parse_manifest(data: object) -> Manifest:
    """Read the fields release_index.py writes; raises ManifestError on a malformed manifest."""
    if not isinstance(data, dict) or not isinstance(data.get("sources"), list):
        raise ManifestError("manifest has no 'sources' list")
    tag = str(data.get("tag") or data.get("version") or "unknown")
    docs: dict[DocKey, str] = {}
    sources: set[str] = set()
    for src in data["sources"]:
        if not isinstance(src, dict) or not isinstance(src.get("id"), str):
            raise ManifestError("source entry without an 'id'")
        sid = src["id"]
        sources.add(sid)
        for doc in src.get("documents") or []:
            if not isinstance(doc, dict) or not isinstance(doc.get("url"), str):
                raise ManifestError(f"document without a 'url' in source {sid}")
            docs[(sid, doc["url"])] = str(doc.get("sha256") or "")
    return Manifest(tag=tag, docs=docs, sources=sources)


def load_manifest(path: Path) -> Manifest:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ManifestError(f"{path}: not valid JSON ({exc.msg})") from exc
    return parse_manifest(data)


def compare(old: Manifest | None, new: Manifest) -> ChangeReport:
    report = ChangeReport(old_tag=old.tag if old else None, new_tag=new.tag)
    old_docs = old.docs if old else {}
    old_sources = old.sources if old else set()
    for key in sorted(new.docs):
        if key not in old_docs:
            report.added.append(key)
        elif old_docs[key] != new.docs[key]:
            report.changed.append(key)
        else:
            report.unchanged += 1
    report.removed = sorted(k for k in old_docs if k not in new.docs)
    report.sources_added = sorted(new.sources - old_sources)
    report.sources_removed = sorted(old_sources - new.sources)
    return report


def _summary_line(r: ChangeReport) -> str:
    return (
        f"{len(r.changed)} changed, {len(r.added)} added, {len(r.removed)} removed, "
        f"{r.unchanged} unchanged"
    )


def render_text(r: ChangeReport) -> str:
    lines = [f"Index changes: {r.old_tag or '(no previous release)'} -> {r.new_tag}"]
    lines.append(_summary_line(r))
    if r.sources_added:
        lines.append("New sources: " + ", ".join(r.sources_added))
    if r.sources_removed:
        lines.append("Sources no longer indexed: " + ", ".join(r.sources_removed))
    for label, keys in (("Changed", r.changed), ("Added", r.added), ("Removed", r.removed)):
        if keys:
            lines.append(f"{label}:")
            lines.extend(f"  {s}  {u}" for s, u in keys)
    if not r.has_changes:
        lines.append("No document changed since the previous release.")
    return "\n".join(lines) + "\n"


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(r: ChangeReport) -> str:
    old = f"`{r.old_tag}`" if r.old_tag else "no previous release"
    lines = [f"### Index changes since {old}", "", f"**{_summary_line(r)}** (new: `{r.new_tag}`)"]
    if r.sources_added:
        lines += ["", "New sources: " + ", ".join(f"`{s}`" for s in r.sources_added)]
    if r.sources_removed:
        lines += [
            "",
            "Sources no longer indexed: " + ", ".join(f"`{s}`" for s in r.sources_removed),
        ]
    rows = (
        [("changed", k) for k in r.changed]
        + [("added", k) for k in r.added]
        + [("removed", k) for k in r.removed]
    )
    if rows:
        lines += ["", "| Change | Source | Document |", "|---|---|---|"]
        lines += [f"| {c} | `{_md_cell(s)}` | {_md_cell(u)} |" for c, (s, u) in rows]
    else:
        lines += ["", "No document changed since the previous release."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--new", type=Path, required=True, help="manifest of the new index")
    parser.add_argument("--old", type=Path, help="manifest of the previous release (optional)")
    parser.add_argument("--format", choices=("text", "markdown", "json"), default="text")
    args = parser.parse_args(argv)

    try:
        new = load_manifest(args.new)
        old = load_manifest(args.old) if args.old and args.old.is_file() else None
    except (OSError, ManifestError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.old and old is None:
        print(f"note: {args.old} not found; treating every document as added", file=sys.stderr)
    report = compare(old, new)
    if args.format == "json":
        sys.stdout.write(json.dumps(report.to_dict(), indent=2) + "\n")
    elif args.format == "markdown":
        sys.stdout.write(render_markdown(report))
    else:
        sys.stdout.write(render_text(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
