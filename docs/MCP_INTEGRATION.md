# MediKeep MCP Integration

MediKeep can be exposed to LLM-based chat UIs (Open WebUI, Claude,
Cursor, ...) through an MCP (Model Context Protocol) server. The server is
a standalone service that talks to the MediKeep REST API and registers its
endpoints as LLM tools — no changes to the MediKeep app itself.

- **Read tools** (search, list, profile) are always available.
- **Write tools** (`add_medication`, `add_vital`, `add_symptom`, `add_condition`,
  `add_allergy`, `add_immunization`, `add_lab_result`, `add_encounter`,
  `add_treatment`, `add_procedure`, `log_symptom_occurrence`) are only
  registered when the server is started with `MCP_ALLOW_WRITE=true`.
- **There are no delete tools in v1** — destructive operations must stay in
  the MediKeep UI.

## How it works

| Concern | Behavior |
| --- | --- |
| Auth | The MCP server holds the MediKeep credentials and auto-logs in (`POST /api/v1/auth/login`) on first use, re-logging in before the JWT expires (default lifetime 480 min) and once more on a 401. Chat UIs connect by URL only — no per-client secrets. |
| Two-factor auth | If the MediKeep account uses TOTP, set `MEDIKEEP_TOTP_SECRET` and the server completes the login non-interactively. Alternatively, raise `ACCESS_TOKEN_EXPIRE_MINUTES` in the app and use a static `MEDIKEEP_API_TOKEN`. |
| Writes | Off by default. Enable with `MCP_ALLOW_WRITE=true`. |
| Errors | API errors are returned to the LLM as tool errors; credentials/tokens are never included in logs or error messages. |

> **Tip:** consider creating a dedicated MediKeep account for the MCP
> service rather than reusing your own, so you can revoke it independently.

## Tools

### Read (always on)

| Tool | Description |
| --- | --- |
| `search_records` | Free-text search across all record types (or list all when `q` is omitted) |
| `get_patient_profile` | The user's **active** patient profile (the one whose records the read tools return); includes the `patient_id` needed by write tools |
| `list_accessible_patients` | All patients the user can view (self, family, shared), with id and permission level |
| `get_dashboard_stats` | Summary counts (medications, conditions, upcoming appointments, ...) |
| `get_recent_activity` | Recent medical activity for the user's active patient, newest first (max 50) |
| `list_medications` / `get_medication` | Medications, filterable by name/status |
| `list_conditions` | Diagnosed conditions, filterable by status |
| `list_allergies` | Allergies, filterable by allergen/severity/status |
| `list_immunizations` | Vaccines, filterable by vaccine name |
| `list_procedures` | Procedures, filterable by status |
| `list_treatments` | Treatments, filterable by condition/status |
| `list_encounters` | Clinical encounters/visits |
| `list_practitioners` | The account's doctors/specialists/clinics (user-level, no `patient_id`) |
| `list_lab_results` / `get_lab_result` | Lab tests and panels; the detail tool includes attached files |
| `get_lab_components` / `search_lab_components` | The measured values inside lab results (e.g. hemoglobin, serum iron) with units and reference ranges; search finds a measurement across all results |
| `list_vitals` | BP, heart rate, temperature, weight, SpO2, glucose, ... |
| `list_symptoms` | Symptom definitions |
| `list_symptom_occurrences` | The episode history of one symptom (when, severity, duration, triggers) |
| `list_injuries` | Injuries, filterable by status |
| `list_imaging_studies` | X-ray/CT/MRI/ultrasound studies |

### Write (only with `MCP_ALLOW_WRITE=true`)

`add_medication`, `add_vital`, `add_symptom`, `log_symptom_occurrence`,
`add_condition`, `add_allergy`, `add_immunization`, `add_lab_result`,
`add_encounter`, `add_treatment`, `add_procedure`.

### Pagination

MediKeep's list endpoints paginate with `skip`/`limit` and return no total
count. The MCP server therefore wraps every list result as
`{"items": [...], "count": <returned>, "has_more": <bool>}` — and adds a
`hint` with the next `skip` offset when `has_more` is true (a full page is
the only truncation signal the API gives). `count` is the number of records
*in this response*, not the total in the database; when an LLM needs the
complete list it must keep calling the tool with a larger `skip` until
`has_more` is false.

### Patient scoping

Read tools (`search_records`, all `list_*`, `search_lab_components`,
`get_recent_activity`) return the **active** patient's records by default.
Each of them also accepts an optional `patient_id`: pass an id from
`list_accessible_patients` to read another patient the account manages
(e.g. a family member) instead. The API enforces access — a `patient_id`
the account cannot view is rejected with an error. The id-based tools
(`get_medication`, `get_lab_result`, `get_lab_components`) need no scoping:
the record id identifies the patient's data and access is checked per
record.

## Running with Docker Compose (recommended)

The `docker/docker-compose.yml` already includes a `medikeep-mcp` service.

1. In `docker/.env` (or your shell environment), add the MediKeep account
   the MCP server should use:

   ```env
   MEDIKEEP_USERNAME=you@example.com
   MEDIKEEP_PASSWORD=your-password
   # Only if the account has TOTP 2FA enabled:
   # MEDIKEEP_TOTP_SECRET=JBSWY3DPEHPK3PXP
   # Or, instead of the above two: a pre-issued JWT
   # MEDIKEEP_API_TOKEN=eyJ...
   # Enable write tools (default: false, read-only)
   # MCP_ALLOW_WRITE=true
   # Host port for the MCP endpoint (default: 8090)
   # MCP_PORT_HOST=8090
   ```

2. Build and start:

   ```sh
   cd docker
   docker compose up -d --build medikeep-mcp
   ```

   The MCP endpoint is served at `http://<host>:8090/mcp`.

