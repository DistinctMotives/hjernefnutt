"""What goes out through NOTIFY_URL on a schedule: one morning summary of due dates, and batched agent writes.

Dates live in the notes themselves (a task's `📅 YYYY-MM-DD`, a note's `due:` or `review:`), so there is nothing to
store here except the day the last summary went out and the agent writes not yet reported."""
import asyncio
import functools
import json
import logging
import subprocess
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from .vault import DONE_STATUS, _day, _frontmatter

log = logging.getLogger("hjernefnutt.reminders")
MAX_LINES = 12  # one message, however many dates agents write
WINDOW = 4  # hours after REMIND_HOUR it may still go out (a late start); after that the day is skipped, never sent at night


def dated(vaults: dict) -> list[dict]:
    """Every open dated thing in both vaults, oldest date first: {side, path, line, text, raw, date, kind (task|due|review)};
    raw is the task's whole line (empty for a note's own date)."""
    out = [x for side, v in vaults.items() for x in dated_in(side, v.tasks())]
    return sorted(out, key=lambda x: (x["date"], x["side"], x["path"], x["line"]))


def dated_in(side: str, notes: list[dict]) -> list[dict]:
    """The dated things in one vault's Vault.tasks() output, unsorted."""
    out = []
    for t in notes:
        out += [{"side": side, "path": t["path"], "line": i["line"], "text": i["text"], "raw": i["raw"],
                 "checkbox": i["checkbox"], "date": i["due"], "kind": "task"}
                for i in t["items"] if i["due"]]
        out += [{"side": side, "path": t["path"], "line": 0, "text": "", "raw": "", "date": t[k], "kind": k}
                for k in ("due", "review") if t.get(k)]
    return out


def summary(items: list[dict], today: date) -> tuple[str, str] | None:
    """(title, text) for what's overdue, due today or up for review; None when nothing is. Private notes are only
    counted: the notification service never sees their text or names."""
    day = today.isoformat()
    groups = [("Overdue", [x for x in items if x["date"] < day and x["kind"] != "review"]),
              ("Due today", [x for x in items if x["date"] == day and x["kind"] != "review"]),
              ("To review", [x for x in items if x["date"] <= day and x["kind"] == "review"])]
    if not any(g for _, g in groups):
        return None
    title = "hjernefnutt: " + ", ".join(f"{len(g)} {name.lower()}" for name, g in groups if g)
    lines, left = [], MAX_LINES
    for name, g in groups:
        if not g:
            continue
        shared = [x for x in g if x["side"] != "private"]
        lines.append(name)
        show = shared[:left]
        left -= len(show)
        for x in show:
            note = x["path"].removesuffix(".md")
            what = f"{x['text']} ({note})" if x["text"] else note
            lines.append(f"  {x['date'] + '  ' if name == 'Overdue' else ''}{what}")
        if more := len(shared) - len(show):
            lines.append(f"  + {more} more")
        if hidden := len(g) - len(shared):
            lines.append(f"  + {hidden} in the private vault")
    return title, "\n".join(lines)


def push(v, x: dict, author: str, days: int = 7, today: date | None = None) -> str:
    """Move a dated thing `days` past today, or past its own date if that's later still. A task gets its `📅` changed on
    that one line, and only if the line still reads `raw`; a note's due:/review: is set in its properties."""
    today = today or datetime.now().date()
    new = (max(today, date.fromisoformat(x["date"])) + timedelta(days=days)).isoformat()
    if x["kind"] in ("due", "review"):
        with v.lock:
            fm = _frontmatter(v.read(x["path"]))[0]
            if _day(fm.get(x["kind"])) != x["date"]:
                raise ValueError("that date changed in the note")
            v.update_properties(x["path"], {x["kind"]: new}, [], author)
        return new
    text = v.read(x["path"])
    lines = text.split("\n")
    same = lambda i: 0 <= i < len(lines) and lines[i].rstrip("\r") == x["raw"]
    i = x["line"] - 1 if same(x["line"] - 1) else next((j for j in range(len(lines)) if same(j)), -1)
    if i < 0 or f"📅 {x['date']}" not in lines[i]:
        raise ValueError("that line changed in the note")
    lines[i] = lines[i].replace(f"📅 {x['date']}", f"📅 {new}", 1)
    v.write(x["path"], "\n".join(lines), author, v.revision(text))
    return new


def done(v, x: dict, author: str, undo: dict | None = None, today: date | None = None) -> dict:
    """Close a note's own date: `due:` sets `status: done`; `review:` sets `verified:` to today and goes away. Returns the
    values from before; handed back as `undo` they are put back. (The page ticks a task in its line itself.)"""
    kind = x["kind"]
    new = {"status": "done"} if kind == "due" else {"verified": (today or datetime.now().date()).isoformat(), "review": None}
    with v.lock:
        fm = _frontmatter(v.read(x["path"]))[0]
        still_open = _day(fm.get(kind)) == x["date"] and (kind == "review" or str(fm.get("status") or "").strip().lower() not in DONE_STATUS)
        if undo is None:
            valid = still_open
        elif kind == "due":
            valid = _day(fm.get("due")) == x["date"] and fm.get("status") == "done"
        else:
            valid = ("review" not in fm and undo.get("_completed") is not None
                     and str(fm.get("verified")) == undo["_completed"])
        if not valid:
            raise ValueError("that date or its status changed in the note")
        want = new if undo is None else {k: undo.get(k) for k in new}
        v.update_properties(x["path"], {k: w for k, w in want.items() if w is not None}, [k for k, w in want.items() if w is None], author)
    previous = {k: fm.get(k) for k in new}
    if kind == "review" and undo is None:
        previous["_completed"] = new["verified"]
    return previous


