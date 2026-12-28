"""T-5231: fetch_one revalidates with ETag by default; offline=True is the only no-request path."""

from __future__ import annotations

import hashlib
import socket
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from loto.data.fetcher import PoliteHttpClient
from loto.data.lotteries import LotterySpec

ROWS = ["1,2,3,4,5,6,7", "2,3,4,5,6,7,8"]
BODY = "1,2,3,4,5,6,7\n2,3,4,5,6,7,8\n"


def _etag(body: bytes) -> str:
    return '"' + hashlib.sha256(body).hexdigest()[:16] + '"'


@dataclass
class _Server:
    httpd: ThreadingHTTPServer
    url: str
    rows: list[str]
    calls: list[tuple[str, str | None]] = field(default_factory=list)


@pytest.fixture
def server() -> Iterator[_Server]:
    rows = list(ROWS)
    calls: list[tuple[str, str | None]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = ("\n".join(rows) + "\n").encode()
            calls.append((self.path, self.headers.get("If-None-Match")))
            if self.headers.get("If-None-Match") == _etag(body):
                self.send_response(304)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.send_header("ETag", _etag(body))
            self.send_header("Last-Modified", "Sun, 27 Dec 2026 09:00:00 GMT")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: object) -> None:
            return

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    host, port = httpd.server_address[:2]
    srv = _Server(httpd=httpd, url=f"http://{host}:{port}/loto.csv", rows=rows, calls=calls)
    yield srv
    httpd.shutdown()
    httpd.server_close()


def _spec(url: str) -> LotterySpec:
    return LotterySpec(key="mini", display_name="mini loto", url=url, kind="csv")


def _client() -> PoliteHttpClient:
    return PoliteHttpClient(retries=1, sleep_sec=0.0)


def test_second_fetch_without_force_receives_new_row(server: _Server, tmp_path: Path) -> None:
    client = _client()
    raw = tmp_path / "raw"
    spec = _spec(server.url)
    first = client.fetch_one(spec, raw)
    assert first.status_code == 200
    csv = raw / f"{spec.key}.csv"
    assert csv.read_text() == BODY
    server.rows.append("3,4,5,6,7,8,9")
    second = client.fetch_one(spec, raw)
    assert len(server.calls) == 2
    assert server.calls[1][1] == first.etag
    assert second.reused is False
    assert csv.read_text() == BODY + "3,4,5,6,7,8,9\n"


def test_304_reuses_stored_version_and_three_states_stay_distinct(
    server: _Server, tmp_path: Path
) -> None:
    client = _client()
    raw = tmp_path / "raw"
    spec = _spec(server.url)
    first = client.fetch_one(spec, raw)
    assert first.state == "UPDATED"
    second = client.fetch_one(spec, raw)
    assert second.status_code == 304
    assert second.state == "NOT_MODIFIED"
    assert second.reused is True
    assert second.etag == first.etag
    assert second.sha256 == first.sha256
    sent = len(server.calls)
    third = client.fetch_one(spec, raw, offline=True)
    assert len(server.calls) == sent
    assert third.state == "OFFLINE_CACHE"
    assert third.reused is True
    csv = raw / f"{spec.key}.csv"
    assert csv.read_text() == BODY
    states = {first.state, second.state, third.state}
    assert states == {"UPDATED", "NOT_MODIFIED", "OFFLINE_CACHE"}


def test_requests_never_leave_the_local_server(
    server: _Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client()
    raw = tmp_path / "raw"
    real_connect = socket.socket.connect
    hosts: list[str] = []

    def spy(self: socket.socket, address: tuple[str, int]) -> None:
        hosts.append(address[0])
        real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", spy)
    client.fetch_one(_spec(server.url), raw)
    client.fetch_one(_spec(server.url), raw, force=True)
    assert hosts == ["127.0.0.1", "127.0.0.1"]
