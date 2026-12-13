"""OpenAPI 3.0 / 3.1 and Swagger 2.0 import: parsing, validation findings, refs and the endpoint explorer."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from app.openapi.loader import SpecLoadError, load_text
from app.openapi.parser import parse_spec
from tests.conftest import PETSTORE_30, Account

YAML_31 = """
openapi: 3.1.0
info:
  title: Orders
  version: "2"
jsonSchemaDialect: https://json-schema.org/draft/2020-12/schema
servers:
  - url: https://{region}.orders.example.com
    variables:
      region: {default: eu}
paths:
  /orders/{orderId}:
    get:
      operationId: getOrder
      parameters:
        - {name: orderId, in: path, required: true, schema: {type: string, format: uuid}}
        - {name: expand, in: query, schema: {type: [string, "null"]}}
      responses:
        "200":
          description: An order
          content:
            application/json:
              schema: {$ref: "#/components/schemas/Order"}
          links:
            customer: {operationId: getCustomer}
        default:
          description: Error
webhooks:
  orderShipped:
    post:
      responses: {"200": {description: ok}}
components:
  schemas:
    Order:
      type: object
      properties:
        id: {type: string}
        items: {type: array, items: {$ref: "#/components/schemas/Order"}}
"""

SWAGGER_20 = {
    "swagger": "2.0",
    "info": {"title": "Legacy", "version": "1.0"},
    "host": "legacy.example.com",
    "basePath": "/api",
    "schemes": ["https"],
    "securityDefinitions": {"key": {"type": "apiKey", "in": "header", "name": "X-Key"}},
    "paths": {
        "/upload": {
            "post": {
                "consumes": ["multipart/form-data"],
                "parameters": [{"name": "file", "in": "formData", "type": "file", "required": True}],
                "responses": {"200": {"description": "ok"}},
            }
        },
        "/users": {
            "post": {
                "parameters": [
                    {"name": "body", "in": "body", "required": True, "schema": {"$ref": "#/definitions/User"}}
                ],
                "responses": {"201": {"description": "created", "schema": {"$ref": "#/definitions/User"}}},
            }
        },
    },
    "definitions": {
        "User": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}}
    },
}


def codes(parsed: Any) -> set[str]:
    return {i.code for i in parsed.issues}


# --------------------------------------------------------------------------- parser


def test_openapi_30_json() -> None:
    parsed = parse_spec(json.dumps(PETSTORE_30))
    assert parsed.spec_version == "3.0.3" and parsed.source_format == "json"
    assert parsed.title == "Pet Store" and parsed.api_version == "1.2.0"
    assert parsed.errors == []
    by_key = {(e["method"], e["path"]): e for e in parsed.endpoints}
    assert set(by_key) == {
        ("GET", "/pets"),
        ("POST", "/pets"),
        ("GET", "/pets/{petId}"),
        ("DELETE", "/pets/{petId}"),
        ("GET", "/health"),
    }
    get_pet = by_key[("GET", "/pets/{petId}")]
    assert get_pet["parameters"][0]["name"] == "petId" and get_pet["parameters"][0]["in"] == "path"
    assert get_pet["operation_id"] == "getPet"
    create = by_key[("POST", "/pets")]
    assert create["request_body"]["required"] is True
    assert create["request_body"]["content"][0]["schema"] == {"$ref": "#/components/schemas/NewPet"}
    assert [r["status"] for r in create["responses"]] == ["201", "422"]
    schemes = {s["name"]: s for s in parsed.security_schemes}
    assert schemes["bearerAuth"]["scheme"] == "bearer"
    assert schemes["apiKey"]["in"] == "header"
    assert by_key[("DELETE", "/pets/{petId}")]["security"] == [{"apiKey": []}]
    assert by_key[("GET", "/health")]["security"] == []


def test_openapi_31_yaml_and_unsupported_features_are_reported() -> None:
    parsed = parse_spec(YAML_31)
    assert parsed.spec_version == "3.1.0" and parsed.source_format == "yaml"
    assert parsed.servers[0]["url"] == "https://eu.orders.example.com"
    found = codes(parsed)
    assert {"webhooks", "links", "schema_dialect"} <= found
    # Recursive schema is kept, not expanded forever.
    assert parsed.endpoints[0]["responses"][0]["content"][0]["schema"] == {
        "$ref": "#/components/schemas/Order"
    }


def test_swagger_20_is_normalised() -> None:
    parsed = parse_spec(json.dumps(SWAGGER_20))
    assert parsed.spec_version == "2.0"
    assert parsed.servers[0]["url"] == "https://legacy.example.com/api"
    users = next(e for e in parsed.endpoints if e["path"] == "/users")
    assert users["request_body"]["content"][0]["media_type"] == "application/json"
    assert users["responses"][0]["content"][0]["schema"] == {"$ref": "#/definitions/User"}
    upload = next(e for e in parsed.endpoints if e["path"] == "/upload")
    assert upload["request_body"]["content"][0]["media_type"] == "multipart/form-data"
    assert "file_upload" in codes(parsed)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "empty"),
        ("{bad json", "Invalid JSON"),
        ("a: [unclosed", "Invalid YAML"),
        ("[1, 2]", "must be a JSON/YAML object"),
    ],
)
def test_unreadable_documents(text: str, message: str) -> None:
    with pytest.raises(SpecLoadError, match=message):
        load_text(text)


def test_yaml_alias_bomb_is_refused() -> None:
    bomb = "a: &a ['x','x','x','x','x','x','x','x','x']\n"
    for i in range(1, 10):
        prev = chr(ord("a") + i - 1)
        cur = chr(ord("a") + i)
        bomb += f"{cur}: &{cur} [*{prev},*{prev},*{prev},*{prev},*{prev},*{prev},*{prev},*{prev},*{prev}]\n"
    bomb += "openapi: 3.0.0\n"
    with pytest.raises(SpecLoadError, match="too large"):
        load_text(bomb)


def test_not_openapi_and_unsupported_versions() -> None:
    assert "not_openapi" in codes(parse_spec('{"hello": "world"}'))
    unsupported = parse_spec('{"openapi": "4.0.0", "info": {"title": "x", "version": "1"}, "paths": {}}')
    assert unsupported.spec_version == "" or "unsupported_version" in codes(unsupported)
    assert "unsupported_version" in codes(parse_spec('{"swagger": "1.2"}'))


def test_structural_errors_are_reported_with_pointers() -> None:
    doc = copy.deepcopy(PETSTORE_30)
    del doc["info"]["title"]
    doc["paths"]["/pets/{petId}"]["parameters"][0]["required"] = False
    doc["paths"]["/broken/{id}"] = {"get": {"responses": {"200": {}}}}
    doc["paths"]["/pets"]["get"]["security"] = [{"nope": []}]
    doc["paths"]["/pets"]["get"]["responses"]["2000"] = {"description": "bad"}
    doc["paths"]["/pets"]["post"]["operationId"] = "listPets"
    doc["paths"]["/pets"]["get"]["parameters"].append({"$ref": "#/components/parameters/Missing"})
    doc["paths"]["nopath"] = {}
    parsed = parse_spec(json.dumps(doc))
    found = codes(parsed)
    for code in (
        "missing_title", "path_param_not_required", "undeclared_path_param", "missing_response_description",
        "undefined_security_scheme", "invalid_status_code", "duplicate_operation_id", "unresolved_ref", "invalid_path",
    ):  # fmt: skip
        assert code in found, code
    pointers = {i.code: i.pointer for i in parsed.issues}
    assert pointers["missing_title"] == "/info/title"
    assert pointers["undeclared_path_param"].startswith("/paths/~1broken~1{id}")


def test_external_refs_callbacks_and_trace_are_not_dropped_silently() -> None:
    doc = copy.deepcopy(PETSTORE_30)
    doc["paths"]["/pets"]["get"]["responses"]["200"]["content"]["application/json"]["schema"] = {
        "$ref": "https://schemas.example.com/pet.json"
    }
    doc["paths"]["/pets"]["post"]["callbacks"] = {
        "onEvent": {"{$request.body#/url}": {"post": {"responses": {"200": {"description": "ok"}}}}}
    }
    doc["paths"]["/pets"]["trace"] = {"responses": {"200": {"description": "ok"}}}
    doc["paths"]["/pets"]["x-internal"] = True
    doc["components"]["securitySchemes"]["oauth"] = {
        "type": "oauth2",
        "flows": {"clientCredentials": {"tokenUrl": "https://auth.example.com/token", "scopes": {}}},
    }
    doc["components"]["securitySchemes"]["mtls"] = {"type": "mutualTLS"}
    parsed = parse_spec(json.dumps(doc))
    found = codes(parsed)
    assert {
        "external_ref",
        "callbacks",
        "unsupported_method",
        "oauth_flow_not_executed",
        "unsupported_security",
        "vendor_extensions",
    } <= found
    assert not any(e["method"] == "TRACE" for e in parsed.endpoints)
    # The parsed document keeps everything (including what was not imported).
    assert "trace" in parsed.document["paths"]["/pets"]


# --------------------------------------------------------------------------- API


@pytest.fixture
def project(account: Account) -> dict[str, Any]:
    return account.project()


def test_import_preserves_the_original_and_lists_endpoints(account: Account, project: dict[str, Any]) -> None:
    original = json.dumps(PETSTORE_30, indent=4) + "\n\n"
    spec = account.import_spec(project, original, name="Pets")
    assert spec["name"] == "Pets" and spec["spec_version"] == "3.0.3"
    assert spec["endpoint_count"] == 5 and spec["error_count"] == 0
    download = account.get(account.p(project, f"/specs/{spec['id']}/original"))
    assert download.status_code == 200
    assert download.text == original  # byte-for-byte
    assert download.headers["content-disposition"].startswith("attachment;")
    assert download.headers["content-type"].startswith("text/plain")

    yaml_spec = account.import_spec(project, YAML_31)
    assert yaml_spec["source_format"] == "yaml" and yaml_spec["warning_count"] >= 2
    assert account.get(account.p(project, f"/specs/{yaml_spec['id']}/original")).text == YAML_31


def test_import_rejects_unreadable_and_non_openapi(account: Account, project: dict[str, Any]) -> None:
    r = account.post(account.p(project, "/specs"), json={"content": "{nope"})
    assert r.status_code == 422 and "Invalid JSON" in r.json()["detail"]["message"]
    r = account.post(account.p(project, "/specs"), json={"content": '{"a": 1}'})
    assert r.status_code == 422 and "not an OpenAPI" in r.json()["detail"]["message"]


def test_specs_with_errors_are_kept_with_their_findings(account: Account, project: dict[str, Any]) -> None:
    doc = copy.deepcopy(PETSTORE_30)
    doc["paths"]["/pets"]["get"]["security"] = [{"missing": []}]
    spec = account.import_spec(project, doc)
    assert spec["error_count"] == 1
    assert spec["issues"][0]["code"] == "undefined_security_scheme"
    assert spec["issues"][0]["pointer"] == "/paths/~1pets/get/security/0"


def test_validate_without_saving(account: Account, project: dict[str, Any]) -> None:
    r = account.post(account.p(project, "/specs/validate"), json={"content": YAML_31})
    assert r.status_code == 200
    report = r.json()
    assert report["valid"] is True and report["spec_version"] == "3.1.0"
    assert account.get(account.p(project, "/specs")).json() == []


def test_size_limit(account: Account, project: dict[str, Any], settings_env: Any) -> None:
    settings_env(MAX_SPEC_BYTES="10000")
    doc = copy.deepcopy(PETSTORE_30)
    doc["info"]["description"] = "x" * 20_000
    r = account.post(account.p(project, "/specs"), json={"content": json.dumps(doc)})
    assert r.status_code == 413


def test_endpoint_search_detail_and_draft(account: Account, project: dict[str, Any]) -> None:
    account.import_spec(project, PETSTORE_30)
    everything = account.get(account.p(project, "/endpoints")).json()
    assert everything["total"] == 5
    found = account.get(account.p(project, "/endpoints"), params={"q": "pet create"}).json()
    assert [(e["method"], e["path"]) for e in found["items"]] == [("POST", "/pets")]
    assert account.get(account.p(project, "/endpoints"), params={"method": "delete"}).json()["total"] == 1
    assert account.get(account.p(project, "/endpoints"), params={"tag": "pets"}).json()["total"] == 4
    # LIKE wildcards in the query are literal.
    assert account.get(account.p(project, "/endpoints"), params={"q": "%"}).json()["total"] == 0

    get_pet = account.get(account.p(project, "/endpoints"), params={"q": "getPet"}).json()["items"][0]
    detail = account.get(account.p(project, f"/endpoints/{get_pet['id']}")).json()
    schema = detail["resolved"]["responses"][0]["content"][0]["schema"]
    assert schema["properties"]["owner"]["properties"]["email"]["format"] == "email"  # nested $ref inlined
    assert detail["effective_security"] == [{"bearerAuth": []}]

    draft = account.get(account.p(project, f"/endpoints/{get_pet['id']}/draft")).json()
    assert draft["source"] == "specification"
    # No example in the spec: a named placeholder, never an invented value.
    assert draft["request"]["url"] == "https://api.example.com/v1/pets/{{petId}}"
    assert draft["request"]["auth"]["type"] == "bearer" and draft["request"]["auth"]["token"] == "{{token}}"

    create = account.get(account.p(project, "/endpoints"), params={"q": "createPet"}).json()["items"][0]
    body = json.loads(
        account.get(account.p(project, f"/endpoints/{create['id']}/draft")).json()["request"]["body"]["raw"]
    )
    assert set(body) <= {"name", "tag"} and "name" in body


def test_docs_collection_reimport_and_delete(account: Account, project: dict[str, Any]) -> None:
    spec = account.import_spec(project, PETSTORE_30)
    docs = account.get(account.p(project, f"/specs/{spec['id']}/docs")).json()
    assert docs["filename"].endswith(".md")
    assert "Nothing here is AI-generated" in docs["markdown"] and "/pets/{petId}" in docs["markdown"]

    created = account.post(account.p(project, f"/specs/{spec['id']}/collection")).json()
    assert len(created["requests"]) == 5
    tree = account.get(account.p(project, "/collections")).json()
    assert [f["name"] for f in tree[0]["folders"]] == ["pets"]

    doc = copy.deepcopy(PETSTORE_30)
    doc["paths"]["/stores"] = {"get": {"responses": {"200": {"description": "ok"}}}}
    updated = account.put(
        account.p(project, f"/specs/{spec['id']}"), json={"content": json.dumps(doc)}
    ).json()
    assert updated["endpoint_count"] == 6
    # Saved requests survive a re-import (their endpoint link is cleared).
    assert len(account.get(account.p(project, "/collections")).json()[0]["requests"]) == 5

    assert account.delete(account.p(project, f"/specs/{spec['id']}")).status_code == 204
    assert account.get(account.p(project, "/endpoints")).json()["total"] == 0
