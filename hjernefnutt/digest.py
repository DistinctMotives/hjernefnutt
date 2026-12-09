"""Weekly digest of the mcp vault, written by hjernefnutt itself from git history: <WEEKLY_DIR>/YYYY-Www.md.

Last week's digest is written automatically (hourly check); "this week so far" can be written on demand and is
marked `complete: false` until the automatic run replaces it after the week ends. The owner can switch it to
on-demand only or off in Settings (default from the DIGEST setting: auto, manual or off)."""
import asyncio
import logging
import re
import subprocess
from datetime import date, datetime, timedelta

from .vault import ARCHIVE, CHANNELS, WEEKLY, Vault

log = logging.getLogger("hjernefnutt")
AUTHOR = "hjernefnutt digest"
FOLDER = WEEKLY
SKIP = (ARCHIVE, CHANNELS, FOLDER)
BOX = re.compile(r"^\s*[-*+] \[([ xX])\] (.+?)\s*$")
BULLET = re.compile(r"^\s*[-*+] (?:\[[ xX]\] )?(.+?)\s*$")


def week_path(monday: date) -> str:
    y, w, _ = monday.isocalendar()
    return f"{FOLDER}{y}-W{w:02d}.md"


def _tasks(v: Vault, since: str, until: str) -> tuple[list, list]:
    """(closed, opened) as (path, text): from line diffs, a "- [x] t" that replaced "- [ ] t"/"- t", and new "- [ ] t"."""
    try:
        out = v._git("log", f"--since={since}", f"--until={until}", "-p", "--unified=0", "--format=%x1e", "--", "*.md")
    except subprocess.CalledProcessError:
        return [], []
    closed, opened = [], []
    for commit in out.split("\x1e")[1:]:
        for f in re.split(r"^diff --git ", commit, flags=re.M)[1:]:
            m = re.search(r"^\+\+\+ b/(.+)$", f, re.M)
            if not m or m.group(1).startswith(SKIP):
                continue
            path = m.group(1)
            minus, plus = re.findall(r"^-(?!--)(.*)$", f, re.M), re.findall(r"^\+(?!\+\+)(.*)$", f, re.M)
            # lines that were still open: "- [ ] t" or "- t" (re-indenting a "- [x] t" doesn't close it again)
            removed = {b.group(1) for l in minus if (b := BULLET.match(l)) and not ((x := BOX.match(l)) and x.group(1) != " ")}
            added = {b.group(1) for l in plus if (b := BULLET.match(l))}
            new_open = []
            for l in plus:
                if b := BOX.match(l):
                    done, text = b.group(1) != " ", b.group(2)
                    if done and text in removed:
                        closed.append((path, text))
                    elif not done and text not in removed:
                        new_open.append((path, text))
            # an open task whose text was edited is one line out and one in: only the net gain counts as opened
            # ponytail: line diffs only; deleting one task and adding another in the same commit nets to zero
            edited = sum(1 for l in minus if (x := BOX.match(l)) and x.group(1) == " " and x.group(2) not in added)
            opened += new_open[min(edited, len(new_open)):]
    return closed, opened


def build(v: Vault, monday: date, today: date | None = None) -> str:
    today = today or date.today()
    end = monday + timedelta(days=7)
    complete = today >= end
    since, until = f"{monday.isoformat()}T00:00", f"{end.isoformat()}T00:00"
    created, edited, archived, deleted = {}, {}, set(), set()
    for c in reversed(v._log(f"--since={since}", f"--until={until}")):
        for status, path in c["files"]:
            if not path.endswith(".md") or path.startswith(FOLDER):
                continue
            actors = ["you" if a.startswith("owner") else a for a in c["actors"].get(path) or [c["author"]]]
            if path.startswith(ARCHIVE) and status == "A":
                archived.add(path)
            elif status == "A" and not path.startswith(SKIP):
                created.setdefault(path, ", ".join(actors))
            elif status == "D":
                deleted.add(path)
            elif not path.startswith(SKIP):
                for actor in actors:
                    edited.setdefault(path, {}).setdefault(actor, 0)
                    edited[path][actor] += 1
    moved_away = {p for p in deleted if any(a.endswith("/" + p.split("/")[-1]) for a in archived)}
    created = {p: a for p, a in created.items() if p not in deleted}
    edited = {p: a for p, a in edited.items() if p not in created and p not in deleted}
    closed, opened = _tasks(v, since, until)
    authors = sorted({a for c in created.values() for a in c.split(", ")} | {a for e in edited.values() for a in e})
    link = lambda p: f"[[{p.removesuffix('.md')}]]"
    y, w, _ = monday.isocalendar()
    rng = f"{monday:%b %-d} – {end - timedelta(days=1):%b %-d}"
    lines = ["---", f"created: {today.isoformat()}", "tags: [journal, digest]", "generated: true", f"complete: {str(complete).lower()}", "---", "",
             f"# Week {y}-W{w:02d} ({rng})", "",
             "Written by hjernefnutt from the vault's git history." + ("" if complete else " **Week in progress**: rewritten when it ends."), "",
             "## Summary",
             f"- {len(created)} new notes, {len(edited)} updated, {len(archived)} archived, {len(deleted - moved_away)} deleted.",
             f"- {len(closed)} tasks closed, {len(opened)} opened.",
             f"- Who: {', '.join(authors) if authors else 'nobody'}.", ""]
    if created:
        lines += ["## New notes", *[f"- {link(p)} ({a})" for p, a in sorted(created.items())], ""]
    if edited:
        top = sorted(edited.items(), key=lambda x: (-sum(x[1].values()), x[0]))
        lines += ["## Updated", *[f"- {link(p)} ({', '.join(f'{a} ×{n}' if n > 1 else a for a, n in e.items())})" for p, e in top[:40]]]
        lines += [f"- …and {len(top) - 40} more"] * (len(top) > 40) + [""]
    if closed:
        lines += ["## Tasks closed", *[f"- [x] {t} ({link(p)})" for p, t in closed], ""]
    if opened:
        lines += ["## Tasks opened", *[f"- {t} ({link(p)})" for p, t in opened], ""]  # plain bullets: not re-counted as open tasks
    if archived:
        lines += ["## Archived", *[f"- {link(p)}" for p in sorted(archived)], ""]
    return "\n".join(l for l in lines if l is not None).rstrip() + "\n"


def write(v: Vault, monday: date, today: date | None = None) -> str:
    path = week_path(monday)
    v.write(path, build(v, monday, today), AUTHOR)
    return path


def ensure_last_week(v: Vault, today: date | None = None) -> str | None:
    """Write last week's digest if it's missing or was only a work-in-progress version."""
    today = today or date.today()
    monday = today - timedelta(days=today.weekday() + 7)
    path = week_path(monday)
    try:
        if "complete: true" in v.read(path):
            return None
    except FileNotFoundError:
        pass
    return write(v, monday, today)


async def loop(v: Vault, auto=lambda: True):
    """Hourly: write last week's digest if `auto()` (the owner's setting) says so."""
    while True:
        try:
            if auto() and (p := await asyncio.to_thread(ensure_last_week, v)):
                log.info("wrote weekly digest %s", p)
        except Exception:
            log.exception("weekly digest failed")
        await asyncio.sleep(3600)


def this_monday(today: date | None = None) -> date:
    today = today or datetime.now().date()
    return today - timedelta(days=today.weekday())
