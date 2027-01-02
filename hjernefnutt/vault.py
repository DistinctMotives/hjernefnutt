"""One Markdown vault: files on disk + its own Meilisearch index + git sync."""
import asyncio
import difflib
import glob
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from array import array
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import yaml
from meilisearch import Client
from meilisearch.errors import MeilisearchApiError, MeilisearchError

from . import grep
from .grep import HEADING, _markdown_lines, outline

log = logging.getLogger("hjernefnutt")

MAX_CHUNK = 2500  # chars; smaller chunks retrieve more precisely
TEMPLATE = "{{doc.title}}. {{doc.heading}}. {{doc.body}}"
# Meilisearch embeds only the first documentTemplateMaxBytes of the rendered template (default 400 bytes, a sixth of
# a chunk). This keeps a whole chunk even at 4 bytes per character, plus title and heading. MAX_CHUNK is the real
# bound: 2500 chars is under ~1000 tokens, inside bge-m3's 8192 and the 2048+ of common remote embedding models.
TEMPLATE_MAX_BYTES = 4 * MAX_CHUNK + 2000
EMBEDDER = {
    "source": "huggingFace",  # runs inside Meilisearch, on CPU
    # bge-m3 beat multilingual-e5-small (MRR 0.78 vs 0.60) on 8 EN/NO queries over the real brain;
    # cost: ~100 ms per query and ~7 min first full index on 8 cores
    "model": "BAAI/bge-m3",
    "documentTemplate": TEMPLATE,
    "documentTemplateMaxBytes": TEMPLATE_MAX_BYTES,
}


def _day(v) -> str | None:
    """A frontmatter date (YAML date, datetime or string) as YYYY-MM-DD; None if missing or not a date."""
    try:
        return date.fromisoformat(str(v)[:10]).isoformat() if v else None
    except ValueError:
        return None


def _item(n: int, line: str, text: str, section: str, checkbox: bool) -> dict:
    m = DUE.search(text)
    return {"line": n, "raw": line, "text": DUE.sub("", text).strip(), "section": section, "checkbox": checkbox,
            "due": _day(m.group(1)) if m else None}


def under(rel: str, folders: tuple[str, ...]) -> bool:
    """rel is in one of the folders ("archive/"). Any case: on a Mac or Windows disk Archive/ and archive/ are one folder."""
    return rel.casefold().startswith(tuple(f.casefold() for f in folders))


def notifier(url: str, token: str = ""):
    """A (title, text) -> None that POSTs text to url (ntfy takes the body as the message and the Title header) from a
    background thread: a slow or dead endpoint never holds up a sync or a proposal. None when url is empty."""
    if not url:
        return None
    auth = {"Authorization": f"Bearer {token}"} if token else {}

    def send(title: str, text: str) -> bool:
        try:
            httpx.post(url, content=text.encode(), timeout=10,
                       headers={**auth, "Title": title.encode("ascii", "replace").decode()}).raise_for_status()
            return True
        except Exception as e:
            log.warning("notify failed: %s", e)
            return False
    fire = lambda title, text: threading.Thread(target=send, args=(title, text), daemon=True).start()
    fire.now = send  # blocking, True once delivered: for a sender that tries again later (the morning summary)
    return fire


def embedder(prefix: str = "") -> dict | None:
    """The Meilisearch embedder from <prefix>EMBED_* settings; None = keyword search only.
    huggingFace (default): bge-m3 inside Meilisearch. openai: any OpenAI-style /embeddings endpoint (Meilisearch's
    openAi source accepts only OpenAI's own models, so this is its rest source). ollama: Ollama's /api/embed.
    The endpoint receives every note chunk and every search query; the private vault reads only PRIVATE_EMBED_*."""
    env = os.environ
    source = env.get(prefix + "EMBED_SOURCE", "").strip().lower() or "huggingface"
    if source == "off":
        return None
    if source == "huggingface":
        return EMBEDDER
    if source not in ("openai", "ollama"):
        raise SystemExit(f"{prefix}EMBED_SOURCE must be huggingFace, openai, ollama or off, not {source!r}")
    url, model = env.get(prefix + "EMBED_URL", "").strip(), env.get(prefix + "EMBED_MODEL", "").strip()
    if not url or not model:
        raise SystemExit(f"{prefix}EMBED_SOURCE={source} needs {prefix}EMBED_URL and {prefix}EMBED_MODEL")
    e = {"source": "rest", "url": url, "request": {"model": model, "input": ["{{text}}", "{{..}}"]},
         "response": {"data": [{"embedding": "{{embedding}}"}, "{{..}}"]}} if source == "openai" else \
        {"source": "ollama", "url": url, "model": model}
    if key := env.get(prefix + "EMBED_API_KEY", "").strip():
        e["apiKey"] = key
    if dims := env.get(prefix + "EMBED_DIMENSIONS", "").strip():
        e["dimensions"] = int(dims)
    return e | {"documentTemplate": TEMPLATE, "documentTemplateMaxBytes": TEMPLATE_MAX_BYTES}


def _same_embedder(current: dict | None, want: dict | None) -> bool:
    """Compare only the keys hjernefnutt sends: Meilisearch adds defaults when reading settings back, and masks
    apiKey, so a changed key alone goes unnoticed (it is sent again with any other embedder change)."""
    if current is None or want is None:
        return current is want
    return all(current.get(k) == v for k, v in want.items() if k != "apiKey")


def _vector_key(embedder: dict, doc: dict) -> str:
    """Names a chunk's cached vector: the embedder settings (apiKey aside) and the text Meilisearch embeds."""
    settings = json.dumps({k: v for k, v in embedder.items() if k != "apiKey"}, sort_keys=True)
    text = re.sub(r"\{\{doc\.(\w+)\}\}", lambda m: doc.get(m[1], ""), embedder["documentTemplate"])
    return hashlib.sha256(f"{settings}\0{text}".encode()).hexdigest()


class PathError(ValueError):
    pass


class ConflictError(Exception):
    def __init__(self, path: str, current: str, hint: str = ""):
        self.path, self.current = path, current
        super().__init__(hint or f"{path} changed since you read it (current revision {current or 'none: note does not exist'}). "
                                 "Call read_note again, merge your change into the current content, and retry with the new base_revision.")


TASK = re.compile(r"^\s*[-*+] \[ \] (.+)$")
DUE = re.compile(r"\s*📅\s*(\d{4}-\d\d-\d\d)")  # a task's due date, as the Obsidian Tasks plugin writes it
DONE_STATUS = {"done", "complete", "completed", "cancelled", "canceled", "archived"}  # a note's due:/review: no longer counts
OPEN_ITEMS = re.compile(r"open items|todo|to do|next steps", re.I)
WIKILINK = re.compile(r"\[\[([^\[\]|#\n]+)(?:#[^\]|\n]*)?(?:\|[^\]\n]*)?\]\]")


def _plain(var: str, d: str) -> str:
    if any(x in ("", ".", "..") or x.startswith(".") for x in d.split("/")):
        raise ValueError(f"{var}={d!r} must be a plain folder inside the vault")
    return d


def _folder(var: str, default: str) -> str:
    """A layout folder from the environment, as 'name/' relative to the vault (e.g. ARCHIVE_DIR=04-archive)."""
    return _plain(var, os.environ.get(var, "").strip().strip("/") or default) + "/"


# Folders hjernefnutt gives a meaning to. Defaults match the docs; a vault with another layout (e.g. PARA) sets them.
INBOX = _folder("INBOX_DIR", "inbox")  # unsorted capture: the Inbox page
# daily notes YYYY-MM-DD.md; JOURNAL_DIR set but empty = this vault keeps no journal ("" never counts as a folder)
JOURNAL = "" if os.environ.get("JOURNAL_DIR") == "" else _folder("JOURNAL_DIR", "journal")
WEEKLY = _folder("WEEKLY_DIR", JOURNAL + "weekly")  # weekly digests written by hjernefnutt


def folders(*ds: str) -> tuple[str, ...]:
    """Layout folders for startswith(): an unset one ("") would match every path."""
    return tuple(d for d in ds if d)
ARCHIVE = _folder("ARCHIVE_DIR", "archive")  # retired notes: left out of health checks, suggestions and the digest
CHANNELS = _folder("CHANNELS_DIR", "channels")  # append-only conversation notes
TEMPLATES = _folder("TEMPLATES_DIR", "templates")  # not indexed
# The journal button's template, by name inside TEMPLATES (e.g. JOURNAL_TEMPLATE=journal.md); "" = none, the button makes a bare note
_jt = os.environ.get("JOURNAL_TEMPLATE", "").strip()
JOURNAL_TEMPLATE = _plain("JOURNAL_TEMPLATE", _jt) if _jt else ""
ATTACHMENTS = _folder("ATTACHMENTS_DIR", "attachments")  # pasted and clipped images
PROJECTS = _folder("PROJECTS_DIR", "projects")  # notes that should carry status:
GUIDE = os.environ.get("AGENT_GUIDE", "").strip() or "AGENT.md"  # the vault's instructions for agents
# folders left out entirely (e.g. _meta): not indexed or listed, and agents can't write there. Comma-separated.
EXCLUDE = tuple(_plain("EXCLUDE_DIRS", d.strip().strip("/")) + "/" for d in os.environ.get("EXCLUDE_DIRS", "").split(",") if d.strip())
LAYOUT = {"inbox": INBOX, "journal": JOURNAL, "weekly": WEEKLY, "archive": ARCHIVE, "channels": CHANNELS,
          "templates": TEMPLATES, "attachments": ATTACHMENTS, "projects": PROJECTS, "guide": GUIDE, "exclude": list(EXCLUDE)}
# a channel message starts with a line "**author** · <ISO time>"; text that looks like one would fake a new message
MSG_HEADER = re.compile(r"^([ \t]*)(\*\*[^\n]*\*\*\s*·)", re.M)

IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}  # no svg: it can run script

LINK_PARTS = re.compile(r"(!?\[\[)([^\[\]|#\n]+)((?:#[^\]|\n]*)?(?:\|[^\]\n]*)?\]\])")


def link_key(target: str) -> str:
    """Obsidian resolves [[links]] by note name, case-insensitively."""
    return Path(target.strip()).name.lower().removesuffix(".md")  # not .stem: "glm-5.3-notes" has no extension


# Inline code can span lines and contain shorter runs of backticks. Only a matching run closes it.
_CODE_SPAN = re.compile(r"(?<![\\`])(`+)(?!`).*?(?<!`)\1(?!`)", re.S)
_HEALTH_FENCE = re.compile(r"^((?:[ \t]*(?:>|(?:[-+*]|[0-9]{1,9}[.)])[ \t]))*)[ \t]*(`{3,}|~{3,})")


def _prose_blocks(text: str):
    """Offsets of paragraphs outside code blocks."""
    # List markers may open a fence but never close one. Match the same quote depth
    # on the closing line so a quoted fence in a code sample stays literal.
    close = None
    start = end = 0
    for raw in text.splitlines(keepends=True):
        if close:
            if close.fullmatch(raw):
                close = None
        elif m := _HEALTH_FENCE.match(raw):
            quotes = m[1].count(">")
            # The last marker may repeat, allowing a longer closing fence.
            close = re.compile(rf"(?:[ \t]*>){{{quotes}}}[ \t]*{m[2]}+\s*")
        else:
            line = re.sub(r"^(?: {0,3}> ?)+", "", raw)
            if line.strip() and not (start == end and line.startswith(("    ", "\t"))):
                end += len(raw)
                continue
        if start < end:
            yield start, end
        end += len(raw)
        start = end
    if start < end:
        yield start, end


def _health_links(text: str):
    """Yield wikilinks in prose, with offsets in the original note for precise repairs."""
    if "[[" not in text:
        return
    for start, end in _prose_blocks(text):
        spans = _CODE_SPAN.finditer(text, start, end)
        code = next(spans, None)
        for link in LINK_PARTS.finditer(text, start, end):
            while code and code.end() <= link.start():
                code = next(spans, None)
            if not code or link.start() < code.start():
                yield link


def repair_link(text: str, target: str, replacement: str) -> str:
    """Replace the selected target, preserving other paths, embeds, headings and aliases."""
    key = target.strip().lower().removesuffix(".md")
    parts, start = [], 0
    for m in _health_links(text):
        if m[2].strip().lower().removesuffix(".md") == key:
            parts.extend((text[start:m.start(2)], replacement))
            start = m.end(2)
    return "".join(parts) + text[start:]


REPLAY = 50  # change marks credit the newest 50 edits one by one; older ones jointly


def _with_client(label: str | None) -> dict:
    return {"client": label} if label else {}


def _commit(c: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{7,40}", c):
        raise PathError(f"invalid commit id: {c!r}")
    return c


class _NoAliases(yaml.SafeLoader):
    def fetch_alias(self):
        raise yaml.YAMLError("YAML aliases are not allowed")


LARGE_NOTE = 100_000  # characters; a note over this is slow to work with (agents read at most 40,000 at once)
THIN_WORDS = 40  # fewer words than this (headings left out) = a stub worth a look
DONE_STATUSES = {"done", "abandoned", "cancelled", "canceled", "dropped", "obsolete"}  # status: that means finished
DUE_PAST_DAYS = 90  # a due: date further back than this = long past
VERIFY_DAYS = int(os.environ.get("VERIFY_DAYS") or 60)  # a verified: date older than this = re-check against the live system
MAX_NOTE = 2 * 1024 * 1024  # bytes; bigger notes are refused (memory, git and index)
CONTROL = re.compile(r"[\x00-\x1f\x7f\x85\u2028\u2029]")  # line breaks of any kind: a path must stay one line
LINK_BREAKING = re.compile(r"[\[\]|#^]")  # can't be in a [[link]] (Obsidian refuses them in names too)


def _blocks(md: str) -> list[str]:
    """Paragraphs (blank-line separated); a fenced code block stays one block."""
    out, cur, fence = [], [], False
    for line in md.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        if not line.strip() and not fence:
            if cur:
                out.append("\n".join(cur)); cur = []
        else:
            cur.append(line)
    if cur:
        out.append("\n".join(cur))
    return out


def _frontmatter(text: str) -> tuple[dict, str]:
    if text.startswith(("---\n", "---\r\n")):  # CRLF too: notes edited on Windows
        start = text.index("\n") + 1
        end = text.find("\n---", start)
        if end != -1:
            try:
                fm = yaml.load(text[start:end], Loader=_NoAliases) or {}
            except yaml.YAMLError:
                fm = {}
            return (fm if isinstance(fm, dict) else {}), text[end + 4 :].lstrip("\r\n")
    return {}, text


# dated entries, often quoting what they're about: ranked lower
LOG_HEADINGS = {"log", "changelog", "history", "logg", "endringslogg", "historikk"} | {
    h.strip().lower() for h in os.environ.get("LOG_HEADINGS", "").split(",") if h.strip()}
PROPERTIES = ("status", "type", "generated")  # frontmatter keys where= filters inside Meilisearch


def _values(v) -> list[str]:
    """A frontmatter or filter value as the texts it is compared by."""
    return [str(x).strip().lower() for x in (v if isinstance(v, list) else [v])]


def chunk(path: str, text: str, source: str = "note") -> list[dict]:
    """Split Markdown into one search document per #/## section (ignoring code fences).
    kind: "log" for sections headed by one of LOG_HEADINGS, else "body"."""
    fm, body = _frontmatter(text)
    title = str(fm.get("title") or Path(path).stem)
    tags = fm.get("tags") or []
    tags = [str(t) for t in tags] if isinstance(tags, list) else [str(tags)]
    props = {k: _values(fm[k]) for k in PROPERTIES if fm.get(k) is not None}
    sections, heading, buf, fence = [], "", [], False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        if not fence and re.match(r"#{1,2} ", line):
            sections.append((heading, buf))
            heading, buf = line.lstrip("# ").strip(), []
        else:
            buf.append(line)
    sections.append((heading, buf))
    docs = []
    for heading, lines in sections:
        text_ = "\n".join(lines).strip()
        if not text_ and not heading:
            continue
        for i in range(0, max(len(text_), 1), MAX_CHUNK):
            n = len(docs)
            docs.append({
                "id": hashlib.sha1(f"{path}#{n}".encode()).hexdigest()[:20],
                "path": path, "title": title, "heading": heading,
                "body": text_[i : i + MAX_CHUNK], "tags": tags, "source": source,
                "kind": "log" if heading.lower() in LOG_HEADINGS else "body",
                "aliases": _aliases(fm), "props": True, **props,  # props: this chunk carries the filterable fields
            })
    return docs



# invisible to a reader, read by an AI: zero-width, bidi controls, word joiners, BOM and Unicode tag characters
HIDDEN = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]")


