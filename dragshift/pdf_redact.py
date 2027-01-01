"""Redact PDFs for real. A black box drawn on top of a PDF hides nothing: the text underneath can
still be copied. So the characters, image pixels and drawings below each box are taken out of the
file first, hidden copies (form values, comments, bookmarks, metadata, attachments) are cleaned, and
the result is checked. A page where anything might be left is replaced by a picture of itself.

Boxes are normalised (0..1) to the page as it is displayed, i.e. after its rotation."""
from __future__ import annotations

import threading
from pathlib import Path

from PIL import Image

from . import ocr, private
from .convert import fitz
from .util import UserError, sibling

LOCK = threading.RLock()        # MuPDF isn't thread-safe: preview, scan and save take turns
RASTER_DPI = 200
BOTH_READINGS_UP_TO = 10        # scanned pages; longer documents are read once to save time


class NeedsPassword(UserError):
    pass


def open_doc(path, password: str = ""):
    with LOCK:
        doc = fitz.open(path)
        if doc.needs_pass and not doc.authenticate(password):
            doc.close()
            raise NeedsPassword("This PDF is password-protected.")
        return doc


# ---------------------------------------------------------------- finding
def _norm(rect, page) -> private.Box:
    r = fitz.Rect(rect) * page.rotation_matrix
    r.normalize()
    w, h = page.rect.width, page.rect.height
    return r.x0 / w, r.y0 / h, r.x1 / w, r.y1 / h


def _chars(page) -> list[list[tuple[str, "fitz.Rect"]]]:
    """Every character with its box (unrotated page coordinates), line by line."""
    out = []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            cs = [(c["c"], fitz.Rect(c["bbox"])) for s in line["spans"] for c in s["chars"]]
            if cs:
                out.append(cs)
    return out


def text_lines(page) -> list[ocr.Line]:
    """The page's own text, in the same form as recognised text but with exact positions."""
    out = []
    for cs in _chars(page):
        # one character may stand for several (ligatures): keep text and boxes the same length
        cs = [(c[:1] or " ", r) for c, r in cs]
        boxes = [_norm(r, page) for _, r in cs]

        def locate(a, b, boxes=boxes):
            part = boxes[a:b]
            return (min(x[0] for x in part), min(x[1] for x in part),
                    max(x[2] for x in part), max(x[3] for x in part)) if part else None
        out.append(ocr.Line("".join(c for c, _ in cs), *locate(0, len(cs)), locate=locate))
    return ocr.reading_order(out)


def needs_ocr(page, lines) -> bool:
    """Scans, pages with pictures, and text whose characters can't be read from the file."""
    text = "".join(l.text for l in lines)
    solid = "".join(text.split())
    odd = sum(ord(c) == 0xFFFD or 0xE000 <= ord(c) <= 0xF8FF or ord(c) < 32 for c in solid)
    return len(solid) < ocr.MIN_TEXT_CHARS or odd > len(solid) * 0.05 or bool(page.get_images())


def _roomier(hit: private.Hit, size) -> private.Hit:
    """Recognised positions are estimates: widen them so no first or last digit peeks out."""
    x0, y0, x1, y1 = hit.box
    dy = (y1 - y0) * 0.12
    dx = (y1 - y0) * 0.5 * size[1] / size[0]
    return private.Hit(hit.kind, (max(0.0, x0 - dx), max(0.0, y0 - dy), min(1.0, x1 + dx), min(1.0, y1 + dy)))


