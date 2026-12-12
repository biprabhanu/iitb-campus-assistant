"""InstiApp public data (roadmap C6): read-only, no login, tier 2 student-body guidance."""

from campuspilot.instiapp.client import InstiAppError
from campuspilot.instiapp.tools import instiapp_events, instiapp_find_body, instiapp_mess_menu

__all__ = ["InstiAppError", "instiapp_events", "instiapp_find_body", "instiapp_mess_menu"]
