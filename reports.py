"""التقارير: PDF عربي (RTL)، ملفات Excel، وشهادات PDF مع QR."""
import io
import os
from datetime import date

import db

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoKufiArabic-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
]
FONT_NAME = "ArabicFont"
_font_ready = False


def ensure_font():
    """Register an Arabic-capable TTF with reportlab; returns its name."""
    global _font_ready
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if _font_ready:
        return FONT_NAME
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont(FONT_NAME, path))
                _font_ready = True
                return FONT_NAME
            except Exception:
                continue
    # bundled font in assets/ if system fonts missing
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "NotoNaskhArabic-Regular.ttf")
    if os.path.exists(local):
        try:
            pdfmetrics.registerFont(TTFont(FONT_NAME, local))
            _font_ready = True
            return FONT_NAME
        except Exception:
            pass
    return "Helvetica"


def ar(s):
    """Shape Arabic letters and apply RTL bidi for reportlab."""
    txt = str(s if s is not None else "")
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(txt))
    except Exception:
        return txt


# ============================ Excel ============================

def _sheet(wb, name, headers, rows):
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    ws = wb.create_sheet(title=name[:31])
    ws.sheet_view.rightToLeft = True
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="12243B")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for r in rows:
        ws.append([("" if v is None else v) for v in r])
    for i, h in enumerate(headers, 1):
        maxlen = max([len(str(h))] + [len(str(r[i - 1])) for r in rows if i - 1 < len(r) and r[i - 1] is not None] or [8])
        ws.column_dimensions[get_column_letter(i)].width = min(42, max(10, maxlen + 2))
    ws.freeze_panes = "A2"
    return ws


