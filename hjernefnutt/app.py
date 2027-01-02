"""hjernefnutt: "mcp" vault (what AIs see over MCP) + "private" vault (local only). Web UI/API for the owner."""
import mimetypes
from importlib.util import find_spec
import asyncio
import base64
import contextlib
import functools
import hmac
import json
import logging
import os
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from meilisearch import Client
from meilisearch.errors import MeilisearchError
from pydantic import BaseModel, Field

from . import bitwarden, chat, clip, digest, mcp_server, push, reminders
from . import meili as bundled_meili
from .chats import Chats
from .release import VERSION, changelog as release_notes
from .auth import ApiKeys, Sessions, _write_private
from .vault import ARCHIVE, ATTACHMENTS, CHANNELS, EXCLUDE, INBOX, JOURNAL, JOURNAL_TEMPLATE, LAYOUT, folders, PROJECTS, TEMPLATES, IMAGE_TYPES, WIKILINK, ConflictError, PathError, Vault, embedder, fill_template, link_key, notifier, repair_link, search_all
from .vault import _frontmatter as vault_frontmatter, health_note_key as _note_key, health_pair_key

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs every address in full: devices' push addresses, the ntfy topic
log = logging.getLogger("hjernefnutt")

env = os.environ
MCP_TOKEN = env.get("MCP_TOKEN", "")  # optional legacy shared token; per-agent API keys replace it
OWNER_PASSWORD = env.get("OWNER_PASSWORD", "")
OWNER_USERNAME = env.get("OWNER_USERNAME", "owner")
CHAT_BASE_URL = env.get("CHAT_BASE_URL", "")
CHAT_MODEL = env.get("CHAT_MODEL", "qwen3.6-27b")
RERANK_MODEL = env.get("RERANK_MODEL", "")  # optional reranker (/rerank), e.g. bge-reranker-v2-m3
RERANK_URL = env.get("RERANK_URL", "") or CHAT_BASE_URL  # unset = the chat server, as before RERANK_URL existed
if MCP_TOKEN and len(MCP_TOKEN) < 24:
    raise SystemExit("MCP_TOKEN must be at least 24 characters, or left empty (use API keys from Settings instead)")

files = Path(env.get("FILES_DIR", "/files"))
PASSWORD_FILE = Path(env.get("PASSWORD_FILE", files / "owner-password.json"))
if len(OWNER_PASSWORD) < 12 and not PASSWORD_FILE.exists():  # a password changed in Settings replaces OWNER_PASSWORD
    raise SystemExit("OWNER_PASSWORD must be at least 12 characters (set it in .env)")
GIT_INTERVAL = max(10, int(env.get("GIT_INTERVAL", 60)))  # 0 would run git back to back
# pull/push with the remote only this often (commits stay every GIT_INTERVAL); start and stop always sync
PUSH_INTERVAL = max(GIT_INTERVAL, int(env.get("PUSH_INTERVAL") or 3600))
GIT_WEBHOOK_SECRET = env.get("GIT_WEBHOOK_SECRET", "")
meili_child = None  # the bundled Meilisearch process, if we run one
if env.get("MEILI_URL"):  # an external Meilisearch
    meili = Client(env["MEILI_URL"], env.get("MEILI_MASTER_KEY"))
else:  # the bundled one (the container image ships it): index, key and embedding model live in files/meili
    # ponytail: started at import (the vaults below need the client); stopped at the end of lifespan, atexit as backup
    meili_url, meili_key, meili_child = bundled_meili.start(files / "meili")
    meili = Client(meili_url, meili_key)
# side "mcp" = the vault exposed over MCP (index uid stays "shared" so a rename needs no re-embedding)
prefix = env.get("INDEX_PREFIX", "")  # lets a second instance (e.g. a sandbox) share one Meilisearch
shared = Vault(prefix + "shared", env.get("SHARED_VAULT", "/vault/shared"), meili, files / "shared", skip_dirs=(TEMPLATES.rstrip("/"), *(d.rstrip("/") for d in EXCLUDE)), side="mcp",
               embedder=embedder())
private = Vault(prefix + "private", env.get("PRIVATE_VAULT", "/vault/private"), meili, files / "private", skip_dirs=("outbox", *(d.rstrip("/") for d in EXCLUDE)), side="private",
                embedder=embedder("PRIVATE_"))  # never the shared settings: its own, local by default
vaults = {"mcp": shared, "private": private}
shared.notify = private.notify = notifier(env.get("NOTIFY_URL", ""), env.get("NOTIFY_TOKEN", ""))  # git trouble, proposals
OWNER = "owner (web UI)"
sessions = Sessions(OWNER_USERNAME, OWNER_PASSWORD, PASSWORD_FILE, files / "session-secret.json")
chats_store = Chats(files / "chats")  # saved conversations; never in the mcp vault
keys = ApiKeys(Path(env.get("KEYS_FILE", files / "api-keys.json")), MCP_TOKEN)
COOKIE = "hf_session"
PUBLIC = {"/login", "/favicon.ico", "/share", "/sw.js", "/healthz", "/readyz", "/api/webhook/git"}

rerank = (functools.partial(chat.rerank, RERANK_URL, RERANK_MODEL, api_key=env.get("RERANK_API_KEY", ""))
          if RERANK_URL and RERANK_MODEL else None)
_rh = env.get("REMIND_HOUR", "8").strip().lower()  # local hour for the morning summary of due dates; "off" = none
REMIND_DEFAULT = None if _rh == "off" else min(max(int(_rh), 0), 23)  # until the owner picks one in Settings
PUBLIC_URL = env.get("PUBLIC_URL", "").strip().rstrip("/")  # where the owner opens the web UI, for links in notifications
WRITES = files / "agent-writes.json"  # agent writes waiting for their notification
if shared.notify:
    reminders.watch_writes(vaults, WRITES, lambda: notify_writes())
AUDIT = files / "mcp-audit.jsonl"  # one line per MCP tool call (key, tool, compact args; never note text)
pushes = push.Push(files / "push.json")
bitwarden.Access.on_request = staticmethod(pushes.send)
secrets_access = None
bw_managed = not env.get("BITWARDEN_CONFIG")
bw_path = files / "bitwarden-connection.json" if bw_managed else Path(env["BITWARDEN_CONFIG"])
bw_sdk = find_spec("bitwarden_sdk") is not None
bw_lock = threading.Lock()
if bw_sdk and bw_path.exists():
    try:
        provider = bitwarden.Bitwarden(bw_path)
        secrets_access = bitwarden.Access(provider, files / f"bitwarden-{provider.scope}.json", keys)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logging.error("Bitwarden disabled. Check the configuration file and restart.")
secret_patterns = mcp_server.load_patterns(files / "secret-patterns.txt")
mcp = mcp_server.build(shared, rerank, secrets_access=(lambda: secrets_access) if bw_sdk else None, require_key=True, audit=AUDIT, guide_review=lambda: guide_review(),
                       conflicts=lambda: _conflicts("mcp"),  # the last scan's conflicts between shared notes only
                       task_reminder=lambda: task_reminder(), health_aside=lambda: _aside("mcp"),
                       patterns=secret_patterns,
                       # review-mode keys queue proposals in private outbox/: a write-only door, MCP never gets the vault
                       propose=lambda path, content, reason, by, kind, base:
                           chat.propose(private, path, content, reason, shared, by=by, kind=kind, base=base))
mcp_app = mcp.streamable_http_app(streamable_http_path="/mcp", host="0.0.0.0")
git_loops: list[asyncio.Task] = []  # for /readyz


@contextlib.asynccontextmanager
async def lifespan(_):
    async def logged(what: str, fn):  # a failed reindex or embedder check must not stop the watcher
        try:
            await asyncio.to_thread(fn)
        except Exception:
            log.exception("%s failed", what)

    async def index_then_watch(v: Vault):
        await logged(f"{v.name}: reindex", v.reindex)
        await asyncio.gather(v.watch(), logged(f"{v.name}: embedder check", v.check_embedder))

    async def recheck_index():  # after a Meilisearch restart: what changed while it was down was not indexed
        for v in vaults.values():
            await logged(f"{v.name}: index setup", v.setup)
            await logged(f"{v.name}: reindex", v.reindex)
        for v in vaults.values():
            await logged(f"{v.name}: embedder check", v.check_embedder)

    def died(t: asyncio.Task):  # background tasks otherwise fail silently
        if not t.cancelled() and t.exception():
            log.error("background task %s stopped", t.get_name(), exc_info=t.exception())

    async def expire_secret_changes():
        while True:
            await asyncio.sleep(60)
            if secrets_access:
                await logged("expire secret proposals", secrets_access.expire_changes)

    tasks = []
    if bw_sdk:
        tasks.append(asyncio.create_task(expire_secret_changes(), name="expire secret proposals"))
    git_loops.clear()
    for v in vaults.values():
        await asyncio.to_thread(v.git_sync)
        await asyncio.to_thread(v.setup)
        git_loops.append(asyncio.create_task(v.git_loop(GIT_INTERVAL, PUSH_INTERVAL), name=f"{v.name} git"))
        tasks += [asyncio.create_task(index_then_watch(v), name=f"{v.name} index"), git_loops[-1]]
    chat.recover_approvals(private)
    if meili_child:
        tasks.append(asyncio.create_task(meili_child.watch(recheck_index), name="meili"))
    tasks.append(asyncio.create_task(digest.loop(shared, lambda: digest_mode() == "auto"), name="digest"))  # last week's digest, checked hourly
    if shared.notify:  # what's due or overdue, once a morning (Settings can turn it on and off without a restart)
        tasks.append(asyncio.create_task(reminders.loop(vaults, shared.notify, files / "reminders-sent", remind_hour), name="reminders"))
        tasks.append(asyncio.create_task(reminders.writes_loop(shared, shared.notify, WRITES, notify_writes, PUBLIC_URL), name="agent writes"))
    for t in tasks:
        t.add_done_callback(died)
    log.info("ready: mcp=%s private=%s", shared.root, private.root)
    async with mcp.session_manager.run():
        yield
    for v in vaults.values():
        v.stopping.set()  # ends a still-running embedder check, so shutdown doesn't wait on it
    for t in tasks:
        t.cancel()
    for v in vaults.values():
        await asyncio.to_thread(v.git_sync)
    if meili_child:  # also ends a still-running embedder check, whose thread would otherwise hold up the exit
        await asyncio.to_thread(meili_child)


app = FastAPI(title="hjernefnutt", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.router.routes.extend(mcp_app.routes)  # served at exactly /mcp (a Mount would 307-redirect to /mcp/)


def _client(request: Request) -> str:
    return request.client.host if request.client else ""


@app.middleware("http")
async def auth(request: Request, call_next):
    live.hook_shutdown()  # long polls may be the only active requests
    path, h = request.url.path, request.headers.get("authorization", "")
    if path.startswith("/mcp"):
        who = keys.identity(h.removeprefix("Bearer ")) if h.startswith("Bearer ") else None
        if not who:
            log.warning("rejected MCP auth from %s", _client(request) or "?")  # the key is never logged, not even part of it
            return JSONResponse({"error": "unauthorized"}, 401)
        request.state.key, request.state.readonly, request.state.review, request.state.kid = who  # always set here: the MCP tools refuse writes without them
        return await call_next(request)
    if path in PUBLIC or path.startswith(("/pwa/", "/vendor/fonts/")):  # install manifest + icons, and the typeface the login page uses: nothing private
        return await call_next(request)
    ok = sessions.valid(request.cookies.get(COOKIE))
    if not ok and h.startswith("Basic "):  # scripts/curl; never challenged (no browser dialog)
        try:
            u, _, pw = base64.b64decode(h.removeprefix("Basic ")).decode().partition(":")
        except ValueError:
            u = pw = ""
        ok = await asyncio.to_thread(sessions.attempt, u, pw, _client(request))  # same lockout as the login form; scrypt off the event loop
    if not ok:
        if path.startswith(("/api/", "/files/")):
            return JSONResponse({"error": "login required"}, 401)
        return RedirectResponse("/login", 303)
    # CSRF: SameSite=Lax already blocks most cross-site posts; a custom header forces a CORS preflight we never allow
    if request.method not in ("GET", "HEAD") and request.headers.get("x-hjernefnutt") != "1":
        return JSONResponse({"error": "missing X-Hjernefnutt header"}, 403)
    return await call_next(request)


# Everything the page runs is served from here (static/vendor, built by vendor-build/). The CSP makes the browser refuse
# scripts that aren't ours (inline ones only by hash), and any fetch, form post or image to another origin, so an injected
# note can't ship notes elsewhere. Remote images in notes therefore don't load; the clipper saves a page's images locally.
def _script_hashes() -> str:
    import hashlib
    static = Path(__file__).parent / "static"
    return " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(m.encode()).digest()).decode()}'"
                    for f in ("index.html", "login.html") for m in re.findall(r"<script>(.*?)</script>", (static / f).read_text(), re.S))


