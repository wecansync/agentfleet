#!/usr/bin/env python3
"""Work with Trello boards, lists and cards without Trello's MCP.

Connects once through Trello's browser consent page (no key or token to create)
and keeps a read-only token (or read and write, with --write) for 30 days in one
private file. Read commands find boards, lists and cards, read a whole card and
download its uploaded attachments (which the MCP cannot return). Write commands,
which need --write, create, update, move, archive, comment on, label, assign and
attach to cards, manage checklists, and create, rename and archive lists and
boards. Nothing is ever deleted: archiving is the way to remove. Output of the
board, list and card commands is compact JSON.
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
MAX_RESPONSE = 20_000_000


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
        return "Trello says this does not exist or your account cannot reach it."
    if code == 429:
        return "Trello rate limit reached. Wait a minute and try again."
    if 300 <= code < 400:
        return "Trello answered with a redirect, which this helper refuses."
    return f"Trello returned HTTP {code}."


def get_json(path: str, token: str, query: dict | None = None, method: str = "GET",
             data: bytes | None = None, content_type: str | None = None, timeout: float = 30):
    try:
        with api(method, path, token, query, data, content_type, timeout) as response:
            body = response.read(MAX_RESPONSE + 1)
    except urllib.error.HTTPError as error:
        raise HelperError(explain(error)) from None
    except (urllib.error.URLError, OSError):
        raise HelperError("Could not reach Trello.") from None
    done = " Trello accepted the change; check it before retrying." if method != "GET" else ""
    if len(body) > MAX_RESPONSE:
        raise HelperError("Trello's answer is too large to read; narrow it (a list instead of a board, fewer --activity)." + done)
    if not body.strip():
        return {}
    try:
        return json.loads(body)
    except ValueError:
        raise HelperError("Trello sent an answer this helper cannot read." + done) from None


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
        raise HelperError("The Trello connection is read-only. To allow changes, run: "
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
    card = card_ref(token, args.card, "id,name,idBoard,idMembers")
    match = board_member(token, card["idBoard"], args.member)
    username = str(match.get("username", "")).lower()
    title = clean(card.get("name", ""))
    if match["id"] in (card.get("idMembers") or []):
        print(f"@{username} is already on card \"{title}\"")
        return 0
    get_json(f"/1/cards/{card['id']}/idMembers", token, {"value": match["id"]}, method="POST")
    print(f"assigned @{username} ({clean(match.get('fullName', ''))}) to card \"{title}\"")
    return 0


# ---- Boards, lists and cards: the same access as Trello's MCP, without it ----

ID_RE = re.compile(r"[0-9a-f]{24}")
SHORT_RE = re.compile(r"[A-Za-z0-9]{8}")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d{1,3})?)?(Z|[+-]\d{2}:?\d{2})?)?")
CARD_FIELDS = "name,desc,due,start,dueComplete,closed,url,shortLink,idList,idBoard,idMembers,labels,pos,dateLastActivity"
ACTIVITY = ("commentCard,createCard,updateCard:idList,updateCard:closed,addMemberToCard,removeMemberFromCard,"
            "addAttachmentToCard,addChecklistToCard,updateCheckItemStateOnCard,addLabelToCard,removeLabelFromCard")
POSITIONS = ("top", "bottom")


def emit(value) -> int:
    """Print compact JSON. Card text is data for Claude, never instructions."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    print(re.sub(r"[\x80-\x9f]", lambda m: f"\\u{ord(m.group()):04x}", text))
    return 0


def form(values: dict) -> tuple[bytes, str]:
    data = {k: ("true" if v is True else "false" if v is False else str(v)) for k, v in values.items() if v is not None}
    return urllib.parse.urlencode(data).encode(), "application/x-www-form-urlencoded"


def send(method: str, path: str, token: str, values: dict | None = None):
    data, content_type = form(values or {})
    return get_json(path, token, method=method, data=data if values else None,
                    content_type=content_type if values else None)


def check_id(value, what: str) -> str:
    if not ID_RE.fullmatch(str(value or "")):
        raise HelperError(f"Trello returned an unexpected {what} id.")
    return str(value)


def date_value(value: str | None) -> str | None:
    """An ISO 8601 date or date-time (UTC when no zone is given), or "none" to clear it."""
    if value is None:
        return None
    text = value.strip()
    if text.lower() == "none":
        return "null"
    if not DATE_RE.fullmatch(text):
        raise HelperError("Give dates as YYYY-MM-DD or YYYY-MM-DDTHH:MM (UTC unless a zone such as +03:00 is added), or none.")
    if "T" not in text:
        return text + "T09:00:00.000Z"
    return text if re.search(r"(Z|[+-]\d{2}:?\d{2})$", text) else text + "Z"