def _yaml(s: str):
    try:
        return yaml.load(s, Loader=_NoAliases)
    except yaml.YAMLError:
        return None


def with_properties(text: str, set_: dict | None, unset: list[str] | None) -> str:
    """The note with frontmatter keys set or removed. Only the lines of those keys change: comments, quoting and the
    formatting of every other key stay as they were."""
    set_, unset = dict(set_ or {}), [k for k in (unset or []) if k not in (set_ or {})]
    if not set_ and not unset:
        return text
    def dump(k, v):  # "key: value", a list of plain values inline ("tags: [a, b]")
        flow = None if isinstance(v, (list, dict)) else False  # None alone would write a plain value as "{k: v}"
        return yaml.safe_dump({k: v}, sort_keys=False, allow_unicode=True, default_flow_style=flow,
                              width=10**6).rstrip("\n").split("\n")
    start = text.index("\n") + 1 if text.startswith(("---\n", "---\r\n")) else 0
    end = text.find("\n---", start - 1) if start else -1
    if end == -1:  # no frontmatter yet
        return "---\n" + "\n".join(line for k, v in set_.items() for line in dump(k, v)) + "\n---\n\n" + text if set_ else text
    old = _yaml(text[start:end])
    if not isinstance(old, dict) and text[start:end].strip():
        raise PathError("the frontmatter isn't valid YAML; fix it with edit_note first")
    want = {**(old or {}), **set_}
    for k in unset:
        want.pop(k, None)
    lines = text[start:end].replace("\r\n", "\n").split("\n") if text[start:end] else []

    def block(key):  # the key's line and its continuation lines (indented, or a block list's "- " items)
        for i, line in enumerate(lines):
            if re.match(rf"""(?:{re.escape(key)}|"{re.escape(key)}"|'{re.escape(key)}')\s*:""", line):
                j = i + 1
                while j < len(lines) and (lines[j][:1] in (" ", "\t") or lines[j].startswith("- ") or lines[j] == "-"):
                    j += 1
                return i, j
        return None

    for k in unset:
        if b := block(k):
            del lines[b[0]:b[1]]
    for k, v in set_.items():
        if b := block(k):
            lines[b[0]:b[1]] = dump(k, v)
        else:
            lines += dump(k, v)
    head = "\n".join(lines)
    if _yaml(head) != (want or None):  # an unusual layout the line edit can't handle: write the whole block anew
        head = yaml.safe_dump(want, sort_keys=False, allow_unicode=True, default_flow_style=None).strip() if want else ""
    rest = text[end + 4:]
    return f"---\n{head}\n---{rest}" if head.strip() else rest.lstrip("\r\n")


def find_section(text: str, heading: str) -> dict | None:
    """The section under a heading, given as "Log" or "## Log" (case doesn't matter)."""
    name = heading.strip().lstrip("#").strip().lower()
    level = len(heading.strip()) - len(heading.strip().lstrip("#"))
    hits = [h for h in outline(text) if h["heading"].lower() == name and (not level or h["level"] == level)]
    if len(hits) > 1:
        raise PathError(f"{len(hits)} headings match {heading!r} (lines {', '.join(str(h['line']) for h in hits)}); "
                        "use read_note with lines instead")
    return hits[0] if hits else None


def edited(text: str, old: str, new: str) -> str:
    """text with `old` replaced by `new`; `old` must occur exactly once."""
    n = text.count(old) if old else 0
    if n != 1:
        raise PathError("old text not found: read the note again and copy it exactly" if n == 0 else
                        f"old text occurs {n} times: include more of the surrounding text so it is unique")
    return text.replace(old, new, 1)


ENTRY_DATE = re.compile(r"^\s*(?:[-*+]|\d+[.)])?\s*\**\s*(\d{4}-\d{2}-\d{2})")  # a date starting a line or list item


def appended_under(text: str, heading: str, add: str, position: str = "end") -> str:
    """text with `add` in the section under `heading` (the heading is added at the end if missing); without a heading,
    in the whole note below its frontmatter and H1. position: "end", "start" (right below the heading) or "auto"
    (the newer side: start when the section's first ISO date that starts a line or list item is later than its last,
    as in a newest-first log; fewer than two such dates: end)."""
    add = add.strip("\n")
    lines = text.split("\n")
    if heading:
        if (h := find_section(text, heading)) is None:
            level = len(heading.strip()) - len(heading.strip().lstrip("#")) or 2
            sep = "" if not text or text.endswith("\n") else "\n"
            return f"{text}{sep}\n{'#' * level} {heading.strip().lstrip('#').strip()}\n\n{add}\n"
        top, end = h["line"], h["end"]  # 0-based: the section's body is lines[top:end]
    else:
        top, end = 0, len(lines)
        if lines[0].rstrip("\r") == "---" and (fm := next((i for i, x in enumerate(lines[1:], 1) if x.rstrip("\r") == "---"), 0)):
            top = fm + 1
        first = next((i for i in range(top, end) if lines[i].strip()), end)
        if first < end and (m := HEADING.match(lines[first].rstrip("\r"))) and len(m.group(1)) == 1:
            top = first + 1
    if position == "auto":
        dates = [m.group(1) for line in lines[top:end] if (m := ENTRY_DATE.match(line))]  # dates inside an entry's text don't count
        position = "start" if len(dates) > 1 and dates[0] > dates[-1] else "end"
    at = top
    while at < end and not lines[at].strip():  # below the blank line that follows the heading
        at += 1
    if position != "start" or at == end:  # an empty section fills like "end"
        at = end
        while at > top and not lines[at - 1].strip():  # before the blank lines that close the section
            at -= 1
    return "\n".join(lines[:at] + add.split("\n") + lines[at:])


OLDER = re.compile(r"- Older entries: \[\[")  # the line a rollover leaves in the section
LIST_ITEM = re.compile(r"(?:[-*+]|\d+[.)])[ \t]")


def _log_entries(lines: list[str]) -> list[tuple[str, list[str]]]:
    """A log section's lines as [(date, lines)], in order; date is "" for text that belongs to no dated entry.
    An entry starts at an unindented list item, a paragraph or a sub-heading that begins with an ISO date. When it's
    unclear where one ends, the text stays together under its newest date, so nothing recent passes for old."""
    out, blank = [("", [])], True  # blank: this line can start a paragraph
    kind = ctx = ""  # what the current entry started with; the date of the heading or paragraph we're under
    level = hold = 0  # level of the dated heading we're under; of an undated one, whose content stays put
    for line, outside in _markdown_lines(lines):
        new, top = None, outside and bool(line.strip()) and not line[0].isspace()
        m = HEADING.match(line) if top else None
        d = (_day(found[1]) or "") if top and (found := ENTRY_DATE.match(m[2] if m else line)) else ""
        if m:
            n = len(m[1])
            if not (hold and n > hold) and not (level and n > level and not d):
                new = (d, "heading" if d else "")
                ctx, level, hold = d, n if d else 0, 0 if d else n
        elif top and OLDER.match(line):
            new = ("", "")
        elif top and not hold:
            item = bool(LIST_ITEM.match(line))
            if d and (item or blank) and not (d <= ctx and (item or level)):
                new = (d, "item" if item else "paragraph")
                if not item and not level:
                    ctx = d
            elif not d and kind in ("item", "") and (item or blank):
                new = ("", "")
            elif not d and kind == "paragraph" and item and not level:
                # An unindented list after a dated paragraph starts a separate block.
                new = ("", "")
                ctx = ""
        if new:
            kind = new[1]
            out.append((new[0], [line]))
        else:
            date_, text = out[-1]
            text.append(line)
            out[-1] = (max(date_, d) if date_ else "", text)
        blank = not line.strip() or bool(m)
    return out


def _joined(*parts: list[str]) -> list[str]:
    """Blocks of lines with a blank line between them, except between two list items."""
    out = []
    for p in parts:
        start, end = 0, len(p)
        while start < end and not p[start].strip():
            start += 1
        while end > start and not p[end - 1].strip():
            end -= 1
        p = p[start:end]
        if out and p and not (LIST_ITEM.match(p[0]) and (out[-1][0].isspace() or LIST_ITEM.match(out[-1]))):
            out.append("")
        out += p
    return out


def _with_body(text: str, h: dict, body: list[str]) -> str:
    """text with everything under the heading h replaced by body."""
    lines = text.split("\n")
    after = lines[h["end"]:]
    return "\n".join(lines[:h["line"]] + ["", *body, ""] + (after if any(after) else []))


def _without_new_note_header(text: str) -> str:
    """An append meant to start a new note (frontmatter, then "# title") to a note that already exists, as when two
    agents start the same day's journal at once: keep just the body, so the note doesn't get a second header."""
    lines = text.lstrip("\n").split("\n")
    if lines[0].rstrip("\r") != "---" or not (end := next((i for i, x in enumerate(lines[1:], 1) if x.rstrip("\r") == "---"), 0)):
        return text
    rest = lines[end + 1:]
    first = next((i for i, x in enumerate(rest) if x.strip()), len(rest))
    # only frontmatter followed by a "# title" is a new note's header; text between two --- rules is kept as it is
    if not _frontmatter(text.lstrip("\n"))[0] or first == len(rest) or not (
            (m := HEADING.match(rest[first].rstrip("\r"))) and len(m.group(1)) == 1):
        return text
    return "\n".join(rest[first + 1:]).strip("\n") + "\n"


PLACEHOLDER = re.compile(r"\{\{(date|time|title)\}\}")


def fill_template(text: str, title: str, now: datetime | None = None) -> str:
    """Fill a template's {{date}}, {{time}} and {{title}} (local time). Templater's <% … %> and any other text stay
    as they are — the vault is shared with Obsidian, where Templater fills those in."""
    now = now or datetime.now().astimezone()
    return PLACEHOLDER.sub(lambda m: {"date": now.strftime("%Y-%m-%d"), "time": now.strftime("%H:%M"), "title": title}[m.group(1)], text)


def _fm_match(actual, wanted) -> bool:
    """A frontmatter value matches a filter value: equal as text (case-insensitive), or contained in a list.
    None as the filter value means the key is missing."""
    if wanted is None:
        return actual is None
    have = [] if actual is None else _values(actual)
    return any(w in have for w in _values(wanted))


def _tags(fm: dict) -> list[str]:
    t = fm.get("tags") or []
    return [str(x) for x in t] if isinstance(t, list) else [str(t)]


GREP_TIMEOUT = 2.0  # seconds of matching per regex grep call, so catastrophic backtracking can't hang the server
GREP_STARTUP = 30.0  # seconds for the worker to start (a fresh interpreter: slow on a small NAS under load); not matching time


def _aliases(fm: dict) -> list[str]:
    a = fm.get("aliases") or []
    return [str(x) for x in a] if isinstance(a, list) else [str(a)]


def _git_running() -> bool:
    # shortcut: sees only this PID namespace; a git process in another container sharing the vault goes unnoticed
    if not os.path.isdir("/proc"):
        return True  # can't tell: leave the lock
    for comm in glob.glob("/proc/[0-9]*/comm"):
        try:
            if Path(comm).read_text().strip() == "git":
                return True
        except OSError:  # the process ended meanwhile
            pass
    return False

# a conflict with diff3 markers: the remote's lines, the common base, ours (see Vault._keep_both)
CONFLICT = re.compile(r"^<{7}[^\n]*\n(.*?)^\|{7}[^\n]*\n(.*?)^={7}\n(.*?)^>{7}[^\n]*(?:\n|\Z)", re.M | re.S)

# A process killed between write and rename can leave a draft inside the vault.
DRAFT_EXCLUDE = ":(exclude,glob)**/.*.md.[0-9]*.tmp"


def health_note_key(side: str, path: str, kind: str) -> str:
    return f"{kind}\n{side}\n{path}"


def health_pair_key(side: str, path: str, other: str) -> str:
    # Match the existing "Keep both" records, independent of which note was first.
    return "pair\n" + side + "\n" + "\n".join(sorted((path, other)))


