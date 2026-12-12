"""InstiApp public-data tools (roadmap C6): inputs and outputs.

InstiApp is the student-run app of the IIT Bombay Gymkhana. Only its public, no-login endpoints
are read (events, bodies, mess menus). Its data is student-body guidance: authority tier 2,
below the institute offices.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MessDay = Literal["today", "tomorrow", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


class _StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InstiEventsInput(_StrictInput):
    query: str | None = Field(default=None, max_length=200)
    days: int = Field(default=7, ge=1, le=30)
    limit: int = Field(default=5, ge=1, le=8)


class InstiBodyInput(_StrictInput):
    name: str = Field(min_length=1, max_length=120)


class InstiMessInput(_StrictInput):
    hostel: str = Field(min_length=1, max_length=40)
    day: MessDay = "today"


class InstiVenue(BaseModel):
    name: str
    short_name: str = ""


class InstiBodyRef(BaseModel):
    id: str
    str_id: str = ""
    name: str
    short_description: str = ""


class InstiEvent(BaseModel):
    id: str
    str_id: str = ""
    name: str
    description: str = ""
    start_time: str  # ISO 8601 with offset, as InstiApp sends it
    end_time: str | None = None
    all_day: bool = False
    venues: list[InstiVenue] = Field(default_factory=list)
    bodies: list[InstiBodyRef] = Field(default_factory=list)
    website_url: str | None = None


class InstiMenuDay(BaseModel):
    day: int  # 1 = Monday ... 7 = Sunday
    breakfast: str = ""
    lunch: str = ""
    snacks: str = ""
    dinner: str = ""


class InstiHostel(BaseModel):
    id: str
    name: str
    short_name: str = ""
    long_name: str = ""
    mess: list[InstiMenuDay] = Field(default_factory=list)


class _InstiOutput(BaseModel):
    fetched_at: str = ""  # ISO time the data was read from InstiApp (or the fixture)
    demo: bool = False  # True = fixture data, not live InstiApp
    note: str = ""


class InstiEventsOutput(_InstiOutput):
    events: list[InstiEvent] = Field(default_factory=list)


class InstiBodyOutput(_InstiOutput):
    bodies: list[InstiBodyRef] = Field(default_factory=list)


class InstiMessOutput(_InstiOutput):
    hostel: InstiHostel | None = None
    day: int | None = None
    day_name: str = ""
