"""يقرا أكسل الشركة (Google Sheet) ويطلع منه الفنادق والمدد والأسعار والتواريخ لكل كروب.

ياخذ عمود البيع بس — ما ينشر التسديد ولا العمولة. الأعمدة تنعرف من عناوينها مو من مكانها،
فإذا الشركة بدّلت ترتيب الأعمدة يبقى يشتغل. إذا تبويب ما انقرا، الكروب يبقى على بياناته
القديمة بـ data.py، والـ build يطبع السبب.

python3 -I sheet.py book.xlsx   ->  يطبع ملخص اللي انقرا
"""
import re
import sys
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from datetime import date

SHEET_ID = "1EE1rFTwHFsm6fIUglgcI4zaH1i8FB4gNzmwhPbWogy0"
SHEET_URL = "https://docs.google.com/spreadsheets/d/%s/export?format=xlsx" % SHEET_ID

AR = re.compile(r"[؀-ۿ]")
LAT = re.compile(r"[A-Za-z]")


# ---------------------------------------------------------------- قراءة xlsx بدون مكتبات
def read_xlsx(path, visible=False):
    """visible: التبويبات والأسطر والأعمدة المخفية بالأكسل (قديمة) ما تنقرا، والنص المشطوب ما ينقرا."""
    N = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    z = zipfile.ZipFile(path)
    def struck(el):  # <strike/> أو <strike val="1"/> بخط الخلية أو جزء من النص
        x = el.find(N + "strike") if el is not None else None
        return x is not None and x.get("val", "1") not in ("0", "false")

    ss = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(N + "si"):
            runs = si.findall(N + "r")
            if visible and runs:  # نص بيه جزء مشطوب: الجزء المشطوب ينشال
                ss.append("".join(t.text or "" for r in runs if not struck(r.find(N + "rPr")) for t in r.iter(N + "t")))
            else:
                ss.append("".join(t.text or "" for t in si.iter(N + "t")))
    strike_xf = set()  # أنماط الخلايا اللي خطها مشطوب
    if visible and "xl/styles.xml" in z.namelist():
        stl = ET.fromstring(z.read("xl/styles.xml"))
        fonts = [struck(f) for f in (stl.find(N + "fonts") if stl.find(N + "fonts") is not None else [])]
        xfs = stl.find(N + "cellXfs")
        for i, x in enumerate(xfs if xfs is not None else []):
            fid = int(x.get("fontId", 0))
            if fid < len(fonts) and fonts[fid]:
                strike_xf.add(str(i))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}

    def col(ref):
        n = 0
        for ch in re.match(r"[A-Z]+", ref).group():
            n = n * 26 + ord(ch) - 64
        return n - 1

    book = {}
    for sh in ET.fromstring(z.read("xl/workbook.xml")).iter(N + "sheet"):
        if visible and sh.get("state") in ("hidden", "veryHidden"):
            continue
        t = rels[sh.get(R + "id")].lstrip("/")
        t = t if t.startswith("xl/") else "xl/" + t
        rows = []
        x = ET.fromstring(z.read(t))
        hide = set()  # أعمدة مخفية (1 = A)
        for c in x.iter(N + "col"):
            if visible and c.get("hidden") in ("1", "true"):
                hide.update(range(int(c.get("min")) - 1, int(c.get("max"))))
        for row in x.iter(N + "row"):
            if visible and row.get("hidden") in ("1", "true"):  # سطر مخفي بالأكسل ما ينقرا
                continue
            r = {}
            for c in row.iter(N + "c"):
                v, typ = c.find(N + "v"), c.get("t")
                if typ == "s" and v is not None:
                    val = ss[int(v.text)]
                elif typ == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(N + "t"))
                else:
                    val = v.text if v is not None else ""
                val = (val or "").strip()
                if c.get("s") in strike_xf:  # خلية مشطوبة بالأكسل ما تنقرا
                    continue
                if val and col(c.get("r")) not in hide:
                    r[col(c.get("r"))] = val
            if r:
                rows.append([r.get(i, "") for i in range(max(r) + 1)])
        book[sh.get("name")] = rows
    return book


# ---------------------------------------------------------------- تنظيف النصوص
def clean(s):
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub("[\u200e\u200f\u202a-\u202e\u2066-\u2069\u0307\u0640\"]", "", s).replace("\\", " ")
    s = s.replace("&amp;", "&")
    return re.sub(r"[ \t]+", " ", s).strip()


def key(s):
    return re.sub(r"\s+", "", clean(s))


def lines(s):
    return [x.strip(" -/*") for x in clean(s).split("\n") if x.strip(" -/*")]


def money(v):
    """'1075.0' '$460' '460$' '1,250,000' → رقم صحيح، أو None."""
    s = clean(v).replace("٬", "").replace("،", ",").replace("$", "")
    # رقم ناقص صفر بالأكسل («1,210,00»): ما ينعرف السعر الصحيح، فما ينشر
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+,\d{1,2}|\d{1,3}(?:\.\d{3})+\.\d{1,2}", s.strip()):
        return None
    # دينار بنقاط أو فواصل للآلاف: 1.385.000 / 2,475.000 / 810.000
    t = re.search(r"(?<![\d.,])\d{1,3}(?:[.,]\d{3})+(?![\d.,])", s)
    if t and not AR.search(s.replace("الف", "")):
        return int(re.sub(r"\D", "", t.group()))
    s = s.replace(",", "")
    m = re.search(r"\d+(?:\.\d+)?", s)
    if not m or re.search(r"[؀-ۿ]", s.replace("الف", "")):
        return None
    n = float(m.group())
    return int(round(n * 1000 if "الف" in s else n))


def fmt(n):
    if n is None:
        return ""
    return "{:,} د.ع".format(n) if n >= 10000 else "%d$" % n


def stars(v):
    m = re.search(r"\b([1-5])\b", clean(v))
    return m.group(1) if m else ""


EXTRA = re.compile(r"افطار|إفطار|فطور|عرض خاص|ينصح|خدمات|متاح|جيك|التوفر|اسرة|أسرة|الإقامة|الاقامة|^\d+\s*(?:نجوم|STARS?)", re.I)
EXTRA_TR = [  # ملاحظة الفندق كما هي بالأكسل ← صيغة الموقع
    (r"بدون (?:ا|إ)فطار", "بدون فطور"), (r"مع (?:ا|إ)فطار|مع فطور", "مع فطور"), (r"عرض خاص", "عرض خاص"),
    (r"متاح شهر 11", "متاح بشهر 11 فقط"), (r"جيك التوفر", "يتأكد التوفر قبل التثبيت"),
    (r"اسرة متصلة|أسرة متصلة", "أسرّة متصلة فقط"),
]


