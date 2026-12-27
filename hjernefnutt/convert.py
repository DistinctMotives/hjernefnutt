"""Documents and web pages to Markdown: PDF, Word, PowerPoint, Excel, HTML and plain text, picked by file extension.
Replaces markitdown, whose file-type detection alone (magika + onnxruntime + numpy) was ~130 MB of the image."""
import io
import re
import threading

from bs4 import BeautifulSoup
from markdownify import MarkdownConverter

TEXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml", ".log", ".ini", ".toml", ""}
HTML = {".html", ".htm", ".xhtml"}


class ConvertError(ValueError):
    pass


PACKED = {".pdf", ".docx", ".pptx", ".xlsx"}  # compressed inside: a small file can unpack to many GB
WORKER_MEMORY = 1024 ** 3  # bytes of address space the parsing process may use
WORKER_TIME = 120  # seconds one file may take
_pool = None
_lock = threading.Lock()  # one file at a time (there is one worker), so the time limit doesn't count waiting


def _limit():
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (WORKER_MEMORY, WORKER_MEMORY))


def to_markdown(data: bytes, ext: str, charset: str | None = None) -> tuple[str, str]:
    """(markdown text, title or ""). Raises ConvertError for types it can't read; libraries raise on broken files.
    PDF and Office files are parsed in a separate process with a memory and a time limit, so a "zip bomb" fails there
    instead of taking the server down or keeping it busy."""
    global _pool
    if ext.lower() not in PACKED:
        return _convert(data, ext, charset)
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool
    with _lock:
        if _pool is None:
            _pool = ProcessPoolExecutor(1, initializer=_limit)
        try:
            return _pool.submit(_convert, data, ext, charset).result(WORKER_TIME)
        except MemoryError:
            raise ConvertError("the file unpacks to more than 1 GB") from None
        except TimeoutError:
            _pool.kill_workers()
            _pool = None
            raise ConvertError(f"the file took more than {WORKER_TIME} seconds to read") from None
        except BrokenProcessPool:  # the worker died: start a fresh one next time
            _pool = None
            raise ConvertError("the file could not be read") from None


def _convert(data: bytes, ext: str, charset: str | None = None) -> tuple[str, str]:
    ext = ext.lower()
    if ext == ".pdf":
        from pdfminer.high_level import extract_text
        return extract_text(io.BytesIO(data)).strip(), ""
    if ext == ".docx":
        import mammoth
        return html(mammoth.convert_to_html(io.BytesIO(data)).value)[0], ""
    if ext == ".pptx":
        return _pptx(data), ""
    if ext == ".xlsx":
        return _xlsx(data), ""
    if ext in HTML:
        return html(data, charset)
    if ext in TEXT:
        try:
            text = data.decode(charset or "utf-8-sig").strip()
        except (UnicodeDecodeError, LookupError):
            raise ConvertError("not a text file") from None
        if ext in (".csv", ".tsv"):  # a table reads (and searches) better than raw commas
            import csv
            return _table(list(csv.reader(io.StringIO(text), delimiter="\t" if ext == ".tsv" else ","))), ""
        return text, ""
    raise ConvertError(f"unsupported file type {ext}")


class _Md(MarkdownConverter):
    """markdownify, minus link targets that can't be followed from a note (javascript:, data:)."""
    def convert_a(self, el, text, parent_tags):
        href = el.get("href") or ""
        return text if re.match(r"\s*(javascript|data|vbscript):", href, re.I) else super().convert_a(el, text, parent_tags)

    def convert_img(self, el, text, parent_tags):
        return el.get("alt") or "" if (el.get("src") or "").startswith("data:") else super().convert_img(el, text, parent_tags)


def html(markup: bytes | str, charset: str | None = None) -> tuple[str, str]:
    """(markdown of the page body, page title)."""
    soup = BeautifulSoup(markup, "html.parser", from_encoding=charset if isinstance(markup, bytes) else None)
    for t in soup(["script", "style", "noscript", "template", "iframe", "svg"]):
        t.decompose()
    title = " ".join(soup.title.get_text().split()) if soup.title else ""
    if soup.head:
        soup.head.decompose()
    md = _Md(heading_style="ATX", bullets="-").convert_soup(soup.body or soup)
    return re.sub(r"\n{3,}", "\n\n", md).strip(), title


def _table(rows: list[list]) -> str:
    cell = lambda v: "" if v is None else str(v).replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()  # noqa: E731
    rows = [[cell(v) for v in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    while width and not any(len(r) >= width and r[width - 1] for r in rows):  # trailing empty columns
        width -= 1
    rows = [(r + [""] * width)[:width] for r in rows]
    line = lambda r: "| " + " | ".join(r) + " |"  # noqa: E731
    return "\n".join([line(rows[0]), "| " + " | ".join(["---"] * width) + " |", *map(line, rows[1:])])


def _xlsx(data: bytes) -> str:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        return "\n\n".join(f"## {ws.title}\n\n{_table([list(r) for r in ws.iter_rows(values_only=True)])}".strip()
                           for ws in wb.worksheets)
    finally:
        wb.close()


def _pptx(data: bytes) -> str:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    def shapes(group):  # top to bottom, left to right; groups opened up
        for sh in sorted(group, key=lambda s: (s.top or 0, s.left or 0)):
            if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from shapes(sh.shapes)
            else:
                yield sh

    out = []
    for n, slide in enumerate(Presentation(io.BytesIO(data)).slides, 1):
        title, parts = slide.shapes.title, []
        for sh in shapes(slide.shapes):
            if sh.has_table:
                parts.append(_table([[c.text for c in row.cells] for row in sh.table.rows]))
            elif sh.has_text_frame and sh.text_frame.text.strip():
                text = sh.text_frame.text.strip()
                parts.append(f"### {text}" if title is not None and sh.shape_id == title.shape_id else text)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame and slide.notes_slide.notes_text_frame.text.strip():
            parts.append("Notes: " + slide.notes_slide.notes_text_frame.text.strip())
        out.append(f"## Slide {n}\n\n" + "\n\n".join(p for p in parts if p))
    return "\n\n".join(out)
