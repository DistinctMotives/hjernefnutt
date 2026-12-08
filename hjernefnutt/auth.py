"""Owner login (signed session cookie) and named API keys for MCP clients."""
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from pathlib import Path

SESSION_DAYS = 30


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


class Sessions:
    """Owner login. Stateless cookie "<expiry>.<hmac>"; the key derives from the password, so changing it logs every
    browser out. The password starts as OWNER_PASSWORD from the env; once changed in the UI, an scrypt hash in
    `path` overrides the env value."""

    def __init__(self, username: str, password: str, path: Path | None = None):
        self.username, self.password, self.path = username, password, path
        self.stored = json.loads(path.read_text()) if path and path.exists() else None
        secret = bytes.fromhex(self.stored["hash"]) if self.stored else password.encode()
        self.key = hashlib.sha256(b"hjernefnutt-session\0" + secret).digest()
        self.fails: list[float] = []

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
        if len(new) < 12:
            raise ValueError("new password must be at least 12 characters")
        if not self.path:
            raise ValueError("no password file configured")
        salt = secrets.token_bytes(16)
        rec = {"salt": salt.hex(), "hash": _scrypt(new, salt).hex(), "changed": int(time.time())}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec))
        tmp.chmod(0o600)
        tmp.replace(self.path)
        self.stored = rec
        self.key = hashlib.sha256(b"hjernefnutt-session\0" + bytes.fromhex(rec["hash"])).digest()

    def locked(self) -> bool:
        # ponytail: one global counter (single owner); behind a proxy every visitor shares it, so an attacker can
        # delay the owner's login for 15 min but never get in. Per-IP limits if that ever matters.
        now = time.time()
        self.fails = [t for t in self.fails if now - t < 900]
        return len(self.fails) >= 8

    def failed(self):
        self.fails.append(time.time())

    def _sig(self, exp: int) -> str:
        return hmac.new(self.key, f"{self.username}|{exp}".encode(), hashlib.sha256).hexdigest()

    def issue(self) -> str:
        exp = int(time.time()) + SESSION_DAYS * 86400
        return f"{exp}.{self._sig(exp)}"

    def valid(self, cookie: str | None) -> bool:
        exp, _, sig = (cookie or "").partition(".")
        return exp.isdigit() and int(exp) > time.time() and hmac.compare_digest(sig, self._sig(int(exp)))


class ApiKeys:
    """Named bearer keys for /mcp, stored as SHA-256 hashes in a JSON file. The raw key is shown once."""

    def __init__(self, path: Path, env_token: str):
        self.path, self.env_token, self.lock = path, env_token, threading.Lock()
        self.keys: list[dict] = json.loads(path.read_text()) if path.exists() else []

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.keys, indent=1))
        tmp.chmod(0o600)
        tmp.replace(self.path)

    @staticmethod
    def _hash(raw: str) -> str:
        return hashlib.sha256(raw.encode()).hexdigest()

    def create(self, name: str, readonly: bool = False) -> dict:
        name = " ".join(name.split())
        if not 1 <= len(name) <= 40:
            raise ValueError("name must be 1–40 characters")
        if name.lower().startswith(("owner", "hjernefnutt")) or not re.fullmatch(r"[\w .@-]+", name):
            raise ValueError("name is reserved or has odd characters; use the agent's name, e.g. scout or coder")
        with self.lock:
            if any(k["name"].lower() == name.lower() for k in self.keys):
                raise ValueError(f"a key named {name!r} already exists")
            raw = "hf_" + secrets.token_urlsafe(32)
            k = {"id": secrets.token_hex(6), "name": name, "hash": self._hash(raw), "prefix": raw[:7],
                 "created": int(time.time()), "last_used": None, "readonly": bool(readonly)}
            self.keys.append(k)
            self._save()
        return {**self.public(k), "key": raw}

    def revoke(self, kid: str):
        with self.lock:
            before = len(self.keys)
            self.keys = [k for k in self.keys if k["id"] != kid]
            if len(self.keys) == before:
                raise FileNotFoundError(kid)
            self._save()

    def set_readonly(self, kid: str, readonly: bool):
        with self.lock:
            k = next((k for k in self.keys if k["id"] == kid), None)
            if not k:
                raise FileNotFoundError(kid)
            k["readonly"] = bool(readonly)
            self._save()

    def readonly(self, name: str) -> bool:
        return any(k["name"] == name and k.get("readonly") for k in self.keys)

    @staticmethod
    def public(k: dict) -> dict:
        return {x: k.get(x) for x in ("id", "name", "prefix", "created", "last_used")} | {"readonly": bool(k.get("readonly"))}

    def list(self) -> list[dict]:
        return [self.public(k) for k in self.keys]

    def check(self, raw: str) -> str | None:
        """Name of the key, "MCP_TOKEN" for the env token, or None."""
        if hmac.compare_digest(raw.encode(), self.env_token.encode()):
            return "MCP_TOKEN"
        h = self._hash(raw)
        for k in self.keys:
            if hmac.compare_digest(h, k["hash"]):
                saved = k.get("last_saved") or 0
                k["last_used"] = int(time.time())  # exact in memory; written to the file at most every 10 min
                if k["last_used"] - saved > 600:
                    with self.lock:
                        k["last_saved"] = k["last_used"]
                        self._save()
                return k["name"]
        return None