def tick(vaults: dict, notify, state: Path, hour: int, now: datetime | None = None) -> bool:
    """Send today's summary once, between `hour` and `hour + WINDOW` (local time). True if a message went out."""
    now = now or datetime.now()
    today = now.date().isoformat()
    if not hour <= now.hour < hour + WINDOW or (state.exists() and state.read_text().strip() == today):
        return False
    msg = summary(dated(vaults), now.date())
    if msg and not _deliver(notify, msg):
        return False
    state.write_text(today)  # also on a quiet day: a restart later today doesn't send it after all
    return bool(msg)


def _deliver(notify, msg: tuple[str, str]) -> bool:
    send = getattr(notify, "now", None)  # the blocking form when there is one: a failed send is retried next round
    if send:
        return send(*msg)
    notify(*msg)
    return True


def watch_writes(vaults: dict, state: Path, every):
    """Queue agent writes to the mcp vault, and only that one: private note names never reach the notification.
    `every()` is the owner's current interval in minutes (None = off)."""
    v = vaults["mcp"]
    v.on_commit = functools.partial(record, v, state, every)


def _queued(state: Path) -> list[dict]:
    try:
        return json.loads(state.read_text())
    except (OSError, ValueError):
        return []


def record(v, state: Path, every, commit: str, authors: dict):
    """Queue a commit's agent writes (called under v.lock). Nothing is kept while the setting is off."""
    if not every():
        return
    try:
        stat = v._git("show", "--numstat", "--format=", "--no-renames", commit)
        lines = {p: (a, d) for a, d, p in (l.split("\t", 2) for l in stat.splitlines() if l)}
        new = [{"agent": who, "path": path, "add": int(a), "del": int(d), "at": time.time()}
               for path, (a, d) in lines.items() if path.endswith(".md") and not v.skipped(path) and a.isdigit()
               for who in sorted(authors.get(path, ()))
               if not who.startswith(("owner", "hjernefnutt")) and not who.endswith("(approved by owner)")]
        if new:
            state.write_text(json.dumps(_queued(state) + new))
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        log.exception("agent write not queued for notification")  # the commit itself went fine


def writes_message(queued: list[dict], url: str) -> tuple[str, str]:
    """(title, text): one line per agent and note, its writes added up."""
    total = {}
    for x in queued:
        n = total.setdefault((x["agent"], x["path"]), [0, 0])
        n[0] += x["add"]
        n[1] += x["del"]
    notes = len({path for _, path in total})
    lines = [f"{who}: {path.removesuffix('.md')} +{a} \u2212{d}" for (who, path), (a, d) in total.items()]
    if len(lines) > MAX_LINES:
        lines[MAX_LINES:] = [f"and {len(lines) - MAX_LINES} more"]
    if url:
        agents = {who for who, _ in total}
        lines.append(f"{url}/#/changes" + (f"/{quote(agents.pop())}" if len(agents) == 1 else ""))
    return f"hjernefnutt: agent writes to {notes} note{'s' * (notes != 1)}", "\n".join(lines)


def send_writes(v, notify, state: Path, every: int | None, url: str, now: float | None = None) -> bool:
    """Send the queued writes once the oldest has waited `every` minutes, so there's at most one message per interval.
    True if a message went out."""
    with v.lock:
        if not every:  # turned off: what was queued is dropped, not sent when it's turned on again
            state.unlink(missing_ok=True)
            return False
        queued = _queued(state)
    if not queued or (now or time.time()) - queued[0]["at"] < every * 60:
        return False
    if not _deliver(notify, writes_message(queued, url)):
        return False
    with v.lock:  # keep what was written while sending
        state.write_text(json.dumps(_queued(state)[len(queued):]))
    return True


async def writes_loop(v, notify, state: Path, every, url: str):
    """Every 30 seconds: send the queued agent writes if their interval is up."""
    while True:
        try:
            await asyncio.to_thread(send_writes, v, notify, state, every(), url)
        except Exception:
            log.exception("agent write notification failed")
        await asyncio.sleep(30)


async def loop(vaults: dict, notify, state: Path, hour):
    """Every 10 minutes: send the morning summary if it's due. `hour()` is the owner's current choice (None = off)."""
    while True:
        try:
            if (h := hour()) is not None:
                await asyncio.to_thread(tick, vaults, notify, state, h)
        except Exception:
            log.exception("reminder summary failed")
        await asyncio.sleep(600)