def hotel(cell):
    """خلية فندق ← (الاسم «عربي (English)»، ملاحظات، ينصح به)."""
    ls = [re.sub(r"\b\d\s*(?:stars?|نجوم)\b\s*\+?|\bVIP\b|بالسنتر", "", x, flags=re.I).strip(" /+") for x in lines(cell)]
    ls = [y.strip() for x in ls for y in (x.split("/") if AR.search(x) and LAT.search(x) else [x])]
    ls = [x for x in ls if x]
    ar = [x for x in ls if AR.search(x) and not EXTRA.search(x)]
    # «فندق تمر ان بدون افطار»: الاسم والملاحظة بنفس السطر ← ينشال «بدون افطار» ويبقى الاسم
    named = [re.sub(r"\s*(?:بدون|مع)\s*(?:(?:ا|إ)فطار|فطور)|\s*عرض خاص", "", x).strip()
             for x in ls if AR.search(x) and EXTRA.search(x) and x.startswith("فندق")]
    if named and named[0] != "فندق" and (not ar or ar[0].startswith(("منطقة", "شارع"))):
        ar = named + ar
    la = [x for x in ls if LAT.search(x) and not AR.search(x)]
    la = [re.sub(r"\b\d\s*stars?\b|\bVIP\b|\bHOTEL\b(?=\s*$)", "", x, flags=re.I).strip(" &+") for x in la]
    la = [x for x in la if LAT.search(x)]
    notes = []
    for pat, txt in EXTRA_TR:
        if re.search(pat, clean(cell)) and txt not in notes:
            notes.append(txt)
    a = re.sub(r"\s*&\s*", " + ", ar[0]) if ar else ""
    a = re.sub(r"\s*\d\s*(?:نجوم|stars?)\b.*$", "", a, flags=re.I).strip()
    e = " ".join(la[:1]).strip()
    e = re.sub(r"\s*[&+]\s*", " & ", e)
    e = (e.title() if e.isupper() else e).replace("\u0307", "")
    name = "%s (%s)" % (a, e) if a and e else (a or e)
    return name, notes, "ينصح" in cell


PLACE = [("منطقة", ""), ("الجيزه", "الجيزة"), ("الاهرامات", "الأهرامات"), ("دقيقه", "دقيقة"), ("القاهره", "القاهرة"),
         ("بيازيت لاللي", "بيازيد لالالي"), ("اقصراي", "أقصراي"), ("اقسراي", "أقصراي"), ("فندك زادة", "فندق زادة"),
         ("شارع وطن", "شارع الوطن"), ("اطلالة", "إطلالة"), ("مصر جديدة", "مصر الجديدة"), ("صف اول", "صف أول"),
         ("على بحر", "على البحر"), ("القاهرة زمالك", "الزمالك"), ("فندق جيد", ""), ("منتجع ممتاز", "")]


def place(v):
    s = "، ".join(lines(v)).replace(",", "،")
    for a, b in PLACE:
        s = s.replace(a, b)
    s = re.sub(r"\s*-\s*", "، ", s)
    return re.sub(r"(\s*،\s*)+", "، ", s).strip("، ")


def stay(v):
    """'6 ليالي كوالا\n2 ليالي لنكاوي' ← '6 ليالي كوالالمبور + ليلتين لنكاوي'."""
    ps = []
    for x in lines(v):
        x = re.sub(r"\bكوالا\b", "كوالالمبور", x)
        for a, b in (("بيناتج", "بينانغ"), ("جزيرة", "جزيرة صباح"), ("بوردكسن", "بورت ديكسون"), ("مالديف", "المالديف")):
            x = re.sub(r"\b%s$" % a, b, x)
        x = re.sub(r"^2 ليالي ", "ليلتين ", x)
        ps.append(x)
    if len(ps) == 1 and re.fullmatch(r"\d+ ليالي", ps[0]):
        ps[0] += " كوالالمبور"
    return " + ".join(ps)


def plan_len(v):
    """'8 أيام 7 ليالي' '15 أيام 14 ليالي' '5 ايام 4 ليالي' ← '8 أيام / 7 ليالي'."""
    m = re.search(r"(\d+)\s*(?:أيام|ايام|ياام|يوم).*?(\d+)\s*(?:ليالي|ليلة|ليله)", clean(v))
    if not m:
        m2 = re.search(r"(\d+)\s*(?:أيام|ايام|ياام|يوم)", clean(v))
        return ("%s أيام" % m2.group(1)) if m2 else clean(v)
    d, n = int(m.group(1)), int(m.group(2))
    return "%d %s / %d %s" % (d, "يوم" if d > 10 else "أيام", n, "ليلة" if n > 10 else "ليالي")


def dates(text, year_less=False):
    out = []
    t = clean(text)
    # تاريخ مخزون كرقم بالأكسل (46373 = 17-12-2026)
    if re.fullmatch(r"4\d{4}(\.0+)?", t):
        from datetime import timedelta
        x = date(1899, 12, 30) + timedelta(days=int(float(t)))
        return [x.strftime("%d-%m-%Y")]
    # السنة أول («2026\12\24» أو «2026-12-24»)
    for y, m, d in re.findall(r"(?<!\d)(20\d{2})[-./ ](\d{1,2})[-./ ](\d{1,2})(?!\d)", t):
        d, m = int(d), int(m)
        if 1 <= d <= 31 and 1 <= m <= 12 and "%02d-%02d-%s" % (d, m, y) not in out:
            out.append("%02d-%02d-%s" % (d, m, y))
    # تاريخين لازكين بالأكسل («08-01-202709-01-2027») ← ينفصلون
    t = re.sub(r"(20\d{2})(?=\d{1,2}[-./\\]\d{1,2}[-./\\]20\d{2})", r"\1 ", t)
    for d, m, y in re.findall(r"(?<![\d:])(\d{1,2})[-./\\](\d{1,2})(?:[-./\\](\d{4}))?(?![\d:])", t):
        if not y and not year_less:
            continue
        d, m = int(d), int(m)
        if not (1 <= d <= 31 and 1 <= m <= 12):
            continue
        y = int(y) if y else (date.today().year if m >= date.today().month - 1 else date.today().year + 1)
        s = "%02d-%02d-%d" % (d, m, y)
        if s not in out:
            out.append(s)
    return out


# ---------------------------------------------------------------- الجداول داخل التبويب
FIELDS = [  # الحقل، دالة تطابق عنوان العمود (بدون فراغات)
    ("sell", lambda h: h in ("البيع", "بيع", "المبيع", "الدبل", "سعرالبيع") or h.startswith("سعرالبالغ")),
    ("sdiff", lambda h: "سنكل" in h and ("فرق" in h or "اضافة" in h or "إضافة" in h)),  # فرق السنكل: دائماً بيع + فرق
    ("single", lambda h: "سنكل" in h),
    ("childbed", lambda h: "بالسرير" in h or "معسرير" in h),
    ("child", lambda h: "بدونسرير" in h or h.startswith("طفلمن2")),
    ("infant", lambda h: "رضيع" in h),
    ("hotel2", lambda h: h in ("الفندقفيبوكيت", "الفندقفيفوكيت", "الفندقفيبتايا", "فندقسوسة", "فندقالحمامات", "فندقعمان",
                               "فنادفتبليسي", "فنادقتبليسي", "اسمالفندقطرابزون", "اسمالفندقفيانطاليا")),
    ("hotel", lambda h: h in ("الفندق", "اسمالفندق", "اسمالمنتجع", "الفندقفيبانكوك", "اسمالفندقمسقط", "فندقتونس", "فندقالعقبة",
                              "فنادقباتومي", "اسمالفندقاسطنبول", "اسمالفندقفياسطنبول")),
    ("stars", lambda h: h in ("تقيمالفندق", "فئةالفندق", "الفئة")),
    ("loc", lambda h: h in ("الموقع", "موقعالفندق", "الموفع")),
    ("dur", lambda h: h in ("مدةالبقاء", "الايام", "عددالايام", "المدة", "عددالأيام")),
    ("stay", lambda h: h == "الاقامة"),
    ("prog", lambda h: h == "البرنامج"),
    ("date", lambda h: "تاريخ" in h or "تأريخ" in h),
]


