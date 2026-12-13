"""Secret encryption at rest, masking in API responses, and redaction in history and logs."""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.db import get_engine
from app.services import crypto
from app.services.redaction import is_sensitive_header, redact_text, redact_values
from tests.conftest import Account, FakeServer


def raw_rows(sql: str) -> str:
    with get_engine().connect() as conn:
        return str(conn.execute(text(sql)).all())


def test_crypto_round_trip_and_tamper_detection() -> None:
    token = crypto.encrypt("hunter2-secret")
    assert token.startswith(crypto.PREFIX) and "hunter2" not in token
    assert crypto.decrypt(token) == "hunter2-secret"
    assert crypto.decrypt(token[:-4] + "AAAA") is None
    assert crypto.encrypt("same") != crypto.encrypt("same")  # random IV


def test_key_rotation(settings_env: Any) -> None:
    settings_env(SECRETS_ENCRYPTION_KEY="first-key-0123456789abcdef0123456789")
    old = crypto.encrypt("value-1")
    settings_env(
        SECRETS_ENCRYPTION_KEY="second-key-0123456789abcdef012345678,first-key-0123456789abcdef0123456789"
    )
    assert crypto.decrypt(old) == "value-1"


def test_environment_secrets_are_encrypted_and_masked(account: Account) -> None:
    project = account.project()
    env = account.environment(
        project,
        [
            {"name": "apiKey", "value": "sk-test-ABCDEFGHIJ", "secret": True},
            {"name": "host", "value": "example.com"},
        ],
    )
    assert env["variables"][0] == {"name": "apiKey", "value": "********", "secret": True}
    assert env["variables"][1]["value"] == "example.com"
    stored = raw_rows("SELECT variables FROM environments")
    assert "sk-test-ABCDEFGHIJ" not in stored and "enc:v1:" in stored

    # Sending the mask back keeps the stored secret; renaming without a value is refused.
    kept = account.patch(
        account.p(project, f"/environments/{env['id']}"), json={"variables": env["variables"]}
    )
    assert kept.status_code == 200
    assert "enc:v1:" in raw_rows("SELECT variables FROM environments")
    made_plain = [{"name": "apiKey", "value": "********", "secret": False}]
    assert (
        account.patch(
            account.p(project, f"/environments/{env['id']}"), json={"variables": made_plain}
        ).status_code
        == 422
    )
    renamed = [{"name": "otherKey", "value": "********", "secret": True}]
    assert (
        account.patch(
            account.p(project, f"/environments/{env['id']}"), json={"variables": renamed}
        ).status_code
        == 422
    )


def test_invalid_variables(account: Account) -> None:
    project = account.project()
    r = account.post(account.p(project, "/environments"), json={"name": "x", "variables": [{"name": "1bad"}]})
    assert r.status_code == 422
    r = account.post(
        account.p(project, "/environments"), json={"name": "x", "variables": [{"name": "a"}, {"name": "a"}]}
    )
    assert r.status_code == 422


def test_saved_request_and_test_credentials_are_encrypted(account: Account) -> None:
    project = account.project()
    coll = account.post(account.p(project, "/collections"), json={"name": "C"}).json()
    request = {
        "url": "https://api.example.com/",
        "auth": {"type": "basic", "username": "u", "password": "pa55-word-xyz"},
    }
    saved = account.post(
        account.p(project, "/requests"), json={"name": "R", "collection_id": coll["id"], "request": request}
    ).json()
    assert saved["request"]["auth"]["password"] == "********"
    account.post(
        account.p(project, "/tests"),
        json={
            "name": "T",
            "request": {
                **request,
                "auth": {"type": "api_key", "key_name": "k", "key_value": "key-value-123"},
            },
        },
    )
    dump = raw_rows("SELECT request FROM saved_requests") + raw_rows("SELECT request FROM api_tests")
    assert "pa55-word-xyz" not in dump and "key-value-123" not in dump
    listed = account.get(account.p(project, "/tests")).json()
    assert listed[0]["request"]["auth"]["key_value"] == "********"


def test_history_never_stores_credentials(account: Account, api_server: FakeServer) -> None:
    project = account.project()
    api_server.add(
        "api.example.com",
        "GET",
        "/leak",
        lambda r: httpx.Response(
            200, json={"authorization": r.headers.get("authorization"), "url": str(r.url)}
        ),
    )
    env = account.environment(project, [{"name": "tok", "value": "tok-secret-777", "secret": True}])
    result = account.execute(
        project,
        url="https://api.example.com/leak?access_token={{tok}}",
        headers=[{"key": "X-Session-Token", "value": "hdr-secret-888"}],
        auth={"type": "bearer", "token": "bearer-secret-999"},
        environment_id=env["id"],
    )
    stored = raw_rows("SELECT url, request, response FROM request_history")
    for secret in ("tok-secret-777", "hdr-secret-888", "bearer-secret-999"):
        assert secret not in stored, secret
        assert secret not in str(result), secret


def test_redaction_helpers() -> None:
    assert (
        is_sensitive_header("Authorization")
        and is_sensitive_header("X-API-Key")
        and is_sensitive_header("x-auth-token")
    )
    assert is_sensitive_header("Cookie") and not is_sensitive_header("Content-Type")
    assert "sk-ant-" not in redact_text("key sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789")
    assert redact_values("pw=abcdef and abcdef", ["abcdef"]) == "pw=[REDACTED] and [REDACTED]"
    assert redact_values("ab", ["ab"]) == "ab"  # too short to redact safely


def test_logs_are_redacted(caplog: pytest.LogCaptureFixture) -> None:
    from app.main import RedactingFilter

    record = logging.LogRecord(
        "x",
        logging.INFO,
        __file__,
        1,
        "token=%s",
        ("Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcdefghijklmnop",),
        None,
    )
    RedactingFilter().filter(record)
    assert "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0" not in record.getMessage()
