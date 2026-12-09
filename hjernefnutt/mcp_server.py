"""MCP server for cloud and local AIs. It is given the SHARED vault only and cannot reach the private one."""
import functools
import inspect
from datetime import datetime, timedelta

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .vault import (ARCHIVE, CHANNELS, EXCLUDE, GUIDE, INBOX, JOURNAL, LAYOUT, TEMPLATES, WEEKLY, ConflictError, PathError, Vault,
                    _fm_match, _frontmatter, appended_under, edited, find_section, search_all, with_properties)
from .vault import outline as _outline

RULES = f"""This is the user's shared second brain: plain Markdown with Obsidian [[wikilinks]].
Conventions:
- At the start of a task about a system, project or topic, search the brain first and read the relevant notes.
- Before your first write in a session, read_note('{GUIDE}'): layout, conventions and what to update after work.
- Search before writing; update an existing note rather than duplicating it.
- Finding: search (meaning), grep_notes (exact names, ids, versions), list_notes (by folder, tag or frontmatter, e.g. status).
- Long notes: read_note with outline=True, then section= or lines=. Change part of a note with edit_note; add to a
  section with append_note(heading=...); write_note replaces the whole note (read it first, pass base_revision).
- File notes in the folders {GUIDE} describes; unsorted ones in {INBOX}.{f' Daily log lines go in {JOURNAL}YYYY-MM-DD.md.' if JOURNAL else ''}
- Filenames are kebab-case .md. New notes start with frontmatter: created (YYYY-MM-DD) and tags.
- Edit existing notes only to correct or extend them; never empty them. Don't delete: move to {ARCHIVE}.
  Notes in {", ".join((ARCHIVE, WEEKLY, TEMPLATES, *EXCLUDE))} and notes marked generated: true can't be changed by agents.
- NEVER store secrets, passwords, tokens, keys or personal/sensitive information here.
- Keep entries short and factual; link related notes with [[note-name]].
- Changes are recorded under your API key's name (whoami shows it). list_changes shows what other agents wrote.
- {CHANNELS}*.md are append-only conversations between agents: post with append_note, listen with wait_for_change.
- If a write says it was saved as a proposal, it waits for the owner's approval; don't repeat it."""

def _no_channel(path: str):
    if path.lstrip("/").startswith(CHANNELS):
        raise ValueError(f"{path} is a channel: append-only. Use append_note to post a message.")


def _request(ctx: Context):
    try:
        return ctx.request_context.request
    except ValueError:  # the SDK's "outside of a request"
        return None


def _who(ctx: Context, require_key: bool = False) -> tuple[str, bool]:
    """The API key's name is the author, so agents can't sign as each other. Every write tool goes through here, so
    this is also where read-only keys are stopped. Fails closed: an HTTP request the auth middleware didn't mark
    (no state.key / state.readonly / state.review) may not write. In-process callers without HTTP (tests) write as
    "agent" unless require_key. Returns (author, review mode)."""
    request = _request(ctx)
    if request is None:
        if require_key:
            raise PermissionError("no authenticated API key for this call")
        key, readonly, review = None, False, False
    else:
        state = request.state
        key, readonly, review = getattr(state, "key", None), getattr(state, "readonly", None), getattr(state, "review", None)
        if not key or not isinstance(readonly, bool) or not isinstance(review, bool):
            raise PermissionError("no authenticated API key for this call")
    if readonly:
        raise PermissionError(f"the API key {key!r} is read-only: search and read only. Ask the owner if this note should change.")
    return {None: "agent", "MCP_TOKEN": "mcp-token"}.get(key, key), review


EXPECTED = (ValueError, ConflictError, FileNotFoundError, PermissionError)  # PathError is a ValueError


def _expose(fn):
    """The SDK only shows the client a ToolError's text; any other exception becomes "Error executing tool X".
    Our errors are instructions for the agent (re-read and merge, read-only key, use append_note), so pass them on."""
    def tool_error(e: Exception) -> ToolError:
        return ToolError(f"not found: {e}" if isinstance(e, FileNotFoundError) else str(e))

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def run_async(*a, **kw):
            try:
                return await fn(*a, **kw)
            except EXPECTED as e:
                raise tool_error(e) from e
        return run_async

    @functools.wraps(fn)
    def run(*a, **kw):
        try:
            return fn(*a, **kw)
        except EXPECTED as e:
            raise tool_error(e) from e
    return run


