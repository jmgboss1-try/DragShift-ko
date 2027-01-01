"""Tests for v1.1 features: target-size compress, resize, protect, extract, location strip,
result summaries, output folder setting, liquid renderer."""
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from dragshift import convert, imaging, liquid, report
from dragshift.util import CONFIG, UserError


def photo(tmp_path, name="Photo.jpg", size=(2400, 1600), gps=True) -> Path:
    import random
    random.seed(1)
    im = Image.new("RGB", size)
    d = ImageDraw.Draw(im)
    for i in range(400):  # busy content so JPEG has something to compress
        x, y = random.randrange(size[0]), random.randrange(size[1])
        d.ellipse((x, y, x + random.randrange(20, 200), y + random.randrange(20, 200)),
                  fill=tuple(random.randrange(256) for _ in range(3)))
    ex = Image.Exif()
    ex[0x010F] = "Canon"
    ex[0x0110] = "Canon EOS R6"
    if gps:
        ex[0x8825] = {1: "N", 2: (24.0, 33.0, 18.0), 3: "W", 4: (81.0, 47.0, 0.0)}
    p = tmp_path / name
    im.save(p, quality=95, exif=ex)
    return p


def test_compress_target_size(tmp_path):
    p = photo(tmp_path)
    im = convert.open_image(p)
    q, side = imaging.plan_target_size(im, "JPG", 200_000)
    out = imaging.compress_to(p, q, side, "JPG")
    assert out.stat().st_size <= 200_000
    r = report.summarize("tool:Compress", [p], [out], "target 200 KB")
    assert "smaller" in r.good and "→" in r.detail


def test_compress_png_and_webp(tmp_path):
    p = photo(tmp_path)
    assert imaging.compress_to(p, 70, 1000, "WEBP").suffix == ".webp"
    png = tmp_path / "a.png"
    Image.open(p).save(png)
    out = imaging.compress_to(png, 60, None, imaging.lossy_target(png))
    assert out.suffix == ".png" and out.stat().st_size < png.stat().st_size


def test_resize(tmp_path):
    p = photo(tmp_path)
    assert imaging.resize_dims((2400, 1600), "pct", 50) == (1200, 800)
    assert imaging.resize_dims((2400, 1600), "long", 1920) == (1920, 1280)
    out = imaging.resize_image(p, (1200, 800))
    assert Image.open(out).size == (1200, 800)
    r = report.summarize("tool:Resize", [p], [out])
    assert "2400×1600 → 1200×800" in r.detail


def test_metadata_summary_and_location(tmp_path):
    p = photo(tmp_path)
    s = imaging.metadata_summary(p)
    assert s["Camera"] == "Canon EOS R6"
    assert s["Location"].startswith("24.555")
    n, gps = imaging.count_metadata(p)
    assert gps and n >= 3
    out = imaging.strip_location(p)
    s2 = imaging.metadata_summary(out)
    assert "Location" not in s2 and s2.get("Camera") == "Canon EOS R6"
    clean = imaging.strip_image_metadata(p)
    assert imaging.count_metadata(clean)[0] == 0


def make_pdf(tmp_path, img: Path, pages=3) -> Path:
    doc = convert.fitz.open()
    for i in range(pages):
        pg = doc.new_page()
        pg.insert_text((72, 72), f"Page {i + 1}", fontsize=20)
        pg.insert_image(convert.fitz.Rect(72, 100, 400, 400), filename=str(img))
    p = tmp_path / "Doc.pdf"
    doc.save(p)
    return p


def test_protect_and_extract(tmp_path):
    img = photo(tmp_path, size=(400, 300))
    pdf = make_pdf(tmp_path, img)
    prot = imaging.protect_pdf(pdf, "secret123")
    d = convert.fitz.open(prot)
    assert d.needs_pass and d.authenticate("secret123")
    with pytest.raises(UserError):
        convert.convert(prot, "pdf", "TXT")
    imgs = imaging.extract_pdf_images(pdf)
    assert len(imgs) == 1 and imgs[0].parent.name == "Doc images"
    r = report.summarize("tool:Extract", [pdf], imgs)
    assert r.title == "Extracted 1 image"
    r = report.summarize("convert:JPG", [pdf], convert.convert(pdf, "pdf", "JPG"))
    assert r.title == "3 pages → 3 JPGs"


