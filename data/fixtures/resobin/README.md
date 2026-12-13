# ResoBin fixtures (roadmap C7)

Invented data for `CONNECTORS_DEMO=true` and the offline tests. Every review and resource says
"Demo" or "(fixture)"; none is a real review, student or file. One file per course code, holding
the `reviews` and `resources` payloads. The reviews use the paginated shape (`results`) and the
resources a bare list, so both shapes stay tested. Some rows are malformed on purpose (no id,
empty text, no title, not an object) and must be skipped; one review holds an injection attempt.

The field names follow the assumed ResoBin API (see `docs/CONTRACT.md` §13). They are not
checked against the live service yet.
