"""Search files line by line, and the Markdown outline that needs. Also run as a script, one process per regex search
(see Vault.grep), so it must stay quick to start: standard library only, and no imports from this package."""
import bisect
import json
import re
import signal
import sys
from pathlib import Path

HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")


def _markdown_lines(lines: list[str]):
    """Pair each line with whether it can start a Markdown block outside a code fence."""
    fence = ""
    for line in lines:
        if fence:
            yield line, False
            marker = line.strip()
            if len(marker) >= len(fence) and not marker.strip(fence[0]):
                fence = ""
        else:
            yield line, True
            if match := re.match(r"(`{3,}|~{3,})", line.lstrip()):
                fence = match[1]


def outline(text: str) -> list[dict]:
    """Headings with their line ranges: [{heading, level, line, end}], 1-based, end = last line of the section."""
    lines, out = text.split("\n"), []
    for i, (line, outside) in enumerate(_markdown_lines(lines), 1):
        if outside and (m := HEADING.match(line.rstrip("\r"))):
            out.append({"heading": m.group(2), "level": len(m.group(1)), "line": i})
    n = len(lines) - (1 if text.endswith("\n") else 0)
    for j, h in enumerate(out):
        h["end"] = next((o["line"] - 1 for o in out[j + 1:] if o["level"] <= h["level"]), n)
    return out


def grep_files(files: list[tuple[str, str]], match, context: int, files_only: bool,
               max_per_note: int, limit: int) -> list[dict]:
    out = []
    for rel, path in files:
        raw = Path(path).read_text(errors="replace")
        lines = [ln.rstrip("\r") for ln in raw.removesuffix("\n").split("\n")] if raw else []
        matched = []
        for i, line in enumerate(lines, 1):
            if match(line):
                matched.append(i)
                if not files_only and ((max_per_note and len(matched) >= max_per_note)
                                       or (not context and len(out) + len(matched) >= limit)):
                    break
        if not matched:
            continue
        if files_only:
            out.append({"path": rel, "matches": len(matched)})
            if len(out) >= limit:
                return out
            continue
        headings = outline(raw)
        h_lines = [h["line"] for h in headings]

        def heading_at(ln: int) -> str:
            idx = bisect.bisect_right(h_lines, ln) - 1
            return headings[idx]["heading"] if idx >= 0 else ""

        if not context:
            for ln in matched:
                out.append({"path": rel, "line": ln, "text": lines[ln - 1].strip()[:240], "heading": heading_at(ln)})
                if len(out) >= limit:
                    return out
            continue
        blocks = []
        for ln in matched:
            s, e = max(1, ln - context), min(len(lines), ln + context)
            if blocks and s <= blocks[-1][1] + 1:
                blocks[-1][1] = e
            else:
                blocks.append([s, e, ln])
        for s, e, ln in blocks:
            out.append({"path": rel, "line": s, "end": e,
                        "text": "\n".join(lines[k - 1].rstrip()[:240] for k in range(s, e + 1)),
                        "heading": heading_at(ln)})
            if len(out) >= limit:
                return out
    return out


def main():
    pattern, flags, timeout, args = json.load(sys.stdin)
    rx = re.compile(pattern, flags)
    # Nothing handles SIGALRM, so it ends the process even in the middle of a match. Start-up isn't counted.
    signal.setitimer(signal.ITIMER_REAL, timeout)
    json.dump(grep_files(match=rx.search, **args), sys.stdout)


if __name__ == "__main__":
    main()
