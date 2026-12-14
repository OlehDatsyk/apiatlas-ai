# APIAtlas AI

Import an OpenAPI description, explore its endpoints, send HTTP requests through a server-side client that
refuses internal networks, write tests with assertions, spin up mock APIs, and ask an assistant that keeps
**facts from the specification** apart from **labelled AI suggestions**.

FastAPI + PostgreSQL backend, React + TypeScript frontend, one Docker image.

> **Live deployment:** https://apiatlas-ai.onrender.com — Render free tier, deployed from `render.yaml` on
> 2026-12-14 and verified with the 22-check smoke test. It sleeps after 15 minutes without traffic, so the first
> request can take about a minute. The public site runs with `OUTBOUND_MODE=allowlist` and no approved hosts: it
> can call its own mock APIs only. Its free database expires around 2027-01-13.

## Features

| Area | What you get |
| --- | --- |
| Workspaces | Accounts, workspaces, roles (owner / admin / member / viewer), projects, project sharing with workspace members, audit log |
| HTTP client | GET, POST, PUT, PATCH, DELETE, HEAD, OPTIONS; query, headers, body (JSON, text, XML, form, multipart text fields, none), auth (bearer, basic, API key in a header or the query string), content type, timeout, redirects on/off. Response status, headers, pretty/raw body with syntax highlighting, time, size, redirect chain and the exact request sent |
| Collections | Nested folders, saved requests, rename / move / duplicate, environments with `{{variables}}` and encrypted secret variables, request history with filters |
| OpenAPI | Import JSON or YAML (file or paste), validate first, re-import, keep the original document byte-for-byte, download it, generate Markdown docs, turn a spec into a collection. Endpoint search by path, summary, operationId, tag and method; parameters, request bodies, response schemas and auth requirements per endpoint |
| Tests | Assertions on status, headers, JSONPath values, body text, JSON Schema (or the documented response schema), response time, response size and auth behaviour; suites; run history with per-assertion results |
| Mock APIs | Unguessable mock base URLs, routes with method, path templates (`/pets/{id}`), status, headers and a static body, enable/disable per route; routes generated from documented examples; one-click environment pointing at the mock; pause and rotate URL |
| Assistant | Explain an endpoint, example requests, test generation, API summary, documentation gaps, requirements → test plan, explain a failed response. Anthropic, OpenAI or Gemini — or rule-based output when no key is set |

### Supported OpenAPI versions

| Version | Status |
| --- | --- |
| Swagger / OpenAPI **2.0** | Supported (JSON, YAML) |
| OpenAPI **3.0.x** | Supported (JSON, YAML) |
| OpenAPI **3.1.x** | Supported (JSON, YAML); JSON Schema 2020-12 keywords are kept and used for schema checks |

Validation is APIAtlas's own structural check (required fields, path templates vs. path parameters, parameter
locations, response codes, unique operationIds, local `$ref` resolution, security scheme names). It is **not**
a full meta-schema validation, and APIAtlas does **not** claim complete OpenAPI compatibility. Anything it does
not interpret — callbacks, webhooks, links, external `$ref`s (never fetched), OAuth2/OpenID flows, non-default
parameter serialisation, TRACE operations — is listed as an issue with its JSON pointer instead of being dropped.

## Safety in one paragraph

