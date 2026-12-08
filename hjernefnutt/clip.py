"""Web clipper: fetch a public web page, convert it to Markdown (markitdown, as for uploaded documents), file it in inbox/."""
import io
import ipaddress
import re
import socket
from datetime import date
from urllib.parse import urljoin, urlsplit

import httpx

MAX_BYTES = 10 * 1024 * 1024


def check_public(url: str):
    """Only http(s) to hosts that resolve to public addresses: the server must not be a way into the LAN (SSRF)."""
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("only http(s) URLs can be clipped")
    try:
        addrs = {a[4][0] for a in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))}
    except socket.gaierror:
        raise ValueError(f"can't resolve {u.hostname}") from None
    if not all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addrs):
        raise ValueError(f"{u.hostname} is not a public address; only public web pages can be clipped")


def fetch(url: str) -> tuple[str, bytes, str]:
    """(final url, body, content type). Redirects are followed by hand so every hop is checked."""
    # ponytail: DNS is resolved twice (check, then httpx), so a rebinding DNS server could slip past; pin the IP if that matters
    with httpx.Client(timeout=20, headers={"User-Agent": "Mozilla/5.0 (hjernefnutt web clipper)"}) as c:
        for _ in range(6):
            check_public(url)
            with c.stream("GET", url) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code >= 400:
                    raise ValueError(f"the page answered {r.status_code}")
                body = b""
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise ValueError("page is larger than 10 MB")
                return url, body, r.headers.get("content-type", "")
    raise ValueError("too many redirects")


def to_note(url: str, body: bytes, ctype: str) -> tuple[str, str]:
    """(title, note text with source frontmatter)."""
    from markitdown import MarkItDown, StreamInfo
    mime, _, params = ctype.partition(";")
    charset = (re.search(r"charset=([\w-]+)", params) or [None, None])[1]
    ext = {"text/html": ".html", "application/pdf": ".pdf", "text/plain": ".txt"}.get(mime.strip().lower())
    res = MarkItDown().convert_stream(io.BytesIO(body), stream_info=StreamInfo(
        mimetype=mime.strip() or None, extension=ext, charset=charset, url=url))
    text = (res.markdown or "").strip()
    title = " ".join((res.title or "").split()) or urlsplit(url).hostname
    if not text.startswith("# "):
        text = f"# {title}\n\n{text}"
    return title, f"---\nsource: {url}\nclipped: {date.today()}\ntags: [clip]\n---\n\n{text}\n"


def clip(url: str, vault, author: str) -> str:
    """Clip url into vault's inbox/. Returns the note path."""
    url, body, ctype = fetch(url.strip())
    title, text = to_note(url, body, ctype)
    slug = re.sub(r"[^\w]+", "-", title.lower()).strip("-")[:60] or "clip"
    path, i = f"inbox/{date.today()}-{slug}.md", 2
    while vault.safe_path(path).exists():
        path, i = f"inbox/{date.today()}-{slug}-{i}.md", i + 1
    vault.write(path, text, author, base_revision="")
    return path