def test_output_folder_setting(tmp_path):
    p = photo(tmp_path, size=(300, 200))
    CONFIG["output"] = "folder"
    try:
        out = convert.convert(p, "image", "PNG")[0]
        assert out.parent.name == "DragShift"
    finally:
        CONFIG["output"] = "next"


def test_auto_enhance_and_summary(tmp_path):
    p = photo(tmp_path, size=(300, 200))
    a = imaging.auto_enhance(convert.open_image(p))
    assert 0.8 < a.brightness < 1.3
    r = report.summarize("convert:PNG", [p], convert.convert(p, "image", "PNG"))
    assert r.title == "JPG → PNG" and "300×200" in r.detail and r.thumb


def test_liquid_render_shapes():
    bg = Image.new("RGB", (200, 200), (255, 120, 80))
    for sdf in (liquid.sdf_rounded_rect(200, 200, 10, 10, 190, 190, 20),
                liquid.sdf_ring_sector(200, 200, 100, 100, 30, 90, 45, 135, 6)):
        img, light = liquid.render(bg, sdf)
        a = img.getchannel("A")
        assert a.getpixel((100, 100 if sdf is not None else 0)) >= 0
        assert img.size == (200, 200)
    img, _ = liquid.render(bg, liquid.sdf_circle(200, 200, 100, 100, 50))
    assert img.getpixel((100, 100))[3] == 255 and img.getpixel((2, 2))[3] == 0


def test_resting_on_hub_never_flips_ring(monkeypatch):
    """Dragging from a petal into the middle and staying there must not swap
    Convert ⇄ Tools by itself (it used to flip every 0.42 s, forever)."""
    import time
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)   # no GUI libraries
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QApplication
    from dragshift.radial import R_IN, SIZE, Item, RadialMenu
    app = QApplication.instance() or QApplication([])
    menu = RadialMenu(lambda paths: {}, lambda paths: "")
    menu.rings = {"Convert": [Item("PNG")] * 4, "Tools": [Item("Crop")] * 4}
    menu.ring_names = list(menu.rings)
    menu.spring = [0.0] * 4
    hub = QPointF(SIZE / 2, SIZE / 2)
    petal = QPointF(SIZE / 2 + R_IN + 30, SIZE / 2)
    menu._set_hover(menu.hit(petal), petal)
    end = time.monotonic() + 1.2
    while time.monotonic() < end:
        menu._set_hover(menu.hit(hub), hub)
        app.processEvents()
        time.sleep(0.01)
        assert menu.ring_idx == 0
    menu.next_ring()          # tapping Shift still flips
    assert menu.ring_idx == 1


@pytest.fixture
def menu(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)   # no GUI libraries
    from PySide6.QtWidgets import QApplication
    from dragshift.radial import Item, RadialMenu
    app = QApplication.instance() or QApplication([])
    rings = {"Convert": [Item(str(i)) for i in range(9)], "Tools": [Item(str(i)) for i in range(7)]}
    m = RadialMenu(lambda paths: rings, lambda paths: "2.0 MB")
    m._test_app = app
    yield m
    m.close_menu()


