"""PDF redaction must remove content, not cover it. All personal data here is made up."""
import re

import pytest
from PIL import Image, ImageDraw

from dragshift import ocr, pdf_redact as R, private as P
from dragshift.convert import fitz

ID, PHONE = "900101-1234567", "010-1234-5678"


def everything(path, password="") -> bytes:
    """All streams and objects of the file, decompressed."""
    d = fitz.open(path)
    if d.needs_pass:
        assert d.authenticate(password)
    out = [str(d.metadata).encode(), str(d.get_toc()).encode(), d.xref_get_key(-1, "Info")[1].encode()]
    for x in range(1, d.xref_length()):
        out.append(d.xref_object(x).encode())
        if d.xref_is_stream(x):
            out.append(d.xref_stream(x) or b"")
    out += [p.get_text().encode() for p in d]
    return b"\n".join(out)


def found_boxes(path, password=""):
    d = R.open_doc(path, password)
    hits = {i: R.scan_page(d, i) for i in range(d.page_count)}
    return hits, {i: [h.box for h in hs] for i, hs in hits.items()}


def clean(path, *secrets, password=""):
    """True when none of the secrets is left, also not as single text-show pieces or hex strings."""
    blob = everything(path, password)
    for s in secrets:
        assert s.encode() not in blob, s
        assert s.encode().hex() not in blob.decode("latin1").lower(), s
        for big in ("utf-16-be",):
            assert s.encode(big) not in blob and s.encode(big).hex() not in blob.decode("latin1").lower(), s


def simple(tmp_path, rotate=0, name="a.pdf", **save):
    d = fitz.open()
    p = d.new_page()
    p.insert_text((72, 100), "Contract number 12", fontsize=12)
    p.insert_text((72, 114), f"ID {ID} ok", fontsize=12)
    p.insert_text((72, 128), f"Tel {PHONE} ok", fontsize=12)
    p.insert_text((72, 142), "Nothing to hide here", fontsize=12)
    p.set_rotation(rotate)
    f = tmp_path / name
    d.save(f, **save)
    return f


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_text_is_removed_and_neighbours_stay(tmp_path, rotate):
    f = simple(tmp_path, rotate)
    hits, boxes = found_boxes(f)
    assert sorted(h.kind for h in hits[0]) == [P.ID, P.PHONE]
    out = R.redact(f, boxes)
    clean(out, ID, PHONE, "1234567")
    d = fitz.open(out)
    text = d[0].get_text()
    assert all(s in text for s in ("Contract number 12", "ID", "ok", "Tel", "Nothing to hide here"))
    assert d[0].rotation == rotate and not d[0].get_images()      # still a text page, not a picture
    # and it looks black where the number was
    x0, y0, x1, y1 = boxes[0][0]
    r = d[0].rect
    pix = d[0].get_pixmap()
    assert pix.pixel(int((x0 + x1) / 2 * r.width), int((y0 + y1) / 2 * r.height)) == (0, 0, 0)
    assert ID in fitz.open(f)[0].get_text()                         # the original is untouched


def test_hidden_copies_are_cleaned(tmp_path):
    d = fitz.open()
    p = d.new_page()
    p.insert_text((72, 100), f"ID {ID}")
    w = fitz.Widget()
    w.field_type, w.field_name, w.field_value, w.rect = fitz.PDF_WIDGET_TYPE_TEXT, "tel", PHONE, fitz.Rect(72, 200, 250, 220)
    p.add_widget(w)
    p.add_text_annot((300, 300), "call 010-9999-8888")
    p.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(72, 400, 200, 420), "uri": "mailto:hong@example.com"})
    d.set_toc([[1, f"Person {ID}", 1], [1, "Chapter", 1]])
    d.set_metadata({"title": ID, "author": "Hong"})
    d.embfile_add("x.txt", ID.encode())
    f = tmp_path / "a.pdf"
    d.save(f)
    _, boxes = found_boxes(f)
    out = R.redact(f, boxes)
    clean(out, ID, PHONE, "010-9999-8888", "hong@example.com", "1234567")
    d = fitz.open(out)
    assert [t[1] for t in d.get_toc()] == ["•••", "Chapter"] and d.embfile_count() == 0


