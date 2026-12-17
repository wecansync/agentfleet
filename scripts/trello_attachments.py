#!/usr/bin/env python3
"""Download Trello card attachments, and with write consent upload files and assign members.

Trello's official MCP lists attachments but cannot return their bytes. This helper
connects once through Trello's browser consent page (no key or token to create),
keeps a read-only token (or read and write, with --write) for 30 days in one
private file, downloads a card's uploaded attachments so Claude can read them,
and with write access uploads files and assigns board members.
"""
from __future__ import annotations

import argparse
import errno
import http.client
import http.server
import json
import math
import os
import re
import secrets
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

# Public application key of the "AgentFleet Attachments" Trello app. Trello documents
# this key as public; the secret part is the token each user grants for themselves.
API_KEY = "509208f5dcc4d888442c9af49fece98c"
APP_NAME = "AgentFleet Attachments"
API_HOST = "api.trello.com"
# Allowed origins registered for the key: the consent page redirects only to these.
PORTS = tuple(range(8767, 8772))
TOKEN_DAYS = 30
LOGIN_SECONDS = 600
DEFAULT_MAX_MB = 25
MAX_FILES = 50
# Trello's own upload limits: 10 MB on free workspaces, 250 MB on paid ones.
MAX_UPLOAD_MB = 250
MEMBER_RE = re.compile(r"[a-z0-9_]{3,100}")
CREDENTIALS = ".claude/trello-attachments.json"
TOKEN_RE = re.compile(r"[A-Za-z0-9]{32,128}")
CARD_RE = re.compile(r"[A-Za-z0-9]{8}|[0-9a-f]{24}")


class HelperError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def credentials_path(home: Path) -> Path:
    return home / CREDENTIALS


def load_credentials(home: Path) -> dict | None:
    try:
        data = json.loads(credentials_path(home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("token"), str) or not TOKEN_RE.fullmatch(data["token"]):
        return None
    return data


def save_credentials(home: Path, token: str, username: str, scope: str = "read") -> None:
    path = credentials_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"token": token, "username": username, "scope": scope,
                          "expires_at": int(time.time()) + TOKEN_DAYS * 86400}).encode()
    temp = path.with_name(path.name + f".{secrets.token_hex(4)}.tmp")
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def api(method: str, path: str, token: str, query: dict | None = None,
        data: bytes | None = None, content_type: str | None = None, timeout: float = 30):
    """Call the Trello API. The credentials go only to api.trello.com over HTTPS."""
    url = f"https://{API_HOST}{path}"
    if query:
        url += "?" + urllib.parse.urlencode(query)
    headers = {
        "User-Agent": "agentfleet-trello-attachments",
        "Authorization": f'OAuth oauth_consumer_key="{API_KEY}", oauth_token="{token}"',
    }
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    return _OPENER.open(request, timeout=timeout)


def explain(error: urllib.error.HTTPError) -> str:
    code = error.code
    if code == 401:
        return "Trello rejected the saved connection (expired or revoked). Run: agentfleet trello login"
    if code in (403, 404):
        return "Trello says this card does not exist or your account cannot read it."
    if code == 429:
        return "Trello rate limit reached. Wait a minute and try again."
    if 300 <= code < 400:
        return "Trello answered with a redirect, which this helper refuses."
    return f"Trello returned HTTP {code}."


def get_json(path: str, token: str, query: dict | None = None, method: str = "GET",
             data: bytes | None = None, content_type: str | None = None, timeout: float = 30):
    try:
        with api(method, path, token, query, data, content_type, timeout) as response:
            return json.loads(response.read(2_000_000))
    except urllib.error.HTTPError as error:
        raise HelperError(explain(error)) from None
    except (urllib.error.URLError, OSError, ValueError):
        raise HelperError("Could not reach Trello.") from None


def parse_card(value: str) -> str:
    text = value.strip()
    if CARD_RE.fullmatch(text):
        return text
    parts = urllib.parse.urlsplit(text if "//" in text else "https://" + text)
    segments = [part for part in parts.path.split("/") if part]
    if (parts.hostname or "").lower() in {"trello.com", "www.trello.com"} and len(segments) >= 2 \
            and segments[0] == "c" and CARD_RE.fullmatch(segments[1]):
        return segments[1]
    raise HelperError("Give a Trello card link such as https://trello.com/c/AbCd1234/... or its 8-character id.")