def header(row):
    m = {}
    for i, c in enumerate(row):
        h = key(c)
        if len(h) > 35:  # خلية ملاحظات طويلة بسطر العناوين، مو عنوان عمود
            continue
        for f, ok in FIELDS:
            if f not in m and h and ok(h):
                m[f] = i
                break
    return m if "sell" in m else None


def tables(rows, gaps=False):
    """كل جدول بالتبويب: (عنوان الجدول، أعمدته، أسطره) — يوقف عند سطر بلا سعر وبلا فندق وبلا مدة.
    gaps: السطر الفاضي كلياً (فاصل بين الفنادق) ما يوقف الجدول."""
    out, i, title = [], 0, ""
    while i < len(rows):
        h = header(rows[i])
        if not h:
            title = " ".join(rows[i])
            i += 1
            continue
        body, j = [], i + 1
        while j < len(rows) and not header(rows[j]):
            r = rows[j] + [""] * 30
            if gaps and not any(clean(x) for x in rows[j]):
                j += 1
                continue
            if not any(clean(r[h[f]]) for f in ("sell", "hotel", "dur", "hotel2") if f in h):
                # سطر بيه خلية أو خليتين بس (مثل العمولة) وبعده أسعار بنفس الجدول: ما يوقف الجدول
                # (أو أسطر انشطبت بالأكسل) وبعدها أسعار بنفس الجدول خلال 3 أسطر: ما يوقف الجدول
                nxt = None
                for k in range(j + 1, min(j + 4, len(rows))):
                    if header(rows[k]):
                        break
                    rk = rows[k] + [""] * 30
                    if money(clean(rk[h["sell"]])) is not None:
                        nxt = rk
                        break
                if nxt and sum(1 for x in rows[j] if clean(x)) <= 2:
                    j += 1
                    continue
                break
            body.append(r)
            j += 1
        out.append((title, h, body))
        title = ""
        i = j
    return out


def cells(h, r, prev):
    """قيم السطر حسب أعمدة الجدول، والخلية الفاضية تاخذ قيمة السطر اللي قبلها."""
    v = {}
    for f, i in h.items():
        x = clean(r[i]) if i < len(r) else ""
        if not x and f not in ("sell", "single", "sdiff"):
            x = prev.get(f, "")
        v[f] = x
    return v


USED = []  # الجداول اللي انقرت للكروب الحالي (حتى ناخذ ملاحظاتها)

PRICED = {"sell", "single", "sdiff", "child", "childbed", "infant", "hotel", "hotel2", "stars", "loc", "dur", "comm"}
MOD = re.compile(r"(?:\+\s*\d[\d,.]*\s*(?:\$|الف|ألف|دينار|IQD)?|\d[\d,.]*\s*\$\s*\+|يخصم|يستقطع|ينقص|ينخصم|خصم|اضاف|إضاف|زياد)")


def table_notes(tbls):
    """أسطر الإضافات والخصومات المكتوبة بخانات الجدول (التاريخ، الملاحظات، العنوان) ← ملاحظات الكروب."""
    out = []
    for title, h, body in tbls:
        cols = {i for f, i in h.items() if f in PRICED}
        texts = [title] + [c for r in body for i, c in enumerate(r) if i not in cols]
        for t in texts:
            ls = [re.sub(r"\s+", " ", x).strip(" -=*•▪️") for x in clean(t).split("\n")]
            ls = [x for x in ls if x]
            for k, x in enumerate(ls):
                if not MOD.search(x) or not re.search(r"\d", x) or "ليالي" in x or re.fullmatch(r"[\d\s:]+", x):
                    continue
                if dates(x) and not re.search(r"\+\s*\d", x):
                    continue
                prev = ls[k - 1] if k else ""
                # «+60,000» تحت مجموعة تواريخ: الإضافة على هذني التواريخ
                if re.fullmatch(r"\+\s*\d[\d,.]*\s*\$?", x) and prev and dates(prev, True):
                    j = k - 1
                    while j > 0 and dates(ls[j - 1], True) and re.fullmatch(r"[\d\-/. ]+", ls[j - 1]):
                        j -= 1
                    span_ = ls[j] if j == k - 1 else ls[j] + " لحد " + ls[k - 1]
                    x = "رحلات " + span_ + ": إضافة " + x.lstrip("+ ")
                    air = re.search(r"طيران\s+(\S+)", clean(t))
                    if air:
                        x = "طيران " + air.group(1).replace("العراقيه", "العراقية") + "، " + x
                    if x not in out:
                        out.append(x)
                    continue
                # السطر يكمل اللي قبله: «في حال ...» ثم «يخصم 600$»، أو «اسعار شهر 12» ثم «+100$»
                if prev and (re.match(r"(يخصم|يستقطع|ينقص|ينخصم|يكون|ما عدا|\+|\d)", x) or prev.startswith("في حال")) \
                        and not MOD.search(prev):
                    x = prev + " " + x
                x = x.replace("من سعر الاكسل", "من السعر").strip()
                if x not in out:
                    out.append(x)
    return out


def table_flight(tbls):
    """أوقات الطيران المكتوبة بالأكسل (الذهاب 16:40، ترانزيت…، «نجف - كيش» ثم 16:00) ← تفاصيل الطيران."""
    out = []
    for title, h, body in tbls:
        cols = {i for f, i in h.items() if f in PRICED and f != "dur"}
        for t in [title] + [c for r in body for i, c in enumerate(r) if i not in cols]:
            ls = [re.sub(r"\s+", " ", x).strip(" -=*•") for x in clean(t).split("\n")]
            ls = [x for x in ls if x]
            for k, x in enumerate(ls):
                if not re.search(r"(?<!\d)\d{1,2}:\d{2}(?!\d)", x):
                    continue
                if re.fullmatch(r"[\d:\s]+(صباحا|صباحاً|مساء|مساءً|ظهرا|ظهراً|ص|م)?", x) and k:
                    x = ls[k - 1] + " " + x  # الوقت بسطر لوحده: ينربط بالسطر اللي قبله
                if not re.search(r"[؀-ۿ]", x):
                    continue
                x = re.sub(r"\s+", " ", x).strip()
                if x not in out:
                    out.append(x)
    return " · ".join(out[:6])


def opts(tbl, prog=None, single_diff=False):
    """أسطر الجدول ← خيارات الكروب بنفس أعمدة data.py."""
    USED.append(tbl)
    title, h, body = tbl
    rows, prev = [], {}
    for r in body:
        v = cells(h, r, prev)
        prev = v
        p = money(v.get("sell"))
        if p is None:
            continue
        name, notes, rec = hotel(v.get("hotel", ""))
        name2 = hotel(v.get("hotel2", ""))[0] if v.get("hotel2") else ""
        s = money(v.get("single"))
        d = money(v.get("sdiff"))
        if d is not None:  # عمود «فرق السنكل»: سعر السنكل = سعر البيع + الفرق
            s = p + d
        elif s is not None and s < p:  # السنكل أقل من البيع يعني مكتوب «فرق/إضافة»: ينجمع ويا البيع
            s += p
        loc = " · ".join(x for x in [place(v.get("loc", ""))] + notes if x)
        row = {"الفندق": name, "الفندق الثاني": name2, "الموقع": loc, "الفئة": stars(v.get("stars", "")),
               "ينصح به": "نعم" if rec else "", "سعر البيع": fmt(p), "السنكل": fmt(s),
               "الطفل بدون سرير": fmt(money(v.get("child"))), "الطفل بسرير": fmt(money(v.get("childbed"))),
               "الرضيع": fmt(money(v.get("infant")))}
        if prog:
            row["البرنامج"] = prog(v, title)
        rows.append(row)
    return rows


