"""JSON Schema validation of response bodies.

Schemas from an imported spec are validated with their ``$ref``s resolved inside that spec only: the spec is
registered as one in-memory resource and no retrieval function is configured, so a schema can never make the
server fetch a URL. OpenAPI 3.0 / Swagger 2.0 schemas are converted to JSON Schema draft 7 first (nullable,
boolean exclusive bounds); OpenAPI 3.1 schemas are JSON Schema 2020-12 already.
"""

from __future__ import annotations

import copy
import threading
from collections import OrderedDict
from typing import Any

from jsonschema import Draft7Validator, Draft202012Validator
from jsonschema.exceptions import SchemaError
from referencing import Registry
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT7, DRAFT202012

from app.openapi.refs import to_json_schema

SPEC_URI = "urn:apiatlas:spec"
ROOT_KEY = "x-apiatlas-validation-root"
MAX_ERRORS = 10
_cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
_lock = threading.Lock()


def _converted(cache_key: str, document: dict[str, Any], version: str) -> dict[str, Any]:
    with _lock:
        if cache_key in _cache:
            _cache.move_to_end(cache_key)
            return _cache[cache_key]
    converted = to_json_schema(copy.deepcopy(document), version)
    with _lock:
        _cache[cache_key] = converted
        while len(_cache) > 8:
            _cache.popitem(last=False)
    return converted


def _format_path(path: Any) -> str:
    out = "$"
    for part in path:
        out += f"[{part}]" if isinstance(part, int) else f".{part}"
    return out


def validate(
    instance: Any,
    schema: dict[str, Any],
    *,
    document: dict[str, Any] | None = None,
    version: str = "3.1.0",
    cache_key: str | None = None,
) -> list[str]:
    """Return a list of human-readable problems (empty when the body matches)."""
    is_31 = version.startswith("3.1") or document is None
    validator_cls = Draft202012Validator if is_31 else Draft7Validator
    spec = DRAFT202012 if is_31 else DRAFT7
    try:
        if document is not None:
            doc = dict(_converted(cache_key or str(id(document)), document, version))
            doc[ROOT_KEY] = to_json_schema(schema, version)
            registry: Registry[Any] = Registry().with_resource(SPEC_URI, spec.create_resource(doc))
            root: dict[str, Any] = {"$ref": f"{SPEC_URI}#/{ROOT_KEY}"}
            validator = validator_cls(root, registry=registry)
        else:
            validator_cls.check_schema(schema)
            validator = validator_cls(schema, registry=Registry())
        problems = []
        for error in validator.iter_errors(instance):
            problems.append(f"{_format_path(error.absolute_path)}: {error.message[:300]}")
            if len(problems) >= MAX_ERRORS:
                problems.append("(more problems not shown)")
                break
        return problems
    except SchemaError as exc:
        return [f"The schema itself is invalid: {exc.message[:300]}"]
    except Unresolvable as exc:
        return [f"The schema contains a reference that cannot be resolved locally: {exc}"]
    except RecursionError:
        return ["The schema is too deeply recursive to validate."]