def _drop(menu, start, *moves):
    """Open during a drag at screen point `start`, move by each offset, drop. -> activated labels"""
    from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
    got = []
    menu.activated.connect(lambda item, paths: got.append(item.label))
    menu.popup(start)
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile("/tmp/a.jpg")])
    pos = QPointF(start - menu.pos())
    args = (Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    menu.dragEnterEvent(QDragEnterEvent(pos.toPoint(), *args))
    for dx, dy in moves:
        pos += QPointF(dx, dy)
        menu.dragMoveEvent(QDragMoveEvent(pos.toPoint(), *args))
    menu.dropEvent(QDropEvent(pos, *args))
    menu._test_app.processEvents()
    return got


def test_edge_popup_needs_movement_before_selecting(menu):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QGuiApplication
    g = QGuiApplication.primaryScreen().geometry()
    edge = QPoint(g.right() - 80, g.center().y())      # wheel is pushed left: opens on a petal
    assert _drop(menu, edge, (2, 1)) == []             # let go straight away: nothing converts
    assert _drop(menu, edge, (-20, 0), (-20, 0)) == ["2"]


def test_centred_popup_selects_immediately(menu):
    from PySide6.QtGui import QGuiApplication
    assert _drop(menu, QGuiApplication.primaryScreen().geometry().center(), (0, -100)) == ["0"]


def test_glass_is_ready_before_first_paint(menu):
    menu._raw_backdrop = Image.new("RGB", (400, 400), (40, 90, 120))
    menu._load(["/tmp/a.jpg"])
    assert not menu.liquid[9].isNull()
    menu.next_ring()
    assert not menu.liquid[7].isNull()


def _wait(app, cond):
    import time
    end = time.monotonic() + 5
    while not cond() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert cond()


def test_update_check(menu, monkeypatch):
    from dragshift import updates
    new, old = "a" * 40, "b" * 40
    monkeypatch.setattr(updates, "RUNNING", old)
    up, seen = updates.Updater(), []
    up.available.connect(lambda sha, manual: seen.append((sha, manual)))
    up.up_to_date.connect(lambda: seen.append("current"))
    up.check_failed.connect(lambda: seen.append("failed"))
    monkeypatch.setattr(updates, "latest_commit", lambda: new)
    up.check()
    _wait(menu._test_app, lambda: seen == [(new, False)])
    assert up.latest == new
    monkeypatch.setattr(updates, "latest_commit", lambda: old)
    up.check(manual=True)
    _wait(menu._test_app, lambda: seen[1:] == ["current"])
    assert up.latest == ""

    def offline():
        raise RuntimeError("offline")
    monkeypatch.setattr(updates, "latest_commit", offline)
    up.check(manual=True)
    _wait(menu._test_app, lambda: seen[2:] == ["failed"])


def test_just_updated_reports_once(tmp_path, monkeypatch):
    from dragshift import updates
    (tmp_path / "app").mkdir()
    monkeypatch.setattr(updates, "APP_DIR", tmp_path / "app")
    assert not updates.just_updated()
    (tmp_path / "app" / "COMMIT").write_text("new\n")
    (tmp_path / "updating").write_text("old")
    assert updates.just_updated() and not updates.just_updated()


def test_update_restarts_when_the_installer_left_us_running(menu, tmp_path, monkeypatch):
    """Mac pkill skips its own ancestors, i.e. this app: that looped "update available" forever."""
    from dragshift import updates
    (tmp_path / "app").mkdir()
    monkeypatch.setattr(updates, "APP_DIR", tmp_path / "app")
    monkeypatch.setattr(updates, "RUNNING", "old")

    def outcome(script):
        monkeypatch.setattr(updates, "_curl", lambda *a: Path(a[1]).write_text(script))
        up, seen = updates.Updater(), []
        up.latest = "new"
        up.restart_needed.connect(lambda: seen.append("restart"))
        up.install_failed.connect(lambda: seen.append("failed"))
        up.install()
        _wait(menu._test_app, lambda: seen)
        return seen
    assert outcome("exit 1") == ["failed"] and not updates.just_updated()
    assert outcome(f"echo new > '{tmp_path}/app/COMMIT'") == ["restart"]
    assert updates.just_updated()


def test_installer_finds_the_app_without_pkill():
    text = (Path(__file__).parent.parent / "install-mac-ko.sh").read_text(encoding="utf-8")
    assert "pkill -f" not in text and "pgrep -f" not in text
