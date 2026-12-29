"""Owner login (signed session cookie) and named API keys for MCP clients."""
import contextlib
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import threading
import time
from pathlib import Path

SESSION_DAYS = 30
MAX_PASSWORD = 1024  # longer input is refused before scrypt (CPU/memory)


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def _write_private(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.touch(mode=0o600)
    tmp.chmod(0o600)
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


class Sessions:
    """Owner login. Cookie "<expiry>.<hmac>", signed with a random secret kept in `secret_path` (never derived from the
    password, so a stolen cookie can't be cracked for it). Logging out revokes that cookie; changing the password makes
    a new secret, which logs every browser out. The password starts as OWNER_PASSWORD from the env; once changed in the
    UI, an scrypt hash in `path` overrides the env value."""

    def __init__(self, username: str, password: str, path: Path | None = None, secret_path: Path | None = None):
        self.username, self.password, self.path, self.secret_path = username, password, path, secret_path
        self.stored = json.loads(path.read_text()) if path and path.exists() else None
        self.lock = threading.Lock()
        st = json.loads(secret_path.read_text()) if secret_path and secret_path.exists() else {}
        self.key = bytes.fromhex(st["secret"]) if st.get("secret") else secrets.token_bytes(32)
        self.revoked: dict[str, int] = st.get("revoked", {})  # signature -> expiry, for logged-out cookies
        if not st.get("secret"):
            self._save()
        self.fails: dict[str, list[float]] = {}  # client address -> times of its recent failed logins

    def _save(self):
        if self.secret_path:
            now = time.time()
            self.revoked = {s: e for s, e in self.revoked.items() if e > now}
            _write_private(self.secret_path, {"secret": self.key.hex(), "revoked": self.revoked})

    def check_login(self, username: str, password: str) -> bool:
        ok_u = hmac.compare_digest(username.encode(), self.username.encode())
        if self.stored:
            ok_p = hmac.compare_digest(_scrypt(password, bytes.fromhex(self.stored["salt"])).hex(), self.stored["hash"])
        else:
            ok_p = hmac.compare_digest(password.encode(), self.password.encode())
        return ok_u & ok_p

    def change_password(self, current: str, new: str):
        """Raises PermissionError on a wrong current password, ValueError on a weak new one. Logs out all sessions."""
        if not self.check_login(self.username, current):
            raise PermissionError("current password is wrong")
        if not 12 <= len(new) <= MAX_PASSWORD:
            raise ValueError(f"new password must be 12–{MAX_PASSWORD} characters")
        if not self.path:
            raise ValueError("no password file configured")
        salt = secrets.token_bytes(16)
        rec = {"salt": salt.hex(), "hash": _scrypt(new, salt).hex(), "changed": int(time.time())}
        _write_private(self.path, rec)
        self.stored = rec
        with self.lock:  # new signing secret: every existing session ends
            self.key, self.revoked = secrets.token_bytes(32), {}
            self._save()

    def attempt(self, username: str, password: str, client: str = "") -> bool | None:
        """A login check under the lockout: True/False, or None while `client` (its address) is locked out (8 failures
        in 15 min). Counted per client, so someone guessing from elsewhere can't lock the owner out. Each attempt takes
        its slot before the slow scrypt check, so parallel guesses can't all slip past the counter; a right one gives
        its slot back. Not cleared on success: a script's Basic-auth call would then reset the lockout."""
        # The address is the connection's, or X-Forwarded-For only from a proxy in FORWARDED_ALLOW_IPS (uvicorn): a
        # header anyone can send would let a guesser pick a new "address" per try. Visitors behind an untrusted proxy
        # share the proxy's counter.
        with contextlib.suppress(ValueError):  # an IPv6 visitor has a whole /64 to pick addresses from: count that as one
            if (ip := ipaddress.ip_address(client)).version == 6:
                client = str(ip.ipv4_mapped or ipaddress.ip_network((int(ip), 64), strict=False))
        now = time.time()
        with self.lock:
            self.fails = {c: recent for c, ts in self.fails.items() if (recent := [t for t in ts if now - t < 900])}
            mine = self.fails.setdefault(client, [])
            if len(mine) >= 8:
                return None
            mine.append(now)
        ok = len(username) <= MAX_PASSWORD and len(password) <= MAX_PASSWORD and self.check_login(username, password)
        if ok:
            with self.lock:
                mine = self.fails.get(client, [])
                if now in mine:
                    mine.remove(now)
                if not mine:
                    self.fails.pop(client, None)
        return ok

    def _sig(self, exp: int) -> str:
        return hmac.new(self.key, f"{self.username}|{exp}".encode(), hashlib.sha256).hexdigest()

    def issue(self) -> str:
        exp = int(time.time()) + SESSION_DAYS * 86400
        return f"{exp}.{self._sig(exp)}"

    def valid(self, cookie: str | None) -> bool:
        exp, _, sig = (cookie or "").partition(".")
        return (exp.isascii() and exp.isdigit() and len(exp) < 12 and int(exp) > time.time()
                and hmac.compare_digest(sig.encode(), self._sig(int(exp)).encode()) and sig not in self.revoked)  # bytes: a non-ASCII cookie mustn't raise

    def revoke(self, cookie: str | None):
        """Logout: this cookie stops working even if someone copied it."""
        if self.valid(cookie):
            exp, _, sig = cookie.partition(".")
            with self.lock:
                self.revoked[sig] = int(exp)
                self._save()


class ApiKeys:
    """Named bearer keys for /mcp, stored as SHA-256 hashes in a JSON file. The raw key is shown once."""

    def __init__(self, path: Path, env_token: str):
        self.path, self.env_token, self.lock = path, env_token, threading.Lock()
        self.keys: list[dict] = json.loads(path.read_text()) if path.exists() else []

    def _save(self):
        _write_private(self.path, self.keys)

    @staticmethod
    def _hash(raw: str) -> str:
        return hashlib.sha256(raw.encode()).hexdigest()

    def _name(self, name: str, kid: str = "") -> str:
        """A valid, unused key name (call with the lock held); kid = the key being renamed, which may keep its own name."""
        name = " ".join(name.split())
        if not 1 <= len(name) <= 40:
            raise ValueError("name must be 1–40 characters")
        if name.lower().startswith(("owner", "hjernefnutt", "mcp_token")) or not re.fullmatch(r"[\w .-]+", name):  # no @: tasks name an agent as @name
            raise ValueError("name is reserved or has odd characters; use the agent's name, e.g. scout or coder")
        if any(k["name"].lower() == name.lower() and k["id"] != kid for k in self.keys):
            raise ValueError(f"a key named {name!r} already exists")
        return name

    def create(self, name: str, readonly: bool = False) -> dict:
        with self.lock:
            name = self._name(name)
            raw = "hf_" + secrets.token_urlsafe(32)
            k = {"id": secrets.token_hex(6), "name": name, "hash": self._hash(raw), "prefix": raw[:7],
                 "created": int(time.time()), "last_used": None, "readonly": bool(readonly)}
            self.keys.append(k)
            self._save()
        return {**self.public(k), "key": raw}

    def regenerate(self, kid: str) -> dict:
        """A new raw key in place of the old one, which stops working at once. The id stays, and with it the name, access
        and secret grants. `last_used` starts over: "never" until the agent has the new key."""
        raw = "hf_" + secrets.token_urlsafe(32)
        with self.lock:
            k = next((k for k in self.keys if k["id"] == kid), None)
            if not k:
                raise FileNotFoundError(kid)
            k.update(hash=self._hash(raw), prefix=raw[:7], created=int(time.time()), last_used=None, last_saved=None)
            self._save()
            return {**self.public(k), "key": raw}

    def revoke(self, kid: str):
        with self.lock:
            before = len(self.keys)
            self.keys = [k for k in self.keys if k["id"] != kid]
            if len(self.keys) == before:
                raise FileNotFoundError(kid)
            self._save()

    def set_access(self, kid: str, readonly: bool | None = None, review: bool | None = None):
        """Both flags in one step, so switching review → read-only never passes through "can write".
        Review mode: the key's writes become proposals the owner approves. Read-only wins over it."""
        with self.lock:
            k = next((k for k in self.keys if k["id"] == kid), None)
            if not k:
                raise FileNotFoundError(kid)
            for f, v in (("readonly", readonly), ("review", review)):
                if v is not None:
                    k[f] = bool(v)
            self._save()

    def set_readonly(self, kid: str, readonly: bool):
        self.set_access(kid, readonly=readonly)

    def rename(self, kid: str, name: str):
        """New writes are recorded under the new name; earlier commits keep the old one."""
        with self.lock:
            k = next((k for k in self.keys if k["id"] == kid), None)
            if not k:
                raise FileNotFoundError(kid)
            k["name"] = self._name(name, kid)
            self._save()

    @staticmethod
    def public(k: dict) -> dict:
        return {x: k.get(x) for x in ("id", "name", "prefix", "created", "last_used")} | {"readonly": bool(k.get("readonly")), "review": bool(k.get("review"))}

    def list(self) -> list[dict]:
        with self.lock:
            return [self.public(k) for k in self.keys]

    def readonly(self, name: str) -> bool:
        with self.lock:
            return any(k["name"] == name and k.get("readonly") for k in self.keys)

    def lookup(self, raw: str) -> tuple[str, bool, bool] | None:
        who = self.identity(raw)
        return who[:3] if who else None

    def identity(self, raw: str) -> tuple[str, bool, bool, str] | None:
        """(name, read-only, review) of the key, ("MCP_TOKEN", False, False) for the env token, or None. One lookup under the lock,
        so a rename or read-only switch can't land between finding the key and reading its flag."""
        if self.env_token and hmac.compare_digest(raw.encode(), self.env_token.encode()):  # unset: no shared token
            return "MCP_TOKEN", False, False, ""
        h = self._hash(raw)
        with self.lock:
            for k in self.keys:
                if hmac.compare_digest(h, k["hash"]):
                    k["last_used"] = int(time.time())  # exact in memory; written to the file at most every 10 min
                    if k["last_used"] - (k.get("last_saved") or 0) > 600:
                        k["last_saved"] = k["last_used"]
                        self._save()
                    return k["name"], bool(k.get("readonly")), bool(k.get("review")), k["id"]
        return None

    def check(self, raw: str) -> str | None:
        """Name of the key, "MCP_TOKEN" for the env token, or None."""
        return (self.lookup(raw) or (None,))[0]