CSP = (f"default-src 'self'; script-src 'self' {_script_hashes()}; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    r = await call_next(request)
    r.headers.setdefault("Content-Security-Policy", CSP)
    r.headers.setdefault("X-Content-Type-Options", "nosniff")
    r.headers.setdefault("Referrer-Policy", "same-origin")
    return r


app.mount("/vendor", StaticFiles(directory=Path(__file__).parent / "static" / "vendor"), name="vendor")
mimetypes.add_type("application/manifest+json", ".webmanifest")
app.mount("/pwa", StaticFiles(directory=Path(__file__).parent / "static" / "pwa"), name="pwa")  # "install app" on phones


@app.get("/healthz", include_in_schema=False)
async def healthz():  # liveness: the process serves requests
    return Response()


@app.get("/readyz", include_in_schema=False)
async def readyz():  # public, so a status code only; a remote git outage is git_ok's job, not this
    ok = len(git_loops) == len(vaults) and not any(t.done() for t in git_loops)
    if ok:
        try:
            async with httpx.AsyncClient(timeout=2) as c:
                ok = (await c.get(meili.config.url.rstrip("/") + "/health")).status_code == 200
        except httpx.HTTPError:
            ok = False
    return Response(status_code=200 if ok else 503)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():  # browsers and bookmark tools ask for it without reading the page's <link rel="icon">
    return FileResponse(Path(__file__).parent / "static" / "pwa" / "icon-192.png", media_type="image/png")


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    """Offline reading (static/sw.js). Public: it holds no data, and the browser checks it for updates without asking."""
    js = (Path(__file__).parent / "static" / "sw.js").read_text().replace("__VERSION__", VERSION)
    return Response(js, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/share", include_in_schema=False)
def share(request: Request):
    """Android's Share menu (manifest share_target) lands here. Public, and it only moves the query into the fragment: the
    fragment survives the login redirect, and the page just fills in a form the owner saves (or not)."""
    return RedirectResponse("/#/share?" + request.url.query, 303)


@app.get("/login")
def login_page():
    """Only the saved light/dark choice is passed to the (public) login page, nothing else from the preferences."""
    html = (Path(__file__).parent / "static" / "login.html").read_text()
    try:
        theme = json.loads(_prefs().get("settings") or "{}").get("theme")
    except (ValueError, TypeError, AttributeError):  # damaged settings: the login page still renders
        theme = None
    if theme in ("light", "dark", "black"):
        html = html.replace('<html lang="en">', f'<html lang="en" data-theme-pref="{theme}">', 1)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


def _with_session(r, request: Request):
    # uvicorn sets the scheme from X-Forwarded-Proto only for proxies in FORWARDED_ALLOW_IPS; a proxy in another container
    # usually isn't, so its header is read here too (the first hop's value). A forged one can only add Secure: harmless.
    https = "https" in (request.url.scheme, request.headers.get("x-forwarded-proto", "").split(",")[0].strip())
    r.set_cookie(COOKIE, sessions.issue(), max_age=30 * 86400, httponly=True, samesite="lax", secure=https)
    return r


@app.post("/login", max_body_size=4096)  # the one form open without login: no room to fill memory
def login(request: Request, username: str = Form(""), password: str = Form("")):
    ok = sessions.attempt(username, password, _client(request))
    if ok is None:
        return RedirectResponse("/login?e=locked", 303)
    if not ok:
        log.warning("failed login from %s", request.client.host if request.client else "?")  # no username: could be a mistyped password
        return RedirectResponse("/login?e=bad", 303)
    r = RedirectResponse("/", 303)
    return _with_session(r, request)


class PasswordIn(BaseModel):
    current: str
    new: str


@app.post("/api/password")
def change_password(body: PasswordIn, request: Request):
    ok = sessions.attempt(sessions.username, body.current, _client(request))
    if ok is None:
        raise HTTPException(429, "too many failed attempts, try again in 15 minutes")
    if not ok:
        raise HTTPException(403, "current password is wrong")
    try:
        sessions.change_password(body.current, body.new)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    log.warning("owner password changed from %s", request.client.host if request.client else "?")
    r = JSONResponse({"ok": True})  # every other session is now invalid; keep this browser signed in
    return _with_session(r, request)


@app.post("/api/logout")
def logout(request: Request):
    sessions.revoke(request.cookies.get(COOKIE))
    r = JSONResponse({"ok": True})
    r.delete_cookie(COOKIE)
    return r


class GrantSnapshot(BaseModel):
    source: str
    mode: Literal["read", "write"]
    until: int | None


class SecretGrant(BaseModel):
    keep_expiry: GrantSnapshot | None = None
    sid: str
    kid: str = ""
    mode: Literal["show", "hide", "read", "write", "deny", "dismiss", "once", "block", "inherit"]
    minutes: int = 60
    folder: str = ""  # creation only: the folder the owner approved, and the key's access to it if it's new
    folder_mode: Literal["read", "write", "none"] = "write"
    asked: Literal["", "read", "write"] = ""  # from a popup: what it said the agent asked for


@app.post("/api/bitwarden/catalog")
def secret_catalog():
    access = secrets_access
    status = {"setup": bw_sdk and bw_managed, "region": getattr(getattr(access, "provider", None), "region", "eu")}
    if not access:
        return {"enabled": False, **status}
    try:
        rows = access.catalog()
    except bitwarden.Unavailable as exc:
        return {"enabled": False, "error": str(exc), **status}
    agents = keys.list()
    return {"enabled": True, "rows": rows, "keys": agents, "key_revision": access.key_revision(agents), **status}


@app.get("/api/bitwarden/pending")
def secret_requests():
    return secrets_access.pending_status() if secrets_access else {"count": 0}


class Device(BaseModel):
    endpoint: str
    test: bool = False


@app.get("/api/push")
def push_key():
    return {"key": pushes.key()}


@app.post("/api/push")
def push_on(body: Device):
    pushes.add(body.endpoint)
    if body.test:
        pushes.tested = time.time()
    if body.test and not pushes.wake(body.endpoint):
        pushes.remove(body.endpoint)
        raise HTTPException(502, "the server can't reach your browser's push service")
    return {"ok": True}


@app.post("/api/push/off")
def push_off(body: Device):
    pushes.remove(body.endpoint)
    return {"ok": True}


@app.get("/api/push/popups")
def push_popups():
    """For the service worker, when a push woke it. Without Bitwarden's names it answers 503 and a general popup is shown."""
    try:
        return push.popups(secrets_access.catalog() if secrets_access else [], keys.list(), popup_minutes(), time.time() - pushes.tested < 120)
    except bitwarden.Unavailable:
        raise HTTPException(503, "Bitwarden unavailable") from None


@app.post("/api/bitwarden/setup")
async def setup_bitwarden(request: Request):
    # Parse manually so validation errors never include the submitted token.
    if not bw_managed or not bw_sdk:
        raise HTTPException(404)
    try:
        data = await request.json()
        url, token = data["url"], data["token"]
        region = data.get("region", "eu")
        if not isinstance(region, str) or not isinstance(url, str) or not isinstance(token, str):
            raise TypeError
    except (TypeError, ValueError, KeyError):
        raise HTTPException(400, "Enter a project URL and access token") from None

    def save():
        global secrets_access
        with bw_lock:
            name, secrets_access = bitwarden.configure(bw_path, keys, url, token, region)
            return name

    name = await asyncio.to_thread(save)
    return JSONResponse({"project": name}, headers={"Cache-Control": "no-store"})


class SecretNaming(BaseModel):
    action: Literal["enable", "disable", "restore"]
    revision: str
    preview: bool = True


@app.post("/api/bitwarden/naming")
def secret_naming(body: SecretNaming):
    if not secrets_access:
        raise HTTPException(404)
    count = secrets_access.naming(body.action, body.revision, preview=body.preview)
    if not body.preview:
        mcp_server.audit_write(AUDIT, {"time": datetime.now(timezone.utc).isoformat(), "key": OWNER,
                                      "tool": "secret_naming", "args": {"action": body.action, "count": count}, "ms": 0})
    return {"count": count}


class SecretFolder(BaseModel):
    action: Literal["new", "rename", "move", "delete"]
    fid: str = ""
    name: str = ""
    ids: list[str] = []
    revision: str


@app.post("/api/bitwarden/folder")
def secret_folder(body: SecretFolder):
    if not secrets_access:
        raise HTTPException(404)
    fid = secrets_access.folder(**body.model_dump())
    mcp_server.audit_write(AUDIT, {"time": datetime.now(timezone.utc).isoformat(), "key": OWNER,
                                  "tool": "secret_folder", "args": {"action": body.action, "fid": fid, "ids": body.ids}, "ms": 0})
    return {"id": fid}


@app.post("/api/bitwarden/secret")
async def secret_create(request: Request):
    # Parse manually so validation errors never include the submitted value.
    if not (access := secrets_access):
        raise HTTPException(404)
    try:
        data = await request.json()
        name, value, fid, username = data["name"], data["value"], data.get("folder", ""), data.get("username", "")
        purpose = data.get("purpose", "")
        if not all(isinstance(x, str) for x in (name, value, fid, username, purpose)):
            raise TypeError
    except (TypeError, ValueError, KeyError, AttributeError):
        raise HTTPException(400, "Enter a name and a value") from None
    mcp_server.check_purpose(purpose, secret_patterns, value)
    sid = await asyncio.to_thread(access.create, name, value, fid, username, purpose)
    mcp_server.audit_write(AUDIT, {"time": datetime.now(timezone.utc).isoformat(), "key": OWNER,
                                  "tool": "secret_create", "args": {"sid": sid, "fid": fid}, "ms": 0})
    return {"id": sid}


@app.post("/api/bitwarden/secret/{sid}/edit")
async def secret_edit(sid: UUID, request: Request):
    if not (access := secrets_access):
        raise HTTPException(404)
    # Never pass replacement values through request validation errors or audit arguments.
    try:
        body = await request.json()
        if not isinstance(body, dict) or body.keys() - {"revision", "changes", "catalog_revision", "key_revision"}:
            raise ValueError
        if "changes" in body or "revision" in body:
            changes = body["changes"]
            if not isinstance(body["revision"], str) or not isinstance(changes, dict) or changes.keys() - {
                    "name", "purpose", "username", "value", "folder"} or not all(isinstance(x, str) for x in changes.values()):
                raise ValueError
        if not all(isinstance(body.get(k, ""), str) for k in ("catalog_revision", "key_revision")):
            raise ValueError
    except (ValueError, KeyError):
        raise HTTPException(400, "Invalid secret edit") from None
    if "changes" in body:
        mcp_server.check_purpose(changes.get("purpose", ""), secret_patterns, changes.get("value"))
        try:
            mcp_server.check_purpose(changes.get("name", ""), secret_patterns, changes.get("value"))
        except bitwarden.Refused:
            raise HTTPException(400, "The name looks like a credential. Choose a descriptive name.") from None
    try:
        result = await asyncio.to_thread(access.edit, str(sid), **body)
    except bitwarden.EditConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except OSError:
        raise HTTPException(500, "Could not save secret settings. Check storage and reload.") from None
    if "changes" in body:
        mcp_server.audit_write(AUDIT, {"time": datetime.now(timezone.utc).isoformat(), "key": OWNER,
                                      "tool": "secret_edit", "args": {"sid": str(sid), "fields": sorted(changes)}, "ms": 0})
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/bitwarden/change/{pid}/{action}")
async def secret_change(pid: UUID, action: str, request: Request):
    if not (access := secrets_access):
        raise HTTPException(404)
    edits = {}
    if action == "approve":
        try:
            edits = await request.json()
            if not isinstance(edits, dict) or not all(isinstance(v, str) for v in edits.values()):
                raise ValueError
        except ValueError:
            raise HTTPException(400, "Invalid changes") from None
        for field in ("name", "purpose"):
            mcp_server.check_purpose(edits.get(field, ""), secret_patterns, edits.get("value"))
    result = await asyncio.to_thread(access.review_change, str(pid), action, edits)
    if action != "review":
        mcp_server.audit_write(AUDIT, {"time": datetime.now(timezone.utc).isoformat(), "key": OWNER,
                                      "tool": "secret_change", "args": {**result, "action": action}, "ms": 0})
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


class SecretPurpose(BaseModel):
    sid: UUID
    purpose: str


@app.post("/api/bitwarden/purpose")
def secret_purpose(body: SecretPurpose):
    if not (access := secrets_access):
        raise HTTPException(404)
    mcp_server.check_purpose(body.purpose, secret_patterns)
    access.set_purpose(str(body.sid), body.purpose)
    mcp_server.audit_write(AUDIT, {"time": datetime.now(timezone.utc).isoformat(), "key": OWNER,
                                  "tool": "secret_purpose", "args": {"sid": str(body.sid)}, "ms": 0})
    return {"ok": True}


class SecretUsername(BaseModel):
    sid: UUID
    username: str | None = None  # None only reads it


@app.post("/api/bitwarden/username")
def secret_username(body: SecretUsername):
    if not secrets_access:
        raise HTTPException(404)
    username = secrets_access.username(str(body.sid), body.username)
    if body.username is not None:
        mcp_server.audit_write(AUDIT, {"time": datetime.now(timezone.utc).isoformat(), "key": OWNER,
                                      "tool": "secret_username", "args": {"sid": str(body.sid)}, "ms": 0})
    return {"username": username}


class SecretDelete(BaseModel):
    ids: list[UUID] = Field(min_length=1)


@app.post("/api/bitwarden/delete")
def secret_delete(body: SecretDelete):
    if not secrets_access:
        raise HTTPException(404)
    gone = secrets_access.delete([str(i) for i in body.ids])
    mcp_server.audit_write(AUDIT, {"time": datetime.now(timezone.utc).isoformat(), "key": OWNER,
                                  "tool": "secret_delete", "args": {"ids": gone}, "ms": 0})
    return {"deleted": gone}


@app.post("/api/bitwarden/access")
def secret_access(body: SecretGrant):
    if not secrets_access:
        raise HTTPException(404)
    sid = body.sid if body.sid in ("create", "all") or body.sid.startswith("folder:") else str(UUID(body.sid))
    if not 0 <= body.minutes <= 525600:
        raise HTTPException(400, "Choose a duration of up to one year or permanent access")
    try:
        secrets_access.set_access(sid, body.kid, body.mode, body.minutes, body.folder, body.folder_mode, body.asked,
                                  body.keep_expiry.model_dump() if body.keep_expiry else None)
    except PermissionError:
        raise HTTPException(400, "Refresh the API key list") from None
    args = body.model_dump(exclude={"folder", "folder_mode", "asked"}, exclude_none=True)
    if body.keep_expiry:
        args.pop("minutes", None)  # the default duration wasn't applied
    mcp_server.audit_write(AUDIT, {"time": datetime.now(timezone.utc).isoformat(), "key": OWNER,
                                  "tool": "secret_access", "args": args, "ms": 0})
    return {"ok": True}


class KeyIn(BaseModel):
    name: str
    readonly: bool = False


@app.get("/api/keys")
def list_keys():
    """Keys plus what each agent wrote to the mcp vault in the last 7 days (from git, plus not yet committed)."""
    from collections import Counter
    approved = lambda a: a.removesuffix(" (approved by owner)")  # a review-mode key's approved proposal is its write
    writes = Counter(approved(a) for c in shared._log("--since=7 days ago") for acts in c["actors"].values() for a in acts)
    with shared.lock:  # writers add to these sets from other threads
        writes.update(approved(a) for actors in shared.authors.values() for a in actors)
    reads, searches, errors = audit_counts()
    out = [k | {"writes_7d": writes.get(k["name"], 0), "reads_7d": reads[k["name"]], "searches_7d": searches[k["name"]],
                "errors_7d": errors[k["name"]]} for k in keys.list()]
    if MCP_TOKEN:  # the legacy shared token, only when one is set
        out.append({"id": "", "name": "MCP_TOKEN", "writes_7d": sum(n for a, n in writes.items()
                    if not a.startswith(("owner", "hjernefnutt")) and a not in {k["name"] for k in keys.keys}),
                    "reads_7d": reads["mcp-token"], "searches_7d": searches["mcp-token"], "errors_7d": errors["mcp-token"]})
    return out


def audit_records(days: int):
    """MCP audit log lines from the last `days` days, oldest first (the rotated .1 file, then the current one)."""
    return mcp_server.audit_records(AUDIT, days)


def audit_counts() -> tuple:
    """Reads, searches and failed calls per key name in the last 7 days, from the MCP audit log and its rotated .1 file."""
    from collections import Counter
    reads, searches, errors = Counter(), Counter(), Counter()
    for r in audit_records(7):
        if r.get("error"):
            errors[r.get("key")] += 1
        c = reads if r.get("tool") in ("read_note", "read_notes") else \
            searches if r.get("tool") in ("search", "grep_notes", "list_notes") else None
        if c is not None:
            c[r.get("key")] += 1
    return reads, searches, errors


class Live:
    """The newest MCP audit records for the live page, each with an id "<boot>.<n>". The audit writer adds to it (from
    whichever thread wrote the record); streams wake through their own event loop."""
    def __init__(self, size: int = 500):
        from collections import deque
        self.boot, self.n, self.recs, self.waiters = format(int(time.time()), "x"), 0, deque(maxlen=size), set()
        self.lock, self.loaded, self.closing, self.hooked = threading.Lock(), False, False, False

    def hook_shutdown(self):
        """End open streams the moment the server is told to stop. uvicorn waits for running responses before its
        shutdown (and our final git push), and Docker kills it after 10 s: chain onto its SIGTERM/SIGINT handlers.
        Called from a request, when uvicorn's handlers are in place; signals can only be set on the main thread."""
        if self.hooked or threading.current_thread() is not threading.main_thread():
            return
        self.hooked = True
        main_loop = asyncio.get_running_loop()
        import signal
        for sig in (signal.SIGTERM, signal.SIGINT):
            prev = signal.getsignal(sig)

            def handler(signum, frame, prev=prev):
                self.closing = True
                for v in vaults.values():
                    main_loop.call_soon_threadsafe(v.stopping.set)
                for loop, ev in list(self.waiters):
                    loop.call_soon_threadsafe(ev.set)
                if callable(prev):
                    prev(signum, frame)
            signal.signal(sig, handler)

    def load(self):  # once: the tail of the audit log, so the page opens with history
        with self.lock:
            if self.loaded:
                return
            self.loaded = True
            from collections import deque
            for r in deque(audit_records(7), maxlen=self.recs.maxlen):
                self.n += 1
                self.recs.append((f"{self.boot}.{self.n}", r))

    def add(self, rec: dict):
        with self.lock:
            self.n += 1
            self.recs.append((f"{self.boot}.{self.n}", rec))
            waiters = list(self.waiters)
        for loop, ev in waiters:
            loop.call_soon_threadsafe(ev.set)

    def after(self, last: str, initial: int = 150) -> tuple[bool, list]:
        """(reset, records after `last`). A different boot or an id that fell out of the buffer resets the page."""
        self.load()
        with self.lock:
            recs = list(self.recs)
        boot, _, n = last.partition(".")
        if boot == self.boot and n.isdigit() and (not recs or int(n) >= int(recs[0][0].split(".")[1]) - 1):
            return False, [x for x in recs if int(x[0].split(".")[1]) > int(n)]
        return bool(last), recs[-initial:]


live = Live()
mcp_server.audit_listeners.append(lambda rec: live.add(rec) if live.loaded else None)


@app.get("/api/live")
async def live_stream(request: Request, last: str = ""):
    """Server-sent events: every MCP call as it happens. Each stream ends after ~25 s (so a shutdown never waits long)
    and the browser reconnects with Last-Event-ID, picking up where it left off."""
    last = request.headers.get("last-event-id") or last
    loop, ev = asyncio.get_running_loop(), asyncio.Event()

    def frame(i, r):
        return f"id: {i}\ndata: {json.dumps(r, ensure_ascii=False)}\n\n"

    async def run():
        nonlocal last
        waiter = (loop, ev)
        live.waiters.add(waiter)
        try:
            reset, recs = await asyncio.to_thread(live.after, last)
            yield "retry: 1000\n" + ("event: reset\ndata: {}\n\n" if reset else "") + "".join(frame(i, r) for i, r in recs) + ": hi\n\n"
            if recs:
                last = recs[-1][0]
            elif not last or reset:
                last = f"{live.boot}.{live.n}"
            end = time.monotonic() + 25
            while time.monotonic() < end and not live.closing and not await request.is_disconnected():
                ev.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(ev.wait(), timeout=min(5, max(0.1, end - time.monotonic())))
                _, recs = live.after(last)
                if recs:
                    last = recs[-1][0]
                    yield "".join(frame(i, r) for i, r in recs)
        finally:
            live.waiters.discard(waiter)

    return StreamingResponse(run(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/api/live/diff")
def live_diff(commit: str, path: str):
    """The change one agent write made to a note, for the live feed (the audit record names its commit)."""
    return {"diff": shared.diff(commit, path)}


SEARCH_TOOLS = {"search", "grep_notes", "list_notes", "related_notes"}
WRITE_TOOLS = {"write_note", "edit_note", "append_note", "update_properties", "move_note", "roll_over_log"}
READ_TOOLS = {"read_note", "read_notes", "get_backlinks", "get_diff", "list_changes", "list_recent", "list_tags", "brain_health"}


def kind(tool: str) -> str:
    return "search" if tool in SEARCH_TOOLS else "write" if tool in WRITE_TOOLS else "read" if tool in READ_TOOLS else "other"


@app.get("/api/activity")
def activity(days: int = 14):
    """Agent activity from the MCP audit log: per day, key, tool, and what was searched, read and written.
    The owner's own use of the web UI isn't in the audit log, so it isn't counted."""
    from collections import Counter, defaultdict
    days = max(1, min(days, 90))
    today = datetime.now().astimezone().date()
    per_day = {(today - timedelta(days=i)).isoformat(): Counter() for i in range(days - 1, -1, -1)}
    keys_, tools = defaultdict(Counter), defaultdict(lambda: {"calls": 0, "errors": 0, "ms": []})
    last_seen, queries, empty, read_paths, write_paths, errors = {}, Counter(), Counter(), Counter(), Counter(), []
    totals = {"today": Counter(), "week": Counter(), "all": Counter()}
    week_start, first = (today - timedelta(days=6)).isoformat(), None
    for r in audit_records(days):
        try:
            day = datetime.fromisoformat(r["time"]).astimezone().date().isoformat()
        except (KeyError, TypeError, ValueError):
            continue
        first = first or r["time"]
        tool, key, err = str(r.get("tool", "")), str(r.get("key") or "?"), bool(r.get("error"))
        k = kind(tool)
        for bucket, on in ((per_day.get(day), day in per_day), (totals["today"], day == today.isoformat()),
                           (totals["week"], day >= week_start), (totals["all"], True)):
            if on:
                bucket[k] += 1
                bucket["errors"] += err
        keys_[key][k] += 1
        keys_[key]["errors"] += err
        last_seen[key] = max(last_seen.get(key, ""), r["time"])
        if err:
            errors.append({"time": r["time"], "key": key, "tool": tool, "error": str(r["error"]), "message": str(r.get("message") or ""),
                           "target": str((r.get("args") or {}).get("path") or (r.get("args") or {}).get("query") or "")})
        t = tools[tool]
        t["calls"] += 1
        t["errors"] += err
        if tool not in ("wait_for_change", "request_secret", "request_create_secret") and isinstance(r.get("ms"), (int, float)):  # a long poll would swamp the timings
            t["ms"].append(r["ms"])
        args = r.get("args") or {}
        q = args.get("query")
        if tool in ("search", "grep_notes") and q and not err:
            queries[q] += 1
            empty[q] += r.get("results") == 0
        read_paths.update(mcp_server.read_paths(r))
        if tool in WRITE_TOOLS and args.get("path") and not err:
            write_paths[args["path"]] += 1

    def pct(ms, p):
        return sorted(ms)[min(len(ms) - 1, int(len(ms) * p))] if ms else None

    all_ms = [m for t in tools.values() for m in t["ms"]]
    top = lambda c, n=10: [{"name": k, "count": v} for k, v in c.most_common(n)]
    return {
        "days": days, "since": first,
        "totals": {k: dict(v) for k, v in totals.items()},
        "ms": {"p50": pct(all_ms, .5), "p95": pct(all_ms, .95)},
        "per_day": [{"day": d} | dict(c) for d, c in per_day.items()],
        "keys": sorted(({"name": k, "last": last_seen[k]} | dict(c) for k, c in keys_.items()), key=lambda x: x["last"], reverse=True),
        "tools": sorted(({"name": k, "calls": t["calls"], "errors": t["errors"], "p50": pct(t["ms"], .5), "p95": pct(t["ms"], .95)}
                         for k, t in tools.items()), key=lambda x: -x["calls"]),
        "searches": top(queries), "no_results": [{"name": q, "count": n} for q, n in empty.most_common(10) if n],
        "no_results_total": sum(empty.values()), "reads": top(read_paths), "writes": top(write_paths),
        "errors": errors[::-1][:30],  # newest first
        "proposals": len(chat.list_proposals(private, shared)),
        "git": {s: {"error": v.git_error, "conflict": v.git_conflict, "last_commit": (v._log("-n1") or [{}])[0].get("date"),
                    "pushed": None if v.synced_at == float("-inf") else
                    datetime.fromtimestamp(time.time() - (time.monotonic() - v.synced_at)).astimezone().isoformat(timespec="seconds")}
                for s, v in vaults.items()},
    }


@app.post("/api/keys")
def create_key(body: KeyIn):
    try:
        return keys.create(body.name, body.readonly)
    except ValueError as e:
        raise HTTPException(400, str(e))


class KeyPatch(BaseModel):
    readonly: bool | None = None
    review: bool | None = None
    name: str | None = None


@app.patch("/api/keys/{kid}")
def patch_key(kid: str, body: KeyPatch):
    try:
        if body.name is not None:
            keys.rename(kid, body.name)
        if body.readonly is not None or body.review is not None:
            keys.set_access(kid, body.readonly, body.review)
    except FileNotFoundError:
        raise HTTPException(404, "no such key")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/keys/{kid}/regenerate")
def regenerate_key(kid: str):
    try:
        return keys.regenerate(kid)
    except FileNotFoundError:
        raise HTTPException(404, "no such key")


@app.delete("/api/keys/{kid}")
def revoke_key(kid: str):
    keys.revoke(kid)
    return {"ok": True}


def vault(side: str) -> Vault:
    if side not in vaults:
        raise HTTPException(404, "unknown vault")
    return vaults[side]


@app.exception_handler(PathError)
async def _bad_path(_, e):
    return JSONResponse({"error": str(e)}, 400)


@app.exception_handler(ConflictError)
async def _conflict(_, e):
    return JSONResponse({"error": str(e), "current_revision": e.current}, 409)


@app.exception_handler(ValueError)
async def _bad_value(_, e):
    return JSONResponse({"error": str(e)}, 400)


@app.exception_handler(FileNotFoundError)
async def _missing(_, e):
    return JSONResponse({"error": f"not found: {e}"}, 404)


# Web UI preferences (pins, folder colors, open folders, settings…): one JSON object of string values, outside both vaults and
# git (it names private paths). The page gets them embedded so it renders without waiting; changes come back as PATCH.
PREFS, prefs_lock = files / "prefs.json", threading.Lock()


def _prefs() -> dict:
    try:
        p = json.loads(PREFS.read_text()) if PREFS.exists() else {}
    except ValueError:  # a damaged file must not take the page down; the next change rewrites it
        log.warning("%s is not valid JSON; using defaults", PREFS)
        return {}
    return p if isinstance(p, dict) else {}


@app.get("/api/changelog")
def changelog():
    """What changed in each release (CHANGELOG.md, shipped in the image)."""
    return {"version": VERSION, "markdown": release_notes()}


def guide_review() -> bool:
    """Settings > "Agents' changes to the guide need my approval" (on unless turned off): the guide is what every agent
    is told to follow, so one misled agent could otherwise instruct all the others."""
    try:
        return json.loads(_prefs().get("settings") or "{}").get("guideReview") is not False
    except (ValueError, TypeError, AttributeError):
        return True


def task_reminder() -> bool:
    """Settings > "Remind agents of their tasks" (on unless turned off): once a day, an agent's first MCP call says how
    many of its tasks are overdue or due today."""
    try:
        return json.loads(_prefs().get("settings") or "{}").get("agentReminders") is not False
    except (ValueError, TypeError, AttributeError):
        return True


DIGEST_MODES = ("auto", "manual", "off")  # written automatically / only with the button / not at all
DIGEST_DEFAULT = env.get("DIGEST", "").strip().lower() if env.get("DIGEST", "").strip().lower() in DIGEST_MODES else "auto"


def digest_mode() -> str:
    """The weekly digest setting: the owner's choice in Settings, else DIGEST from the environment, else auto."""
    try:
        m = json.loads(_prefs().get("settings") or "{}").get("digest")
    except (ValueError, TypeError, AttributeError):
        m = None
    return m if m in DIGEST_MODES else DIGEST_DEFAULT


def remind_hour() -> int | None:
    """The morning summary's hour: the owner's choice in Settings ("off" or 0-23), else REMIND_HOUR, else 8."""
    try:
        h = json.loads(_prefs().get("settings") or "{}").get("remind")
    except (ValueError, TypeError, AttributeError):
        h = None
    if h == "off":
        return None
    return int(h) if str(h).isdigit() and 0 <= int(h) <= 23 else REMIND_DEFAULT


def notify_writes() -> int | None:
    """Settings > "Notify on agent writes": the interval in minutes; None (off, the default) otherwise."""
    try:
        m = str(json.loads(_prefs().get("settings") or "{}").get("notifyWrites"))
    except (ValueError, TypeError, AttributeError):
        return None
    return min(int(m), 1440) if m.isdecimal() and int(m) else None


def popup_minutes() -> int:
    """Settings > "Popups allow a secret for": how long the Allow button in a popup gives access; an hour unless changed."""
    try:
        m = str(json.loads(_prefs().get("settings") or "{}").get("popupMinutes"))
    except (ValueError, TypeError, AttributeError):
        return 60
    return int(m) if m in map(str, push.ALLOW) else 60


@app.get("/")
def index():
    html = (Path(__file__).parent / "static" / "index.html").read_text()
    data = json.dumps(_prefs(), ensure_ascii=False).replace("<", "\\u003c")  # can't close the <script> it sits in
    html = html.replace('<script id="prefs" type="application/json">{}</script>', f'<script id="prefs" type="application/json">{data}</script>', 1)
    layout = json.dumps({**LAYOUT, "bitwarden": bw_sdk, "digest_default": DIGEST_DEFAULT, "version": VERSION, "journal_template": JOURNAL_TEMPLATE,
                         "remind_default": "off" if REMIND_DEFAULT is None else str(REMIND_DEFAULT), "notify": bool(shared.notify)}).replace("<", "\\u003c")
    html = html.replace('<script id="layout" type="application/json">{}</script>', f'<script id="layout" type="application/json">{layout}</script>', 1)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@app.patch("/api/prefs")
def patch_prefs(body: dict[str, str | None]):
    """Merge changed keys (null deletes one), so two open tabs don't overwrite each other's other settings."""
    if any(len(k) > 200 or (v is not None and len(v) > 100_000) for k, v in body.items()):
        raise HTTPException(400, "preference too large")
    with prefs_lock:
        p = {k: v for k, v in {**_prefs(), **body}.items() if v is not None}
        out = json.dumps(p, ensure_ascii=False)
        if len(out) > 1_000_000:
            raise HTTPException(400, "preferences too large")
        _write_private(PREFS, p)  # 0600 before anything is written: it names private notes
    return {"ok": True}


def _clamp(x, lo, hi):
    return lo if x != x else max(lo, min(x, hi))  # x != x: NaN


@app.get("/api/search")
def search(q: str, side: str = "both", semantic: float = 0.5, limit: int = 20, folder: str = ""):
    vs = list(vaults.values()) if side == "both" else [vault(side)]
    if folder and (len(vs) != 1 or len(folder) > 500 or "\n" in folder):
        raise HTTPException(400, "folder search needs one side (mcp or private) and a folder path")
    # a folder search is for finding notes, so one hit per note; the global search shows every matching section
    return search_all(vs, q, _clamp(limit, 1, 100), _clamp(semantic, 0.0, 1.0), per_note=bool(folder), folder=folder)


@app.get("/api/note/{side}/{path:path}")
def get_note(side: str, path: str):
    v = vault(side)
    content = v.read(path)
    doc = path.startswith("files/") or v.is_pdf(path)  # read-only text of a document or PDF attachment
    p = v.files_dir / Path(path).name if path.startswith("files/") else v.root / path if doc else v.safe_path(path)
    mtime = int(p.stat().st_mtime) if p.exists() else None
    last = None
    if not doc:
        if pending := v.pending_authors(path):  # changed since the last commit: git doesn't know the author yet
            last = {"actor": ", ".join(pending), "date": datetime.fromtimestamp(mtime or time.time()).astimezone().isoformat()}
        elif h := v.history(path, limit=1):
            last = {"actor": h[0]["actor"], "date": h[0]["date"]}
    return {"side": side, "path": path, "content": content, "revision": Vault.revision(content), "mtime": mtime, "last": last}


@app.get("/api/tags")
def tags():
    from collections import Counter
    c = Counter()
    for v in vaults.values():
        for t in v.tags():
            c[t["tag"]] += t["count"]
    return [{"tag": k, "count": n} for k, n in c.most_common()]


class NoteIn(BaseModel):
    content: str
    base_revision: str | None = None  # "" = must not exist yet


class PostIn(BaseModel):
    text: str


@app.post("/api/channel/{path:path}")
def post_channel(path: str, body: PostIn):
    return {"revision": shared.post(path, body.text, OWNER)}


CHANNEL_MSG = re.compile(r"^\*\*.+?\*\* · \d{4}-\d\d-\d\dT", re.M)  # same header the UI parses


@app.get("/api/channels")
def channels():
    """Message count per channel, for the sidebar's unread badges."""
    return {CHANNELS + p.name: len(CHANNEL_MSG.findall(p.read_text(encoding="utf-8", errors="replace")))
            for p in sorted((shared.root / CHANNELS).glob("*.md")) if shared.inside(p)}


@app.get("/api/wait/{side}/{path:path}")
async def wait(side: str, path: str, revision: str, request: Request, timeout: float = 25):
    # used by open notes and channels in the UI; stops early when the browser goes away (e.g. switched note)
    return await vault(side).wait_for_change(path, revision, min(timeout, 30), gone=request.is_disconnected)


@app.delete("/api/folder/{side}/{path:path}")
def delete_folder(side: str, path: str):
    return {"deleted": vault(side).delete_folder(path, OWNER)}


@app.delete("/api/note/{side}/{path:path}")
def delete_note(side: str, path: str):
    vault(side).delete(path, OWNER)  # owner only; the commit keeps it recoverable from git history
    return {"ok": True}


@app.put("/api/note/{side}/{path:path}")
def put_note(side: str, path: str, body: NoteIn):
    vault(side).write(path, body.content, OWNER, body.base_revision)
    return {"ok": True, "revision": Vault.revision(body.content)}


@app.get("/api/templates/{side}")
def list_templates(side: str):
    """The notes in the vault's templates folder (path and title), for the New note dialog and the share target.
    Empty when the vault has no templates folder."""
    return vault(side).templates()


class TemplateIn(BaseModel):
    path: str  # inside the vault's templates folder; validated server-side
    title: str = ""


@app.post("/api/template/{side}")
def render_template(side: str, body: TemplateIn):
    """A template's text with {{date}}, {{time}} and {{title}} filled in — the one place placeholders are filled."""
    v = vault(side)
    return {"content": fill_template(v.read(v.template(body.path)), body.title)}


class MoveIn(BaseModel):
    side: str
    path: str
    new_side: str
    new_path: str
    folder: bool = False


@app.post("/api/move")
def move(body: MoveIn):
    src, dst = vault(body.side), vault(body.new_side)
    if body.folder:
        if src is not dst:
            raise HTTPException(400, "folders can only be moved within a vault")
        return {"links_updated_in": src.move_folder(body.path, body.new_path, OWNER)}
    if src is dst:
        return {"links_updated_in": src.move(body.path, body.new_path, OWNER)}
    # across vaults (owner only, explicit): copy then remove; links aren't rewritten across vaults
    p = src.safe_path(body.path)  # a note only: src.read() would give a document's extracted text
    with src.lock:
        content = p.read_text()
    dst.write(body.new_path, content, OWNER, base_revision="")
    with src.lock:  # one lock at a time (two moves in opposite directions can't deadlock)
        same = p.exists() and p.read_text() == content
        if same:
            src.delete(body.path, OWNER)
    if not same:
        with dst.lock:  # roll back only our copy; the destination may also have changed
            copy = dst.safe_path(body.new_path)
            if copy.is_file():
                if copy.read_bytes() != content.encode():
                    raise HTTPException(409, "both notes changed during the move; check the destination before retrying")
                # This tentative copy should never be checkpointed into destination history.
                dst._unlink_note(dst.rel(copy), OWNER)
        raise HTTPException(409, "the note changed while it was being moved; try again")
    return {"links_updated_in": []}


@app.get("/api/links")
def links():
    return {side: v.outlinks() for side, v in vaults.items()}


@app.post("/api/digest")
def write_digest():
    """This week so far (rewritten automatically once the week is over, if the digest is automatic)."""
    if digest_mode() == "off":
        raise HTTPException(409, "the weekly digest is turned off in Settings")
    return {"path": digest.write(shared, digest.this_monday())}


@app.get("/api/tasks")
def tasks():
    return [{"side": side, **t} for side, v in vaults.items() for t in v.tasks()]


class DueIn(BaseModel):
    side: str
    path: str
    kind: str  # task | due | review
    date: str
    line: int = 0
    raw: str = ""


@app.post("/api/due/push")
def due_push(body: DueIn, days: int = 7):
    """Push a date a week (or `days`) past today: the Inbox's and Tasks' "Push 1 week"."""
    if body.kind not in ("task", "due", "review"):
        raise HTTPException(400, "kind must be task, due or review")
    try:
        return {"date": reminders.push(vault(body.side), body.model_dump(), OWNER, _clamp(days, 1, 365))}
    except FileNotFoundError:
        raise HTTPException(404, "that note is gone")
    except ValueError as e:
        raise HTTPException(409, str(e))


class DoneIn(DueIn):
    undo: dict | None = None  # what ticking it answered with: put that back


@app.post("/api/due/done")
def due_done(body: DoneIn):
    """Close a note's due: or review: date, or open it again: the checkbox in the Inbox and Tasks."""
    if body.kind not in ("due", "review"):
        raise HTTPException(400, "kind must be due or review")
    try:
        return reminders.done(vault(body.side), body.model_dump(), OWNER, body.undo)
    except FileNotFoundError:
        raise HTTPException(404, "that note is gone")
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.get("/api/due")
def due():
    """Everything open with a date (task `📅`, note `due:` / `review:`), oldest first, and today's date on the server."""
    return {"today": datetime.now().date().isoformat(), "items": reminders.dated(vaults)}


@app.get("/api/backlinks/{side}/{path:path}")
def backlinks(side: str, path: str):
    vault(side).safe_path(path)
    return [b for s, v in vaults.items() for b in v.backlinks(path, same_vault=(s == side))]


@app.get("/api/related/{side}/{path:path}")
def related(side: str, path: str, limit: int = 8):
    return vault(side).related(path, _clamp(limit, 1, 30))


@app.get("/api/history/{side}/{path:path}")
def history(side: str, path: str):
    return vault(side).history(path)


@app.get("/api/diff/{side}/{commit}/{path:path}")
def diff(side: str, commit: str, path: str):
    return {"diff": vault(side).diff(commit, path)}


@app.get("/api/unseen/{side}/{path:path}")
def unseen(side: str, path: str, since: str):
    """Agent changes to one note since the owner last looked (the UI's seen time): drives the highlights."""
    return vault(side).unseen(path, since) or {}


@app.get("/api/version/{side}/{commit}/{path:path}")
def version(side: str, commit: str, path: str):
    content = vault(side).version(commit, path)
    if content is None:
        raise HTTPException(404, "no such version")
    return {"content": content}


@app.post("/api/undo/{side}/{commit}/{path:path}")
def undo(side: str, commit: str, path: str):
    vault(side).undo(commit, path, OWNER)
    return {"ok": True}


@app.post("/api/restore/{side}/{commit}/{path:path}")
def restore(side: str, commit: str, path: str, base_revision: str | None = None):
    vault(side).restore(commit, path, OWNER, base_revision)
    return {"ok": True}


@app.get("/api/changes")
def changes(since: str = "7 days ago", actor: str = ""):
    """What agents (anyone but the owner's web UI) changed in both vaults, newest first. actor: only that agent (part
    of its name, any case), as MCP list_changes."""
    out = [c for v in vaults.values() for c in v.changes(since, actor=actor)]
    return sorted(out, key=lambda c: c["date"], reverse=True)


@app.get("/api/tree")
def tree():
    """All note paths (and uploaded documents as files/<name>) per vault."""
    out = {}
    for side, v in vaults.items():
        paths = [v.rel(p) for p in v.notes()]
        paths += [f["path"] for f in v.list_files()]
        out[side] = sorted(paths, key=str.lower)
    return out


@app.get("/api/recent")
def recent(n: int = 30):
    n = _clamp(n, 1, 200)
    return sorted(shared.recent(n) + private.recent(n), key=lambda r: r["mtime"], reverse=True)[:n]


_webhook_lock = threading.Lock()
_webhook_running = False
_webhook_again = False


def _run_webhook_sync():
    global _webhook_running, _webhook_again
    while True:
        for v in vaults.values():
            try:
                if v.has_remote():
                    v.git_sync()
            except Exception:
                log.exception("%s: webhook git sync failed", v.name)
        with _webhook_lock:
            if not _webhook_again:
                _webhook_running = False
                return
            _webhook_again = False


def trigger_webhook_sync():
    global _webhook_running, _webhook_again
    with _webhook_lock:
        if _webhook_running:
            _webhook_again = True
            return
        _webhook_running = True
    threading.Thread(target=_run_webhook_sync, daemon=True, name="webhook-git-sync").start()


@app.post("/api/webhook/git", status_code=202)
async def git_webhook(request: Request):
    """Trigger git sync on push from Forgejo/Gitea or GitHub when GIT_WEBHOOK_SECRET is set."""
    if not GIT_WEBHOOK_SECRET:
        raise HTTPException(404)
    sigs = [v for h in ("x-forgejo-signature", "x-gitea-signature") if (v := request.headers.get(h)) is not None]
    if (hub := request.headers.get("x-hub-signature-256")) is not None:
        sigs.append(hub.removeprefix("sha256=") if hub.startswith("sha256=") else "")
    if not sigs or not all(sigs):
        raise HTTPException(401, "invalid signature")
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > 1024 * 1024:
            raise HTTPException(413, "payload too large")
        buf.extend(chunk)
    expected = hmac.new(GIT_WEBHOOK_SECRET.encode(), buf, "sha256").hexdigest().encode()
    if not all(hmac.compare_digest(expected, s.lower().encode()) for s in sigs):
        raise HTTPException(401, "invalid signature")
    trigger_webhook_sync()
    return {"ok": True}


MAX_UPLOAD = 100 * 1024 * 1024


@app.post("/api/upload/{side}")
async def upload(side: str, file: UploadFile):
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, f"file is larger than {MAX_UPLOAD // 1024 // 1024} MB")
    path = await asyncio.to_thread(vault(side).add_file, file.filename or "", data)
    return {"path": path}


class ClipIn(BaseModel):
    url: str
    side: str = "private"


@app.post("/api/clip")
async def clip_page(body: ClipIn):
    return {"path": await asyncio.to_thread(clip.clip, body.url, vault(body.side), OWNER)}


@app.get("/api/files")
def list_files():
    return [f for v in vaults.values() for f in v.list_files()]


@app.delete("/api/files/{side}/{name}")
def delete_file(side: str, name: str):
    vault(side).delete_file(name)
    return {"ok": True}


@app.get("/files/{side}/{name}")
def get_file(side: str, name: str):
    p = (vault(side).files_dir / Path(name).name)
    if not p.is_file():
        raise HTTPException(404)
    return FileResponse(p, filename=p.name)


@app.get("/api/status")
def status():
    return ({s: {"git_error": v.git_error, "semantic": v.semantic, "hidden": len(v.hidden())} for s, v in vaults.items()}
            | {"chat": bool(CHAT_BASE_URL), "version": VERSION})  # version: an open page notices an update


@app.get("/api/index")
def index_status():
    return {s: v.index_status() for s, v in vaults.items()}


@app.get("/api/proposals")
def proposals():
    return chat.list_proposals(private, shared)


@app.get("/api/proposals/{pid}")
def proposal(pid: str):
    """For the approval card in the chat: 404 once it was approved or rejected (e.g. in Proposals)."""
    return chat.get_proposal(private, shared, _pid(pid))


def _pid(pid: str) -> str:
    if not re.fullmatch(r"[\w-]{1,40}", pid):
        raise HTTPException(400, "invalid proposal id")
    return pid


@app.post("/api/proposals/{pid}/approve")
def approve(pid: str):
    _pid(pid)
    shared.agent_write(chat.approve, private, shared, pid)
    return {"ok": True}


@app.post("/api/proposals/{pid}/reject")
def reject(pid: str):
    _pid(pid)
    chat.reject(private, pid)
    return {"ok": True}


class NoteRef(BaseModel):
    side: str
    path: str


class ChatMsg(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatScope(BaseModel):
    side: str
    folder: str | None = ""


class ChatIn(BaseModel):
    messages: list[ChatMsg]
    model: str | None = None  # one of /api/chat/models; default CHAT_MODEL
    attach: list[NoteRef] = []  # notes the user @-mentioned for this question
    scope: ChatScope | None = None  # search only that folder (from the folder view)


# ---------- inbox triage, brain health, table views, unlinked mentions ----------
FOLDER_SKIP = folders(INBOX, ARCHIVE, JOURNAL, CHANNELS, TEMPLATES, ATTACHMENTS)


@app.get("/api/inbox")
def inbox():
    """Notes waiting in inbox/ (both vaults), each with the folders its most similar notes live in."""
    out = []
    for side, v in vaults.items():
        for p in v.notes():
            rel = v.rel(p)
            if not rel.startswith(INBOX):
                continue
            text = p.read_text(errors="replace")
            body = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S).strip()
            folders = {}
            for r in v.related(rel, 8):
                d = r["path"].rsplit("/", 1)[0] + "/" if "/" in r["path"] else ""
                if d and not d.startswith(FOLDER_SKIP):
                    folders[d] = folders.get(d, 0) + 1
            out.append({"side": side, "path": rel, "mtime": int(p.stat().st_mtime), "preview": body[:240],
                        "suggest": sorted(folders, key=lambda d: -folders[d])[:3]})
    return sorted(out, key=lambda x: -x["mtime"])


def _folders(v: Vault) -> list[str]:
    return sorted({r.rsplit("/", 1)[0] + "/" for r in (v.rel(p) for p in v.notes()) if "/" in r and not r.startswith(FOLDER_SKIP)})


@app.post("/api/inbox/suggest")
async def inbox_suggest(body: NoteRef):
    """The local model's folder, name, tags and links for an inbox note, cut down to things that exist."""
    if not CHAT_BASE_URL:
        raise HTTPException(503, "CHAT_BASE_URL not configured")
    v = vault(body.side)
    text = v.read(body.path)
    folders = await asyncio.to_thread(_folders, v)
    related = [Path(r["path"]).stem for r in await asyncio.to_thread(v.related, body.path, 8)]
    tags = [t["tag"] for t in (await asyncio.to_thread(v.tags))[:60]]
    try:
        d = await chat.suggest(body.path, text, folders, related, tags, CHAT_BASE_URL, CHAT_MODEL)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"chat model unavailable: {e or type(e).__name__}")
    lst = lambda k: [str(x) for x in d.get(k) or [] if isinstance(x, (str, int))] if isinstance(d.get(k), list) else []
    folder = str(d.get("folder") or "").strip().strip("/") + "/"
    name = re.sub(r"[^\w-]+", "-", str(d.get("name") or "").lower()).strip("-")[:60]
    return {"folder": folder if folder in folders else None,
            "name": name or Path(body.path).stem,
            "tags": list(dict.fromkeys(t.lower().lstrip("#") for t in lst("tags") if re.fullmatch(r"#?[\w/-]{1,30}", t)))[:4],
            "links": [x for x in dict.fromkeys(lst("links")) if x in related][:4]}


class ApplyIn(NoteRef):
    folder: str
    name: str
    tags: list[str] = []
    links: list[str] = []


@app.post("/api/inbox/apply")
def inbox_apply(body: ApplyIn):
    """Accept a suggestion: add tags and a Related line, then move the note (links to it are rewritten)."""
    v = vault(body.side)
    name = re.sub(r"[^\w-]+", "-", body.name.lower()).strip("-")[:60] or Path(body.path).stem
    if not body.folder.strip("/"):
        raise HTTPException(400, "pick a folder")
    new = v.canon(body.folder.strip("/") + "/" + name + ".md")
    tags = [t.lstrip("#").lower() for t in body.tags]
    if any(not re.fullmatch(r"[\w/-]{1,30}", t) for t in tags):
        raise HTTPException(400, "invalid tag")
    # links only to notes of this vault (as suggest offers them): an mcp note must not name a private one
    names = {link_key(v.rel(p)) for p in v.notes()}
    if any(link_key(x) not in names or not WIKILINK.fullmatch(f"[[{x}]]") for x in body.links):
        raise HTTPException(400, "links must name notes in this vault")
    with v.lock:  # all or nothing: nobody can create `new` between the check and the move
        if v.safe_path(new) != v.safe_path(body.path) and v.safe_path(new).exists():
            raise HTTPException(409, f"{new} already exists")
        text = v.read(body.path)
        fm = vault_frontmatter(text)[0]
        have = fm.get("tags") or []
        have = [str(t) for t in (have if isinstance(have, list) else [have])]
        if tags := [t for t in dict.fromkeys(tags) if t not in have]:
            v.update_properties(body.path, {"tags": have + tags}, [], OWNER)
        known = {link_key(t) for t in WIKILINK.findall(v.read(body.path))}
        if links := [x for x in dict.fromkeys(body.links) if link_key(x) not in known]:
            v.append(body.path, "\nRelated: " + ", ".join(f"[[{x}]]" for x in links), OWNER)
        v.move(body.path, new, OWNER)
    return {"path": new}


def _known_links(texts: dict[str, dict[str, str]] | None = None) -> set[str]:
    paths = ((p for notes in texts.values() for p in notes) if texts is not None else
             (v.rel(p) for v in vaults.values() for p in v.notes()))
    return {key for p in paths for key in (link_key(p), p.lower().removesuffix(".md"))}


COMBINED = files / "health-scan.json"  # the last "could be combined" scan, kept across restarts (it quotes note lines: 0600)


def _load_scan() -> dict:
    empty = {"scanned": None, "pairs": [], "conflicts": [], "archive": [],
             "checked": 0, "failed": 0, "total": 0, "incomplete": False, "skipped_pairs": []}
    try:
        return empty | json.loads(COMBINED.read_text())
    except (OSError, ValueError, TypeError):
        return empty


combined: dict = _load_scan()  # rows whose notes or quoted lines are gone are dropped when shown (alive, holds)
ASIDE = files / "health-aside.json"  # pairs and conflicts the owner set aside: later scans leave them out (it names notes: 0600)
aside_lock = threading.Lock()


def _stored_aside() -> set[str]:
    try:
        entries = json.loads(ASIDE.read_text())
    except (OSError, ValueError):
        return set()
    if not isinstance(entries, list):
        return set()
    # Old entries are permanent. Age-based checks get a dated reminder instead.
    today = date.today().isoformat()
    return {k for k in entries if isinstance(k, str) and (not k.startswith("until\n") or k.split("\n", 2)[1] > today)}


def _aside(side=None) -> set[str]:
    keys = {k.split("\n", 2)[-1] if k.startswith("until\n") else k for k in _stored_aside()}
    return keys if side is None else {k for k in keys if k.split("\n", 2)[1:2] == [side]}


def _set_aside(key: str, days=0):
    if days:
        key = f"until\n{date.today() + timedelta(days=days)}\n{key}"
    with aside_lock:
        _write_private(ASIDE, sorted(_stored_aside() | {key}))


def _pair_key(x: dict) -> str:
    return health_pair_key(x["side"], x["path"], x["other"])


def _conflict_key(x: dict) -> str:  # "disagree": the two notes and their two lines, so a changed line can be flagged again
    return "conflict\n" + x["side"] + "\n" + "\n".join(sorted((f'{x["path"]}\n{_norm(x["says"])}', f'{x["other"]}\n{_norm(x["other_says"])}')))


def _norm(s: str) -> str:  # for "is this quote in the note": case, spacing, Markdown marks and curly quotes don't count
    s = s.translate(str.maketrans("‘’“”", "''\"\"", "*_`>#[]"))
    return " ".join(s.split()).casefold()


def _quoted(q: str, text: str) -> bool:
    return len(q := _norm(q)) >= 6 and q in _norm(text)


def _conflict(side: str, a: str, ta: str, b: str, tb: str, c) -> dict | None:
    """The model's "A and B disagree", kept only if both quotes really are in the notes: a made-up conflict is dropped."""
    if not isinstance(c, dict):
        return None
    qa, qb = (str(c.get(k) or "").strip().strip("\"'“”‘’…. ")[:300] for k in ("a", "b"))
    if not (_quoted(qa, ta) and _quoted(qb, tb)):
        qa, qb = qb, qa  # the model may hand them back the other way round
    if not (_quoted(qa, ta) and _quoted(qb, tb)) or _norm(qa) == _norm(qb):
        return None
    return {"side": side, "path": a, "says": qa, "other": b, "other_says": qb}


def _conflicts(side: str | None = None, *, texts: dict[str, dict[str, str]] | None = None) -> list[dict]:
    """The last scan's conflicts that still hold: both notes there and both quotes still in them (fixing one clears it)."""
    def holds(x):
        if texts is not None:
            notes = texts[x["side"]]
            return _quoted(x["says"], notes.get(x["path"], "")) and _quoted(x["other_says"], notes.get(x["other"], ""))
        try:
            v = vault(x["side"])
            return _quoted(x["says"], v.read(x["path"])) and _quoted(x["other_says"], v.read(x["other"]))
        except (FileNotFoundError, ValueError):
            return False
    aside = _aside()
    return [x for x in combined["conflicts"] if side in (None, x["side"]) and _conflict_key(x) not in aside and holds(x)]


@app.get("/api/health")
def health():
    texts = {side: v.health_texts() for side, v in vaults.items()}
    known = _known_links(texts)
    aside = _aside()
    raw = {side: v.health(known, texts=texts[side]) for side, v in vaults.items()}
    out = {side: v.visible_health(raw[side], aside) for side, v in vaults.items()}
    out["mcp"]["read_not_updated"] = mcp_server.read_not_updated(shared, AUDIT, aside=aside, texts=texts["mcp"])
    live = [x for x in combined["pairs"] if _pair_key(x) not in aside
            and x["path"] in texts[x["side"]] and x["other"] in texts[x["side"]]]
    # Earlier scans could recommend archiving a private note just because nothing linked to it.
    stale_private = {x["path"] for x in raw["private"]["stale"]}
    worth = [x for x in combined["archive"] if (x["side"] != "private" or x["path"] in stale_private)
             and _note_key(x["side"], x["path"], "archivable") not in aside
             and x["path"] in texts[x["side"]] and "reviewed" not in vault_frontmatter(texts[x["side"]][x["path"]])[0]]
    summary = {k: combined[k] for k in ("scanned", "checked", "failed", "total", "incomplete", "skipped_pairs") if k in combined}
    return out | {"combine": {**summary, "pairs": live, "conflicts": _conflicts(texts=texts), "archive": worth}}


scan_lock = threading.Lock()


async def _single_scan():
    # Hold through the response stream, including cleanup on browser disconnect.
    if not scan_lock.acquire(blocking=False):
        raise HTTPException(409, "A scan is already running. Refresh Brain health when it finishes.")
    try:
        yield
    finally:
        scan_lock.release()


@app.post("/api/health/combine-scan", dependencies=[Depends(_single_scan)])
async def combine_scan():
    """Ask the chat model about every pair of similar notes in the same folder (could they be one note, do they disagree
    on a fact?), then about each orphan or long-untouched note (still worth keeping?). Streams NDJSON: progress, pairs,
    conflicts and notes to archive."""
    if not CHAT_BASE_URL:
        raise HTTPException(503, "CHAT_BASE_URL not configured")

    def collect():
        todo, skipped_pairs = [], []
        known = _known_links()
        lone = []  # orphans and notes untouched for months, minus those already flagged by a rule or marked reviewed
        aside = _aside()
        for side, v in vaults.items():
            try:
                pairs = v.combine_candidates()
            except (MeilisearchError, OSError, ValueError):
                skipped_pairs.append(side)
            else:
                if not pairs and (not v.semantic or v.embed_error):
                    skipped_pairs.append(side)
                todo.extend((side, a, b) for a, b in pairs)
            texts = v.health_texts()
            h = v.health(known, texts=texts)
            done = {x["path"] for x in h["archivable"]}
            for p in dict.fromkeys(h["orphans"] + [x["path"] for x in h["stale"]]):
                if p not in done and _note_key(side, p, "archivable") not in aside and "reviewed" not in vault_frontmatter(texts[p])[0]:
                    lone.append((side, p))
        return todo, skipped_pairs, lone

    async def run():
        try:
            todo, skipped_pairs, lone = await asyncio.to_thread(collect)
        except (OSError, ValueError):
            yield json.dumps({"error": "Could not read the notes for this scan. The previous report is unchanged."}) + "\n"
            return
        total = len(todo) + len(lone)
        found, conflicts, archive = [], [], []
        failed_pairs, failed_notes = set(), set()

        def progress(attempted):
            failed = len(failed_pairs) + len(failed_notes)
            return {"total": total, "checked": attempted - failed, "failed": failed,
                    "incomplete": bool(failed or skipped_pairs), "skipped_pairs": skipped_pairs}

        for i, (side, a, b) in enumerate(todo):
            yield json.dumps(progress(i)) + "\n"
            v = vault(side)
            try:
                ta, tb = v.read(a), v.read(b)
                d = await chat.combine(a, ta, b, tb, CHAT_BASE_URL, CHAT_MODEL)
                if not isinstance(d, dict) or not isinstance(d.get("merge"), bool):
                    raise ValueError("Missing merge decision")
                if d["merge"] and str(d.get("into")).upper() not in ("A", "B"):
                    raise ValueError("Missing merge direction")
                if "conflict" not in d:
                    raise ValueError("Missing conflict decision")
                c = _conflict(side, a, ta, b, tb, d["conflict"])
                if d["conflict"] is not None and c is None:
                    raise ValueError("Could not verify the quoted conflict")
            except (httpx.HTTPError, ValueError, OSError):
                failed_pairs.add(_pair_key({"side": side, "path": a, "other": b}))
                continue
            if c:
                conflicts.append(c)
                yield json.dumps({"conflict": c}) + "\n"
            if d.get("merge") is True:
                small, big = (a, b) if str(d.get("into")).upper() == "B" else (b, a)  # row = the note that goes away
                x = {"side": side, "path": small, "other": big, "reason": str(d.get("reason") or "")[:300]}
                found.append(x)
                yield json.dumps({"pair": x}) + "\n"
        for i, (side, p) in enumerate(lone, len(todo)):
            yield json.dumps(progress(i)) + "\n"
            try:
                d = await chat.worth(p, vault(side).read(p), CHAT_BASE_URL, CHAT_MODEL)
                if not isinstance(d, dict) or not isinstance(d.get("keep"), bool):
                    raise ValueError("Missing keep decision")
            except (httpx.HTTPError, ValueError, OSError):
                failed_notes.add((side, p))
                continue
            if d.get("keep") is False:
                x = {"side": side, "path": p, "reason": str(d.get("reason") or "")[:300]}
                archive.append(x)
                yield json.dumps({"archive": x}) + "\n"
        # A failed check says nothing about its previous result. Rechecked items use the new verdict only.
        for kind, rows in (("pairs", found), ("conflicts", conflicts)):
            rows.extend(dict(x, previous=True) for x in combined[kind]
                        if x["side"] in skipped_pairs or _pair_key(x) in failed_pairs)
        archive.extend(dict(x, previous=True) for x in combined["archive"] if (x["side"], x["path"]) in failed_notes)
        stats = progress(total)
        report = dict(stats, scanned=int(time.time()), pairs=found, conflicts=conflicts, archive=archive)
        try:
            _write_private(COMBINED, report)
        except OSError:
            yield json.dumps({"error": "Could not save the scan. The previous report is unchanged."}) + "\n"
            return
        combined.update(report)
        yield json.dumps(dict(stats, done=True)) + "\n"
    return StreamingResponse(run(), media_type="application/x-ndjson")


class ConflictIn(BaseModel):
    side: str
    path: str
    says: str
    other: str
    other_says: str
    choice: str = ""  # apply only: a (change path's line) | b (change other's line) | dismiss (both can be true)
    line: str = ""  # apply only: the new line


def _stored_conflict(body: ConflictIn) -> dict:
    """The conflict as the last scan stored it and as it still holds; the page can't name one the scan didn't find."""
    for x in _conflicts(body.side):
        if (x["path"], x["says"], x["other"], x["other_says"]) == (body.path, body.says, body.other, body.other_says):
            return x
    raise HTTPException(409, "that conflict is gone: one of the notes changed, or a new scan replaced it")


def _quote_line(text: str, quote: str) -> int:
    """Index of the one line that holds the quote; 409 if it spans lines (then it has to be fixed by hand)."""
    for i, line in enumerate(text.split("\n")):
        if _quoted(quote, line):
            return i
    raise HTTPException(409, "the quoted words run over several lines: open the note and fix it there")


def _changed(v: Vault, rel: str) -> str:
    d = v.last_commit_dates().get(rel)
    return str(d)[:10] if d else "unknown"


@app.post("/api/health/conflict-fix")
async def conflict_fix(body: ConflictIn):
    """The local model's take on a conflict: which line is right, and each line rewritten to agree with the other."""
    if not CHAT_BASE_URL:
        raise HTTPException(503, "CHAT_BASE_URL not configured")
    x, v = _stored_conflict(body), vault(body.side)
    ta, tb = v.read(x["path"]), v.read(x["other"])
    la, lb = ta.split("\n")[_quote_line(ta, x["says"])], tb.split("\n")[_quote_line(tb, x["other_says"])]
    try:
        d = await chat.disagree(x["path"], ta, la, await asyncio.to_thread(_changed, v, x["path"]),
                                x["other"], tb, lb, await asyncio.to_thread(_changed, v, x["other"]), CHAT_BASE_URL, CHAT_MODEL)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"chat model unavailable: {e or type(e).__name__}")
    one = lambda s, old: s if (s := " ".join(str(s or "").split("\n")).rstrip()) and s != old.rstrip() else ""  # noqa: E731
    right = str(d.get("right") or "").upper()
    return {"line_a": la, "line_b": lb, "fix_a": one(d.get("fix_a"), la), "fix_b": one(d.get("fix_b"), lb),
            "right": right if right in ("A", "B") else None, "reason": str(d.get("reason") or "")[:300]}


@app.post("/api/health/conflict-apply")
def conflict_apply(body: ConflictIn):
    """Fix a conflict: replace the wrong note's quoted line with the line the owner settled on, or set it aside."""
    x = _stored_conflict(body)
    if body.choice == "dismiss":  # both can be true: remembered, so later scans leave it out until one of the lines changes
        _set_aside(_conflict_key(x))
        return {"done": "set aside"}
    if body.choice not in ("a", "b") or not body.line.strip() or "\n" in body.line:
        raise HTTPException(400, "choose a or b, with one new line")
    v = vault(body.side)
    path, quote = (x["path"], x["says"]) if body.choice == "a" else (x["other"], x["other_says"])
    with v.lock:
        text = v.read(path)
        lines = text.split("\n")
        i = _quote_line(text, quote)
        lines[i] = body.line.rstrip() + ("\r" if lines[i].endswith("\r") else "")
        v.write(path, "\n".join(lines), OWNER, base_revision=v.revision(text))
    return {"done": f"changed {Path(path).stem}", "path": path}


STATUSES = ("idea", "active", "paused", "done")


def _fix_options(v: Vault, kind: str, path: str, target: str) -> list[str]:
    """What a health fix may choose from: always things that exist (or a fixed set), never what the model makes up."""
    if kind == "orphan":
        return sorted(v.rel(p) for p in v.notes() if p.name.endswith("-moc.md")) + ["archive"]
    if kind == "broken":
        import difflib
        names = sorted({p.stem for p in v.notes()} - {Path(path).stem})
        hits = [Path(h["path"]).stem for h in v.search(target, 6) if not h["path"].startswith("files/")]
        return list(dict.fromkeys(difflib.get_close_matches(link_key(target), names, 8, 0.4) + [h for h in hits if h in names]))[:10]
    if kind == "status":
        seen = {str(vault_frontmatter(p.read_text(errors="replace"))[0].get("status") or "") for p in v.notes() if v.rel(p).startswith(PROJECTS)}
        return sorted((set(STATUSES) | seen) - {""})
    if kind in ("stale", "readstale", "archivable"):
        return ["keep", "archive"]
    if kind == "thin":
        return ["keep", "archive"] + [f"merge:{r['path']}" for r in v.related(path, 4)]
    if kind in ("duplicate", "combine"):
        return [f"merge:{target}", f"absorb:{target}", "keep"]
    raise HTTPException(400, f"unknown fix: {kind}")


class FixIn(NoteRef):
    kind: str  # orphan | broken | status | stale | readstale | thin | archivable | duplicate | combine | verify, large (apply only)
    target: str = ""  # broken: the missing link target; duplicate, combine: the other note; large: the log's heading
    choice: str = ""  # apply only; large: move entries dated before this day


@app.post("/api/health/suggest")
async def health_suggest(body: FixIn):
    if not CHAT_BASE_URL:
        raise HTTPException(503, "CHAT_BASE_URL not configured")
    v = vault(body.side)
    options = await asyncio.to_thread(_fix_options, v, body.kind, body.path, body.target)
    if not options:
        return {"options": [], "choice": None, "reason": "Nothing to choose from in this vault."}
    try:
        text = v.read(body.path)
        if body.kind in ("duplicate", "combine"):
            text += f"\n\n----- {body.target}:\n" + v.read(body.target)
        d = await chat.fix(body.kind, body.path, text, options, body.target, CHAT_BASE_URL, CHAT_MODEL)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"chat model unavailable: {e or type(e).__name__}")
    choice = str(d.get("choice") or "")
    return {"options": options, "choice": choice if choice in options else None, "reason": str(d.get("reason") or "")[:300]}