def table_dates(tbl, year_less=False):
    _, h, body = tbl
    out = []
    for r in body:
        for d in dates(r[h["date"]] if "date" in h else r[0], year_less):
            if d not in out:
                out.append(d)
    return out


# ---------------------------------------------------------------- كل كروب ومن وين ينقرا
def find(book, *names):
    """التبويب بالاسم؛ إذا أكثر من تبويب بنفس الاسم ياخذ اللي بيه أحدث تاريخ."""
    def newest(rows):
        ds = dates("\n".join(" ".join(r) for r in rows))
        return max((d[6:] + d[3:5] + d[:2] for d in ds), default="")
    def loose(x):  # اسم التبويب ينتغير شوية: ة/ه، أ/ا، & والفراغات
        return re.sub(r"[&+]", "", key(x)).replace("ة", "ه").replace("أ", "ا").replace("إ", "ا")
    for n in names:
        hits = [rows for k, rows in book.items() if key(k) == key(n)] or [rows for k, rows in book.items() if loose(k) == loose(n)]
        if hits:
            return max(hits, key=newest)
    raise KeyError("ما لكيت تبويب: " + " أو ".join(names))


def pick(tbls, test):
    for t in tbls:
        if test(t):
            return t
    raise KeyError("ما لكيت الجدول")


def has(h, *f):
    return all(x in h for x in f)


WEEK = [("سبت", "السبت"), ("احد", "الأحد"), ("أحد", "الأحد"), ("اثنين", "الاثنين"), ("ثلاثاء", "الثلاثاء"),
        ("اربعاء", "الأربعاء"), ("أربعاء", "الأربعاء"), ("خميس", "الخميس"), ("جمعة", "الجمعة")]


def muscat_plan(v, title):
    """'4 أيام' + «كل يوم سبت» ← '4 أيام · كل سبت'، وأكثر من يوم ← '8 أيام · السبت والثلاثاء والأربعاء'."""
    d = plan_len(v.get("dur", ""))
    m = re.search(r"كل\s*يوم[^\n]*", clean(v.get("date", "")))
    days = []
    for w in re.findall(r"[؀-ۿ]+", m.group() if m else ""):
        for a, b in WEEK:
            if w.endswith(a) and b not in days:
                days.append(b)
    if len(days) == 1:
        return d + " · كل " + ("أحد" if days[0] == "الأحد" else days[0][2:])
    return d + (" · " + " و".join(days) if days else "")


TRIED = set()  # كل كروب ينقرا من الأكسل؛ إذا ما انقرا ما يطلع بأسعار قديمة


