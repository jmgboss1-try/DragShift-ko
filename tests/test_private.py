"""Private-info detection. All numbers, names and keys here are made up."""
import pytest
from PIL import Image

from dragshift import imaging, private as P
from dragshift.ocr import Line, word_locator

AN = "Ab3dEf6hIj9kLm2nOp5qRs8tUv1wXy4z"        # 32 random-looking characters


def lines(*texts):
    return [Line(t, 0.1, 0.1 + i * 0.06, 0.1 + 0.02 * len(t), 0.14 + i * 0.06) for i, t in enumerate(texts)]


def kinds(*texts):
    return sorted(h.kind for h in P.find(lines(*texts)))


@pytest.mark.parametrize("text,kind", [
    ("900101-1234567", P.ID), ("주민번호 900101 - 1234567", P.ID), ("9OO1O1-1234567", P.ID),
    ("123456-1234567", P.ID), ("000000-0000000", P.ID), ("주민등록번호 123456-1234567", P.ID), ("주민번호: 9001011", P.ID),
    ("9 0 0 1 0 1 - 1 2 3 4 5 6 7", P.ID), ("900101 - 1 234567", P.ID), ("900101.1234567", P.ID), ("900101_1234567", P.ID),
    ("900101·1234567", P.ID), ("9001O1-I23456B", P.ID), ("900101--1234567", P.ID), ("900101-123456", P.ID),
    ("900101 1234567", P.ID), ("ID 900101-1234567 ok", P.ID), ("tel010-1234-5678", P.PHONE), ("900101-1******", P.ID), ("9001011234567", P.ID), ("900101–2345678", P.ID),
    ("010-1234-5678", P.PHONE), ("Tel. 01012345678", P.PHONE), ("+82 10-1234-5678", P.PHONE),
    ("010 1234 5678", P.PHONE), ("02-123-4567", P.PHONE), ("(031) 123-4567", P.PHONE), ("010.1234.5678", P.PHONE),
    ("4111 1111 1111 1111", P.CARD), ("4111-1111-1111-1111", P.CARD), ("1234-****-****-5678", P.CARD),
    ("11-12-345678-90", P.LICENCE), ("M12345678", P.PASSPORT), ("M123A4567", P.PASSPORT),
    ("P<KORHONG<<GILDONG<<<<<<<<<<<", P.PASSPORT), ("등록번호 123-45-67890", P.BUSINESS),
    ("hong.gd@example.com", P.EMAIL), ("hong @ example . co . kr", P.EMAIL),
    ("국민은행 123456-04-123456", P.ACCOUNT), ("입금계좌: 3333-01-1234567", P.ACCOUNT), ("카카오뱅크 3333011234567", P.ACCOUNT),
    ("생년월일 1990.01.01", P.BIRTH),
    ("sk-" + "proj-" + AN, P.KEY), ("sk-" + "ant-api03-" + AN, P.KEY), ("AK" + "IA" + "ABCDEFGHIJKLMNOP", P.KEY),
    ("gh" + "p_" + AN, P.KEY), ("gh" + "p " + AN, P.KEY), ("AI" + "za" + AN + "abc", P.KEY),
    ("xo" + "xb-1234567890-abcdef", P.KEY), ("ey" + "JhbGciOiJI.eyJzdWIiOiIx.abc_def", P.KEY),
    ("DB_PASSWORD=hunter22!", P.KEY), ("비밀번호: abcd1234", P.KEY), ('"api_key": "abc-123-def"', P.KEY),
    ("CLIENT_SECRET = qwerty99", P.KEY), (AN, P.KEY), ("postgres://admin:s3cretpw@db.example.com", P.KEY),
    ("성명 홍길동", P.NAME), ("성 명 : 홍 길 동", P.NAME), ("이름: 김철수", P.NAME), ("예금주 남궁민수", P.NAME),
    ("홍길동(洪吉童)", P.NAME), ("홍길동 고객님", P.NAME), ("받는 사람: 이영희", P.NAME),
    ("서울특별시 강남구 테헤란로 123", P.ADDRESS), ("주소: 경기도 성남시 분당구 판교로 12", P.ADDRESS),
    ("서 울 특별시 강남구 테헤란로 123", P.ADDRESS), ("부산 해운대구 우동 1234", P.ADDRESS), ("성남시 분당구 판교역로 235", P.ADDRESS),
])
def test_finds(text, kind):
    assert kinds(text) == [kind]


@pytest.mark.parametrize("text", [
    "안녕하세요 반갑습니다", "2026-12-31 11:23", "합계 1,234,500원", "주문번호 20261231-000123", "Version 1.2.3",
    "1735600000000", "비밀번호: 입력하세요", "비밀번호를 잊으셨나요?", "주소 변경 안내", "이름을 입력하세요", "파일이름 변경",
    "사장님 안녕하세요", "고객님 감사합니다", "상품명 서울우유 1000ml", "서울 날씨 맑음", "IMG_8152.jpg", "운영시간 09:00-18:00",
    "1588-1234", "https://example.com/some/long/path/index.html", "가격 12,000 - 15,000", "대표 메뉴 짜장면 7000원",
    "20261231-1234567", "123456-04", "위도 375665.1269780", "3d2e1f0eb329bf2fc1f5e62fa1ae57016302b478",
])
def test_leaves_alone(text):
    assert kinds(text) == []