def student_xlsx(school, student):
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    sid = student["id"]
    cls = db.q1("SELECT c.name FROM class_students cs JOIN classes c ON c.id=cs.class_id WHERE cs.student_id=%s", (sid,))
    meta = student.get("meta") or {}
    _sheet(wb, "الطالب", ["البيان", "القيمة"], [
        ["الاسم", student.get("name")],
        ["الكود", student.get("code")],
        ["المدرسة", school.get("name")],
        ["الصف", cls["name"] if cls else ""],
        ["ولي الأمر", meta.get("guardian_name", "")],
        ["جوال ولي الأمر", meta.get("guardian_phone", "")],
    ])
    st = db.q("SELECT g.*, s.name subject_name FROM grades g JOIN subjects s ON s.id=g.subject_id WHERE g.student_id=%s ORDER BY g.date", (sid,))
    _sheet(wb, "الدرجات", ["المادة", "الاختبار", "الفصل", "الدرجة", "من", "التاريخ"],
           [[g.get("subject_name"), g.get("exam_type"), g.get("term"), g.get("score"), g.get("max_score"), str(g.get("date") or "")] for g in st])
    att = db.q("SELECT date, status FROM attendance WHERE student_id=%s ORDER BY date", (sid,))
    labels = {"present": "حاضر", "absent": "غائب", "late": "متأخر", "excused": "بعذر"}
    _sheet(wb, "الحضور", ["التاريخ", "الحالة"], [[str(a["date"]), labels.get(a["status"], a["status"])] for a in att])
    fees = db.q("SELECT * FROM fees WHERE student_id=%s ORDER BY id", (sid,))
    _sheet(wb, "الرسوم", ["البند", "المبلغ", "المدفوع", "المتبقي", "الاستحقاق"],
           [[f["title"], float(f["amount"] or 0), float(f["paid"] or 0), max(0.0, float(f["amount"] or 0) - float(f["paid"] or 0)), str(f.get("due_date") or "")] for f in fees])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def class_xlsx(school, cls):
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    studs = db.q("SELECT p.id, p.name, p.code FROM class_students cs JOIN people p ON p.id=cs.student_id WHERE cs.class_id=%s AND p.active ORDER BY p.name", (cls["id"],))
    rows = []
    for s in studs:
        cnt = db.q1("SELECT count(*) FILTER (WHERE status='present') p, count(*) FILTER (WHERE status='absent') a, count(*) FILTER (WHERE status='late') l, count(*) FILTER (WHERE status='excused') e FROM attendance WHERE student_id=%s", (s["id"],)) or {}
        avg = db.q1("SELECT round(avg(score/max_score*100),1) a FROM grades WHERE student_id=%s AND max_score>0", (s["id"],)) or {}
        rows.append([s["name"], s["code"], cnt.get("p", 0), cnt.get("a", 0), cnt.get("l", 0), cnt.get("e", 0), avg.get("a")])
    _sheet(wb, "كشف الصف", ["الطالب", "الكود", "حضور", "غياب", "تأخر", "بعذر", "المتوسط"], rows)
    _sheet(wb, "الدرجات", ["الطالب", "المادة", "الاختبار", "الفصل", "الدرجة", "من"],
           [[r["name"], r.get("subject_name"), r.get("exam_type"), r.get("term"), r.get("score"), r.get("max_score")] for r in db.q(
               "SELECT p.name, s.name subject_name, g.exam_type, g.term, g.score, g.max_score FROM grades g JOIN people p ON p.id=g.student_id JOIN subjects s ON s.id=g.subject_id JOIN class_students cs ON cs.student_id=p.id WHERE cs.class_id=%s ORDER BY p.name, s.name", (cls["id"],))])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def school_xlsx(school):
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    sid = school["id"]
    studs = db.q("SELECT p.id, p.name, p.code, c.name class_name, p.meta FROM people p LEFT JOIN class_students cs ON cs.student_id=p.id LEFT JOIN classes c ON c.id=cs.class_id WHERE p.school_id=%s AND p.role='student' AND p.active ORDER BY c.id, p.name", (sid,))
    _sheet(wb, "الطلاب", ["الاسم", "الكود", "الصف", "ولي الأمر", "الجوال"],
           [[s["name"], s["code"], s.get("class_name") or "", (s.get("meta") or {}).get("guardian_name", ""), (s.get("meta") or {}).get("guardian_phone", "")] for s in studs])
    staff = db.q("SELECT name, role, code, phone FROM people WHERE school_id=%s AND role IN ('teacher','deputy','classsup','manager') AND active ORDER BY role, name", (sid,))
    roles = {"teacher": "معلم", "deputy": "وكيل", "classsup": "مشرف فصل", "manager": "مدير"}
    _sheet(wb, "الكادر", ["الاسم", "الدور", "الكود", "الهاتف"], [[r["name"], roles.get(r["role"], r["role"]), r["code"], r["phone"]] for r in staff])
    gr = db.q("SELECT p.name student, s.name subject_name, g.exam_type, g.term, g.score, g.max_score, g.date FROM grades g JOIN people p ON p.id=g.student_id JOIN subjects s ON s.id=g.subject_id WHERE g.school_id=%s ORDER BY g.id", (sid,))
    _sheet(wb, "الدرجات", ["الطالب", "المادة", "الاختبار", "الفصل", "الدرجة", "من", "التاريخ"],
           [[g["student"], g.get("subject_name"), g.get("exam_type"), g.get("term"), g.get("score"), g.get("max_score"), str(g.get("date") or "")] for g in gr])
    att = db.q("SELECT a.date, p.name, a.status FROM attendance a JOIN people p ON p.id=a.student_id WHERE a.school_id=%s ORDER BY a.date", (school["id"],))
    _sheet(wb, "الحضور", ["التاريخ", "الطالب", "الحالة"], [[a["date"], a["name"], a["status"]] for a in att])
    fees = db.q("SELECT f.*, p.name student_name FROM fees f JOIN people p ON p.id=f.student_id WHERE f.school_id=%s ORDER BY f.id", (school["id"],))
    _sheet(wb, "الرسوم", ["الطالب", "الرسم", "المبلغ", "المدفوع", "الاستحقاق"], [[f["student_name"], f["title"], f["amount"], f["paid"], f["due_date"]] for f in fees])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ============================ PDFs ============================

