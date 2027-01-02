"""Owner-managed grants. Secret values stay in Bitwarden. Folder names and access rules are local."""
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from copy import deepcopy
from pathlib import Path
from uuid import UUID, uuid4

from .auth import _write_private


class Unavailable(ValueError):
    pass


class EditConflict(ValueError):
    """The editor needs a fresh snapshot before saving."""


class Refused(ValueError):
    """A refusal whose message an agent may see: fixed text, never a value, a name or a provider error."""


# Secrets Manager has no username field, so it is a line in the secret's note. The rest of the note is never shown.
_USERNAME = re.compile(r"^username:[ \t]*(.*?)[ \t\r]*(?:\n|\Z)", re.I | re.M)


def _username(note):
    match = _USERNAME.search(note or "")
    return match[1] if match else ""


def _with_username(note, username):
    """The note with its username line set, or taken out when username is empty. None leaves the note as it is."""
    note = note or ""
    if username is None or username == _username(note):
        return note
    line = f"username: {username}\n" if username else ""
    if _USERNAME.search(note):
        return _USERNAME.sub(lambda _: line, note, count=1)
    return line + note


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

    def perform(self, action, sid, value, name, username=None):
        """update: a value or username of None stays as it is."""
        api, org, project = self.connect()
        if action == "create":
            result = api.create(org, name, value, _with_username("", username), [project]).data
            return {"id": str(result.id)}
        secret = api.get(UUID(sid)).data
        if secret.organization_id != org or secret.project_id != project or str(secret.id) != sid:
            raise Unavailable()
        if action == "read":
            username = _username(secret.note)
            return {"value": secret.value, **({"username": username} if username else {})}
        api.update(org, secret.id, secret.key, secret.value if value is None else value,
                   _with_username(secret.note, username), [project])
        return {"updated": True}

    def review(self, sid, expected=None, changes=None):
        """Check the snapshot against the same record used for a single SDK update."""
        api, org, project = self.connect()
        secret = api.get(UUID(sid)).data
        if secret.organization_id != org or secret.project_id != project or str(secret.id) != sid:
            raise Unavailable()
        revision = Access.revision([secret.key, secret.value, secret.note])
        if expected and revision != expected:
            return None
        if changes:
            name, value = changes.get("name", secret.key), changes.get("value", secret.value)
            note = _with_username(secret.note, changes.get("username"))
            saved = api.update(org, secret.id, name, value, note, [project]).data
            if (saved.id != secret.id or saved.project_id != project or saved.key != name
                    or saved.value != value or (saved.note or "") != (note or "")):
                raise Unavailable()
        return revision, secret.key, _username(secret.note)

    def rename(self, changes):
        """Bitwarden requires the entire secret even for a key change. Never return or log the payload."""
        api, org, project = self.connect()
        for sid, (old, new) in changes.items():
            secret = api.get(UUID(sid)).data
            if (secret.organization_id != org or secret.project_id != project or str(secret.id) != sid
                    or secret.key != old):
                raise Unavailable()
            saved = api.update(org, secret.id, new, secret.value, secret.note, [project]).data
            if (saved.key != new or saved.id != secret.id or saved.project_id != project
                    or saved.value != secret.value or (saved.note or "") != (secret.note or "")):
                raise Unavailable()

    def delete(self, ids):
        """Move secrets to Bitwarden's trash. Returns the ones it took; it can refuse some and delete the rest."""
        api, org, project = self.connect()
        mine = {str(s.id) for s in api.list(org).data.data if s.organization_id == org and s.project_ids == [project]}
        if not set(ids) <= mine:
            raise Unavailable()
        return [str(r.id) for r in api.delete([UUID(i) for i in ids]).data.data if not r.error]


def remote(fn, *args):
    try:
        return fn(*args)
    except Exception:
        # Provider errors can include request data. Never propagate it to MCP, Live or the browser.
        raise Unavailable("Bitwarden unavailable. Check the project, SDK and machine account.") from None


# One registry for the installation, including projects the owner later disconnects.
# A note has no project qualifier. Never recycle a short name, even after deletion.
_reference_lock = threading.Lock()


