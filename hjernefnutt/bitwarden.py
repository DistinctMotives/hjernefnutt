"""Owner-managed grants. Only opaque IDs, permissions and pending requests persist locally."""
import hashlib
import json
import re
import threading
import time
from pathlib import Path
from uuid import UUID, uuid4

from .auth import _write_private


class Unavailable(ValueError):
    pass


class Bitwarden:
    def __init__(self, config: Path):
        self.config = config
        settings = json.loads(config.read_text())
        self.org, self.project = UUID(settings["organization"]), UUID(settings["project"])
        self.region = settings.get("region", "eu")
        self.scope = ("us-" if self.region == "us" else "") + f"{self.org}-{self.project}"

    @staticmethod
    def login(settings):
        from bitwarden_sdk import BitwardenClient, ClientSettings, DeviceType
        domain = {"us": "bitwarden.com", "eu": "bitwarden.eu"}[settings.get("region", "eu")]
        client = BitwardenClient(ClientSettings(api_url=f"https://api.{domain}",
                                                identity_url=f"https://identity.{domain}",
                                                device_type=DeviceType.SDK, user_agent="hjernefnutt"))
        if not client.auth().login_access_token(settings["token"]).data.authenticated:
            raise Unavailable()
        return client

    def connect(self):
        settings = json.loads(self.config.read_text())
        if (settings.get("region", "eu"), UUID(settings["organization"]), UUID(settings["project"])) != (self.region, self.org, self.project):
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
        raise Unavailable("Bitwarden unavailable. Check the project, SDK and machine account.") from None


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

    def folder(self, action, fid="", name="", ids=(), revision=""):
        if action == "move" and (not ids or not set(ids) <= remote(self.provider.catalog).keys()):
            raise ValueError("Refresh the secrets list")
        with self.lock:
            state = self._state()
            if revision != self.revision(state):
                raise ValueError("Permissions changed. Refresh and try again.")
            if action != "new" and not (action == "move" and not fid):
                if not fid.startswith("folder:") or fid not in state:
                    raise ValueError("Unknown folder")
            if action in ("new", "rename"):
                name = name.strip()
                if not name or len(name) > 80 or not name.isprintable():
                    raise ValueError("Use a folder name of 1–80 characters")
                if any(k.startswith("folder:") and k != fid and v["name"].casefold() == name.casefold()
                       for k, v in state.items()):
                    raise ValueError("Folder name already in use")
                if action == "new":
                    fid = f"folder:{uuid4()}"
                state.setdefault(fid, {})["name"] = name
            elif action == "delete":
                del state[fid]
                for row in state.values():
                    if row.get("folder") == fid:
                        del row["folder"]
            elif action == "move":
                for sid in ids:
                    state.setdefault(sid, {})["folder"] = fid
            _write_private(self.path, state)
            return fid

    @staticmethod
    def revision(state):
        return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()

    @classmethod
    def _effective(cls, state, row, key):
        direct = cls._grant(row, key)
        if direct:
            return {} if direct["mode"] == "block" else direct
        return cls._grant(state.get(row.get("folder"), {}), key)

    def pending(self):
        """How many requests wait for the owner. Local only: polled every minute, so it never calls Bitwarden."""
        known = {k["id"] for k in self.keys.list()}
        with self.lock:
            return sum(len(known & r.get("requests", {}).keys()) for r in self._state().values())

    def catalog(self, kid=None):
        if kid is not None:
            self._key(kid)
        names = remote(self.provider.catalog)
        with self.lock:
            state = self._state()
            if kid is None:
                gone = [r for sid, r in state.items() if r.get("requests") and sid != "create" and sid not in names]
                if gone:  # deleted in Bitwarden: nothing is left to approve, so don't keep counting them
                    for row in gone:
                        del row["requests"]
                    _write_private(self.path, state)
                create = {"id": "create", "name": "Create new secrets", **state.get("create", {})}
                folders = [{"id": fid, **r} for fid, r in state.items() if fid.startswith("folder:")]
                create["revision"] = self.revision(state)
                return [create, *folders] + [{"id": sid, "name": name, **state.get(sid, {})} for sid, name in names.items()]
            key = self._key(kid)
            result = []
            for sid, name in names.items():
                row = state.get(sid, {})
                grant = self._effective(state, row, key)
                if grant or row.get("visible"):
                    result.append({"id": sid, "name": name, "mode": "request", **grant,
                                   "pending": row.get("requests", {}).get(kid)})
            return result

    def set_access(self, sid, kid, mode, minutes):
        folder = sid.startswith("folder:")
        if not folder and mode not in ("hide", "deny", "dismiss", "block", "inherit") and sid != "create" and sid not in remote(self.provider.catalog):
            raise ValueError("Refresh the secret list")
        with self.lock:
            state = self._state()
            if folder and (sid not in state or mode not in ("read", "write", "deny")):
                raise ValueError("Invalid folder permission")
            if sid == "create" and mode in ("block", "inherit"):
                raise ValueError("Invalid permission")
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
                if mode == "block" or (mode == "deny" and row.get("folder")):
                    grants[kid] = {"mode": "block"}
                elif mode in ("deny", "inherit"):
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
            grant = self._effective(state, row, key)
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


def configure(path, keys, url, token, region="eu"):
    host = {"eu": "vault.bitwarden.eu", "us": "vault.bitwarden.com"}.get(region)
    if not host:
        raise ValueError("Select EU or US")
    match = re.fullmatch(re.escape(f"https://{host}") + r"/#/sm/([a-fA-F0-9-]{36})/projects/([a-fA-F0-9-]{36})(?:/secrets)?/?", url.strip())
    if not match or not token.strip() or len(token) > 8192:
        raise ValueError("Enter the project URL for the selected region and a machine account access token")
    org, project = (str(UUID(x)) for x in match.groups())
    settings = {"region": region, "organization": org, "project": project, "token": token.strip()}
    name = remote(Bitwarden.verify, settings)
    _write_private(path, settings)
    provider = Bitwarden(path)
    return name, Access(provider, path.parent / f"bitwarden-{provider.scope}.json", keys)
