# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).

## [1.0.0] — 2026-12-13

First release.

### Added
- Workspaces, accounts, roles (owner / admin / member / viewer), projects with sharing, audit log.
- HTTP client for GET, POST, PUT, PATCH, DELETE, HEAD and OPTIONS with query, headers, JSON / text / XML /
  form / multipart bodies, bearer / basic / API-key auth, timeouts and redirect control; response viewer with
  syntax highlighting, JSON formatting, timing, size, redirect chain and the request as sent.
- Collections with nested folders, environments with encrypted secret variables, request history.
- OpenAPI 2.0, 3.0.x and 3.1.x import (JSON / YAML): structural validation report, endpoint extraction and
  search, original document preserved, Markdown docs, collection generation; unsupported parts reported with
  JSON pointers.
- Tests with status, header, JSONPath, body text, JSON Schema, response time, size and auth assertions; suites
  and run history.
- Mock API builder with capability URLs, routes from documented examples and in-process dispatch.
- Assistant (Anthropic, OpenAI, Gemini or rule-based) for seven tasks, separating specification facts from
  labelled, spec-checked suggestions.
- Outbound guard: DNS-checked, IP-pinned requests; private / metadata blocking on every redirect hop;
  limits and rate limiting; `OUTBOUND_MODE=allowlist` for public deployments.
- Docker image, Docker Compose stack, free-tier Render Blueprint, one-click launchers, GitHub Actions CI,
  end-to-end smoke test.

### Verified
- Backend: 199 tests, ruff, mypy, bandit, pip-audit, Alembic upgrade / downgrade / drift check.
- Frontend: ESLint, TypeScript, 26 tests, production build.
- Docker (production mode): `smoke_test.py` — 22 of 22 checks passed.
- Manual click-through of every page in a browser (see PROJECT_REVIEW.md).