def scan_page(doc, pno: int) -> list[private.Hit]:
    with LOCK:
        page = doc[pno]
        # comments and form fields are text on the page too, but not in get_text()
        lines = text_lines(page)
        extra = [(str(w.field_value or ""), w.rect) for w in page.widgets() or []]
        extra += [(a.info.get("content", ""), a.rect) for a in page.annots() or []]
        lines += [ocr.Line(t, *_norm(r, page), locate=lambda a, b, n=_norm(r, page): n) for t, r in extra if t.strip()]
        hits = private.find(lines)
        im = None
        if ocr.available() and needs_ocr(page, lines):
            dpi = min(ocr.DPI, int(4000 * 72 / max(page.rect.width, page.rect.height, 1)))
            im = ocr.page_image(page, max(50, dpi))
        count = doc.page_count
    if im is not None:                  # slow: outside the lock so the window stays responsive
        readings = [ocr.recognize(im, literal=True)]
        if count <= BOTH_READINGS_UP_TO:
            readings.append(ocr.recognize(im))
        hits = private.merge(hits, *([_roomier(h, im.size) for h in private.find(r)] for r in readings))
    return hits


# ---------------------------------------------------------------- removing
def _covered(c, box) -> bool:
    """More than a graze: the character next to a box must survive."""
    part = c & box
    return not part.is_empty and part.get_area() > 0.25 * max(1e-6, c.get_area())


def _text_under(page, boxes) -> list["fitz.Rect"]:
    """Thin strips through the characters to remove (neighbouring lines often overlap a little)."""
    strips = []
    for cs in _chars(page):
        for _, r in cs:
            if any(_covered(r, b) for b in boxes):
                dx, dy = r.width * 0.2, r.height * 0.3
                strips.append(fitz.Rect(r.x0 + dx, r.y0 + dy, r.x1 - dx, r.y1 - dy))
    return [s for s in strips if s.width > 0 and s.height > 0]


def _leftovers(page, boxes) -> bool:
    """Could something readable still be under a box?"""
    if _text_under(page, boxes):
        return True
    for d in page.get_drawings():       # letters drawn as shapes; plain lines and frames are fine
        if any(d["rect"].intersects(b) for b in boxes):
            if sum(i[0] in ("c", "qu") for i in d["items"]) > 4 or len(d["items"]) > 12:
                return True
    touched = [b for b in boxes if any(fitz.Rect(i["bbox"]).intersects(b) for i in page.get_image_info())]
    for b in touched:                   # picture pixels must be one flat colour now
        r = fitz.Rect(b.x0 + 1.5, b.y0 + 1.5, b.x1 - 1.5, b.y1 - 1.5) * page.rotation_matrix
        r.normalize()
        if r.width < 1 or r.height < 1:
            continue
        pix = page.get_pixmap(dpi=100, clip=r, alpha=False, colorspace=fitz.csGRAY)
        hist = Image.frombytes("L", (pix.width, pix.height), pix.samples).histogram()
        main = max(range(256), key=hist.__getitem__)
        same = sum(hist[max(0, main - 12):main + 13])
        if same < 0.97 * sum(hist):
            return True
    return False


def _paint(page, boxes):
    for b in boxes:
        page.draw_rect(b, color=None, fill=(0, 0, 0), width=0, overlay=True)


def _redact_page(doc, pno: int, norm_boxes):
    page = doc[pno]
    page.clean_contents()
    w, h = page.rect.width, page.rect.height
    boxes = []
    for x0, y0, x1, y1 in norm_boxes:
        r = fitz.Rect(x0 * w, y0 * h, x1 * w, y1 * h) * page.derotation_matrix
        r.normalize()
        boxes.append(r)
    for link in page.get_links():       # mailto:, tel: …
        if any(fitz.Rect(link["from"]).intersects(b) for b in boxes):
            page.delete_link(link)
    try:
        # pictures and drawings: the whole box
        for b in boxes:
            page.add_redact_annot(b, fill=False, cross_out=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_PIXELS, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                              text=fitz.PDF_REDACT_TEXT_NONE)
        # text: exactly the covered characters
        strips = _text_under(page, boxes)
        for s in strips:
            page.add_redact_annot(s, fill=False, cross_out=False)
        if strips:
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                                  text=fitz.PDF_REDACT_TEXT_REMOVE)
        page = doc[pno]
        left = _leftovers(page, boxes)
    except Exception:
        import traceback
        traceback.print_exc()
        left = True
    _paint(page, boxes)
    if left:
        _flatten(doc, pno)


