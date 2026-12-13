"""Moodle course-file endpoints (roadmap D3, CONTRACT §13).

Mounted only in local mode (see main.py), so these paths do not exist in hosted mode. Each one
also needs `MOODLE_FILES_ENABLED=true`. The download writes to the student's disk, so it uses
the same guards as the connector endpoints: the `X-CampusPilot-Confirm: yes` header (a custom
header forces a CORS preflight, and CORS allows only the local UI) and the rate limit.
Download is never a model tool: only a click in the app starts it.
"""

from __future__ import annotations

import importlib
from typing import Any

from fastapi import APIRouter, Depends, Query

from campuspilot.api.connectors import rate_limit, require_confirm
from campuspilot.api.errors import ApiError
from campuspilot.config import get_settings
from campuspilot.moodle.errors import MoodleError
from campuspilot.schemas.moodle_files import (
    CourseFilesOutput,
    DownloadFilesOutput,
    DownloadFilesRequest,
)

router = APIRouter()

# MoodleError code -> (HTTP status, API error code)
_HTTP = {
    "not_configured": (409, "NOT_CONNECTED"),
    "invalid_token": (401, "AUTH_FAILED"),
    "access_exception": (403, "NOT_AVAILABLE"),
    "timeout": (503, "UNREACHABLE"),
    "unavailable": (503, "UNREACHABLE"),
}


def _files() -> Any:
    return importlib.import_module("campuspilot.moodle.files")


def _require_on() -> None:
    if not get_settings().moodle_files_enabled:
        raise ApiError(404, "NOT_AVAILABLE", "Turn this on with MOODLE_FILES_ENABLED=true in .env.")


def _api_error(exc: MoodleError) -> ApiError:
    status, code = _HTTP.get(exc.code, (503, "UNREACHABLE"))
    return ApiError(status, code, exc.message)


@router.get("/v1/moodle/files", response_model=CourseFilesOutput)
async def course_files(course: str = Query(min_length=1, max_length=50)) -> Any:
    _require_on()
    try:
        return await _files().list_course_files(course)
    except MoodleError as exc:
        raise _api_error(exc) from None  # drop context: it may hold request details


@router.post(
    "/v1/moodle/files/download",
    response_model=DownloadFilesOutput,
    dependencies=[Depends(require_confirm), Depends(rate_limit)],
)
async def download_files(body: DownloadFilesRequest) -> Any:
    _require_on()
    module = _files()
    try:
        return await module.download_course_files(body)
    except MoodleError as exc:
        raise _api_error(exc) from None
    except module.DownloadError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None
