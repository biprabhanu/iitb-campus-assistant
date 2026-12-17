"""Moodle course-file download (roadmap D3). Offline: respx fakes Moodle, files go to tmp_path."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from campuspilot.config import REPO_ROOT, get_settings
from campuspilot.main import create_app
from campuspilot.moodle import client as client_module
from campuspilot.moodle import files
from campuspilot.moodle.errors import MoodleError
from campuspilot.schemas.moodle_files import DownloadFilesRequest
from tests.moodle_helpers import BASE, COURSES, FAKE_ICAL_URL, FAKE_TOKEN, SITE_INFO, mock_rest

FILE_BASE = f"{BASE}/webservice/pluginfile.php"
PDF_URL = f"{FILE_BASE}/77/mod_resource/content/1/lecture1.pdf?forcedownload=1"
CSV_URL = f"{FILE_BASE}/78/mod_folder/content/0/lab%201/data.csv?forcedownload=1"
BODIES = {
    "/webservice/pluginfile.php/77/mod_resource/content/1/lecture1.pdf": b"%PDF-1.4 fake slides",
    "/webservice/pluginfile.php/78/mod_folder/content/0/lab%201/data.csv": b"a,b\n1,2\n",
}
CONFIRM = {"X-CampusPilot-Confirm": "yes"}


def entry(filename: str, url: str, size: int, filepath: str = "/") -> dict:
    return {
        "type": "file",
        "filename": filename,
        "filepath": filepath,
        "filesize": size,
        "fileurl": url,
        "timemodified": 1765000000,
        "mimetype": "application/octet-stream",
    }


def contents(*modules: dict, section: str = "Week 1") -> list[dict]:
    return [{"name": section, "modules": list(modules)}]


def standard_contents() -> list[dict]:
    pdf, csv = BODIES.values()
    return contents(
        {"name": "Lecture 1 slides", "contents": [entry("lecture1.pdf", PDF_URL, len(pdf))]},
        {"name": "Reading list", "contents": [{"type": "url", "fileurl": "https://example.com/r"}]},
        {"name": "Lab files", "contents": [entry("data.csv", CSV_URL, len(csv), "/lab 1/")]},
    )


def mock_moodle(router: respx.MockRouter, rows: list[dict], file_handler=None) -> respx.Route:
    mock_rest(
        router,
        {
            "core_webservice_get_site_info": SITE_INFO,
            "core_enrol_get_users_courses": COURSES,
            "core_course_get_contents": rows,
        },
    )

    def serve(request: httpx.Request) -> httpx.Response:
        body = BODIES.get(request.url.raw_path.decode().split("?")[0])
        return httpx.Response(200, content=body) if body else httpx.Response(404)

    return router.get(url__startswith=FILE_BASE).mock(side_effect=file_handler or serve)


def _env(monkeypatch, **env: str) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _rest_mode(monkeypatch):
    _env(monkeypatch, MOODLE_TOKEN=FAKE_TOKEN, MOODLE_DOWNLOAD_INTERVAL_S="0")
    client_module.clear_cache()
    files._STATE["last_request"] = 0.0
    yield
    client_module.clear_cache()


def request(dest, **kw) -> DownloadFilesRequest:
    return DownloadFilesRequest(course_code="ie624", dest_dir=str(dest), **kw)


def all_files(root) -> list[str]:
    # POSIX separators on every OS, like the paths the API reports (Windows CI caught this)
    return sorted(
        Path(os.path.relpath(os.path.join(d, n), root)).as_posix()
        for d, _, names in os.walk(root)
        for n in names
    )


# ---------- listing ----------


async def test_lists_only_file_entries_and_hides_the_links():
    with respx.mock as router:
        mock_moodle(router, standard_contents())
        out = await files.list_course_files("ie624")
    assert out.mode == "rest" and out.course and out.course.short_name == "IE624"
    assert [(f.filename, f.section, f.module, f.folder) for f in out.files] == [
        ("lecture1.pdf", "Week 1", "Lecture 1 slides", ""),
        ("data.csv", "Week 1", "Lab files", "lab 1"),
    ]
    assert out.files[0].id == files.file_id(11, PDF_URL) and out.files[0].size == 20
    assert out.files[0].modified_at is not None
    assert "pluginfile" not in out.model_dump_json() and FAKE_TOKEN not in out.model_dump_json()


async def test_listing_without_a_token_explains_and_calls_nothing(monkeypatch):
    monkeypatch.delenv("MOODLE_TOKEN")
    _env(monkeypatch)
    with respx.mock:  # any request would fail: no routes
        demo = await files.list_course_files("IE624")
        _env(monkeypatch, MOODLE_ICAL_URL=FAKE_ICAL_URL)
        ical = await files.list_course_files("IE624")
    assert demo.demo and not demo.files
    assert ical.mode == "ical" and "token" in ical.note and not ical.files


async def test_unknown_course_is_a_note_when_listing_and_an_error_when_downloading(tmp_path):
    with respx.mock as router:
        mock_moodle(router, standard_contents())
        out = await files.list_course_files("XX999")
        with pytest.raises(files.DownloadError) as err:
            await files.download_course_files(
                DownloadFilesRequest(course_code="XX999", dest_dir=str(tmp_path))
            )
    assert out.course is None and out.note == files.NO_COURSE
    assert err.value.status == 404


# ---------- downloading ----------


async def test_download_saves_every_file_inside_the_chosen_folder(tmp_path):
    with respx.mock as router:
        route = mock_moodle(router, standard_contents())
        out = await files.download_course_files(request(tmp_path))
    assert (out.saved, out.skipped, out.failed) == (2, 0, 0)
    assert [i.path for i in out.items] == [
        "IE624/Week 1/lecture1.pdf",
        "IE624/Week 1/lab 1/data.csv",
    ]
    assert (tmp_path / "IE624/Week 1/lecture1.pdf").read_bytes() == b"%PDF-1.4 fake slides"
    assert (tmp_path / "IE624/Week 1/lab 1/data.csv").read_bytes() == b"a,b\n1,2\n"
    assert all_files(tmp_path) == ["IE624/Week 1/lab 1/data.csv", "IE624/Week 1/lecture1.pdf"]
    query = parse_qs(urlsplit(str(route.calls[0].request.url)).query)
    assert query == {"forcedownload": ["1"], "token": [FAKE_TOKEN]}
    assert FAKE_TOKEN not in out.model_dump_json() and str(tmp_path) not in out.model_dump_json()


async def test_a_second_run_skips_and_a_changed_file_is_never_overwritten(tmp_path):
    with respx.mock as router:
        route = mock_moodle(router, standard_contents())
        await files.download_course_files(request(tmp_path))
        again = await files.download_course_files(request(tmp_path))
        assert route.call_count == 2  # the second run fetched nothing
        mine = tmp_path / "IE624/Week 1/lecture1.pdf"
        mine.write_bytes(b"my own annotated copy, keep it")
        third = await files.download_course_files(request(tmp_path))
    assert (again.saved, again.skipped) == (0, 2)
    assert mine.read_bytes() == b"my own annotated copy, keep it"
    assert third.items[0].path == "IE624/Week 1/lecture1 (2).pdf" and third.saved == 1
    assert (tmp_path / "IE624/Week 1/lecture1 (2).pdf").read_bytes() == b"%PDF-1.4 fake slides"


async def test_hostile_names_cannot_leave_the_folder(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    url = f"{FILE_BASE}/77/mod_resource/content/1/lecture1.pdf"
    rows = contents(
        {"name": "x", "contents": [entry("../../evil.sh", url, 20, "/../../etc/")]},
        section="../..",
    )
    with respx.mock as router:
        mock_moodle(router, rows)
        out = await files.download_course_files(request(dest))
    assert out.saved == 1
    saved = out.items[0].path or ""
    assert ".." not in saved.split("/") and saved == "IE624/_/etc/_.._evil.sh"
    assert os.path.realpath(dest / saved).startswith(str(dest))
    assert sorted(os.listdir(tmp_path)) == ["dest"]


async def test_a_symlink_out_of_the_folder_is_refused(tmp_path):
    dest, outside = tmp_path / "dest", tmp_path / "outside"
    dest.mkdir()
    outside.mkdir()
    (dest / "IE624").symlink_to(outside, target_is_directory=True)
    with respx.mock as router:
        route = mock_moodle(router, standard_contents())
        out = await files.download_course_files(request(dest))
    assert out.failed == 2 and route.call_count == 0 and os.listdir(outside) == []


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/webservice/pluginfile.php/1/x.pdf",
        "http://moodle.iitb.ac.in/webservice/pluginfile.php/1/x.pdf",
        "https://moodle.iitb.ac.in:8443/webservice/pluginfile.php/1/x.pdf",
        "https://user@moodle.iitb.ac.in/webservice/pluginfile.php/1/x.pdf",
        "https://moodle.iitb.ac.in/mod/resource/view.php?id=5",
    ],
)
async def test_links_off_the_moodle_file_path_are_never_fetched(tmp_path, url):
    with respx.mock(assert_all_called=False) as router:
        route = mock_moodle(router, contents({"name": "m", "contents": [entry("x.pdf", url, 3)]}))
        catch_all = router.get(url__regex=r".*").mock(return_value=httpx.Response(200))
        out = await files.download_course_files(request(tmp_path))
    assert out.failed == 1 and "not a Moodle file link" in out.items[0].message
    assert route.call_count == 0 and catch_all.call_count == 0 and all_files(tmp_path) == []


class Chunks(httpx.AsyncByteStream):
    """1.5 MB in three chunks, sent without a content-length header."""

    async def __aiter__(self):
        for _ in range(3):
            yield b"x" * (512 * 1024)


async def test_size_cap_before_and_during_the_download(tmp_path, monkeypatch):
    _env(monkeypatch, MOODLE_DOWNLOAD_MAX_MB="1")
    big = f"{FILE_BASE}/80/big.mp4"
    liar = f"{FILE_BASE}/81/small.pdf"
    rows = contents(
        {"name": "Video", "contents": [entry("big.mp4", big, 2 * 1024 * 1024)]},
        {"name": "Liar", "contents": [entry("small.pdf", liar, 10)]},
    )

    def serve(request: httpx.Request) -> httpx.Response:
        assert "big.mp4" not in str(request.url)  # never requested: listed size is over the cap
        return httpx.Response(200, stream=Chunks())  # no content-length: caught while streaming

    with respx.mock as router:
        route = mock_moodle(router, rows, serve)
        out = await files.download_course_files(request(tmp_path))
    assert [i.status for i in out.items] == ["failed", "failed"]
    assert all(i.message == files.TOO_LARGE for i in out.items)
    assert route.call_count == 1
    assert all_files(tmp_path) == []  # no partial or temporary file left


@pytest.mark.parametrize(
    ("response", "saved", "message"),
    [
        (httpx.Response(200, json={"exception": "x", "errorcode": "invalidtoken"}), False, "token"),
        (httpx.Response(303, headers={"location": f"{BASE}/login/index.php"}), False, "redirect"),
        (httpx.Response(500), False, "HTTP 500"),
        (httpx.Response(200, json={"grades": [1, 2]}), True, ""),  # a real JSON course file
    ],
)
async def test_moodle_errors_leave_no_file(tmp_path, response, saved, message):
    url = f"{FILE_BASE}/90/notes.json"
    rows = contents({"name": "m", "contents": [entry("notes.json", url, 0)]})
    with respx.mock as router:
        mock_moodle(router, rows, lambda request: response)
        out = await files.download_course_files(request(tmp_path))
    assert (out.items[0].status == "saved") is saved
    assert message in out.items[0].message
    expected = ["IE624/Week 1/notes.json"] if saved else []
    assert all_files(tmp_path) == expected


async def test_network_failure_is_one_friendly_line(tmp_path):
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    with respx.mock as router:
        mock_moodle(router, standard_contents(), broken)
        out = await files.download_course_files(request(tmp_path))
    assert out.failed == 2 and out.items[0].message == "Could not reach Moodle for this file."
    assert all_files(tmp_path) == []


async def test_files_are_fetched_one_at_a_time_with_a_gap(tmp_path, monkeypatch):
    _env(monkeypatch, MOODLE_DOWNLOAD_INTERVAL_S="1.5")
    waits: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(files.asyncio, "sleep", fake_sleep)
    with respx.mock as router:
        mock_moodle(router, standard_contents())
        out = await files.download_course_files(request(tmp_path))
    assert out.saved == 2
    assert len(waits) == 1 and 1.4 < waits[0] <= 1.5


async def test_only_the_chosen_files_and_unknown_ids_are_reported(tmp_path):
    csv_id = files.file_id(11, CSV_URL)
    with respx.mock as router:
        route = mock_moodle(router, standard_contents())
        out = await files.download_course_files(
            request(tmp_path, file_ids=[csv_id, "nope", csv_id])
        )
    assert [(i.id, i.status) for i in out.items] == [("nope", "failed"), (csv_id, "saved")]
    assert route.call_count == 1


async def test_one_download_job_at_a_time(tmp_path):
    async with files._LOCK:
        with pytest.raises(files.DownloadError) as err:
            await files.download_course_files(request(tmp_path))
    assert err.value.status == 409 and err.value.code == "BUSY"


async def test_a_calendar_link_cannot_download(tmp_path, monkeypatch):
    monkeypatch.delenv("MOODLE_TOKEN")
    _env(monkeypatch, MOODLE_ICAL_URL=FAKE_ICAL_URL)
    with pytest.raises(MoodleError) as err:
        await files.download_course_files(request(tmp_path))
    assert (
        err.value.code == "not_configured" and err.value.message == files.CALENDAR_CANNOT_DOWNLOAD
    )


def test_bad_destinations_are_refused(tmp_path):
    a_file = tmp_path / "file.txt"
    a_file.write_text("x")
    for bad in ["relative/folder", str(tmp_path / "missing"), str(a_file), str(REPO_ROOT / "data")]:
        with pytest.raises(files.DownloadError) as err:
            files.check_dest(bad)
        assert err.value.status == 400 and bad not in err.value.message
    assert files.check_dest(str(tmp_path)) == tmp_path.resolve()


# ---------- small helpers ----------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Lecture 1.pdf", "Lecture 1.pdf"),
        ('a/b\\c:d*?"<>|.pdf', "a_b_c_d______.pdf"),
        ("..", "file"),
        ("  . spaced .  ", "spaced"),
        ("CON.txt", "_CON.txt"),
        ("lpt1", "_lpt1"),
        ("tab\there\x00.txt", "tab_here_.txt"),
        ("Café.pdf", "Café.pdf"),
    ],
)
def test_safe_name(raw, expected):
    assert files.safe_name(raw) == expected


def test_safe_name_keeps_the_extension_of_a_long_name():
    name = files.safe_name("x" * 300 + ".pdf")
    assert len(name) == files.MAX_NAME and name.endswith(".pdf")


def test_with_token_keeps_other_fields_and_replaces_an_old_token():
    url = files.with_token(f"{FILE_BASE}/1/a.pdf?forcedownload=1&token=old", "new")
    assert parse_qs(urlsplit(url).query) == {"forcedownload": ["1"], "token": ["new"]}


# ---------- endpoints ----------


def _client(monkeypatch, **env: str) -> TestClient:
    _env(monkeypatch, **env)
    return TestClient(create_app())


def test_endpoints_are_off_by_default(monkeypatch, tmp_path):
    client = _client(monkeypatch)
    body = {"course_code": "IE624", "dest_dir": str(tmp_path)}
    assert client.get("/v1/moodle/files", params={"course": "IE624"}).status_code == 404
    response = client.post("/v1/moodle/files/download", json=body, headers=CONFIRM)
    assert response.status_code == 404 and response.json()["code"] == "NOT_AVAILABLE"


def test_hosted_mode_has_no_file_routes(monkeypatch):
    client = _client(monkeypatch, DEPLOY_MODE="hosted", MOODLE_FILES_ENABLED="true")
    assert not [r for r in client.app.routes if "/v1/moodle/files" in getattr(r, "path", "")]


def test_download_needs_the_confirm_header(monkeypatch, tmp_path):
    client = _client(monkeypatch, MOODLE_FILES_ENABLED="true")
    body = {"course_code": "IE624", "dest_dir": str(tmp_path)}
    assert client.post("/v1/moodle/files/download", json=body).status_code == 403
    assert all_files(tmp_path) == []


def test_endpoints_list_and_download_without_leaking_the_token(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    client = _client(monkeypatch, MOODLE_FILES_ENABLED="true")
    body = {"course_code": "IE624", "dest_dir": str(tmp_path)}
    with respx.mock as router:
        mock_moodle(router, standard_contents())
        listed = client.get("/v1/moodle/files", params={"course": "IE624"})
        done = client.post("/v1/moodle/files/download", json=body, headers=CONFIRM)
    assert listed.status_code == 200 and len(listed.json()["files"]) == 2
    assert done.status_code == 200 and done.json()["saved"] == 2
    for text in (listed.text, done.text, caplog.text):
        assert FAKE_TOKEN not in text


def test_endpoint_maps_errors(monkeypatch, tmp_path):
    client = _client(monkeypatch, MOODLE_FILES_ENABLED="true")
    response = client.post(
        "/v1/moodle/files/download",
        json={"course_code": "IE624", "dest_dir": "relative"},
        headers=CONFIRM,
    )
    assert response.status_code == 400 and response.json()["code"] == "BAD_REQUEST"
    with respx.mock as router:
        mock_rest(router, {"core_webservice_get_site_info": {"errorcode": "invalidtoken"}})
        response = client.get("/v1/moodle/files", params={"course": "IE624"})
    assert response.status_code == 401 and response.json()["code"] == "AUTH_FAILED"
    assert json.dumps(response.json()).find(FAKE_TOKEN) == -1