def test_label_in_one_cell_value_in_the_next():
    ls = [Line("성명", .1, .1, .18, .14), Line("홍길동", .3, .1, .42, .14),
          Line("주소", .1, .2, .18, .24), Line("서울특별시 강남구 테헤란로 123,", .3, .2, .8, .24),
          Line("101동 1001호 (역삼동)", .3, .25, .6, .29), Line("비밀번호", .1, .4, .2, .44),
          Line("qwer1234", .1, .45, .25, .49), Line("연락처", .1, .6, .2, .64)]
    assert sorted(h.kind for h in P.find(ls)) == sorted([P.NAME, P.ADDRESS, P.ADDRESS, P.KEY])


def test_id_number_read_in_pieces():
    assert [h.kind for h in P.find([Line("900101", .1, .1, .2, .14), Line("-1234567", .22, .1, .4, .14)])] == [P.ID] * 2
    assert [h.kind for h in P.find([Line("900101", .1, .1, .2, .14), Line("-", .21, .1, .22, .14),
                                    Line("1234567", .23, .1, .4, .14)])] == [P.ID] * 2
    assert [h.kind for h in P.find([Line("주민등록번호", .1, .1, .2, .14), Line("900101-1", .3, .1, .4, .14)])] == [P.ID]


def test_wrong_position_from_the_engine_is_not_trusted():
    h = P.find([Line("번호 900101-1234567", .1, .1, .5, .14, locate=lambda a, b: (.9, .9, .95, .95))])[0]
    assert h.box[0] < .25 and h.box[2] == .5 and h.box[1] == .1


def test_merge_keeps_what_either_reading_found():
    a, b, c = P.Hit(P.ID, (.1, .1, .5, .2)), P.Hit(P.ID, (.11, .1, .5, .2)), P.Hit(P.NAME, (.1, .4, .3, .5))
    assert P.merge([a], [b, c]) == [a, c]


def test_id_card_name_without_label():
    ls = [Line("주민등록증", .3, .1, .6, .16), Line("홍길동", .1, .25, .3, .3), Line("900101-1234567", .1, .35, .5, .4),
          Line("서울특별시 강남구 테헤란로 123", .1, .45, .7, .5), Line("역삼동", .1, .8, .2, .85)]
    assert sorted(h.kind for h in P.find(ls)) == sorted([P.NAME, P.ID, P.ADDRESS])


def test_wrapped_and_block_keys():
    assert kinds("sk-" + AN, "Qw3rTy7uI9oP1aS", "다음 문단입니다") == [P.KEY] * 2
    assert kinds("-----BEGIN RSA PRIVATE KEY-----", "MIIEabc", "def", "-----END RSA PRIVATE KEY-----", "끝") == [P.KEY] * 4


def test_several_on_one_line_do_not_swallow_each_other():
    assert kinds("성명 홍길동 010-1234-5678 hong@example.com") == sorted([P.NAME, P.PHONE, P.EMAIL])
    assert kinds("주소 서울 강남구 역삼동 123 전화 010-1234-5678") == sorted([P.ADDRESS, P.PHONE])


def test_box_covers_only_the_value():
    text = "전화번호 010-1234-5678 입니다"
    h = P.find([Line(text, 0, 0, 1, .1)])[0]
    assert .15 < h.box[0] < .4 and .7 < h.box[2] < .95
    # with word positions from the OCR engine the box is exact
    loc = word_locator([(0, 4, 0, 0, .3, .1), (5, 18, .35, .01, .8, .09), (19, 22, .85, 0, 1, .1)])
    assert P.find([Line(text, 0, 0, 1, .1, locate=loc)])[0].box == (.35, .01, .8, .09)


def test_redacted_copy_has_no_metadata(tmp_path):
    ex = Image.Exif()
    ex[0x010F] = "SecretCam"
    for ext in ("jpg", "png", "webp", "heic", "tiff"):
        src = tmp_path / f"a.{ext}"
        Image.new("RGB", (200, 100), "white").save(src, **({} if ext == "heic" else {"exif": ex}))
        out = imaging.save_like(imaging.redact(Image.open(src), [(10, 10, 50, 50)]), src, "Redacted")
        with Image.open(out) as im:
            assert 0x010F not in im.getexif(), ext


def test_redact_window_proposes_boxes(tmp_path, monkeypatch):
    import time
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    from PySide6.QtWidgets import QApplication
    from dragshift import ocr, tools
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(ocr, "engine", lambda im: lines("홍길동 고객님", "010-1234-5678", "010-9999-8888"))
    src = tmp_path / "a.png"
    Image.new("RGB", (1000, 800), "white").save(src)
    saved = []
    w = tools.RedactWindow(str(src), lambda action, srcs, outs, extra: saved.extend(outs))
    assert not w.primary_btn.isEnabled()
    end = time.monotonic() + 5
    while not w.primary_btn.isEnabled() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert [r.kind for r in w.view.rects].count(P.PHONE) == 2 and len(w.view.rects) == 3
    w._toggle_kind(P.PHONE, False)
    assert [r.kind for r in w.view.rects] == [P.NAME]
    w._toggle_kind(P.PHONE, True)
    w.save()
    im = Image.open(saved[0]).convert("L")
    assert im.getpixel((200, 145)) == 0 and im.getpixel((900, 700)) == 255
