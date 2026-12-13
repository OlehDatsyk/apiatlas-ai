# Security

APIAtlas AI sends HTTP requests on behalf of its users, stores their API credentials and passes untrusted
documents to language models. This file describes how each of those is contained. Report a vulnerability
privately through GitHub's *Security → Report a vulnerability* on this repository; please do not open a public
issue.

## 1. Outbound requests (SSRF)

The request engine (`backend/app/engine/`) is the main attack surface: without controls it would be a proxy
into whatever network the server runs in.

| Threat | Control |
| --- | --- |
| Private, loopback, link-local, CGNAT, multicast, reserved addresses | Refused. Every DNS answer is checked; one bad answer refuses the whole host (no mixed answers) |
| Cloud metadata (169.254.169.254, fd00:ec2::254, `metadata.google.internal`, …) | Refused always — even when a host is on `TARGET_ALLOWLIST` |
| IPv4-mapped / 6to4 / Teredo / NAT64 forms of internal addresses | Unwrapped before checking |
| Decimal, octal, hex IP shorthands (`http://2130706433/`) | Refused |
| DNS rebinding | The connection is pinned to the checked IP (Host header and TLS SNI keep the name); no second lookup |
| Redirect to an internal address | Redirects are followed manually; every hop is checked like the first URL; at most `MAX_REDIRECTS` |
| Credential leakage on redirect | `Authorization`, `Cookie`, API-key headers and query auth are dropped when a redirect leaves the origin |
| Non-HTTP services | Only `http`/`https`; ports of common non-web services (SSH, SMTP, databases, Redis, …) refused |
| Credentials in URLs (`https://user:pass@host`) | Refused; use the Auth tab or secret variables |
| Unrestricted public proxy | `OUTBOUND_MODE=allowlist` limits requests to `OUTBOUND_ALLOWED_HOSTS` and the server's own mock APIs. The Render Blueprint uses it with an empty list; CI fails if that default changes |
| Resource exhaustion | Timeouts (default 15 s, max 30 s, enforced as a whole-request deadline), response cap (5 MB, streamed and cut), request body cap (1 MB), global concurrency limit, per-user and per-workspace rate limits |
| Proxy env vars / cookie jars | `trust_env=False`; no cookies kept between requests |

Mock URLs on this server are answered **in-process**, never through the network, so mocks work while the
loopback address stays blocked. `ALLOW_PRIVATE_TARGETS` exists for local development and is ignored when
`APP_ENV=production`. `TARGET_ALLOWLIST` is the operator's explicit opt-in for specific private hosts.

## 2. Accounts, sessions and access control

- Passwords hashed with Argon2id; strength rules on registration and change; login rate-limited per IP and per
  email.
- Access token: short-lived JWT (15 min) kept in memory by the browser. Refresh token: random, stored hashed,
  rotated on every use, in an `HttpOnly`, `SameSite=Strict`, `Secure` (in production) cookie scoped to the auth
  path. Refresh and logout also require the configured frontend origin (CSRF).
- Every workspace-scoped query filters by `workspace_id`; IDs from another workspace return 404 (no
  existence oracle). Project-scoped routes additionally check project visibility (sharing) and role:
  viewer < member < admin < owner. Tests try cross-workspace IDs on specs, endpoints, collections,
  requests, environments, history, tests, runs, mocks, execution and the assistant.
- All SQL goes through SQLAlchemy with bound parameters; no string-built queries.

## 3. Secrets

- Secret environment variables and saved request credentials are encrypted at rest with Fernet (key derived by
  HKDF from `SECRETS_ENCRYPTION_KEY`, rotation with `new,old`).
- The API never returns a stored secret: it returns `********`. Sending the mask back keeps the stored value.
- History, test results, audit details and logs redact: values of secret variables and auth credentials
  (wherever they appear, URL included), `Authorization`/cookie/API-key headers, and well-known credential formats (provider keys, JWTs, cloud and
  SaaS tokens, private keys).
- No secrets live in the repository: `.env` is git-ignored, `.env.example` holds placeholders only,
  `render.yaml` generates secrets on Render and marks AI keys `sync: false`.

## 4. AI

- **Facts are computed, not generated.** Statements about the API come from the parsed specification with the
  JSON pointer they come from. The model only writes suggestions, which the UI labels "AI-generated
  suggestion" (or "Rule-based suggestion").
- **Prompt injection.** Specification text and HTTP responses are wrapped as untrusted data; the model has no
  tools and cannot trigger requests. Its output is JSON validated against a schema; anything else is rejected.
- **Invented endpoints.** Generated examples and tests always use the endpoint's real method and path from the
  spec; unknown parameters, status codes and endpoint references are flagged "not in the specification".
- **Reliability.** Timeouts, bounded retries, a daily per-workspace quota, input size limits; on any failure the
  rule-based answer is returned with a warning. Provider keys never appear in logs or errors.
- Workspace owners and admins can switch AI off for the workspace.

## 5. Web application

- Strict CSP for the UI (`script-src 'self'`, `frame-ancestors 'none'`), `nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy`. React escapes all rendered content; response bodies are shown in a code editor, never as
  HTML.
- Mock responses are JSON or text only, served with `Content-Security-Policy: sandbox`, and cannot set cookies,
  CORS, CSP, redirect or framing headers.
- Nothing user-supplied is executed: no scripting in tests or mocks, JSONPath is evaluated by a safe parser,
  YAML is loaded with the safe loader, external `$ref`s are never fetched.
- CORS allows only the configured frontend origin(s), with credentials.

## 6. Known limits

- Rate limits are kept in process memory: fine for a single instance, not shared across instances.
- Mock URLs are capability URLs: anyone with the URL can call the mock (rate-limited). Rotate to revoke.
- Allow-listed public hosts are trusted as targets; choose them with care.
- An authenticated user in `any_public` mode can reach any public host. Use `allowlist` mode for public
  deployments with open registration.