class Vault:
    def __init__(self, name: str, root: str | Path, meili: Client, files_dir: str | Path,
                 skip_dirs: tuple[str, ...] = (), side: str = "", embedder: dict | None = EMBEDDER):
        self.name = name  # Meilisearch index uid
        self.side = side or name  # "shared" / "private"
        self.root = Path(root).resolve()
        self.files_dir = Path(files_dir).resolve()
        self.meili = meili
        self.index = meili.index(name)
        self.skip_dirs = skip_dirs  # not indexed (e.g. private outbox/)
        self.lock = threading.RLock()  # one writer: file writes + local git
        self.stale, self._near = False, {}  # index needs a full sync; duplicate candidates per note version
        self.sync_lock = threading.Lock()  # one git_sync at a time (fetch/push run outside self.lock)
        self.hashes: dict[str, str] = {}
        self.authors: dict[str, set[str]] = {}  # path -> actors since last commit
        self.clients: dict[tuple[str, str], set[str]] = {}  # (path, actor) -> what the actor's client calls itself, same
        self._client = ""  # that label during an agent_write
        self.git_error = ""
        self.git_conflict = ""  # the last conflict parked on a side branch: "<branch>: <files>" (see _park)
        self.git_fails = 0  # sync rounds failed in a row
        self.last_sync = ""  # UTC ISO time of the last successful sync
        self.synced_at = float("-inf")  # monotonic time of the same (monotonic counts from boot: 0.0 could be recent): sync_round pushes again once push_interval has passed
        self.notify = None  # (title, text) -> None: the owner's NOTIFY_URL, set by the app
        self.on_commit = None  # (commit, {path: actors}) -> None: queues the agent-write notification, set by the app
        self.stopping = threading.Event()  # set on shutdown
        self.embedder = embedder  # None: keyword search only
        self.semantic = embedder is not None
        self.embed_error = ""  # why semantic search is off or lagging, for the UI
        self.failed_seen = 0  # newest failed indexing task already retried
        self.last_task: int | None = None
        self.settings_task: int | None = None
        # vectors kept outside Meilisearch, so a lost index rebuilds without embedding everything again
        self.vectors = self.files_dir / ".vectors"  # one float32 file per chunk, named by _vector_key
        self.vector_keys: dict[str, set[str]] = {}  # path -> its chunks' keys; complete once reindex has run
        self.uncached: set[str] = set()  # paths with a vector still to read back
        self.vector_keys_complete = self.vectors_changed = False
        if not (self.root / ".git").exists():  # a plain folder becomes a local-only repo: history, Changes and undo work
            self._init_git()
        subprocess.run(["git", "-C", str(self.root), "config", "core.symlinks", "false"], capture_output=True)  # no links out
        self._recover()

    def _recover(self):
        """At startup, clear what a killed process left behind and would block every sync."""
        git = self.root / ".git"
        snapshot = git / "hjernefnutt-index"
        try:
            if (git / "index.lock").exists() and not _git_running():
                (git / "index.lock").unlink()
                log.warning("%s: removed a stale .git/index.lock", self.name)
            if self._rebasing():
                # --abort resets hard: first keep what was written since the rebase stopped reachable in a ref
                env = {**os.environ, "GIT_INDEX_FILE": str(snapshot)}
                self._git("add", "-A", "--", ".", DRAFT_EXCLUDE, env=env)
                tree = self._git("write-tree", env=env).strip()
                commit = self._git("commit-tree", tree, "-p", "HEAD", "-m", "before aborting a leftover rebase").strip()
                self._git("update-ref", "--create-reflog", "refs/hjernefnutt/aborted-rebase", commit)
                self._git("rebase", "--abort")
                log.warning("%s: aborted a leftover rebase; the files as they were are in refs/hjernefnutt/aborted-rebase",
                            self.name)
        except (OSError, subprocess.SubprocessError) as e:  # git_sync reports what is still blocked
            log.warning("%s: startup recovery failed: %s", self.name, getattr(e, "stderr", None) or e)
        finally:
            snapshot.unlink(missing_ok=True)

    def _init_git(self):
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            self._git("init", "-q", "-b", "main")
            if not subprocess.run(["git", "-C", str(self.root), "config", "user.email"], capture_output=True).stdout.strip():
                self._git("config", "user.name", "hjernefnutt")  # commits need an identity; a global one wins if set
                self._git("config", "user.email", "hjernefnutt@localhost")
            log.info("%s: %s was not a git repository; initialised one (add a remote to sync it)", self.name, self.root)
        except (OSError, subprocess.CalledProcessError) as e:
            log.warning("%s: could not initialise git in %s (%s); no history for this vault", self.name, self.root, e)

    # ---------- paths ----------
    def safe_path(self, rel: str) -> Path:
        if CONTROL.search(rel):
            raise PathError(f"invalid note path: {rel!r}")
        p = (self.root / rel.lstrip("/")).resolve()
        if not p.is_relative_to(self.root) or p.suffix != ".md" or any(
            part.startswith(".") for part in p.relative_to(self.root).parts
        ):
            raise PathError(f"invalid note path: {rel!r}")
        return p

    def rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    def canon(self, rel: str) -> str:
        """The one spelling of a note path ("./a/../b.md" -> "b.md"), so checks and attribution can't be sidestepped."""
        return self.rel(self.safe_path(rel))

    def inside(self, p: Path) -> bool:
        """A real file in this vault: a symlink (e.g. committed to the shared repo) could point at private notes or keys."""
        return not p.is_symlink() and p.resolve().is_relative_to(self.root)

    def skipped(self, rel: str) -> bool:
        """In a folder that isn't indexed (skip_dirs may be nested, e.g. _meta/templates)."""
        return any(rel == d or rel.startswith(d + "/") for d in self.skip_dirs)

    def notes(self):
        for p in self.root.rglob("*.md"):
            parts = p.relative_to(self.root).parts
            if not any(x.startswith(".") for x in parts) and not self.skipped("/".join(parts)) and self.inside(p):
                yield p

    def templates(self) -> list[dict]:
        """The notes in the templates folder (path and title), for the New note dialog and the share target.
        Empty when the vault has no templates folder."""
        out = []
        for p in sorted((self.root / TEMPLATES).rglob("*.md")) if (self.root / TEMPLATES).is_dir() else []:
            parts = p.relative_to(self.root).parts
            if not any(x.startswith(".") for x in parts) and self.inside(p):
                out.append({"path": self.rel(p), "title": p.stem})
        return out

    def template(self, rel: str) -> str:
        """A client-given template path, validated to a note inside the templates folder: no traversal out of it."""
        r = self.canon(rel)  # resolves ../, absolute paths, non-.md and dotted parts away
        if not r.startswith(TEMPLATES):
            raise PathError(f"{rel!r} is not in the templates folder ({TEMPLATES})")
        if not self.inside(self.safe_path(r)) or not self.safe_path(r).is_file():
            raise FileNotFoundError(rel)
        return r

    # ---------- index ----------
    def setup(self):
        """Enqueue index settings. Doesn't wait: an embedder change re-embeds everything (minutes)."""
        try:
            self.meili.get_index(self.name)
        except MeilisearchApiError:  # first start: searches fail until the index exists
            self._wait(self.meili.create_index(self.name, {"primaryKey": "id"}))
        try:
            current = self.meili.http.get(f"indexes/{self.name}/settings") or {}
        except MeilisearchApiError:
            current = {}
        old = (current.get("embedders") or {}).get("default")
        if old and self.embedder and any(old.get(k) != self.embedder.get(k) for k in ("source", "model", "url", "request")):
            log.warning("%s: embedder changed to %s %s: every chunk is embedded again", self.name,
                        self.embedder["source"], self.embedder.get("model") or self.embedder["request"]["model"])
            if old.get("source") != self.embedder["source"]:  # another source can't be patched over the old one's fields
                self.index.update_settings({"embedders": {"default": None}})
                old = None
        # Send only what differs: every settings update makes Meilisearch reload the embedder and run the indexer,
        # which on each start can exhaust a small node's memory
        want = {"filterableAttributes": ["path", "source", "tags", "id", "kind", "props", *PROPERTIES],  # id: _replace keeps a note's current chunks
                "searchableAttributes": ["title", "aliases", "heading", "body", "tags", "path"]}
        changed = {k: v for k, v in want.items() if current.get(k) != v}
        if not _same_embedder(old, self.embedder):
            changed["embedders"] = {"default": self.embedder}  # None removes it
        self.settings_task = self.index.update_settings(changed).task_uid if changed else None

    def check_embedder(self):
        """Wait for the embedder setup (the model download can take minutes), then warm the model up; gives up quietly
        on shutdown."""
        if self.settings_task is not None:  # None: settings were already current
            while (done := self.meili.get_task(self.settings_task)).status in ("enqueued", "processing"):
                if self.stopping.wait(2):
                    return
            if done.status != "succeeded":
                log.warning("%s: embedder setup failed (%s); keyword search only", self.name, done.error)
                self.semantic = False
                self.embed_error = f"embedder setup failed: {(done.error or {}).get('message', done.error)}"
        if self.semantic:  # the first query loads the model: without this it can use up Meilisearch's search time limit
            self.search("warm-up", 1, 1.0)  # (1.5 s), and the owner's first search comes back unranked. Meaning only:
            # a hybrid search with good keyword hits may skip the model

    def retry_failed(self):
        """An embedder that can't be reached fails the whole batch: those notes keep their previous version in the
        index (see _replace). When the newest indexing task failed, sync again: reindex finds the notes whose
        indexed hash is stale or missing and queues them once more."""
        q = {"indexUids": [self.name], "types": ["documentAdditionOrUpdate"], "limit": 1}
        last = self.meili.get_tasks(q | {"statuses": ["succeeded", "failed"]}).results
        if last and last[0].status == "failed":
            self.embed_error = f"indexing failed, retrying: {(last[0].error or {}).get('message', last[0].error)}"[:300]
        elif self.semantic:
            self.embed_error = ""
        failed = self.meili.get_tasks(q | {"statuses": ["failed"]}).results
        retry = bool(failed) and failed[0].uid > self.failed_seen
        if retry:
            if (failed[0].error or {}).get("code") == "invalid_vector_dimensions":  # the model behind the name changed
                shutil.rmtree(self.vectors, ignore_errors=True)
            log.warning("%s: indexing task %d failed; syncing the index again", self.name, failed[0].uid)
        if retry or self.stale:  # also retry outright network failures (_index_failed)
            self.stale = False
            try:
                self.reindex()
            except Exception:
                self.stale = True
                raise
            if retry:
                self.failed_seen = failed[0].uid

    def _wait(self, task):
        done = self.meili.wait_for_task(task.task_uid, timeout_in_ms=600_000, interval_in_ms=100)
        if done.status != "succeeded":
            raise RuntimeError(f"meilisearch task failed: {done.error}")

    def index_status(self) -> dict:
        """For the UI: queued index changes, notes/chunks indexed, and whether semantic search is ready."""
        pending = self.meili.get_tasks({"indexUids": [self.name], "statuses": ["enqueued", "processing"], "limit": 1}).total
        embedder = "off" if not self.semantic else "failing" if self.embed_error else "ready"
        if self.semantic and self.settings_task is not None and self.meili.get_task(self.settings_task).status in ("enqueued", "processing"):
            embedder = "setting up"
        return {"pending": pending, "notes": len(self.hashes), "chunks": self.index.get_stats().number_of_documents,
                "embedder": embedder, "error": self.embed_error,
                "progress": self._progress() if pending or embedder == "setting up" else None}

    def _progress(self) -> dict | None:
        """Meilisearch's own progress for the batch it is working on for this index: overall percent and the innermost
        step, e.g. {"percent": 41, "step": "document", "done": 260, "total": 560} while embeddings are computed."""
        try:
            batches = self.meili.http.get("batches?statuses=processing&limit=5")["results"]
        except Exception:
            return None
        for b in batches:
            p = b.get("progress") or {}
            if self.name in ((b.get("stats") or {}).get("indexUids") or {}) and p.get("steps"):
                names = [s.get("currentStep", "") for s in p["steps"]]
                last = p["steps"][-1]
                stage = next((n for n in reversed(names) if "embedding" in n), names[-1])  # the step worth naming
                return {"percent": int(p.get("percentage") or 0), "stage": stage, "done": last.get("finished"), "total": last.get("total")}
        return None

    def flush(self):
        """Wait until every queued index change is searchable (tests, mostly)."""
        if self.last_task is not None:
            self.meili.wait_for_task(self.last_task, timeout_in_ms=600_000, interval_in_ms=100)

    def _replace(self, paths: list[str], docs: list[dict]):
        # Meili applies tasks in order, so nobody waits for embedding; writes return immediately.
        # New chunks first, then the note's other chunks go: if adding fails (embedder down), the note keeps its
        # previous version in the index (same chunk ids) instead of vanishing from search, and retry_failed redoes it.
        self.vector_keys.update({p: set() for p in paths})
        self.vectors_changed = True
        for i in range(0, len(docs), 500):  # 500: with vectors, well inside Meilisearch's payload limit
            self.last_task = self.index.add_documents(self._with_vectors(docs[i:i + 500])).task_uid
        keep: dict[str, list[str]] = {}
        for d in docs:
            keep.setdefault(d["path"], []).append(d["id"])
        for i in range(0, len(paths), 100):
            batch = paths[i:i + 100]
            f = "path IN [" + ", ".join(f'"{_q(p)}"' for p in batch) + "]"
            if ids := [x for p in batch for x in keep.get(p, [])]:
                f += " AND id NOT IN [" + ", ".join(f'"{x}"' for x in ids) + "]"
            self.last_task = self.index.delete_documents(filter=f).task_uid

    def _caches_vectors(self) -> bool:
        return bool(self.embedder and "documentTemplate" in self.embedder)  # userProvided has nothing to cache

    def _with_vectors(self, docs: list[dict]) -> list[dict]:
        """docs, with the cached vector on each chunk that has one: Meilisearch then doesn't embed it. It stays
        regenerate: true, so a later change of text or model embeds it again (false would keep the old vector)."""
        if not self._caches_vectors():
            return docs
        out = []
        for d in docs:
            key = _vector_key(self.embedder, d)
            self.vector_keys[d["path"]].add(key)
            try:
                vector = array("f", (self.vectors / key).read_bytes()).tolist()
            except FileNotFoundError:
                self.uncached.add(d["path"])
                out.append(d)
            else:
                out.append(d | {"_vectors": {"default": {"embeddings": [vector], "regenerate": True}}})
        return out

    def save_vectors(self):
        """Once Meilisearch is idle: keep the vectors it computed, drop those of chunks that are gone."""
        if not (self.semantic and self._caches_vectors() and self.vectors_changed):
            return
        with self.lock:  # before asking for pending tasks: every path taken here has its task queued
            paths, self.uncached, self.vectors_changed = sorted(self.uncached), set(), False
        try:
            busy = self.meili.get_tasks({"indexUids": [self.name], "statuses": ["enqueued", "processing"], "limit": 1}).total
            current = (self.meili.http.get(f"indexes/{self.name}/settings").get("embedders") or {}).get("default")
            if busy or not _same_embedder(current, self.embedder):  # or vectors of the model before this one
                self.uncached.update(paths)
                self.vectors_changed = True
                return
            self.vectors.mkdir(parents=True, exist_ok=True)
            for i in range(0, len(paths), 100):
                f = "path IN [" + ", ".join(f'"{_q(p)}"' for p in paths[i:i + 100]) + "]"
                offset = 0
                while True:
                    page = self.index.get_documents({"filter": f, "fields": ["title", "heading", "body"],
                                                     "retrieveVectors": True, "limit": 200, "offset": offset})
                    for d in map(dict, page.results):
                        v = ((d.get("_vectors") or {}).get("default") or {}).get("embeddings")
                        if v:
                            key = _vector_key(self.embedder, d)
                            tmp = self.vectors / f"{key}.tmp"  # then rename: never half a vector
                            tmp.write_bytes(array("f", v[0] if isinstance(v[0], list) else v).tobytes())
                            os.replace(tmp, self.vectors / key)
                    if len(page.results) < 200:
                        break
                    offset += 200
        except Exception:
            self.uncached.update(paths)
            self.vectors_changed = True
            raise
        with self.lock:
            if self.vector_keys_complete:
                wanted = set().union(*self.vector_keys.values())
                for f in self.vectors.iterdir():
                    if f.name not in wanted:
                        f.unlink(missing_ok=True)

    CHUNK_FORMAT = "3\n"  # change when chunk() adds or changes fields: every note is indexed again once

    def _chunks(self, path: str, text: str, source: str,
                indexed: set[tuple[str, str]] | None = None) -> list[dict] | None:
        key = self.CHUNK_FORMAT + ",".join(sorted(LOG_HEADINGS)) + "\n"  # a changed LOG_HEADINGS changes kind
        h = hashlib.sha1((key + text).encode()).hexdigest()
        if indexed is None and self.hashes.get(path) == h:
            return None
        self.hashes[path] = h
        docs = chunk(path, text, source)
        # A partial batch can leave matching hashes on just some chunks. During a full
        # sync require the complete set, including the absence of obsolete chunks.
        if indexed is not None and indexed == {(d["id"], h) for d in docs}:
            return None
        for d in docs:
            d["hash"] = h
        return docs

    def index_text(self, path: str, text: str, source: str = "note"):
        docs = self._chunks(path, text, source)
        if docs is not None:
            try:
                self._replace([path], docs)
            except Exception:
                self._index_failed(path)

    def unindex(self, path: str):
        try:
            self._replace([path], [])
        except Exception:
            return self._index_failed(path)
        self.hashes.pop(path, None)

    def _index_failed(self, path: str):
        """Meilisearch unreachable after the file was saved: the write stands (failing it would make agents retry and
        write twice); the hash is forgotten and retry_failed reindexes once Meilisearch answers."""
        log.exception("%s: indexing %s failed; will reindex", self.name, path)
        self.hashes.pop(path, None)
        self.stale = True

    def _sync_one(self, rel: str, p: Path):
        if rel.lower().endswith(".pdf"):
            text = self.pdf_text(p) if self.is_pdf(rel) and p.exists() else None
            with self.lock:
                self.index_text(rel, text, "attachment") if text is not None else self.unindex(rel)
            return
        with self.lock:
            if p.exists():
                self.index_text(rel, p.read_text(errors="replace"))
            else:
                self.unindex(rel)

    def reindex(self):
        """Sync the index with disk in one batch: only changed notes and documents are re-embedded."""
        for p in self.pdfs():  # extract new PDFs first, outside the lock: that can take a while
            self.pdf_text(p)
        with self.lock:
            self._reindex()

    # PDFs dropped into the attachments folder (e.g. from Obsidian) are searchable and readable like documents
    def pdfs(self) -> list[Path]:
        d = self.root / ATTACHMENTS
        return sorted(p for p in d.rglob("*.pdf") if self.inside(p) and not self.skipped(self.rel(p)) and not any(
            x.startswith(".") for x in p.relative_to(self.root).parts)) if d.is_dir() else []

    def is_pdf(self, rel: str) -> bool:
        return rel.startswith(ATTACHMENTS) and rel.lower().endswith(".pdf")

    def pdf_text(self, p: Path) -> str | None:
        """Cache the exact bytes converted, including replacements with preserved timestamps."""
        st = p.stat()
        if st.st_size > 50 * 1024 * 1024:
            return None
        key = hashlib.sha1(self.rel(p).encode()).hexdigest()[:16]
        data = p.read_bytes()
        cache = self.files_dir / ".pdf-text" / f"{key}-{hashlib.sha256(data).hexdigest()}.txt"
        if cache.is_file():
            return cache.read_text()
        try:
            from .convert import to_markdown
            text = to_markdown(data, ".pdf")[0]
        except Exception:
            log.warning("%s: can't read %s", self.name, self.rel(p))
            return None
        cache.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache.parent) as tmp:
            extracted = Path(tmp) / "text"
            extracted.write_text(text)
            extracted.replace(cache)
        for old in cache.parent.glob(key + "-*"):
            if old != cache:
                old.unlink(missing_ok=True)
        return text

    def _reindex(self):
        self.hashes, self.vector_keys, self.vector_keys_complete = {}, {}, False  # partial: nothing may be dropped
        indexed: dict[str, set[tuple[str, str]]] = {}
        fields = ["path", "id", "hash"] + (["title", "heading", "body"] if self._caches_vectors() else [])
        offset = 0
        while True:
            page = self.index.get_documents({"fields": fields, "limit": 1000, "offset": offset})
            for d in page.results:
                d = dict(d)
                indexed.setdefault(d["path"], set()).add((d.get("id", ""), d.get("hash", "")))
                if self._caches_vectors():
                    key = _vector_key(self.embedder, d)
                    self.vector_keys.setdefault(d["path"], set()).add(key)
                    if not (self.vectors / key).exists():  # e.g. an index from before the cache
                        self.uncached.add(d["path"])
            if len(page.results) < 1000:
                break
            offset += 1000
        changed, docs = [], []

        def sync(rel, text, source):
            new = self._chunks(rel, text, source, indexed.pop(rel, None))
            if new is not None:
                changed.append(rel)
                docs.extend(new)

        for p in self.notes():
            sync(self.rel(p), p.read_text(errors="replace"), "note")
        for p in self.pdfs():
            if (text := self.pdf_text(p)) is not None:
                sync(self.rel(p), text, "attachment")
        for f in self.list_files():  # uploaded documents: their extracted text sidecars
            side = self.files_dir / (f["name"] + ".txt")
            if side.is_file():
                sync(f["path"], side.read_text(errors="replace"), "file")
        gone = list(indexed)
        for p in gone:
            self.vector_keys.pop(p, None)
        self._replace(changed + gone, docs)
        self.vector_keys_complete = self.vectors_changed = True
        log.info("%s: reindex queued %d changed, %d removed notes", self.name, len(changed), len(gone))

    async def watch(self):
        """Index files as they change on disk (git pulls, Obsidian on the same disk). A renamed or deleted folder
        reports only the folder, so that means a full sync. If the watcher fails, it starts again after a sync."""
        from watchfiles import awatch
        keep = lambda c, p: "/.git/" not in p and (p.endswith((".md", ".pdf")) or not Path(p).suffix)  # notes, PDFs, folders
        while True:
            try:
                async for changes in awatch(self.root, watch_filter=keep):
                    full = False
                    for change, p in changes:
                        p = Path(p)
                        try:
                            rel = self.rel(p)
                            if (self.skipped(rel) or any(x.startswith(".") for x in Path(rel).parts)
                                    or (p.exists() and not self.inside(p))):
                                continue
                            if not p.suffix:  # a folder (or something without an extension): sync everything once
                                full = True
                                continue
                            await asyncio.to_thread(self._sync_one, rel, p)
                        except Exception:
                            log.exception("%s: reindex of %s failed", self.name, p)
                    if full:
                        await asyncio.to_thread(self.reindex)
            except Exception:
                log.exception("%s: file watcher stopped; restarting", self.name)
                await asyncio.sleep(5)
                try:
                    await asyncio.to_thread(self.reindex)  # what changed while nobody watched
                except Exception:
                    log.exception("%s: reindex after watcher restart failed", self.name)

    def _query(self, q: str, semantic_ratio: float, body: bool = False, per_note: bool = False, folder: str = "",
               tag: str = "", where: dict | None = None, every_word: bool = False) -> dict:
        filters = ([f'path STARTS WITH "{_q(folder.strip("/") + "/")}"'] if folder.strip("/") else []) + (
            [f'tags = "{_q(tag.strip().lstrip("#"))}"'] if tag.strip() else [])
        if where:  # narrows the candidates; the caller still checks each note with _fm_match
            filters.append('source = "note"')
            for k, v in where.items():
                if k in PROPERTIES and (v is None or all(_values(v))):  # Meilisearch can't match ""
                    f = f"{k} NOT EXISTS" if v is None else f"{k} IN [" + ", ".join(f'"{_q(x)}"' for x in _values(v)) + "]"
                    filters.append(f"({f} OR props NOT EXISTS)")  # not reindexed since the upgrade: left to _fm_match
        params = {**({"distinct": "path"} if per_note else {}),
            **({"matchingStrategy": "all"} if every_word else {}),
            **({"filter": " AND ".join(filters)} if filters else {}),
            "indexUid": self.name, "q": q, "showRankingScore": True,
            "attributesToRetrieve": ["path", "title", "heading", "source", "tags", "kind"] + (["body"] if body else []),
            "attributesToCrop": ["body"], "cropLength": 40,
            "attributesToHighlight": ["body", "title", "heading"],
            "highlightPreTag": "<mark>", "highlightPostTag": "</mark>",
        }
        if self.semantic and semantic_ratio > 0:
            params["hybrid"] = {"embedder": "default", "semanticRatio": semantic_ratio}
        return params

    def search(self, q: str, limit: int = 10, semantic_ratio: float = 0.5) -> list[dict]:
        return search_all([self], q, limit, semantic_ratio)

    # ---------- notes ----------
    def read(self, rel: str) -> str:
        if self.is_pdf(rel):
            p = (self.root / rel).resolve()
            if p not in self.pdfs() or (text := self.pdf_text(p)) is None:
                raise FileNotFoundError(rel)
            return text
        if rel.startswith("files/"):
            p = (self.files_dir / (Path(rel).name + ".txt"))
            with self.lock:
                if p.exists():
                    return p.read_text()
        p = self.safe_path(rel)
        with self.lock:  # git_sync's rebase holds it: mid-rebase, notes made since the last push don't exist yet
            if not p.exists():
                raise self.missing(rel)
            return p.read_text()

    @staticmethod
    def revision(text: str | None) -> str:
        """Content hash agents pass back as base_revision ("" = note does not exist)."""
        return hashlib.sha1(text.encode()).hexdigest()[:12] if text is not None else ""

    def write(self, rel: str, content: str, author: str, base_revision: str | None = None):
        p = self.safe_path(rel)
        rel = self.rel(p)
        if len(content.encode()) > MAX_NOTE:
            raise PathError(f"note is larger than {MAX_NOTE // 1024 // 1024} MB")
        with self.lock:
            if base_revision is not None:
                current = self.revision(p.read_text() if p.exists() else None)
                if current != base_revision:
                    raise ConflictError(rel, current)
            if not p.exists() and LINK_BREAKING.search(rel):
                raise PathError(f"{rel}: note names can't contain [ ] | # ^ (they break [[links]])")
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")  # then rename: a full disk or crash can't leave half a note
            try:
                tmp.write_text(content)
                os.replace(tmp, p)
            finally:
                tmp.unlink(missing_ok=True)
            self._credit(rel, author)
            if not self.skipped(rel):  # under the lock: index updates queue in write order
                self.index_text(rel, content)

    def _credit(self, rel: str, author: str):
        self.authors.setdefault(rel, set()).add(author)
        if self._client:
            self.clients.setdefault((rel, author), set()).add(self._client)

    def append(self, rel: str, text: str, author: str) -> str:
        """Returns the note's new revision (taken under the lock, so a concurrent write can't slip in)."""
        p = self.safe_path(rel)
        rel = self.rel(p)
        with self.lock:  # serialise concurrent appends
            old = p.read_text() if p.exists() else ""
            if old.strip():
                text = _without_new_note_header(text)
            sep = "" if not old or old.endswith("\n") else "\n"
            new = old + sep + text.rstrip("\n") + "\n"
            self.write(rel, new, author)
            return self.revision(new)

    def post(self, rel: str, text: str, author: str) -> str:
        """Append one message to a channel note, headed with author and time. Returns the new revision."""
        rel = self.canon(rel)
        if not rel.startswith(CHANNELS):
            raise PathError(f"{rel} is not a channel ({CHANNELS}<name>.md)")
        if not text.strip():
            raise PathError("empty message")
        author = re.sub(r"[*\r\n  `\[\]]", "", author).strip()[:60] or "unknown"
        text = re.sub(r"\r\n?|[  ]", "\n", text)  # the UI's JS `^` also starts a line after these
        text = MSG_HEADER.sub(lambda m: m.group(1) + "\\" + m.group(2), text)  # "\**x** ·" renders as text, never parses as a header
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        return self.append(rel, f"\n**{author}** · {stamp}\n\n{text.strip()}\n", author)

    async def wait_for_change(self, rel: str, revision: str, timeout: float = 45, gone=None) -> dict:
        """Wait until the note's revision differs from `revision`, or timeout (max 50 s), or `gone()` (client left).
        Async, so waiters (open notes, channels, agents) hold no threads."""
        self.safe_path(rel)
        # ponytail: polls the file every 0.5 s per waiter; switch to a Condition fed by the watcher if many agents wait
        deadline = time.monotonic() + max(1, min(timeout, 50))
        while True:
            try:
                content = await asyncio.to_thread(self.read, rel)  # off the event loop: a slow disk mustn't stall every request
            except FileNotFoundError:
                content = None
            rev = self.revision(content)
            if rev != revision or self.stopping.is_set() or time.monotonic() >= deadline or (gone and await gone()):
                return {"changed": rev != revision, "revision": rev, "content": content or "", "exists": content is not None}
            await asyncio.sleep(0.5)

    def missing(self, rel: str) -> FileNotFoundError:
        """Not found. If the same path is in the archive, say so: the note was retired, not lost (agents otherwise guess)."""
        if not rel.startswith(ARCHIVE) and (self.root / ARCHIVE / rel).is_file():
            return FileNotFoundError(f"{rel} (it was archived: it is now {ARCHIVE}{rel})")
        return FileNotFoundError(rel)

    def update_properties(self, rel: str, set_: dict, unset: list[str], author: str, base_revision: str | None = None):
        p = self.safe_path(rel)
        rel = self.rel(p)
        with self.lock:
            text = p.read_text() if p.exists() else None
            if text is None:
                raise self.missing(rel)
            self.write(rel, with_properties(text, set_, unset), author, base_revision)

    def append_under(self, rel: str, heading: str, text: str, author: str, position: str = "end") -> str:
        """Add to a section (created at the end of the note if missing); see appended_under. Returns the new revision."""
        p = self.safe_path(rel)
        rel = self.rel(p)
        with self.lock:
            new = appended_under(p.read_text() if p.exists() else "", heading, text, position)
            self.write(rel, new, author)
            return self.revision(new)

    def roll_over(self, rel: str, before: str, author: str, heading: str = "Log") -> dict:
        """Move the entries dated before `before` from a log section to <note>-log-YYYY-MM.md next to it (the month of
        the newest one), added to what's there. Text without a date stays. Returns {moved, to, revision}."""
        rel = self.canon(rel)
        try:
            before = date.fromisoformat(before).isoformat()
        except ValueError:
            raise PathError("before must be an ISO date, e.g. 2026-01-31") from None
        with self.lock:
            self.check_generated(rel)
            text = self.read(rel)
            if (h := find_section(text, heading)) is None:
                raise PathError(f"no heading {heading!r} in {rel}")
            entries = _log_entries(text.split("\n")[h["line"]:h["end"]])
            dates = [d for d, _ in entries if d]
            old = [(d, x) for d, x in entries if d and d < before]
            if not old:
                raise PathError(f"no entries dated before {before} under {h['heading']!r}")
            newest_first = dates[0] > dates[-1]
            stem, month = Path(rel).stem, max(d for d, _ in old)[:7]
            to = f"{rel[:-3]}-log-{month}.md"
            name = Path(to).stem
            self.check_generated(to)
            moved = [line for _, x in old for line in x]

            kept = [line for d, x in entries if not (d and d < before) for line in x]
            link = f"- Older entries: [[{name}]]"
            at = next((i for i, (line, outside) in enumerate(_markdown_lines(kept)) if outside and OLDER.match(line)), None)
            if at is not None:
                if f"[[{name}]]" not in kept[at]:
                    kept[at] += f", [[{name}]]"
                body = _joined(kept)
            else:  # on the side the old entries were, away from where new ones are added
                body = _joined(kept, [link]) if newest_first else _joined([link], kept)
            rest = _with_body(text, h, body)

            target = self.safe_path(to)
            had = target.read_text() if target.exists() else None
            title = f"{'#' * h['level']} {h['heading']}"
            if had is None:
                tags = _tags(_frontmatter(text)[0])
                new = with_properties("", {"created": date.today(), "tags": tags, "log_of": stem}, []).rstrip("\n")
                new += f"\n\n# {stem} log, {month}\n\nOlder entries from [[{stem}]].\n\n{title}\n\n" + "\n".join(_joined(moved)) + "\n"
            elif there := find_section(had, title):
                body = had.split("\n")[there["line"]:there["end"]]
                have = [d for d, _ in _log_entries(body) if d]
                if have and have[0] != have[-1]:  # its own order, in case the note's log has a stray entry
                    newest_first = have[0] > have[-1]
                new = _with_body(had, there, _joined(moved, body) if newest_first else _joined(body, moved))
            else:
                new = appended_under(had, title, "\n".join(moved))
            self.write(to, new, author)  # first: a crash in between leaves entries twice, never lost
            try:
                self.write(rel, rest, author)
            except BaseException:
                if had is None:
                    self._unlink_note(to, author)
                else:
                    self.write(to, had, author)
                raise
            return {"moved": len(old), "to": to, "revision": self.revision(rest)}

    def list_notes(self, folder: str = "", where: dict | None = None, tag: str = "", limit: int = 200,
                   offset: int = 0) -> dict:
        """Notes by folder, tag and frontmatter values (e.g. where={"status": "active"}), read from the files."""
        folder, tag, offset = folder.strip().strip("/"), tag.strip().lstrip("#").lower(), max(0, offset)
        out = []
        for p in self.notes():
            rel = self.rel(p)
            if folder and not rel.startswith(folder + "/"):
                continue
            fm = _frontmatter(p.read_text(errors="replace"))[0]
            if tag and tag not in (t.lower() for t in _tags(fm)):
                continue
            if where and not all(_fm_match(fm.get(k), v) for k, v in where.items()):
                continue
            out.append({"path": rel, "title": str(fm.get("title") or p.stem), "tags": _tags(fm),
                        **{k: str(fm[k]) for k in ("type", "status", "area", "created", "updated") if fm.get(k) is not None},
                        "mtime": int(p.stat().st_mtime)})
        out.sort(key=lambda x: x["path"])
        page = out[offset:offset + max(0, limit)]
        res = {"total": len(out), "notes": page}
        if offset + len(page) < len(out):
            res["next_offset"] = offset + len(page)
        return res

    def grep(self, text: str, folder: str = "", limit: int = 50, regex: bool = False, context: int = 0,
             files_only: bool = False, max_per_note: int = 0, case_sensitive: bool = False) -> list[dict]:
        """Lines matching `text` (exact substring by default, or Python regex), with each hit's enclosing heading.
        context (max 5) returns surrounding lines merged per note; files_only returns {path, matches}."""
        folder = folder.strip().strip("/")
        limit, context, max_per_note = max(1, limit), max(0, min(context, 5)), max(0, max_per_note)
        raw_pat = text if regex else text.strip()
        if not text.strip() or len(raw_pat) > 200:
            raise PathError("give 1-200 characters to look for")
        files = [(r, str(p)) for p in sorted(self.notes()) for r in (self.rel(p),)
                 if not folder or r.startswith(folder + "/")]
        if not regex:
            needle = raw_pat if case_sensitive else raw_pat.lower()
            match = (lambda ln: needle in ln) if case_sensitive else (lambda ln: needle in ln.lower())
            return grep.grep_files(files, match, context, files_only, max_per_note, limit)
        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            re.compile(text, flags)
        except re.error as e:
            raise PathError(f"invalid regex: {e}") from None
        if not files:
            return []
        args = {"files": files, "context": context, "files_only": files_only, "max_per_note": max_per_note, "limit": limit}
        try:
            r = subprocess.run([sys.executable, "-I", grep.__file__], capture_output=True, timeout=GREP_STARTUP + GREP_TIMEOUT,
                               input=json.dumps([text, flags, GREP_TIMEOUT, args]).encode())
        except subprocess.TimeoutExpired:
            raise PathError("regex search could not start; try again or use regex=False") from None
        if r.returncode == -signal.SIGALRM:
            raise PathError("regex search timed out: simplify the pattern or use regex=False")
        if r.returncode:
            log.warning("regex search failed: %s", r.stderr.decode(errors="replace")[-500:])
            raise PathError("regex search failed")
        return json.loads(r.stdout)

    def check(self, rel: str, text: str) -> list[str]:
        """Things worth fixing in a note just written: shown to the agent, never blocking."""
        out = []
        if n := len(HIDDEN.findall(text.removeprefix("\ufeff"))):
            out.append(f"{n} invisible character(s) (zero-width, bidi or tag characters): remove them unless intended")
        if not rel.startswith(folders(JOURNAL, CHANNELS, INBOX)) and not _frontmatter(text)[0]:
            out.append("no frontmatter: new notes start with created (YYYY-MM-DD) and tags")
        names = {link_key(self.rel(p)) for p in self.notes()} | {link_key(f["name"]) for f in self.list_files()}
        missing = sorted({t.strip() for t in WIKILINK.findall(re.sub(r"`[^`\n]*`", "", text))
                          if link_key(t) not in names and not Path(t.strip()).suffix.lower() in IMAGE_TYPES})
        if missing:
            out.append("links to notes that don't exist (yet): " + ", ".join(f"[[{t}]]" for t in missing[:10]))
        return out

    def _checkpoint(self, paths):
        """Under the writer lock, ensure Git can restore every file about to disappear."""
        if self._rebasing() or not (self.root / ".git").exists():
            raise PathError("cannot delete until vault Git history is available")
        try:
            self._commit_all()  # commit_now swallows errors for background retries
            tracked = set(self._git("ls-tree", "-r", "--name-only", "-z", "HEAD").split("\0"))
        except (OSError, subprocess.SubprocessError) as e:
            raise PathError("cannot delete because Git could not save a snapshot") from e
        if not tracked.issuperset(paths):
            raise PathError("cannot delete notes missing from Git history")

    def delete(self, rel: str, author: str):
        with self.lock:
            path = self.canon(rel)
            if not self.safe_path(path).is_file():
                raise self.missing(path)
            self._checkpoint([path])
            self._unlink_note(path, author)

    def _unlink_note(self, rel: str, author: str):
        self.safe_path(rel).unlink()
        self._credit(rel, author)
        self.unindex(rel)

    def move(self, rel: str, new_rel: str, author: str, update_links: bool = True, skip=None) -> list[str]:
        """Rename/move a note inside this vault. Rewrites [[links]] to it (not in notes where skip(rel, text) is true);
        returns the notes whose links changed."""
        src, dst = self.safe_path(rel), self.safe_path(new_rel)
        rel, new_rel = self.rel(src), self.rel(dst)
        if src == dst:
            return []
        with self.lock:
            if not src.exists():
                raise self.missing(rel)
            if dst.exists():
                raise ConflictError(new_rel, self.revision(dst.read_text()), f"{new_rel} already exists")
            if LINK_BREAKING.search(new_rel):
                raise PathError(f"{new_rel}: note names can't contain [ ] | # ^ (they break [[links]])")
            edits = self._link_edits({rel: new_rel}, skip=skip) if update_links else {}
            dst.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dst)
            for r in (rel, new_rel):
                self._credit(r, author)
            changed = self._apply_link_edits(edits, author)
            self._prune_dirs(src.parent)
            self.unindex(rel)
            if not self.skipped(new_rel):
                self.index_text(new_rel, dst.read_text())
        return changed

    def archive_path(self, rel: str) -> str:
        rel = self.canon(rel)
        dest, i = ARCHIVE + rel, 2
        while self.safe_path(dest).exists():
            dest, i = f"{ARCHIVE}{rel[:-3]}-{i}.md", i + 1
        return dest

    def merge(self, rel: str, into: str, author: str) -> str:
        """Fold note `rel` into `into`: its text is appended under a heading, its tags added, links to it now point at
        `into`, and the original goes to archive/ (nothing is lost; git has the rest). Returns the archive path."""
        src, dst = self.canon(rel), self.canon(into)
        if src == dst:
            raise PathError("a note can't be merged into itself")
        with self.lock:
            a, b = self.read(src), self.read(dst)
            fa, body = _frontmatter(a)
            fb = _frontmatter(b)[0]
            body = re.sub(r"\A# .*\n+", "", body.lstrip()).strip()
            have, lines = " ".join(b.split()), {" ".join(l.split()) for l in b.splitlines()}
            new = []  # a near-copy only adds what's new: whole blocks, and lines of a paragraph, that `into` already has are left out
            for blk in _blocks(body):
                if blk.lstrip().startswith(("```", "|")):  # code and tables only make sense whole
                    keep = blk if " ".join(blk.split()) not in have else ""
                else:  # headings and lines without words ("---", "- ") are structure, not repeated content
                    keep = "\n".join(l for l in blk.splitlines()
                                     if " ".join(l.split()) not in lines or l.lstrip().startswith("#") or not re.search(r"\w", l))
                if keep.strip():
                    new.append(keep)
            if new:
                b = b.rstrip("\n") + f"\n\n## Merged from {Path(src).stem}\n\n" + "\n\n".join(new) + "\n"
            tl = lambda fm: [str(t) for t in (fm.get("tags") or [])] if isinstance(fm.get("tags") or [], list) else [str(fm["tags"])]
            if extra := [t for t in tl(fa) if t not in tl(fb)]:
                b = with_properties(b, {"tags": tl(fb) + extra}, [])
            arch = self.archive_path(src)
            # Plan against the final merged text, including its tags and self-links.
            edits = self._link_edits({src: dst}, merged=b)
            if LINK_BREAKING.search(arch):
                raise PathError(f"invalid archive path: {arch}")
            merged = edits.pop(dst, b)
            if len(merged.encode()) > MAX_NOTE:
                raise PathError("the merged note would exceed the note size limit")
            self.safe_path(arch).parent.mkdir(parents=True, exist_ok=True)
            self.write(dst, merged, author)
            self.move(src, arch, author, update_links=False)
            self._apply_link_edits(edits, author)
        return arch

    def _dir(self, d: str) -> str:
        """Canonical folder path ("a/./b/" -> "a/b"); same rules as note paths."""
        return self.canon(d.strip("/") + "/x.md")[:-5] if d.strip("/") else ""

    def move_folder(self, old_dir: str, new_dir: str, author: str) -> list[str]:
        """Move every note under old_dir/ to new_dir/ (links follow), and the other files there (images). Refuses if any target exists."""
        old_dir, new_dir = self._dir(old_dir), self._dir(new_dir)
        if not old_dir or not new_dir or new_dir == old_dir or new_dir.startswith(old_dir + "/"):
            raise PathError("invalid folder move")
        with self.lock:  # checks and moves in one go: no write can land in between
            src = self.root / old_dir
            files = [p for p in (src.rglob("*") if src.is_dir() else []) if p.is_file() and self.inside(p)
                     and not any(x.startswith(".") for x in p.relative_to(self.root).parts)]
            moves = [(r, new_dir + r[len(old_dir):]) for r in (self.rel(p) for p in files)]
            if not any(r.endswith(".md") for r, _ in moves):
                raise FileNotFoundError(old_dir + "/")
            for _, new in moves:
                if (self.root / new).exists():
                    raise ConflictError(new, "", f"{new} already exists")
            edits = self._link_edits({o: n for o, n in moves if o.endswith(".md")})
            for old, new in moves:
                if old.endswith(".md"):
                    self.move(old, new, author, update_links=False)
                else:  # ponytail: path-style links to these files aren't rewritten; ![[name.png]] resolves by name anyway
                    (self.root / new).parent.mkdir(parents=True, exist_ok=True)
                    (self.root / old).rename(self.root / new)
                    for r in (old, new):
                        self._credit(r, author)
                    self._prune_dirs((self.root / old).parent)
            changed = self._apply_link_edits(edits, author)
        return sorted(changed)

    def delete_folder(self, dir_: str, author: str) -> int:
        """Delete every note under dir_/ (owner only; one commit keeps it all recoverable from git). Returns the count."""
        d = self._dir(dir_)
        with self.lock:
            rels = [self.rel(p) for p in self.notes() if d and self.rel(p).startswith(d + "/")]
            if not rels:
                raise FileNotFoundError(d + "/")
            self._checkpoint(rels)
            for r in rels:
                self._unlink_note(r, author)
            for r in sorted(rels, key=lambda r: -r.count("/")):  # deepest first, so nested empty folders go too
                self._prune_dirs(self.safe_path(r).parent)
        return len(rels)

    def _link_edits(self, moves: dict[str, str], merged: str | None = None, skip=None) -> dict[str, str]:
        """Plan and validate all backlink edits before moving anything. Keys are post-move paths."""
        notes = {self.rel(p): p for p in self.notes()}
        for old, new in moves.items():
            src = notes.pop(old, self.root / old)
            if src.is_file() and not self.skipped(new):
                notes[new] = src
        by_path = {o.removesuffix(".md").lower(): n.removesuffix(".md") for o, n in moves.items()}
        # ponytail: name-only links are left alone if another note shares the old name (Obsidian would ask)
        others = Counter(link_key(r) for r in notes.keys() - moves.values())
        names: dict[str, list[str]] = {}
        for o, n in moves.items():
            names.setdefault(link_key(o), []).append(Path(n).stem)
        by_name = {k: v[0] for k, v in names.items() if len(v) == 1 and not others[k]}

        def fix(m: re.Match) -> str:
            target = m.group(2).strip()
            new = by_path.get(target.lower().removesuffix(".md")) if "/" in target else by_name.get(link_key(target))
            return f"{m.group(1)}{new}{m.group(3)}" if new else m.group(0)

        edits = {}
        for r, p in notes.items():
            text = merged if merged is not None and r in moves.values() else p.read_text(errors="replace")
            if skip and skip(r, text):
                continue
            new_text = LINK_PARTS.sub(fix, text)
            if new_text != text:
                if len(new_text.encode()) > MAX_NOTE:
                    raise PathError(f"updating links in {r} would exceed the {MAX_NOTE // 1024 // 1024} MB note limit")
                edits[r] = new_text
        return edits

    def _apply_link_edits(self, edits: dict[str, str], author: str) -> list[str]:
        for path, text in edits.items():
            self.write(path, text, author)
        return list(edits)

    def _prune_dirs(self, d: Path):
        while d != self.root and d.is_relative_to(self.root) and d.is_dir() and not any(d.iterdir()):
            d.rmdir()
            d = d.parent

    def _uncommitted(self) -> set[str]:
        if not (self.root / ".git").exists():
            return set()
        try:
            parts = self._git("status", "--porcelain", "-z", "-uall").split("\x00")
        except subprocess.CalledProcessError:
            return set()
        dirty, i = set(), 0
        while i < len(parts) and parts[i]:
            dirty.add(parts[i][3:])
            i += 2 if parts[i][0] in "RC" else 1
        return dirty

    def recent(self, n: int = 20) -> list[dict]:
        dates, dirty = self.last_commit_dates(), self._uncommitted()
        rank = {path: -i for i, path in enumerate(dates)}
        items = []
        for p in self.notes():
            rel = self.rel(p)
            uncommitted = rel in dirty
            ts = p.stat().st_mtime if uncommitted or rel not in dates else datetime.fromisoformat(dates[rel]).timestamp()
            items.append(((uncommitted, ts, 0 if uncommitted else rank.get(rel, -len(dates))),
                          {"side": self.side, "path": rel, "mtime": int(ts)}))
        items.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in items[:max(0, n)]]

    # ---------- links, tags, related ----------
    # ponytail: links and tags are computed by scanning every note per request (fine for a few thousand notes)
    def backlinks(self, rel: str, same_vault: bool = True) -> list[dict]:
        """Lines linking to note `rel`. same_vault=False: `rel` is in another vault, so a note here at the same path counts."""
        rel = self.canon(rel)
        key = link_key(rel)
        out = []
        for p in self.notes():
            if same_vault and self.rel(p) == rel:
                continue
            fence = False
            for i, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
                if line.lstrip().startswith("```"):
                    fence = not fence
                if not fence and any(link_key(t) == key for t in WIKILINK.findall(re.sub(r"`[^`\n]*`", "", line))):
                    out.append({"side": self.side, "path": self.rel(p), "line": i, "context": line.strip()[:200]})
        return out

    def outlinks(self) -> dict[str, list[str]]:
        """Every note's raw [[link]] targets (unresolved; the UI resolves names across both vaults)."""
        return {self.rel(p): sorted({t.strip() for t in WIKILINK.findall(p.read_text(errors="replace"))}) for p in self.notes()}

    def tasks(self) -> list[dict]:
        """Unchecked `- [ ]` items, plus top-level bullets under an "Open items"-style heading, per note. An item's
        `📅 YYYY-MM-DD` becomes its `due`; the note's own `due:` and `review:` dates (frontmatter) come along too, and a
        note with only those is listed with no items."""
        out = []
        for p in self.notes():
            rel = self.rel(p)
            if rel.startswith((ARCHIVE, CHANNELS, TEMPLATES)):
                continue
            text = p.read_text(errors="replace")
            fm = _frontmatter(text)[0]
            live = str(fm.get("status") or "").strip().lower() not in DONE_STATUS
            dates = {k: _day(fm.get(k)) if live else None for k in ("due", "review")}
            items, section, fence = [], "", False
            for n, line in enumerate(text.splitlines(), 1):
                if line.lstrip().startswith("```"):
                    fence = not fence
                if fence:
                    continue
                if line.startswith("#"):
                    section = line.lstrip("#").strip()
                elif m := TASK.match(line):
                    items.append(_item(n, line, m.group(1), section, True))
                elif OPEN_ITEMS.search(section) and re.match(r"[-*+] (?!\[[xX ]\])", line):
                    items.append(_item(n, line, line[2:], section, False))
            if items or any(dates.values()):
                out.append({"path": rel, "mtime": p.stat().st_mtime, "items": items, **dates})
        return sorted(out, key=lambda x: -x["mtime"])

    def tags(self) -> list[dict]:
        c = Counter()
        for p in self.notes():
            t = _frontmatter(p.read_text(errors="replace"))[0].get("tags") or []
            for x in t if isinstance(t, list) else [t]:
                c[str(x)] += 1
        return [{"tag": k, "count": v} for k, v in c.most_common()]

    def related(self, rel: str, limit: int = 8, *, strict: bool = False) -> list[dict]:
        """Semantically similar notes (Meilisearch /similar on the note's first chunk)."""
        if not self.semantic:
            return []
        rel = rel if rel.startswith("files/") else self.canon(rel)  # documents have neighbours too
        try:
            res = self.index.get_similar_documents({
                "id": hashlib.sha1(f"{rel}#0".encode()).hexdigest()[:20], "embedder": "default",
                "limit": limit * 4, "attributesToRetrieve": ["path", "title", "heading"]})
        except MeilisearchError:
            if strict:  # a scan must distinguish failed discovery from a successful search with no neighbours
                raise
            return []
        out, seen = [], {rel}
        for h in res.hits if hasattr(res, "hits") else res["hits"]:
            h = dict(h)
            if h["path"] not in seen:
                seen.add(h["path"])
                out.append({"side": self.side, "path": h["path"], "title": h["title"]})
        return out[:limit]

    # ---------- health, unlinked mentions ----------
    def last_commit_dates(self) -> dict[str, str]:
        """path -> ISO date of its last commit (one git log; mtimes are useless after a clone)."""
        if not (self.root / ".git").exists():
            return {}
        try:
            out = self._git("log", "--format=%x1e%aI", "--name-only", "--no-renames", "--", "*.md")
        except subprocess.CalledProcessError:
            return {}
        dates = {}
        for rec in out.split("\x1e")[1:]:
            date, *files = rec.strip().splitlines()
            for f in files:
                dates.setdefault(f.strip(), date)
        return dates

    def health_texts(self) -> dict[str, str]:
        """Read each note once per report. A concurrent rename can invalidate the directory listing."""
        def snapshot():
            return {self.rel(p): p.read_text(errors="replace") for p in self.notes()}

        try:
            return snapshot()
        except FileNotFoundError:
            return snapshot()

    def health(self, known: set[str], stale_days: int = 180, verify_days: int = VERIFY_DAYS, *,
               texts: dict[str, str] | None = None) -> dict:
        """Broken [[links]] (digests and archive left out: they name old paths), shared notes no other note links to (links from
        journal days, digests, archive, channels and templates don't count: a digest lists every new note), projects
        without status, notes untouched for stale_days, notes over LARGE_NOTE with their largest section,
        notes whose verified: date is older than verify_days.
        known = every link key (name and path) that resolves in any vault."""
        skip = folders(ARCHIVE, CHANNELS, JOURNAL, TEMPLATES, WEEKLY) + (("chats/",) if self.side == "private" else ())  # chat transcripts are a log
        if texts is None:
            texts = self.health_texts()
        broken, linked = [], set()
        for rel, text in texts.items():
            for match in _health_links(text):
                t = match[2].strip()
                if not t or re.search(r"\.(png|jpe?g|gif|webp|pdf)$", t, re.I):
                    continue
                k = link_key(t)
                if self.side != "private" and not rel.startswith(skip):
                    linked.add(k)
                if k not in known and t.lower().removesuffix(".md") not in known and not rel.startswith((ARCHIVE, WEEKLY)):
                    broken.append({"path": rel, "target": t})
        # Private notes can stand alone. Missing targets still count as broken links in both vaults.
        orphans = [] if self.side == "private" else [
            r for r in texts if not r.startswith(skip + (INBOX,)) and "/" in r
            and link_key(r) not in linked and not r.endswith("-moc.md")]
        # Monthly log archives live beside their parent project but have no lifecycle of their own.
        no_status = [r for r, t in texts.items() if r.startswith(PROJECTS)
                     and not {"status", "log_of"}.intersection(_frontmatter(t)[0])]
        cutoff = datetime.now().astimezone().timestamp() - stale_days * 86400
        dates = self.last_commit_dates()
        since = datetime.fromtimestamp(cutoff).date().isoformat()
        stale = sorted(({"path": r, "date": d} for r, d in dates.items()
                        if r in texts and not r.startswith(skip) and datetime.fromisoformat(d).timestamp() < cutoff
                        # Honour existing reviewed dates, including uncommitted edits.
                        and str(_frontmatter(texts[r])[0].get("reviewed") or "")[:10] < since),
                       key=lambda x: x["date"])
        # Older versions stored Keep on the note. Preserve that choice for existing notes.
        live = {r: t for r, t in texts.items() if "/" in r and not r.startswith(skip + (INBOX,)) and not r.endswith("-moc.md")
                and "reviewed" not in _frontmatter(t)[0]}
        words = {r: re.findall(r"\w+", "\n".join(l for l in _frontmatter(t)[1].splitlines() if not l.startswith("#"))) for r, t in live.items()}
        thin = [] if self.side == "private" else [
            {"path": r, "words": len(w)} for r, w in sorted(words.items()) if len(w) < THIN_WORDS]
        archivable, long_ago = [], (date.today() - timedelta(days=DUE_PAST_DAYS)).isoformat()
        for r, t in sorted(live.items()):  # finished or long past
            fm = _frontmatter(t)[0]
            status, due = str(fm.get("status") or "").strip().lower(), str(fm.get("due") or "")[:10]
            if status in DONE_STATUSES:
                archivable.append({"path": r, "why": f"status: {status}"})
            elif re.fullmatch(r"\d{4}-\d\d-\d\d", due) and due < long_ago:
                archivable.append({"path": r, "why": f"due {due}"})
        large = []
        for r, t in texts.items():  # a rollover's own notes are large on purpose
            fm = _frontmatter(t)[0] if len(t) > LARGE_NOTE and not r.startswith(skip) else None
            if fm is None or "reviewed" in fm or "log_of" in fm or fm.get("generated") is True:
                continue
            lines = t.split("\n")
            sizes = [(sum(len(x) + 1 for x in lines[h["line"]:h["end"]]), h) for h in outline(t) if h["level"] > 1]
            n, h = max(sizes, key=lambda x: x[0], default=(0, None))
            large.append({"path": r, "size": len(t), "section": f"{'#' * h['level']} {h['heading']}" if h else "", "section_size": n})
        large.sort(key=lambda x: -x["size"])
        duplicates = self.duplicates({r: w for r, w in words.items() if len(w) >= THIN_WORDS}, live)

        return {"broken": broken, "no_status": sorted(no_status), "orphans": sorted(orphans),
                "stale": stale, "thin": thin, "archivable": archivable, "large": large,
                "hidden": self.hidden(texts), "verify": self.unverified(texts, skip, verify_days),
                "duplicates": duplicates}

    def visible_health(self, report: dict, aside: set[str] | frozenset[str]) -> dict:
        """Apply dismissals only for display. Other checks need the original findings."""
        if not aside:
            return report
        out = report.copy()
        for kind in ("stale", "thin", "archivable", "large"):
            out[kind] = [x for x in report[kind] if health_note_key(self.side, x["path"], kind) not in aside]
        out["orphans"] = [p for p in report["orphans"] if health_note_key(self.side, p, "orphan") not in aside]
        out["duplicates"] = [x for x in report["duplicates"]
                             if health_pair_key(self.side, x["path"], x["other"]) not in aside]
        return out

    @staticmethod
    def unverified(texts: dict[str, str], skip: tuple[str, ...], days: int) -> list[dict]:
        """Notes whose verified: (checked against the live system) is older than `days`, oldest first. Opt-in: notes
        without the key are left out. A value that isn't a date is listed as it is (sorts first) so it gets fixed."""
        since, out = date.today() - timedelta(days=days), []
        for r, t in texts.items():
            fm = _frontmatter(t)[0]
            if "verified" not in fm or r.startswith(skip):
                continue
            raw = "" if fm["verified"] is None else str(fm["verified"])
            try:
                d = date.fromisoformat(raw[:10])  # date, datetime (YAML parses both) or a quoted string
            except ValueError:
                out.append(("", {"path": r, "verified": raw}))
                continue
            if d < since:
                out.append((d.isoformat(), {"path": r, "verified": d.isoformat()}))
        return [x for _, x in sorted(out, key=lambda k: (k[0], k[1]["path"]))]

    def hidden(self, texts: dict[str, str] | None = None) -> list[dict]:
        """Notes with invisible characters (HIDDEN) that can hide text from the owner but not from an AI; archive left out.
        A BOM at the very start doesn't count."""
        # ponytail: reads every note on each call (the header polls it once a minute); cache by mtime if vaults get huge
        out = []
        rows = texts.items() if texts is not None else ((self.rel(p), p.read_text(errors="replace"))
                                                       for p in self.notes() if not self.rel(p).startswith(ARCHIVE))
        for r, text in rows:
            if not r.startswith(ARCHIVE) and (n := len(HIDDEN.findall(text.removeprefix("\ufeff")))):
                out.append({"path": r, "count": n})
        return sorted(out, key=lambda x: x["path"])

    def combine_candidates(self) -> list[tuple[str, str]]:
        """Pairs of semantic neighbours in the same folder: what the "could be combined" scan asks the model about.
        MOCs and top-level notes are left out (not notes marked reviewed:: that's about staleness, not contradictions)."""
        skip = folders(ARCHIVE, CHANNELS, JOURNAL, TEMPLATES, INBOX, WEEKLY)
        if self.side == "private":
            skip += ("chats/",)
        live = {self.rel(p) for p in self.notes()}
        live = {r for r in live if "/" in r and not r.startswith(skip) and not r.endswith("-moc.md")}
        return sorted({tuple(sorted((r, o["path"]))) for r in live for o in self.related(r, 4, strict=True)
                       if o["path"] in live and o["path"].rsplit("/", 1)[0] == r.rsplit("/", 1)[0]})

    @staticmethod
    def _duplicate_layout(text: str) -> tuple[set[str], bool]:
        """Section names and whether fenced output makes up most of the note."""
        body = _frontmatter(text)[1]
        sections, fenced = set(), 0
        for line, outside in _markdown_lines(body.splitlines()):
            if not outside:
                fenced += len(line)
            elif (m := HEADING.match(line)) and len(m[1]) > 1:
                sections.add(m[2].casefold())
        return sections, fenced > len(body) / 2

    def duplicates(self, words: dict[str, list[str]], texts: dict[str, str] | None = None, min_overlap: float = 0.5) -> list[dict]:
        """Pairs where most of the smaller note's text is in the other. Candidates come from semantic neighbours (cheap);
        the overlap of 5-word runs decides (same topic isn't duplication: a MOC and its notes score high semantically)."""
        if not self.semantic:
            return []
        sh = {r: {" ".join(w[i:i + 5]).lower() for i in range(len(w) - 4)} for r, w in words.items()}
        out, seen, layouts = [], set(), {}
        for r in words:
            h = self.hashes.get(r)
            if (hit := self._near.get(r)) is None or hit[0] != h:  # one /similar call per changed note, not per note
                try:
                    hit = self._near[r] = (h, [x["path"] for x in self.related(r, 5, strict=True)])
                except MeilisearchError:
                    continue  # a temporary failure must not cache "no neighbours" until the next edit
            for o in hit[1]:
                pair = tuple(sorted((r, o)))
                if o not in sh or pair in seen or not sh[r] or not sh[o]:
                    continue
                seen.add(pair)
                ov = len(sh[r] & sh[o]) / min(len(sh[r]), len(sh[o]))
                if ov < min_overlap:
                    continue
                # Inventory records often share a template or large blocks of command output.
                # Require a near-copy in those cases. Only inspect layouts for borderline pairs.
                if texts is not None and ov < 0.8:
                    for p in pair:
                        if p not in layouts:
                            layouts[p] = self._duplicate_layout(texts[p])
                    a, code_a = layouts[r]
                    b, code_b = layouts[o]
                    common = len(a & b)
                    if (code_a and code_b) or (common >= 3 and common >= 0.75 * max(len(a), len(b))):
                        continue
                out.append({"path": pair[0], "other": pair[1], "overlap": round(ov, 2)})
        return sorted(out, key=lambda d: -d["overlap"])

    @staticmethod
    def mention_terms(rel: str, text: str) -> list[str]:
        """What a note is called in prose: its name with spaces, frontmatter title/aliases, and its # heading."""
        fm, body = _frontmatter(text)
        terms = [Path(rel).stem.replace("-", " ").replace("_", " ")]
        terms += [str(fm["title"])] if fm.get("title") else []
        terms += _aliases(fm)
        if h := re.search(r"^# (.+)$", body, re.M):
            terms.append(h.group(1).strip())
        return sorted({t for t in terms if len(t) >= 4}, key=len, reverse=True)

    def unlinked(self, terms: list[str], target_key: str, exclude: str) -> list[dict]:
        """Lines that mention one of `terms` as plain text in notes that don't already link to the target."""
        if not terms:
            return []
        pat = re.compile(r"(?<![\w\[/-])(" + "|".join(re.escape(t) for t in terms) + r")(?![\w\]-])", re.I)
        out = []
        for p in self.notes():
            rel = self.rel(p)
            if rel == exclude or rel.startswith((ARCHIVE, CHANNELS)):
                continue
            text = p.read_text(errors="replace")
            if any(link_key(t) == target_key for t in WIKILINK.findall(text)):
                continue
            lines = text.splitlines()
            fm_lines = lines.index("---", 1) + 1 if lines[:1] == ["---"] and "---" in lines[1:] else 0
            fence = False
            for i, line in enumerate(lines, 1):
                if line.lstrip().startswith("```"):
                    fence = not fence
                if fence or i <= fm_lines or line.startswith("#"):
                    continue
                clean = re.sub(r"\[\[[^\[\]\n]*\]\]|`[^`]*`|\[[^\[\]\n]*\]\([^)\n]*\)|https?://\S+", lambda m: " " * len(m.group(0)), line)
                if m := pat.search(clean):
                    out.append({"side": self.side, "path": rel, "line": i, "term": m.group(1), "context": line.strip()[:200]})
                    break
        return out

    def link_mention(self, rel: str, line: int, term: str, target: str, author: str):
        """Turn the first plain-text `term` on `line` into [[target]] (or [[target|term]] when they differ)."""
        p = self.safe_path(rel)
        with self.lock:
            lines = p.read_text().split("\n")
            if not 1 <= line <= len(lines):
                raise ValueError("that line no longer exists")
            l = lines[line - 1]
            clean = re.sub(r"\[\[[^\[\]\n]*\]\]|`[^`]*`|\[[^\[\]\n]*\]\([^)\n]*\)|https?://\S+", lambda m: " " * len(m.group(0)), l)
            m = re.compile(r"(?<![\w\[/-])" + re.escape(term) + r"(?![\w\]-])", re.I).search(clean)
            if not m:
                raise ValueError("the mention is no longer on that line; reload")
            word = l[m.start():m.end()]
            link = f"[[{target}]]" if word.lower() == target.lower() else f"[[{target}|{word}]]"
            lines[line - 1] = l[:m.start()] + link + l[m.end():]
            self.write(rel, "\n".join(lines), author)

    # ---------- attachments (images pasted into notes; kept in the vault and in git) ----------
    def add_attachment(self, filename: str, data: bytes) -> str:
        ext = Path(filename).suffix.lower()
        if ext not in IMAGE_TYPES:
            raise PathError("only png, jpg, gif and webp images can be attached")
        if len(data) > 15 * 1024 * 1024:
            raise PathError("image is larger than 15 MB")
        stem = re.sub(r"[^\w-]+", "-", Path(filename).stem).strip("-")[:40] or "image"
        base, i = f"{datetime.now():%Y%m%d-%H%M%S}-{stem}", 1
        name = base + ext
        d = self.root / ATTACHMENTS
        with self.lock:
            d.mkdir(parents=True, exist_ok=True)
            if not self.inside(d):
                raise PathError(f"{ATTACHMENTS} is a link out of the vault")
            while (d / name).exists():  # two pastes in the same second
                i += 1
                name = f"{base}-{i}{ext}"
            (d / name).write_bytes(data)
            self.authors.setdefault(f"{ATTACHMENTS}{name}", set()).add("owner (web UI)")
        return f"{ATTACHMENTS}{name}"

    def attachment(self, ref: str) -> Path:
        """An image in the vault by path, or by bare file name (Obsidian ![[name.png]]) anywhere in it."""
        if "/" not in ref:
            hit = next((p for p in self.root.rglob(glob.escape(ref))  # a name, not a pattern: "*.png", "shot[1].png"
                        if not any(x.startswith(".") for x in p.relative_to(self.root).parts)), None)
            ref = self.rel(hit) if hit else ref
        p = (self.root / ref).resolve()
        if (not p.is_relative_to(self.root) or p.suffix.lower() not in (*IMAGE_TYPES, ".pdf") or not p.is_file()
                or any(x.startswith(".") for x in p.relative_to(self.root).parts)):
            raise FileNotFoundError(ref)
        return p

    # ---------- documents ----------
    def add_file(self, filename: str, data: bytes) -> str:
        from .convert import to_markdown
        name = Path(filename).name
        if not name or name.startswith("."):
            raise PathError("invalid filename")
        self.files_dir.mkdir(parents=True, exist_ok=True)
        dest, side = self.files_dir / name, self.files_dir / (name + ".txt")
        try:  # converted before anything is written: a failed re-upload leaves the old document intact
            text = to_markdown(data, Path(name).suffix)[0]
        except Exception:  # ConvertError, but also zip, xml and value errors from a broken file
            raise PathError(f"can't read {name}: supported are PDF, Word, PowerPoint, Excel, HTML and text files") from None
        # Stage both files on the same filesystem. Conversion and staging can run in
        # parallel, but publication, deletion and index updates must stay in order.
        with tempfile.TemporaryDirectory(dir=self.files_dir) as tmp:
            raw, extracted, backup = (Path(tmp) / n for n in ("raw", "text", "previous"))
            raw.write_bytes(data)
            extracted.write_text(text)
            with self.lock:
                # "x.txt" next to "x" is x's extracted text: refuse names that would be taken for one, or hide one
                if (name.endswith(".txt") and (self.files_dir / name[:-4]).is_file()) or (side.is_file() and not dest.is_file()):
                    raise PathError(f"{name} clashes with another document's name; rename it")
                if dest.is_file():
                    shutil.copyfile(dest, backup)
                raw.replace(dest)
                try:
                    extracted.replace(side)
                except OSError:
                    if backup.exists():
                        backup.replace(dest)
                    else:
                        dest.unlink()
                    raise
                self.index_text(f"files/{name}", text, source="file")
        return f"files/{name}"

    def _file(self, name: str) -> Path:
        p = self.files_dir / Path(name).name
        if not Path(name).name or name.startswith(".") or p.suffix == ".txt" and (self.files_dir / p.stem).exists():
            raise PathError(f"invalid document name: {name!r}")
        return p

    def list_files(self) -> list[dict]:
        if not self.files_dir.is_dir():
            return []
        with self.lock:
            return sorted(({"side": self.side, "name": f.name, "path": f"files/{f.name}", "size": f.stat().st_size,
                            "mtime": int(f.stat().st_mtime)}
                           for f in self.files_dir.iterdir()
                           if f.is_file() and not (f.suffix == ".txt" and (self.files_dir / f.stem).exists())),
                          key=lambda d: -d["mtime"])

    def delete_file(self, name: str):
        """Permanent: documents are not in git. Removes original, extracted text and search entries."""
        with self.lock:
            p = self._file(name)
            if not p.is_file():
                raise FileNotFoundError(f"files/{name}")
            p.unlink()
            (self.files_dir / (p.name + ".txt")).unlink(missing_ok=True)
            self.unindex(f"files/{p.name}")

    # ---------- git: sync, history, changes, undo ----------
    def _git(self, *a: str, env: dict | None = None) -> str:
        # quotePath off: git prints "bøker.md" as is, not quoted with octal escapes
        return subprocess.run(["git", "-C", str(self.root), "-c", "core.quotePath=false", *a], check=True,
                              capture_output=True, text=True, timeout=120, env=env).stdout

    def _log(self, *a: str) -> list[dict]:
        """Commits as {commit, date, author, subject, actors{path: [actor, ...]}, clients{(path, actor): label}, files[(status, path)]}."""
        if not (self.root / ".git").exists():
            return []
        try:
            out = self._git("log", "--format=%x1e%H%x1f%aI%x1f%an%x1f%B%x1f", "--name-status", "--no-renames", *a)
        except subprocess.CalledProcessError:
            return []  # e.g. no commits yet
        commits = []
        # a record starts at \x1e + hash + \x1f, so a message containing \x1e or \x1f can't break the parse
        for rec in re.split(r"\x1e(?=[0-9a-f]{40,64}\x1f)", out)[1:]:
            h, date, rest = rec.split("\x1f", 2)
            author, rest = rest.split("\x1f", 1)
            body, files = rest.rsplit("\x1f", 1)
            actors = {}  # several actors can edit one path between two commits: keep them all
            for m in re.finditer(r"^Changed-by: (.+?)\t(.+)$", body, re.M):
                actors.setdefault(m.group(1), []).append(m.group(2))
            clients = {(m[1], m[2]): m[3] for m in re.finditer(r"^Changed-with: (.+?)\t(.+?)\t(.+)$", body, re.M)}
            commits.append({"commit": h, "date": date, "author": author, "subject": body.split("\n")[0],
                            "actors": actors, "clients": clients,
                            "files": [tuple(l.split("\t", 1)) for l in files.strip().splitlines() if "\t" in l]})
        return commits

    def pending_authors(self, rel: str) -> list[str]:
        """Who changed a note since the last commit: known before git records it."""
        with self.lock:
            return sorted(self.authors.get(self.canon(rel), ()))

    def history(self, rel: str, limit: int = 50) -> list[dict]:
        rel = self.canon(rel)
        return [{"commit": c["commit"], "date": c["date"], "subject": c["subject"],
                 "actor": ", ".join(c["actors"].get(rel) or [c["author"]]),
                 **_with_client(", ".join(x for (path, _), x in c["clients"].items() if path == rel))}
                for c in self._log(f"-n{limit}", "--", rel)]

    def changes(self, since: str, limit: int = 3000, actor: str = "", path: str = "") -> list[dict]:
        """Per-file edits since an ISO date, excluding the owner's own web edits. Edits git hasn't committed yet come
        first, with an empty commit. client: what the agent's client calls itself, if it said (unverified). actor: only edits whose actor name contains it (any case). path: one note only.
        limit counts commits: each agent write is one, so it's sized for a busy week."""
        out = []
        with self.lock:
            pending = sorted(self.authors.items())
            clients = {k: ", ".join(sorted(x)) for k, x in self.clients.items()}
        for rel, actors in pending:  # not `path`: that's the filter argument, used again below
            if not rel.endswith(".md") or self.skipped(rel) or (path and rel != path):
                continue
            p = self.root / rel
            status = "deleted" if not p.exists() else "created" if self.content_at("HEAD", rel) is None else "edited"
            date = datetime.fromtimestamp(p.stat().st_mtime if p.exists() else time.time()).astimezone().isoformat()
            out += [{"side": self.side, "commit": "", "date": date, "path": rel, "status": status,
                     "actor": a, "subject": "not committed yet", **_with_client(clients.get((rel, a)))} for a in sorted(actors) if not a.startswith("owner")]
        for c in self._log(f"--since={since}", f"-n{limit}", *(["--", path] if path else [])):
            for status, rel in c["files"]:
                if not rel.endswith(".md") or self.skipped(rel):
                    continue
                for who in c["actors"].get(rel) or [c["author"]]:  # an agent's edit shows even if the owner also edited
                    if not who.startswith("owner"):
                        out.append({"side": self.side, "commit": c["commit"], "date": c["date"], "path": rel,
                                    "status": {"A": "created", "D": "deleted"}.get(status, "edited"),
                                    "actor": who, "subject": c["subject"], **_with_client(c["clients"].get((rel, who)))})
        return [c for c in out if actor.lower() in c["actor"].lower()] if actor else out

    def diff(self, commit: str, rel: str) -> str:
        """A commit's change to the note; commit "" = changes not committed yet."""
        rel = self.canon(rel)
        if not commit:  # against the last commit; a note git doesn't track yet shows as all new
            p = self.root / rel
            old, new = self.content_at("HEAD", rel) or "", p.read_text() if p.exists() else ""
            return "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"a/{rel}", f"b/{rel}"))
        return self._git("show", "--format=", _commit(commit), "--", rel)

    def unseen(self, rel: str, since: str) -> dict | None:
        """What agents changed in a note since an ISO date, against the note as it was before their first edit:
        who, how many edits, the 1-based lines of today's note they added or changed, and the text they replaced or
        removed, placed at the line where it used to be. Each carries by/at: the edit that wrote or removed it (agent
        writes are committed one by one, so a commit is one edit; edits in one commit share it). None if no agent
        touched it."""
        rel = self.canon(rel)
        edits = [c for c in self.changes(since, path=rel) if c["path"] == rel]
        if not edits:
            return None
        first = next((c["commit"] for c in reversed(edits) if c["commit"]), "")  # newest first: the oldest commit is last
        old = (self.content_at(f"{first}^", rel) if first else self.content_at("HEAD", rel)) or ""
        p = self.root / rel
        new = p.read_text() if p.exists() else ""
        a, b = old.splitlines(), new.splitlines()
        # replay the edits oldest first, carrying who wrote each line and which of the old lines each edit removed
        steps = []  # (commit, [actors], date)
        for c in reversed(edits):  # oldest first; an uncommitted edit ("") is newest
            if steps and steps[-1][0] == c["commit"]:
                steps[-1][1].append(c["actor"])
            else:
                steps.append((c["commit"], [c["actor"]], c["date"]))
        count, lines, attr, origin, removed = len(steps), a, [None] * len(a), list(range(len(a))), {}

        def step(text, who):  # who None: someone else's change in between (the owner's): carried, not credited
            nonlocal lines, attr, origin
            nl, na, no = text.splitlines(), [], []
            for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, lines, nl, autojunk=False).get_opcodes():
                if op == "equal":
                    na += attr[i1:i2]; no += origin[i1:i2]
                    continue
                for k in range(i1, i2):
                    if who and origin[k] is not None:
                        removed.setdefault(origin[k], who)
                na += [who] * (j2 - j1); no += [None] * (j2 - j1)
            lines, attr, origin = nl, na, no

        if len(steps) > REPLAY:  # ponytail: older edits are credited jointly (each step costs ~2 git calls)
            older, steps = steps[:-REPLAY], steps[-REPLAY:]
            step(self.content_at(f"{steps[0][0]}^", rel) or "",
                 (", ".join(sorted({x for s in older for x in s[1]})), older[-1][2]))
        for commit, actors, date in steps:
            if commit:
                step(self.content_at(f"{commit}^", rel) or "", None)
                step(self.content_at(commit, rel) or "", (", ".join(sorted(set(actors))), date))
            else:
                step(new, (", ".join(sorted(set(actors))), date))
        step(new, None)
        by = lambda w: {"by": w[0], "at": w[1]} if w else {}
        changed, was = [], []
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if op in ("replace", "insert"):
                changed += [{"line": n + 1, **by(attr[n])} for n in range(j1, j2) if attr[n]]
            if op in ("replace", "delete"):
                # A single diff hunk can include adjacent owner and agent edits. Keep only
                # consecutive runs of original lines actually removed by agents.
                k = i1
                while k < i2:
                    if k not in removed:
                        k += 1
                        continue
                    start = k
                    while k < i2 and k in removed:
                        k += 1
                    who = [removed[n] for n in range(start, k)]
                    was.append({"line": min(j1 + start - i1, j2) + 1, "text": "\n".join(a[start:k])[:2000],
                                "by": ", ".join(sorted({w[0] for w in who})), "at": max(w[1] for w in who)})
        return {"actors": sorted({c["actor"] for c in edits}), "edits": count, "changed": changed, "was": was}

    def content_at(self, rev: str, rel: str) -> str | None:
        try:
            return self._git("show", f"{rev}:{rel}")
        except subprocess.CalledProcessError:
            return None  # file did not exist in that revision

    def version(self, commit: str, rel: str) -> str | None:
        rel = self.canon(rel)
        return self.content_at(_commit(commit), rel)

    def undo(self, commit: str, rel: str, author: str):
        """Revert one edit, but only if nothing changed the note afterwards."""
        commit = _commit(commit)
        rel = self.canon(rel)
        p = self.safe_path(rel)
        with self.lock:
            after, before = self.content_at(commit, rel), self.content_at(f"{commit}^", rel)
            current = p.read_text() if p.exists() else None
            if current != after:
                raise ConflictError(rel, self.revision(current),
                                    "the note changed after this edit; use History to restore a version instead")
            if before is None:
                self.delete(rel, author)
            else:
                self.write(rel, before, author)

    def restore(self, commit: str, rel: str, author: str, base_revision: str | None = None):
        rel = self.canon(rel)
        with self.lock:
            content = self.content_at(_commit(commit), rel)
            if content is None:
                raise FileNotFoundError(f"{rel} does not exist in {commit[:8]}")
            p = self.safe_path(rel)
            current = self.revision(p.read_text() if p.exists() else None)
            if base_revision is not None and current != base_revision:
                raise ConflictError(rel, current, "The note changed. Reopen it and check before restoring.")
            if current:
                self._checkpoint([rel])
            self.write(rel, content, author, current)

    def _commit_all(self) -> str:
        """Commits everything pending; returns the new commit's hash, or "" when there was nothing to commit."""
        self._git("add", "-A", "--", ".", DRAFT_EXCLUDE)
        if subprocess.run(["git", "-C", str(self.root), "diff", "--cached", "--quiet"]).returncode:
            trailers = "\n".join(f"Changed-by: {path}\t{a}"
                                  for path, actors in sorted(self.authors.items()) for a in sorted(actors))
            trailers += "".join(f"\nChanged-with: {path}\t{a}\t{', '.join(sorted(labels))}"
                                for (path, a), labels in sorted(self.clients.items()))
            self._git("commit", "-q", "-m", f"hjernefnutt: {time.strftime('%Y-%m-%dT%H:%M:%S%z')}\n\n{trailers}")
            authors = dict(self.authors)
            self.authors.clear()
            self.clients.clear()
            commit = self._git("rev-parse", "HEAD").strip()
            if self.on_commit:
                self.on_commit(commit, authors)
            return commit
        self.authors.clear()  # clean index: no-op saves and reverted edits have no pending author
        self.clients.clear()
        return ""

    def check_generated(self, rel: str):
        """Call under the writer lock, including when applying a delayed approval."""
        p = self.safe_path(rel)
        if p.exists() and _frontmatter(p.read_text(errors="replace"))[0].get("generated") is True:
            raise PathError(f"{rel} is generated (generated: true) and rewritten automatically; don't edit it.")

    def agent_write(self, operation, *args, client: str = "", **kwargs):
        """Keep pending owner edits, this mutation and its commit separate from concurrent writers.
        client: a label the agent's client chose, recorded next to the author."""
        with self.lock:
            self.commit_now()
            self._client = client
            try:
                result = operation(*args, **kwargs)
            finally:
                self._client = ""
            return result, self.commit_now()

    def commit_now(self) -> str:
        """Commit what is pending right away, after an agent's write: one commit per write lets git (and the UI's
        change marks) tell which agent wrote which line. Pushing stays with git_sync. Returns the commit ("" if none)."""
        if not (self.root / ".git").exists():
            return ""
        with self.lock:
            if self._rebasing():
                return ""
            try:
                return self._commit_all()
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:  # git_sync retries and reports it
                log.warning("%s: commit after agent write failed: %s", self.name, e)
                return ""

    def _rebasing(self) -> bool:
        return any((self.root / ".git" / d).exists() for d in ("rebase-merge", "rebase-apply"))

    def has_remote(self) -> bool:
        if not (self.root / ".git").exists():
            return False
        try:
            return bool(self._git("remote").strip())
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            return False

    def git_sync(self):
        if not (self.root / ".git").exists():
            return
        with self.sync_lock:  # one sync at a time; self.lock only around local steps, so writes don't wait on the network
            try:
                with self.lock:
                    if self._rebasing():  # e.g. left by hand or an older version: committing now would commit conflict markers
                        raise subprocess.CalledProcessError(1, "git", stderr="a rebase is in progress in the vault; "
                                                            "finish it or run `git rebase --abort` there")
                    self._commit_all()
                if self._git("remote").strip():  # no remote = local-only vault, commit only
                    self._git("fetch", "-q")
                    with self.lock:  # rewrites the working tree: no note writes meanwhile
                        self._commit_all()  # what was written during the fetch: the rebase starts from a clean tree
                        parked = self._rebase()  # files the rebase changes reach the index through the watcher
                    if parked:
                        try:
                            self._git("push", "-q", *parked)
                        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:  # the local branch keeps them
                            log.warning("%s: pushing %s failed: %s", self.name, parked[1], e)
                    self._git("push", "-q")
                self.git_error = ""
                self.last_sync = datetime.now(timezone.utc).isoformat(timespec="seconds")
                self.synced_at = time.monotonic()
            except subprocess.CalledProcessError as e:
                self.git_error = (e.stderr or str(e)).strip()[-500:]
                log.error("%s: git sync failed: %s", self.name, self.git_error)
            except subprocess.TimeoutExpired:
                self.git_error = "git timed out"
            except Exception as e:  # e.g. OSError when fork fails: still a failed round, so whoami and the notification see it
                self.git_error = f"{type(e).__name__}: {e}"[-500:]
                log.exception("%s: git sync failed", self.name)
            self._count_sync()

    def _rebase(self) -> tuple[str, str] | None:
        """Rebase onto the upstream, like pull --rebase. Where both sides only added lines at the same spot (two agents
        appending to one log), keep both, the remote's first. Any other conflict parks our commits on a side branch and
        takes the remote's version (_park), so sync never stops and nothing is lost. Returns (remote, branch) to push
        when it parked. The caller holds self.lock."""
        try:
            self._git("rebase", "-q", "--autostash")
            return None
        except subprocess.TimeoutExpired:
            self._abort_rebase()
            raise
        except subprocess.CalledProcessError:
            if not self._rebasing():  # not a conflict (no upstream, …): report it as before
                raise
        while True:  # one round per commit that conflicts
            files = [f for f in self._git("diff", "--name-only", "--diff-filter=U").split("\n") if f]
            if not files or not all(self._keep_both(f) for f in files):
                return self._park(files)
            self._git("add", "--", *files)
            try:
                self._git("-c", "core.editor=true", "rebase", "--continue")
                return None
            except subprocess.CalledProcessError:
                if not self._rebasing():
                    raise

    def _keep_both(self, rel: str) -> bool:
        """Resolve a conflicted note if every conflict is two additions at the same spot (an empty common base); False
        (file untouched) otherwise."""
        if not rel.endswith(".md"):
            return False
        try:
            self._git("checkout", "--conflict=diff3", "--", rel)  # the markers again, now with the common base
        except subprocess.CalledProcessError:  # deleted on one side
            return False
        p = self.root / rel
        hunks = CONFLICT.findall(text := p.read_text())
        if not hunks or any(base for _, base, _ in hunks):
            return False
        # in a rebase the first side is the remote (what we replay onto), the second our commit
        merged = CONFLICT.sub(lambda m: m.group(1) + m.group(3), text)
        if re.search(r"^(<{7}|\|{7}|>{7})( |$)", merged, re.M):  # a marker the pattern didn't pair up
            return False
        p.write_text(merged)
        return True

    def _park(self, files: list[str]) -> tuple[str, str]:
        """Give up on the rebase: keep our commits on hjernefnutt/conflict-<UTC time>, match the remote, tell the owner."""
        self._abort_rebase()
        remote = self._git("config", f"branch.{self._git('rev-parse', '--abbrev-ref', 'HEAD').strip()}.remote").strip()
        branch = "hjernefnutt/conflict-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        self._git("branch", branch)
        self._git("reset", "-q", "--hard", "@{u}")
        self.git_conflict = f"{branch}: {', '.join(files) or 'unknown files'}"
        log.warning("%s: sync conflict; local commits kept on %s", self.name, self.git_conflict)
        if self.notify:
            self.notify(f"hjernefnutt: {self.side} vault sync conflict",
                        f"These notes changed both here and on the remote: {', '.join(files)}. The vault now matches "
                        f"the remote; the local changes are on branch {branch}. Merge them back by hand.")
        return remote, branch

    def _abort_rebase(self):
        if self._rebasing():
            subprocess.run(["git", "-C", str(self.root), "rebase", "--abort"], capture_output=True, timeout=120)

    def _count_sync(self):
        """Tell the owner once when sync has failed 3 rounds in a row (one failure is often a network blip), and once
        when it works again."""
        if self.git_error:
            self.git_fails += 1
            if self.git_fails == 3 and self.notify:
                self.notify(f"hjernefnutt: {self.side} vault git sync failing",
                            f"git sync of the {self.side} vault failed 3 times in a row:\n{self.git_error[-300:]}")
        else:
            if self.git_fails >= 3 and self.notify:
                self.notify(f"hjernefnutt: {self.side} vault git sync works again",
                            f"git sync of the {self.side} vault works again.")
            self.git_fails = 0

    def sync_round(self, push_interval: int = 0):
        """One git_loop round: a full sync (commit, pull, push) once push_interval has passed since the last one, or
        while the last one failed (so failures are retried and reported every round); otherwise just commit locally."""
        if self.git_error or time.monotonic() - self.synced_at >= push_interval:
            self.git_sync()
        else:
            self.commit_now()

    async def git_loop(self, interval: int = 60, push_interval: int = 0):
        while True:
            try:
                await asyncio.to_thread(self.sync_round, push_interval)
            except Exception as e:  # what git_sync doesn't catch (e.g. OSError from fork) must not end the loop
                log.exception("%s: git sync round failed", self.name)
                self.git_error = f"{type(e).__name__}: {e}"[-500:]
                self._count_sync()
            try:
                await asyncio.to_thread(self.retry_failed)
                await asyncio.to_thread(self.save_vectors)
            except Exception:  # Meilisearch unreachable: try again next round
                log.exception("%s: index check failed", self.name)
            await asyncio.sleep(interval)

