"""Saved local-chat conversations: one JSON file each under FILES_DIR/chats (outside both vaults and git, because a
chat can quote the private vault). Archiving turns one into a Markdown transcript in the PRIVATE vault, chats/."""
import json
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from .auth import _write_private
from .vault import Vault

ID = re.compile(r"[a-zA-Z0-9-]{8,64}")
ROLE = re.compile(r"^(\\*)(\*\*(?:You|Assistant)\*\*$|Sources: )", re.M)  # transcript structure lines; "\" escapes them in a message


def _load(p: Path) -> dict | None:
    """A saved chat, or None if the file is not valid chat JSON (a broken file must not break the chat list)."""
    try:
        c = json.loads(p.read_text())
    except (ValueError, OSError):
        return None
    return c if isinstance(c, dict) else None


def _sources(x) -> list[dict]:
    return [{k: s[k] for k in ("n", "side", "path", "title", "heading", "source", "snippet") if k in s}
            for s in (x if isinstance(x, list) else []) if isinstance(s, dict)][:100]



def _scope(x) -> dict | None:
    """{side, folder} a chat is limited to (from the folder view), or None."""
    if isinstance(x, dict) and x.get("side") in ("mcp", "private") and isinstance(x.get("folder", ""), str):
        return {"side": x["side"], "folder": x.get("folder", "")[:500]}
    return None

def _stale(c: dict, cutoff: float) -> bool:
    return not c.get("pinned") and isinstance(c.get("updated"), int) and c["updated"] < cutoff