@app.post("/api/health/apply")
def health_apply(body: FixIn):
    """Carry out a health fix. The choice is checked again here: the page could send anything."""
    v, c = vault(body.side), body.choice.strip()
    if not v.safe_path(body.path).exists():  # e.g. a private note's name sent for the mcp vault
        raise HTTPException(404, f"{body.path} is not a note in this vault")
    stem = Path(body.path).stem
    if c == "keep" and body.kind in ("duplicate", "combine"):
        path, other = v.canon(body.path), v.canon(body.target)
        if path == other or not v.safe_path(other).is_file():
            raise HTTPException(400, "Choose two different existing notes.")
        _set_aside(health_pair_key(body.side, path, other))
        return {"done": "kept both"}
    if c == "keep" and body.kind in ("orphan", "thin", "large", "archivable", "stale", "readstale"):
        days = {"stale": 180, "readstale": 30}.get(body.kind, 0)
        _set_aside(_note_key(body.side, v.canon(body.path), body.kind), days)
        return {"done": f"Check again in {days} days" if days else "Kept for this check"}
    if body.kind == "orphan" and c == "archive":  # nothing links to it because nothing needs it any more
        dest = v.archive_path(body.path)
        v.move(body.path, dest, OWNER)
        return {"done": f"archived as {dest}"}
    if body.kind == "orphan":
        moc = v.canon(c)
        if not moc.endswith("-moc.md") or not v.safe_path(moc).exists():
            raise HTTPException(400, "pick an existing -moc note")
        v.append(moc, f"- [[{stem}]]", OWNER)
        return {"done": f"linked from {moc}"}
    if body.kind == "broken":
        if c not in {p.stem for p in v.notes()}:
            raise HTTPException(400, f"{c} is not a note in this vault")
        with v.lock:
            text = v.read(body.path)
            new = repair_link(text, body.target, c)
            if new == text or not body.target.strip() or link_key(body.target) in _known_links():
                raise HTTPException(409, "This broken link has changed or now resolves. Refresh Brain health.")
            v.write(body.path, new, OWNER, base_revision=v.revision(text))
        return {"done": f"[[{body.target}]] → [[{c}]]"}
    if body.kind == "status":
        if not re.fullmatch(r"[\w-]{1,20}", c):
            raise HTTPException(400, "invalid status")
        v.update_properties(body.path, {"status": c}, [], OWNER)
        return {"done": f"status: {c}"}
    if body.kind == "verify":  # checked against the live system today
        v.update_properties(body.path, {"verified": date.today().isoformat()}, [], OWNER)
        return {"done": "verified today"}
    if body.kind == "large":
        r = v.roll_over(body.path, c, OWNER, body.target)
        return {"done": f"moved {r['moved']} entr{'y' if r['moved'] == 1 else 'ies'} to {r['to']}"}
    if body.kind in ("stale", "readstale", "thin", "archivable", "duplicate", "combine"):
        if c == "archive" and body.kind not in ("duplicate", "combine"):
            dest = v.archive_path(body.path)
            v.move(body.path, dest, OWNER)
            return {"done": f"archived as {dest}"}
        how, _, other = c.partition(":")
        if how in ("merge", "absorb") and body.kind not in ("stale", "readstale"):
            other = v.canon(other)
            if not v.safe_path(other).exists() or other.startswith((ARCHIVE, CHANNELS)):
                raise HTTPException(400, f"{other} is not a note to merge with")
            src, dst = (body.path, other) if how == "merge" else (other, body.path)
            arch = v.merge(src, dst, OWNER)
            return {"done": f"merged into {v.canon(dst)}; the original is in {arch}"}
    raise HTTPException(400, "unknown fix or choice")


