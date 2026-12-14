# Project review — APIAtlas AI 1.0.0

Review date: 2026-12-13. Scope: the whole repository (backend, frontend, infrastructure). Method: automated
checks, a read-through of the security-relevant code, a manual click-through of every page in a browser
against a local server, and an end-to-end smoke test against the production Docker image.

## 1. Results of the automated checks

| Check | Result |
| --- | --- |
| `pytest` (backend, real PostgreSQL, mocked HTTP/DNS/AI) | 199 passed |
| `ruff check`, `ruff format --check` | clean |
| `mypy app` | no issues in 47 files |
| `bandit -r app` | no medium/high findings; low findings are false positives (constants such as the `********` mask) |
| `pip-audit` | no known vulnerabilities |
| Alembic upgrade → downgrade → upgrade, `alembic check` | clean, no model/migration drift |
| Frontend `eslint`, `tsc`, `vitest` | clean, 26 passed |
| `vite build` | OK; largest chunk is the code editor (≈151 kB gzip), loaded with the pages that need it |
| Docker image + `smoke_test.py` | 22/22 checks passed |

## 2. Findings and fixes

Severity: **Critical** — exploitable or data-losing; **High** — breaks a requirement; **Medium** — wrong
behaviour users will notice; **Low** — polish.

| # | Area | Finding | Severity | Status |
| --- | --- | --- | --- | --- |
| 1 | Security / deployment | Any signed-in user could send requests to any public host. With open registration on a public server, that makes the deployment a general-purpose (if authenticated, rate-limited) HTTP relay | High | Fixed: `OUTBOUND_MODE=allowlist` + `OUTBOUND_ALLOWED_HOSTS`, enforced on every redirect hop; Render Blueprint defaults to it; CI fails if that default changes; tests added |
| 2 | Code quality | `assert` used for control flow in the assistant and spec routes (stripped under `python -O`) | Medium | Fixed: explicit errors |
| 3 | Types | 12 mypy errors (untyped containers, jsonschema `Resource` API, httpx param merge) | Low | Fixed |
| 4 | Frontend | `Button` defaulted to `type="submit"`, so helper buttons inside forms (add assertion, add header) could submit the surrounding dialog | Medium | Fixed: default `type="button"`; regression test |
| 5 | Frontend | The request editor rendered a `<form>` inside the test dialog's form (invalid HTML, React hydration warning) | Medium | Fixed: only the stand-alone editor is a form |
| 6 | Frontend | Saving a request cleared the response just received | Low | Fixed |
| 7 | Frontend | "Explain a response" labelled facts as "From the specification" although they come from the recorded exchange | Medium | Fixed: separate label, so facts are attributed to their real source |
| 8 | Frontend | Request builder and explorer squeezed at 1024 px (title cut to one letter) | Low | Fixed: columns stack below 1280 px |
| 9 | Frontend | Suite test checkboxes had no accessible name | Low | Fixed |
| 10 | Test runs | Failed assertions without a response showed "expected null · actual null"; doubled full stop in an auth assertion message | Low | Fixed |
| 11 | Docs | Admin role description omitted project sharing | Low | Fixed |

## 3. Review by area

**HTTP client.** Methods, query merge, headers, bodies, auth placement, timeouts and redirects are covered by
tests against mocked servers. Redirects are manual; method rewriting matches browsers; credentials are dropped
across origins. Response bodies are streamed and cut at the size cap; decoding errors are reported, not raised.

**OpenAPI.** 2.0 / 3.0 / 3.1 parsing, `$ref` resolution (local only, cycle-safe), path-parameter checks and
operationId uniqueness are tested. Unsupported features are reported per JSON pointer; the original text is
stored and downloadable unchanged. Validation is structural, not a full meta-schema check — documented as such.

**Test engine.** Assertion parsing is strict (unknown types and bad JSONPath rejected at save time); each
assertion returns pass/fail with expected/actual; a run has a deadline and a per-run test cap; missing
responses mark assertions as errors, not failures.

**AI.** Facts are computed from the spec with pointers; the model only writes suggestions, which are validated
(method and path forced from the spec, unknown parameters/status codes flagged, bodies checked against
schemas). Prompt-injection text in a spec description stays data. Timeouts, retries, quota and the rule-based
fallback are tested with mocked providers. No real provider call was made during this review.

**Security.** SSRF (private ranges, metadata, encoded IPs, IPv6 transition forms, DNS rebinding, redirect
SSRF), credential leakage, log and history redaction, workspace isolation and IDOR, SQL injection (ORM only),
XSS (CSP, React escaping, sandboxed mock responses), rate limiting and the open-proxy risk (finding 1) were
reviewed and are covered by tests. See SECURITY.md.

**Performance.** Endpoint search is scoped to one project through indexed spec keys and capped at 500 rows
(substring matching, no full-text index — fine for the 3 000-endpoint-per-spec cap); history and run lists are paginated;
response bodies stored in history are capped (64 KB); spec size and endpoint count are capped; the global
concurrency limit protects the server's own connections.

## 4. Remaining risks and follow-ups

- Rate limits are per process; a multi-instance deployment needs a shared store.
- Mock URLs are bearer capabilities; there is no per-mock authentication.
- AI suggestions are validated against the spec but can still be unhelpful; they stay labelled.
- AI providers were exercised only with mocked clients; the first real-key run should be watched.
- The Render free database (created 2026-12-14 for https://apiatlas-ai.onrender.com) expires after 30 days, around 2027-01-13.
