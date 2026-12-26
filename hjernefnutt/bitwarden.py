"""Owner-managed grants. Only opaque IDs, permissions and pending requests persist locally."""
import json
import re
import threading
import time
from pathlib import Path
from uuid import UUID

from .auth import _write_private


class Unavailable(ValueError):
    pass


class EU:
    def __init__(self, config: Path):
        self.config = config
        settings = json.loads(config.read_text())
        self.org, self.project = UUID(settings["organization"]), UUID(settings["project"])
        self.scope = f"{self.org}-{self.project}"

    @staticmethod
    def login(settings):
        from bitwarden_sdk import BitwardenClient, ClientSettings, DeviceType
        client = BitwardenClient(ClientSettings(api_url="https://api.bitwarden.eu",
                                                identity_url="https://identity.bitwarden.eu",
                                                device_type=DeviceType.SDK, user_agent="hjernefnutt"))
        if not client.auth().login_access_token(settings["token"]).data.authenticated:
            raise Unavailable()
        return client

    def connect(self):
        settings = json.loads(self.config.read_text())
        if (UUID(settings["organization"]), UUID(settings["project"])) != (self.org, self.project):
            raise Unavailable()
        return self.login(settings).secrets(), self.org, self.project

    @classmethod
    def verify(cls, settings):
        client = cls.login(settings)
        project = client.projects().get(UUID(settings["project"])).data
        if str(project.id) != settings["project"] or str(project.organization_id) != settings["organization"]:
            raise Unavailable()
        return project.name

    def catalog(self):
        api, org, project = self.connect()
        return {str(s.id): s.key for s in api.list(org).data.data
                if s.organization_id == org and s.project_ids == [project]}

    def perform(self, action, sid, value, name):
        api, org, project = self.connect()
        if action == "create":
            result = api.create(org, name, value, "", [project]).data
            return {"id": str(result.id)}
        secret = api.get(UUID(sid)).data
        if secret.organization_id != org or secret.project_id != project or str(secret.id) != sid:
            raise Unavailable()
        if action == "read":
            return {"value": secret.value}
        api.update(org, secret.id, secret.key, value, secret.note, [project])
        return {"updated": True}


def remote(fn, *args):
    try:
        return fn(*args)
    except Exception:
        # Provider errors can include request data. Never propagate it to MCP, Live or the browser.
        raise Unavailable("Bitwarden unavailable. Check the EU project, SDK and machine account.") from None


class Access:
    def __init__(self, provider, path, keys):
        self.provider, self.path, self.keys = provider, path, keys
        self.lock = threading.Lock()

    def _state(self):
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def _key(self, kid):
        key = next((k for k in self.keys.list() if kid and k["id"] == kid), None)
        if not key:
            raise PermissionError("A current named API key is required")
        return key

    @staticmethod
    def _grant(row, key):
        grant = row.get("grants", {}).get(key["id"], {})
        if grant.get("until") and time.time() >= grant["until"]:
            return {}
        if grant.get("mode") == "write" and (key["readonly"] or key["review"]):
            return {**grant, "mode": "read"}
        return grant

    def catalog(self, kid=None):
        if kid is not None:
            self._key(kid)
        names = remote(self.provider.catalog)
        with self.lock:
            state = self._state()
            if kid is None:
                create = {"id": "create", "name": "Create new secrets", **state.get("create", {})}
                return [create] + [{"id": sid, "name": name, **state.get(sid, {})} for sid, name in names.items()]
            key = self._key(kid)
            result = []
            for sid, name in names.items():
                row = state.get(sid, {})
                grant = self._grant(row, key)
                if grant or row.get("visible"):
                    result.append({"id": sid, "name": name, "mode": "request", **grant,
                                   "pending": row.get("requests", {}).get(kid)})
            return result

    def set_access(self, sid, kid, mode, minutes):
        if mode not in ("hide", "deny", "dismiss") and sid != "create" and sid not in remote(self.provider.catalog):
            raise ValueError("Refresh the secret list")
        with self.lock:
            state = self._state()
            row = state.setdefault(sid, {})
            if mode in ("show", "hide"):
                if sid == "create":
                    raise ValueError("Invalid permission")
                row["visible"] = mode == "show"
                if mode == "hide":
                    row.pop("requests", None)
            else:
                key = self._key(kid)
                if mode in ("once", "write") and (key["readonly"] or key["review"]):
                    raise ValueError("Only direct writers can change secrets")
                if sid == "create" and mode == "read":
                    raise ValueError("Creation requires write permission")
                if mode == "once" and sid != "create":
                    raise ValueError("Single-use grants apply only to creation")
                grants = row.setdefault("grants", {})
                if mode == "deny":
                    grants.pop(kid, None)
                elif mode == "once":
                    grants[kid] = {"mode": "write", "once": True, "until": int(time.time()) + 3600}
                elif mode in ("read", "write"):
                    grants[kid] = {"mode": mode, "until": int(time.time()) + minutes * 60 if minutes else None}
                row.setdefault("requests", {}).pop(kid, None)
            _write_private(self.path, state)

    def call(self, kid, action, sid, *, mode="", value="", name=""):
        with self.lock:
            key = self._key(kid)
            state = self._state()
            row = state.setdefault(sid, {})
            grant = self._grant(row, key)
            if action == "request_create":
                if key["readonly"] or key["review"]:
                    raise PermissionError("Creation requires a direct writer")
                if grant:
                    return {"granted": True, **grant}
                row.setdefault("requests", {})[kid] = "create"
                _write_private(self.path, state)
                return {"pending": True}
            if action == "request":
                if not (row.get("visible") or grant) or mode == "write" and (key["readonly"] or key["review"]):
                    raise PermissionError("Access denied")
                row.setdefault("requests", {})[kid] = mode
                _write_private(self.path, state)
                return {"pending": True}
            if not grant or (action != "read" and (grant["mode"] != "write" or key["readonly"] or key["review"])):
                raise PermissionError("Access denied")
            if action != "read" and (not value or len(value) > 16384):
                raise ValueError("Supply a nonempty value up to 16384 characters")
            if action == "create" and (not name.strip() or len(name) > 128):
                raise ValueError("Supply a name up to 128 characters")
            if grant.get("once"):
                # Consume before sending. A lost response may still mean Bitwarden created the secret.
                del row["grants"][kid]
                _write_private(self.path, state)
            return remote(self.provider.perform, action, sid, value, name)


def configure(path, keys, url, token):
    match = re.fullmatch(r"https://vault\.bitwarden\.eu/#/sm/([a-fA-F0-9-]{36})/projects/([a-fA-F0-9-]{36})(?:/secrets)?/?", url.strip())
    if not match or not token.strip() or len(token) > 8192:
        raise ValueError("Enter the Bitwarden EU project URL and a machine account access token")
    org, project = (str(UUID(x)) for x in match.groups())
    settings = {"organization": org, "project": project, "token": token.strip()}
    name = remote(EU.verify, settings)
    _write_private(path, settings)
    provider = EU(path)
    return name, Access(provider, path.parent / f"bitwarden-{provider.scope}.json", keys)