@app.get("/api/props/{side}/{folder:path}")
def props(side: str, folder: str):
    """Frontmatter of every note directly or deeper under folder/, for the table view."""
    from .vault import _frontmatter
    v, d = vault(side), folder.strip("/") + "/"
    rows = []
    for p in v.notes():
        rel = v.rel(p)
        if rel.startswith(d) or d == "/":
            fm = _frontmatter(p.read_text(errors="replace"))[0]
            rows.append({"path": rel, "props": {k: (x if isinstance(x, (str, int, float, bool, list)) or x is None else str(x))
                                               for k, x in fm.items()}})
    return sorted(rows, key=lambda r: r["path"])


@app.get("/api/unlinked/{side}/{path:path}")
def unlinked(side: str, path: str):
    v = vault(side)
    terms = Vault.mention_terms(path, v.read(path))
    # a private note's name must not be written into the mcp vault (it would reach GitHub and the cloud AIs)
    where = [private] if side == "private" else list(vaults.values())
    return {"terms": terms, "mentions": [m for w in where for m in w.unlinked(terms, link_key(path), path if w is v else "")]}


class MentionIn(BaseModel):
    side: str
    path: str
    line: int
    term: str
    target_side: str
    target: str


@app.post("/api/link-mention")
def link_mention(body: MentionIn):
    # the server decides, not the client: an mcp note may only link to notes that exist in the mcp vault
    if body.side != "private" and not any(link_key(shared.rel(p)) == link_key(body.target) for p in shared.notes()):
        raise HTTPException(400, "a private note can't be linked from the mcp vault")
    vault(body.side).link_mention(body.path, body.line, body.term, Path(body.target).name.removesuffix(".md"), OWNER)
    return {"ok": True}