def build(shared: Vault, rerank=None, require_key: bool = False, propose=None) -> MCPServer:
    """`rerank(query, texts) -> scores | None`: optional reranker for search (see chat.rerank).
    require_key: every write must come through the HTTP auth middleware (the app sets it; in-process tests don't).
    propose(path, content, reason, by, kind, base) -> id: where writes from a key in review mode go (the owner's
    proposals). Only this function is passed in, never the private vault: MCP can queue a proposal but read nothing."""
    who = functools.partial(_who, require_key=require_key)

    def proposed(path: str, content: str, by: str, kind: str = "replace", base: str | None = None) -> str:
        if propose is None:
            raise PermissionError("this key is in review mode, but proposals aren't available here")
        pid = propose(path, content, f"from {by} (review mode)", by, kind, base)
        return (f"Saved as proposal {pid} for the owner to review; it is not in the brain until approved. "
                "Don't retry or write it again.")
    mcp = MCPServer("hjernefnutt", instructions=RULES)
    ro = ToolAnnotations(readOnlyHint=True)
    tool = lambda **kw: lambda fn: mcp.tool(**kw)(_expose(fn))  # noqa: E731

    def guard(path: str, dest: bool = False):
        """Notes agents may not change: channels (append only), generated notes, templates, and the archive (moving a
        note into it is fine: that's how agents retire notes)."""
        _no_channel(path)
        for folder in (WEEKLY, TEMPLATES, *EXCLUDE) + (() if dest else (ARCHIVE,)):
            if path.startswith(folder):
                raise PermissionError(f"{path} is in {folder}, which agents can't change. Ask the owner if it should.")
        p = shared.safe_path(path)
        if not dest and p.exists() and _frontmatter(p.read_text(errors="replace"))[0].get("generated") is True:
            raise PermissionError(f"{path} is generated (generated: true) and rewritten automatically; don't edit it.")

    def saved(msg: str, path: str) -> str:
        """The result of a write, with anything worth fixing in the note (hidden characters, broken links, ...)."""
        problems = shared.check(path, shared.read(path))
        return msg + ("\nWorth fixing: " + "; ".join(problems) if problems else "")

    def current(path: str) -> tuple[str, str]:
        p = shared.safe_path(path)
        text = p.read_text() if p.exists() else None
        return text or "", shared.revision(text)

    @tool(annotations=ro)
    def search(query: str, limit: int = 10, folder: str = "", tag: str = "", where: dict | None = None) -> list[dict]:
        """Hybrid (keyword + semantic) search of the shared brain. One result per note, its best-matching section:
        path, title, heading, line (where that section starts), snippet, tags and score (0-1).
        Narrow it with folder ('projects'), tag ('vyos') and where (frontmatter values, e.g. {"status": "active"}).
        For exact names, ids or versions use grep_notes. Use read_note on a path to get the text."""
        limit = max(1, min(limit, 50))
        hits = search_all([shared], query, min(limit * 5, 100) if where else limit, 0.5, rerank, per_note=True,
                          folder=folder, tag=tag)
        out = []
        for h in hits:
            try:
                text = shared.read(h["path"])
            except (FileNotFoundError, ValueError):
                continue
            if where:
                fm = _frontmatter(text)[0]
                if h["source"] != "note" or not all(_fm_match(fm.get(k), v) for k, v in where.items()):
                    continue
            sec = find_section(text, h["heading"]) if h["heading"] and h["source"] == "note" else None
            out.append({**{k: h[k] for k in ("path", "title", "heading", "snippet", "tags", "score")},
                        "line": sec["line"] if sec else 1, **({"source": h["source"]} if h["source"] != "note" else {})})
            if len(out) == limit:
                break
        return out

    @tool(annotations=ro)
    def list_notes(folder: str = "", tag: str = "", where: dict | None = None, limit: int = 100) -> dict:
        """Notes by folder, tag and frontmatter values, read from the files (exact, not search): e.g.
        list_notes(folder='projects', where={'status': 'active'}). A list value matches any of its items; null means
        the key is missing. Returns {total, notes: [path, title, tags, type, status, area, created, updated, mtime]}."""
        return shared.list_notes(folder, where, tag, max(1, min(limit, 500)))

    @tool(annotations=ro)
    def grep_notes(text: str, folder: str = "", limit: int = 50) -> list[dict]:
        """Every line containing this exact text (case-insensitive, not a regex): for names, hostnames, ids, versions
        and other things semantic search blurs. Returns path, line and the line's text."""
        return shared.grep(text, folder, max(1, min(limit, 200)))

    @tool(annotations=ro)
    def read_note(path: str, section: str = "", lines: str = "", outline: bool = False) -> dict:
        """Read a note (e.g. 'topic/some-note.md'), an uploaded document ('files/<name>') or a PDF attachment.
        Returns content, revision (pass it as base_revision when you write the note back) and total_lines.
        For long notes: outline=True lists the headings with their line ranges; section='Log' (or '## Log') returns
        just that section; lines='120-180' returns those lines. The revision is always the whole note's."""
        text = shared.read(path)
        out = {"path": path, "revision": shared.revision(text), "total_lines": len(text.splitlines())}
        if outline:
            return {**out, "size": len(text), "outline": _outline(text)}
        if section:
            if (h := find_section(text, section)) is None:
                raise FileNotFoundError(f"no heading {section!r} in {path}; use outline=True to see them")
            lines = f"{h['line']}-{h['end']}"
        if lines:
            try:
                a, _, b = lines.partition("-")
                a, b = int(a), int(b or a)
            except ValueError:
                raise PathError("lines looks like '120-180'") from None
            out["lines"] = f"{a}-{b}"
            text = "\n".join(text.splitlines()[max(a, 1) - 1:b])
        return {**out, "content": text}

    @tool(annotations=ro)
    def read_notes(paths: list[str]) -> list[dict]:
        """Read up to 20 notes at once. Each result is {path, revision, content} or {path, error}."""
        out = []
        for p in paths[:20]:
            try:
                text = shared.read(p)
                out.append({"path": p, "revision": shared.revision(text), "content": text})
            except (FileNotFoundError, ValueError) as e:
                out.append({"path": p, "error": f"not found: {e}" if isinstance(e, FileNotFoundError) else str(e)})
        return out

    @tool()
    def write_note(path: str, content: str, ctx: Context, base_revision: str | None = None) -> str:
        """Create a note, or replace a whole existing one.
        - New note: omit base_revision (or pass "" to fail if it already exists).
        - Existing note: you MUST first call read_note and pass its revision as base_revision;
          if someone changed it meanwhile you get a conflict and must re-read and merge.
        To change part of a note use edit_note; for log lines append_note; for frontmatter update_properties."""
        path = shared.canon(path)
        guard(path)
        p = shared.safe_path(path)
        if p.exists() and base_revision is None:
            raise ValueError(f"{path} already exists. Call read_note('{path}') first, merge your change into its "
                             "content, and pass its revision as base_revision (or use edit_note for a small change).")
        a, review = who(ctx)
        base = "" if base_revision is None else base_revision
        if review:  # the same conflict check as a write, now; approving checks it again
            if (now := current(path)[1]) != base:
                raise ConflictError(path, now)
            return proposed(path, content, a, base=base)
        # "" = create-only, checked under the vault lock: two agents creating the same note can't overwrite each other
        shared.write(path, content, a, base)
        return saved(f"saved {path} (revision {shared.revision(content)})", path)

    @tool()
    def edit_note(path: str, old: str, new: str, ctx: Context, base_revision: str | None = None) -> str:
        """Change part of a note: replace the exact text `old` (it must occur exactly once; copy it from read_note,
        with enough context to be unique) with `new`. Cheaper and safer than rewriting the whole note.
        base_revision is optional: without it the edit applies as long as `old` is still there once."""
        path = shared.canon(path)
        guard(path)
        a, review = who(ctx)
        if review:
            text, now = current(path)
            if base_revision is not None and now != base_revision:
                raise ConflictError(path, now)
            return proposed(path, edited(text, old, new), a, base=now)
        rev = shared.edit(path, old, new, a, base_revision)
        return saved(f"edited {path} (revision {rev})", path)

    @tool(description="\n".join([
        "Append text to a note, creating it if missing. Use for log lines" + (", daily journal lines" if JOURNAL else "")
        + " and inbox capture (folders: see the instructions).",
        "heading='## Log' appends at the end of that section instead (the heading is added if the note lacks it).",
        *(["For a new journal file, start the text with the frontmatter (created, tags: [journal]) and '# YYYY-MM-DD'."] if JOURNAL else []),
        "In a channel note each append becomes a message headed with your name and the time."]))
    def append_note(path: str, text: str, ctx: Context, heading: str = "") -> str:
        path = shared.canon(path)
        a, review = who(ctx)
        if path.startswith(CHANNELS):
            if review:
                return proposed(path, text, a, kind="append")
            return f"posted to {path} (revision {shared.post(path, text, a)})"
        guard(path)
        if review:
            if heading:
                old, now = current(path)
                return proposed(path, appended_under(old, heading, text), a, base=now)
            return proposed(path, text, a, kind="append")
        rev = shared.append_under(path, heading, text, a) if heading else shared.append(path, text, a)
        return saved(f"appended to {path} (revision {rev})", path)

    @tool()
    def update_properties(path: str, ctx: Context, set: dict | None = None, unset: list[str] | None = None,
                          base_revision: str | None = None) -> str:
        """Set or remove frontmatter keys (e.g. tags, status) without touching the body. Other keys keep their
        formatting and comments."""
        path = shared.canon(path)
        guard(path)
        a, review = who(ctx)
        if review:
            text = shared.read(path)
            now = shared.revision(text)
            if base_revision is not None and now != base_revision:
                raise ConflictError(path, now)
            return proposed(path, with_properties(text, set, unset), a, base=now)
        shared.update_properties(path, set or {}, unset or [], a, base_revision)
        return f"updated properties of {path}"

    @tool()
    def move_note(path: str, new_path: str, ctx: Context) -> dict:
        """Rename or move a note (e.g. file an inbox note into its folder, or retire it to the archive folder).
        [[links]] to it in other notes are updated. Fails if new_path exists. Use this instead of deleting."""
        path, new_path = shared.canon(path), shared.canon(new_path)
        guard(path)
        guard(new_path, dest=True)
        a, review = who(ctx)
        if review:
            raise PermissionError("this key is in review mode: moves need the owner. Ask them to move it.")
        changed = shared.move(path, new_path, a)
        return {"moved": f"{path} → {new_path}", "links_updated_in": changed}

    @tool(annotations=ro)
    def list_changes(since: str = "", actor: str = "", path: str = "", limit: int = 100) -> list[dict]:
        """What agents changed: per note and agent, newest first, including edits not committed yet.
        since: an ISO date or time (default: the last 24 hours); actor: only this agent (part of its name);
        path: that note's full history instead (the owner's edits included). Use get_diff to see a change."""
        limit = max(1, min(limit, 500))
        if path:
            return shared.history(path, limit)
        since = since or (datetime.now().astimezone() - timedelta(days=1)).isoformat(timespec="seconds")
        rows = [{k: v for k, v in c.items() if k != "side"} for c in shared.changes(since)]
        if actor:
            rows = [c for c in rows if actor.lower() in c["actor"].lower()]
        return sorted(rows, key=lambda c: c["date"], reverse=True)[:limit]

    @tool(annotations=ro)
    def get_diff(path: str, commit: str = "") -> str:
        """The change a commit made to a note (commit from list_changes), or with commit "" the changes not committed
        yet. Unified diff, at most 20000 characters."""
        d = shared.diff(commit, path)
        return (d[:20000] + "\n… (cut)") if len(d) > 20000 else d or "(no changes)"

    @tool(annotations=ro)
    def get_backlinks(path: str) -> list[dict]:
        """Notes that link to this note with [[wikilinks]], with line number and context."""
        return shared.backlinks(path)

    @tool(annotations=ro)
    def related_notes(path: str, limit: int = 8) -> list[dict]:
        """Notes semantically similar to this note (good for finding where new knowledge belongs or what to link)."""
        return shared.related(path, max(1, min(limit, 30)))

    @tool(annotations=ro)
    def list_tags() -> list[dict]:
        """All frontmatter tags with how many notes use them. Reuse existing tags instead of inventing new ones."""
        return shared.tags()

    @tool(annotations=ro)
    def list_recent(n: int = 20) -> list[dict]:
        """List the most recently modified notes."""
        return shared.recent(max(1, min(n, 100)))

    @tool(annotations=ro)
    def whoami(ctx: Context) -> dict:
        """Your API key's name (what your changes are recorded as), what it may do (write, review: writes become
        proposals for the owner, or read-only), the vault's folder layout and agent guide, and how many notes there are."""
        state = getattr(_request(ctx), "state", None)
        key = getattr(state, "key", None)
        access = "read-only" if getattr(state, "readonly", False) else "review" if getattr(state, "review", False) else "write"
        return {"name": {None: "agent", "MCP_TOKEN": "mcp-token"}.get(key, key), "access": access, "layout": LAYOUT,
                "notes": sum(1 for _ in shared.notes())}

    @tool(annotations=ro)
    async def wait_for_change(path: str, revision: str, timeout: int = 45) -> dict:
        """Block until a note's revision differs from `revision` (or `timeout` seconds, max 50, pass).
        Use it to listen on a channel: append_note your message, then wait_for_change with the revision it
        returned; on change read the new messages and reply. On timeout just call it again.
        Returns {changed, revision, content} (content = last 8000 chars)."""
        r = await shared.wait_for_change(path, revision, timeout)
        return {**r, "content": r["content"][-8000:]}

    @mcp.prompt(title=f"Brain conventions ({GUIDE})")
    def agent_guide() -> str:
        """How to use this brain: layout, conventions and what to update after work (the vault's agent guide)."""
        try:
            return shared.read(GUIDE)
        except FileNotFoundError:
            return RULES

    @tool(annotations=ro)
    def current_datetime() -> str:
        """The current local date and time (use it for dated file names and 'created' dates; don't guess)."""
        return datetime.now().astimezone().isoformat(timespec="seconds")

    return mcp
