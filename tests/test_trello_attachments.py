#!/usr/bin/env python3
"""Hermetic tests for `agentfleet trello`: no network, fake Trello responses."""
from __future__ import annotations

import http.client
import io
import json
import os
from pathlib import Path
import stat
from unittest import mock
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import trello_attachments as helper  # noqa: E402

AGENTFLEET = ROOT / "bin" / "agentfleet"
# Built at runtime so the bundle scan never sees a token-shaped literal.
TOKEN = "t" * 64
CARD = "c" * 24


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class TrelloAttachmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.calls = []
        self.uploads = []
        self.files = {"a" * 24: b"\x89PNG" + b"x" * 100, "b" * 24: b"y" * 5000}
        original = helper._OPENER.open
        helper._OPENER.open = self.fake_open
        self.addCleanup(setattr, helper._OPENER, "open", original)

    def fake_open(self, request, timeout=0):
        url = request.full_url
        self.calls.append((request.method, url, request.headers.get("Authorization")))
        if request.method == "POST" and url.endswith(f"/cards/{CARD}/attachments"):
            self.uploads.append(request.data)
            return _Response(b'{"id":"' + b"e" * 24 + b'"}')
        if request.method == "POST" and "/idMembers?" in url:
            return _Response(b"[]")
        if "/cards/CQpK8Jmv?fields=id%2Cname" in url:
            return _Response(json.dumps({"id": CARD, "name": "Card", "idBoard": "c" * 24,
                                         "idMembers": ["9" * 24]}).encode())
        if f"/boards/{'c' * 24}/members" in url:
            return _Response(json.dumps([{"id": "8" * 24, "username": "jane", "fullName": "Jane"},
                                         {"id": "9" * 24, "username": "sam", "fullName": "Sam"}]).encode())
        if url.endswith("fields=id"):
            return _Response(json.dumps({"id": CARD}).encode())
        if "/attachments?" in url:
            return _Response(json.dumps([
                {"id": "a" * 24, "name": "one.png", "fileName": "one.png", "bytes": 104, "isUpload": True},
                {"id": "b" * 24, "name": "../big.bin", "fileName": "../big.bin", "bytes": 5000, "isUpload": True},
                {"id": "d" * 24, "name": "link", "isUpload": False},
            ]).encode())
        if "/download/" in url:
            return _Response(self.files[url.split("/attachments/")[1].split("/")[0]])
        if "/1/tokens/" in url or "/1/members/me" in url:
            return _Response(b'{"username":"tester"}')
        raise urllib.error.HTTPError(url, 404, "missing", {}, None)

    def connect(self, expires_at=None, scope="read"):
        helper.save_credentials(self.home, TOKEN, "tester", scope)
        if expires_at is not None:
            path = helper.credentials_path(self.home)
            data = json.loads(path.read_text())
            data["expires_at"] = expires_at
            path.write_text(json.dumps(data))

    def test_credentials_are_private_and_an_expired_token_is_refused(self):
        self.connect()
        path = helper.credentials_path(self.home)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(helper.load_credentials(self.home)["username"], "tester")
        self.connect(expires_at=1)
        self.assertEqual(helper.main(["fetch", "CQpK8Jmv"], self.home), 1)
        self.assertEqual(self.calls, [])
        path.write_text(json.dumps({"token": TOKEN, "username": "tester", "expires_at": "soon"}))
        self.assertEqual(helper.main(["fetch", "CQpK8Jmv"], self.home), 1)  # a malformed expiry counts as expired
        with self.assertRaises(SystemExit):
            helper.main(["fetch", "CQpK8Jmv", "--max-mb", "nan"], self.home)
        self.connect()  # a read-only connection refuses writes before calling Trello
        self.calls.clear()
        self.assertEqual(helper.main(["assign", "CQpK8Jmv", "@jane"], self.home), 1)
        self.assertEqual(helper.main(["attach", "CQpK8Jmv", str(path)], self.home), 1)
        self.assertEqual(self.calls, [])

    def test_card_links_parse_and_other_hosts_are_rejected(self):
        self.assertEqual(helper.parse_card("https://trello.com/c/CQpK8Jmv/145-a-card"), "CQpK8Jmv")
        self.assertEqual(helper.parse_card("CQpK8Jmv"), "CQpK8Jmv")
        for bad in ("https://evil.example/c/CQpK8Jmv", "https://trello.com/b/CQpK8Jmv", "../x"):
            with self.assertRaises(helper.HelperError, msg=bad):
                helper.parse_card(bad)

    def test_fetch_saves_files_sends_credentials_only_to_trello_and_enforces_limits(self):
        self.connect()
        out = self.home / "out"
        self.assertEqual(helper.main(["fetch", "https://trello.com/c/CQpK8Jmv/x", "--out", str(out)], self.home), 0)
        saved = sorted(path.name for path in out.iterdir())
        self.assertEqual(len(saved), 2)
        self.assertTrue(all("/" not in name and not name.startswith(".") for name in saved))
        self.assertTrue(all(url.startswith("https://api.trello.com/") and auth and TOKEN in auth
                            for _, url, auth in self.calls))
        limited = self.home / "limited"
        self.assertEqual(helper.main(["fetch", "CQpK8Jmv", "--out", str(limited), "--max-mb", "0.001"], self.home), 1)
        self.assertEqual(len(list(limited.iterdir())), 1)  # the oversized file left no partial copy
        again = helper.main(["fetch", "CQpK8Jmv", "--out", str(out)], self.home)  # a repeat run never overwrites
        self.assertEqual((again, len(list(out.iterdir()))), (0, 4))
        self.files["b" * 24] = b"short"
        incomplete = self.home / "incomplete"
        self.assertEqual(helper.main(["fetch", "CQpK8Jmv", "--out", str(incomplete)], self.home), 1)
        self.assertEqual(len(list(incomplete.iterdir())), 1)  # the truncated download was removed
        # With write access, uploads and assignments go to the same host with the same credentials.
        self.connect(scope="read,write")
        self.calls.clear()
        shot = self.home / 'shot"\r\n.png'
        shot.write_bytes(b"\x89PNGdata")
        self.assertEqual(helper.main(["attach", "CQpK8Jmv", str(shot)], self.home), 0)
        self.assertIn(b"\x89PNGdata", self.uploads[0])
        self.assertNotIn(b'shot"', self.uploads[0])  # quotes and line breaks in the name cannot break the form
        self.assertEqual(helper.main(["attach", "CQpK8Jmv", str(self.home / "missing.png")], self.home), 1)
        with mock.patch.object(helper, "MAX_UPLOAD_MB", 0.000005):  # 5 bytes: the bounded read refuses it
            self.assertEqual(helper.main(["attach", "CQpK8Jmv", str(shot)], self.home), 1)
        self.assertEqual(len(self.uploads), 1)
        self.assertEqual(helper.main(["assign", "CQpK8Jmv", "@Jane"], self.home), 0)
        self.assertTrue(any(m == "POST" and "value=" + "8" * 24 in u for m, u, _ in self.calls))
        self.assertEqual(helper.main(["assign", "CQpK8Jmv", "sam"], self.home), 0)  # already on the card
        self.assertEqual(sum(m == "POST" and "/idMembers?" in u for m, u, _ in self.calls), 1)
        self.assertEqual(helper.main(["assign", "CQpK8Jmv", "stranger"], self.home), 1)  # not on the board
        self.assertTrue(all(url.startswith("https://api.trello.com/") and auth and TOKEN in auth
                            for _, url, auth in self.calls))

    def test_login_server_accepts_only_a_matching_host_origin_secret_and_token(self):
        secret = "login-secret"
        server = helper.bind_server(secret)
        server.timeout = 1
        port = server.port
        thread = threading.Thread(target=lambda: [server.handle_request() for _ in range(9) if not server.done])
        thread.start()

        def call(method, path, headers=None, body=None, host=None):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            connection.request(method, path, body=body, headers={"Host": host or f"localhost:{port}", **(headers or {})})
            response = connection.getresponse()
            response.read()
            return response.status

        origin = {"Origin": f"http://localhost:{port}"}
        good = json.dumps({"token": TOKEN}).encode()
        try:
            self.assertEqual(call("GET", f"/callback/{secret}", host="evil.example"), 403)
            self.assertEqual(call("GET", "/callback/wrong"), 404)
            self.assertEqual(call("GET", f"/callback/{secret}"), 200)
            self.assertEqual(call("POST", f"/token/{secret}", {"Origin": "https://evil.example"}, good), 403)
            self.assertEqual(call("POST", "/token/wrong", origin, good), 403)
            self.assertEqual(call("POST", f"/token/{secret}", origin, b'{"token":"short"}'), 400)
            self.assertIsNone(server.token)
            self.assertEqual(call("POST", f"/token/{secret}", origin, good), 200)
            self.assertEqual(server.token, TOKEN)
            self.assertEqual(call("GET", "/done"), 404)  # only the page that holds the secret can end the login
            self.assertEqual(call("GET", f"/done/{secret}"), 200)
        finally:
            thread.join(timeout=15)
            server.server_close()

    def test_logout_revokes_and_deletes_the_token_even_when_revoking_fails(self):
        self.connect()
        self.assertEqual(helper.main(["logout"], self.home), 0)
        self.assertFalse(helper.credentials_path(self.home).exists())
        self.assertTrue(any(method == "DELETE" and "/1/tokens/" in url for method, url, _ in self.calls))
        self.connect()

        def refuse(request, timeout=0):
            raise urllib.error.URLError("offline")

        helper._OPENER.open = refuse
        self.assertEqual(helper.main(["logout"], self.home), 0)
        self.assertFalse(helper.credentials_path(self.home).exists())

    def test_cli_passes_trello_arguments_through_and_other_commands_still_reject_unknown_ones(self):
        env = {"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}

        def run(*args):
            return subprocess.run([sys.executable, "-B", str(AGENTFLEET), "--home", str(self.home), *args],
                                  capture_output=True, text=True, env=env, timeout=60)

        status = run("trello", "status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("not connected", status.stdout)
        self.assertIn("login", run("trello", "--help").stdout)
        unknown = run("ci", "--no-such-option")
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("unrecognized arguments", unknown.stderr)


if __name__ == "__main__":
    unittest.main()