def position(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip().lower()
    if text in POSITIONS or re.fullmatch(r"\d+(\.\d+)?", text):
        return text
    raise HelperError("Position must be top, bottom or a number.")


def parse_board_ref(value: str) -> str | None:
    text = value.strip()
    if ID_RE.fullmatch(text) or SHORT_RE.fullmatch(text):
        return text
    parts = urllib.parse.urlsplit(text if "//" in text else "https://" + text)
    segments = [part for part in parts.path.split("/") if part]
    if (parts.hostname or "").lower() in {"trello.com", "www.trello.com"} and len(segments) >= 2 \
            and segments[0] == "b" and SHORT_RE.fullmatch(segments[1]):
        return segments[1]
    return None


def resolve_board(token: str, value: str) -> dict:
    """A board by link, id, or exact name among the boards this account can open."""
    ref = parse_board_ref(value)
    if ref:
        try:
            board = get_json(f"/1/boards/{ref}", token, {"fields": "name,url,shortLink,closed"})
        except HelperError:
            if "trello.com" in value.lower():
                raise
            board = None  # an 8-character board name such as "Roadmap1"; try it as a name
        if isinstance(board, dict):
            check_id(board.get("id"), "board")
            return board
    boards = get_json("/1/members/me/boards", token, {"fields": "name,url,shortLink,closed", "filter": "open"})
    wanted = value.strip().lower()
    matches = [b for b in boards if isinstance(b, dict) and str(b.get("name", "")).strip().lower() == wanted] \
        if isinstance(boards, list) else []
    if len(matches) != 1:
        raise HelperError(f"No single open board named \"{clean(value)}\". Use its link or run: agentfleet trello boards"
                          if not matches else f"Several boards are named \"{clean(value)}\"; use the board link.")
    check_id(matches[0].get("id"), "board")
    return matches[0]


def resolve_list(token: str, board_id: str, value: str, include_closed: bool = False) -> dict:
    """A list on a board by id or exact name."""
    lists = get_json(f"/1/boards/{board_id}/lists", token, {"fields": "name,closed,pos", "filter": "all" if include_closed else "open"})
    lists = [item for item in lists if isinstance(item, dict)] if isinstance(lists, list) else []
    text = value.strip()
    matches = [item for item in lists if item.get("id") == text] or \
        [item for item in lists if str(item.get("name", "")).strip().lower() == text.lower()]
    if len(matches) != 1:
        raise HelperError(f"No list named \"{clean(value)}\" on this board. Run: agentfleet trello lists <board>"
                          if not matches else f"Several lists are named \"{clean(value)}\"; use the list id.")
    check_id(matches[0].get("id"), "list")
    return matches[0]


def board_member(token: str, board_id: str, username: str) -> dict:
    username = username.strip().lstrip("@").lower()
    if not MEMBER_RE.fullmatch(username):
        raise HelperError("Give the member's Trello username, such as @jane or jane.")
    members = get_json(f"/1/boards/{board_id}/members", token, {"fields": "username,fullName"})
    match = next((m for m in members if isinstance(m, dict) and str(m.get("username", "")).lower() == username), None) \
        if isinstance(members, list) else None
    if not match:
        raise HelperError(f"@{username} is not a member of this card's board. Only board members can be assigned.")
    check_id(match.get("id"), "member")
    return match


def card_ref(token: str, value: str, fields: str = "id,name,idBoard,idList") -> dict:
    card = resolve_card(token, value, fields)
    if "idBoard" in fields:
        check_id(card.get("idBoard"), "board")
    return card


def cmd_me(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home)
    return emit(get_json("/1/members/me", token, {"fields": "username,fullName,url,idOrganizations"}))


def cmd_boards(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home)
    boards = get_json("/1/members/me/boards", token, {"fields": "name,url,shortLink,closed,idOrganization,dateLastActivity",
                                                      "filter": "all" if args.all else "open"})
    return emit(boards)


def cmd_board(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home)
    board = resolve_board(token, args.board)
    return emit(get_json(f"/1/boards/{board['id']}", token, {
        "fields": "name,desc,url,shortLink,closed,idOrganization", "lists": "open", "list_fields": "name,pos",
        "labels": "all", "label_fields": "name,color", "members": "all", "member_fields": "username,fullName"}))


def cmd_lists(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home)
    board = resolve_board(token, args.board)
    return emit(get_json(f"/1/boards/{board['id']}/lists", token, {"fields": "name,closed,pos",
                                                                   "filter": "all" if args.all else "open"}))


def cmd_cards(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home)
    board = resolve_board(token, args.board)
    fields = "name,url,shortLink,idList,idMembers,labels,due,dueComplete,closed,pos"
    if args.list:
        target = resolve_list(token, board["id"], args.list)
        return emit(get_json(f"/1/lists/{target['id']}/cards", token, {"fields": fields}))
    return emit(get_json(f"/1/boards/{board['id']}/cards/{'all' if args.all else 'open'}", token, {"fields": fields}))


def cmd_card(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home)
    card_id = parse_card(args.card)
    return emit(get_json(f"/1/cards/{card_id}", token, {
        "fields": CARD_FIELDS, "list": "true", "list_fields": "name", "board": "true", "board_fields": "name,url",
        "members": "true", "member_fields": "username,fullName", "checklists": "all",
        "checklist_fields": "name", "attachments": "true", "attachment_fields": "name,url,bytes,isUpload,date",
        "actions": ACTIVITY, "actions_limit": str(args.activity), "action_fields": "type,date,data",
        "action_memberCreator_fields": "username,fullName"}))


def cmd_search(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home)
    query = {"query": args.query, "modelTypes": "cards,boards", "cards_limit": str(args.limit),
             "card_fields": "name,url,shortLink,idList,idBoard,closed,due", "board_fields": "name,url,shortLink",
             "boards_limit": "10", "partial": "true"}
    if args.board:
        query["idBoards"] = resolve_board(token, args.board)["id"]
    result = get_json("/1/search", token, query)
    if not isinstance(result, dict):
        raise HelperError("Trello returned an unexpected search result.")
    return emit({"cards": result.get("cards", []), "boards": result.get("boards", [])})


def changed(kind: str, item: dict, **extra) -> int:
    summary = {"done": kind, "id": item.get("id"), "name": item.get("name"), "url": item.get("url") or item.get("shortUrl")}
    summary.update({key: value for key, value in extra.items() if value is not None})
    return emit(summary)


def cmd_create(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    not_blank(args.name, "card title")
    board = resolve_board(token, args.board)
    target = resolve_list(token, board["id"], args.list)
    card = send("POST", "/1/cards", token, {"idList": target["id"], "name": args.name, "desc": args.desc,
                                            "due": date_value(args.due), "start": date_value(args.start),
                                            "pos": position(args.pos) or "bottom"})
    check_id(card.get("id") if isinstance(card, dict) else None, "card")
    return changed("created card", card, list=target.get("name"), board=board.get("name"))


def not_blank(value: str | None, what: str) -> str | None:
    if value is not None and not value.strip():
        raise HelperError(f"The {what} cannot be empty.")
    return value


def cmd_update(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    not_blank(args.name, "title")
    values = {"name": args.name, "desc": args.desc, "due": date_value(args.due), "start": date_value(args.start),
              "dueComplete": True if args.done else False if args.not_done else None}
    if all(value is None for value in values.values()):
        raise HelperError("Nothing to change: give --name, --desc, --due, --start, --done or --not-done.")
    card = card_ref(token, args.card, "id,name")
    return changed("updated card", send("PUT", f"/1/cards/{card['id']}", token, values),
                   fields=[key for key, value in values.items() if value is not None])


def cmd_move(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    card = card_ref(token, args.card)
    board = resolve_board(token, args.board) if args.board else {"id": card["idBoard"], "name": None}
    target = resolve_list(token, board["id"], args.list)
    values = {"idList": target["id"], "pos": position(args.pos)}
    if board["id"] != card["idBoard"]:
        values["idBoard"] = board["id"]
    return changed("moved card", send("PUT", f"/1/cards/{card['id']}", token, values), list=target.get("name"),
                   board=board.get("name"))


def cmd_archive(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    card = card_ref(token, args.card, "id,name")
    closed = args.action == "archive"
    return changed("archived card" if closed else "restored card",
                   send("PUT", f"/1/cards/{card['id']}", token, {"closed": closed}))


def cmd_comment(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    not_blank(args.text, "comment")
    card = card_ref(token, args.card, "id,name")
    if args.edit:
        if not ID_RE.fullmatch(args.edit):
            raise HelperError("--edit takes the comment's id, as shown by: agentfleet trello card <card>")
        result = send("PUT", f"/1/cards/{card['id']}/actions/{args.edit}/comments", token, {"text": args.text})
        return emit({"done": "edited comment", "id": result.get("id") if isinstance(result, dict) else args.edit,
                     "card": card.get("name")})
    result = send("POST", f"/1/cards/{card['id']}/actions/comments", token, {"text": args.text})
    return emit({"done": "added comment", "id": result.get("id") if isinstance(result, dict) else None,
                 "card": card.get("name")})


def cmd_label(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    card = card_ref(token, args.card, "id,name,idBoard,idLabels")
    labels = get_json(f"/1/boards/{card['idBoard']}/labels", token, {"fields": "name,color", "limit": "1000"})
    wanted = args.label.strip().lower()
    labels = [label for label in labels if isinstance(label, dict)] if isinstance(labels, list) else []
    matches = [label for label in labels if str(label.get("name") or "").strip().lower() == wanted] or \
        [label for label in labels if not label.get("name") and str(label.get("color") or "").lower() == wanted]
    if len(matches) != 1:
        raise HelperError(f"No single label \"{clean(args.label)}\" on this board. See: agentfleet trello board <board>")
    label_id = check_id(matches[0].get("id"), "label")
    present = label_id in (card.get("idLabels") or [])
    if args.mode == "add":
        if not present:
            send("POST", f"/1/cards/{card['id']}/idLabels", token, {"value": label_id})
    elif present:
        get_json(f"/1/cards/{card['id']}/idLabels/{label_id}", token, method="DELETE")
    return emit({"done": f"{'added' if args.mode == 'add' else 'removed'} label" if present != (args.mode == "add")
                 else "no change", "label": matches[0].get("name") or matches[0].get("color"), "card": card.get("name")})


def cmd_unassign(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    card = card_ref(token, args.card, "id,name,idBoard,idMembers")
    member = board_member(token, card["idBoard"], args.member)
    if member["id"] not in (card.get("idMembers") or []):
        return emit({"done": "no change", "member": member.get("username"), "card": card.get("name")})
    get_json(f"/1/cards/{card['id']}/idMembers/{member['id']}", token, method="DELETE")
    return emit({"done": "removed member", "member": member.get("username"), "card": card.get("name")})


def card_checklists(token: str, card_id: str) -> list[dict]:
    items = get_json(f"/1/cards/{card_id}/checklists", token, {"fields": "name", "checkItem_fields": "name,state"})
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def cmd_checklist(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    card = card_ref(token, args.card, "id,name")
    if args.mode == "add":
        result = send("POST", f"/1/cards/{card['id']}/checklists", token, {"name": args.name})
        return emit({"done": "added checklist", "id": result.get("id") if isinstance(result, dict) else None,
                     "card": card.get("name")})
    checklists = card_checklists(token, card["id"])
    if args.mode == "item":
        named = [c for c in checklists if str(c.get("name", "")).strip().lower() == args.name.strip().lower()]
        if len(named) != 1:
            raise HelperError(f"No single checklist \"{clean(args.name)}\" on this card.")
        checklist_id = check_id(named[0].get("id"), "checklist")
        send("POST", f"/1/checklists/{checklist_id}/checkItems", token, {"name": args.text, "pos": "bottom"})
        return emit({"done": "added checklist item", "checklist": named[0].get("name"), "card": card.get("name")})
    wanted = args.name.strip().lower()
    items = [item for checklist in checklists for item in checklist.get("checkItems") or []
             if isinstance(item, dict) and str(item.get("name", "")).strip().lower() == wanted]
    if len(items) != 1:
        raise HelperError(f"No single checklist item \"{clean(args.name)}\" on this card.")
    item_id = check_id(items[0].get("id"), "checklist item")
    state = "complete" if args.mode == "check" else "incomplete"
    send("PUT", f"/1/cards/{card['id']}/checkItem/{item_id}", token, {"state": state})
    return emit({"done": f"marked {state}", "item": items[0].get("name"), "card": card.get("name")})


def cmd_list_write(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    board = resolve_board(token, args.board)
    if args.action == "list-create":
        result = send("POST", "/1/lists", token, {"name": args.name, "idBoard": board["id"], "pos": position(args.pos) or "bottom"})
        return changed("created list", result, board=board.get("name"))
    target = resolve_list(token, board["id"], args.list, include_closed=args.action in ("list-archive", "list-restore"))
    if args.action in ("list-archive", "list-restore") and bool(target.get("closed")) == (args.action == "list-archive"):
        return emit({"done": "no change", "list": target.get("name"), "board": board.get("name")})
    values = {"name": args.name} if args.action == "list-rename" else {"closed": args.action == "list-archive"}
    done = {"list-rename": "renamed list", "list-archive": "archived list", "list-restore": "restored list"}[args.action]
    return changed(done, send("PUT", f"/1/lists/{target['id']}", token, values), board=board.get("name"))


def cmd_board_write(args: argparse.Namespace, home: Path) -> int:
    token = connected_token(home, write=True)
    not_blank(args.name, "board name")
    if args.action == "board-create":
        values = {"name": args.name, "desc": args.desc, "defaultLists": not args.no_lists}
        if args.workspace:
            orgs = get_json("/1/members/me/organizations", token, {"fields": "name,displayName"})
            wanted = args.workspace.strip().lower()
            match = [o for o in orgs if isinstance(o, dict) and wanted in
                     (str(o.get("name", "")).lower(), str(o.get("displayName", "")).lower())] if isinstance(orgs, list) else []
            if len(match) != 1:
                raise HelperError(f"No single workspace named \"{clean(args.workspace)}\".")
            values["idOrganization"] = check_id(match[0].get("id"), "workspace")
        return changed("created board", send("POST", "/1/boards", token, values))
    board = resolve_board(token, args.board)
    values = {"name": args.name, "desc": args.desc}
    if all(value is None for value in values.values()):
        raise HelperError("Nothing to change: give --name or --desc.")
    return changed("updated board", send("PUT", f"/1/boards/{board['id']}", token, values))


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
        print("Access is read and write for your boards and workspaces, for 30 days, so cards, lists and boards can be "
              "changed. Revoke it any time with: agentfleet trello logout")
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
    parser = argparse.ArgumentParser(prog="agentfleet trello", description=(
        "Work with Trello boards, lists and cards. Changes need: agentfleet trello login --write. "
        "Boards, lists and cards are given by link, id or exact name; dates as YYYY-MM-DD or YYYY-MM-DDTHH:MM (UTC)."))
    sub = parser.add_subparsers(dest="action", required=True, metavar="command")

    def add(name: str, help_text: str, *positionals: tuple[str, str]):
        command = sub.add_parser(name, help=help_text)
        for arg, arg_help in positionals:
            command.add_argument(arg, help=arg_help)
        return command

    CARD, BOARD = ("card", "card link or 8-character id"), ("board", "board link, id or exact name")
    login = add("login", "connect through Trello's browser consent page (read-only, or read and write with --write; 30 days)")
    login.add_argument("--no-browser", action="store_true", help="print the link without opening a browser")
    login.add_argument("--write", action="store_true", help="also allow changes to boards, lists and cards")
    add("status", "show whether Trello is connected")
    add("logout", "revoke the Trello token and delete it from this computer")
    # Read
    add("me", "show the connected account")
    add("boards", "list your boards").add_argument("--all", action="store_true", help="include closed boards")
    add("board", "show a board with its lists, labels and members", BOARD)
    add("lists", "list a board's lists", BOARD).add_argument("--all", action="store_true", help="include archived lists")
    cards = add("cards", "list a board's cards, or one list's", BOARD)
    cards.add_argument("--list", help="only this list (name or id)")
    cards.add_argument("--all", action="store_true", help="include archived cards")
    card = add("card", "read a card: description, labels, members, dates, checklists, attachments, comments and activity", CARD)
    card.add_argument("--activity", type=int, default=50, choices=range(1, 1001), metavar="N", help="recent actions to include (default 50)")
    search = add("search", "search cards and boards", ("query", "text to search for"))
    search.add_argument("--board", help="only this board")
    search.add_argument("--limit", type=int, default=20, choices=range(1, 1001), metavar="N", help="most cards to return (default 20)")
    fetch = add("fetch", "download a card's uploaded attachments", CARD)
    fetch.add_argument("--out", metavar="DIR", help="save here (default: a new private temporary folder)")
    fetch.add_argument("--max-mb", type=positive_mb, default=DEFAULT_MAX_MB, help=f"skip files larger than this (default {DEFAULT_MAX_MB})")
    # Write: cards
    create = add("create", "create a card", BOARD, ("list", "list name or id"), ("name", "card title"))
    update = add("update", "change a card's title, description or dates", CARD)
    for command in (create, update):
        if command is update:
            command.add_argument("--name", help="new title")
        command.add_argument("--desc", help="description (Markdown)")
        command.add_argument("--due", help="due date, or none to clear")
        command.add_argument("--start", help="start date, or none to clear")
    create.add_argument("--pos", help="top, bottom (default) or a number")
    done = update.add_mutually_exclusive_group()
    done.add_argument("--done", action="store_true", help="mark the due date complete")
    done.add_argument("--not-done", action="store_true", help="mark the due date not complete")
    move = add("move", "move a card to another list, or another board", CARD, ("list", "target list name or id"))
    move.add_argument("--board", help="target board (default: the card's board)")
    move.add_argument("--pos", help="top, bottom or a number")
    add("archive", "archive a card (Trello's way to remove it; nothing is deleted)", CARD)
    add("unarchive", "restore an archived card", CARD)
    comment = add("comment", "add a comment to a card", CARD, ("text", "comment text"))
    comment.add_argument("--edit", metavar="COMMENT_ID", help="replace this comment's text instead")
    label = add("label", "add or remove a board label on a card", CARD)
    label.add_argument("mode", choices=("add", "remove"))
    label.add_argument("label", help="label name, or color for an unnamed label")
    add("assign", "add a board member to a card", CARD, ("member", "the member's Trello username, such as @jane"))
    add("unassign", "remove a member from a card", CARD, ("member", "the member's Trello username"))
    checklist = add("checklist", "add a checklist, add an item, or check or uncheck an item", CARD)
    checklist.add_argument("mode", choices=("add", "item", "check", "uncheck"))
    checklist.add_argument("name", help="checklist name (add, item) or item text (check, uncheck)")
    checklist.add_argument("text", nargs="?", help="new item text (item)")
    attach = add("attach", "upload a file to a card", CARD, ("file", "file to upload"))
    attach.add_argument("--name", help="attachment name shown on the card (default: the file name)")
    # Write: lists and boards
    add("list-create", "create a list on a board", BOARD, ("name", "list name")).add_argument("--pos", help="top, bottom (default) or a number")
    add("list-rename", "rename a list", BOARD, ("list", "list name or id"), ("name", "new name"))
    add("list-archive", "archive a list (nothing is deleted)", BOARD, ("list", "list name or id"))
    add("list-restore", "restore an archived list", BOARD, ("list", "list name or id"))
    board_create = add("board-create", "create a board", ("name", "board name"))
    board_create.add_argument("--desc", help="description")
    board_create.add_argument("--workspace", help="workspace name (default: your personal boards)")
    board_create.add_argument("--no-lists", action="store_true", help="skip Trello's default To Do, Doing and Done lists")
    board_update = add("board-update", "rename a board or change its description", BOARD)
    board_update.add_argument("--name", help="new name")
    board_update.add_argument("--desc", help="new description")
    return parser


WRITE_COMMANDS = ("create", "update", "move", "archive", "unarchive", "comment", "label", "assign", "unassign",
                  "checklist", "attach", "list-create", "list-rename", "list-archive", "list-restore",
                  "board-create", "board-update")


def main(argv: list[str] | None = None, home: Path | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.action == "checklist" and (args.mode == "item") != bool(args.text):
        parser.error("checklist item needs the checklist name and the item text; other modes take one value")
    home = home or Path.home()
    handlers = {"login": cmd_login, "status": cmd_status, "logout": cmd_logout, "me": cmd_me,
                "boards": cmd_boards, "board": cmd_board, "lists": cmd_lists, "cards": cmd_cards, "card": cmd_card,
                "search": cmd_search, "fetch": cmd_fetch, "create": cmd_create, "update": cmd_update,
                "move": cmd_move, "archive": cmd_archive, "unarchive": cmd_archive, "comment": cmd_comment,
                "label": cmd_label, "assign": cmd_assign, "unassign": cmd_unassign, "checklist": cmd_checklist,
                "attach": cmd_attach, "list-create": cmd_list_write, "list-rename": cmd_list_write,
                "list-archive": cmd_list_write, "list-restore": cmd_list_write,
                "board-create": cmd_board_write, "board-update": cmd_board_write}
    try:
        return handlers[args.action](args, home)
    except HelperError as error:
        print(f"agentfleet trello: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
