"""T-5233 (issue 503): PoliteHttpClient refuses a robots.txt-disallowed path before any request."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from loto.data.fetcher import PoliteHttpClient
from loto.data.lotteries import LotterySpec
from loto.data.robots import RobotsPolicy

CSV_PATH = "/loto.csv"
ROBOTS_BODY = b"User-Agent: *\nDisallow: /loto.csv\n"
CSV_BODY = b"1,2,3,4,5,6,7\n"
USER_AGENT = "loto-forecast-platform/1.1 (+research; polite downloader)"


@dataclass
class _Server:
    httpd: ThreadingHTTPServer
    url: str
    paths: list[str] = field(default_factory=list)


@pytest.fixture
def server() -> Iterator[_Server]:
    paths: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            paths.append(self.path)
            if self.path == "/robots.txt":
                body = ROBOTS_BODY
            elif self.path == CSV_PATH:
                body = CSV_BODY
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: object) -> None:
            return

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    host, port = httpd.server_address[:2]
    srv = _Server(httpd=httpd, url=f"http://{host}:{port}{CSV_PATH}", paths=paths)
    yield srv
    httpd.shutdown()
    httpd.server_close()


def test_forbidden_path_gets_no_data_request(server: _Server, tmp_path: Path) -> None:
    policy = RobotsPolicy(USER_AGENT, min_interval=0.0)
    client = PoliteHttpClient(retries=1, sleep_sec=0.0, robots=policy)
    spec = LotterySpec(key="mini", display_name="mini loto", url=server.url, kind="csv")
    with pytest.raises(RuntimeError, match="robots.txt"):
        client.fetch_one(spec, tmp_path)
    assert server.paths.count(CSV_PATH) == 0
    assert "/robots.txt" in server.paths
    assert not (tmp_path / "mini.csv").exists()
