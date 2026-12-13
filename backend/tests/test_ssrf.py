"""SSRF protection: private/internal addresses, metadata services, DNS rebinding, ports, schemes, allow-lists."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.engine import netguard
from tests.conftest import Account, FakeServer


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://127.8.9.10:8080/",
        "http://localhost/",  # resolves (fake DNS below) to loopback
        "http://10.0.0.5/",
        "http://172.16.3.4/",
        "http://192.168.1.1/",
        "http://100.64.0.1/",  # carrier-grade NAT
        "http://0.0.0.0/",
        "http://[::1]/",
        "http://[fd00::1]/",
        "http://[fe80::1]/",
        "http://[::ffff:127.0.0.1]/",  # IPv4-mapped IPv6
        "http://[::ffff:a9fe:a9fe]/",  # IPv4-mapped metadata address
        "http://[2002:7f00:1::]/",  # 6to4 wrapping 127.0.0.1
        "http://[64:ff9b::a9fe:a9fe]/",  # NAT64 wrapping 169.254.169.254
        "http://169.254.169.254/latest/meta-data/",
        "http://[fd00:ec2::254]/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://224.0.0.1/",
        "http://255.255.255.255/",
    ],
)
def test_private_and_metadata_targets_are_blocked(url: str, fake_dns: dict[str, list[str]]) -> None:
    fake_dns["localhost"] = ["127.0.0.1"]
    with pytest.raises(netguard.TargetError):
        netguard.check_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://2130706433/",  # decimal 127.0.0.1
        "http://0x7f.0.0.1/",
        "http://0x7f000001/",
        "http://017700000001/",  # octal
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
        "dict://127.0.0.1:11211/",
        "ftp://example.com/",
        "http://user:pass@example.com/",
        "http://example.com:22/",
        "http://example.com:6379/",
        "http://example.com:5432/",
        "http://exa mple.com/",
        "http://example.com\\@evil.com/",
    ],
)
def test_unsafe_url_forms_are_rejected(url: str) -> None:
    with pytest.raises(netguard.TargetError):
        netguard.parse_url(url)


def test_public_targets_are_allowed(fake_dns: dict[str, list[str]]) -> None:
    fake_dns["api.example.com"] = ["93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"]
    target = netguard.check_url("https://api.example.com/v1")
    assert target.ips == ["93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946"]
    assert netguard.check_url("http://8.8.8.8/").ips == ["8.8.8.8"]


def test_dns_answers_with_any_private_address_are_refused(fake_dns: dict[str, list[str]]) -> None:
    # DNS rebinding style answer: one public and one internal address.
    fake_dns["rebind.example.com"] = ["93.184.216.34", "10.0.0.7"]
    with pytest.raises(netguard.TargetError, match="resolves to"):
        netguard.check_url("http://rebind.example.com/")


def test_dns_rebinding_between_check_and_connect_is_impossible(
    account: Account, api_server: FakeServer, fake_dns: dict[str, list[str]]
) -> None:
    """The engine resolves once, validates, and connects to that exact address (Host header carries the name)."""
    project = account.project()
    answers = iter([["93.184.216.34"], ["127.0.0.1"]])
    fake_dns.pop("api.example.com")

    calls: list[str] = []

    def flipping(host: str, port: int) -> list[str]:
        calls.append(host)
        return next(answers)

    import app.engine.netguard as ng

    original = ng.resolve
    ng.resolve = flipping
    try:
        api_server.add("api.example.com", "GET", "/x", httpx.Response(200, json={}))
        result = account.execute(project, url="http://api.example.com/x")
    finally:
        ng.resolve = original
    assert result["status_code"] == 200
    assert calls == ["api.example.com"]  # resolved exactly once
    assert api_server.last.url.host == "93.184.216.34"


def test_api_refuses_internal_targets(
    account: Account, api_server: FakeServer, fake_dns: dict[str, list[str]]
) -> None:
    project = account.project()
    fake_dns["intranet.corp"] = ["10.1.2.3"]
    for url in (
        "http://127.0.0.1:8000/api/health",
        "http://intranet.corp/",
        "http://169.254.169.254/",
        "http://[::1]:5432/",
    ):
        result = account.execute(project, url=url)
        assert result["error"]["type"] == "blocked", url
        assert result["status_code"] is None
    assert api_server.requests == []


def test_allowlist_opens_only_listed_private_hosts(settings_env: Any, fake_dns: dict[str, list[str]]) -> None:
    settings_env(TARGET_ALLOWLIST="localhost,127.0.0.1")
    fake_dns["localhost"] = ["127.0.0.1"]
    fake_dns["db.internal"] = ["10.0.0.9"]
    assert netguard.check_url("http://localhost:3000/").ips == ["127.0.0.1"]
    assert netguard.check_url("http://127.0.0.1:3000/").ips == ["127.0.0.1"]
    with pytest.raises(netguard.TargetError):
        netguard.check_url("http://db.internal/")
    with pytest.raises(netguard.TargetError):
        netguard.check_url("http://10.0.0.9/")
    # Metadata stays blocked even when explicitly allow-listed.
    settings_env(TARGET_ALLOWLIST="169.254.169.254")
    with pytest.raises(netguard.TargetError):
        netguard.check_url("http://169.254.169.254/")


def test_private_targets_flag_is_ignored_in_production(settings_env: Any) -> None:
    settings_env(ALLOW_PRIVATE_TARGETS="true")
    assert netguard.check_url("http://192.168.0.10/").ips == ["192.168.0.10"]
    settings_env(APP_ENV="production", JWT_SECRET_KEY="x" * 40)
    with pytest.raises(netguard.TargetError):
        netguard.check_url("http://192.168.0.10/")


def test_unwrap_helpers() -> None:
    assert netguard.blocked_reason("::ffff:10.0.0.1", allow_private=False)
    assert netguard.blocked_reason("93.184.216.34", allow_private=False) is None
    assert netguard.blocked_reason("169.254.169.254", allow_private=True)  # never allowed
    assert netguard.blocked_reason("not-an-ip", allow_private=True)


def test_meta_reports_network_policy(client: Any) -> None:
    meta = client.get("/api/meta").json()
    assert meta["network"] == {
        "private_targets_allowed": False,
        "allowlist_enabled": False,
        "outbound_mode": "any_public",
        "outbound_hosts": [],
    }
    assert "GET" in meta["methods"]
    assert meta["openapi_versions"] == ["2.0", "3.0.x", "3.1.x"]


def test_outbound_allowlist_mode_limits_public_hosts(
    settings_env: Any, fake_dns: dict[str, list[str]]
) -> None:
    settings_env(OUTBOUND_MODE="allowlist", OUTBOUND_ALLOWED_HOSTS="api.example.com, *.trusted.dev")
    fake_dns["api.example.com"] = ["93.184.216.34"]
    fake_dns["v2.trusted.dev"] = ["93.184.216.35"]
    fake_dns["evil.example.org"] = ["93.184.216.36"]
    fake_dns["trusted.dev.evil.org"] = ["93.184.216.37"]
    assert netguard.check_url("https://api.example.com/v1").ips == ["93.184.216.34"]
    assert netguard.check_url("https://v2.trusted.dev/").ips == ["93.184.216.35"]
    for url in ("https://evil.example.org/", "https://trusted.dev.evil.org/", "https://trusted.dev/"):
        with pytest.raises(netguard.TargetError, match="operator approved"):
            netguard.check_url(url)
    # The allow-list never re-opens internal addresses: address checks still run afterwards.
    settings_env(OUTBOUND_ALLOWED_HOSTS="intranet.corp")
    fake_dns["intranet.corp"] = ["10.0.0.5"]
    with pytest.raises(netguard.TargetError, match="private"):
        netguard.check_url("http://intranet.corp/")


def test_outbound_allowlist_mode_blocks_redirects_and_keeps_mocks(
    account: Account, api_server: FakeServer, settings_env: Any
) -> None:
    settings_env(OUTBOUND_MODE="allowlist", OUTBOUND_ALLOWED_HOSTS="api.example.com")
    project = account.project()
    api_server.add("api.example.com", "GET", "/ok", httpx.Response(200, json={"ok": True}))
    api_server.add(
        "api.example.com",
        "GET",
        "/away",
        httpx.Response(302, headers={"Location": "https://elsewhere.example.net/"}),
    )
    assert account.execute(project, url="https://api.example.com/ok")["status_code"] == 200
    away = account.execute(project, url="https://api.example.com/away")
    assert away["error"]["type"] == "blocked"
    assert "elsewhere.example.net" in away["error"]["message"]
    other = account.execute(project, url="https://www.example.org/")
    assert other["error"]["type"] == "blocked"
    # This server's own mock APIs are answered in-process and stay usable.
    mock = account.post(account.p(project, "/mocks"), json={"name": "M"}).json()
    account.post(account.p(project, f"/mocks/{mock['id']}/routes"), json={"path": "/ping"})
    assert account.execute(project, url=f"{mock['url']}/ping")["status_code"] == 200
    meta = account.client.get("/api/meta").json()["network"]
    assert meta["outbound_mode"] == "allowlist" and meta["outbound_hosts"] == ["api.example.com"]
