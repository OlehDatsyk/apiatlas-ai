"""A small, safe JSONPath subset for assertions.

Supported: ``$`` root, ``.name``, ``['name']`` / ``["name"]``, ``[0]``, ``[-1]``, ``[*]`` / ``.*`` and
recursive descent ``..name``. Filters and script expressions are deliberately not supported (no evaluation
of user code).
"""

from __future__ import annotations

import re
from typing import Any

_TOKEN = re.compile(
    r"""
    \.\.(?P<desc>[A-Za-z_$][\w$-]*|\*)      # ..name or ..*
  | \.(?P<name>[A-Za-z_$][\w$-]*|\*)        # .name or .*
  | \[\s*(?P<index>-?\d+)\s*\]              # [0]
  | \[\s*\*\s*\]                            # [*]
  | \[\s*'(?P<sq>(?:[^'\\]|\\.)*)'\s*\]     # ['name']
  | \[\s*"(?P<dq>(?:[^"\\]|\\.)*)"\s*\]     # ["name"]
    """,
    re.VERBOSE,
)
MAX_MATCHES = 1000


class JsonPathError(ValueError):
    pass


def parse(path: str) -> list[tuple[str, Any]]:
    path = path.strip()
    if not path.startswith("$"):
        raise JsonPathError("A JSONPath must start with '$' (for example $.data[0].id).")
    steps: list[tuple[str, Any]] = []
    pos = 1
    while pos < len(path):
        m = _TOKEN.match(path, pos)
        if not m:
            raise JsonPathError(f"Unsupported JSONPath syntax at position {pos}: '{path[pos : pos + 15]}'.")
        if m.group("desc") is not None:
            steps.append(("desc", m.group("desc")))
        elif m.group("name") is not None:
            steps.append(("wild", None) if m.group("name") == "*" else ("key", m.group("name")))
        elif m.group("index") is not None:
            steps.append(("index", int(m.group("index"))))
        elif m.group("sq") is not None:
            steps.append(("key", m.group("sq").replace("\\'", "'")))
        elif m.group("dq") is not None:
            steps.append(("key", m.group("dq").replace('\\"', '"')))
        else:
            steps.append(("wild", None))
        pos = m.end()
    return steps


def _descend(node: Any, name: str, out: list[Any]) -> None:
    stack = [node]
    while stack and len(out) < MAX_MATCHES:
        current = stack.pop()
        if isinstance(current, dict):
            if name == "*":
                out.extend(current.values())
            elif name in current:
                out.append(current[name])
            stack.extend(reversed(list(current.values())))
        elif isinstance(current, list):
            if name == "*":
                out.extend(current)
            stack.extend(reversed(current))


def query(document: Any, path: str) -> list[Any]:
    """All values matched by ``path`` (empty list when nothing matches)."""
    nodes = [document]
    for kind, arg in parse(path):
        nxt: list[Any] = []
        for node in nodes:
            if (kind == "key" and isinstance(node, dict) and arg in node) or (
                kind == "index" and isinstance(node, list) and -len(node) <= arg < len(node)
            ):
                nxt.append(node[arg])
            elif kind == "wild":
                if isinstance(node, dict):
                    nxt.extend(node.values())
                elif isinstance(node, list):
                    nxt.extend(node)
            elif kind == "desc":
                _descend(node, arg, nxt)
        nodes = nxt[:MAX_MATCHES]
        if not nodes:
            break
    return nodes