def _flatten(doc, pno: int):
    """Replace the page with a picture of itself (boxes included)."""
    page = doc[pno]
    for a in list(page.annots() or []):
        page.delete_annot(a)
    pix = page.get_pixmap(dpi=RASTER_DPI, alpha=False)
    w, h = page.rect.width, page.rect.height
    new = doc.new_page(pno, width=w, height=h)
    new.insert_image(new.rect, stream=pix.tobytes("jpeg", jpg_quality=88))
    doc.delete_page(pno + 1)


def _clean_document(doc):
    """Copies of the content outside the pages."""
    doc.scrub(attached_files=True, clean_pages=False, embedded_files=True, hidden_text=False, javascript=True,
              metadata=True, redactions=False, remove_links=False, reset_fields=False, reset_responses=True,
              thumbnails=True, xml_metadata=True)
    toc = doc.get_toc(simple=True)
    if toc:
        for i, (_lvl, title, _page) in enumerate(toc):
            if private.find([ocr.Line(title, 0, 0, 1, 1)]):
                toc[i][1] = "•••"
        doc.set_toc(toc)
    cat = doc.pdf_catalog()
    for key in ("StructTreeRoot", "MarkInfo", "PieceInfo", "AcroForm"):    # alternative text, app-private data, forms
        if doc.xref_get_key(cat, key)[0] != "null":
            doc.xref_set_key(cat, key, "null")
    for page in doc:
        for key in ("PieceInfo", "StructParents"):
            if doc.xref_get_key(page.xref, key)[0] != "null":
                doc.xref_set_key(page.xref, key, "null")
        for link in page.get_links():
            if private.find([ocr.Line(link.get("uri", "") or "", 0, 0, 1, 1)]):
                page.delete_link(link)


def redact(src, boxes: dict[int, list[private.Box]], password: str = "") -> Path:
    """Write '<name> Redacted.pdf' with everything under `boxes` (page -> boxes) removed."""
    out = sibling(src, "Redacted", ".pdf")
    with LOCK:
        doc = open_doc(src, password)
        try:
            doc.bake(annots=True, widgets=True)       # comments and form values become page content
            for pno, page_boxes in boxes.items():
                if page_boxes:
                    _redact_page(doc, pno, page_boxes)
            _clean_document(doc)
            # a full rewrite: unused objects and earlier revisions don't come along
            doc.save(out, garbage=4, deflate=True, clean=True, encryption=fitz.PDF_ENCRYPT_KEEP)
        finally:
            doc.close()
        try:
            _verify(out, boxes, password)
        except Exception:
            out.unlink(missing_ok=True)
            raise
    return out


def _verify(path, boxes, password):
    doc = open_doc(path, password)
    try:
        for pno, page_boxes in boxes.items():
            page = doc[pno]
            w, h = page.rect.width, page.rect.height
            rects = []
            for x0, y0, x1, y1 in page_boxes:
                r = fitz.Rect(x0 * w, y0 * h, x1 * w, y1 * h) * page.derotation_matrix
                r.normalize()
                rects.append(r)
            if _text_under(page, rects):
                raise UserError("Something could still be read under a box, so nothing was saved.")
    finally:
        doc.close()


# ---------------------------------------------------------------- preview
def page_size(doc, pno: int, side: int) -> tuple[int, int]:
    with LOCK:
        r = doc[pno].rect
    k = side / max(r.width, r.height, 1)
    return max(1, round(r.width * k)), max(1, round(r.height * k))


def preview(doc, pno: int, side: int = 1400) -> Image.Image:
    size = page_size(doc, pno, side)
    with LOCK:
        page = doc[pno]
        k = side / max(page.rect.width, page.rect.height, 1)
        pix = page.get_pixmap(matrix=fitz.Matrix(k, k), alpha=False)
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    return im if im.size == size else im.resize(size)