class Chats:
    def __init__(self, root: Path):
        self.root, self.lock = root, threading.Lock()

    def _p(self, cid: str) -> Path:
        if not ID.fullmatch(cid):
            raise ValueError("bad chat id")
        return self.root / f"{cid}.json"

    def list(self) -> list[dict]:
        out = []
        for p in self.root.glob("*.json"):
            if (c := _load(p)) is None:
                continue
            out.append({k: c.get(k) for k in ("id", "title", "pinned", "updated", "model")})
        return sorted(out, key=lambda c: (not c["pinned"], -(c["updated"] if isinstance(c["updated"], int) else 0)))

    def get(self, cid: str) -> dict:
        p = self._p(cid)
        if not p.exists():
            raise FileNotFoundError(cid)
        if (c := _load(p)) is None:
            raise ValueError(f"saved chat {cid} is damaged")
        return c

    def save(self, cid: str, data: dict) -> dict:
        p = self._p(cid)
        with self.lock:
            old = (_load(p) if p.exists() else None) or {"id": cid, "created": int(time.time()), "pinned": False}
            given = data.get("messages", old.get("messages", []))
            model = data.get("model", old.get("model"))
            msgs = [{"role": m["role"], "content": str(m.get("content", "")), "sources": _sources(m.get("sources")),
                     "proposals": [{"id": str(x.get("id", ""))[:40], "target": str(x.get("target", ""))[:300],
                                    "status": str(x.get("status") or "")[:20]}
                                   for x in (m.get("proposals") or []) if isinstance(x, dict)][:20]}
                    for m in (given if isinstance(given, list) else []) if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
            first = next((m["content"] for m in msgs if m["role"] == "user"), "New chat")
            c = {**old, "messages": msgs, "updated": int(time.time()),
                 "title": str(data.get("title") or old.get("title") or " ".join(first.split())[:60]).strip()[:200] or "New chat",
                 "pinned": bool(data.get("pinned", old.get("pinned"))), "model": str(model)[:200] if model else None,
                 "ctx": int(data.get("ctx", old.get("ctx")) or 0), "scope": _scope(data.get("scope", old.get("scope")))}
            _write_private(p, c)  # 0600 before any content is written: a chat can quote private notes
        return {k: c[k] for k in ("id", "title", "pinned", "updated", "model")}

    def delete(self, cid: str):
        self._p(cid).unlink(missing_ok=False)

    def stale(self, days: int) -> list[str]:
        """Ids of unpinned chats untouched for `days` days: archived on their own so the list stays short."""
        cutoff = time.time() - days * 86400
        return [c["id"] for p in self.root.glob("*.json") if (c := _load(p)) and isinstance(c.get("id"), str)
                and _stale(c, cutoff)]

    def autotitle(self, cid: str, title: str) -> dict | None:
        """Set a model-made title, unless the owner renamed the chat meanwhile (its title is still the first question)."""
        with self.lock:
            c = self.get(cid)
            first = next((m["content"] for m in c.get("messages", []) if m.get("role") == "user"), "New chat")
            if not title or c.get("title") != (" ".join(first.split())[:60].strip()[:200] or "New chat"):
                return None
            c["title"] = title[:200]
            _write_private(self._p(cid), c)
        return {k: c.get(k) for k in ("id", "title", "pinned", "updated", "model")}

    def archive(self, cid: str, private: Vault, *, stale_days: int | None = None) -> str | None:
        """Archive the saved snapshot. Skip automatic archiving if the chat became active or pinned."""
        c = self.get(cid)
        if stale_days is not None and not _stale(c, time.time() - stale_days * 86400):
            return None
        day = datetime.fromtimestamp(c.get("created") or time.time()).date().isoformat()
        slug = re.sub(r"[^\w]+", "-", c["title"].lower()).strip("-")[:50] or "chat"
        path, i = f"chats/{day}-{slug}.md", 2
        while private.safe_path(path).exists():
            path, i = f"chats/{day}-{slug}-{i}.md", i + 1
        lines = ["---", f"created: {day}", "tags: [chat]", f"model: {c.get('model') or 'default'}", "---", "",
                 f"# {c['title']}", ""]
        if c.get("scope"):
            lines.insert(4, "scope: " + json.dumps(c["scope"], ensure_ascii=False))
        for m in c["messages"]:
            lines += [f"**{'You' if m['role'] == 'user' else 'Assistant'}**", "", ROLE.sub(r"\\\1\2", m["content"].strip()), ""]
            refs = {}  # one link per note, with the [n] numbers the answer cites it by
            for s in m.get("sources") or []:
                target = s["path"] if s["path"].startswith("files/") else s["path"].removesuffix(".md")
                ref = f"[[{target}]]" + (" (private)" if s.get("side") == "private" else "")
                refs.setdefault(ref, []).append(str(s.get("n", "")))
            if refs:
                lines += ["Sources: " + ", ".join(f"{r} [{','.join(n for n in ns if n)}]" for r, ns in refs.items()), ""]
        private.write(path, "\n".join(lines).rstrip() + "\n", "owner (web UI)", base_revision="")
        # A save may finish while the vault writes and indexes the transcript. Compare the
        # complete snapshot (updated has only second precision) under the same lock as save.
        with self.lock:
            if _load(self._p(cid)) == c:
                self.delete(cid)
        return path

    def restore(self, path: str, private: Vault) -> str:
        """Reopen an archived transcript (private/chats/*.md) as a saved chat and remove the note. Returns the chat id."""
        path = private.canon(path)  # "chats/../x.md" is x.md
        if not (path.startswith("chats/") and path.endswith(".md")):
            raise ValueError("only notes in private/chats/ can be reopened as chats")
        text = private.read(path).replace("\r\n", "\n")  # a transcript edited on Windows (CRLF) parses the same
        meta, body = {}, text
        if text.startswith("---\n") and (end := text.find("\n---", 4)) > 0:
            meta = dict(l.split(": ", 1) for l in text[4:end].splitlines() if ": " in l)
            body = text[end + 4:]
        title = (re.search(r"^# (.+)$", body, re.M) or [None, path.split("/")[-1][:-3]])[1].strip()
        msgs = []
        for role, chunk in re.findall(r"^\*\*(You|Assistant)\*\*\n(.*?)(?=^\*\*(?:You|Assistant)\*\*$|\Z)", body, re.M | re.S):
            sources, src = [], re.search(r"^Sources: (.+)\s*\Z", chunk, re.M)
            if src:
                chunk = chunk[:src.start()]
                for p, priv, ns in re.findall(r"\[\[(.+?)\]\]( \(private\))?(?: \[([\d,]*)\])?", src[1]):
                    source = "file" if p.startswith("files/") else "attachment" if private.is_pdf(p) else None
                    for n in (ns.split(",") if ns else [""]):
                        sources.append({"n": int(n) if n else len(sources) + 1, "side": "private" if priv else "mcp",
                                        "path": p if source else p + ".md", **({"source": source} if source else {})})
            msgs.append({"role": "user" if role == "You" else "assistant", "content": ROLE.sub(lambda m: m[1][1:] + m[2], chunk.strip()),
                         "sources": sources})
        if not msgs:
            raise ValueError("no conversation found in this note")
        cid = uuid.uuid4().hex
        try:
            created = int(datetime.fromisoformat(meta.get("created", "")).timestamp())
        except ValueError:
            created = int(time.time())
        model = meta.get("model")
        scope = _scope(json.loads(meta["scope"])) if "scope" in meta else None
        if "scope" in meta and not scope:
            raise ValueError("Invalid archived chat scope. Check the transcript before restoring.")
        with self.lock:
            _write_private(self._p(cid), {"id": cid, "created": created, "pinned": False})
        self.save(cid, {"messages": msgs, "title": title, "scope": scope, "model": None if model in (None, "default") else model})
        # Keep a transcript edited while the restored chat was being saved.
        with private.lock:
            if private.safe_path(path).is_file() and private.read(path) == text:
                private.delete(path, "owner (web UI)")
        return cid