def test_earlier_revisions_do_not_come_along(tmp_path):
    f = simple(tmp_path)
    d = fitz.open(f)
    d[0].insert_text((72, 300), "edited")
    d.saveIncr()
    d.close()
    _, boxes = found_boxes(f)
    clean(R.redact(f, boxes), ID, PHONE)


def scan_image():
    im = Image.new("RGB", (1000, 1400), "white")
    dr = ImageDraw.Draw(im)
    for i in range(12):                      # stands for a printed number
        dr.rectangle((200 + i * 20, 300, 210 + i * 20, 330), fill="black")
        dr.rectangle((200 + i * 20, 700, 210 + i * 20, 730), fill="black")
    return im


def test_scan_pixels_and_hidden_ocr_text_are_removed(tmp_path, monkeypatch):
    img = tmp_path / "s.png"
    scan_image().save(img)
    d = fitz.open()
    p = d.new_page(width=500, height=700)
    p.insert_image(p.rect, filename=str(img))
    p.insert_text((100, 163), ID, fontsize=12, render_mode=3)
    f = tmp_path / "scan.pdf"
    d.save(f)
    box = (.19, 295 / 1400, .45, 335 / 1400)
    monkeypatch.setattr(ocr, "engine", lambda im: [ocr.Line(ID, *box)])
    hits, boxes = found_boxes(f)
    assert [h.kind for h in hits[0]].count(P.ID) >= 1
    out = R.redact(f, {0: boxes[0] + [box]})
    clean(out, ID)
    d = fitz.open(out)
    for info in d[0].get_images():                # the picture itself has no number left
        pix = fitz.Pixmap(d, info[0])
        im = Image.frombytes("RGB", (pix.width, pix.height), fitz.Pixmap(fitz.csRGB, pix).samples)
        k = im.width / 1000
        cols = {im.getpixel((int(x * k), int(315 * k)))[0] // 64 for x in range(205, 440, 10)}
        assert len(cols) == 1
        assert im.getpixel((int(205 * k), int(715 * k)))[0] < 60      # the rest is intact


def test_letters_drawn_as_shapes_become_a_picture(tmp_path):
    d = fitz.open()
    p = d.new_page()
    sh = p.new_shape()
    for i in range(10):
        sh.draw_circle((100 + i * 12, 200), 5)
    sh.draw_circle((400, 600), 5)
    sh.finish(fill=(0, 0, 0))
    sh.commit()
    f = tmp_path / "v.pdf"
    d.save(f)
    out = R.redact(f, {0: [(90 / 595, 190 / 842, 230 / 595, 210 / 842)]})
    page = fitz.open(out)[0]
    assert page.get_images() and not page.get_drawings()


def test_password_protected(tmp_path):
    f = simple(tmp_path, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    with pytest.raises(R.NeedsPassword):
        R.open_doc(f)
    _, boxes = found_boxes(f, "pw")
    out = R.redact(f, boxes, "pw")
    assert fitz.open(out).needs_pass                 # stays protected
    clean(out, ID, PHONE, password="pw")


def test_window(tmp_path, monkeypatch):
    import time
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    from PySide6.QtWidgets import QApplication
    from dragshift import tools
    app = QApplication.instance() or QApplication([])
    d = fitz.open()
    for t in ("nothing on this page", f"ID {ID} and more", f"Tel {PHONE} / {ID}"):
        d.new_page().insert_text((72, 100), t)
    f = tmp_path / "a.pdf"
    d.save(f, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    saved = []
    w = tools.PdfRedactWindow(str(f), lambda a, s, outs, extra: saved.extend(outs))
    assert not w.primary_btn.isEnabled()
    w.pw.setText("wrong")
    w._unlock()
    assert w.doc is None
    w.pw.setText("pw")
    w._unlock()
    end = time.monotonic() + 10
    while not w.primary_btn.isEnabled() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert w.pno == 1 and [len(w.boxes[i]) for i in range(3)] == [0, 1, 2]
    w._toggle_kind(P.PHONE, False)
    assert [len(w.boxes[i]) for i in range(3)] == [0, 1, 1]
    w.go(2)
    assert len(w.view.rects) == 1
    w.save()
    clean(saved[0], ID, password="pw")
    d = fitz.open(saved[0])
    d.authenticate("pw")
    assert PHONE in d[2].get_text() and re.search("nothing", d[0].get_text())