def load(path):
    """يرجع {اسم الكروب: {"rows": [...], "dates": [...]}} وقائمة المشاكل."""
    book = read_xlsx(path, visible=True)  # بس التبويبات الظاهرة؛ المخفية قديمة
    # تبويبات داخلية للشركة (عمولات الطيران…) ما تنقرا أبداً حتى لو بيها أرقام
    book = {k: v for k, v in book.items() if not re.search(r"عمول", k)}
    live, errs = {}, []
    TRIED.clear()

    def add(name, fn):
        TRIED.add(name)
        USED.clear()
        try:
            got = fn()
            rows, ds = got[0], got[1]
            if not rows:
                raise ValueError("ما بيه أسعار")
            live[name] = {"rows": rows, "dates": ds, "notes": (list(got[2]) if len(got) > 2 else []) + table_notes(USED),
                          "flight": table_flight(USED)}
        except Exception as e:  # noqa: BLE001 — كروب واحد خربان ما يوقف الباقي
            errs.append("%s: %s" % (name, e))

    # تبويب انحذف أو انغيّر اسمه ما يوكّف الباقي: يرجع جداول فاضية وينكتب بالمشاكل
    def tabs(*names):
        try:
            return tables(find(book, *names))
        except KeyError as e:
            errs.append(str(e).strip("'"))
            return []

    def one(*names):
        t = tabs(*names)
        return t[0] if t else None

    def future(ds):
        today = date.today().strftime("%Y%m%d")
        return [d for d in ds if d[6:] + d[3:5] + d[:2] >= today]

    def multi(t, cols, field="الفندق الثاني"):
        """جدول بيه أكثر من عمود فندق (بتايا + بوكيت): الأسماء تنجمع بـ« + »."""
        title, h, body = t
        out, prev, keep, k = opts(t), {}, {}, 0
        for r in body:
            v = cells(h, r, prev)
            prev = v
            for c in cols:
                x = clean(r[c]) if c < len(r) else ""
                if x:
                    keep[c] = x
            if money(v.get("sell")) is None:
                continue
            out[k][field] = " + ".join(hotel(keep[c])[0] for c in cols if keep.get(c))
            k += 1
        return out

    def date_col(t):
        """عمود التاريخ بلا عنوان: أول خلية بيها تاريخ."""
        title, h, body = t
        if "date" not in h and body:
            i = next((i for i, c in enumerate(body[0]) if dates(c)), None)
            if i is None:  # تواريخ بلا سنة («27-12»)
                i = next((i for i, c in enumerate(body[0]) if dates(c, True)), None)
            if i is not None:
                h = dict(h, date=i)
        return title, h, body

    # تايلند: التبويب الجديد «تايلند» (بانكوك، بانكوك + بوكيت، بانكوك + بتايا + بوكيت)
    th = tabs("تايلند", "تايلنــــد ")
    th_b = lambda: pick(th, lambda t: "بوكيت" not in t[0] and "بتايا" not in t[0])
    th_p = lambda: pick(th, lambda t: "بوكيت" in t[0] and "بتايا" not in t[0])
    th_3 = lambda: pick(th, lambda t: "بوكيت" in t[0] and "بتايا" in t[0])
    add("بانكوك", lambda: (opts(th_b()), future(table_dates(th_b()))))
    add("بانكوك + بوكيت", lambda: (opts(th_p()), future(table_dates(th_p()))))
    add("بانكوك + بتايا + بوكيت", lambda: (multi(th_3(), [c for c in (2, 3)]), future(table_dates(th_3()))))
    th_pt = lambda: pick(th, lambda t: "بتايا" in t[0] and "بوكيت" not in t[0])
    add("بانكوك + بتايا", lambda: (opts(th_pt()), future(table_dates(th_pt()))))

    def th_ny():
        rows, ds = [], []
        for t in tabs("تايلند رأس السنة", "تايلند راس السنة"):
            where = "بانكوك + بتايا" if "بتايا" in t[0] else "بانكوك + بوكيت" if "بوكيت" in t[0] else "بانكوك فقط"
            pl = plan_len(t[0]) + " · " + where
            rows += opts(t, prog=lambda v, _, pl=pl: pl)
            ds += [d for d in future(table_dates(t)) if d not in ds]
        return rows, ds
    add("تايلند رأس السنة", th_ny)

    def ssh_ny():
        rows, ds = [], []
        for t in tabs("شرم الشيخ راس السنة", "شرم الشيخ رأس السنة"):
            pl = "8 أيام / 7 ليالي · " + ("4 ليالي شرم + 3 ليالي القاهرة" if "قاهرة" in t[0] or "قاهره" in t[0] else "شرم الشيخ فقط")
            rows += opts(t, prog=lambda v, _, pl=pl: pl)
            ds += [d for d in future(table_dates(t)) if d not in ds]
        return rows, ds
    add("شرم الشيخ رأس السنة", ssh_ny)

    def lanka_ny():
        t = one("سريلانكا رأس السنة", "سريلانكا راس السنة")
        rows = opts(t, prog=lambda v, title: plan_len(title))
        names, cur = [], None
        title, h, body = t
        for r in body:  # كل سعر بعده 3 أسطر: فندق كاندي ونوارا إليا وبينتوتا
            if money(r[h["sell"]] if h["sell"] < len(r) else "") is not None:
                cur = []
                names.append(cur)
            if cur is not None and h["hotel"] < len(r) and clean(r[h["hotel"]]):
                cur.append(hotel(r[h["hotel"]])[0])
        for r, n in zip(rows, names):
            r["الفندق"] = " + ".join(n)
            r["الموقع"] = "كاندي · نوارا إليا · بينتوتا"
        return rows, future(table_dates(t))
    add("سريلانكا رأس السنة", lanka_ny)

    mny = one("مسقط رأس السنة", "مسقط راس السنة")
    add("مسقط رأس السنة", lambda: (opts(mny, prog=lambda v, _: plan_len(v.get("dur", ""))), future(table_dates(mny))))

    def lanka():
        rows, ds = [], []
        for t in tabs("رحلات سريلانكا ", "سريلانكا "):
            for r in opts(t, prog=lambda v, title: plan_len(title)):
                r["الفندق"] = "راديسون + أراليا ريد + إيكو سورف"
                r["الموقع"] = ""
                rows.append(r)
            ds += [d for d in table_dates(t) if d not in ds]
        return rows, ds
    add("سريلانكا", lanka)

    my = tabs("ماليزيا ")

    def malaysia(t):
        rows = []
        title, h, body = t
        prev = {}
        out = opts(t)
        k = 0
        for r in body:
            v = cells(h, r, prev)
            prev = v
            if money(v.get("sell")) is None:
                continue
            pl = lines(v.get("prog", ""))
            name = re.sub(r"\s+", " ", pl[0]) if pl else ""
            for a, b in (("وجزيرة بيناتج", "وبينانغ"), ("وجزيرة صباح", "وصباح"), ("وبوردكسن", "وبورت ديكسون"),
                         ("وجزر المالديف", "والمالديف")):
                name = name.replace(a, b)
            extra = []
            for x in pl[1:]:
                if "عرسان" in x:
                    name += " للعرسان"
                elif "15 يوم" in x:
                    extra.append("الحجز قبل السفر بـ15 يوم")
                else:
                    extra.append(x)
            o = out[k]
            k += 1
            o["الموقع"] = " · ".join(x for x in [stay(v.get("stay", "")), o["الفندق"]] + extra if x)
            o["الفندق"] = name
            rows.append(o)
        return rows
    # التواريخ اللي فاتت تنشال؛ بعدها الكروب يبقى بـ«شهر 12 (+100$)» من معلومات الكروب
    add("ماليزيا", lambda: (malaysia(my[0]), future(table_dates(my[0]))))
    add("ماليزيا بدون طيران", lambda: (malaysia(my[1]), []))
    myn = tabs("ماليزيا راس السنة", "ماليزيا رأس السنة")
    add("ماليزيا رأس السنة", lambda: (malaysia(myn[0]), future(table_dates(myn[0]))))
    add("ماليزيا رأس السنة بدون طيران", lambda: (malaysia(pick(myn, lambda t: "بدون طيران" in t[0])), []))

    def sections(tbls):
        """جدول بيه أكثر من قسم بنفس العناوين (شرم فقط ثم شرم & القاهرة): كل قسم يبدي بخلية بعمود التاريخ."""
        out = []
        for title, h, body in tbls:
            c, cur = h.get("date", 0), []
            for r in body:
                if cur and c < len(r) and clean(r[c]):
                    out.append((title, h, cur))
                    cur = []
                cur.append(r)
            if cur:
                out.append((title, h, cur))
        return out

    def first_cell(t):
        return t[2][0][t[1].get("date", 0)] if t[2] else ""

    sh = sections(tabs("شرم الشيخ  ", "شرم الشيخ شهر 1", "شرم الشيخ شهر 2", "شرم الشيخ"))
    sh_only = lambda: pick(sh, lambda t: not re.search("قاهر", first_cell(t)))
    sh_cai = lambda: pick(sh, lambda t: re.search("قاهر", first_cell(t)))
    add("شرم الشيخ", lambda: (opts(sh_only()), future(table_dates(sh_only()))))
    add("شرم الشيخ + القاهرة", lambda: (opts(sh_cai()), future(table_dates(sh_cai()))))

    # القاهرة: تبويب لكل مطار (بغداد، أربيل، البصرة)، وبكل تبويب «القاهرة فقط» و«القاهرة & شرم الشيخ».
    # تبويب «القاهرة» القديم (مطار بغداد بس) يبقى ينقرا إذا رجع.
    CAI_TABS = [("بغداد", ("قاهره من بغداد ", "كروبات القاهره بغداد ", "القاهره ", "القاهرة ")),
                ("أربيل", ("قاهره من اربيل ",)), ("البصرة", ("قاهره من البصرة ",))]
    cai_tabs = []
    for city, names in CAI_TABS:
        try:
            cai_tabs.append((city, sections(tables(find(book, *names)))))
        except KeyError as e:
            if city == "بغداد":
                errs.append(str(e).strip("'"))

    def cairo(with_ssh):
        rows, ds, notes = [], [], []
        many = len(cai_tabs) > 1
        for city, secs in cai_tabs:
            t = next((t for t in secs if bool(re.search("شرم", first_cell(t))) == with_ssh), None)
            if t is None:
                continue
            pre = ("من %s · " % city) if many else ""
            rows += opts(t, prog=lambda v, _, pre=pre: pre + plan_len(v.get("dur") or first_cell(t)))
            got = future(table_dates(t))
            ds += [d for d in got if d not in ds]
            if many and got:
                notes.append("رحلات %s: %s" % (city, "، ".join(got)))
        return rows, sorted(ds, key=lambda d: d[6:] + d[3:5] + d[:2]), notes
    add("القاهرة", lambda: cairo(False))
    add("القاهرة + شرم الشيخ", lambda: cairo(True))

    for name, tab in (("مسقط من بغداد", ("مسقط بغداد  ", "مسقط بغداد& اربيل   ", "رحلات مسقط", "مسقط")), ("مسقط من أربيل", ("مسقط اربيل ",))):
        t = one(*tab)
        add(name, lambda t=t: (opts(t, prog=muscat_plan), table_dates(t)))

    ist = one("اسطنبول فلاي بغداد+ AJT", "اسطنبول فلاي بغداد")
    add("اسطنبول – فلاي بغداد", lambda: (opts(ist, prog=lambda v, _: plan_len(v["dur"])), table_dates(ist)))
    ia = one("اسطنبول عراقية")
    add("اسطنبول – العراقية", lambda: (opts(ia, prog=lambda v, _: plan_len(v["dur"])), table_dates(ia)))

    # بيروت: تبويب «بيروت عراقيه&اور» بيه جدولين (العراقية وطيران أور) ← كروب واحد «بيروت»
    def beirut():
        rows, ds = [], []
        for t in tabs("بيروت عراقيه&اور ", "بيروت عراقية&اور", "بيروت عراقيه", "بيروت عراقية", "بيروت "):
            first = clean(t[2][0][0]) if t[2] else ""
            air = "طيران أور" if "اور" in t[0] or "طيران اور" in first else "العراقية"
            rows += opts(t, prog=lambda v, _, air=air: air + " · " + plan_len(v["dur"]))
            ds += [d for d in future(table_dates(t, year_less=True)) if d not in ds]
        return rows, sorted(ds, key=lambda d: d[6:] + d[3:5] + d[:2])
    add("بيروت", beirut)

    # بيروت فلاي أربيل: كل أربعاء وسبت (مكتوبة بالخلية، بلا تواريخ)
    bfe = one("بيروت فلاي اربيل ", "بيروت فلاي أربيل")
    add("بيروت – فلاي أربيل", lambda: (opts(bfe, prog=lambda v, _: plan_len(v["dur"])), []))

    # القاهرة رأس السنة: إضافة ليلة رأس السنة لكل فندق بعمود خاص ← تنكتب ويا الفندق
    def cai_ny():
        rows, ds = [], []
        for t in tabs(" القاهرة راس السنة", "القاهرة رأس السنة"):
            title, h, body = t
            out = opts(t, prog=lambda v, _: "8 أيام / 7 ليالي" if "قاهره - شرم" not in title else "8 أيام / 7 ليالي · 4 القاهرة + 3 شرم الشيخ")
            k = 0
            for r in body:
                v = cells(h, r, {})
                if money(v.get("sell")) is None:
                    continue
                ny = [clean(c) for c in r if "$" in c and ("بالغ" in c or "للشخص" in c)]
                if ny:
                    out[k]["الموقع"] = " · ".join(x for x in [out[k]["الموقع"], "ليلة رأس السنة: +" + re.sub(r"\s*\n\s*", "، ", ny[0])] if x)
                k += 1
            rows += out
            if out:
                ds += [d for d in future(table_dates(t)) if d not in ds]
        return rows, ds
    add("القاهرة رأس السنة", cai_ny)

    # بدون طيران: تايلند (نفس جداول تايلند) وبيروت (السعر للشخص بالدبل، والسنكل)
    thl = tabs("تايلنــــد بدون طيران ", "تايلند بدون طيران")
    add("بانكوك بدون طيران", lambda: (opts(thl[0]), []))
    add("بانكوك + بوكيت بدون طيران", lambda: (opts(thl[1]), []))
    bl = one("بيروت بدون طيران")
    add("بيروت بدون طيران", lambda: (opts(bl, prog=lambda v, _: plan_len(v["dur"])), []))

    aq = one("كروب العقبة حفلة كاظم ")
    add("حفلة كاظم الساهر في العقبة – الأردن", lambda: (opts(aq), []))

    def tunis():
        rows = []
        for title, h, body in tabs("تونس  حفلة راغب علامه "):
            pl = ("تونس 3 ليالي + سوسة 4 ليالي" if "سوسة" in title else
                  "تونس 3 ليالي + الحمامات 4 ليالي" if "حمامات" in title else "تونس فقط")
            rows += opts((title, h, body), prog=lambda v, _, pl=pl: pl)
        return rows, []
    add("تونس + حفلة راغب علامة", tunis)

    amr = one("حفلة عمرو دياب القاهرة", "عمرو دياب& شاكيرا القاهرة", "عمرو دياب القاهرة")
    add("حفلة عمرو دياب في القاهرة",
        lambda: (opts(amr, prog=lambda v, _: plan_len(v["dur"])), table_dates(amr, year_less=True)))

    def kazim_ist():
        rows, ds = [], []
        for t in tabs("كاظم الساهر اسطنبول راس السنة", " اسطنبول راس السنة& كاظم الساهر", " اسطنبول راس السنة"):
            first = clean(t[2][0][t[1].get("date", 0)]) if t[2] else ""
            air = ("فلاي بغداد" if "فلاي" in first else "طيران أور" if re.search(r"طيران\s*اور", first) else
                   "الخطوط العراقية" if "العراقي" in first else "")
            rows += opts(t, prog=lambda v, _, air=air, first=first: air + " · " + plan_len(v.get("dur") or first))
            ds += [d for d in table_dates(t) if d not in ds]
        return rows, ds
    add("حفلة كاظم الساهر رأس السنة في اسطنبول", kazim_ist)

    for name, tab in (("حفلة كاظم الساهر رأس السنة في بيروت – العراقية", ("بيروت راس السنه عراقية ",)),
                      ("حفلة كاظم الساهر رأس السنة في بيروت", ("بيروت حفلة كاظم", "بيروت حفلة كاظم&شيرين", "بيروت حفلة كاظم وشيرين"))):
        t = one(*tab)

        def concert(t=t, tab=tab):
            # مواعيد الحفلات مكتوبة بسطر تحت الجدول («حفل كاظم الساهر يوم 28-12») ← ملاحظات الكروب
            try:
                raw = find(book, *tab)
            except KeyError:
                raw = []
            extra = [re.sub(r"\s+", " ", x).strip() for r in raw for c in r for x in clean(c).split("\n")
                     if x.strip().startswith("حفل") and dates(x, True)]
            return (opts(t, prog=lambda v, _: plan_len(v["dur"])), future(table_dates(date_col(t), year_less=True)), extra)
        add(name, concert)

    # بيروت رأس السنة (العراقية، بدون حفلة): المدة بالعمود الثاني (عمود «عدد الايام» قديم)، والتواريخ بلا سنة
    def bey_ny():
        title, h, body = one("بيروت راس السنة ", "بيروت رأس السنة")
        h = dict(h, dur=1)
        t = (title, h, body)
        return opts(t, prog=lambda v, _: plan_len(v["dur"])), future(table_dates(t, year_less=True))
    add("بيروت رأس السنة", bey_ny)

    # ---------------- كروبات العراقية الجديدة (جورجيا، طرابزون، أنطاليا) + تونس
    def fix(t, stars_col=None, hotel_col=None):
        """عمود فندق أو فئة بلا عنوان؛ والتبويب اللي بيه فندق واحد بس ينقرا كفندق أول."""
        title, h, body = t
        h = dict(h)
        if "hotel" not in h and hotel_col is not None:
            h["hotel"] = hotel_col
        if "hotel" not in h and "hotel2" in h:
            h["hotel"] = h.pop("hotel2")
        if "stars" not in h and stars_col is not None:
            h["stars"] = stars_col
        return title, h, body

    def geo_names(rows):
        """فنادق جورجيا مكتوبة بالإنكليزي وتحتها وصف عربي: الاسم إنكليزي والوصف يروح للموقع."""
        for r in rows:
            for k in ("الفندق", "الفندق الثاني"):
                m = re.match(r"^(.*?)\s*\(([^()]*[A-Za-z][^()]*)\)$", r[k])
                if m:
                    note = m.group(1).strip("() ")
                    r[k] = m.group(2)
                    if note and note not in r["الموقع"]:
                        r["الموقع"] = " · ".join(x for x in (r["الموقع"], note) if x)
        return rows

    def georgia():
        rows = []
        plans = ["8 أيام / 7 ليالي · 4 تبليسي + 3 باتومي", "8 أيام / 7 ليالي · تبليسي فقط", "14 يوم / 13 ليلة · تبليسي + باتومي"]
        for k, t in enumerate(tables(find(book, "جورجيا "), gaps=True)[:3]):
            rows += opts(fix(t), prog=lambda v, _, pl=plans[k]: pl)
        for t in tables(find(book, "جورجيا 12 يوم"), gaps=True)[:1]:
            rows += opts(fix(t), prog=lambda v, _: "12 يوم / 11 ليلة · 4 تبليسي + 7 باتومي (العودة من باتومي)")
        for t in tables(find(book, "جورجيا نظام اكواخ"), gaps=True)[:1]:
            rows += opts(fix(t, hotel_col=3), prog=lambda v, _: "8 أيام / 7 ليالي · تبليسي + 3 ليالي جبال (كودوري أو باكورياني) · سيارة خاصة")
        return geo_names(rows), []
    add("جورجيا", georgia)

    def georgia_ny():
        rows, ds = [], []
        plans = ["8 أيام / 7 ليالي · تبليسي + باتومي", "8 أيام / 7 ليالي · تبليسي فقط"]
        for k, t in enumerate(tables(find(book, "جورجيا راس السنة "), gaps=True)[:2]):
            rows += opts(fix(t), prog=lambda v, _, pl=plans[k]: pl)
            ds += [d for d in future(table_dates(t)) if d not in ds]
        return geo_names(rows), ds
    add("جورجيا رأس السنة", georgia_ny)

    def trabzon():
        rows, ds = [], []
        plans = ["8 أيام / 7 ليالي · طرابزون", "8 أيام / 7 ليالي · 6 ليالي طرابزون + ليلة أكواخ"]
        for k, t in enumerate(tables(find(book, "طرابزون "))[:2]):
            rows += opts(fix(t), prog=lambda v, _, pl=plans[k]: pl)
            ds += [d for d in future(table_dates(t)) if d not in ds]
        return rows, ds
    add("طرابزون", trabzon)

    def ist_trb():
        rows, ds = [], []
        plans = ["8 أيام / 7 ليالي · 3 طرابزون + 4 اسطنبول", "10 أيام / 9 ليالي · 3 طرابزون + 6 اسطنبول",
                 "10 أيام / 9 ليالي · 3 طرابزون + ليلة أكواخ + 5 اسطنبول"]
        for k, t in enumerate(tables(find(book, "اسطنبول & طرابزون "))[:3]):
            rows += opts(fix(t, stars_col=3), prog=lambda v, _, pl=plans[k]: pl)
            ds += [d for d in future(table_dates(t)) if d not in ds]
        return rows, ds
    add("اسطنبول + طرابزون", ist_trb)

    ayt = one("انطاليا ")
    add("أنطاليا", lambda: (opts(ayt, prog=lambda v, _: plan_len(v["dur"])), future(table_dates(ayt))))

    def ist_ayt():
        t = tables(find(book, "اسطنبول &انطاليا"), gaps=True)[0]
        pl = lambda v, _: plan_len(v["dur"]) + (" · 4 أنطاليا + 3 اسطنبول" if plan_len(v["dur"]).startswith("8") else " · 4 أنطاليا + 5 اسطنبول")
        return opts(t, prog=pl), future(table_dates(t))
    add("اسطنبول + أنطاليا", ist_ayt)

    # تبويب «دبي»: إذا بيه حفلة راشد الماجد ينقرا كروب الحفلة، وإلا كروب دبي العادي (مو الاثنين)
    dxb = one("دبي ", "رحلات دبي ")
    rashed = bool(dxb) and any("راشد" in c for r in [[dxb[0]]] + dxb[2] for c in r)
    if not rashed:
        # المدة بعمود «عدد الايام»، وإذا انشال العمود تنقرا من خلية التاريخ («كروب دبي 6 ايام 5 ليالي»)
        add("دبي", lambda: (opts(dxb, prog=lambda v, _: plan_len(v.get("dur") or v.get("date", ""))), future(table_dates(dxb))))
    drm = dxb if rashed else one("دبي + حفلة راشد الماجد", "دبي & حفلة راشد الماجد")
    add("دبي + حفلة راشد الماجد", lambda: (opts(drm, prog=lambda v, _: plan_len(v.get("date", ""))), future(table_dates(drm))))

    def dxb_ny():  # المدة بعمود بلا عنوان جنب اسم الفندق
        title, h, body = one("دبي راس السنة", "دبي رأس السنة")
        h = dict(h)
        if "dur" not in h:
            # أول سطر بيه المدة (أحياناً أول سطر بالجدول بس اسم الفندق والمدة بالسطر اللي بعده)
            h["dur"] = next(i for r in body for i, c in enumerate(r) if i != h.get("date") and re.search(r"\d\s*ايام", c))
        t = (title, h, body)
        return opts(t, prog=lambda v, _: plan_len(v["dur"])), future(table_dates(t))
    add("دبي رأس السنة", dxb_ny)

    # كأس السوبر الإسباني باسطنبول: التواريخ ثابتة بمعلومات الكروب (خلية الأكسل بيها مواعيد المباريات ويا السفر)
    def supercup():
        rows = []
        for t in tabs("كاس السوبر الاسباني اسطنبول")[:2]:
            pl = plan_len(t[0]) + " · " + ("3 مباريات" if "8" in plan_len(t[0])[:2] else "مباراتين")
            rows += opts(t, prog=lambda v, _, pl=pl: pl)
        return rows, []
    add("كأس السوبر الإسباني في اسطنبول", supercup)

    # حفلة أصالة نصري باسطنبول: سطر 6 أيام وسطر 8 أيام لكل فندق، والتواريخ لكل مدة بالخلية الأولى
    asa = one("اصالة نصري اسطنبول ", "أصالة نصري اسطنبول ")
    add("حفلة أصالة نصري في اسطنبول",
        lambda: (opts(asa, prog=lambda v, _: "فلاي بغداد · " + plan_len(v["dur"])), future(table_dates(asa))))

    # كيش: سطر العناوين فوق عنوان التبويب، والأسطر لحد «تعليمات وضوابط»
    def kish():
        rows = find(book, "كيش ", "كيش")
        hi = next(i for i, r in enumerate(rows) if header(r))
        h = dict(header(rows[hi]))
        # نهاية الجدول: سطر «تعليمات وضوابط» اللي ما بيه سعر (التعليمات صارت أحياناً بخانة الملاحظات بأول سطر)
        end = next((i for i, r in enumerate(rows) if i > hi and r and "تعليمات" in r[0]
                    and money(clean(r[h["sell"]] if h["sell"] < len(r) else "")) is None), len(rows))
        body = [r for r in rows[hi + 1:end] if any(clean(x) for x in r[1:])]
        out = opts(("", h, body), prog=lambda v, _: plan_len(v.get("dur", "")))
        k, prev = 0, {}
        for r in body:  # الاسم بلا تطويل، النجوم من ★، ووصف الفندق من عمود «الملاحظات»
            v = cells(h, r + [""] * 30, prev)
            if not r[1:2] or clean(r[1]) or clean(r[h["hotel"]] if h["hotel"] < len(r) else ""):
                prev["_note"] = clean(r[1]) if len(r) > 1 and clean(r[1]) else prev.get("_note", "")
                n = v.get("stars", "").count("★") or int((re.search(r"(\d)\s*نجو?م", v.get("hotel", "")) or [0, 0])[1])
                prev["_stars"] = str(n) if n else prev.get("_stars", "")
            prev.update(v)
            if money(v.get("sell")) is None:
                continue
            o = out[k]
            k += 1
            name = re.sub(r"\s+", " ", re.sub(r"[ـ*]+|\d\s*نجو?م", " ", v["hotel"])).strip()
            m = re.match(r"ترنج\s*(\d)\s*ليالي\s*\+\s*[اآ]سمان\s*(\d)", name)
            if "فقط ترنج" in v.get("dur", ""):
                name = "ترنج VIP (فطور وغداء)"
            elif m:
                name = "ترنج %s ليالي + آسمان %s ليالي VIP (ترنج فطور وغداء)" % m.groups()
            o["الفندق"] = re.sub(r"(\S)VIP", r"\1 VIP", name).replace("آسمان رويال", "آسمان رويال")
            o["الفئة"] = prev.get("_stars", "")
            o["الموقع"] = re.sub(r"\s*\*+\s*", " · ", re.sub(r"\s+", " ", prev.get("_note", ""))).strip(" ·")
        ds = []
        for r in body:
            for d, m, y in re.findall(r"(\d{2})-(\d{2})-(\d{4})", r[h["date"]] if h.get("date", 99) < len(r) else ""):
                x = "%s-%s-%s" % (d, m, y)
                if x not in ds:
                    ds.append(x)
        return out, future(ds)
    add("كيش", kish)

    def tunis2():
        rows, ds = [], []
        for title, h, body in tabs("تونس"):
            pl = ("8 أيام / 7 ليالي · تونس + سوسة" if "سوسة" in title else
                  "8 أيام / 7 ليالي · تونس + الحمامات" if "حمامات" in title else "8 أيام / 7 ليالي · تونس فقط")
            rows += opts(fix((title, h, body)), prog=lambda v, _, pl=pl: pl)
            ds += [d for d in future(table_dates((title, h, body))) if d not in ds]
        return rows, ds
    add("تونس", tunis2)

    return live, errs, book


