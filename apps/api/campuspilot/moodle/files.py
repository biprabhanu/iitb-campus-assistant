"""Download the student's own Moodle course files into a folder they pick (roadmap D3).

Local mode only (the router is not mounted in hosted mode) and off by default
(`MOODLE_FILES_ENABLED`). Read-only: the only Moodle calls are `core_course_get_contents`
(already on the client's allowlist) and plain GETs of the file links it returns.

Rules (CONTRACT §13):
- Needs a web-service token. A calendar link cannot download files.
- Only https links on the Moodle host under `/webservice/pluginfile.php/` are fetched, and
  redirects are not followed.
- One file at a time, at least `MOODLE_DOWNLOAD_INTERVAL_S` apart; one download job at a time.
- A per-file size cap. Bytes go to a hidden temporary file that is renamed only when the
  download is complete, so a cut download leaves nothing behind.
- Every path is built from cleaned names and checked to stay inside the chosen folder.
- Never overwrites: the same size already there is "skipped"; a different file with the same
  name is saved as "name (2).ext".
- Nothing here goes to a model, and no message carries a URL, a path outside the folder or the
  token.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import tempfile
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path, PurePath
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from campuspilot.config import REPO_ROOT, get_settings
from campuspilot.moodle.client import MoodleClient, _friendly_error
from campuspilot.moodle.errors import MoodleError
from campuspilot.moodle.tools import _find_course, _rest_courses, resolve_source
from campuspilot.schemas.moodle_files import (
    MAX_FILES_PER_REQUEST,
    CourseFile,
    CourseFilesOutput,
    DownloadFilesOutput,
    DownloadFilesRequest,
    DownloadItem,
)
from campuspilot.schemas.tools import Course

CALENDAR_CANNOT_DOWNLOAD = (
    "Downloading course files needs a Moodle web-service token. "
    "A calendar link can't download files."
)
NO_COURSE = "No enrolled course with that short name was found."
TOO_LARGE = "This file is larger than the size limit (MOODLE_DOWNLOAD_MAX_MB), so it was skipped."
PLUGINFILE_PATH = "/webservice/pluginfile.php/"
MAX_NAME = 120
MAX_SAME_NAME = 50

_BAD_CHARS = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}

_LOCK = asyncio.Lock()
_STATE = {"last_request": 0.0}  # monotonic time of the last file request


class DownloadError(Exception):
    """A problem with the request itself (folder, busy, course). Friendly, no secrets."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# ---------- listing ----------


def _int(value: Any) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def file_id(course_id: int, url: str) -> str:
    return hashlib.sha256(f"{course_id}|{url.split('?')[0]}".encode()).hexdigest()[:16]


def to_files(course_id: int, rows: list[dict[str, Any]]) -> list[tuple[CourseFile, str]]:
    """Every `type: file` entry of every module, with its Moodle URL (kept server-side)."""
    result: list[tuple[CourseFile, str]] = []
    seen: set[str] = set()
    for section in rows if isinstance(rows, list) else []:
        for module in section.get("modules") or []:
            for item in module.get("contents") or []:
                url = item.get("fileurl")
                if item.get("type") != "file" or not isinstance(url, str):
                    continue
                if not item.get("filename"):
                    continue
                fid = file_id(course_id, url)
                if fid in seen:
                    continue
                seen.add(fid)
                modified = _int(item.get("timemodified"))
                record = CourseFile(
                    id=fid,
                    section=str(section.get("name") or ""),
                    module=str(module.get("name") or ""),
                    filename=str(item["filename"]),
                    folder=str(item.get("filepath") or "/").strip("/"),
                    size=_int(item.get("filesize")),
                    mimetype=item.get("mimetype") or None,
                    modified_at=datetime.fromtimestamp(modified, UTC) if modified else None,
                )
                result.append((record, url))
    return result


async def _course_and_files(
    client: MoodleClient, code: str
) -> tuple[Course | None, list[tuple[CourseFile, str]]]:
    course = _find_course(await _rest_courses(client), code)
    if course is None:
        return None, []
    return course, to_files(course.id, await client.course_contents(course.id))


