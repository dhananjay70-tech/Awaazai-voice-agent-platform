# AwaazAI Backend

Platform backend for AwaazAI: authentication, agent configuration APIs, and the integration boundary to the separate `VoiceAgent/` service. **It contains no AI engine** (STT, LLM, TTS, RAG, LangGraph all live in `VoiceAgent/`).

**Stack:** FastAPI · Uvicorn · Pydantic Settings · SQLAlchemy 2 · Alembic · PostgreSQL (psycopg 3) · PyJWT + bcrypt · HTTPX · Pytest

## Setup (Windows PowerShell)

```powershell
cd C:\Users\niran\Desktop\AwaazAI\Backend

python -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
python -m pip install -r requirements-dev.txt

Copy-Item .env.example .env
# generate a JWT secret and paste it into .env as JWT_SECRET=...
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

## Run the tests

Tests use an in-memory SQLite database and a fake JWT secret. They need no PostgreSQL, no `.env` and no API keys.

```powershell
python -m pytest
```

## PostgreSQL

The server starts without a database (`/ready` then reports `database: not_configured` and database endpoints return 503). To use PostgreSQL:

**Local install:** install PostgreSQL, then in `psql`:

```sql
CREATE USER awaazai WITH PASSWORD 'choose-a-password';
CREATE DATABASE awaazai OWNER awaazai;
```

**Hosted (Neon, Supabase, Render, ...):** copy the connection string they give you.

Then set in `.env` either one URL or the separate parts:

```
DATABASE_URL=postgresql://awaazai:choose-a-password@localhost:5432/awaazai
# or POSTGRES_HOST / POSTGRES_PORT / POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_DB
```

### Schema isolation

All AwaazAI tables, and Alembic's `alembic_version` table, live in a dedicated PostgreSQL schema named **`awaazai`**, so the app can share a database (e.g. a Supabase project) with other projects without touching their `public` tables. The first migration runs `CREATE SCHEMA IF NOT EXISTS awaazai`. Downgrading drops AwaazAI's tables but leaves the empty schema in place. The database user needs `CREATE` privilege on the database for the first migration.

### Migrations

The app **never creates tables on startup**; Alembic does.

```powershell
alembic upgrade head                              # apply all migrations
alembic current                                   # show applied revision
alembic revision --autogenerate -m "describe change"   # after editing models, then review the file
alembic downgrade -1                              # undo the last migration
alembic upgrade head --sql                        # print the SQL instead of running it
```

## Run the server

```powershell
uvicorn app.main:app --reload --port 8000
```

Interactive docs: http://localhost:8000/docs (`/docs`, `/redoc` and `/openapi.json` are **disabled when `ENVIRONMENT=production`**).

## Configuration (`.env`)

| Variable | Default | Notes |
|---|---|---|
| `ENVIRONMENT` | `development` | `development`, `test` or `production`. Production **refuses to start** without `JWT_SECRET` or with `CORS_ORIGINS=*`. |
| `JWT_SECRET` | *(none)* | Required for register/login. Min 32 chars. No default on purpose. Without it those endpoints return 503. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | |
| `DATABASE_URL` or `POSTGRES_*` | *(none)* | See above. |
| `CORS_ORIGINS` | Vite dev server | Comma-separated. |
| `LOG_LEVEL` | `INFO` | |
| `VOICE_AGENT_BASE_URL` | *(none)* | Leave empty until VoiceAgent exists. |
| `VOICE_AGENT_TIMEOUT_SECONDS` | `5` | |
| `RATE_LIMIT_ENABLED` | `true` | See [Rate limiting](#rate-limiting). |
| `TRUSTED_PROXY_COUNT` | `0` | Number of reverse proxies **you control** in front of the app. `0` ignores `X-Forwarded-For`. |
| `RATE_LIMIT_REGISTER_MAX` / `_WINDOW_SECONDS` | `10` / `3600` | Register attempts per client IP. |
| `RATE_LIMIT_LOGIN_IP_MAX` / `_WINDOW_SECONDS` | `20` / `300` | Login attempts per client IP. |
| `RATE_LIMIT_LOGIN_EMAIL_MAX` / `_WINDOW_SECONDS` | `10` / `900` | Login attempts per email, from any IP. |
| `GEMINI_API_KEY` | *(none)* | Needed for the knowledge base (embeddings). See [Knowledge base](#knowledge-base-rag). |
| `EMBEDDING_MODEL`, `KNOWLEDGE_*`, `RATE_LIMIT_KNOWLEDGE_*` | see `.env.example` | Limits, chunking and the similarity floor. |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `5` / `5` | Connections per worker process = sum of both. Hosted poolers cap total clients (Supabase session mode: **15 for the whole project**, shared with your other apps), so keep this small and multiply by your worker count. |

`.env` is git-ignored. Never commit it.

## Endpoints

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/` | – | App info |
| GET | `/health` | – | **Liveness**: process is up (checks nothing else) |
| GET | `/ready` | – | **Readiness**: database + JWT config; `503` if not ready |
| POST | `/api/v1/auth/register` | – | Create account (`201`, `409` if email exists, `429` if rate limited) |
| POST | `/api/v1/auth/login` | – | Returns a bearer token (`401` bad credentials, `429` if rate limited) |
| GET | `/api/v1/users/me` | ✔ | Current user |
| POST | `/api/v1/agents` | ✔ | Create agent |
| GET | `/api/v1/agents?limit=50&offset=0` | ✔ | List **your** agents |
| GET | `/api/v1/agents/{id}` | ✔ | Get one of your agents |
| PATCH | `/api/v1/agents/{id}` | ✔ | Partial update |
| DELETE | `/api/v1/agents/{id}` | ✔ | Delete (`204`) |
| GET | `/api/v1/voice-agent/status` | ✔ | Is VoiceAgent reachable? Always `200`; body says `ok` / `not_configured` / `unavailable` / `timeout` |
| GET | `/api/v1/voice-agent/llm-status` | ✔ | Which AI providers VoiceAgent can fall back between, and which are cooling down (names and failure categories only; never keys). Always `200` |
| POST | `/api/v1/conversations` | ✔ | Register a voice session as a conversation (`201`; the same session again → `200`, same row) |
| POST | `/api/v1/conversations/{id}/messages` | ✔ | Save one message, idempotent on `client_key` (`201`; repeated key → `200`, `duplicate: true`; `409` if ended or full) |
| POST | `/api/v1/conversations/{id}/finalize` | ✔ | `in_progress` → `completed` / `failed` / `cancelled`, sets end time and duration (same status again is harmless; another status → `409`) |
| PUT | `/api/v1/conversations/{id}/summary` | ✔ | Store the generated summary and, only when the transcript shows one, the outcome |
| GET | `/api/v1/conversations` | ✔ | List yours: `q`, `agent_id`, `status`, `outcome` (or `none`), `date_from`, `date_to`, `sort=recent\|oldest\|duration`, `limit` (≤100), `offset` |
| GET | `/api/v1/conversations/stats` | ✔ | Totals by status / outcome, messages, average duration |
| GET | `/api/v1/conversations/{id}` | ✔ | One conversation with its messages, tool calls and workflow runs |
| GET | `/api/v1/conversations/{id}/export?format=json\|txt` | ✔ | Transcript as a downloadable file |
| DELETE | `/api/v1/conversations/{id}` | ✔ | Permanently delete a conversation and its messages (`204`) |

