"""Web clipper: fetch a public web page, convert it to Markdown (convert.py, as for uploaded documents), file it in inbox/."""
import json
import ipaddress
import re
import socket
import time
from datetime import date
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlsplit

import httpx

from .vault import INBOX

MAX_BYTES = 10 * 1024 * 1024
MAX_IMAGES = 30
NAT64 = ipaddress.ip_network("64:ff9b::/96")  # "global", but on a NAT64 network it reaches internal IPv4 addresses


def _public(a: str) -> bool:
    ip = ipaddress.ip_address(a.split("%")[0])
    if ip.version == 6:
        if ip in NAT64 or ip.ipv4_mapped or ip.sixtofour or ip.packed[:12] == bytes(12):  # ::a.b.c.d (IPv4-compatible)
            return False
    return ip.is_global and not ip.is_multicast  # 224.0.0.1 and ff0e::1 count as "global"


def check_public(url: str) -> str:
    """Only http(s) to hosts that resolve to public addresses: the server must not be a way into the LAN (SSRF).
    Returns the checked address to connect to."""
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("only http(s) URLs can be clipped")
    try:
        addrs = [a[4][0] for a in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))]
    except socket.gaierror:
        raise ValueError(f"can't resolve {u.hostname}") from None
    if not all(_public(a) for a in addrs):
        raise ValueError(f"{u.hostname} is not a public address; only public web pages can be clipped")
    return addrs[0]


def _pinned(url: str, ip: str) -> tuple[str, dict, dict]:
    """(url with the host replaced by ip, Host header, TLS server name): connect to the address that was checked, so a
    DNS server that answers differently the second time (rebinding) can't send the request into the LAN."""
    u = urlsplit(url)
    host = f"[{ip}]" if ":" in ip else ip
    netloc = u.netloc.rpartition("@")[2]  # no user:password@ in the Host header
    return (u._replace(netloc=host + (f":{u.port}" if u.port else "")).geturl(), {"Host": netloc},
            {"sni_hostname": u.hostname} if u.scheme == "https" else {})


def fetch(url: str, max_bytes: int = MAX_BYTES) -> tuple[str, bytes, str]:
    """(final url, body, content type). Redirects are followed by hand so every hop is checked. 60 s in all."""
    try:
        return _fetch(url, max_bytes)
    except httpx.HTTPError as e:  # timeouts, refused connections, bad TLS: the owner's error message, not a 500
        raise ValueError(f"can't fetch the page: {e or type(e).__name__}") from None


def _fetch(url: str, max_bytes: int) -> tuple[str, bytes, str]:
    deadline = time.monotonic() + 60
    # trust_env=False: an HTTP(S)_PROXY would resolve the host itself, past the check. No keep-alive: a pooled
    # connection is keyed by IP, so a redirect to another host on the same IP would reuse a TLS session made for the first.
    with httpx.Client(timeout=20, headers={"User-Agent": "Mozilla/5.0 (hjernefnutt web clipper)"}, trust_env=False,
                      limits=httpx.Limits(max_keepalive_connections=0)) as c:
        for _ in range(6):
            pinned, host, ext = _pinned(url, check_public(url))
            with c.stream("GET", pinned, headers=host, extensions=ext) as r:
                if r.has_redirect_location:
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code >= 400:
                    raise ValueError(f"the page answered {r.status_code}")
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise ValueError(f"larger than {max_bytes // 1024 // 1024} MB")
                    if time.monotonic() > deadline:
                        raise ValueError("the page took longer than 60 s")
                return url, bytes(body), r.headers.get("content-type", "")
    raise ValueError("too many redirects")


def to_note(url: str, body: bytes, ctype: str) -> tuple[str, str]:
    """(title, note text with source frontmatter)."""
    from .convert import ConvertError, to_markdown
    mime, _, params = ctype.partition(";")
    charset = (re.search(r"charset=([\w-]+)", params) or [None, None])[1]
    ext = {"text/html": ".html", "application/xhtml+xml": ".html", "application/pdf": ".pdf", "text/plain": ".txt",
           "text/markdown": ".md"}.get(mime.strip().lower())
    if ext is None:  # no or a vague content type: the URL's own extension, else sniff for markup
        suffix = PurePosixPath(urlsplit(url).path).suffix.lower()
        ext = suffix if suffix in (".pdf", ".html", ".htm", ".txt", ".md") else ".html" if body.lstrip()[:1] == b"<" else None
    if ext is None:
        raise ConvertError(f"can't clip {mime.strip() or 'this kind of page'}: only web pages, PDFs and text")
    text, title = to_markdown(body, ext, charset)
    title = " ".join(title.split()) or urlsplit(url).hostname
    if not text.startswith("# "):
        text = f"# {title}\n\n{text}"
    # a plain YAML value only without spaces/control characters ("a: b", " #x" would break the frontmatter); else quoted
    return title, f"---\nsource: {url if re.fullmatch(r'[!-~]+', url) else json.dumps(url)}\nclipped: {date.today()}\ntags: [clip]\n---\n\n{text}\n"


IMG = re.compile(r"(!\[[^\[\]\n]*\]\()([^)\s]+)")
IMG_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}


def save_images(text: str, base: str, vault, added: list[str] | None = None) -> str:
    """Remote images -> attachments/ in the vault: the page refuses remote images (they could carry data out).
    `added` collects the attachment paths written."""
    done: dict[str, str] = {}
    stop = time.monotonic() + 60  # all images together: not MAX_IMAGES × fetch's 60 s

    def local(m):
        src = urljoin(base, m.group(2))
        if not src.startswith(("http://", "https://")):
            return m.group(0)
        if src not in done and len(done) < MAX_IMAGES and time.monotonic() < stop:
            try:
                _, data, ctype = fetch(src, 5 * 1024 * 1024)
                ext = IMG_EXT.get(ctype.partition(";")[0].strip().lower())
                done[src] = vault.add_attachment(f"{len(done)}-{Path(urlsplit(src).path).stem}{ext}", data) if ext else src
                if ext and added is not None:
                    added.append(done[src])
            except (ValueError, httpx.HTTPError, OSError):
                done[src] = src  # stays remote: shown as a broken image, the URL is still in the note
        return m.group(1) + done.get(src, src)
    return IMG.sub(local, text)


def clip(url: str, vault, author: str) -> str:
    """Clip url into vault's inbox/. Returns the note path."""
    url, body, ctype = fetch(url.strip())
    title, text = to_note(url, body, ctype)
    added: list[str] = []
    text = save_images(text, url, vault, added)
    slug = re.sub(r"[^\w]+", "-", title.lower()).strip("-")[:60] or "clip"
    path, i = f"{INBOX}{date.today()}-{slug}.md", 2
    while vault.safe_path(path).exists():
        path, i = f"{INBOX}{date.today()}-{slug}-{i}.md", i + 1
    try:
        vault.write(path, text, author, base_revision="")
    except Exception:  # e.g. too large: don't leave its images behind in attachments/
        for a in added:
            (vault.root / a).unlink(missing_ok=True)
        raise
    return path
