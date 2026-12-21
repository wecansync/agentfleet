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
import urllib.parse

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


BOARD, OTHER = "b" * 24, "f" * 24
TODO, DONE, INBOX = "1" * 24, "2" * 24, "3" * 24
URGENT, GREEN = "4" * 24, "5" * 24
ITEM, CHECKLIST, COMMENT = "6" * 24, "7" * 24, "a" * 24


class TrelloCardTests(unittest.TestCase):
    """Boards, lists and cards through the helper, as the Trello MCP offers them."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.calls = []
        original = helper._OPENER.open
        helper._OPENER.open = self.fake_open
        self.addCleanup(setattr, helper._OPENER, "open", original)

    def fake_open(self, request, timeout=0):
        url = request.full_url
        method = request.method
        body = urllib.parse.parse_qs(request.data.decode(), keep_blank_values=True) if request.data else {}
        self.calls.append((method, url, body, request.headers.get("Authorization")))
        path = urllib.parse.urlsplit(url).path
        boards = [{"id": BOARD, "name": "Sportstown", "shortLink": "BoArD123"},
                  {"id": OTHER, "name": "Other", "shortLink": "OtHeR123"}]
        lists = {BOARD: [{"id": TODO, "name": "To Do"}, {"id": DONE, "name": "Done"}],
                 OTHER: [{"id": INBOX, "name": "Inbox"}]}
        card = {"id": CARD, "name": "Card", "idBoard": BOARD, "idList": TODO, "idMembers": ["9" * 24],
                "idLabels": [GREEN], "url": "https://trello.com/c/CQpK8Jmv"}
        routes = {
            ("GET", "/1/members/me/boards"): boards,
            ("GET", "/1/members/me"): {"id": "8" * 24, "username": "tester"},
            ("GET", "/1/members/me/organizations"): [{"id": "0" * 24, "name": "wecansync", "displayName": "WeCanSync"}],
            ("GET", f"/1/boards/{BOARD}"): {"id": BOARD, "name": "Sportstown"},
            ("GET", "/1/boards/BoArD123"): {"id": BOARD, "name": "Sportstown"},
            ("GET", f"/1/boards/{BOARD}/lists"): lists[BOARD],
            ("GET", f"/1/boards/{OTHER}/lists"): lists[OTHER],
            ("GET", f"/1/lists/{TODO}/cards"): [card],
            ("GET", f"/1/boards/{BOARD}/cards/open"): [card],
            ("GET", f"/1/boards/{BOARD}/labels"): [{"id": URGENT, "name": "Urgent", "color": "red"},
                                                   {"id": GREEN, "name": "", "color": "green"}],
            ("GET", f"/1/boards/{BOARD}/members"): [{"id": "9" * 24, "username": "sam"},
                                                    {"id": "8" * 24, "username": "jane"}],
            ("GET", "/1/cards/CQpK8Jmv"): card,
            ("GET", f"/1/cards/{CARD}/checklists"): [{"id": CHECKLIST, "name": "QA", "checkItems": [
                {"id": ITEM, "name": "Write tests", "state": "incomplete"}]}],
            ("GET", "/1/search"): {"cards": [card], "boards": boards[:1], "actions": ["ignored"]},
        }
        if (method, path) in routes:
            return _Response(json.dumps(routes[(method, path)]).encode())
        if method in ("POST", "PUT", "DELETE"):
            return _Response(json.dumps({"id": "e" * 24, "name": (body.get("name") or ["x"])[0]}).encode())
        raise urllib.error.HTTPError(url, 404, "missing", {}, None)

    def run_cli(self, *argv) -> tuple[int, object]:
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                mock.patch("sys.stderr", new_callable=io.StringIO):
            code = helper.main(list(argv), self.home)
        text = out.getvalue().strip()
        return code, (json.loads(text) if text.startswith(("{", "[")) else text)

    def writes(self) -> list[tuple[str, str, dict]]:
        return [(m, urllib.parse.urlsplit(u).path, b) for m, u, b, _ in self.calls if m != "GET"]

    def test_read_commands_find_boards_lists_and_cards_and_read_a_whole_card(self):
        helper.save_credentials(self.home, TOKEN, "tester", "read")
        self.assertEqual(self.run_cli("boards")[1][0]["name"], "Sportstown")
        self.assertEqual(self.run_cli("lists", "sportstown")[1][1]["name"], "Done")  # names match case-insensitively
        code, cards = self.run_cli("cards", "https://trello.com/b/BoArD123/sportstown", "--list", "to do")
        self.assertEqual((code, cards[0]["id"]), (0, CARD))
        self.assertEqual(self.run_cli("card", "https://trello.com/c/CQpK8Jmv/x")[0], 0)
        card_query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.calls[-1][1]).query)
        for key in ("checklists", "attachments", "members", "actions"):
            self.assertIn(key, card_query)  # one call returns the whole card, comments and activity included
        code, found = self.run_cli("search", "login bug", "--board", "Sportstown")
        self.assertEqual((code, sorted(found)), (0, ["boards", "cards"]))
        self.assertIn("idBoards=" + BOARD, self.calls[-1][1])
        self.assertEqual(self.run_cli("lists", "No such board")[0], 1)
        self.assertEqual(helper.date_value("2027-01-05T10:00"), "2027-01-05T10:00Z")  # no zone means UTC
        self.assertEqual(helper.date_value("2027-01-05T10:00+03:00"), "2027-01-05T10:00+03:00")
        self.assertEqual(self.writes(), [])
        self.assertTrue(all(u.startswith("https://api.trello.com/") and TOKEN in a for _, u, _, a in self.calls))

    def test_write_commands_change_cards_lists_and_boards_and_never_delete_them(self):
        helper.save_credentials(self.home, TOKEN, "tester", "read,write")
        ok = lambda *argv: self.assertEqual(self.run_cli(*argv)[0], 0, argv)
        ok("create", "Sportstown", "To Do", "New card", "--desc", "Line 1\nLine 2", "--due", "2027-01-05")
        ok("update", "CQpK8Jmv", "--name", "Renamed", "--due", "none", "--done")
        ok("move", "CQpK8Jmv", "Done", "--pos", "top")
        ok("move", "CQpK8Jmv", "Inbox", "--board", "Other")
        ok("archive", "CQpK8Jmv")
        ok("unarchive", "CQpK8Jmv")
        ok("comment", "CQpK8Jmv", "Ready for review")
        ok("comment", "CQpK8Jmv", "Edited", "--edit", COMMENT)
        ok("label", "CQpK8Jmv", "add", "urgent")
        ok("label", "CQpK8Jmv", "remove", "green")
        ok("unassign", "CQpK8Jmv", "@sam")
        ok("checklist", "CQpK8Jmv", "add", "Release")
        ok("checklist", "CQpK8Jmv", "item", "QA", "Check Arabic layout")
        ok("checklist", "CQpK8Jmv", "check", "write tests")
        ok("list-create", "Sportstown", "Review")
        ok("list-rename", "Sportstown", "Done", "Shipped")
        ok("list-archive", "Sportstown", "To Do")
        ok("board-create", "Client X", "--workspace", "WeCanSync", "--no-lists")
        ok("board-update", "Sportstown", "--desc", "Main board")
        writes = self.writes()
        expected = [
            ("POST", "/1/cards", {"idList": [TODO], "name": ["New card"], "desc": ["Line 1\nLine 2"],
                                  "due": ["2027-01-05T09:00:00.000Z"], "pos": ["bottom"]}),
            ("PUT", f"/1/cards/{CARD}", {"name": ["Renamed"], "dueComplete": ["true"]}),
            ("PUT", f"/1/cards/{CARD}", {"idList": [DONE], "pos": ["top"]}),
            ("PUT", f"/1/cards/{CARD}", {"idList": [INBOX], "idBoard": [OTHER]}),
            ("PUT", f"/1/cards/{CARD}", {"closed": ["true"]}),
            ("PUT", f"/1/cards/{CARD}", {"closed": ["false"]}),
            ("POST", f"/1/cards/{CARD}/actions/comments", {"text": ["Ready for review"]}),
            ("PUT", f"/1/cards/{CARD}/actions/{COMMENT}/comments", {"text": ["Edited"]}),
            ("POST", f"/1/cards/{CARD}/idLabels", {"value": [URGENT]}),
            ("DELETE", f"/1/cards/{CARD}/idLabels/{GREEN}", {}),
            ("DELETE", f"/1/cards/{CARD}/idMembers/{'9' * 24}", {}),
            ("POST", f"/1/cards/{CARD}/checklists", {"name": ["Release"]}),
            ("POST", f"/1/checklists/{CHECKLIST}/checkItems", {"name": ["Check Arabic layout"], "pos": ["bottom"]}),
            ("PUT", f"/1/cards/{CARD}/checkItem/{ITEM}", {"state": ["complete"]}),
            ("POST", "/1/lists", {"name": ["Review"], "idBoard": [BOARD], "pos": ["bottom"]}),
            ("PUT", f"/1/lists/{DONE}", {"name": ["Shipped"]}),
            ("PUT", f"/1/lists/{TODO}", {"closed": ["true"]}),
            ("POST", "/1/boards", {"name": ["Client X"], "defaultLists": ["false"], "idOrganization": ["0" * 24]}),
            ("PUT", f"/1/boards/{BOARD}", {"desc": ["Main board"]}),
        ]
        self.assertEqual(len(writes), len(expected))
        for (method, path, body), (want_method, want_path, want_body) in zip(writes, expected):
            self.assertEqual((method, path), (want_method, want_path))
            for key, value in want_body.items():
                self.assertEqual(body.get(key), value, (path, key))
        self.assertEqual(writes[1][2].get("due"), ["null"])  # "none" clears the date
        # Removing is archiving: the only DELETE calls take a label or member off a card.
        self.assertTrue(all("/idLabels/" in p or "/idMembers/" in p for m, p, _ in writes if m == "DELETE"))
        # A label or member already in the requested state is left alone.
        self.calls.clear()
        self.assertEqual(self.run_cli("label", "CQpK8Jmv", "add", "green")[1]["done"], "no change")
        self.assertEqual(self.run_cli("unassign", "CQpK8Jmv", "jane")[1]["done"], "no change")
        self.assertEqual(self.writes(), [])

    def test_read_only_connection_refuses_every_write_before_calling_trello(self):
        helper.save_credentials(self.home, TOKEN, "tester", "read")
        samples = {"create": ["B", "L", "N"], "update": ["CQpK8Jmv", "--name", "N"], "move": ["CQpK8Jmv", "L"],
                   "archive": ["CQpK8Jmv"], "unarchive": ["CQpK8Jmv"], "comment": ["CQpK8Jmv", "x"],
                   "label": ["CQpK8Jmv", "add", "x"], "assign": ["CQpK8Jmv", "jane"], "unassign": ["CQpK8Jmv", "jane"],
                   "checklist": ["CQpK8Jmv", "add", "x"], "attach": ["CQpK8Jmv", __file__],
                   "list-create": ["B", "N"], "list-rename": ["B", "L", "N"], "list-archive": ["B", "L"],
                   "list-restore": ["B", "L"], "board-create": ["N"], "board-update": ["B", "--name", "N"]}
        self.assertEqual(sorted(samples), sorted(helper.WRITE_COMMANDS))
        for command, argv in samples.items():
            with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                self.assertEqual(helper.main([command, *argv], self.home), 1, command)
            self.assertIn("login --write", err.getvalue(), command)
        self.assertEqual(self.calls, [])

    def test_bad_values_are_refused_before_any_change(self):
        helper.save_credentials(self.home, TOKEN, "tester", "read,write")
        for argv in (["create", "Sportstown", "To Do", "N", "--due", "next friday"],
                     ["create", "Sportstown", "To Do", "N", "--pos", "middle"],
                     ["create", "Sportstown", "Nope", "N"],
                     ["update", "CQpK8Jmv"],
                     ["label", "CQpK8Jmv", "add", "missing"],
                     ["comment", "CQpK8Jmv", "x", "--edit", "not-an-id"],
                     ["checklist", "CQpK8Jmv", "check", "no such item"],
                     ["board-create", "N", "--workspace", "unknown"],
                     ["update", "CQpK8Jmv", "--name", " "],
                     ["comment", "CQpK8Jmv", " "]):
            with mock.patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(helper.main(argv, self.home), 1, argv)
        with mock.patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
            helper.main(["checklist", "CQpK8Jmv", "item", "QA"], self.home)  # an item needs its text
        self.assertEqual(self.writes(), [])


if __name__ == "__main__":
    unittest.main()
