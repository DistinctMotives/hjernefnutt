"""Popups on the owner's devices when an agent asks for a secret (Web Push).

The push itself is empty: the browser's push service (Google's for Chrome and Android) only learns that something
happened. The service worker then gets the text from here with the owner's session, or shows a general one without it."""
import base64
import json
import logging
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .auth import _write_private
from .clip import check_public

log = logging.getLogger("hjernefnutt.push")
CONTACT = "https://github.com/DistinctMotives/hjernefnutt"  # push services want one; the software, not the owner
MAX_DEVICES = 20
MAX_POPUPS = 4  # more requests than this waiting: one popup for all of them
ALLOW = {15: "15 minutes", 60: "1 hour", 120: "2 hours", 240: "4 hours", 480: "8 hours", 1440: "1 day"}  # for the Allow button, in minutes


class Push:
    def __init__(self, path: Path):
        self.path, self.lock = path, threading.Lock()
        self.tested = 0.0  # when popups were last turned on somewhere: that device gets a test popup

    def _state(self) -> dict:
        """{key: this server's private key, devices: [endpoint, …]} (call with the lock held); made on first use."""
        if self.path.exists():
            return json.loads(self.path.read_text())
        pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        _write_private(self.path, state := {"key": pem.decode(), "devices": []})
        return state

    @staticmethod
    def _public(pem: str) -> str:
        raw = serialization.load_pem_private_key(pem.encode(), None).public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def key(self) -> str:
        with self.lock:
            return self._public(self._state()["key"])

    def add(self, endpoint: str):
        if not endpoint.startswith("https://") or len(endpoint) > 2000:
            raise ValueError("not a push address")
        check_public(endpoint)
        with self.lock:
            s = self._state()
            if endpoint not in s["devices"]:
                s["devices"] = [*s["devices"], endpoint][-MAX_DEVICES:]
                _write_private(self.path, s)

    def remove(self, endpoint: str):
        with self.lock:
            s = self._state()
            if endpoint in s["devices"]:
                s["devices"].remove(endpoint)
                _write_private(self.path, s)

    def wake(self, endpoint: str) -> bool:
        """Send one empty push. False if the push service didn't take it; a device it no longer knows is forgotten."""
        with self.lock:
            pem = self._state()["key"]
        u = urlsplit(endpoint)
        token = jwt.encode({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": CONTACT}, pem, algorithm="ES256")
        try:
            check_public(endpoint)
            r = httpx.post(endpoint, timeout=10, headers={"TTL": "43200", "Urgency": "high", "Authorization": f"vapid t={token}, k={self._public(pem)}"})
        except (httpx.HTTPError, ValueError, OSError) as e:
            log.warning("push failed: %s", type(e).__name__)  # not the address: whoever has it can send there
            return False
        log.log(logging.INFO if r.is_success else logging.WARNING, "push to %s: %s", u.hostname, r.status_code)
        if r.status_code in (404, 410):
            self.remove(endpoint)
        return r.is_success

    def send(self):
        """Wake every device, in the background: a slow push service must not hold up the agent's request."""
        with self.lock:
            devices = self._state()["devices"] if self.path.exists() else []
        if devices:
            threading.Thread(target=lambda: [self.wake(d) for d in devices], daemon=True).start()


def popups(rows: list[dict], keys: list[dict], minutes: int = 60, test: bool = False) -> list[dict]:
    """What the device should show, from Access.catalog(): {tag, title, body, answer} per waiting request. answer: what its
    Allow and Dismiss buttons are about, with the time Allow gives; None when the owner has to look at it in the Inbox."""
    names, out = {k["id"]: k["name"] for k in keys}, []
    for r in rows:
        for change in r.get("changes", []):
            if change["kid"] in names:
                out.append({"tag": "change " + change["id"], "title": "Secret change proposed",
                            "body": "Review the suggestion in the Inbox.", "answer": None})
        for kid, q in (r.get("requests") or {}).items():
            if kid not in names:
                continue
            what = (f"add a secret in {q['folder']}" if isinstance(q, dict) else "add a secret") if r["id"] == "create" \
                else f"{'read and write' if q == 'write' else 'read'} {r['name']}"
            # with access already, Allow would replace what the owner set before
            answer = {"sid": r["id"], "kid": kid, "asked": q, "minutes": minutes, "time": ALLOW[minutes]} if q in ("read", "write") and not (r.get("grants") or {}).get(kid) else None
            out.append({"tag": f"{r['id']} {kid}", "title": f"{names[kid]} wants to {what}",
                        "body": "Tap to choose another time." if answer else "Tap to answer in the Inbox.", "answer": answer})
    if len(out) > MAX_POPUPS:
        return [{"tag": "secrets", "title": f"{len(out)} secret requests", "body": "\n".join(x["title"] for x in out), "answer": None}]
    # none waiting: answered elsewhere before this device got the push, up to 12 hours late. Then it shows nothing
    return out or [{"tag": "secrets", "title": "Popups are on", "body": "You get one here when an agent asks for a secret.", "answer": None}] * test
