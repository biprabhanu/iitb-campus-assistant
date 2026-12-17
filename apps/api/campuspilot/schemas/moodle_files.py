"""Moodle course-file download (roadmap D3, local mode only). See CONTRACT §13."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from campuspilot.schemas.tools import Course, MoodleMode

MAX_FILES_PER_REQUEST = 100


class CourseFile(BaseModel):
    """One file attached to a course module. The download URL is never sent to the browser."""

    id: str  # stable: a hash of the course id and the file's Moodle URL
    section: str
    module: str
    filename: str
    folder: str = ""  # Moodle's filepath inside a "folder" module, "" for "/"
    size: int = 0  # bytes, as Moodle reports it
    mimetype: str | None = None
    modified_at: datetime | None = None


class CourseFilesOutput(BaseModel):
    course: Course | None = None
    files: list[CourseFile] = Field(default_factory=list)
    mode: MoodleMode
    demo: bool = False
    note: str = ""


class DownloadFilesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    course_code: str = Field(min_length=1, max_length=50)
    # None = every file of the course (up to MAX_FILES_PER_REQUEST).
    file_ids: list[str] | None = Field(default=None, max_length=MAX_FILES_PER_REQUEST)
    # An existing folder on the student's own computer, chosen by them.
    dest_dir: str = Field(min_length=1, max_length=500)


class DownloadItem(BaseModel):
    id: str
    filename: str
    status: Literal["saved", "skipped", "failed"]
    path: str | None = None  # relative to dest_dir, "/" separated
    message: str = ""


class DownloadFilesOutput(BaseModel):
    course_code: str
    saved: int = 0
    skipped: int = 0
    failed: int = 0
    items: list[DownloadItem] = Field(default_factory=list)