def _references(path, ids):
    with _reference_lock:
        try:
            refs = json.loads(path.read_text()) if path.exists() else {}
            used = set(refs.values())
            if len(used) != len(refs) or any(not re.fullmatch(r"secret:(?:[0-9a-f]{2}){4,16}", ref)
                                             or not UUID(sid).hex.startswith(ref[7:]) for sid, ref in refs.items()):
                raise ValueError
            before = len(refs)
            for sid in sorted(ids - refs.keys()):
                digits = UUID(sid).hex
                for size in range(8, 33, 2):
                    ref = "secret:" + digits[:size]
                    if ref not in used:
                        refs[sid] = ref
                        used.add(ref)
                        break
            if len(refs) != before:
                _write_private(path, refs)
            return refs
        except (OSError, ValueError, TypeError, AttributeError):
            raise Unavailable("Cannot read or save secret references. Check bitwarden-references.json.") from None


class Access:
    on_request = staticmethod(lambda: None)  # called when a key asks for something it wasn't already waiting for

    def __init__(self, provider, path, keys):
        self.provider, self.path, self.keys = provider, path, keys
        self.lock = threading.Lock()
        self._editor_key = secrets.token_bytes(32)  # never send a hash of the stored credential to the browser
        self.proposals = {}  # Never serialize proposed credentials into the ACL, notes or audit log.
        self.refused = {}  # (key, secret) -> when the owner said no to a request, until the key has heard it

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

    @staticmethod
    def _timed(grant):
        """A grant as its agent sees it: with the time left, which it can't work out from "until" without a clock."""
        if not grant:
            return {}
        until = grant.get("until")
        return {**grant, "expires_in_minutes": max(0, int(until - time.time()) // 60) if until else None}

    @staticmethod
    def _folder_name(name):
        name = name.strip()
        if not name or len(name) > 80 or not name.isprintable():
            raise Refused("Use a folder name of 1–80 characters")
        return name

    @staticmethod
    def _find_folder(state, name):
        return next((k for k, v in state.items() if k.startswith("folder:") and v["name"].casefold() == name.casefold()), None)

    def _may_add_to(self, state, grant, key, name):
        """May this key, holding this creation grant, add a secret to the folder with this name? Yes if the owner approved
        the folder, if the key can write to it, or if it's new and the grant isn't for a single secret."""
        if grant.get("folder", "").casefold() == name.casefold():
            return True
        fid = self._find_folder(state, name)
        return self._grant(state[fid], key).get("mode") == "write" if fid else not grant.get("once")

    @staticmethod
    def _prefix(folder, name):
        # Reserve the first slash. A leading slash quotes a loose name that itself contains a slash.
        if folder:
            return folder.replace("%", "%25").replace("/", "%2F") + "/"
        return "/" if "/" in name else ""

    @classmethod
    def _stored(cls, state, folder, name):
        if not state.get("naming", {}).get("enabled"):
            return name
        key = cls._prefix(folder, name) + name
        if len(key) > 500:
            raise Refused("The Bitwarden name with its folder is too long. Shorten the name first.")
        return key

    @classmethod
    def _display(cls, state, sid, raw):
        naming = state.get("naming", {})
        pending = naming.get("pending", {}).get(sid)
        if pending:
            try:
                return raw[pending[cls.revision(raw)]:]
            except KeyError:
                raise Unavailable("A key changed in Bitwarden during sync. Restore its previous name before retrying.") from None
        paused = state.get(sid, {}).get("edit_pending")
        if paused and (prefix := paused["prefixes"].get(cls.revision(raw))) is not None:
            return raw[prefix:]
        if not naming.get("enabled"):
            return raw
        folder = state.get(state.get(sid, {}).get("folder"), {}).get("name", "")
        prefix = cls._prefix(folder, raw)
        return raw.removeprefix(prefix)

    @classmethod
    def _restore(cls, state, names):
        # Only restore into a clean project. A Bitwarden key must never select an existing grant.
        if state:
            raise ValueError("Restore requires a project without local permissions or folders.")
        for sid, raw in names.items():
            head, sep, leaf = raw.partition("/")
            if not sep or not head:
                continue
            folder = cls._folder_name(head.replace("%2F", "/").replace("%25", "%"))
            if not leaf.strip() or cls._prefix(folder, leaf) + leaf != raw:
                raise ValueError("Check the folder prefixes in Bitwarden before restoring.")
            fid = cls._find_folder(state, folder) or f"folder:{uuid4()}"
            if state.setdefault(fid, {"name": folder})["name"] != folder:
                raise ValueError("Two Bitwarden folders differ only in case.")
            state[sid] = {"folder": fid}
        state["naming"] = {"enabled": True}

    def _sync_names(self, before, after, names, ids, preview=False):
        changes = {}
        for sid in ids:
            raw = names[sid]
            folder = after.get(after.get(sid, {}).get("folder"), {}).get("name", "")
            leaf = self._display(before, sid, raw)
            target = self._stored(after, folder, leaf)
            if target != raw:
                changes[sid] = (raw, target)
        if preview:
            return len(changes)
        if changes:
            # Keep old permissions until the whole batch succeeds. A lost reply is recoverable
            # even if a name already looked like a prefix. Never persist secret keys or values.
            pending = before.setdefault("naming", {}).setdefault("pending", {})
            for sid, (raw, target) in changes.items():
                leaf = self._display(before, sid, raw)
                pending[sid] = {self.revision(raw): len(raw) - len(leaf), self.revision(target): len(target) - len(leaf)}
            _write_private(self.path, before)
            remote(self.provider.rename, changes)
        _write_private(self.path, after)
        return len(changes)

    def naming(self, action, revision, *, preview=False):
        with self.lock:
            before = self._state()
            if revision != self.revision(before):
                raise ValueError("Permissions changed. Refresh and try again.")
            names = remote(self.provider.catalog)
            state = deepcopy(before)
            if action == "restore":
                self._restore(state, names)
                if not preview:
                    _write_private(self.path, state)
                return sum("folder" in r for r in state.values())
            if action not in ("enable", "disable"):
                raise ValueError("Unknown naming option")
            if any(before.get(sid, {}).get("edit_pending") for sid in names):
                raise ValueError("Review interrupted secret edits before syncing Bitwarden names.")
            state["naming"] = {"enabled": action == "enable"}
            return self._sync_names(before, state, names, names, preview)

    def folder(self, action, fid="", name="", ids=(), revision=""):
        with self.lock:
            before = self._state()
            if revision != self.revision(before):
                raise ValueError("Permissions changed. Refresh and try again.")
            if before.get("naming", {}).get("pending"):
                raise ValueError("Finish syncing Bitwarden names on the Secrets page first.")
            state = deepcopy(before)
            if action != "new" and not (action == "move" and not fid):
                if not fid.startswith("folder:") or fid not in state:
                    raise ValueError("Unknown folder")
            affected = {sid for sid, row in state.items() if fid and row.get("folder") == fid}
            if action in ("new", "rename"):
                name = self._folder_name(name)
                if action == "new":
                    fid = f"folder:{uuid4()}"
                    affected.clear()
                if self._find_folder({k: v for k, v in state.items() if k != fid}, name):
                    raise ValueError("Folder name already in use")
                state.setdefault(fid, {})["name"] = name
            elif action == "delete":
                del state[fid]
                for sid in affected:
                    del state[sid]["folder"]
            elif action == "move":
                affected = set(ids)
                if not affected:
                    raise ValueError("Refresh the secrets list")
                for sid in affected:
                    state.setdefault(sid, {})["folder"] = fid
            if any(before.get(sid, {}).get("edit_pending") for sid in affected):
                raise ValueError("Review the interrupted secret edit before changing its folder.")
            self._resolve_requests(state, affected)
            sync = affected and before.get("naming", {}).get("enabled")
            if sync or action == "move":
                names = remote(self.provider.catalog)
                if action == "move" and not affected <= names.keys():
                    raise ValueError("Refresh the secrets list")
            if sync:
                self._sync_names(before, state, names, affected & names.keys())
            else:
                _write_private(self.path, state)
            return fid

    @staticmethod
    def _clean_username(username):
        username = username.strip()
        if len(username) > 256 or not username.isprintable():
            raise Refused("Use a username of up to 256 characters on one line")
        return username

    def username(self, sid, username=None):
        """For the owner: the username stored with a secret, after setting it unless it is None. Never the value."""
        if username is not None:
            username = self._clean_username(username)
        with self.lock:
            if username is None:
                return remote(self.provider.perform, "read", sid, None, "").get("username", "")
            remote(self.provider.perform, "update", sid, None, "", username)
            return username

    @staticmethod
    def _check(value, name=None):
        if not value or len(value) > 16384:
            raise ValueError("Supply a nonempty value up to 16384 characters")
        if name is not None and (not name.strip() or len(name) > 128):
            raise ValueError("Supply a name up to 128 characters")

    @staticmethod
    def _clean_purpose(text):
        text = text.strip()
        if len(text) > 256 or not text.isprintable():
            raise Refused("Use up to 256 characters on one line for the purpose")
        return text

    def set_purpose(self, sid, purpose, *, kid=None):
        purpose = self._clean_purpose(purpose)
        with self.lock:
            state = self._state()
            if kid is not None and self._effective(state, state.get(sid, {}), self._key(kid)).get("mode") != "write":
                raise PermissionError("Access denied")
            if sid not in remote(self.provider.catalog):
                raise Refused("Secret unavailable. Refresh and try again.")
            row = state.setdefault(sid, {})
            if purpose:
                row["purpose"] = purpose
            else:
                row.pop("purpose", None)
                if not row:
                    del state[sid]
            _write_private(self.path, state)

    def create(self, name, value, fid="", username="", purpose=""):
        """The owner adds a secret, in a folder or outside them. Only agents with access to that folder can use it."""
        self._check(value, name)
        username = self._clean_username(username)
        purpose = self._clean_purpose(purpose)
        with self.lock:
            state = self._state()
            if fid and (not fid.startswith("folder:") or fid not in state):
                raise ValueError("That folder is gone. Refresh and try again.")
            stored = self._stored(state, state.get(fid, {}).get("name", ""), name.strip())
            sid = remote(self.provider.perform, "create", "", value, stored, username)["id"]
            if fid:
                state.setdefault(sid, {})["folder"] = fid
            if purpose:
                state.setdefault(sid, {})["purpose"] = purpose
            if fid or purpose:
                _write_private(self.path, state)
            return sid

    def delete(self, ids):
        """The owner deletes secrets. Their access rules go too, so one restored in Bitwarden comes back with no agents."""
        with self.lock:
            gone = remote(self.provider.delete, ids)
            state = self._state()
            for sid in gone:
                state.pop(sid, None)
            _write_private(self.path, state)
            self._prune_proposals(state)
        return gone

    @staticmethod
    def revision(state):
        return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()

    @classmethod
    def _effective(cls, state, row, key):
        if row.get("edit_pending"):
            return {}
        direct = cls._grant(row, key)
        if direct:
            return {} if direct["mode"] == "block" else direct
        return cls._grant(state.get(row.get("folder"), {}), key)

    @staticmethod
    def _expired(state, row, key):
        """For a key without access: did it run out? Not if the owner took it away."""
        grants = [r.get("grants", {}).get(key["id"], {}) for r in (row, state.get(row.get("folder"), {}))]
        return grants[0].get("mode") != "block" and any(g.get("until") for g in grants)

    @staticmethod
    def _visible(state, row):
        """Requestable? The closest setting wins: the secret's own, then its folder's, then the one for everything ("all")."""
        return next((r["visible"] for r in (row, state.get(row.get("folder"), {}), state.get("all", {})) if "visible" in r), False)

    def expire_changes(self):
        with self.lock:
            if self.proposals:
                self._prune_proposals(self._state())

    def _prune_proposals(self, state, names=None):
        if not self.proposals:
            return
        keys = {k["id"]: k for k in self.keys.list()}
        for pid, p in list(self.proposals.items()):
            sid, kid = p["sid"], p["kid"]
            if (time.time() >= p["expires"] or kid not in keys or names is not None and sid not in names
                    or not self._effective(state, state.get(sid, {}), keys[kid])):
                del self.proposals[pid]

    def _fields(self, fields):
        if not fields or fields.keys() - {"name", "purpose", "username", "value"}:
            raise Refused("Propose a name, purpose, username or value.")
        fields = fields.copy()
        if "name" in fields:
            fields["name"] = fields["name"].strip()
            if not fields["name"] or len(fields["name"]) > 128 or not fields["name"].isprintable():
                raise Refused("Use a name of 1–128 characters on one line.")
        if "purpose" in fields:
            fields["purpose"] = self._clean_purpose(fields["purpose"])
        if "username" in fields:
            fields["username"] = self._clean_username(fields["username"])
        if "value" in fields:
            self._check(fields["value"])
        return fields

    @classmethod
    def key_revision(cls, keys):
        # Agent names and access flags affect the preview. last_used changes on every call.
        return cls.revision([(k["id"], k["name"], k["readonly"], k["review"]) for k in keys])

    def edit(self, sid, revision=None, changes=None, catalog_revision=None, key_revision=None):
        """Owner card. Check both the provider record and the permissions shown during a move."""
        with self.lock:
            state = self._state()
            if state.get("naming", {}).get("pending"):
                raise Refused("Finish syncing Bitwarden names before editing.")
            acl = self.revision(state)
            stale = "The secret or permissions changed. Reload and check before saving."
            rev, raw, username = remote(self.provider.review, sid)
            keys = self.key_revision(self.keys.list())
            if (catalog_revision is not None and catalog_revision != acl) or (key_revision is not None and key_revision != keys):
                raise EditConflict(stale)
            token = hmac.new(self._editor_key, f"{sid}:{rev}:{acl}:{keys}".encode(), "sha256").hexdigest()
            row = state.get(sid, {})
            name = self._display(state, sid, raw)
            current = dict(name=name, username=username, folder=row.get("folder", ""), purpose=row.get("purpose", ""))
            if changes is None:
                if row.get("edit_pending"):
                    current["pending_folder"] = row["edit_pending"]["folder"]
                return {**current, "revision": token}
            if revision != token:
                raise EditConflict(stale)

            fields = changes.copy()
            folder = fields.pop("folder", current["folder"])
            if folder and (not folder.startswith("folder:") or folder not in state):
                raise Refused("That folder is gone. Reload the secret.")
            fields = self._fields(fields) if fields else {}
            moving = folder != current["folder"]
            after = deepcopy(state)
            updated = after.setdefault(sid, {})
            recovering = updated.pop("edit_pending", None)
            if recovering and "folder" not in changes:
                raise Refused("Confirm the folder before resuming access.")
            if moving:
                updated["folder"] = folder
            if "purpose" in fields:
                purpose = fields.pop("purpose")
                if purpose:
                    updated["purpose"] = purpose
                else:
                    updated.pop("purpose", None)
            if moving or recovering:
                self._resolve_requests(after, [sid])
            leaf = fields.pop("name", name)
            if moving or recovering or leaf != name:
                target = self._stored(state, state.get(folder, {}).get("name", ""), leaf)
                if target != raw:
                    fields["name"] = target

            # A remote update and local move cannot be one transaction. Pause reads before
            # sending a new credential so a lost response cannot expose it to the old folder.
            staged = (moving or bool(recovering)) and bool(fields)
            if staged:
                target = fields.get("name", raw)
                paused = deepcopy(state)
                prefixes = {self.revision(raw): len(raw) - len(name), self.revision(target): len(target) - len(leaf)}
                paused.setdefault(sid, {})["edit_pending"] = {"folder": folder, "prefixes": prefixes}
                _write_private(self.path, paused)
            if fields:
                try:
                    saved = remote(self.provider.review, sid, rev, fields)
                except Unavailable:
                    if staged or recovering:
                        raise EditConflict("Bitwarden did not confirm the update. Access is paused. Reload and verify the folder and value before resuming.") from None
                    raise EditConflict("Bitwarden did not confirm the update. Check the secret before retrying.") from None
                if not saved:
                    if staged:
                        _write_private(self.path, state)
                    raise EditConflict(stale)
            if moving or recovering or "purpose" in changes:
                try:
                    _write_private(self.path, after)
                except OSError:
                    if staged or recovering:
                        raise EditConflict("Local save failed. Agent access is paused. Check storage, then reload and verify the secret.") from None
                    if fields:
                        raise EditConflict("Bitwarden updated, but the purpose could not be saved. Check storage and reload.") from None
                    raise
                self._prune_proposals(after)
            return {"ok": True}

    def propose_change(self, kid, sid, fields, reason):
        fields = self._fields(fields)
        if len(reason) > 256 or not reason.isprintable():
            raise Refused("Use a reason of up to 256 characters on one line.")
        with self.lock:
            state = self._state()
            row = state.get(sid, {})
            if not self._effective(state, row, self._key(kid)):
                raise PermissionError("Access denied")
            self._prune_proposals(state)
            if any(p["kid"] == kid and p["sid"] == sid for p in self.proposals.values()):
                raise Refused("You already have a change waiting for this secret.")
            if len(self.proposals) >= 256:
                raise Refused("The Inbox is full. Try later.")
            rev, raw, user = remote(self.provider.review, sid)
            pid = str(uuid4())
            self.proposals[pid] = dict(kid=kid, sid=sid, fields=fields, reason=reason, expires=int(time.time()) + 3600,
                                       revision=rev, name=self._display(state, sid, raw), purpose=row.get("purpose", ""),
                                       folder=row.get("folder"), username=user if "username" in fields else "")
            self.on_request()
            return {"pending": True, "expires": self.proposals[pid]["expires"],
                    "message": "Waiting for owner review. Expires in one hour or on restart. Do not resubmit."}

    def review_change(self, pid, action, edits=None):
        with self.lock:
            state = self._state()
            self._prune_proposals(state)
            p = self.proposals.get(pid)
            if not p:
                raise Refused("This proposal is no longer available. Refresh the Inbox.")
            sid = p["sid"]
            if action == "review":
                return {k: p[k] for k in ("sid", "kid", "name", "purpose", "username", "reason", "fields", "expires")}
            if action == "approve":
                edits = edits or {}
                if edits.keys() - p["fields"].keys():
                    raise Refused("Only proposed fields can be edited.")
                fields = self._fields(p["fields"] | edits)
                row = state.get(sid, {})
                if state.get("naming", {}).get("pending"):
                    raise Refused("Finish syncing Bitwarden names before approving.")
                if row.get("purpose", "") != p["purpose"] or row.get("folder") != p["folder"]:
                    raise Refused("The secret changed. Reject this proposal and request a fresh one.")
                if "name" in fields:
                    fields["name"] = self._stored(state, state.get(row.get("folder"), {}).get("name", ""), fields["name"])
                purpose = fields.pop("purpose", None)
                if not remote(self.provider.review, sid, p["revision"], fields):
                    raise Refused("The secret changed. Reject this proposal and request a fresh one.")
                if purpose is not None:
                    if purpose:
                        state.setdefault(sid, {})["purpose"] = purpose
                    else:
                        row.pop("purpose", None)
                    try:
                        _write_private(self.path, state)
                    except OSError:
                        if fields:
                            del self.proposals[pid]
                            raise Refused("Bitwarden updated but Purpose could not be saved. Check storage and edit Purpose separately.") from None
                        raise Refused("Purpose could not be saved. Check storage and try again.") from None
            elif action != "reject":
                raise Refused("Unknown decision.")
            del self.proposals[pid]
            return {"sid": sid, "kid": p["kid"]}

    def _resolve_requests(self, state, ids):
        """A folder grant or move may answer pending requests on its children."""
        keys = {k["id"]: k for k in self.keys.list()}
        resolved = False
        for sid in ids:
            row = state[sid]
            requests = row.get("requests", {})
            for kid, wanted in list(requests.items()):
                if kid in keys and self._effective(state, row, keys[kid]).get("mode") in (wanted, "write"):
                    del requests[kid]
                    resolved = True
        return resolved

    def pending(self):
        return self.pending_status()["count"]

    def pending_status(self):
        """How many requests wait for the owner. Local only: polled every minute, so it never calls Bitwarden."""
        known = {k["id"] for k in self.keys.list()}
        with self.lock:
            state = self._state()
            self._prune_proposals(state)
            requests = {sid: {k: q for k, q in row["requests"].items() if k in known}
                        for sid, row in state.items() if row.get("requests")}
            return {"count": len(self.proposals) + sum(map(len, requests.values())),
                    "revision": self.revision([requests, sorted(self.proposals)])}

    def catalog(self, kid=None):
        if kid is not None:
            self._key(kid)
        with self.lock:
            state = self._state()
            names = {sid: self._display(state, sid, raw) for sid, raw in remote(self.provider.catalog).items()}
            refs = _references(self.path.with_name("bitwarden-references.json"), names.keys())
            if kid is None:
                gone = [r for sid, r in state.items() if r.get("requests") and sid != "create" and sid not in names]
                for row in gone:  # deleted in Bitwarden
                    del row["requests"]
                # Also reconcile requests left over from before folder grants cleared them.
                pending = [sid for sid in names if state.get(sid, {}).get("requests")]
                if (pending and self._resolve_requests(state, pending)) or gone:
                    _write_private(self.path, state)
                create = {"id": "create", "name": "Create new secrets", **state.get("create", {}), "all": bool(state.get("all", {}).get("visible"))}
                folders = [{"id": fid, **r} for fid, r in state.items() if fid.startswith("folder:")]
                naming = state.get("naming", {})
                create["prefixes"] = bool(naming.get("enabled"))
                create["unfinished"] = bool(naming.get("pending"))
                create["can_restore"] = not state and any("/" in n for n in names.values())
                create["revision"] = self.revision(state)
                self._prune_proposals(state, names)
                rows = {sid: {"id": sid, "name": name, "reference": refs[sid], **state.get(sid, {})} for sid, name in names.items()}
                for row in rows.values():
                    if row.get("edit_pending"):
                        row["edit_pending"] = True
                for pid, p in self.proposals.items():
                    rows[p["sid"]].setdefault("changes", []).append({"id": pid, "kid": p["kid"], "fields": list(p["fields"])})
                return [create, *folders, *rows.values()]
            key = self._key(kid)
            result = []
            for sid, name in names.items():
                row = state.get(sid, {})
                grant = self._effective(state, row, key)
                if not row.get("edit_pending") and (grant or self._visible(state, row)):
                    folder = state.get(row.get("folder"), {}).get("name") if grant else None
                    result.append({"id": sid, "name": name, "reference": refs[sid], "mode": "request", **self._timed(grant), **({"folder": folder} if folder else {}),
                                   **({"purpose": row["purpose"]} if row.get("purpose") else {}),
                                   "pending": row.get("requests", {}).get(kid)})
            return result

    def resolve_secret(self, kid, identifier):
        """Only exact, visible references resolve. Grant checks still run on the UUID."""
        if re.fullmatch(r"secret:(?:[0-9a-f]{2}){4,16}", identifier, re.I):
            for row in self.catalog(kid):
                if row["reference"] == identifier.lower():
                    return row["id"]
            raise Refused("Secret reference unavailable. Check list_secrets for a current reference.")
        return str(UUID(identifier))

    def folders(self, kid):
        """The folders this key has access to, also the empty ones."""
        key = self._key(kid)
        with self.lock:
            return [{"folder": r["name"], **self._timed(g)} for fid, r in self._state().items() if fid.startswith("folder:") and (g := self._grant(r, key))]

    def set_access(self, sid, kid, mode, minutes, folder="", folder_mode="write", asked="", keep_expiry=None):
        """folder: with a creation grant, the folder the owner approved adding to (by name: it may not exist yet).
        folder_mode: the key's access to that folder if creating a secret makes it (read, write or none).
        asked: an answer from a popup, which may be old: refused unless this is still what the key is waiting for."""
        extra = {"folder": self._folder_name(folder), "folder_mode": folder_mode} if folder and sid == "create" else {}
        is_folder = sid.startswith("folder:")
        if not is_folder and mode not in ("hide", "deny", "dismiss", "block", "inherit") and sid not in ("create", "all") and sid not in remote(self.provider.catalog):
            raise ValueError("Refresh the secret list")
        with self.lock:
            state = self._state()
            if is_folder and (sid not in state or mode not in ("read", "write", "deny", "show", "hide")):
                raise ValueError("Invalid folder permission")
            if sid == "all" and mode not in ("show", "hide"):
                raise ValueError("Invalid permission")
            if sid == "create" and mode in ("block", "inherit"):
                raise ValueError("Invalid permission")
            row = state.setdefault(sid, {})
            if asked and (row.get("requests", {}).get(kid) != asked or row.get("grants", {}).get(kid)):
                raise ValueError("That request was already answered or has changed")
            if mode in ("show", "hide"):
                if sid == "create":
                    raise ValueError("Invalid permission")
                before = [r for r in state.values() if self._visible(state, r)]
                row.pop("visible", None)
                if self._visible(state, row) != (mode == "show"):  # the same as what it's in: nothing to store, so it follows along
                    row["visible"] = mode == "show"
                for r in before:  # no longer requestable: drop what was asked. "create" is never on or off here
                    if r is not state.get("create") and not self._visible(state, r):
                        r.pop("requests", None)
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
                    grants[kid] = {"mode": "write", "once": True, "until": int(time.time()) + 3600, **extra}
                elif mode in ("read", "write"):
                    if keep_expiry is not None:
                        source = sid if self._grant(row, key) else row.get("folder")
                        old = state.get(source, {}).get("grants", {}).get(kid)
                        if not self._effective(state, row, key) or not old or keep_expiry != {
                                "source": source, "mode": old["mode"], "until": old.get("until")}:
                            raise Refused("Access changed or expired. Refresh and try again.")
                        until = old.get("until")
                    else:
                        until = int(time.time()) + minutes * 60 if minutes else None
                    grants[kid] = {"mode": mode, "until": until, **extra}
                asked = row.setdefault("requests", {}).pop(kid, None)
                if asked and mode not in ("write", "once", asked):
                    self.refused[kid, sid] = time.time()
            if is_folder and mode in ("read", "write"):
                self._resolve_requests(state, [s for s, r in state.items() if r.get("folder") == sid])
            _write_private(self.path, state)
            self._prune_proposals(state)

    def waiting(self, kid, sid):
        """Whether a key's request still waits for the owner. Local only, so it can be polled."""
        with self.lock:
            return kid in self._state().get(sid, {}).get("requests", {})

    def _ask(self, state, sid, kid, what, grant):
        row = state[sid]
        if time.time() - self.refused.pop((kid, sid), 0) < 600:  # an agent that waits hears no once, instead of asking again
            return {"granted": False, **self._timed(grant), "message": "The owner answered, but didn't give this access."
                    " Don't ask again unless the user tells you to."}
        waiting = row.setdefault("requests", {})
        if waiting.get(kid) != what:  # agents repeat a request to see if it was answered
            waiting[kid] = what
            _write_private(self.path, state)
            self.on_request()
        return {"pending": True}

    def call(self, kid, action, sid, *, mode="", value="", name="", folder="", username=None, purpose=""):
        folder = self._folder_name(folder) if folder.strip() else ""
        with self.lock:
            key = self._key(kid)
            state = self._state()
            row = state.setdefault(sid, {})
            if row.get("edit_pending"):
                raise PermissionError("Access denied")
            grant = self._effective(state, row, key)
            if action == "request_create":
                if key["readonly"] or key["review"]:
                    raise PermissionError("Creation requires a direct writer")
                if grant and (not folder or self._may_add_to(state, grant, key, folder)):
                    return {"granted": True, **self._timed(grant)}
                return self._ask(state, sid, kid, {"folder": folder} if folder else "create", grant)
            if action == "request":
                if not row and self._visible(state, row) and sid not in remote(self.provider.catalog):
                    raise PermissionError("Access denied")  # everything is requestable, but this isn't a secret
                if not (self._visible(state, row) or grant) or mode == "write" and (key["readonly"] or key["review"]):
                    raise PermissionError("Access denied")
                if grant and mode in ("read", grant["mode"]):
                    return {"granted": True, **self._timed(grant), "message": "You already have this access. The owner was not asked again."}
                return self._ask(state, sid, kid, mode, grant)
            if not grant and self._expired(state, row, key):
                raise Refused("Your permission to add secrets has expired. Call request_create_secret to ask again." if action == "create"
                              else "Your access to this secret has expired. Call request_secret to ask again." if self._visible(state, row)
                              else "Your access to this secret has expired, and it can't be requested. Ask the owner.")
            if not grant or (action != "read" and (grant["mode"] != "write" or key["readonly"] or key["review"])):
                raise PermissionError("Access denied")
            if action != "read":
                self._check(value, name if action == "create" else None)
                username = None if username is None else self._clean_username(username)
            if action == "create":
                purpose = self._clean_purpose(purpose)
            if action == "create" and grant.get("once"):
                folder = folder or grant.get("folder", "")  # one secret, where the owner approved it
            if folder and not self._may_add_to(state, grant, key, folder):
                raise Refused("You can't add to that folder yet. Call request_create_secret with the same folder to ask the owner.")
            if action == "create":
                canonical = state.get(self._find_folder(state, folder), {}).get("name", folder)
                name = self._stored(state, canonical, name.strip())
            if grant.get("once"):
                # Consume before sending. A lost response may still mean Bitwarden created the secret.
                del row["grants"][kid]
                _write_private(self.path, state)
            result = remote(self.provider.perform, action, sid, value, name, username)
            if folder:  # only now, so a failed create leaves no empty folder
                fid = self._find_folder(state, folder)
                if not fid:
                    fid, approved = f"folder:{uuid4()}", grant.get("folder", "").casefold() == folder.casefold()
                    access = grant.get("folder_mode", "write") if approved else "write"
                    state[fid] = {"name": folder, "grants": {} if access == "none" else {kid: {"mode": access, "until": None}}}
                state.setdefault(result["id"], {})["folder"] = fid
                result["folder"] = state[fid]["name"]
            if action == "create" and purpose:
                state.setdefault(result["id"], {})["purpose"] = purpose
            if action == "create" and (folder or purpose):
                _write_private(self.path, state)
            if action == "read":
                result["expires_in_minutes"] = self._timed(grant)["expires_in_minutes"]
            return result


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
