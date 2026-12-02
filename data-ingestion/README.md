# Data ingestion

Source connectors: services that read SolTech's conversation and booking sources and write what they read,
unchanged, to the `bronze` schema (plus each message's initial resolution in `app`). Each source gets its
own folder, laid out the same way, following the Glynac extraction services this design is modeled on.

| Connector | Reads | Status |
|---|---|---|
| [`google-workspace/`](google-workspace/README.md) | Gmail (Phase 1) and Google Calendar (SolTech bookings: web app → Calendly → Google Calendar) | Gmail scans through the [master's scan API](google-workspace/google-workspace-master-service/README.md) (SNX-70) and the [mock Google server](google-workspace/google-workspace-mock-server/README.md) (SNX-69) in place; Calendar extraction through the same scan API (SNX-72), pending the live check on SolTech's account |
| `facebook/`, `viber/` | Facebook Page and Viber conversations | Out of scope for this delivery (November 28, 2026); the layout leaves room for them |

Connectors never build silver. They write bronze; the [data platform](../data-platform/README.md) orchestrates
them over HTTP (never by importing their code) and builds silver with dbt. Table structure is owned by the API's Alembic migrations
([docs/database.md](../docs/database.md)).