async def list_course_files(course_code: str) -> CourseFilesOutput:
    source = resolve_source()
    if source.mode == "demo":
        return CourseFilesOutput(mode="demo", demo=True, note="Demo mode has no course files.")
    if source.mode == "ical":
        return CourseFilesOutput(mode="ical", note=CALENDAR_CANNOT_DOWNLOAD)
    course, files = await _course_and_files(MoodleClient(source.secret), course_code)
    return CourseFilesOutput(
        course=course, files=[f for f, _ in files], mode="rest", note="" if course else NO_COURSE
    )


# ---------- names and paths ----------


def safe_name(raw: str, fallback: str = "file") -> str:
    """One path component that is safe on Linux, macOS and Windows."""
    name = _BAD_CHARS.sub("_", unicodedata.normalize("NFC", raw))
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        return fallback
    if name.split(".")[0].upper() in _RESERVED:
        name = "_" + name
    if len(name) > MAX_NAME:
        suffix = PurePath(name).suffix
        suffix = suffix if len(suffix) <= 16 else ""
        name = name[: MAX_NAME - len(suffix)].rstrip(" .") + suffix
    return name


def _inside(path: Path, root: Path) -> bool:
    return Path(os.path.realpath(path)).is_relative_to(root)


def check_dest(raw: str) -> Path:
    path = Path(raw.strip()).expanduser()
    if not path.is_absolute():
        raise DownloadError(400, "BAD_REQUEST", "Choose a full folder path, not a relative one.")
    if not path.is_dir():
        raise DownloadError(400, "BAD_REQUEST", "That folder does not exist. Create it first.")
    if not os.access(path, os.W_OK):
        raise DownloadError(400, "BAD_REQUEST", "CampusPilot can't write to that folder.")
    real = Path(os.path.realpath(path))
    if real.is_relative_to(Path(os.path.realpath(REPO_ROOT))):
        raise DownloadError(
            400,
            "BAD_REQUEST",
            "Choose a folder outside the CampusPilot project, so course files can't end up in Git.",
        )
    return real


def _target_dir(dest: Path, course: Course, f: CourseFile) -> Path:
    parts = [safe_name(course.short_name, "course"), safe_name(f.section, "section")]
    parts += [safe_name(p, "folder") for p in f.folder.split("/") if p.strip(" .")]
    target = dest.joinpath(*parts)
    if not _inside(target, dest):
        raise ValueError("outside")
    target.mkdir(parents=True, exist_ok=True)
    if not _inside(target, dest):  # a symlink inside the folder pointing elsewhere
        raise ValueError("outside")
    return target


def _pick_target(folder: Path, name: str, size: int) -> tuple[Path, bool] | None:
    """(path, already_there). Never an existing file with different content."""
    stem, suffix = PurePath(name).stem, PurePath(name).suffix
    for n in range(1, MAX_SAME_NAME + 1):
        path = folder / (name if n == 1 else f"{stem} ({n}){suffix}")
        if not path.exists():
            return path, False
        if size and path.is_file() and path.stat().st_size == size:
            return path, True
    return None


# ---------- fetching ----------


def allowed_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == urlsplit(get_settings().moodle_base_url).hostname
        and port in (None, 443)
        and parts.username is None
        and parts.password is None
        and parts.path.startswith(PLUGINFILE_PATH)
    )


