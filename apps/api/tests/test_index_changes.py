"""scripts/index_changes.py: change report between two index manifests (ROADMAP C3, offline)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from campuspilot.ingestion import db
from tests.data_helpers import FIXTURES, add_html, add_source, fixture_text, make_source

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_script", SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look the module up while the class is built
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ic():
    return load("index_changes")


def manifest(tag: str, sources: dict[str, dict[str, str]]) -> dict:
    """sources: {source_id: {url: sha256}} in the shape release_index.py writes."""
    return {
        "version": tag,
        "tag": tag,
        "created_at": "2026-12-07T00:00:00+00:00",
        "sources": [
            {
                "id": sid,
                "url": f"https://{sid.lower()}.example.test/",
                "handling": "ingest",
                "documents": [
                    {"url": u, "fetched_at": "2026-12-07T00:00:00+00:00", "sha256": h}
                    for u, h in docs.items()
                ],
            }
            for sid, docs in sources.items()
        ],
        "totals": {},
    }


OLD = manifest(
    "index-2026-12-07",
    {
        "SRC-A": {"https://a.test/1": "h1", "https://a.test/2": "h2", "https://a.test/3": "h3"},
        "SRC-OLD": {"https://old.test/x": "hx"},
    },
)
NEW = manifest(
    "index-2026-12-14",
    {
        "SRC-A": {"https://a.test/1": "h1", "https://a.test/2": "h2-new", "https://a.test/4": "h4"},
        "SRC-NEW": {"https://new.test/y": "hy"},
    },
)


def write(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_compare_classifies_each_document(ic):
    r = ic.compare(ic.parse_manifest(OLD), ic.parse_manifest(NEW))
    assert (r.old_tag, r.new_tag) == ("index-2026-12-07", "index-2026-12-14")
    assert r.changed == [("SRC-A", "https://a.test/2")]
    assert r.added == [("SRC-A", "https://a.test/4"), ("SRC-NEW", "https://new.test/y")]
    assert r.removed == [("SRC-A", "https://a.test/3"), ("SRC-OLD", "https://old.test/x")]
    assert r.unchanged == 1
    assert r.sources_added == ["SRC-NEW"] and r.sources_removed == ["SRC-OLD"]
    assert r.has_changes


def test_same_url_under_two_sources_is_two_documents(ic):
    old = manifest("o", {"S1": {"https://x.test/": "h"}})
    new = manifest("n", {"S1": {"https://x.test/": "h"}, "S2": {"https://x.test/": "h"}})
    r = ic.compare(ic.parse_manifest(old), ic.parse_manifest(new))
    assert r.added == [("S2", "https://x.test/")] and r.unchanged == 1


def test_identical_manifests_report_no_changes(ic):
    m = ic.parse_manifest(OLD)
    r = ic.compare(m, m)
    assert not r.has_changes and r.unchanged == 4
    assert "No document changed" in ic.render_text(r)
    assert "No document changed" in ic.render_markdown(r)


def test_first_release_counts_everything_as_added(ic):
    r = ic.compare(None, ic.parse_manifest(NEW))
    assert r.old_tag is None and len(r.added) == 4 and not r.removed and r.unchanged == 0
    assert "(no previous release)" in ic.render_text(r)


def test_text_and_markdown_rendering(ic):
    r = ic.compare(ic.parse_manifest(OLD), ic.parse_manifest(NEW))
    text = ic.render_text(r)
    assert text.splitlines()[1] == "1 changed, 2 added, 2 removed, 1 unchanged"
    assert "  SRC-A  https://a.test/2" in text and "New sources: SRC-NEW" in text
    md = ic.render_markdown(r)
    assert md.startswith("### Index changes since `index-2026-12-07`")
    assert "| changed | `SRC-A` | https://a.test/2 |" in md
    assert "| removed | `SRC-OLD` | https://old.test/x |" in md


def test_markdown_escapes_pipes(ic):
    m = manifest("n", {"S": {"https://x.test/?a=1|2": "h"}})
    md = ic.render_markdown(ic.compare(None, ic.parse_manifest(m)))
    assert "https://x.test/?a=1\\|2" in md


def test_cli_json_output(ic, tmp_path, capsys):
    old, new = write(tmp_path / "old.json", OLD), write(tmp_path / "new.json", NEW)
    assert ic.main(["--old", str(old), "--new", str(new), "--format", "json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["counts"] == {"added": 2, "removed": 2, "changed": 1, "unchanged": 1}
    assert out["changed"] == [{"source_id": "SRC-A", "url": "https://a.test/2"}]


def test_cli_missing_old_file_is_first_release(ic, tmp_path, capsys):
    new = write(tmp_path / "new.json", NEW)
    assert ic.main(["--old", str(tmp_path / "absent.json"), "--new", str(new)]) == 0
    captured = capsys.readouterr()
    assert "4 added" in captured.out and "not found" in captured.err


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        json.dumps({"tag": "x"}),
        json.dumps({"sources": [{"documents": []}]}),
        json.dumps({"sources": [{"id": "S", "documents": [{"sha256": "h"}]}]}),
    ],
)
def test_cli_bad_manifest_exits_2(ic, tmp_path, capsys, content):
    bad = tmp_path / "bad.json"
    bad.write_text(content, encoding="utf-8")
    assert ic.main(["--new", str(bad)]) == 2
    assert capsys.readouterr().err.startswith("error:")


def test_cli_missing_new_file_exits_2(ic, tmp_path):
    assert ic.main(["--new", str(tmp_path / "absent.json")]) == 2


def _index(tmp_path: Path, name: str, pages: dict[str, str]) -> Path:
    path = tmp_path / f"{name}.db"
    conn = db.connect(path, create=True)
    src = make_source()
    add_source(conn, src)
    for url, fixture in pages.items():
        add_html(conn, src, url, fixture_text(fixture), tmp_path / name)
    conn.execute(  # meet release_index.py's 100-chunk floor
        "INSERT INTO chunks (document_id, text) SELECT 1, 'x' FROM "
        "(WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<150) "
        "SELECT i FROM n)"
    )
    conn.commit()
    conn.close()
    return path


def test_end_to_end_with_release_index_manifests(ic, tmp_path, capsys):
    """Two real index DBs -> release_index.py manifests -> change report."""
    rel = load("release_index")
    old_pages = {
        "https://example.test/a": "calendar.html",
        "https://example.test/b": "calendar.html",
    }
    old_db = _index(tmp_path, "old", old_pages)
    a_text = fixture_text("calendar.html")
    other = next(p.name for p in sorted(FIXTURES.glob("*.html")) if fixture_text(p.name) != a_text)
    new_db = _index(
        tmp_path,
        "new",
        {"https://example.test/a": other, "https://example.test/c": "calendar.html"},
    )
    for name, path in (("old", old_db), ("new", new_db)):
        assert rel.main(["--db", str(path), "--out", str(tmp_path / f"out-{name}")]) == 0
    capsys.readouterr()
    args = ["--old", str(tmp_path / "out-old" / "manifest.json")]
    args += ["--new", str(tmp_path / "out-new" / "manifest.json"), "--format", "json"]
    assert ic.main(args) == 0
    counts = json.loads(capsys.readouterr().out)["counts"]
    assert counts == {"added": 1, "removed": 1, "changed": 1, "unchanged": 0}
