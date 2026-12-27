"""convert.py: each supported type to Markdown, without markitdown."""
import io
import time
import zipfile

import pytest

from hjernefnutt import convert
from hjernefnutt.convert import ConvertError, to_markdown
from test_search_and_isolation import _pdf


def test_office_files_pdf_html_and_text():
    from openpyxl import Workbook
    from pptx import Presentation
    from pptx.util import Inches
    wb = Workbook(); ws = wb.active; ws.title = "Budget"
    for r in [["Item", "Cost"], ["Plywood", 450], [None, None], ["Total", "a | b"]]:
        ws.append(r)
    b = io.BytesIO(); wb.save(b)
    assert to_markdown(b.getvalue(), ".xlsx")[0] == "## Budget\n\n| Item | Cost |\n| --- | --- |\n| Plywood | 450 |\n| Total | a \\| b |"

    p = Presentation(); s = p.slides.add_slide(p.slide_layouts[1])
    s.shapes.title.text, s.placeholders[1].text = "Shed rebuild", "Replace joists"
    s.notes_slide.notes_text_frame.text = "Fridays only"
    t = p.slides.add_slide(p.slide_layouts[5]).shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    t.cell(0, 0).text, t.cell(0, 1).text, t.cell(1, 0).text, t.cell(1, 1).text = "Item", "Cost", "Plywood", "450"
    b = io.BytesIO(); p.save(b)
    md = to_markdown(b.getvalue(), ".PPTX")[0]
    assert "## Slide 1\n\n### Shed rebuild\n\nReplace joists\n\nNotes: Fridays only" in md and "| Plywood | 450 |" in md

    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                   '<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Bold</w:t></w:r><w:r><w:t xml:space="preserve"> plan</w:t></w:r></w:p></w:body></w:document>')
    assert to_markdown(b.getvalue(), ".docx")[0] == "**Bold** plan"

    assert to_markdown(_pdf("wombat firmware manual"), ".pdf")[0] == "wombat firmware manual"
    md, title = to_markdown(b'<html><head><title> Hi  there </title></head><body><h1>Head</h1><p><a href="javascript:x()">bad</a> '
                            b'<a href="https://ex.test/">good</a></p><img src="data:image/png;base64,AA" alt="pic"><script>x()</script></body></html>', ".html")
    assert title == "Hi there" and md == "# Head\n\nbad [good](https://ex.test/)\n\npic"
    assert to_markdown(b"a,b\n1,2\n", ".csv")[0] == "| a | b |\n| --- | --- |\n| 1 | 2 |"
    assert to_markdown("blåbær".encode(), ".txt")[0] == "blåbær"


def test_unreadable_files_are_refused():
    for data, ext in ((b"\xff\xfe\x00binary", ".txt"), (b"x", ".exe"), (b"not a zip", ".docx"), (b"not a pdf", ".pdf")):
        with pytest.raises(Exception):
            to_markdown(data, ext)
    with pytest.raises(ConvertError, match="unsupported"):
        to_markdown(b"x", ".doc")


def _slow(*_):
    time.sleep(60)


def test_a_file_that_takes_too_long_is_given_up(monkeypatch):
    real = convert._convert
    monkeypatch.setattr(convert, "WORKER_TIME", 2)
    monkeypatch.setattr(convert, "_convert", _slow)
    start = time.monotonic()
    with pytest.raises(ConvertError, match="more than 2 seconds"):
        to_markdown(b"", ".pdf")
    assert time.monotonic() - start < 20
    monkeypatch.setattr(convert, "WORKER_TIME", 60)
    monkeypatch.setattr(convert, "_convert", real)
    assert "Hello" in to_markdown(_pdf("Hello"), ".pdf")[0]  # the next file gets a fresh worker
