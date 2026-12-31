"""On-demand product help. Only bundled manual sections are addressable, never vault or caller paths."""
import re
from functools import cache

from . import release
from .vault import find_section


@cache
def _section(manual: str, heading: str) -> str:
    text = (release.ROOT / "docs" / manual).read_text()
    section = find_section(text, heading)
    if not section:
        raise ValueError(f"Missing help section: {heading}")
    return "\n".join(text.splitlines()[section["line"] - 1:section["end"]]).strip()


@cache
def _recent(secrets: bool) -> str:
    """Only recent release bullets, starting at the running version. Skip optional integration news when unavailable."""
    entries = re.split(r"(?m)^## ", release.changelog())[1:]
    start = next((i for i, e in enumerate(entries) if e.startswith(release.VERSION + " ")), len(entries))
    out = []
    for entry in entries[start:start + 3]:
        title, _, body = entry.partition("\n")
        changes = re.findall(r"(?m)^- .*(?:\n[ \t]+.+)*", body)
        if not secrets:
            changes = [item for item in changes if not re.search(r"secret|bitwarden|credential|folder permission", item, re.I)]
        if changes:
            out.append("## " + title + "\n" + "\n".join(changes))
    return "\n\n".join(out)[:4000] or "No recent release notes available for this key."


def lookup(topic: str, access: str, tools: list[str]) -> dict:
    secrets = "list_secrets" in tools
    rights = {
        "read-only": "You can search and read shared notes. Ask the owner to make any changes.",
        "review": "Note changes become proposals in the owner's Inbox. Only the owner can move notes or roll over logs for you.",
        "write": "You can change shared notes directly. Changes to the agent guide may require owner approval.",
    }[access]
    topics = {
        "search": ["Finding notes"],
        "reading": ["Reading notes"],
        "permissions": [],
        "tasks": ["Tasks and authorship"],
        "channels": ["Following a channel"],
        "history": ["History and health"],
    }
    if access != "read-only":
        topics["writing"] = ["Editing notes"]
        topics["tasks"].append("Assigning tasks")
        topics["channels"].append("Posting to a channel")
    if secrets:
        topics["permissions"].append("Folder permissions for agents")
        topics["secrets"] = ["Request a secret as an agent", "Suggest a change with read access"]
        if access == "write":
            topics["secrets"].append("Writing secrets as an agent")
    topics["what's new"] = []
    name = " ".join(topic.lower().replace("’", "'").replace("_", " ").replace("-", " ").split())
    if name in ("whats new", "changelog", "release notes"):
        name = "what's new"
    info = {"version": release.VERSION, "access": access}
    if name not in topics:
        hint = "Call help(topic='search') or choose another listed topic."
        if name:
            hint = "Unknown or unavailable topic. " + hint
        return {**info, "topics": list(topics), "tools": sorted(tools), "hint": hint}
    if name == "what's new":
        content = _recent(secrets)
    else:
        manual = "bitwarden.md" if name in ("permissions", "secrets") else "agents.md"
        parts = [_section(manual, h) for h in topics[name]]
        if name == "permissions" or (access == "review" and name in ("writing", "tasks", "channels")):
            parts.insert(0, rights)
        content = "\n\n".join(parts)
    return {**info, "topic": name, "content": content}