def pdf_bytes(school, student, grades, attendance, fees):
    """Arabic RTL student report PDF (A4 portrait)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.pdfgen import canvas

    font = ensure_font()
    buf = io.BytesIO()
    W, H = A4
    c = canvas.Canvas(buf, pagesize=A4)
    NAVY = colors.HexColor("#12243b")
    GOLD = colors.HexColor("#b98a2e")
    LINE = colors.HexColor("#ddd6c8")
    R, L = W - 18 * mm, 18 * mm

    def header():
        c.setFillColor(NAVY)
        c.rect(0, H - 28 * mm, W, 28 * mm, fill=1, stroke=0)
        c.setFillColor(GOLD)
        c.rect(0, H - 30 * mm, W, 2 * mm, fill=1, stroke=0)
        c.setFillColor(colors.white)
        c.setFont(font, 16)
        c.drawRightString(R, H - 14 * mm, ar(school.get("name") or ""))
        c.setFont(font, 10)
        c.drawRightString(R, H - 22 * mm, ar("تقرير الطالب — المدرسة الذكية"))
        c.setFillColor(GOLD)
        c.setFont(font, 11)
        c.drawString(L, H - 20 * mm, str(date.today()))

    state = {"y": H - 40 * mm, "page": 1}

    def footer():
        c.setStrokeColor(LINE); c.setLineWidth(0.6)
        c.line(L, 14 * mm, R, 14 * mm)
        c.setFillColor(colors.HexColor("#6b7280")); c.setFont(font, 8.5)
        c.drawRightString(R, 9 * mm, ar("المدرسة الذكية — من Creative Media"))
        c.drawString(L, 9 * mm, str(state["page"]))

    def new_page():
        footer(); c.showPage(); header(); state["y"] = H - 40 * mm; state["page"] += 1

    def need(h):
        if state["y"] - h < 20 * mm:
            new_page()

    def section(title):
        need(14 * mm)
        state["y"] -= 4 * mm
        c.setFillColor(GOLD); c.rect(R - 3 * mm, state["y"] - 1.5 * mm, 3 * mm, 6 * mm, fill=1, stroke=0)
        c.setFillColor(NAVY); c.setFont(font, 13)
        c.drawRightString(R - 5 * mm, state["y"], ar(title))
        state["y"] -= 4 * mm
        c.setStrokeColor(LINE); c.line(L, state["y"], R, state["y"])
        state["y"] -= 5 * mm

    def row(cols, widths, bold=False, fill=None):
        need(7 * mm)
        h = 7 * mm
        if fill:
            c.setFillColor(fill); c.rect(L, state["y"] - 2 * mm, R - L, h, fill=1, stroke=0)
        x = R
        c.setFillColor(NAVY if not fill else colors.white)
        c.setFont(font, 9.5)
        for txt, w in zip(cols, widths):
            c.drawRightString(x - 2 * mm, state["y"] + 0.3 * mm, ar(txt))
            x -= w
        if not fill:
            c.setStrokeColor(colors.HexColor("#efebe2")); c.setLineWidth(0.4)
            c.line(L, state["y"] - 2 * mm, R, state["y"] - 2 * mm)
        state["y"] -= h

    header()
    # الطالب
    meta = student.get("meta") or {}
    cls = db.q1("SELECT c.name FROM class_students cs JOIN classes c ON c.id=cs.class_id WHERE cs.student_id=%s", (student["id"],))
    section("بيانات الطالب")
    info = [("الاسم", student.get("name") or ""), ("الكود", student.get("code") or ""), ("الصف", cls["name"] if cls else "—"),
            ("ولي الأمر", meta.get("guardian_name") or "—"), ("جوال ولي الأمر", meta.get("guardian_phone") or "—")]
    for i in range(0, len(info), 2):
        pair = info[i:i + 2]
        need(7 * mm)
        c.setFont(font, 10)
        x = R
        for k, val in pair:
            c.setFillColor(colors.HexColor("#6b7280")); c.setFont(font, 9)
            c.drawRightString(x, state["y"], ar(k))
            c.setFillColor(NAVY); c.setFont(font, 11)
            c.drawRightString(x - 22 * mm, state["y"], ar(str(val)))
            x -= (R - L) / 2
        state["y"] -= 7 * mm

    # الحضور (ملخص)
    section("ملخص الحضور")
    cnt = {"present": 0, "absent": 0, "late": 0, "excused": 0}
    for a in attendance or []:
        if a.get("status") in cnt:
            cnt[a["status"]] += 1
    labels = {"present": "حاضر", "absent": "غائب", "late": "متأخر", "excused": "بعذر"}
    need(12 * mm)
    bw = (R - L - 9 * mm) / 4
    for i, k in enumerate(["present", "absent", "late", "excused"]):
        x = R - i * (bw + 3 * mm) - bw
        c.setFillColor(colors.HexColor("#f7f6f2")); c.roundRect(x, state["y"] - 10 * mm, bw, 12 * mm, 2 * mm, fill=1, stroke=0)
        c.setFillColor(GOLD if k == "present" else (colors.HexColor("#b91c1c") if k == "absent" else NAVY))
        c.setFont(font, 14); c.drawCentredString(x + bw / 2, state["y"] - 4.5 * mm, str(cnt[k]))
        c.setFillColor(colors.HexColor("#6b7280")); c.setFont(font, 8.5)
        c.drawCentredString(x + bw / 2, state["y"] - 8.5 * mm, ar(labels[k]))
    state["y"] -= 16 * mm

    # الدرجات
    section("الدرجات")
    row(["المادة", "الاختبار", "الفصل", "الدرجة", "من", "التاريخ"], [50 * mm, 28 * mm, 26 * mm, 20 * mm, 16 * mm, 30 * mm], fill=NAVY)
    if not grades:
        row(["لا توجد درجات مسجلة"], [R - L])
    for g in grades or []:
        sc = g.get("score")
        sc_txt = ("%g" % float(sc)) if sc is not None else "—"
        row([g.get("subject_name") or "", g.get("exam_type") or "", g.get("term") or "", sc_txt, ("%g" % float(g.get("max_score") or 100)), str(g.get("date") or "")],
            [50 * mm, 28 * mm, 26 * mm, 20 * mm, 16 * mm, 30 * mm])
    valid = [float(g["score"]) / float(g["max_score"] or 100) * 100 for g in (grades or []) if g.get("score") is not None and float(g.get("max_score") or 0) > 0]
    if valid:
        need(8 * mm)
        state["y"] -= 2 * mm
        c.setFillColor(NAVY); c.setFont(font, 11)
        c.drawRightString(R, state["y"], ar("المتوسط العام: %.1f من 100" % (sum(valid) / len(valid))))
        state["y"] -= 8 * mm

    # الحضور التفصيلي (آخر 30)
    section("سجل الحضور (آخر 30 يوماً)")
    recent = list(attendance or [])[-30:]
    if not recent:
        row(["لا يوجد سجل حضور"], [R - L])
    else:
        cols = [("التاريخ", 35 * mm), ("الحالة", 30 * mm), ("التاريخ", 35 * mm), ("الحالة", 30 * mm)]
        for i in range(0, len(recent), 2):
            chunk = recent[i:i + 2]
            vals = []
            for a in chunk:
                vals += [str(a.get("date") or a.get("created_at") or ""), labels.get(a.get("status"), a.get("status") or "")]
            while len(vals) < 4:
                vals.append("")
            row(vals, [w for _, w in cols])

    # الرسوم
    section("الرسوم")
    row(["البند", "المبلغ", "المدفوع", "المتبقي", "الاستحقاق"], [60 * mm, 25 * mm, 25 * mm, 25 * mm, 32 * mm], fill=NAVY)
    if not fees:
        row(["لا توجد رسوم مسجلة"], [R - L])
    tot_due = 0.0
    for f in fees or []:
        amt, paid = float(f.get("amount") or 0), float(f.get("paid") or 0)
        rem = max(0.0, amt - paid)
        tot_due += rem
        row([f.get("title") or "", "%g" % amt, "%g" % paid, "%g" % rem, str(f.get("due_date") or "—")], [60 * mm, 25 * mm, 25 * mm, 25 * mm, 32 * mm])
    if fees:
        need(8 * mm)
        state["y"] -= 2 * mm
        c.setFillColor(NAVY); c.setFont(font, 11)
        c.drawRightString(R, state["y"], ar("إجمالي المتبقي: %g ريال" % tot_due))
        state["y"] -= 6 * mm

    footer()
    c.showPage()
    c.save()
    return buf.getvalue()


def cert_pdf(school, student, cert, verify_link):
    """Landscape A4 certificate with QR verification."""
    import qrcode
    from reportlab.lib.pagesizes import landscape, A4
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.pdfgen import canvas
    from reportlab.lib.utils import ImageReader
    font = ensure_font()
    buf = io.BytesIO()
    W, H = landscape(A4)
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setFillColor(colors.HexColor("#fbf8f1"))
    c.rect(0, 0, W, H, fill=1, stroke=0)
    c.setStrokeColor(colors.HexColor("#b98a2e")); c.setLineWidth(6)
    c.rect(16 * mm, 16 * mm, W - 32 * mm, H - 32 * mm)
    c.setStrokeColor(colors.HexColor("#12243b")); c.setLineWidth(1.2)
    c.rect(21 * mm, 21 * mm, W - 42 * mm, H - 42 * mm)
    c.setFillColor(colors.HexColor("#12243b")); c.setFont(font, 16)
    c.drawCentredString(W / 2, H - 44 * mm, ar(school["name"]))
    c.setFillColor(colors.HexColor("#b98a2e")); c.setFont(font, 32)
    c.drawCentredString(W / 2, H - 66 * mm, ar(cert.get("title") or cert.get("kind") or "شهادة تقدير"))
    c.setFillColor(colors.HexColor("#12243b")); c.setFont(font, 14)
    c.drawCentredString(W / 2, H - 84 * mm, ar("تُمنح هذه الشهادة إلى"))
    c.setFont(font, 36)
    c.drawCentredString(W / 2, H - 108 * mm, ar(student.get("name") or ""))
    body = (cert.get("body") or "").strip() or ("تقديراً لتميزه في " + (cert.get("kind") or ""))
    c.setFont(font, 13)
    c.drawCentredString(W / 2, H - 124 * mm, ar(body))
    c.setFont(font, 11)
    c.drawCentredString(W / 2, H - 140 * mm, ar("التاريخ: " + str(date.today()) + "   |   رقم التسلسل: " + str(cert.get("serial") or "")))
    try:
        qr = qrcode.QRCode(box_size=4, border=1)
        qr.add_data(verify_link)
        qr.make(fit=True)
        img = ImageReader(qr.make_image(fill_color="black", back_color="white").get_image())
        c.drawImage(img, 28 * mm, 28 * mm, 30 * mm, 30 * mm)
    except Exception:
        pass
    c.setFont(font, 9); c.setFillColor(colors.HexColor("#12243b"))
    c.drawString(62 * mm, 33 * mm, "Verify: " + str(verify_link))
    c.setFont(font, 10)
    c.drawRightString(W - 28 * mm, 33 * mm, ar("المدرسة الذكية — من Creative Media"))
    c.showPage(); c.save()
    return buf.getvalue()
