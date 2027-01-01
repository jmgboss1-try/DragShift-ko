"""Find private information in recognised text: ID / phone / card numbers, keys and passwords,
e-mail, account numbers, names and addresses (Korean documents first).

Input is the OCR result (ocr.Line, normalised coordinates); output is where to put boxes.
Everything is pattern matching on this computer: nothing is sent anywhere. It errs on the side of
covering too much, because the user reviews the boxes before saving and a missed one costs more."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

Box = tuple[float, float, float, float]      # x0, y0, x1, y1, normalised 0..1

ID, LICENCE, PASSPORT, BUSINESS = "ID number", "Driver licence", "Passport", "Business no."
PHONE, CARD, ACCOUNT, EMAIL = "Phone", "Card", "Account", "E-mail"
KEY, NAME, ADDRESS, BIRTH = "Key · password", "Name", "Address", "Birth date"
KINDS = [ID, LICENCE, PASSPORT, BUSINESS, BIRTH, PHONE, CARD, ACCOUNT, EMAIL, KEY, NAME, ADDRESS]


@dataclass
class Hit:
    kind: str
    box: Box


# ---------------------------------------------------------------- text clean-up
# One character for one character, so positions in the cleaned text are valid in the original.
_DASHES = {ord(c): "-" for c in "‐‑‒–—―−－ー~∼〜"}
_WIDE = {0xFF01 + i: chr(0x21 + i) for i in range(94)}
_DIGITISH = str.maketrans("OoQlI|", "000111")      # usual OCR mix-ups inside numbers


def _clean(s: str) -> str:
    return s.translate(_WIDE).translate(_DASHES).replace("\u00a0", " ")


# ---------------------------------------------------------------- numbers
_S = r"[ \t]?"                      # OCR likes to add a space around separators
_X = r"[\d*●•xX]"                   # already partly masked numbers get covered too
# ID number: 6 digits + 7 digits. Forms print one digit per box, so single spaces are allowed anywhere.
_SIX = r"(?<!\d)(?<!\d[ -])\d(?: ?\d){5}"
_SEVEN = rf"{_X}(?: ?{_X}){{6}}(?![ -]?\d)"
RRN_DASH = re.compile(rf"{_SIX} *-{{1,2}} *{_SEVEN}")          # the shape alone is enough, any "date"
RRN_LOOSE = re.compile(rf"{_SIX} *[._=:·•]? *{_SEVEN}")         # no dash: must start with a real date
RRN_SHORT = re.compile(rf"{_SIX} *- *{_X}{{6}}(?!\d)")          # one digit lost in reading
_ID_LABEL = r"(?:주\s*민\s*(?:등\s*록\s*)?번\s*호|외국인\s*등록\s*번호|생년월일\s*/\s*주민번호)"
RRN_LABELLED = re.compile(rf"{_ID_LABEL}[^\d]{{0,8}}(?P<v>\d(?:[ .-]{{0,2}}{_X}){{5,}})")
RRN_FRONT = re.compile(rf"(?:^|[^\d-])(?P<v>\d(?: ?\d){{5}}) *-? *$")
RRN_BACK = re.compile(rf"^ *-? *(?P<v>{_SEVEN})")
_DIGITISH_ID = str.maketrans("OoQDlI|SsBZz", "00001115582"+"2")


def _real_date(six: str) -> bool:
    d = re.sub(r"\D", "", six)[:6]
    return len(d) == 6 and 1 <= int(d[2:4]) <= 12 and 1 <= int(d[4:6]) <= 31
NUMBERS: list[tuple[str, re.Pattern]] = [
    (LICENCE, re.compile(rf"(?<!\d)\d{{2}}{_S}-{_S}\d{{2}}{_S}-{_S}\d{{6}}{_S}-{_S}\d{{2}}(?!\d)")),
    (BUSINESS, re.compile(rf"(?<![\d-])\d{{3}}{_S}-{_S}\d{{2}}{_S}-{_S}\d{{5}}(?![\d-])")),
    (PHONE, re.compile(rf"(?<!\d)(?:\+?82{_S}-?{_S}\(?0?\)?|0)1[016789]{_S}[-.)]?{_S}[\d*]{{3,4}}{_S}[-.]?{_S}[\d*]{{4}}(?!\d)")),
    (PHONE, re.compile(rf"(?<![\d-])\(?0(?:2|[3-6]\d|70|50\d){_S}[-.)]{_S}\d{{3,4}}{_S}[-.]{_S}\d{{4}}(?![\d-])")),
]
CARD_RE = re.compile(r"(?<![\d-])(?:\d{4}([ -])[\d*xX●•]{4}\1[\d*xX●•]{4}\1[\d*xX●•]{3,4}|3[47]\d{2}[ -]\d{6}[ -]\d{5}|\d{15,16})(?![\d-])")


def luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


# ---------------------------------------------------------------- keys, passwords, e-mail
EMAIL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+-]*\s?@\s?[A-Za-z0-9-]+(?:\s?\.\s?[A-Za-z0-9-]+)*\s?\.\s?[A-Za-z]{2,}")
_U = r"[ _-]"                       # an underscore is often read as a space or a dash
KEYS = re.compile("|".join([
    r"\bsk-[A-Za-z0-9_-]{16,}",                                  # OpenAI, Anthropic …
    rf"\b[srp]k{_U}(?:live|test){_U}[A-Za-z0-9]{{10,}}",         # Stripe
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",                            # AWS
    rf"\bgh[pousr]{_U}[A-Za-z0-9]{{20,}}",                       # GitHub
    rf"\bgithub{_U}pat{_U}[A-Za-z0-9_]{{20,}}",
    r"\bglpat-[A-Za-z0-9_-]{15,}",                               # GitLab
    r"\bAIza[A-Za-z0-9_-]{30,}",                                 # Google
    r"\bxox[abeprs]-[A-Za-z0-9-]{10,}",                          # Slack
    r"\b(?:hf|npm)_[A-Za-z0-9]{20,}",                            # Hugging Face, npm
    r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}",             # SendGrid
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_.-]{8,}",               # JWT
    r"\b\d{8,10}:[A-Za-z0-9_-]{30,}",                            # Telegram bot
    r"(?<=://)[^\s:/@]+:[^\s@]+(?=@)",                           # user:password@host
    r"(?i:\bbearer\s+)[A-Za-z0-9._~+/=-]{16,}",
]))
_SECRET = (r"(?:pass(?:word|wd|phrase|code)|pwd|secret|token|api[ _-]?key|access[ _-]?key|secret[ _-]?key|"
           r"private[ _-]?key|auth[ _-]?key|client[ _-]?secret|비밀\s?번호|비번|패스워드|암호|시크릿(?:\s?키)?|토큰|"
           r"(?:API|인증|접근|액세스|비밀|보안)\s?키|인증\s?번호)")
SECRET_VALUE = re.compile(rf"{_SECRET}[A-Za-z0-9_]*[\"']?\s*(?:[:=]|=>|은|는)\s*(?P<v>[^\s,;]\S{{3,}})", re.I)
TOKEN = re.compile(r"(?<![\w/.+-])[A-Za-z0-9_+=-]{32,}(?![\w/.])")
PEM_BEGIN = re.compile(r"BEGIN [A-Z ]*PRIVATE KEY")
PEM_END = re.compile(r"END [A-Z ]*PRIVATE KEY")


def _random_looking(s: str) -> bool:
    """Long, mixed upper/lower/digits and high entropy: a key, not a word or an id."""
    if not (re.search(r"[a-z]", s) and re.search(r"[A-Z]", s) and re.search(r"\d", s)):
        return False
    return -sum(c / len(s) * math.log2(c / len(s)) for c in (s.count(x) for x in set(s))) > 3.8


# ---------------------------------------------------------------- Korean names and addresses
SURNAMES = set("김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민나진지엄채원"
               "천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예경봉사부")
TWO_SURNAMES = ("남궁", "황보", "제갈", "사공", "선우", "서문", "독고", "동방")
NOT_NAMES = {"주소", "전화", "연락처", "성별", "성명", "이름", "생년", "주민", "직업", "소속", "부서", "직위", "직급", "국적",
             "입력", "고객", "고객님", "회원", "회원님", "선생", "사장", "원장", "부장", "이사", "이사장", "변경", "확인", "신청",
             "서명", "기재", "정보", "조회", "검색", "선택", "없음", "미상", "성함", "대표", "주문", "배송", "본인", "여권",
             "면허", "안내", "전체", "공개", "비공개", "표시", "등록", "수정", "서울", "인천", "제주", "경기", "강원", "부산",
             "금액", "기간", "사업", "소유", "주문자", "구매자", "수령인", "예금주", "신청인", "보호자", "담당자", "대표자"}
_NAME_LABEL = (r"성\s*명|이\s*름|성\s*함|대표자(?:명)?|예금주(?:명)?|수령인|수취인|받는\s?(?:사람|분)|보내는\s?(?:사람|분)|"
               r"주문자(?:명)?|구매자(?:명)?|신청인|신청자|보호자|세대주|소유자|임대인|임차인|매도인|매수인|피보험자|계약자|담당자|환자명|고객명")
_NAME_VALUE = r"(?:[가-힣]{2,5}|[가-힣](?: [가-힣]){1,3})(?![가-힣])"
NAME_LABELLED = re.compile(rf"(?<![가-힣])(?:{_NAME_LABEL})\s*(?:\([^)]{{0,12}}\))?\s*[:;|]?\s*(?P<v>{_NAME_VALUE})")
NAME_TITLED = re.compile(r"(?<![가-힣])(?P<v>[가-힣]{2,4}?)\s?(?:고객님|회원님|님|씨|귀하)(?![가-힣])")
NAME_HANJA = re.compile(r"(?<![가-힣])(?P<v>[가-힣]{2,4}\s?\(\s?[\u4e00-\u9fff]{1,4}\s?\)?)")
NAME_ALONE = re.compile(r"^\s*(?P<v>[가-힣]{2,4}|[가-힣](?: [가-힣]){1,3})\s*(?:\(.*)?$")

_REGION = ("서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주|"
           "충청북|충청남|전라북|전라남|경상북|경상남")
ADDRESS_FREE = re.compile(
    rf"(?<![가-힣])(?:{_REGION})(?:특별자치시|특별자치도|특별시|광역시|시|도)?\s*[가-힣]{{1,6}}(?:시|군|구|읍|면|동|로|길)"
    r"(?=.*?\d).*")
ADDRESS_STREET = re.compile(r"(?<![가-힣])[가-힣]{1,5}(?:시|군|구)\s+.*?[가-힣\d]+(?:로|길|동|리)\s?(?:\d+번?길\s?)?\d+(?:-\d+)?(?:번지|호)?(?!\d|\s?[가-힣]*원).*")
_ADDR_LABEL = r"(?:도로명\s?|지번\s?|상세\s?|배송지?\s?|자택\s?|집\s?|현\s?)?주\s*소(?:지)?|배송지|거주지|등록기준지|본\s?적|소재지"
ADDRESS_LABELLED = re.compile(rf"(?<![가-힣])(?:{_ADDR_LABEL})\s*(?:\([^)]{{0,12}}\))?\s*[:;|]?\s*(?P<v>[가-힣\d(].*)")
ADDRESS_MORE = re.compile(r"\d+\s*(?:동|호|층|번지)|^\s*\(.*(?:동|아파트|빌라|가|리)|[가-힣\d]+(?:로|길)\s?\d+|아파트|빌라|오피스텔")

_BANK = (r"국민|신한|우리|하나|농협|기업|카카오\s?뱅크|토스\s?뱅크|케이\s?뱅크|새마을|수협|신협|우체국|대구|부산은행|경남은행|광주은행|"
         r"전북은행|제주은행|산업은행|씨티|제일|KB|NH|IBK|SC|은행|뱅크")
ACCOUNT_WORD = re.compile(rf"계좌|입금|송금|환불|{_BANK}", re.I)
ACCOUNT_RE = re.compile(r"(?<![\d-])\d{2,6}(?:\s?-\s?\d{2,7}){1,3}(?![\d-])|(?<![\d-])\d{10,14}(?![\d-])")
DATE_RE = re.compile(r"(?<!\d)(?:19|20)?\d{2}\s?[-./년]\s?\d{1,2}\s?[-./월]\s?\d{1,2}(?:\s?일)?(?!\d)|(?<!\d)(?:19|20)?\d{6}(?!\d)")
DATEISH = re.compile(r"^(?:19|20)\d{2}\s?-\s?\d{1,2}\s?-\s?\d{1,2}$")

# a label on its own ("성명" in one table cell): the value is in the next cell or the line below
_END = r"\s*(?:\([^)]{0,12}\))?\s*[:;|]?\s*$"
LABEL_ONLY = [
    (ID, re.compile(rf"{_ID_LABEL}{_END}")),
    (NAME, re.compile(rf"(?<![가-힣])(?:{_NAME_LABEL}){_END}")),
    (ADDRESS, re.compile(rf"(?<![가-힣])(?:{_ADDR_LABEL}){_END}")),
    (KEY, re.compile(rf"{_SECRET}{_END}", re.I)),
    (ACCOUNT, re.compile(rf"(?:계좌(?:\s?번호)?|입금\s?계좌){_END}")),
    (BIRTH, re.compile(rf"생\s*년\s*월\s*일{_END}")),
]


def is_name(s: str) -> bool:
    s = re.sub(r"\s", "", s)
    if s in NOT_NAMES or not 2 <= len(s) <= 5:
        return False
    if s.startswith(TWO_SURNAMES):
        return len(s) >= 3
    return s[0] in SURNAMES and len(s) <= 4


# ---------------------------------------------------------------- positions
def _weight(ch: str) -> float:
    if ch in " .,:;'|!()[]ilI1-":
        return 0.55
    return 1.75 if ord(ch) > 0x2E80 else 1.0


def _inside(box: Box, line) -> bool:
    """Don't trust a position that isn't on the line it came from: that leaves the text readable."""
    h = line.y1 - line.y0
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return (line.x0 <= cx <= line.x1 and line.y0 - h * 0.3 <= cy <= line.y1 + h * 0.3
            and box[3] - box[1] > h * 0.3 and box[2] > box[0])


def span_box(line, a: int, b: int) -> Box:
    """Where characters a..b of a line are. Uses the OCR engine's own answer when it has one,
    otherwise estimates from character widths and leaves a margin for being wrong."""
    if a <= 0 and b >= len(line.text):
        return line.x0, line.y0, line.x1, line.y1
    if line.locate is not None:
        box = line.locate(a, b)
        if box is not None and _inside(box, line):
            return box
    w = [_weight(c) for c in line.text]
    total = sum(w) or 1
    width = line.x1 - line.x0
    slack = 1.0 * width / total
    x0 = line.x0 + width * sum(w[:a]) / total - (slack if a > 0 else 0)
    x1 = line.x0 + width * sum(w[:b]) / total + (slack if b < len(w) else 0)
    return max(line.x0, x0), line.y0, min(line.x1, x1), line.y1


def _neighbour(lines, i: int):
    """The cell to the right on the same row, else the line right below."""
    me = lines[i]
    h = me.y1 - me.y0
    right = [l for l in lines if l is not me and l.x0 >= me.x1 - h * 0.3
             and min(l.y1, me.y1) - max(l.y0, me.y0) > 0.5 * min(h, l.y1 - l.y0)]
    if right:
        return min(right, key=lambda l: l.x0)
    return _below(lines, me)


def _below(lines, me, gap: float = 1.3):
    h = me.y1 - me.y0
    below = [l for l in lines if l is not me and 0 <= (l.y0 + l.y1) / 2 - me.y1 <= h * (gap + 0.5)
             and min(l.x1, me.x1) > max(l.x0, me.x0)]
    return min(below, key=lambda l: l.y0) if below else None


def merge(*scans: list[Hit]) -> list[Hit]:
    """Several readings of one picture: keep everything, drop boxes an earlier one already covers."""
    out: list[Hit] = []
    for hits in scans:
        new = []
        for h in hits:
            x0, y0, x1, y1 = h.box
            area = max(1e-9, (x1 - x0) * (y1 - y0))
            if not any(max(0, min(x1, o.box[2]) - max(x0, o.box[0])) * max(0, min(y1, o.box[3]) - max(y0, o.box[1]))
                       > 0.8 * area for o in out):
                new.append(h)
        out += new
    return out


# ---------------------------------------------------------------- detection
def _find_id(lines, texts, i, add):
    t = texts[i]
    n = t.translate(_DIGITISH_ID)

    def real(m) -> bool:        # mostly digits before the look-alike letters were swapped in
        return sum(c.isdigit() or c in "*●•" for c in t[m.start():m.end()]) >= 8

    for rx, check in ((RRN_LABELLED, None), (RRN_DASH, None), (RRN_LOOSE, _real_date), (RRN_SHORT, _real_date)):
        for s in (t, n):        # as written first: "ID 900101-…" must not become "10 900101-…"
            for m in rx.finditer(s):
                a, b = m.span("v") if "v" in rx.groupindex else m.span()
                if (rx is RRN_LABELLED or real(m)) and (check is None or check(s[a:b])):
                    add(ID, i, a, b)
    # the two halves read as separate pieces: "900101" "-" "1234567"
    front = RRN_FRONT.search(n)
    if front:
        me, h = lines[i], lines[i].y1 - lines[i].y0
        row = sorted((j for j, l in enumerate(lines) if j != i and l.x0 >= me.x1 - h * 0.3 and l.x0 - me.x1 < h * 4
                      and min(l.y1, me.y1) - max(l.y0, me.y0) > 0.5 * min(h, l.y1 - l.y0)),
                     key=lambda j: lines[j].x0)
        row = [j for j in row if texts[j].strip(" -.")]
        if row:
            back = RRN_BACK.search(texts[row[0]].translate(_DIGITISH_ID))
            if back and ("-" in t[front.end("v"):] or texts[row[0]].lstrip().startswith("-") or _real_date(front["v"])):
                add(ID, i, *front.span("v"))
                add(ID, row[0], *back.span("v"))


def find(lines) -> list[Hit]:
    texts = [_clean(l.text) for l in lines]
    index = {id(l): i for i, l in enumerate(lines)}
    taken: list[list[tuple[int, int]]] = [[] for _ in lines]
    hits: list[Hit] = []

    def add(kind: str, i: int, a: int, b: int) -> bool:
        while a < b and texts[i][a].isspace():
            a += 1
        while b > a and texts[i][b - 1].isspace():
            b -= 1
        if a >= b or any(a < y and x < b for x, y in taken[i]):
            return False
        taken[i].append((a, b))
        hits.append(Hit(kind, span_box(lines[i], a, b)))
        return True

    def whole(kind: str, i: int):
        add(kind, i, 0, len(texts[i]))

    in_pem = False
    for i, t in enumerate(texts):
        # private key blocks: everything between BEGIN and END
        if PEM_BEGIN.search(t):
            in_pem = True
        if in_pem:
            whole(KEY, i)
            in_pem = not PEM_END.search(t)
            continue
        if t.count("<") >= 3 and re.search(r"<<|< <", t):
            whole(PASSPORT, i)              # the two machine-readable lines of a passport
            continue
        _find_id(lines, texts, i, add)
        for m in EMAIL_RE.finditer(t):
            # "user:password@host" belongs to the key rule below
            if not t[:m.start()].endswith(":") or "://" not in t[:m.start()]:
                add(EMAIL, i, *m.span())
        for m in KEYS.finditer(t):
            if add(KEY, i, *m.span()) and m.end() >= len(t.rstrip()) - 1:
                _continue_key(lines, texts, index, i, whole)
        for m in SECRET_VALUE.finditer(t):
            if not re.fullmatch(r"[가-힣.!?~]+", m["v"]):      # "비밀번호: 입력하세요"
                add(KEY, i, *m.span("v"))
        for m in TOKEN.finditer(t):
            if _random_looking(m[0]):
                add(KEY, i, *m.span())

        n = t.translate(_DIGITISH)
        for s in (t, n):
            for m in CARD_RE.finditer(s):
                digits = re.sub(r"\D", "", m[0])
                if not m[0].isdigit() or luhn(digits):
                    add(CARD, i, *m.span())
            for kind, rx in NUMBERS:
                for m in rx.finditer(s):
                    add(kind, i, *m.span())
        for m in re.finditer(r"(?<![A-Za-z\d])[MSRODG](?:\d{8}|\d{3}[A-Z]\d{4})(?![A-Za-z\d])", t):
            add(PASSPORT, i, *m.span())
        if re.search(r"생\s*년\s*월\s*일|birth", t, re.I):
            for m in DATE_RE.finditer(n):
                add(BIRTH, i, *m.span())
        around = [t] + [texts[j] for j in (i - 1, i + 1) if 0 <= j < len(texts)]
        if any(ACCOUNT_WORD.search(s) for s in around):
            for m in ACCOUNT_RE.finditer(n):
                if 10 <= len(re.sub(r"\D", "", m[0])) <= 16 and not DATEISH.match(m[0]):
                    add(ACCOUNT, i, *m.span())

        for m in NAME_LABELLED.finditer(t):
            if is_name(m["v"]):
                add(NAME, i, *m.span("v"))
        for rx in (NAME_HANJA, NAME_TITLED):
            for m in rx.finditer(t):
                if is_name(re.sub(r"\(.*", "", m["v"])):
                    add(NAME, i, *m.span("v"))
        for rx in (ADDRESS_LABELLED, ADDRESS_FREE, ADDRESS_STREET):
            m = rx.search(t)
            if m is None:
                continue
            a, b = m.span("v") if "v" in rx.groupindex else m.span()
            if rx is ADDRESS_LABELLED and not re.search(r"\d|(?:시|도|군|구|동|읍|면|리|로|길)(?:\s|$)", t[a:b]):
                continue                    # "주소 변경 안내"
            if rx is not ADDRESS_LABELLED and len(t[:a].replace(" ", "")) <= 4 and re.fullmatch(r"[가-힣 ]*", t[:a]):
                a = 0                       # a region read with a gap ("서 울 특별시 …")
            if _add_address(i, a, b, texts, taken, add):
                _continue_address(lines, texts, index, i, whole)
                break

    for i, t in enumerate(texts):
        for kind, rx in LABEL_ONLY:
            if not rx.search(t):
                continue
            nb = _neighbour(lines, i)
            if nb is None:
                continue
            j = index[id(nb)]
            v = texts[j].strip()
            if any(r.search(v) for _, r in LABEL_ONLY):
                continue                    # another label, not a value
            if kind == NAME:
                m = re.match(rf"\s*{_NAME_VALUE}", texts[j])
                if m and is_name(m[0]):
                    add(NAME, j, *m.span())
            elif kind == ADDRESS:
                if re.search(r"[가-힣].*\d|(?:시|도|군|구|동|읍|면|리|로|길)(?:\s|$)", v):
                    whole(ADDRESS, j)
                    _continue_address(lines, texts, index, j, whole)
            elif kind == KEY:
                if len(v) >= 4 and not re.search(r"[가-힣]", v):
                    whole(KEY, j)
            elif kind == ID:
                if len(re.findall(_X, v)) >= 6:
                    whole(ID, j)
            elif kind == ACCOUNT:
                m = ACCOUNT_RE.search(v.translate(_DIGITISH))
                if m:
                    whole(ACCOUNT, j)
            elif DATE_RE.search(v.translate(_DIGITISH)):
                whole(BIRTH, j)

    # ID cards print the name without a label, just above the number
    for h in [h for h in hits if h.kind in (ID, LICENCE)]:
        size = h.box[3] - h.box[1]
        for i, l in enumerate(lines):
            m = NAME_ALONE.match(texts[i])
            if m and is_name(m["v"]) and -size * 6 <= (l.y0 + l.y1) / 2 - h.box[1] <= size * 4 \
                    and l.x0 < h.box[2] and l.x1 > h.box[0]:
                whole(NAME, i)
    return hits


def _add_address(i, a, b, texts, taken, add) -> bool:
    """The rest of the line, stopping before anything already covered (a phone number, say)."""
    later = [x for x, y in taken[i] if x >= a]
    return add(ADDRESS, i, a, min([b] + later))


def _continue_address(lines, texts, index, i, whole):
    """Addresses wrap: "…테헤란로 123," / "101동 1001호 (역삼동)"."""
    for _ in range(2):
        nb = _below(lines, lines[i], 0.9)
        if nb is None:
            return
        i = index[id(nb)]
        if not ADDRESS_MORE.search(texts[i]) or re.search(r"[:：]", texts[i]):
            return
        whole(ADDRESS, i)


def _continue_key(lines, texts, index, i, whole):
    """A long key wrapped onto the next lines."""
    for _ in range(3):
        nb = _below(lines, lines[i], 0.9)
        if nb is None:
            return
        i = index[id(nb)]
        t = texts[i].strip().strip("\"'")
        if not re.fullmatch(r"[A-Za-z0-9_\-+/=.]{6,}", t) or not re.search(r"\d", t):
            return
        whole(KEY, i)