def with_token(url: str, token: str) -> str:
    """Moodle's file links take the token as a query field; keep the other fields."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "token"]
    return urlunsplit(parts._replace(query=urlencode([*query, ("token", token)])))


async def _wait_turn() -> None:
    gap = get_settings().moodle_download_interval_s - (time.monotonic() - _STATE["last_request"])
    if gap > 0:
        await asyncio.sleep(gap)
    _STATE["last_request"] = time.monotonic()


def _moodle_error_in(body: bytes) -> str | None:
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if isinstance(data, dict) and ("exception" in data or "errorcode" in data):
        return _friendly_error(str(data.get("errorcode", ""))).message
    return None


async def _fetch(http: httpx.AsyncClient, url: str, fd: int, max_bytes: int) -> str | None:
    """Stream one file into the open temp file `fd`. Returns an error message, or None."""
    with os.fdopen(fd, "wb") as out:
        try:
            async with http.stream("GET", url) as response:
                if 300 <= response.status_code < 400:
                    return "Moodle redirected this download (the token may have expired)."
                if response.status_code != 200:
                    return f"Moodle answered HTTP {response.status_code} for this file."
                length = response.headers.get("content-length", "")
                if length.isdigit() and int(length) > max_bytes:
                    return TOO_LARGE
                # Moodle reports a bad token as HTTP 200 with a small JSON body.
                is_json = response.headers.get("content-type", "").startswith("application/json")
                head = bytearray()
                written = 0
                async for chunk in response.aiter_bytes():
                    written += len(chunk)
                    if written > max_bytes:
                        return TOO_LARGE
                    if is_json and len(head) < 65536:
                        head += chunk
                    out.write(chunk)
        except httpx.TimeoutException:
            return "Moodle took too long to send this file."
        except httpx.HTTPError:
            return "Could not reach Moodle for this file."
        except OSError:
            return "Could not write this file to the folder."
    return _moodle_error_in(bytes(head)) if is_json and written < 65536 else None


async def _download_one(
    http: httpx.AsyncClient,
    f: CourseFile,
    url: str,
    token: str,
    dest: Path,
    course: Course,
    max_bytes: int,
) -> DownloadItem:
    def failed(message: str) -> DownloadItem:
        return DownloadItem(id=f.id, filename=f.filename, status="failed", message=message)

    if not allowed_url(url):
        return failed("This is not a Moodle file link, so it was not fetched.")
    if f.size > max_bytes:
        return failed(TOO_LARGE)
    try:
        folder = _target_dir(dest, course, f)
        picked = _pick_target(folder, safe_name(f.filename), f.size)
    except (ValueError, OSError):
        return failed("Could not make a safe place for this file in the folder.")
    if picked is None:
        return failed("Too many files with this name are already in the folder.")
    path, already = picked
    relative = path.relative_to(dest).as_posix()
    if already:
        return DownloadItem(
            id=f.id, filename=f.filename, status="skipped", path=relative, message="Already there."
        )
    await _wait_turn()
    fd, temp_name = tempfile.mkstemp(dir=folder, prefix=".campuspilot-", suffix=".part")
    error = await _fetch(http, with_token(url, token), fd, max_bytes)
    if error is None:
        try:
            os.replace(temp_name, path)
        except OSError:
            error = "Could not write this file to the folder."
    if error is not None:
        with contextlib.suppress(OSError):
            os.unlink(temp_name)
        return failed(error)
    return DownloadItem(id=f.id, filename=f.filename, status="saved", path=relative)


def _choose(
    files: list[tuple[CourseFile, str]], wanted: list[str] | None
) -> tuple[list[tuple[CourseFile, str]], list[DownloadItem]]:
    if wanted is None:
        return files[:MAX_FILES_PER_REQUEST], []
    by_id = {f.id: (f, url) for f, url in files}
    chosen, missing = [], []
    for fid in dict.fromkeys(wanted):
        if fid in by_id:
            chosen.append(by_id[fid])
        else:
            missing.append(
                DownloadItem(
                    id=fid[:32],
                    filename="",
                    status="failed",
                    message="This file is not in the course any more.",
                )
            )
    return chosen, missing


async def download_course_files(req: DownloadFilesRequest) -> DownloadFilesOutput:
    dest = check_dest(req.dest_dir)
    source = resolve_source()
    if source.mode != "rest":
        raise MoodleError("not_configured", CALENDAR_CANNOT_DOWNLOAD)
    if _LOCK.locked():
        raise DownloadError(409, "BUSY", "A download is already running. Wait for it to finish.")
    settings = get_settings()
    max_bytes = settings.moodle_download_max_mb * 1024 * 1024
    async with _LOCK:
        course, files = await _course_and_files(MoodleClient(source.secret), req.course_code)
        if course is None:
            raise DownloadError(404, "NOT_FOUND", NO_COURSE)
        chosen, items = _choose(files, req.file_ids)
        async with httpx.AsyncClient(
            timeout=settings.moodle_download_timeout_s, follow_redirects=False
        ) as http:
            for f, url in chosen:
                item = await _download_one(http, f, url, source.secret, dest, course, max_bytes)
                items.append(item)
    return DownloadFilesOutput(
        course_code=course.short_name,
        saved=sum(i.status == "saved" for i in items),
        skipped=sum(i.status == "skipped" for i in items),
        failed=sum(i.status == "failed" for i in items),
        items=items,
    )