# ---------------------------------------------------------------- الفنادق: سعر الليلة للشخص
HOTEL_TABS = [("اسطنبول", "فنادق اسطنبول "), ("مسقط", "فنادق مسقط NEW")]


def hotels(book):
    """[(المدينة، الفندق، الفئة، دبل، تربل، سنكل، الفطور)] من تبويبات الفنادق؛ الأعمدة تنعرف من عناوينها."""
    out = []
    for city, tab in HOTEL_TABS:
        try:
            rows = find(book, tab)
        except KeyError:  # التبويب مخفي أو انشال
            continue
        for i, r in enumerate(rows):
            hk = [key(c) for c in r]
            col = lambda *w: next((j for j, h in enumerate(hk) if all(x in h for x in w)), None)
            ch, cd, ct, cs = col("اسمالفندق"), col("الدبل") or col("دبل"), col("التربل") or col("تربل"), col("السنكل") or col("سنكل")
            if ch is None or cd is None:
                continue
            cst, cb = col("فئة"), col("افطار") or col("إفطار")
            for r2 in rows[i + 1:]:
                r2 = r2 + [""] * 12
                d = money(r2[cd])
                if d is None:
                    break
                name = hotel(r2[ch])[0]
                b = clean(r2[cb]) if cb is not None else ""
                out.append((city, name, stars(r2[cst]) if cst is not None else "", d,
                            money(r2[ct]) if ct is not None else d, money(r2[cs]) if cs is not None else None,
                            "بدون فطور" if "بدون" in b else "مع فطور" if b else ""))
            break
    return out


