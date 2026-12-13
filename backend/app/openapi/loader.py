"""Load JSON or YAML specification text into plain JSON data, safely.

* YAML is parsed with the safe loader (no Python objects).
* Expansion is bounded: YAML aliases can make a small file expand into a huge tree ("billion laughs"), so the
  conversion to plain data counts nodes and stops at MAX_NODES; nesting is limited to MAX_DEPTH.
* YAML-only values are normalised to JSON: integer keys like ``200:`` become "200", dates become ISO strings.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import yaml

MAX_NODES = 2_000_000
MAX_DEPTH = 120


class SpecLoadError(ValueError):
    """The text is not a readable JSON/YAML document. The message is safe to show."""


class _Budget:
    def __init__(self) -> None:
        self.nodes = 0


def _plain(value: Any, budget: _Budget, depth: int = 0) -> Any:
    budget.nodes += 1
    if budget.nodes > MAX_NODES:
        raise SpecLoadError("The document is too large or too deeply aliased to import.")
    if depth > MAX_DEPTH:
        raise SpecLoadError(f"The document is nested more than {MAX_DEPTH} levels deep.")
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key = k.isoformat() if isinstance(k, dt.date | dt.datetime) else str(k)
            if isinstance(k, bool):
                key = "true" if k else "false"
            out[key] = _plain(v, budget, depth + 1)
        return out
    if isinstance(value, list | tuple):
        return [_plain(v, budget, depth + 1) for v in value]
    if isinstance(value, dt.datetime | dt.date):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, float) and value != value:  # NaN is not JSON
        return None
    return value


def load_text(text: str) -> tuple[dict[str, Any], str]:
    """Return (document, "json"|"yaml")."""
    if text.startswith("﻿"):
        text = text[1:]
    stripped = text.lstrip()
    if not stripped:
        raise SpecLoadError("The file is empty.")
    budget = _Budget()
    if stripped[0] in "{[":
        try:
            data = json.loads(text)
            fmt = "json"
        except json.JSONDecodeError as exc:
            raise SpecLoadError(f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}.") from exc
    else:
        try:
            data = yaml.safe_load(text)
            fmt = "yaml"
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
            problem = getattr(exc, "problem", None) or "syntax error"
            raise SpecLoadError(f"Invalid YAML{where}: {problem}.") from exc
        except RecursionError as exc:
            raise SpecLoadError("The YAML document is nested too deeply.") from exc
    try:
        data = _plain(data, budget)
    except RecursionError as exc:
        raise SpecLoadError("The document is nested too deeply.") from exc
    if not isinstance(data, dict):
        raise SpecLoadError("The document must be a JSON/YAML object with 'openapi' or 'swagger' at the top.")
    return data, fmt