@app.post("/api/attachment/{side}")
async def upload_attachment(side: str, file: UploadFile):
    data = await file.read(16 * 1024 * 1024)  # add_attachment refuses anything over 15 MB
    return {"path": vault(side).add_attachment(file.filename or "image.png", data)}


@app.get("/api/attachment/{side}/{ref:path}")
def get_attachment(side: str, ref: str):
    p = vault(side).attachment(ref)
    if p.suffix.lower() == ".pdf":  # a download, never shown inline
        return FileResponse(p, media_type="application/pdf", filename=p.name, headers={"Cache-Control": "private, max-age=3600"})
    return FileResponse(p, media_type=IMAGE_TYPES[p.suffix.lower()], headers={"Cache-Control": "private, max-age=3600"})


class ProposalIn(BaseModel):
    path: str
    content: str
    reason: str = ""


@app.post("/api/proposals")
def new_proposal(body: ProposalIn):
    """Owner-initiated proposal (e.g. "propose this chat answer to mcp"): same review step as the chat's own."""
    return {"id": chat.propose(private, body.path, body.content, body.reason or "saved from chat", shared)}


CHAT_ARCHIVE_DAYS = 14  # unpinned chats untouched this long become transcripts in private/chats/


@app.get("/api/chats")
def list_chats():
    for cid in chats_store.stale(CHAT_ARCHIVE_DAYS):
        try:
            chats_store.archive(cid, private, stale_days=CHAT_ARCHIVE_DAYS)
        except Exception as e:  # a damaged chat stays listed; the rest still get tidied
            log.warning("auto-archive of chat %s failed: %s", cid, e)
    return chats_store.list()