# ---------------------------------------------------------------- الفيزا: الأسعار والمدد من Visa Elite
VISA_NAMES = {"سيريلانكا": "سريلانكا", "الموزنبيق": "موزمبيق", "اثيوبيا": "إثيوبيا", "افغانستان": "أفغانستان",
              "اندونيسيا": "إندونيسيا", "إندونيسيا": "إندونيسيا", "كينيا": "كينيا", "بوليفيا": "بوليفيا",
              "موعد تركيا": "موعد فيزا تركيا", "العراق": "فيزا العراق", "شرق افريقيا": "شرق أفريقيا (أوغندا – رواندا – كينيا)",
              "ء": "الإمارات", "الاردن": "الأردن", "اذربيجان": "أذربيجان",
              "اسبانيا": "إسبانيا", "ايطاليا": "إيطاليا", "المجر": "هنغاريا", "هنكاريا": "هنغاريا"}


def span(v):
    """مدة مثل '5-3 ايام عمل' ← '3-5 أيام عمل'؛ أي نص مو مدة يرجع فاضي حتى يبقى القديم."""
    s = re.sub(r"(\d)(أيام|يوم|ساعة)", r"\1 \2", clean(v).replace("ايام", "أيام"))
    if not re.fullmatch(r"\d+(?:\s*-\s*\d+)?\s*(?:أيام|يوم|ساعة|ساعات|شهور|سنوات)(?: عمل)?", s):
        return ""
    return re.sub(r"(\d+)\s*-\s*(\d+)", lambda m: "%s-%s" % tuple(sorted((m.group(1), m.group(2)), key=int)), s)