RERANK_POOL = 30  # candidates the reranker sees
LOG_WEIGHT = 0.9  # log chunks' score is multiplied by this: a body hit with a similar score ranks first (scores cluster within ~0.05)
RRF_K = 10  # blend: on 22 real questions, reranker alone 18/22 top-1 but 3 regressions; blended 21/22 in top 3, 2 minor


def search_all(vaults: list["Vault"], q: str, limit: int = 10, semantic_ratio: float = 0.5, rerank=None,
               per_note: bool = False, folder: str = "", tag: str = "", where: dict | None = None,
               every_word: bool = False) -> list[dict]:
    """Federated search: hits from several vaults ranked together by Meilisearch. With `rerank(q, texts) -> scores | None`
    a larger pool is fetched and the reranker's order is blended with Meilisearch's (reciprocal rank fusion).
    per_note: only the best chunk of each note, so one long note can't fill every slot (chat, 22 test questions:
    8 different notes per answer instead of 4.8, same hit rate). folder: only notes under that folder.
    where: notes only, narrowed on PROPERTIES (the other keys are the caller's to check). every_word: no partial matches."""
    by_name = {v.name: v for v in vaults}
    n = max(limit, RERANK_POOL) if rerank else limit
    for ratio, w in ((semantic_ratio, where), (0, where), (0, None)):
        try:
            res = vaults[0].meili.multi_search([v._query(q, ratio, bool(rerank), per_note, folder, tag, w, every_word)
                                                for v in vaults], federation={"limit": n})
            break
        except MeilisearchApiError:  # embedder or filterable attributes still being set up: keyword-only, then unfiltered
            if not ratio and not w:
                raise
    hits = res["hits"]
    for h in hits:
        if h.get("kind") == "log":
            h["_rankingScore"] = (h.get("_rankingScore") or 0) * LOG_WEIGHT
    hits.sort(key=lambda h: -(h.get("_rankingScore") or 0))  # stable: ties keep Meilisearch's order
    if rerank and len(hits) > 1:
        scores = rerank(q, [f"{h['title']} — {h['heading']}\n{h.get('body', '')}"[:2000] for h in hits])
        if scores and len(scores) == len(hits):
            by_score = {i: r for r, i in enumerate(sorted(range(len(hits)), key=lambda i: -scores[i]))}
            hits = [hits[i] for i in sorted(range(len(hits)), key=lambda i: -(1 / (RRF_K + i) + 1 / (RRF_K + by_score[i])))]
    return [{"side": by_name[h["_federation"]["indexUid"]].side, "path": h["path"], "title": h["title"],
             "heading": h["heading"], "source": h["source"], "snippet": h["_formatted"].get("body", ""),
             "tags": h.get("tags") or [], "score": round(h.get("_rankingScore") or 0, 3)}
            for h in hits[:limit]]


def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')