@app.post("/api/chats/{cid}/title")
async def title_chat(cid: str):
    """A short title from the local model, after the first answer (kept if the owner renamed the chat)."""
    c = chats_store.get(cid)
    if not CHAT_BASE_URL:
        return {"title": c["title"]}
    try:
        t = await chat.title(c["messages"], CHAT_BASE_URL, CHAT_MODEL)
    except (httpx.HTTPError, ValueError) as e:  # model busy or odd answer: the first question stays the title
        log.info("chat title failed: %s", e)
        return {"title": c["title"]}
    return await asyncio.to_thread(chats_store.autotitle, cid, t) or {"title": c["title"]}


@app.post("/api/chats/{cid}/summary")
async def chat_summary(cid: str):
    """A draft note distilled from the chat, for the owner to edit before saving, plus the note it used most."""
    if not CHAT_BASE_URL:
        raise HTTPException(503, "CHAT_BASE_URL not configured")
    c = chats_store.get(cid)
    try:
        d = await chat.summarize(c["messages"], CHAT_BASE_URL, CHAT_MODEL)
    except httpx.HTTPError as e:
        raise HTTPException(502, f"chat model unavailable: {e or type(e).__name__}")
    from collections import Counter
    used = Counter((s["side"], s["path"]) for m in c["messages"] for s in m.get("sources") or []
                   if f"[{s.get('n')}]" in m.get("content", "") and s.get("side") in ("mcp", "private") and str(s.get("path", "")).endswith(".md"))
    cited = [{"side": side, "path": p} for (side, p), _ in used.most_common() if vault(side).safe_path(p).exists()][:8]
    return {"title": " ".join(str(d.get("title") or c["title"]).split())[:80], "text": str(d.get("note") or "").strip(),
            "suggest": cited[0] if cited else None, "cited": cited}