def clean(text) -> str:
    """Strip control characters so a card's text cannot drive the terminal."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", "?", str(text))


def expiry(creds: dict) -> float:
    value = creds.get("expires_at", 0)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def positive_mb(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be a number above zero")
    return number


def unique_target(directory: Path, name: str) -> tuple[Path, int]:
    """Open a new file for writing; never overwrite an earlier download."""
    stem, dot, extension = name.rpartition(".")
    for attempt in range(100):
        candidate = directory / (name if attempt == 0 else (f"{stem}-{attempt}.{extension}" if dot and stem else f"{name}-{attempt}"))
        try:
            return candidate, os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            continue
    raise HelperError("Too many files with the same name in the output folder.")


def safe_name(name: str, attachment_id: str) -> str:
    base = re.sub(r"[^\w.\- ]", "_", os.path.basename(name.replace("\\", "/"))).strip(" .")[:120] or "attachment"
    return f"{attachment_id[-6:]}-{base}"


def download(card: str, item: dict, token: str, directory: Path, limit: int) -> Path:
    name = item.get("fileName") or item.get("name") or "attachment"
    path = f"/1/cards/{card}/attachments/{item['id']}/download/{urllib.parse.quote(name, safe='')}"
    try:
        response = api("GET", path, token)
    except urllib.error.HTTPError as error:
        raise HelperError(explain(error)) from None
    except (urllib.error.URLError, OSError):
        raise HelperError("Could not reach Trello.") from None
    shown = clean(name)
    received = 0
    with response:
        target, fd = unique_target(directory, safe_name(name, item["id"]))
        try:
            with os.fdopen(fd, "wb") as handle:
                while chunk := response.read(65536):
                    received += len(chunk)
                    if received > limit:
                        raise HelperError(f"{shown} is larger than the {limit / 1_000_000:g} MB limit; raise it with --max-mb.")
                    handle.write(chunk)
        except (OSError, http.client.HTTPException):
            target.unlink(missing_ok=True)
            raise HelperError(f"{shown} could not be downloaded completely.") from None
        except BaseException:
            target.unlink(missing_ok=True)
            raise
    expected = item.get("bytes")
    if isinstance(expected, int) and expected > 0 and expected != received:
        target.unlink(missing_ok=True)
        raise HelperError(f"{shown} arrived incomplete ({received} of {expected} bytes).")
    return target


def connected_token(home: Path, write: bool = False) -> str:
    creds = load_credentials(home)
    login = "agentfleet trello login" + (" --write" if write else "")
    if not creds:
        raise HelperError(f"Not connected to Trello. Run: {login}")
    if expiry(creds) < time.time():
        raise HelperError(f"The Trello connection expired. Run: {login}")
    if write and creds.get("scope") != "read,write":
        raise HelperError("The Trello connection is read-only. To allow uploads and assignments, run: "
                          "agentfleet trello login --write")
    return creds["token"]


def resolve_card(token: str, value: str, fields: str = "id") -> dict:
    card = get_json(f"/1/cards/{parse_card(value)}", token, {"fields": fields})
    if not isinstance(card, dict) or not re.fullmatch(r"[0-9a-f]{24}", str(card.get("id", ""))):
        raise HelperError("Trello returned an unexpected card id.")
    return card


def cmd_fetch(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home)
    card_id = resolve_card(token, args.card)["id"]
    items = get_json(f"/1/cards/{card_id}/attachments", token, {"fields": "id,name,fileName,bytes,isUpload,url"})
    if not isinstance(items, list):
        raise HelperError("Trello returned an unexpected attachment list.")
    uploads = [i for i in items if isinstance(i, dict) and i.get("isUpload") and re.fullmatch(r"[0-9a-f]{24}", str(i.get("id", "")))]
    links = [i for i in items if isinstance(i, dict) and not i.get("isUpload")]
    if not uploads:
        print("No uploaded attachments on this card." + (f" {len(links)} link attachment(s) are not downloaded." if links else ""))
        return 0
    if len(uploads) > MAX_FILES:
        print(f"{len(uploads)} uploads on this card; downloading the first {MAX_FILES}.", file=sys.stderr)
        uploads = uploads[:MAX_FILES]
    if args.out:
        directory = Path(args.out).expanduser()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    else:
        directory = Path(tempfile.mkdtemp(prefix="agentfleet-trello-"))
    limit = int(args.max_mb * 1_000_000)
    failed = 0
    for item in uploads:
        try:
            saved = download(card_id, item, token, directory, limit)
            print(f"saved {saved} ({saved.stat().st_size} bytes)")
        except HelperError as error:
            failed += 1
            print(f"skipped {clean(item.get('name', item['id']))}: {error}", file=sys.stderr)
    if links:
        print(f"{len(links)} link attachment(s) are not downloaded.")
    return 1 if failed else 0


def multipart(name: str, content: bytes) -> tuple[bytes, str]:
    boundary = "agentfleet" + secrets.token_hex(16)
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"name\"\r\n\r\n{name}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n").encode()
    return b"".join((head, content, f"\r\n--{boundary}--\r\n".encode())), f"multipart/form-data; boundary={boundary}"


def cmd_attach(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    path = Path(args.file).expanduser()
    if not path.is_file():
        raise HelperError(f"Not a file: {clean(path)}")
    size = path.stat().st_size
    if size == 0 or size > MAX_UPLOAD_MB * 1_000_000:
        raise HelperError(f"The file must be between 1 byte and {MAX_UPLOAD_MB} MB (free Trello workspaces allow 10 MB).")
    name = re.sub(r'[\x00-\x1f\x7f/\\"]', "_", args.name or path.name)[:200] or "attachment"
    card = resolve_card(token, args.card, "id,name")
    limit = MAX_UPLOAD_MB * 1_000_000
    try:
        with path.open("rb") as handle:
            content = handle.read(limit + 1)
    except OSError as error:
        raise HelperError(f"Could not read the file: {error.strerror}") from None
    if not content or len(content) > limit:
        raise HelperError(f"The file must be between 1 byte and {MAX_UPLOAD_MB} MB (free Trello workspaces allow 10 MB).")
    size = len(content)
    body, content_type = multipart(name, content)
    result = get_json(f"/1/cards/{card['id']}/attachments", token, method="POST",
                      data=body, content_type=content_type, timeout=300)
    if not isinstance(result, dict) or not result.get("id"):
        raise HelperError("Trello did not confirm the upload.")
    print(f"attached {clean(name)} ({size} bytes) to card \"{clean(card.get('name', ''))}\"")
    return 0


def cmd_assign(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    username = args.member.strip().lstrip("@").lower()
    if not MEMBER_RE.fullmatch(username):
        raise HelperError("Give the member's Trello username, such as @jane or jane.")
    card = resolve_card(token, args.card, "id,name,idBoard,idMembers")
    if not re.fullmatch(r"[0-9a-f]{24}", str(card.get("idBoard", ""))):
        raise HelperError("Trello returned an unexpected board id.")
    members = get_json(f"/1/boards/{card['idBoard']}/members", token, {"fields": "username,fullName"})
    match = next((m for m in members if isinstance(m, dict) and str(m.get("username", "")).lower() == username), None) \
        if isinstance(members, list) else None
    if not match or not re.fullmatch(r"[0-9a-f]{24}", str(match.get("id", ""))):
        raise HelperError(f"@{username} is not a member of this card's board. Only board members can be assigned.")
    title = clean(card.get("name", ""))
    if match["id"] in (card.get("idMembers") or []):
        print(f"@{username} is already on card \"{title}\"")
        return 0
    get_json(f"/1/cards/{card['id']}/idMembers", token, {"value": match["id"]}, method="POST")
    print(f"assigned @{username} ({clean(match.get('fullName', ''))}) to card \"{title}\"")
    return 0


class _LoginServer(http.server.HTTPServer):
    def __init__(self, port: int, secret: str):
        super().__init__(("127.0.0.1", port), _Handler)
        # Browsers may try ::1 for "localhost". Holding that port (without listening) keeps another
        # local user from answering there; connections are refused and the browser uses IPv4.
        self._reserved = None
        if socket.has_ipv6:
            reserve = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            try:
                reserve.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                reserve.bind(("::1", port))
                self._reserved = reserve
            except OSError as error:
                reserve.close()
                if error.errno == errno.EADDRINUSE:
                    self.server_close()
                    raise
        self.port = port
        self.secret = secret
        self.token: str | None = None
        self.done = False

    def server_close(self):
        super().server_close()
        reserved = getattr(self, "_reserved", None)  # TCPServer calls this if binding fails
        if reserved:
            reserved.close()
            self._reserved = None


class _Handler(http.server.BaseHTTPRequestHandler):
    server: _LoginServer
    timeout = 5  # one idle connection must not stall the login

    def log_message(self, *args):
        pass

    def _reply(self, status: int, body: bytes = b"", script_nonce: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Type", "text/html; charset=utf-8")
        policy = "default-src 'none'; frame-ancestors 'none'"
        if script_nonce:
            policy += f"; script-src 'nonce-{script_nonce}'; connect-src 'self'"
        self.send_header("Content-Security-Policy", policy)
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self) -> bool:
        return self.headers.get("Host") == f"localhost:{self.server.port}"

    def do_GET(self):
        if not self._host_ok():
            return self._reply(403)
        path = urllib.parse.urlsplit(self.path).path
        secret = self.server.secret
        if path == f"/callback/{secret}":
            nonce = secrets.token_urlsafe(16)
            page = (
                "<!doctype html><title>AgentFleet</title><h1>Connecting to Trello&hellip;</h1>"
                f'<script nonce="{nonce}">'
                "const t=new URLSearchParams(location.hash.slice(1)).get('token');"
                "history.replaceState(null,'',location.pathname);"
                f"if(t){{fetch('/token/{secret}',{{method:'POST',headers:{{'Content-Type':'application/json'}},"
                f"body:JSON.stringify({{token:t}})}}).then(()=>location.replace('/done/{secret}'))}}"
                "else{document.querySelector('h1').textContent='Trello did not return a token. Run the login again.'}"
                "</script>"
            )
            self._reply(200, page.encode(), script_nonce=nonce)
        elif path == f"/done/{secret}":
            self._reply(200, b"<!doctype html><title>AgentFleet</title><h1>Trello connected</h1>"
                             b"<p>You can close this tab and return to the terminal.</p>")
            self.server.done = True
        else:
            self._reply(404)

    def do_POST(self):
        origin_ok = self.headers.get("Origin") == f"http://localhost:{self.server.port}"
        if not (self._host_ok() and origin_ok and urllib.parse.urlsplit(self.path).path == f"/token/{self.server.secret}"):
            return self._reply(403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length < 4096:
                raise ValueError
            token = json.loads(self.rfile.read(length)).get("token", "")
            if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
                raise ValueError
        except (ValueError, AttributeError):
            return self._reply(400, b"Invalid request")
        if self.server.token is None:
            self.server.token = token
        self._reply(200, b"OK")


def bind_server(secret: str) -> _LoginServer:
    for port in PORTS:
        try:
            return _LoginServer(port, secret)
        except OSError:
            continue
    raise HelperError(f"Ports {PORTS[0]}-{PORTS[-1]} are all busy; close the program using one and retry.")


def cmd_login(args: argparse.Namespace, home: Path) -> int:
    scope = "read,write" if args.write else "read"
    secret = secrets.token_urlsafe(32)
    server = bind_server(secret)
    url = "https://trello.com/1/authorize?" + urllib.parse.urlencode({
        "key": API_KEY, "scope": scope, "expiration": f"{TOKEN_DAYS}days", "response_type": "token",
        "callback_method": "fragment", "name": APP_NAME,
        "return_url": f"http://localhost:{server.port}/callback/{secret}",
    })
    print("Open this page in the browser on this computer and click Allow:")
    print(url)
    if args.write:
        print("Access is read and write for your boards and workspaces, for 30 days, so attachments can be uploaded and "
              "members assigned. Revoke it any time with: agentfleet trello logout")
    else:
        print("Access is read-only for your boards and workspaces, for 30 days. Revoke it any time with: agentfleet trello logout")
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    server.timeout = 1
    deadline = time.monotonic() + LOGIN_SECONDS
    try:
        while not server.done and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if not server.token:
        raise HelperError("No Trello consent was received in time. Run the login again.")
    me = get_json("/1/members/me", server.token, {"fields": "username"})
    username = me.get("username") if isinstance(me, dict) else None
    if not isinstance(username, str):
        raise HelperError("Trello did not confirm the account. Run the login again.")
    save_credentials(home, server.token, username, scope)
    print(f"Connected to Trello as @{username}" + (" with write access." if args.write else " (read-only).")
          + " Attachments can now be fetched: agentfleet trello fetch <card link>")
    return 0


def cmd_status(args: argparse.Namespace, home: Path) -> int:
    creds = load_credentials(home)
    if not creds:
        print("not connected (run: agentfleet trello login)")
        return 0
    left = int(expiry(creds) - time.time())
    if left <= 0:
        print(f"expired for @{creds.get('username', '?')} (run: agentfleet trello login)")
    else:
        access = "read and write" if creds.get("scope") == "read,write" else "read-only"
        print(f"connected as @{creds.get('username', '?')} ({access}), expires in {left // 86400} day(s)")
    return 0


def cmd_logout(args: argparse.Namespace, home: Path) -> int:
    creds = load_credentials(home)
    path = credentials_path(home)
    if not creds:
        path.unlink(missing_ok=True)
        print("not connected")
        return 0
    revoked = True
    try:
        with api("DELETE", f"/1/tokens/{creds['token']}", creds["token"]):
            pass
    except (urllib.error.URLError, OSError):
        revoked = False
    path.unlink(missing_ok=True)
    print("disconnected and revoked the Trello token" if revoked else
          "removed the saved token; revoke it at https://trello.com/your/account if you want it ended on Trello's side")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentfleet trello", description="Read Trello card attachments, and with write access upload files and assign members.")
    sub = parser.add_subparsers(dest="action", required=True)
    login = sub.add_parser("login", help="connect through Trello's browser consent page (read-only, or read and write with --write; 30 days)")
    login.add_argument("--no-browser", action="store_true", help="print the link without opening a browser")
    login.add_argument("--write", action="store_true", help="also allow uploads and member assignments (read and write)")
    fetch = sub.add_parser("fetch", help="download a card's uploaded attachments")
    fetch.add_argument("card", help="Trello card link or 8-character id")
    fetch.add_argument("--out", metavar="DIR", help="save here (default: a new private temporary folder)")
    fetch.add_argument("--max-mb", type=positive_mb, default=DEFAULT_MAX_MB, help=f"skip files larger than this (default {DEFAULT_MAX_MB})")
    attach = sub.add_parser("attach", help="upload a file to a card (needs login --write)")
    attach.add_argument("card", help="Trello card link or 8-character id")
    attach.add_argument("file", help="file to upload")
    attach.add_argument("--name", help="attachment name shown on the card (default: the file name)")
    assign = sub.add_parser("assign", help="add a board member to a card (needs login --write)")
    assign.add_argument("card", help="Trello card link or 8-character id")
    assign.add_argument("member", help="the member's Trello username, such as @jane")
    sub.add_parser("status", help="show whether Trello is connected")
    sub.add_parser("logout", help="revoke the Trello token and delete it from this computer")
    return parser


def main(argv: list[str] | None = None, home: Path | None = None) -> int:
    args = build_parser().parse_args(argv)
    home = home or Path.home()
    handlers = {"login": cmd_login, "fetch": cmd_fetch, "attach": cmd_attach, "assign": cmd_assign,
                "status": cmd_status, "logout": cmd_logout}
    try:
        return handlers[args.action](args, home)
    except HelperError as error:
        print(f"agentfleet trello: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