Errors always look like `{"error": {"code": "...", "message": "...", "details": ..., "request_id": "..."}}`. Another user's agent returns `404`, not `403`, so IDs cannot be probed.

## Example requests (PowerShell)

```powershell
$api = "http://localhost:8000/api/v1"

# register
Invoke-RestMethod -Method Post "$api/auth/register" -ContentType "application/json" `
  -Body '{"email":"me@example.com","password":"a-long-password","full_name":"Me"}'

# login -> token
$token = (Invoke-RestMethod -Method Post "$api/auth/login" -ContentType "application/json" `
  -Body '{"email":"me@example.com","password":"a-long-password"}').access_token
$h = @{ Authorization = "Bearer $token" }

# current user
Invoke-RestMethod "$api/users/me" -Headers $h

# create / list / get / update / delete an agent
$agent = Invoke-RestMethod -Method Post "$api/agents" -Headers $h -ContentType "application/json" -Body '{
  "name":"Support Bot","system_prompt":"You are a helpful support agent.",
  "language":"hi-IN","voice_config":{"provider":"example","voice_id":"v1","speed":1.1}}'
Invoke-RestMethod "$api/agents" -Headers $h
Invoke-RestMethod "$api/agents/$($agent.id)" -Headers $h
Invoke-RestMethod -Method Patch "$api/agents/$($agent.id)" -Headers $h -ContentType "application/json" -Body '{"is_active":false}'
Invoke-RestMethod -Method Delete "$api/agents/$($agent.id)" -Headers $h
```

## Knowledge base (RAG)

Upload PDF / TXT / CSV files or add a public web page, attach the sources to an agent, and the agent answers from them. The Backend owns ingestion, storage and search; [VoiceAgent](../VoiceAgent/README.md#knowledge-grounded-answers) calls the search at question time.

**Needs:** `GEMINI_API_KEY` in `.env` (embeddings, model `gemini-embedding-001`, 768 dimensions) and the pgvector extension (`alembic upgrade head` runs `CREATE EXTENSION IF NOT EXISTS vector`; it is already available on Supabase). Without the key, uploads, website adds and reprocessing answer `503 embedding_not_configured` with this instruction; nothing is faked.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/knowledge/status` | Is the knowledge base usable? `embeddings_configured`, model, dimensions and, if the key is missing, the setup hint (the UI shows it up front) |
| POST | `/api/v1/knowledge/sources/upload` | Multipart `file` (+ optional `agent_id`). Validates and extracts text now, indexes in the background. `202` |
| POST | `/api/v1/knowledge/sources/website` | `{url, name?, agent_id?}`. Address checked now (public addresses only), fetched in the background. `202` |
| GET | `/api/v1/knowledge/sources` | Your sources, newest first (`?agent_id=`, `?q=` name filter). Includes `status` and `agent_ids` |
| GET | `/api/v1/knowledge/sources/{id}` | Details plus a preview of the extracted text |
| GET | `/api/v1/knowledge/sources/{id}/chunks` | The indexed sections (never the vectors) |
| POST | `/api/v1/knowledge/sources/{id}/reprocess` | Re-chunk and re-embed (websites are fetched again). `409` while processing |
| DELETE | `/api/v1/knowledge/sources/{id}` | Removes the source, its chunks and attachments |
| POST | `/api/v1/knowledge/search` | `{query, agent_id or source_ids, top_k?}` -> `{searched_sources, results[]}` |
| GET / PUT / DELETE | `/api/v1/agents/{agent_id}/knowledge[/{source_id}]` | List / attach / detach (idempotent) |

A source moves `queued -> processing -> ready | failed`; a failure stores a safe, user-facing `error_message`.

**How it works.** Text is extracted (PDF via `pypdf`, CSV as `header: value` lines, HTML without scripts/navigation), split into ~1000-character chunks with 150 characters of overlap (paragraph, line, sentence and Hindi `।` boundaries first), embedded in batches, and stored in `awaazai.knowledge_chunks.embedding vector(768)`. Search is an exact cosine scan restricted to the caller's own ready sources; scores below `KNOWLEDGE_MIN_SCORE` (default `0.55`, calibrated on real Gemini vectors) are dropped. No ANN index is created: exact search is correct and fast at per-user scale; add an HNSW index only if one user ever holds hundreds of thousands of chunks.

**Question-aware evidence.** Semantic search finds the right neighbourhood, but a neighbourhood can mix facts about different named things, and a model will blend them ("solved 600+ problems across LeetCode, GeeksforGeeks, Codeforces and HackerRank" became "600+ on LeetCode"). `POST /knowledge/search` therefore adds a precision step (`app/services/knowledge/evidence.py`):
1. *Hybrid retrieval:* a wider pool is ranked semantically without the relevance floor, so a short or vague question cannot lose the one chunk that holds the answer; passages that mention what the question names are kept even when their score is low, everything else must still clear `KNOWLEDGE_MIN_SCORE`.
2. *Entities are discovered in the text itself* (names in a list, lines labelled `Name: ...`, CamelCase names): there is no hardcoded list of platforms or products.
3. The question's *focus* is matched case- and spelling-insensitively ("leetcode total Q no" focuses on LeetCode). Statements with a number that are about a *peer* of the focus and not the focus itself are dropped.
4. A figure that spreads one number over several names ("600+ problems across A, B, C and D") is labelled `[combined figure covering ...: not specific to A]` and the passage is marked `evidence: combined`; a figure about the focus is `specific`; everything else `general`. A combined figure is never presented as a figure about one name.
5. Passages are ranked specific, then combined, then general, and at most two unrelated passages follow when evidence for the focus exists.
Sentences are only removed or labelled, never rewritten. Each hit also carries its `section` (the heading it falls under, stored per chunk since migration `0004`; run **Reprocess** on a source to add sections to its older chunks, nothing breaks without it), and the response carries `focus`. A question that names nothing known is left untouched.

**Security.**
- Every endpoint requires a signed-in user and every query is filtered by owner; another user's source or agent is a `404`.
- Uploads are checked by extension **and** content (`%PDF-` header, text must decode and contain no binary bytes), limited to `KNOWLEDGE_MAX_UPLOAD_BYTES` (10 MB, refused from `Content-Length` before the body is read), `KNOWLEDGE_MAX_PDF_PAGES`, extracted-text size, chunks per source and sources per user. The file name is display-only.
- **SSRF:** website fetches allow only `http(s)` on ports 80/443, no credentials, no internal host names; the name is resolved and **every** address must be public (loopback, private, link-local incl. cloud metadata, CGNAT, multicast and IPv4-mapped forms are refused); the connection is pinned to the validated address; redirects are re-validated hop by hop; environment proxies are ignored; response size (after decompression), time and content type are capped.
- Uploads, website adds and reprocessing are rate limited per user (`RATE_LIMIT_KNOWLEDGE_WRITE_*`), searches too (`RATE_LIMIT_KNOWLEDGE_SEARCH_*`).
- Provider errors are translated to fixed messages; the Gemini key is a `SecretStr`, never logged or returned.

**Limits.** Indexing runs in the API process (FastAPI background task): a restart mid-indexing leaves the source in `processing`, and it can be reprocessed after 10 minutes. Scanned/image-only PDFs have no text and are rejected; pages that need JavaScript to render are not supported.

## Phone numbers and telephony (Plivo)

Inbound phone calls reach an agent through the user's **own Plivo account**. Plivo was chosen after reading both providers' docs: it documents webhook signatures, a credential-check endpoint, number list/search/rent APIs, an Application API for routing, and a bidirectional audio stream (8 kHz mu-law). Exotel's docs show no webhook signature and no number-management API, so it is not integrated.

**Flow.** Connect (Auth ID + Auth Token, verified against `GET /v1/Account/{auth_id}/`, token encrypted with `TOOLS_ENCRYPTION_KEY` and never returned) → import or rent a number → assign one of your agents → *Turn on*, which creates/updates a Plivo Application whose answer/hangup URLs point at this backend and attaches the number to it (then reads the number back to confirm; until confirmed the UI says "Waiting for Plivo", not "Active"). A call then goes: Plivo POSTs the **answer webhook** (`/api/v1/telephony/plivo/answer`, authenticated only by `X-Plivo-Signature-V3` over the owner's own Auth Token plus a one-time nonce, so forged and replayed requests get 403) → the backend records the call, and answers with `<Stream bidirectional="true" contentType="audio/x-mulaw;rate=8000">wss://…?token=…</Stream>` (the token is single-use, 120 s, stored only as a hash) → Plivo opens the audio WebSocket to **VoiceAgent**, which claims the call from `/api/v1/telephony/internal/claim` (shared `TELEPHONY_INTERNAL_SECRET`) and receives the agent's prompt/language plus a short-lived token for the call's **owner only**, so knowledge and tools are scoped exactly as for that owner in a browser call. The hangup and stream-status webhooks close the record. Calls are saved in Conversations like any other.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/telephony/config` | JWT | Server readiness checklist and the URLs in use |
| GET / POST / DELETE | `/telephony/connection`, `/connection/verify` | JWT | Connect + verify, re-verify, disconnect (never returns the token) |
| GET | `/telephony/numbers`; POST `/numbers/sync`; GET `/numbers/search`; POST `/numbers/buy` | JWT | List, import from Plivo, search, rent (needs `confirm: true`; billed by Plivo) |
| PATCH / DELETE | `/telephony/numbers/{id}` | JWT | Assign/remove an agent, turn inbound on/off; stop managing |
| GET | `/telephony/calls`, `/calls/{id}` | JWT | Call history (owner only) |
| POST | `/telephony/plivo/answer`, `/hangup`, `/stream-status` | Plivo signature | Provider webhooks |
| POST | `/telephony/internal/claim`, `/internal/calls/{id}/event` | shared secret | VoiceAgent only |

**Configuration (Render).** Backend: `TOOLS_ENCRYPTION_KEY`, `TELEPHONY_PUBLIC_BASE_URL=https://<backend>.onrender.com`, `TELEPHONY_VOICE_WS_URL=wss://<voiceagent>.onrender.com/telephony/plivo/stream`, `TELEPHONY_INTERNAL_SECRET` (32+ random characters). VoiceAgent: the **same** `TELEPHONY_INTERNAL_SECRET`, `BACKEND_BASE_URL=https://<backend>.onrender.com`, plus its Deepgram (STT) and Sarvam/Deepgram (TTS) and LLM keys. Render terminates TLS, so `https://` and `wss://` work without extra setup; plain `http://`/`ws://` are rejected at startup. For **local** development Plivo cannot reach `localhost`: expose the backend and VoiceAgent with a tunnel (e.g. ngrok) and put the tunnel's https/wss URLs in these settings; keep a separate `.env` for production. Never put any of these in a `VITE_` variable. Signature verification uses `TELEPHONY_PUBLIC_BASE_URL` + the request path, so it must be exactly the public address Plivo calls.

**Browser voice sessions (Playground "Talk") in production.** The browser never calls VoiceAgent's session API directly. The flow is: `POST /api/v1/voice/sessions` (user JWT, workspace-checked, rate-limited `RATE_LIMIT_VOICE_SESSION_*`) → the Backend creates the session on VoiceAgent server-to-server (`X-Internal-Secret` = `TELEPHONY_INTERNAL_SECRET`, plus the user's bearer token forwarded for knowledge/integrations scoping) → the response carries `ws_url` (derived from `VOICE_AGENT_BASE_URL`, https→wss) and a short-lived `ws_token` → the browser opens `wss://…/voice/stream` and sends `session_token` in the config message → VoiceAgent verifies the ticket (HMAC, bound to the session id, expires with the session TTL) before running the turn. `GET /api/v1/voice-agent/status` also returns `ws_url` so the frontend needs no voice-service env var; `VITE_VOICE_AGENT_WS_URL` is only an optional override. Three deployments must agree:

| Where | Variable | Production value |
|---|---|---|
| Vercel (frontend) | `VITE_API_URL` | `https://<backend>.onrender.com` (the main API; `/api/v1` is appended). `VITE_VOICE_AGENT_WS_URL` optional override only |
| Render (main Backend) | `VOICE_AGENT_BASE_URL` | `https://<voiceagent>.onrender.com` (session creation, status checks, voice catalogue, previews, agent tests; also the source of the browser `ws_url`) |
| Render (main Backend) | `TELEPHONY_INTERNAL_SECRET` | 32+ chars, **same value as VoiceAgent's** — without it VoiceAgent issues no ticket and session creation fails |
| Render (main Backend) | `CORS_ORIGINS` | must include `https://<your-app>.vercel.app` |
| Render (VoiceAgent service) | `BACKEND_BASE_URL` | `https://<backend>.onrender.com` (knowledge, history, integrations, telephony callbacks) |
| Render (VoiceAgent service) | `STT_ALLOWED_ORIGINS` | must include `https://<your-app>.vercel.app` — it gates the WebSocket `Origin` check |
| Render (VoiceAgent service) | `TELEPHONY_INTERNAL_SECRET` | same value as the Backend's — when set, `POST /voice/session` and `/voice/session/end` accept only the Backend, and browser sessions require the ticket |
| Render (VoiceAgent service) | `ENVIRONMENT` | `production` (rejects `STT_ALLOWED_ORIGINS=*`, requires real secrets) |
| Both services | `INTEGRATIONS_INTERNAL_SECRET` | the same 32+ character value on each pair, as documented above |

The frontend only accepts `wss://` for non-localhost voice URLs (`ws://` stays loopback-only). If Talk fails, the error names the failing step: "could not reach the backend" (API down), a `voice_agent_*` code from `/voice/sessions` (VoiceAgent down or `VOICE_AGENT_BASE_URL`/`TELEPHONY_INTERNAL_SECRET` mismatch), or `voice_unauthorized` on the socket (stale/missing ticket — reload and retry). Verify `https://<voiceagent>.onrender.com/health` returns `{"status":"ok"}` and that the Backend's `/api/v1/voice-agent/status` reports `"ok"` with a `wss://` `ws_url`.

**Provider-dashboard steps still needed (not automatable).** A Plivo account (India: India data region, INR billing and an approved KYC/compliance application before Indian numbers can be rented or used). The Auth ID/Token from the console. A number on the account (rented in the console, or here once KYC is approved). Nothing else: the Application and number routing are created by "Turn on".

**What is NOT verified.** Everything above is tested against mocks of Plivo's documented behaviour. Not yet confirmed against a real Plivo account/call: the exact JSON of Plivo's list/search/rent responses (parsed defensively; unexpected shapes become a clear error), the signature string (both documented forms are accepted), whether Plivo accepts the stream URL's `?token=` query string, and the audio quality/latency of a real call. **Do not treat phone numbers as production-ready until you have placed a real test call**: connect, import a number, assign an agent, turn it on, call it, say "hello", and check the call appears under Call history and in Conversations.

## Agent tests and analytics

**Tests** (`/api/v1/tests`, migration `0010`): a test is a scripted conversation (1-10 user messages) for one of your agents plus checks. `POST /tests/{id}/run` drives VoiceAgent's real pipeline: a *test-mode* session bound to the agent (its saved prompt; knowledge and tools scoped by your own bearer token), one `POST /agent-test/turn` per message, then the checks. The session is never saved to Conversations and triggers no workflows. Every run is stored with the actual replies, each check's result, the duration and a snapshot of what was tested (prompt text + SHA-256, attached knowledge, enabled tools, the test definition).

| Method | Path | Purpose |
|---|---|---|
| GET / POST | `/tests` | List (filters `q`, `agent_id`, `status`, `date_from`, `date_to`; paged) / create |
| GET / PATCH / DELETE | `/tests/{id}` | Read / update (a changed definition returns the test to *draft*) / delete with its runs |
| POST | `/tests/{id}/run` | Run now; always answers with the persisted run (passed, failed or error) |
| POST | `/tests/run-batch` | Run several of your tests one after another (at most `AGENT_TESTS_MAX_BATCH`, default 10); every test gets its own run; the rest are skipped if the hourly limit is hit |
| GET | `/tests/{id}/runs`, `/tests/runs/{run_id}` | History / one run |

*Checks* (deterministic, in `app/services/agent_tests/checks.py`): reply not empty; required phrases (final reply, or any reply); forbidden phrases (every reply); expected knowledge-source names (from the sources VoiceAgent reports it used); tools that must / must not be used (names and statuses reported by VoiceAgent). An optional **AI judge** adds one extra, clearly labelled opinion; a test must have at least one deterministic expectation, and an unavailable judge is recorded as *not evaluated* without changing the result. Status: `draft` = never run (or changed since); `passed`/`failed` = evaluated checks; `error` = it could not be run or evaluated (VoiceAgent or the AI model unavailable, unsupported language...): never a pass. Score = passed / evaluated checks. Limits: `RATE_LIMIT_AGENT_TEST_RUN_*` (each run makes real AI calls), `AGENT_TESTS_MAX_CONCURRENT` (3 at once, all users), `AGENT_TESTS_MAX_PER_USER`.

**Analytics** (`/api/v1/analytics/overview|activity|tests|tools|agents/{id}`): read-only, owner-scoped, aggregated in SQL from agents, conversations, test runs and tool executions. `range=24h|7d|30d|90d|custom` (custom needs `date_from` + `date_to`, at most `ANALYTICS_MAX_RANGE_DAYS`=366), `agent_id` filters. Everything is UTC (hourly buckets up to 2 days, daily beyond). Every metric is `{value, available, reason}`: with nothing behind it (no timed conversation, no test run, no tool outcome) it is `available: false` with the reason, never 0 or an estimate. Pass rate counts errors as not passed; tool success rate ignores "needs confirmation" (a pause, not an outcome).

## Workspaces, members and invitations

Every account has a **personal workspace** (created at registration; migration `0009` backfilled existing accounts and placed each existing agent in its owner's personal workspace, so nothing changed visibility). A personal workspace never has other members. A **team workspace** is created on purpose (`POST /workspaces`) and is the only kind people can be invited to.

| Method | Path | Who | Purpose |
|---|---|---|---|
| GET | `/api/v1/workspaces`, `/workspaces/current`, `/workspaces/{id}` | members | Your workspaces, your default one, one workspace with your role and permissions |
| POST / PATCH | `/api/v1/workspaces`, `/workspaces/{id}` | any user / owner, admin | Create a team workspace (you become owner) / rename |
| GET | `/api/v1/workspaces/{id}/members?q&role&status` | members | The workspace's members only |
| PATCH / DELETE | `/api/v1/workspaces/{id}/members/{member_id}` | owner, admin | Change role / remove (anyone may DELETE themselves = leave) |
| POST / GET | `/api/v1/workspaces/{id}/invitations` | owner, admin | Create / list (pending, accepted, cancelled, expired) |
| POST / DELETE | `/api/v1/workspaces/{id}/invitations/{inv}/resend`, `.../{inv}` | owner, admin | Resend (new token, old link dies) / cancel |
| POST | `/api/v1/invitations/lookup`, `/invitations/accept` | the invited account | Preview / accept (single use) |

**Permission matrix** (enforced here; the UI only mirrors it; full text in `app/services/permissions.py`): owner and admin manage members, invitations, settings and every agent; a member creates agents and changes or deletes only their own; a viewer reads. Only an owner can grant or touch the owner/admin roles; nobody changes their own role; the last owner can be neither demoted nor removed (transfer ownership first). A workspace you do not belong to answers `404`, a missing permission `403`; membership is read on every request, so removal and role changes apply immediately. Member changes lock the workspace row, so concurrent requests cannot break the last-owner rule.

**Invitations:** 256-bit random single-use tokens; only the SHA-256 hash is stored. They are bound to a workspace, an email and a role, expire after `INVITATION_EXPIRE_HOURS` (168), and only the signed-in account with that email can accept. The link puts the token in the URL *fragment* (`/invitations/accept#token=…`), so no server or log sees it. Duplicate pending invitations and duplicate memberships are refused by database constraints. Creating/resending is rate-limited per user (`RATE_LIMIT_INVITE_*`), as is looking up/accepting (token guessing).

**Email:** set `SMTP_HOST` and `SMTP_FROM` (plus `SMTP_USERNAME`/`SMTP_PASSWORD`, `SMTP_PORT`, `SMTP_SECURITY=starttls|ssl|none`). If email is not configured: in development the create/resend response includes a one-time `dev_accept_url` and says `delivery: "dev_link"` (nothing is emailed); in production (or with `INVITATION_DEV_LINKS=false`) invitations are refused with `503 email_not_configured` and nothing is created. `INVITATION_DEV_LINKS=true` is rejected at startup in production. A failed send creates no usable invitation (`502`).

**What is shared:** only **agents** (read by every member; created by members and above; changed by their creator or an owner/admin). Tools and their secrets, integration credentials, knowledge sources, workflows and conversations are deliberately still private to the person who created them: moving them needs a per-resource migration and sharing model (and is the safe default for secrets). Consequently a teammate using a shared agent gets its prompt but not the creator's private knowledge/tools, and their conversations are saved under their own account.

## Conversation history

Voice conversations are saved to PostgreSQL (`conversations`, `conversation_messages`; migration `0008`, additive only).

- **Who writes:** VoiceAgent, through the endpoints above, with the signed-in user's **own** bearer token (the same one it already holds for knowledge and tools). The owner is always taken from that verified token, never from the request body, so the voice service cannot write a record for another user. Every query filters on the owner; someone else's id answers `404`.
- **Lifecycle:** register (on `POST /voice/session`) → user message (when the turn starts, after transcription) → assistant reply (once, when it is finalized) → finalize (explicit end or idle expiry). Messages are idempotent on `(conversation, client_key)` (`t<turn>:user` / `t<turn>:assistant`), so retries, reconnects and repeated events never duplicate.
- **Honest states:** a conversation whose voice service stopped reporting (crash/restart) is closed as `cancelled` with `error_code=interrupted` after `CONVERSATIONS_STALE_AFTER_SECONDS` (6 h), never as `completed`. No outcome is stored unless a summary pass found clear evidence; `has_recording` is `true` only when a verified `recording_ref` exists (**audio recording is not implemented**: nothing records or stores audio, and no audio URL is ever exposed).
- **Retention and deletion:** `CONVERSATIONS_RETENTION_DAYS` (default `0` = keep) deletes whole conversations older than N days, at startup and every 6 hours. Users can delete one conversation any time (`DELETE`, also the Delete button on the Conversations page). Deleting an agent keeps its history (the agent name is copied onto the conversation); deleting a user deletes theirs (`ON DELETE CASCADE`).
- **Limits:** 20 000 characters per message, 4 KB metadata, `CONVERSATIONS_MAX_MESSAGES` (2000) per conversation, timestamps may not be in the future.

## Architecture

```
app/
  main.py            create_app(): middleware, CORS, routers, lifespan
  core/              config (env settings), security (bcrypt + JWT), errors (+ handlers), logging
  db/                Base, Database (lazy engine, per-request session, readiness check)
  models/            User, Agent (SQLAlchemy 2.0 typed models)
  schemas/           Pydantic request/response models
  api/
    dependencies.py  settings, db session, get_current_user
    routes/          health, auth, users, agents, voice_agent
  services/
    voice_agent_client.py   async HTTPX client to the VoiceAgent service
alembic/             migrations
tests/               pytest suite
```

Design notes:

- **Sessions** are synchronous (one per request, rolled back on error). Routes call `commit()` explicitly. FastAPI runs sync routes in a thread pool, so this stays simple without blocking the event loop. Only the VoiceAgent client is async.
- **Passwords**: bcrypt (max 72 bytes, validated). Login does one bcrypt check even for unknown emails and returns the same error for both failure cases.
- **JWT**: HS256 only, with `sub`, `iat`, `exp` required. The algorithm is never read from the token.
- **Agent `voice_config`** rejects unknown keys, so provider API keys cannot be stored or returned.
- **Security headers** on every response, including errors: `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy` and a strict `Content-Security-Policy` (not applied to Swagger UI in development). API responses are `Cache-Control: no-store`. `Strict-Transport-Security` is sent only in production; serve the API over HTTPS there.
- **Safe error logging**: the engine uses `hide_parameters=True`, and database errors are logged by type only (never the SQL text or values), so emails and password hashes cannot reach logs. Other unexpected errors are logged with a traceback and the request ID; responses never include details.
- **Request IDs** are generated server-side, logged, returned in `X-Request-ID` and in error bodies.

## Rate limiting

`POST /auth/register` and `POST /auth/login` are throttled to slow down brute-force and credential-stuffing attacks.

| Rule | Key | Default |
|---|---|---|
| Register | client IP | 10 per hour |
| Login | client IP | 20 per 5 minutes |
| Login | email address (any IP) | 10 per 15 minutes |

Every attempt counts, including correct passwords, so a guess cannot be "free". When a limit is exceeded the API returns **429** with a `Retry-After` header (seconds) and the standard error body:

```json
{"error": {"code": "rate_limited", "message": "Too many requests. Please try again later.",
           "details": {"retry_after_seconds": 897}, "request_id": "..."}}
```

**How it works.** Counters live in PostgreSQL (`awaazai.rate_limits`, created by migration `0002`), updated with one atomic `INSERT ... ON CONFLICT DO UPDATE`, so all workers and server instances share the same counts without Redis. Keys are HMAC hashes, so no raw IPs or emails are stored. Counters are committed independently, so a failed request still counts. Expired rows are cleaned up opportunistically. IPv6 clients are grouped by /64. The limiter depends on the database (as register/login already do); when it is down those endpoints return 503. Server clocks should be roughly in sync (NTP).

### Deployment behind a reverse proxy (required reading)

Behind a proxy or load balancer, the TCP peer is the proxy, not the user. Without configuration **all users would share one budget** (or, if you trusted headers blindly, anyone could forge a fresh identity per request). Configure both pieces:

1. **Tell the app how many proxies you control:** `TRUSTED_PROXY_COUNT=N`. The client address is then taken from `X-Forwarded-For` counting N entries from the right, i.e. the address your own outermost proxy observed. Anything a client prepends is ignored. Only set this when the app is reachable **exclusively** through exactly N proxies you control (firewall the app port); otherwise a client can talk to the app directly and forge the header. With `0` (default) the header is never read.
2. **Start uvicorn with `--no-proxy-headers`**, and never set `FORWARDED_ALLOW_IPS=*`, so that only the logic above interprets `X-Forwarded-For`:

```powershell
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2 --no-proxy-headers
```

Your proxy must **append** to `X-Forwarded-For` (nginx: `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`; most managed platforms already do). Example: a platform with one proxy layer -> `TRUSTED_PROXY_COUNT=1`; CDN in front of a load balancer -> `2`.

Run `--workers` x (`DB_POOL_SIZE` + `DB_MAX_OVERFLOW`) below your database's connection limit.

This limiter is an application-level safety net. A proxy/CDN-level limit (nginx `limit_req`, Cloudflare rules) in front of it is still a good idea and complements it.

## Known limitations

- **Rate limiting covers register and login only**, and uses fixed windows (a burst straddling a window boundary can reach up to 2x the limit). Other endpoints are not limited; add a proxy-level limit if you need that.
- **No refresh tokens / logout.** Access tokens are valid until they expire (default 30 min).
- **VoiceAgent integration is a stub.** `VoiceAgent/` has no documented API yet. The client calls an *assumed* `GET /health` (marked `TODO` in `voice_agent_client.py`). Add real methods once that service defines them.
- **The automated suite runs on SQLite.** PostgreSQL-specific behaviour (migrations, the rate-limiter's atomic upsert under concurrency) was verified by hand against a live Supabase database, but is not covered by CI. Re-run `alembic upgrade head` and a few requests against your own database after deploying.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `503 database_unavailable: Database is not configured` | Set `DATABASE_URL` or `POSTGRES_*` in `.env`, then `alembic upgrade head`. |
| `503 auth_not_configured` | Set `JWT_SECRET` (32+ chars) in `.env`. |
| `/ready` says `database: unavailable` | PostgreSQL is not running / wrong host, port or credentials. Check the log (credentials are never logged). |
| App exits with a `ValidationError` on startup | Read the message: short `JWT_SECRET`, or production without a secret / with `CORS_ORIGINS=*`. |
| `relation "users" does not exist` | You have not run `alembic upgrade head`. |
| Browser CORS error | Add the frontend's exact origin (scheme + host + port) to `CORS_ORIGINS`. |
| `Activate.ps1 cannot be loaded` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
