# GameOps

GameOps is a self-hosted Discord bot for gaming communities. It checks your servers every 30 seconds and keeps one status message up to date, so players can see what’s down before opening a ticket.

When several players report the same login problem, GameOps groups their reports by service and category. Staff can claim the incident, raise its priority and post updates from Discord. Players see the status while report details stay private.

Runs on Python 3.11+ and SQLite. No paid services required.

**1.0.0rc1** · Release candidate. Test in a private guild before rollout.

## Quick start

Create a dedicated app in the [Discord Developer Portal](https://discord.com/developers/applications). Install it with the bot and applications.commands scopes. In a standard text channel grant View Channel, Send Messages, Embed Links and Read Message History. No privileged intents or administrator permissions are needed. Startup sync replaces this app's guild commands.

Copy `.env.example` to `.env`. Set DISCORD_TOKEN, GUILD_ID, STATUS_CHANNEL_ID and SERVICES. Use Discord Developer Mode to copy IDs. Keep the token private. Optional STAFF_ROLE_ID grants incident management alongside Manage Server. Optional ALERT_CHANNEL_ID receives batched incident changes in a separate text channel with the same bot permissions.

**Docker Compose** — run `docker compose up -d --build`. Inspect logs with `docker compose logs -f`. SQLite lives in the gameops-data volume. Use addresses reachable from inside the container. Loopback inside Docker points to the container itself.

**Local PowerShell**

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install ".[dev]"
.venv\Scripts\python -m gameops
```

On Linux use .venv/bin/python. Run from a persistent writable directory with one process per gameops.db. Stop before backing up the database. To roll back, restore the matching database backup and previous code together. Never commit .env, logs or player data.

## Checks

SERVICES maps 1–12 stable names to trusted endpoints. A plain URL performs an HTTP GET and expects 2xx without redirects. Replace all samples.

```dotenv
SERVICES='{"FiveM":{"type":"fivem","url":"http://game:30120/info.json"},"RAGE":{"type":"ragemp","url":"http://bridge:9000/health"},"Login":{"type":"tcp","url":"tcp://auth:443"}}'
```

| Type | Success condition |
| --- | --- |
| http | HTTP 2xx |
| fivem, redm | 2xx JSON with a vars object |
| ragemp, altv | Operator-provided HTTP bridge returning {"online":true} |
| tcp | TCP connection accepted |

Game JSON is limited to 64 KiB. The RAGE:MP and alt:V checks require your own status feed. None of these checks prove a player can join. Add custom checks in gameops/checks.py. Only configure trusted URLs. Renaming a service hides its previous records. Reusing a name continues its history.

Checks run every 30 seconds with a five-second timeout. Three consecutive failures open an incident. Two consecutive successes close it. Check the last update time if the bot goes offline. Optional announcements replay stored events on first use per channel and may repeat after a crash.

## Discord

- The persistent status message shows service checks and up to five recent open incidents. Status, Incidents and Statistics buttons return private replies. Select a row from the incident menu to open its details.
- Use `/status`, `/stats`, `/incident list [page]` and `/incident view number`. Staff can assign themselves, change status, escalate, review reports or resolve from the detail card.
- `/report service topic description` groups reports with the latest open incident for that service and category. Connectivity prefers a monitored outage. A new report opens a P4 reported incident. Its category and count are public to channel viewers. Only staff see report text and authors. Reports and Discord IDs persist in SQLite. Restrict file access and establish a community retention policy.
- Staff commands under `/incident` include create, assign, update, escalate, resolve, reports and timeline. Priority rises toward P1. Monitored outages close automatically. Staff may close other incidents manually.
- All actions require status channel visibility and share a four-second per-user cooldown. Management controls expire after five minutes. Reopen the incident to refresh them.

## Integrations

Disabled until API_TOKEN contains at least 32 random ASCII characters. Generate one locally with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Use a separate secret from Discord. Default address is 127.0.0.1:8080. Compose publishes only to host loopback. Use a trusted network and a TLS reverse proxy for remote clients. All requests need an Authorization bearer header. The shared limit is 120 requests per minute including failures. JSON payloads must be smaller than 8 KiB.

```sh
curl -H "Authorization: Bearer $API_TOKEN" -H "Content-Type: application/json" \
  -d '{"service":"FiveM","id":"probe-1","status":"down"}' \
  http://127.0.0.1:8080/webhook
```

| Endpoint | Contract |
| --- | --- |
| GET /stats | Total, active, resolved and mean resolution seconds |
| GET /incidents?offset=0 | Up to 12 incidents, active first, no report bodies |
| POST /webhook | Send down or up with the same service and stable monitor id. Repeated down while open returns the same incident. Deliver in order. |
| POST /tickets | Send service, globally unique ticket id, body (1–500 characters) and optional topic. Repeated IDs return the existing incident. |

Both POST endpoints accept topic values Connectivity (default), Performance, Gameplay or Other. IDs are strings up to 100 characters. Responses contain an incident number or null for an unmatched recovery. External alerts are separate from local probes.

## Verification

Run `python -m pytest -q`, `ruff check gameops tests` and `ruff format --check gameops tests`. CI also builds the Docker image. Test a controlled 503 followed by 200 in a staging guild, verify only one panel survives restart and check permissions with a non-staff account. SQLite is the supported backend. PostgreSQL deployment has not been validated.
