# APIAtlas AI — Instructions

## 1. Run it with one click (Docker)

1. Install and start [Docker Desktop](https://www.docker.com/products/docker-desktop/).
2. Double-click **`Start App.bat`** (Windows) or **`Start App (Mac).command`** (macOS; the first time,
   right-click → Open).
3. The script creates `.env` with random secrets, builds the image (a few minutes the first time), waits until
   the app is ready and opens **http://localhost:8100**.
4. Create an account. Your first workspace is created with it.

Stop: `docker compose down` (data kept). Delete everything: `docker compose down -v`.

To test an API running on your own computer from Docker, add `TARGET_ALLOWLIST=host.docker.internal` to `.env`,
run `docker compose up -d` again, and use `http://host.docker.internal:<port>` as the URL. Loopback and private
addresses are otherwise refused, also locally.

## 2. Development setup

Requirements: Python 3.12+, Node 22, PostgreSQL 15+ (or Docker for the database).

```bash
# Database (any PostgreSQL works; this matches the defaults)
docker run -d --name apiatlas-db -e POSTGRES_USER=apiatlas -e POSTGRES_PASSWORD=apiatlas \
  -e POSTGRES_DB=apiatlas -p 127.0.0.1:5466:5432 postgres:17-alpine

# Backend  -> http://127.0.0.1:8000
cd backend
python -m venv .venv
.venv/Scripts/activate          # Windows;  source .venv/bin/activate on macOS/Linux
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:create_app --factory --reload

# Frontend -> http://localhost:5173 (proxies /api and /mock to the backend)
cd frontend
npm ci
npm run dev
```

Settings come from environment variables or `.env` (see `.env.example`). In development the defaults work as
they are. To send requests to an API on your machine, set `TARGET_ALLOWLIST=localhost,127.0.0.1` (or
`ALLOW_PRIVATE_TARGETS=true`, which is ignored in production).

## 3. Checks

```bash
cd backend
pytest -q                      # creates the apiatlas_test database on first run
ruff check . && ruff format --check .
mypy app
bandit -r app -ll -q
alembic upgrade head && alembic downgrade base && alembic upgrade head && alembic check
pip-audit --skip-editable

cd ../frontend
npm run lint && npm run typecheck && npm test && npm run build
```

End-to-end check of a running server (Docker, Render or local):

```bash
python backend/scripts/smoke_test.py http://127.0.0.1:8100
```

It registers two throwaway accounts and exercises import, mocks, blocked targets, a test run, history, the
rule-based assistant and workspace isolation — only against the server you point it at.

## 4. Using the app

1. **Project** — Projects → *New project*. Members of the workspace see projects shared with them; owners and
   admins see all.
2. **Import a specification** — OpenAPI explorer → *Import specification*: upload a file or paste JSON/YAML,
   press *Validate* to see the report, then *Import*. Errors block the import; warnings and "not interpreted"
   notes are kept with the spec. *Original* downloads the document exactly as imported.
3. **Explore** — search endpoints; open one to see parameters, request body, responses and auth. *Try it* opens
   a pre-filled request, *Mock it* creates a mock route from a documented example, *Explain* and *Suggest
   tests* open the assistant.
4. **Send requests** — Requests: method, URL, *Params*, *Headers*, *Body*, *Auth*, *Settings* (timeout,
   redirects). Choose an environment to fill `{{variables}}`. Save requests into collections and folders.
5. **Environments** — variables per project; tick *Secret* to store a value encrypted and show it masked.
6. **Tests** — *Create test* from a request or *New test*; add assertions; run one, a selection, or a suite.
   Each run keeps per-assertion results.
7. **Mock servers** — create a mock, add routes (or generate them from the explorer), then *Create environment*
   to point `{{baseUrl}}` at it. Anyone with the mock URL can call it: put no real data in mock responses;
   *Rotate URL* revokes the old address.
8. **Assistant** — pick a task. *Facts* come from the specification (or the recorded request); *Suggestions*
   are labelled AI-generated or rule-based, and each is checked against the specification. Untick *Use AI* to
   get rule-based output only.
9. **Settings** — workspace name, AI on/off, members and roles, audit log, profile and password.

## 5. Deploy to Render (free)

The repository contains `render.yaml`, a Blueprint for one free Docker web service and one free PostgreSQL
database.

1. Sign in at https://dashboard.render.com (a GitHub login works).
2. **New → Blueprint**, connect the GitHub repository `apiatlas-ai`, branch `main`.
3. Render shows the service `apiatlas-ai` and the database `apiatlas-db`. The AI keys are optional (leave them
   empty for a $0 deployment). Press **Apply**.
4. The first deploy builds the Docker image (about 5–10 minutes); migrations run automatically on start.
5. Open the service URL (`https://apiatlas-ai-XXXX.onrender.com`) and check `/api/health/ready` returns
   `"status": "ok"`. Then run the smoke test against it:
   `python backend/scripts/smoke_test.py https://apiatlas-ai-XXXX.onrender.com`.
6. **Outbound hosts.** The Blueprint sets `OUTBOUND_MODE=allowlist` with an empty `OUTBOUND_ALLOWED_HOSTS`, so
   the public site can only reach its own mock APIs. To test real APIs, add their host names in **Service →
   Environment → OUTBOUND_ALLOWED_HOSTS** (e.g. `api.example.com,*.example.org`) and save; the service
   restarts. Do not switch to `any_public` while registration is open.
7. To close sign-ups after creating your account, set `REGISTRATION_ENABLED=false`.

Free-tier notes: the service sleeps after 15 minutes idle (the next request takes about a minute) and the free
database expires 30 days after creation — export anything you need before then, or upgrade the database plan.

## 6. Troubleshooting

| Symptom | Fix |
| --- | --- |
| "Blocked by the network policy" | The host resolves to a private/loopback/metadata address, or is not in `OUTBOUND_ALLOWED_HOSTS` in allowlist mode. Use `TARGET_ALLOWLIST` for a private host you control |
| "No AI provider is configured" | Set one of the AI keys, or keep using rule-based output |
| Secret shows "needs re-entry" | `JWT_SECRET_KEY` / `SECRETS_ENCRYPTION_KEY` changed; enter the value again |
| `JWT_SECRET_KEY must be set` on start | Production needs a random key of at least 32 characters |
| Port 8100 in use | Set `AA_PORT=8200` in `.env` |
