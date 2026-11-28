"""The public landing page's sign-ups reach the app's waiting list.

The landing page (alpeak.ai) runs on Cloudflare, keeps sign-ups there, and the app pulls
them in when the owner opens the list in Admin (site/functions/api/waitlist.js; the real
function is tested in site/test/). Here a small HTTP server on localhost speaks the same
protocol, so the app's real client goes over a real socket.

1. Opening the list brings new sign-ups in, with their date, and empties them there.
2. Nothing is lost when the landing page can't be reached: the app's own list still shows
   and the sign-ups wait there for the next open.
3. Without the setting the app doesn't call out at all.
4. A strange answer from there (not a list, odd rows, bad addresses) never breaks the
   Admin list, and the header tells Admin whether the sign-ups came in.
5. The import respects this list's own cap: what doesn't fit stays there.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest

from app.config import get_settings
from app.routers import waitlist
from tests.test_tenancy import OWNER, two_user_client

TOKEN = "t" * 40


class _Landing(BaseHTTPRequestHandler):
    rows: ClassVar[list] = []
    calls: ClassVar[list[str]] = []

    def _ok(self) -> bool:
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self.send_response(404)
            self.end_headers()
            return False
        return True

    def do_GET(self) -> None:
        self.calls.append("GET")
        if not self._ok():
            return
        body = json.dumps(self.rows).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_DELETE(self) -> None:
        self.calls.append("DELETE")
        if not self._ok():
            return
        gone = set(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["emails"])
        type(self).rows = [r for r in self.rows if not (isinstance(r, dict) and r.get("email") in gone)]
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def landing() -> Iterator[str]:
    _Landing.rows = []
    _Landing.calls = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Landing)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/api/waitlist"
    server.shutdown()


def _client(url: str, token: str = TOKEN):
    os.environ["WAITLIST_REMOTE_URL"] = url
    os.environ["WAITLIST_SYNC_TOKEN"] = token
    waitlist.reset_rate_limit()
    try:
        yield from two_user_client()
    finally:
        os.environ.pop("WAITLIST_REMOTE_URL", None)
        os.environ.pop("WAITLIST_SYNC_TOKEN", None)
        get_settings.cache_clear()


def test_opening_the_list_brings_in_landing_page_signups(landing):
    _Landing.rows = [
        {"email": "Ana@Example.com", "created_at": "2026-11-20T08:00:00.000Z"},
        {"email": "ben@example.com", "created_at": "2026-11-21T08:00:00.000Z"},
    ]
    for client in _client(landing):
        client.post("/waitlist", json={"email": "ben@example.com"})  # already here too
        rows = client.get("/admin/waitlist", headers=OWNER).json()
        res = client.get("/admin/waitlist", headers=OWNER)
        assert res.headers["X-Waitlist-Sync"] == "ok"
        assert sorted(r["email"] for r in rows) == ["ana@example.com", "ben@example.com"]
        ana = next(r for r in rows if r["email"] == "ana@example.com")
        assert ana["created_at"].startswith("2026-11-20")
        assert _Landing.rows == []  # moved, not copied
        # Removing someone here doesn't bring them back from there.
        client.delete("/admin/waitlist/ana@example.com", headers=OWNER)
        assert [r["email"] for r in client.get("/admin/waitlist", headers=OWNER).json()] == ["ben@example.com"]


@pytest.mark.parametrize("why", ["down", "wrong_token"])
def test_nothing_is_lost_when_the_landing_page_cant_be_reached(landing, why):
    _Landing.rows = [{"email": "cy@example.com", "created_at": "2026-11-22T08:00:00.000Z"}]
    url = "http://127.0.0.1:9/api/waitlist" if why == "down" else landing
    for client in _client(url, TOKEN if why == "down" else "w" * 40):
        client.post("/waitlist", json={"email": "local@example.com"})
        res = client.get("/admin/waitlist", headers=OWNER)
        assert res.status_code == 200
        assert res.headers["X-Waitlist-Sync"] == "failed"
        assert [r["email"] for r in res.json()] == ["local@example.com"]
    assert _Landing.rows == [{"email": "cy@example.com", "created_at": "2026-11-22T08:00:00.000Z"}]


def test_without_the_setting_the_app_does_not_call_out(landing):
    _Landing.rows = [{"email": "dee@example.com", "created_at": "2026-11-22T08:00:00.000Z"}]
    for client in _client(""):
        res = client.get("/admin/waitlist", headers=OWNER)
        assert res.json() == []
        assert res.headers["X-Waitlist-Sync"] == "off"
    assert _Landing.calls == []


def test_odd_rows_are_skipped_and_the_list_still_shows(landing):
    _Landing.rows = [
        "not-an-object",
        None,
        {"email": 42},
        {"email": "=HYPERLINK(1)@a.bc"},
        {"email": "eve@example.com", "created_at": "yesterday-ish"},
        {"email": "fay@example.com", "created_at": "2026-11-22T08:00:00.000Z"},
    ]
    for client in _client(landing):
        res = client.get("/admin/waitlist", headers=OWNER)
        assert res.status_code == 200
        assert res.headers["X-Waitlist-Sync"] == "ok"
        assert sorted(r["email"] for r in res.json()) == ["eve@example.com", "fay@example.com"]
    # Junk addresses are dropped there too; only rows with no address at all are left.
    assert _Landing.rows == ["not-an-object", None, {"email": 42}]


def test_a_payload_that_is_not_a_list_is_a_failed_sync_not_a_crash(landing):
    _Landing.rows = {"email": "x@example.com"}  # type: ignore[assignment]
    for client in _client(landing):
        res = client.get("/admin/waitlist", headers=OWNER)
        assert res.status_code == 200
        assert res.headers["X-Waitlist-Sync"] == "failed"
        assert res.json() == []


def test_the_import_stops_at_this_lists_cap_and_leaves_the_rest_there(landing):
    from app.container import get_container
    from app.models import WaitlistEntry

    _Landing.rows = [{"email": f"r{i}@example.com", "created_at": "2026-11-22T08:00:00.000Z"} for i in range(3)]
    for client in _client(landing):
        repo = get_container().repo
        for i in range(waitlist.MAX_ENTRIES - 1):
            repo.add_waitlist_entry(WaitlistEntry(email=f"l{i}@example.com"))
        assert len(client.get("/admin/waitlist", headers=OWNER).json()) == waitlist.MAX_ENTRIES
    assert [r["email"] for r in _Landing.rows] == ["r1@example.com", "r2@example.com"]
