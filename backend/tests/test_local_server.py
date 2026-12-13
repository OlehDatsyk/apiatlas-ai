"""Real sockets against a throw-away HTTP server on 127.0.0.1 (allow-listed for these tests only).

These check behaviour the mock transport cannot show: streamed size limits, slow servers, refused connections.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from tests.conftest import Account


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:  # keep test output quiet
        return

    def do_GET(self) -> None:
        if self.path == "/big":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(5_000_000))
            self.end_headers()
            try:
                for _ in range(50):
                    self.wfile.write(b"x" * 100_000)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
        elif self.path == "/slow":
            time.sleep(2)
            self._json(200, b'{"slow": true}')
        elif self.path == "/drip":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            try:
                for _ in range(30):
                    self.wfile.write(b"x" * 10)
                    self.wfile.flush()
                    time.sleep(0.1)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/json")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path == "/json":
            self._json(200, b'{"hello": "world"}')
        else:
            self._json(404, b'{"error": "not found"}')

    def _json(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return  # the client gave up (timeout tests)


@pytest.fixture
def local_server(monkeypatch: pytest.MonkeyPatch, settings_env: Any) -> Iterator[str]:
    from app.engine import engine

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(engine, "transport_factory", None)  # real network stack, loopback only
    settings_env(TARGET_ALLOWLIST="127.0.0.1")
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_real_request_and_redirect(account: Account, local_server: str) -> None:
    project = account.project()
    result = account.execute(project, url=f"{local_server}/redirect")
    assert result["status_code"] == 200 and result["json_valid"]
    assert result["redirects"][0]["status"] == 302
    assert result["duration_ms"] >= 0


def test_streamed_size_limit(account: Account, local_server: str, settings_env: Any) -> None:
    settings_env(MAX_RESPONSE_BYTES="65536")
    project = account.project()
    started = time.perf_counter()
    result = account.execute(project, url=f"{local_server}/big")
    assert result["truncated"] is True
    assert result["size_bytes"] == 65536
    assert time.perf_counter() - started < 5


def test_slow_server_times_out(account: Account, local_server: str) -> None:
    project = account.project()
    started = time.perf_counter()
    result = account.execute(project, url=f"{local_server}/slow", timeout_ms=500)
    assert result["error"]["type"] == "timeout"
    assert time.perf_counter() - started < 1.9


def test_total_deadline_covers_slow_bodies(account: Account, local_server: str) -> None:
    """A server that keeps sending a byte now and then cannot hold the request past its timeout."""
    project = account.project()
    started = time.perf_counter()
    result = account.execute(project, url=f"{local_server}/drip", timeout_ms=700)
    assert result["error"]["type"] == "timeout"
    assert time.perf_counter() - started < 2.5


def test_connection_refused(account: Account, local_server: str) -> None:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()  # nothing listens here now
    project = account.project()
    result = account.execute(project, url=f"http://127.0.0.1:{port}/", timeout_ms=2000)
    assert result["error"]["type"] in ("connection_failed", "timeout")
    assert result["status_code"] is None


def test_loopback_is_blocked_without_allowlist(
    account: Account, local_server: str, settings_env: Any
) -> None:
    settings_env(TARGET_ALLOWLIST="")
    project = account.project()
    result = account.execute(project, url=f"{local_server}/json")
    assert result["error"]["type"] == "blocked"