The server sends requests for you, so it is built not to be a proxy into internal networks: every URL and every
redirect hop is checked against **all** of its DNS answers; the connection is pinned to the checked address
(no DNS rebinding window); private, loopback, link-local, cloud-metadata and reserved addresses are refused
(metadata even when allow-listed); non-web ports and credentials in URLs are refused; timeouts, response size,
body size, redirects and concurrency are capped; requests are rate-limited per user and workspace. Public
deployments can go further with `OUTBOUND_MODE=allowlist` (the Render Blueprint's default). Secrets are
encrypted at rest and redacted from history, logs and the audit trail. Details: [SECURITY.md](SECURITY.md).

## Quick start

**One click (Docker Desktop):** double-click `Start App.bat` (Windows) or `Start App (Mac).command` (macOS).
It creates `.env` with random secrets, builds the image and opens http://localhost:8100.

**Docker by hand:**

```bash
cp .env.example .env    # set JWT_SECRET_KEY and POSTGRES_PASSWORD
docker compose up --build
```

**Development** (Python 3.12+, Node 22, PostgreSQL): see [INSTRUCTION.md](INSTRUCTION.md).

## Configuration

All settings are environment variables; `.env.example` lists every one with a comment. The important ones:

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL connection string (`postgres://` URLs are accepted) |
| `JWT_SECRET_KEY` | Required in production, ≥ 32 random characters |
| `SECRETS_ENCRYPTION_KEY` | Key for secrets at rest (`new,old` to rotate) |
| `FRONTEND_URL`, `BACKEND_URL`, `CORS_ORIGINS` | Origins for CORS, cookies and mock URLs (default to `RENDER_EXTERNAL_URL` on Render) |
| `OUTBOUND_MODE`, `OUTBOUND_ALLOWED_HOSTS` | `any_public` or `allowlist` of public hosts |
| `TARGET_ALLOWLIST` | Private hosts the operator explicitly authorises (e.g. `host.docker.internal`) |
| `REQUEST_TIMEOUT_MAX_MS`, `MAX_RESPONSE_BYTES`, `MAX_REDIRECTS`, `REQUESTS_PER_MINUTE_PER_USER` | Request limits |
| `AI_PROVIDER`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY` | Optional AI; without a key the assistant is rule-based |
| `REGISTRATION_ENABLED` | Turn self-service sign-up off |

## Tests and checks

| Check | Command | Result (Dec 13 2026) |
| --- | --- | --- |
| Backend tests | `cd backend && pytest -q` | 199 passed |
| Lint / format | `ruff check . && ruff format --check .` | clean |
| Types | `mypy app` | no issues (47 files) |
| Security lint | `bandit -r app -ll` | no medium/high findings |
| Migrations | `alembic upgrade head && alembic downgrade base && alembic upgrade head && alembic check` | clean, no drift |
| Dependencies | `pip-audit`, `npm audit --omit=dev` | no known vulnerabilities |
| Frontend | `npm run lint && npm run typecheck && npm test && npm run build` | clean, 26 tests passed, build OK |
| Docker | `docker compose up --build` then `python backend/scripts/smoke_test.py http://127.0.0.1:8100` | see CHANGELOG |

Tests use a real PostgreSQL database and **mocked** HTTP servers, DNS and AI providers: they never contact
third-party services and need no keys. GitHub Actions runs all of the above on every push.

## Limitations

- Structural OpenAPI validation only (see above); external `$ref`s are never fetched.
- No OAuth2 / OpenID Connect token flows: paste a token as bearer auth instead.
- Multipart bodies carry text fields only (no file uploads); no WebSocket, gRPC or GraphQL-specific tooling.
- Tests run sequentially inside the API process with a deadline; no scheduled runs or CI runner.
- Mock routes return static bodies: no templating, delays or scripting — by design, nothing user-supplied is
  ever executed.
- AI output is optional and checked against the specification, but suggestions can still be wrong: they are
  labelled as suggestions for that reason. AI was tested with mocked providers only.
- The Render free tier sleeps after 15 minutes idle and its PostgreSQL database expires after 30 days.

## Documentation

- [INSTRUCTION.md](INSTRUCTION.md) — setup, development, deployment, everyday use
- [SECURITY.md](SECURITY.md) — threat model and controls
- [PROJECT_REVIEW.md](PROJECT_REVIEW.md) — audit findings and their status
- [CHANGELOG.md](CHANGELOG.md)

## License

MIT — see [LICENSE](LICENSE).