def visas(book):
    """{الدولة: [(مدة الإصدار، سعر البيع، الصلاحية، نوع التأشيرة) لكل سطر بالترتيب]}"""
    rows = find(book, "Visa Elite")
    t = None
    for i, r in enumerate(rows):
        if "سعرالبيع" in [key(c) for c in r]:
            hk = [key(c) for c in r]
            t = (i, hk.index("الدولة"), hk.index("مدةالإصدار"), hk.index("سعرالبيع"), hk.index("الصلاحيةخارجبلدالزيارة"),
                 hk.index("نوعالتأشيرة") if "نوعالتأشيرة" in hk else None)
            break
    i0, cc, cd, cp, cv, ct = t
    out, cur = {}, None
    for r in rows[i0 + 1:]:
        r = r + [""] * 12
        c = lines(r[cc])
        p = money(r[cp])
        if c and p is None and not any(r[cc + 1:cp + 1]):
            cur = None  # عنوان منطقة
            continue
        if c:
            cur = VISA_NAMES.get(c[0], c[0])
            out.setdefault(cur, [])
        if cur and p is not None:
            out[cur].append((span(r[cd]), fmt(p), span(r[cv]), clean(r[ct]) if ct is not None else ""))
    return out


EU_NAMES = {"ايطاليا": "إيطاليا", "اسبانيا": "إسبانيا", "المانيا": "ألمانيا", "هنكاريا": "هنغاريا", "المجر": "هنغاريا"}


def visas_eu(book):
    """تبويب «فيزا اوربا»: {الدولة: [(مدة الإصدار، سعر البيع، الصلاحية)]} بنفس شكل visas."""
    rows = find(book, "فيزا اوربا", "فيزا اوروبا")
    out, t = {}, None
    for i, r in enumerate(rows):
        hk = [key(c) for c in r]
        if "البيع" in hk and "الدوله" in hk:
            t = (i, hk.index("الدوله"), hk.index("مدةالاصدار"), hk.index("البيع"), hk.index("الصلاحيةفيالعراق"))
            break
    if not t:
        return out
    i0, cc, cd, cp, cv = t
    for r in rows[i0 + 1:]:
        r = r + [""] * 12
        c = re.sub(r"\s*\(.*", "", clean(r[cc])).strip()
        p = money(r[cp])
        if c and p is not None:
            out[EU_NAMES.get(c, c)] = [(span(r[cd]), fmt(p), span(r[cv]), "")]
    return out


if __name__ == "__main__":
    live, errs, book = load(sys.argv[1])
    for k, v in live.items():
        print("%-55s %3d سطر  تواريخ: %s" % (k, len(v["rows"]), " ".join(v["dates"])))
        for r in v["rows"][:2]:
            print("     ", {a: b for a, b in r.items() if b})
    print("مشاكل:", errs or "ماكو")
    vs = visas(book)
    print("فيزا:", len(vs), "دولة", list(vs.items())[:3])
