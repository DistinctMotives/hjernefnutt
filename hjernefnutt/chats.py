"""Saved local-chat conversations: one JSON file each under FILES_DIR/chats (outside both vaults and git, because a
chat can quote the private vault). Archiving turns one into a Markdown transcript in the PRIVATE vault, chats/."""
import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from .vault import Vault

ID = re.compile(r"[a-zA-Z0-9-]{8,64}")



def _scope(x) -> dict | None:
    """{side, folder} a chat is limited to (from the folder view), or None."""
    if isinstance(x, dict) and x.get("side") in ("mcp", "private") and isinstance(x.get("folder", ""), str):
        return {"side": x["side"], "folder": x.get("folder", "")[:500]}
    return None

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
            c = json.loads(p.read_text())
            out.append({k: c.get(k) for k in ("id", "title", "pinned", "updated", "model")})
        return sorted(out, key=lambda c: (not c["pinned"], -(c["updated"] or 0)))

    def get(self, cid: str) -> dict:
        p = self._p(cid)
        if not p.exists():
            raise FileNotFoundError(cid)
        return json.loads(p.read_text())

    def save(self, cid: str, data: dict) -> dict:
        p = self._p(cid)
        with self.lock:
            old = json.loads(p.read_text()) if p.exists() else {"id": cid, "created": int(time.time()), "pinned": False}
            msgs = [{"role": m["role"], "content": str(m.get("content", "")), "sources": m.get("sources") or [],
                     "proposals": [{"id": str(x.get("id", ""))[:40], "target": str(x.get("target", ""))[:300],
                                    "status": str(x.get("status") or "")[:20]}
                                   for x in (m.get("proposals") or []) if isinstance(x, dict)][:20]}
                    for m in data.get("messages", old.get("messages", [])) if m.get("role") in ("user", "assistant")]
            first = next((m["content"] for m in msgs if m["role"] == "user"), "New chat")
            c = {**old, "messages": msgs, "updated": int(time.time()),
                 "title": (data.get("title") or old.get("title") or " ".join(first.split())[:60]).strip() or "New chat",
                 "pinned": bool(data.get("pinned", old.get("pinned"))), "model": data.get("model", old.get("model")),
                 "ctx": int(data.get("ctx", old.get("ctx")) or 0), "scope": _scope(data.get("scope", old.get("scope")))}
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(c, ensure_ascii=False))
            tmp.chmod(0o600)
            tmp.replace(p)
        return {k: c[k] for k in ("id", "title", "pinned", "updated", "model")}

    def delete(self, cid: str):
        self._p(cid).unlink(missing_ok=False)

    def archive(self, cid: str, private: Vault) -> str:
        """Write the chat as private/chats/<date>-<slug>.md and drop the saved copy. Returns the note path."""
        c = self.get(cid)
        day = datetime.fromtimestamp(c.get("created") or time.time()).date().isoformat()
        slug = re.sub(r"[^\w]+", "-", c["title"].lower()).strip("-")[:50] or "chat"
        path, i = f"chats/{day}-{slug}.md", 2
        while private.safe_path(path).exists():
            path, i = f"chats/{day}-{slug}-{i}.md", i + 1
        lines = ["---", f"created: {day}", "tags: [chat]", f"model: {c.get('model') or 'default'}", "---", "",
                 f"# {c['title']}", ""]
        for m in c["messages"]:
            lines += [f"**{'You' if m['role'] == 'user' else 'Assistant'}**", "", m["content"].strip(), ""]
            refs = {}  # one link per note, with the [n] numbers the answer cites it by
            for s in m.get("sources") or []:
                ref = f"[[{s['path'].removesuffix('.md')}]]" + (" (private)" if s.get("side") == "private" else "")
                refs.setdefault(ref, []).append(str(s.get("n", "")))
            if refs:
                lines += ["Sources: " + ", ".join(f"{r} [{','.join(n for n in ns if n)}]" for r, ns in refs.items()), ""]
        private.write(path, "\n".join(lines).rstrip() + "\n", "owner (web UI)", base_revision="")
        self.delete(cid)
        return path

    def restore(self, path: str, private: Vault) -> str:
        """Reopen an archived transcript (private/chats/*.md) as a saved chat and remove the note. Returns the chat id."""
        if not (path.startswith("chats/") and path.endswith(".md")):
            raise ValueError("only notes in private/chats/ can be reopened as chats")
        text = private.read(path)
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
                    for n in (ns.split(",") if ns else [""]):
                        sources.append({"n": int(n) if n else len(sources) + 1, "side": "private" if priv else "mcp", "path": p + ".md"})
            msgs.append({"role": "user" if role == "You" else "assistant", "content": chunk.strip(), "sources": sources})
        if not msgs:
            raise ValueError("no conversation found in this note")
        cid = f"{int(time.time()):x}-{abs(hash(path)) % 16**8:08x}"
        try:
            created = int(datetime.fromisoformat(meta.get("created", "")).timestamp())
        except ValueError:
            created = int(time.time())
        self.root.mkdir(parents=True, exist_ok=True)
        model = meta.get("model")
        self._p(cid).write_text(json.dumps({"id": cid, "created": created, "pinned": False}))
        self.save(cid, {"messages": msgs, "title": title, "model": None if model in (None, "default") else model})
        private.delete(path, "owner (web UI)")
        return cid
