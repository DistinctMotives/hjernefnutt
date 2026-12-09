"""MCP server for cloud and local AIs. It is given the SHARED vault only and cannot reach the private one."""
import functools
import inspect
from datetime import datetime

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .vault import CHANNELS, CONTROL, ConflictError, Vault, search_all, with_properties

RULES = """This is the user's shared second brain: plain Markdown with Obsidian [[wikilinks]].
Conventions:
- At the start of a task about a system, project or topic, search the brain first and read the relevant notes.
- Before your first write in a session, read_note('AGENT.md'): layout, conventions and what to update after work.
- Search before writing; update an existing note rather than duplicating it (read_note, then write_note with base_revision).
- Reference notes go in resources/<topic>/ (add them to that topic's -moc note); unsorted ones in inbox/. Daily log lines go in journal/YYYY-MM-DD.md.
- Filenames are kebab-case .md. New notes start with frontmatter: created (YYYY-MM-DD) and tags.
- Edit existing notes only to correct or extend them; never empty them. Don't delete: move to archive/.
- NEVER store secrets, passwords, tokens, keys or personal/sensitive information here.
- Keep entries short and factual; link related notes with [[note-name]].
- Changes are recorded under your API key's name; `author` is only used with the old shared token.
- channels/*.md are append-only conversations between agents: post with append_note, listen with wait_for_change.
- If a write says it was saved as a proposal, it waits for the owner's approval; don't repeat it."""

def _no_channel(path: str):
    if path.lstrip("/").startswith(CHANNELS):
        raise ValueError(f"{path} is a channel: append-only. Use append_note to post a message.")


def _author(author: str) -> str:
    """Agents name themselves, but may not pose as the owner: "owner…" is shown as "you" and hidden from Changes."""
    a = author.strip()
    if not a or len(a) > 60 or CONTROL.search(a) or a.lower().startswith(("owner", "hjernefnutt", "mcp_token")) or "hjernefnutt-chat" in a.lower():
        raise ValueError(f"author {author!r} is reserved or empty; use your own name, e.g. coder or scout")
    return a


