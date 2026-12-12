# InstiApp fixtures (roadmap C6)

Invented data in the shape of InstiApp's public `events`, `bodies` and `mess` endpoints. Every
name ends in "(fixture)" or starts with "Demo"; nothing here is a real announcement or menu.
Used by `apps/api/tests/test_instiapp.py` and served when `CONNECTORS_DEMO=true`. The dates are
fixed in December 2026, so the demo shows no upcoming events after that.

Some rows are malformed on purpose (no start time, no name, a day number of 9, a bare string)
to check that the parser skips them.