class ChatNoteIn(BaseModel):
    title: str
    text: str
    side: Literal["mcp", "private"]
    path: str = ""  # an existing note to add to; "" = a new note in the inbox
    archive: bool = True


@app.post("/api/chats/{cid}/note")
def chat_note(cid: str, body: ChatNoteIn):
    """Save a chat's distilled note: private notes are written at once, mcp ones become a proposal (the text came from a
    chat that can read private notes, so it gets the usual review). Optionally archives the chat, linking the transcript
    from private notes only (an mcp note must not name private paths)."""
    title, text = " ".join(body.title.split())[:120] or "Chat", body.text.strip()
    if not text:
        raise HTTPException(400, "the note is empty")
    c = chats_store.get(cid)
    cited = lambda m, s: f"[{s.get('n')}]" in m.get("content", "")  # only notes an answer cited, not every search hit
    srcs = dict.fromkeys(f"[[{s['path'].removesuffix('.md')}]]" for m in c["messages"] for s in m.get("sources") or []
                         if cited(m, s) and str(s.get("path", "")).endswith(".md")
                         and (s.get("side") == "mcp" or (body.side == "private" and s.get("side") == "private")))
    if body.path:
        vault(body.side).read(body.path)  # the note to add to must exist (404), checked before the chat is archived
    transcript = chats_store.archive(cid, private) if body.archive else None
    tail = ("\n\nSources: " + ", ".join(srcs) if srcs else "") + \
        (f"\n\nFull chat: [[{transcript.removesuffix('.md')}]]" if transcript and body.side == "private" else "")
    today = date.today().isoformat()
    if body.path:
        add = f"\n## {title} ({today})\n\n{text}{tail}\n"
        if body.side == "private":
            private.append(body.path, add, "owner (web UI)")
            return {"side": "private", "path": body.path, "transcript": transcript}
        return {"side": "mcp", "path": body.path, "transcript": transcript,
                "proposal": chat.propose(private, body.path, add, f"note from the chat \"{c['title']}\"", shared, kind="append")}
    slug = re.sub(r"[^\w]+", "-", title.lower()).strip("-")[:60] or "chat-note"
    v = vault(body.side)
    path, i = f"{INBOX}{slug}.md", 2
    while v.safe_path(path).exists():
        path, i = f"{INBOX}{slug}-{i}.md", i + 1
    content = f"---\ncreated: {today}\ntags: [chat]\n---\n\n# {title}\n\n{text}{tail}\n"
    if body.side == "private":
        private.write(path, content, "owner (web UI)", base_revision="")
        return {"side": "private", "path": path, "transcript": transcript}
    return {"side": "mcp", "path": path, "transcript": transcript,
            "proposal": chat.propose(private, path, content, f"note from the chat \"{c['title']}\"", shared, base="")}