## Adding to an existing deployment

The MCP server is fully standalone: it only needs HTTP access to a running
MediKeep instance. Your app keeps running on whatever image it already uses —
no app upgrade, restart or data migration is required.

One caveat: the `medikeep-mcp` service in `docker/docker-compose.yml` is
**built from source** (build context is the repository root). So the
directory where you run `docker compose` must contain the `medikeep_mcp/`
folder — unless you use the prebuilt image instead (see below).

1. Make sure your checkout contains the MCP code (e.g. merge the
   `feat/mcp-server` branch, or check it out in the same directory).
2. Add the `medikeep-mcp` service from `docker/docker-compose.yml` to your
   existing compose file (or just use `docker/docker-compose.yml` as your
   file). Adjust `MEDIKEEP_BASE_URL` if your app service has a different
   name, and make sure both services share a network.
3. Set `MEDIKEEP_USERNAME` / `MEDIKEEP_PASSWORD` (plus
   `MEDIKEEP_TOTP_SECRET` if the account has 2FA) in your `.env`.
4. Build and start only the new service — the existing services are
   untouched:

   ```sh
   docker compose up -d --build medikeep-mcp
   ```

If you prefer not to touch the existing compose file at all, run the service
as a standalone container instead, pointing `MEDIKEEP_BASE_URL` at the app's
reachable URL (host-published port or LAN address).

## Using the prebuilt image (no source needed)

The repository's CI publishes a multi-arch image (linux/amd64 + linux/arm64)
to GHCR whenever a commit lands on `main` or a release is published. The
image name follows the repository owner: `ghcr.io/<owner>/medikeep-mcp`
(e.g. `ghcr.io/snowroot/medikeep-mcp` for the SnowRoot fork).

Anyone can run it without cloning the repository:

```sh
docker run -d --name medikeep-mcp \
  --restart unless-stopped \
  -p 8090:8080 \
  -e MEDIKEEP_BASE_URL=http://localhost:8000 \
  -e MEDIKEEP_USERNAME=you@example.com \
  -e MEDIKEEP_PASSWORD=your-password \
  ghcr.io/snowroot/medikeep-mcp:latest
```

In compose, replace the `build:` block of the `medikeep-mcp` service with
`image: ghcr.io/snowroot/medikeep-mcp:latest` (keep the same env vars,
ports and network). Since the package is public, no registry login is
required to pull it.

## Running standalone (without Docker)

```sh
cd medikeep_mcp
python -m venv .venv && .venv/bin/pip install -r requirements.txt

export MEDIKEEP_BASE_URL=http://localhost:8000   # or your MediKeep URL
export MEDIKEEP_USERNAME=you@example.com
export MEDIKEEP_PASSWORD=your-password
# export MEDIKEEP_TOTP_SECRET=...     # for TOTP 2FA accounts
# export MCP_ALLOW_WRITE=true         # enable write tools

.venv/bin/python -m medikeep_mcp.server            # http transport on :8080/mcp
.venv/bin/python -m medikeep_mcp.server --transport stdio   # or stdio
.venv/bin/python -m medikeep_mcp.server --port 8090         # custom port
```

## Configuration reference

| Variable | Default | Description |
| --- | --- | --- |
| `MEDIKEEP_BASE_URL` | `http://localhost:8000` | MediKeep base URL (in compose: `http://medikeep-app:8000`) |
| `MEDIKEEP_USERNAME` | — | Account for auto login (or use `MEDIKEEP_API_TOKEN`) |
| `MEDIKEEP_PASSWORD` | — | Account password |
| `MEDIKEEP_API_TOKEN` | — | Static JWT; skips login entirely and is never refreshed |
| `MEDIKEEP_TOTP_SECRET` | — | TOTP secret for 2FA accounts |
| `MCP_HOST` | `0.0.0.0` | Bind host (http transport) |
| `MCP_PORT` | `8080` | Bind port inside the container |
| `MCP_PORT_HOST` | `8090` | Host port published by compose |
| `MCP_ALLOW_WRITE` | `false` | Register the `add_*` write tools |
| `MCP_REQUEST_TIMEOUT` | `30` | Per-request HTTP timeout (seconds) |

## Connecting Open WebUI

1. Start Open WebUI and go to **Settings → Interfaces → MCP** (top-right
   Settings gear, then the *MCP* section) and click **Add New MCP Server**.
2. Configure:

   | Field | Value |
   | --- | --- |
   | Name | `MediKeep` |
   | Type | `Streamable HTTP` |
   | URL | `http://<host>:8090/mcp` |

   (If Open WebUI runs in Docker, use the Docker network hostname instead of
   `<host>`, e.g. `http://host.docker.internal:8090/mcp`, or run it on the
   same compose network.)

3. Click **Add Server**, then **Reload MCP Servers** if prompted. The MediKeep
   tools appear in the chat composer's tool picker and can be used by any
   model.

> **Security note:** anyone who can reach `:8090` can use the tools with the
> configured MediKeep account. Bind the port to a trusted interface or put a
> reverse proxy with authentication in front before exposing it beyond your
> LAN. With `MCP_ALLOW_WRITE=true`, the LLM can create records — keep it off
> unless you want that.

## Testing

Unit tests (no network needed; the HTTP layer is mocked):

```sh
pip install -r medikeep_mcp/requirements.txt pytest
pytest tests/test_mcp_tools.py -v
```

Manual smoke test against a running MediKeep:

```sh
# In one terminal
python -m medikeep_mcp.server --port 8090
# In another: verify the endpoint answers MCP requests
curl -s http://localhost:8090/mcp -X POST -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}'
```