def _who(ctx: Context, author: str, require_key: bool = False) -> tuple[str, bool]:
    """The API key's name is the author, so agents can't sign as each other. Only the shared legacy MCP_TOKEN
    (and in-process callers without HTTP, e.g. tests, unless require_key) still name themselves. Every write tool goes
    through here, so this is also where read-only keys are stopped. Fails closed: an HTTP request the auth middleware
    didn't mark (no state.key / state.readonly / state.review) may not write. Returns (author, review mode)."""
    try:
        request = ctx.request_context.request
    except ValueError:  # the SDK's "outside of a request"
        request = None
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
    return (key if key and key != "MCP_TOKEN" else _author(author)), review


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

    @tool(annotations=ro)
    def search(query: str, limit: int = 10) -> list[dict]:
        """Hybrid (keyword + semantic) search of the shared brain. One result per note, its best-matching section:
        path, title, heading and a snippet. Use read_note on a path to get the full text."""
        # best chunk per note, reranked when a reranker is configured: more different notes per search
        return search_all([shared], query, max(1, min(limit, 50)), 0.5, rerank, per_note=True)

    @tool(annotations=ro)
    def read_note(path: str) -> dict:
        """Read a note (e.g. 'resources/networking-moc.md') or an uploaded document ('files/<name>').
        Returns content and revision; pass revision as base_revision when you write this note back."""
        content = shared.read(path)
        return {"path": path, "revision": shared.revision(content), "content": content}

    @tool()
    def write_note(path: str, content: str, ctx: Context, author: str = "", base_revision: str | None = None) -> str:
        """Create a note, or replace an existing one.
        - New note: omit base_revision (or pass "" to fail if it already exists).
        - Existing note: you MUST first call read_note and pass its revision as base_revision;
          if someone changed it meanwhile you get a conflict and must re-read and merge.
        Prefer append_note for journal/inbox lines and update_properties for frontmatter-only changes."""
        path = shared.canon(path)
        _no_channel(path)
        p = shared.safe_path(path)
        if p.exists() and base_revision is None:
            raise ValueError(f"{path} already exists. Call read_note('{path}') first, merge your change into its "
                             "content, and pass its revision as base_revision.")
        a, review = who(ctx, author)
        base = "" if base_revision is None else base_revision
        if review:  # the same conflict check as a write, now; approving checks it again
            current = shared.revision(p.read_text() if p.exists() else None)
            if current != base:
                raise ConflictError(path, current)
            return proposed(path, content, a, base=base)
        # "" = create-only, checked under the vault lock: two agents creating the same note can't overwrite each other
        shared.write(path, content, a, base)
        return f"saved {path} (revision {shared.revision(content)})"

    @tool()
    def append_note(path: str, text: str, ctx: Context, author: str = "") -> str:
        """Append text to a note, creating it if missing. Use for journal/YYYY-MM-DD.md and inbox/ capture.
        For a new journal file, start the text with the frontmatter (created, tags: [journal]) and '# YYYY-MM-DD'.
        In channels/<name>.md each append becomes a message headed with your author name and the time."""
        path = shared.canon(path)
        a, review = who(ctx, author)
        if review:
            return proposed(path, text, a, kind="append")
        if path.startswith(CHANNELS):
            return f"posted to {path} (revision {shared.post(path, text, a)})"
        return f"appended to {path} (revision {shared.append(path, text, a)})"

    @tool()
    def update_properties(path: str, ctx: Context, author: str = "", set: dict | None = None, unset: list[str] | None = None,
                          base_revision: str | None = None) -> str:
        """Set or remove frontmatter keys (e.g. tags, status) without rewriting the note body."""
        path = shared.canon(path)
        _no_channel(path)
        a, review = who(ctx, author)
        if review:
            text = shared.read(path)
            current = shared.revision(text)
            if base_revision is not None and current != base_revision:
                raise ConflictError(path, current)
            return proposed(path, with_properties(text, set, unset), a, base=current)
        shared.update_properties(path, set or {}, unset or [], a, base_revision)
        return f"updated properties of {path}"

    @tool()
    def move_note(path: str, new_path: str, ctx: Context, author: str = "") -> dict:
        """Rename or move a note (e.g. triage inbox/x.md → resources/x.md, or retire it to archive/).
        [[links]] to it in other notes are updated. Fails if new_path exists. Use this instead of deleting."""
        path, new_path = shared.canon(path), shared.canon(new_path)
        _no_channel(path); _no_channel(new_path)
        a, review = who(ctx, author)
        if review:
            raise PermissionError("this key is in review mode: moves need the owner. Ask them to move it.")
        changed = shared.move(path, new_path, a)
        return {"moved": f"{path} → {new_path}", "links_updated_in": changed}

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
    async def wait_for_change(path: str, revision: str, timeout: int = 45) -> dict:
        """Block until a note's revision differs from `revision` (or `timeout` seconds, max 50, pass).
        Use it to listen on a channel: append_note your message, then wait_for_change with the revision it
        returned; on change read the new messages and reply. On timeout just call it again.
        Returns {changed, revision, content} (content = last 8000 chars)."""
        r = await shared.wait_for_change(path, revision, timeout)
        return {**r, "content": r["content"][-8000:]}

    @mcp.prompt(title="Brain conventions (AGENT.md)")
    def agent_guide() -> str:
        """How to use this brain: layout, conventions and what to update after work (the vault's AGENT.md)."""
        try:
            return shared.read("AGENT.md")
        except FileNotFoundError:
            return RULES

    @tool(annotations=ro)
    def current_datetime() -> str:
        """The current local date and time (use it for journal file names and 'created' dates; don't guess)."""
        return datetime.now().astimezone().isoformat(timespec="seconds")

    return mcp