@app.get("/api/chats/{cid}")
def get_chat(cid: str):
    return chats_store.get(cid)


@app.put("/api/chats/{cid}")
def save_chat(cid: str, body: dict):
    return chats_store.save(cid, body)


@app.delete("/api/chats/{cid}")
def delete_chat(cid: str):
    chats_store.delete(cid)
    return {"ok": True}


@app.post("/api/chats/{cid}/archive")
def archive_chat(cid: str):
    return {"path": chats_store.archive(cid, private)}  # private vault only: a chat can quote private notes


@app.post("/api/chats/restore")
def restore_chat(body: dict):
    return {"id": chats_store.restore(str(body.get("path", "")), private)}


@app.get("/api/chat/models")
async def chat_models():
    if not CHAT_BASE_URL:
        return []
    try:
        return await chat.models(CHAT_BASE_URL, CHAT_MODEL)
    except Exception as e:  # model server down: the chat still shows, just without a list
        log.warning("model list failed: %s", e)
        return []


@app.post("/api/chat")
async def chat_route(body: ChatIn):
    if not CHAT_BASE_URL:
        raise HTTPException(503, "CHAT_BASE_URL not configured")
    model = body.model if body.model and re.fullmatch(r"[\w.:/@+-]{1,200}", body.model) else CHAT_MODEL
    attach = [(a.side, a.path) for a in body.attach[:5] if a.side in vaults]
    scope = None
    if body.scope:
        side, folder = body.scope.side, body.scope.folder or ""
        if side not in vaults or len(folder) > 500 or "\n" in folder:
            raise HTTPException(400, "invalid chat scope")
        scope = (side, folder)
    messages = [m.model_dump() for m in body.messages]
    return StreamingResponse(chat.run(messages, shared, private, CHAT_BASE_URL, model, attach, rerank, scope),
                             media_type="text/event-stream")
