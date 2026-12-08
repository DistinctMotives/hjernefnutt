"""Web clipper: fetch a public web page, convert it to Markdown (markitdown, as for uploaded documents), file it in inbox/."""
import io
import ipaddress
import re
import socket
import time
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

MAX_BYTES = 10 * 1024 * 1024
MAX_IMAGES = 30
NAT64 = ipaddress.ip_network("64:ff9b::/96")  # "global", but on a NAT64 network it reaches internal IPv4 addresses


def _public(a: str) -> bool:
    ip = ipaddress.ip_address(a.split("%")[0])
    if ip.version == 6:
        if ip in NAT64 or ip.ipv4_mapped or ip.sixtofour or ip.packed[:12] == bytes(12):  # ::a.b.c.d (IPv4-compatible)
            return False
    return ip.is_global


def check_public(url: str):
    """Only http(s) to hosts that resolve to public addresses: the server must not be a way into the LAN (SSRF)."""
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("only http(s) URLs can be clipped")
    try:
        addrs = {a[4][0] for a in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))}
    except socket.gaierror:
        raise ValueError(f"can't resolve {u.hostname}") from None
    if not all(_public(a) for a in addrs):
        raise ValueError(f"{u.hostname} is not a public address; only public web pages can be clipped")


def fetch(url: str, max_bytes: int = MAX_BYTES) -> tuple[str, bytes, str]:
    """(final url, body, content type). Redirects are followed by hand so every hop is checked. 60 s in all."""
    # ponytail: DNS is resolved twice (check, then httpx), so a rebinding DNS server could slip past; pin the IP if that matters
    deadline = time.monotonic() + 60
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
                    if len(body) > max_bytes:
                        raise ValueError(f"larger than {max_bytes // 1024 // 1024} MB")
                    if time.monotonic() > deadline:
                        raise ValueError("the page took longer than 60 s")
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


IMG = re.compile(r"(!\[[^\[\]\n]*\]\()([^)\s]+)")
IMG_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}


def save_images(text: str, base: str, vault) -> str:
    """Remote images -> attachments/ in the vault: the page refuses remote images (they could carry data out)."""
    done: dict[str, str] = {}

    def local(m):
        src = urljoin(base, m.group(2))
        if not src.startswith(("http://", "https://")):
            return m.group(0)
        if src not in done and len(done) < MAX_IMAGES:
            try:
                _, data, ctype = fetch(src, 5 * 1024 * 1024)
                ext = IMG_EXT.get(ctype.partition(";")[0].strip().lower())
                done[src] = vault.add_attachment(f"{len(done)}-{Path(urlsplit(src).path).stem}{ext}", data) if ext else src
            except (ValueError, httpx.HTTPError, OSError):
                done[src] = src  # stays remote: shown as a broken image, the URL is still in the note
        return m.group(1) + done.get(src, src)
    return IMG.sub(local, text)


def clip(url: str, vault, author: str) -> str:
    """Clip url into vault's inbox/. Returns the note path."""
    url, body, ctype = fetch(url.strip())
    title, text = to_note(url, body, ctype)
    text = save_images(text, url, vault)
    slug = re.sub(r"[^\w]+", "-", title.lower()).strip("-")[:60] or "clip"
    path, i = f"inbox/{date.today()}-{slug}.md", 2
    while vault.safe_path(path).exists():
        path, i = f"inbox/{date.today()}-{slug}-{i}.md", i + 1
    vault.write(path, text, author, base_revision="")
    return path
