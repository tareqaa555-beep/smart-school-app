"""خدمات إضافية في البوت لتغطية كل خدمات التطبيق:
نظرة عامة، استيراد الطلاب بالجملة، البحث والإدارة (طالب/معلم/صف/مادة)،
الجدول يدوياً، متابعة تسليم الواجبات، الرسوم والدفعات، سجل الإعلانات،
التحقق من الشهادات، حذف الإعلام، نشر/إيقاف الألعاب، رسالة الطالب للمدرسة،
أكواد المشرف والبحث عن مدرسة وتغيير خطتها."""
import json
import logging
from datetime import timedelta

import config as cfg
import db
import logic
import reports
import tg
from botui import (btn, kb, back, get_state, set_state, update_state, clear_state,
                   active_child, role_label, is_manager)

log = logging.getLogger("smart.more")


def esc(s):
    return tg.esc(s)


async def send(chat_id, text, markup=None):
    return await tg.send_message(chat_id, text, markup)


async def edit_or_send(chat_id, msg_id, text, markup=None):
    if msg_id:
        r = await tg.edit_message(chat_id, msg_id, text, markup)
        if (r or {}).get("ok"):
            return r
    return await tg.send_message(chat_id, text, markup)


def _clean(t):
    return "".join(ch for ch in str(t or "") if ch.isdigit())


async def _timetable_view(chat_id, msg_id, p, school, class_id):
    import bot as botmod
    await botmod.show_timetable(chat_id, msg_id, p, school, class_id)


# ============================================================ manager: overview

async def show_overview(chat_id, msg_id, p, school):
    sid = school["id"]
    today = logic.today()
    att = db.q1("SELECT count(*) FILTER (WHERE status='present') p, count(*) FILTER (WHERE status='absent') a, "
                "count(*) FILTER (WHERE status='late') l, count(*) FILTER (WHERE status='excused') e "
                "FROM attendance WHERE school_id=%s AND date=%s", (sid, today)) or {}
    done = db.q1("SELECT 1 x FROM attendance WHERE school_id=%s AND date=%s LIMIT 1", (sid, today))
    fees = db.q1("SELECT coalesce(sum(amount),0) t, coalesce(sum(paid),0) p FROM fees WHERE school_id=%s", (sid,))
    avg = db.q1("SELECT round(avg(score/max_score*100),1) a FROM grades WHERE school_id=%s AND max_score>0", (sid,))
    lines = [f"📊 <b>نظرة عامة — {esc(school['name'])}</b>", f"اليوم: {today} ({cfg.DAY_NAMES[(today.weekday() + 2) % 7]})", ""]
    if done:
        lines.append(f"✅ حضور اليوم: حاضر {att.get('p', 0)} • غائب {att.get('a', 0)} • متأخر {att.get('l', 0)} • بعذر {att.get('e', 0)}")
    else:
        lines.append("✅ حضور اليوم: لم يُسجّل بعد")
    total, paid = float(fees["t"]), float(fees["p"])
    lines.append(f"💰 الرسوم: الإجمالي {total:g} • المحصّل {paid:g} • المتبقي {total - paid:g} ريال")
    lines.append("📝 متوسط الدرجات: " + (f"{avg['a']}%" if avg and avg.get("a") is not None else "لا درجات بعد"))
    cls = logic.school_classes(sid)
    if cls:
        parts = []
        for c in cls[:12]:
            r = db.q1("SELECT count(*) a FROM attendance WHERE class_id=%s AND date=%s AND status='absent'", (c["id"], today)) or {"a": 0}
            parts.append(f"{c['name']} ({c['students']} طالب، غياب اليوم {r['a']})")
        lines.append("🏫 الصفوف: " + " • ".join(parts))
    pend = db.q("SELECT p.*, pe.name person FROM payments p LEFT JOIN people pe ON pe.id=p.person_id "
                "WHERE p.school_id=%s AND p.status='pending' ORDER BY p.id DESC LIMIT 5", (sid,))
    if pend:
        lines.append("")
        lines.append("💳 دفعات معلقة:")
        for x in pend:
            lines.append(f"• #{x['id']} {esc(x['title'])} — {float(x['amount']):g} ({esc(x['method'])})")
    hw = db.q("SELECT title FROM homework WHERE school_id=%s ORDER BY id DESC LIMIT 3", (sid,))
    if hw:
        lines.append("📖 آخر واجبات: " + " • ".join(esc(h["title"]) for h in hw))
    rows = [[btn("✅ الحضور", "att:pick"), btn("💰 الرسوم", "m:fees")],
            [btn("📢 الإعلانات", "mo:anns"), btn("📖 الواجبات", "hw:pick")],
            [back("menu")]]
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(rows))


# ============================================================ manager: import

async def import_start(chat_id, msg_id, p, school, tg_id):
    if not logic.can_write(school):
        await edit_or_send(chat_id, msg_id, "⛔ الاشتراك منتهي. جدّد من «الاشتراك» لإضافة طلاب.", kb([[btn("💳 الاشتراك", "sub:view"), back("menu")]]))
        return
    left = logic.quota_left(school)
    if left <= 0:
        await edit_or_send(chat_id, msg_id, f"وصلت حد باقتك ({logic.max_students(school)} طالب). رقّي إلى البريميوم أو تواصل معنا.",
                           kb([[btn("💳 الاشتراك", "sub:view"), back("menu")]]))
        return
    set_state(tg_id, "imp_students", "rows", {})
    txt = ("📥 <b>استيراد الطلاب دفعة واحدة</b>\n"
           "أرسل قائمة، كل طالب في سطر بالشكل:\n"
           "<code>الاسم | الصف | اسم ولي الأمر | هاتف ولي الأمر</code>\n"
           "الحقول بعد الاسم اختيارية، والصف الجديد يُنشأ تلقائياً.\n"
           f"المتبقي في باقتك: {left} طالب.\n\nمثال:\n<code>محمد علي | الرابع أ | علي محمد | 771111111\nسارة حسن | الرابع أ</code>")
    await edit_or_send(chat_id, msg_id, txt, kb([[back("m:students")]]))


async def _do_import(chat_id, tg_id, p, school, text):
    clear_state(tg_id)
    cls = {}
    for c in logic.school_classes(school["id"]):
        cls[c["name"].strip()] = c["id"]
    added = 0
    skipped = 0
    newcls = 0
    errs = []
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) == 1 and "|" not in lines[0] and "\t" not in lines[0] and "," not in lines[0] and "،" not in lines[0]:
        lines = [lines[0]]
    for ln in lines[:2000]:
        raw = ln.replace("\t", "|")
        if "|" not in raw and "،" in raw:
            raw = raw.replace("،", "|")
        if "|" not in raw and "," in raw:
            raw = raw.replace(",", "|")
        parts = [x.strip() for x in raw.split("|")]
        name = parts[0] if parts else ""
        if not name or name == "-":
            skipped += 1
            continue
        if logic.quota_left(school) <= 0:
            errs.append(f"توقف عند حد الباقة ({logic.max_students(school)} طالب)")
            break
        cname = parts[1].strip() if len(parts) > 1 else ""
        gname = parts[2].strip() if len(parts) > 2 else ""
        gphone = parts[3].strip() if len(parts) > 3 else ""
        if gname == "-":
            gname = ""
        if gphone == "-":
            gphone = ""
        cid = None
        if cname:
            cid = cls.get(cname)
            if not cid:
                c = db.x("INSERT INTO classes(school_id,name) VALUES(%s,%s) RETURNING *", (school["id"], cname))
                cid = cls[cname] = c["id"]
                newcls += 1
        try:
            logic.add_student(school["id"], name, cid, gname, gphone)
            added += 1
        except Exception as e:
            skipped += 1
            errs.append(f"{name}: خطأ")
            log.warning("import row: %s", e)
    out = [f"✅ <b>اكتمل الاستيراد</b>\nأُضيف: {added} طالب" + (f" • صفوف جديدة: {newcls}" if newcls else "") + f" • تُخطّي: {skipped}"]
    if errs:
        out.append("\nملاحظات:\n" + "\n".join("• " + esc(e) for e in errs[:5]))
    await send(chat_id, "\n".join(out),
               kb([[btn("👨‍🎓 الطلاب", "m:students"), btn("📥 استيراد آخر", "mo:import")], [btn("🏠 القائمة", "menu")]]))


# ============================================================ manager: search & manage

async def _find_results(chat_id, tg_id, p, school, text):
    q = "%" + text.strip() + "%"
    students = db.q("SELECT p.*, c.name class_name FROM people p LEFT JOIN class_students cs ON cs.student_id=p.id "
                    "LEFT JOIN classes c ON c.id=cs.class_id WHERE p.school_id=%s AND p.role='student' AND p.active "
                    "AND (p.name ILIKE %s OR upper(p.code)=upper(%s)) ORDER BY p.name LIMIT 12", (school["id"], q, text.strip()))
    teachers = db.q("SELECT * FROM people WHERE school_id=%s AND role IN ('teacher','deputy','classsup') AND active "
                    "AND (name ILIKE %s OR upper(code)=upper(%s)) ORDER BY name LIMIT 8", (school["id"], q, text.strip()))
    lines = [f"🔎 نتائج البحث عن: <b>{esc(text)}</b>"]
    rows = []
    for s in students:
        lines.append(f"👨‍🎓 {esc(s['name'])} — {esc(s.get('class_name') or 'بدون صف')} — <code>{esc(s['code'])}</code>")
        rows.append([btn(f"👨‍🎓 {s['name']} ({esc(s.get('class_name') or '')})", f"mo:stu:{s['id']}")])
    for t in teachers:
        lines.append(f"👩‍🏫 {esc(t['name'])} — {role_label(t['role'])} — <code>{esc(t['code'])}</code>")
        rows.append([btn(f"👩‍🏫 {t['name']} ({role_label(t['role'])})", f"mo:tea:{t['id']}")])
    if not students and not teachers:
        lines.append("لا نتائج. جرّب جزءاً من الاسم أو الكود.")
    rows.append([btn("🔎 بحث آخر", "mo:find"), back("menu")])
    await send(chat_id, "\n".join(lines), kb(rows))


async def show_student_card(chat_id, msg_id, p, school, sid):
    s = db.q1("SELECT * FROM people WHERE id=%s AND school_id=%s AND role='student' AND active", (sid, school["id"]))
    if not s:
        await edit_or_send(chat_id, msg_id, "الطالب غير موجود أو محذوف.", kb([[back("m:students")]]))
        return
    meta = s.get("meta") or {}
    cls = logic.student_class(sid)
    avg = db.q1("SELECT round(avg(score/max_score*100),1) a FROM grades WHERE student_id=%s AND max_score>0", (sid,))
    att = db.q1("SELECT count(*) FILTER (WHERE status='present') p, count(*) FILTER (WHERE status='absent') a, "
                "count(*) FILTER (WHERE status='late') l FROM attendance WHERE student_id=%s AND date >= date_trunc('month', CURRENT_DATE)", (sid,)) or {}
    fee = db.q1("SELECT coalesce(sum(amount),0) t, coalesce(sum(paid),0) p FROM fees WHERE student_id=%s", (sid,))
    due = float(fee["t"]) - float(fee["p"])
    txt = (f"👨‍🎓 <b>{esc(s['name'])}</b>\nالكود: <code>{esc(s['code'])}</code>\nالصف: {esc(cls['name'] if cls else 'بدون صف')}\n"
           f"ولي الأمر: {esc(meta.get('guardian_name') or '-')} — {esc(meta.get('guardian_phone') or '-')}\n"
           f"تيليجرام: {'مرتبط ✅' if s.get('tg_id') else 'غير مرتبط'}\n"
           f"المتوسط: {avg['a'] if avg and avg.get('a') is not None else '-'}%\n"
           f"حضور الشهر: حاضر {att.get('p', 0)} • غائب {att.get('a', 0)} • متأخر {att.get('l', 0)}\n"
           f"الرسوم: متبقٍ {due:g} ريال من {float(fee['t']):g}")
    rows = [[btn("✏️ تغيير الصف", f"mo:stcls:{sid}"), btn("📄 كشف PDF", f"mo:stupdf:{sid}")],
            [btn("🗑 حذف الطالب", f"mo:stdel:{sid}")],
            [btn("🔎 بحث آخر", "mo:find"), back("m:students")]]
    await edit_or_send(chat_id, msg_id, txt, kb(rows))


async def send_student_pdf(chat_id, sid, school):
    s = logic.get_person(sid)
    if not s or s["school_id"] != school["id"]:
        await send(chat_id, "الطالب غير موجود.")
        return
    grades = db.q("SELECT g.*, s.name subject_name FROM grades g JOIN subjects s ON s.id=g.subject_id WHERE g.student_id=%s ORDER BY g.date", (sid,))
    att = db.q("SELECT * FROM attendance WHERE student_id=%s ORDER BY date", (sid,))
    fees = db.q("SELECT * FROM fees WHERE student_id=%s", (sid,))
    pdf = reports.pdf_bytes(school, s, grades, att, fees)
    await tg.send_document(chat_id, pdf, f"student-{s['code']}.pdf", f"📄 كشف الطالب {esc(s['name'])}", mime="application/pdf")


async def show_teacher_card(chat_id, msg_id, p, school, tid):
    t = db.q1("SELECT * FROM people WHERE id=%s AND school_id=%s AND role IN ('teacher','deputy','classsup') AND active", (tid, school["id"]))
    if not t:
        await edit_or_send(chat_id, msg_id, "المعلم غير موجود.", kb([[back("menu")]]))
        return
    classes = db.q("SELECT c.name FROM classes c WHERE c.school_id=%s AND (c.teacher_id=%s OR EXISTS "
                   "(SELECT 1 FROM class_teachers ct WHERE ct.class_id=c.id AND ct.teacher_id=%s) OR EXISTS "
                   "(SELECT 1 FROM timetable tt WHERE tt.class_id=c.id AND tt.teacher_id=%s))", (school["id"], tid, tid, tid))
    txt = (f"👩‍🏫 <b>{esc(t['name'])}</b>\nالدور: {role_label(t['role'])}\nالكود: <code>{esc(t['code'])}</code>\n"
           f"الهاتف: {esc(t.get('phone') or '-')}\nتيليجرام: {'مرتبط ✅' if t.get('tg_id') else 'غير مرتبط'}\n"
           f"الصفوف: {esc('، '.join(c['name'] for c in classes) or '-')}")
    rows = [[btn("🗑 حذف المعلم", f"mo:tdel:{tid}")], [back("m:teachers")]]
    await edit_or_send(chat_id, msg_id, txt, kb(rows))


async def show_manage_classes(chat_id, msg_id, p, school):
    cls = logic.school_classes(school["id"])
    lines = ["⚙️ <b>إدارة الصفوف</b>"]
    rows = []
    for c in cls:
        lines.append(f"• {esc(c['name'])} — {c['students']} طالب")
        rows.append([btn(f"⚙️ {c['name']}", f"mo:cls:{c['id']}")])
    if not cls:
        lines.append("لا توجد صفوف بعد.")
    rows.append([btn("➕ إضافة صف", "m:addclass"), back("menu")])
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(rows))


async def show_class_card(chat_id, msg_id, p, school, cid):
    c = db.q1("SELECT * FROM classes WHERE id=%s AND school_id=%s", (cid, school["id"]))
    if not c:
        await edit_or_send(chat_id, msg_id, "الصف غير موجود.", kb([[back("mo:classes")]]))
        return
    tea = logic.get_person(c.get("teacher_id")) if c.get("teacher_id") else None
    n = db.q1("SELECT count(*) c FROM class_students WHERE class_id=%s", (cid,))["c"]
    txt = (f"🏫 <b>{esc(c['name'])}</b>\nالمرحلة: {esc(c.get('grade') or '-')}\nالمعلم المسند: {esc(tea['name'] if tea else '-')}\n"
           f"عدد الطلاب: {n}")
    rows = [[btn("✏️ تعديل الاسم", f"mo:clsren:{cid}"), btn("👩‍🏫 تعيين معلم", f"mo:clstea:{cid}")],
            [btn("🗑 حذف الصف", f"mo:clsdel:{cid}")],
            [back("mo:classes")]]
    await edit_or_send(chat_id, msg_id, txt, kb(rows))


async def show_manage_subjects(chat_id, msg_id, p, school):
    subs = logic.school_subjects(school["id"])
    lines = ["⚙️ <b>إدارة المواد</b>"]
    rows = []
    for s in subs:
        lines.append(f"• {esc(s['name'])}")
        rows.append([btn(f"🗑 {s['name']}", f"mo:subdel:{s['id']}")])
    if not subs:
        lines.append("لا توجد مواد بعد.")
    rows.append([btn("➕ إضافة مادة", "m:addsubject"), back("menu")])
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(rows))


# ============================================================ manager: fees & payments

async def show_fees_list(chat_id, msg_id, p, school):
    rows = db.q("SELECT f.*, pe.name student FROM fees f LEFT JOIN people pe ON pe.id=f.student_id WHERE f.school_id=%s ORDER BY f.id DESC LIMIT 30", (school["id"],))
    lines = ["📋 <b>قائمة الرسوم</b>"]
    btns = []
    for f in rows:
        rem = float(f["amount"]) - float(f["paid"])
        lines.append(f"• #{f['id']} {esc(f['title'])} — {esc(f.get('student') or '')} — {float(f['amount']):g} (مدفوع {float(f['paid']):g}، متبقٍ {rem:g})")
        if rem > 0:
            btns.append([btn(f"🗑 {esc(f['title'][:14])} — {esc((f.get('student') or '')[:12])}", f"mo:feedel:{f['id']}")])
    if not rows:
        lines.append("لا توجد رسوم مسجلة.")
    btns.append([btn("🧾 سجل الدفعات", "mo:pays"), back("m:fees")])
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))


async def show_payments_list(chat_id, msg_id, p, school):
    rows = db.q("SELECT * FROM payments WHERE school_id=%s ORDER BY id DESC LIMIT 20", (school["id"],))
    lines = ["🧾 <b>سجل الدفعات</b>"]
    for r in rows:
        st_lbl = {"confirmed": "مؤكدة", "pending": "معلقة", "rejected": "مرفوضة"}.get(r["status"], r["status"])
        lines.append(f"• #{r['id']} {esc(r['title'])} — {float(r['amount']):g} — {esc(r['method'])} — {st_lbl} — {str(r['created_at'])[:16]}")
    if not rows:
        lines.append("لا توجد دفعات بعد.")
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb([[back("m:fees")]]))


# ============================================================ manager: announcements history

async def show_announcements(chat_id, msg_id, p, school):
    rows = db.q("SELECT a.*, pe.name author FROM announcements a LEFT JOIN people pe ON pe.id=a.by_id WHERE a.school_id=%s ORDER BY a.id DESC LIMIT 10", (school["id"],))
    lines = ["📢 <b>الإعلانات</b>"]
    aud_lbl = {"all": "الجميع", "parents": "أولياء الأمور", "teachers": "المعلمون", "students": "الطلاب"}
    for a in rows:
        lines.append(f"• <b>{esc(a['title'] or 'إعلان')}</b> — {aud_lbl.get(a.get('audience'), a.get('audience') or '')} — {str(a['created_at'])[:10]}\n  {esc((a['body'] or '')[:100])}")
    if not rows:
        lines.append("لا توجد إعلانات بعد.")
    rows_kb = [[btn("➕ إعلان جديد", "ann:new")], [back("menu")]]
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(rows_kb))


# ============================================================ manager: timetable manual edit

async def tt_add_days(chat_id, msg_id, p, school, cid):
    rows = []
    cur = []
    for i, dn in enumerate(cfg.DAY_NAMES):
        cur.append(btn(dn, f"mo:ttday:{cid}:{i}"))
        if len(cur) == 2:
            rows.append(cur)
            cur = []
    if cur:
        rows.append(cur)
    rows.append([back(f"m:ttc:{cid}")])
    await edit_or_send(chat_id, msg_id, "➕ <b>إضافة/تعديل حصة</b>\nاختر اليوم:", kb(rows))


async def tt_add_periods(chat_id, msg_id, cid, day):
    periods = int(db.setting("periods", 7) or 7)
    rows = []
    cur = []
    for i in range(1, periods + 1):
        cur.append(btn(f"حصة {i}", f"mo:ttper:{cid}:{day}:{i}"))
        if len(cur) == 4:
            rows.append(cur)
            cur = []
    if cur:
        rows.append(cur)
    rows.append([back(f"mo:ttadd:{cid}")])
    await edit_or_send(chat_id, msg_id, f"اليوم: {cfg.DAY_NAMES[day]} — اختر الحصة:", kb(rows))


async def tt_add_subjects(chat_id, msg_id, school, cid, day, period):
    subs = logic.school_subjects(school["id"])
    rows = []
    cur = []
    for s in subs:
        cur.append(btn(s["name"], f"mo:ttsub:{cid}:{day}:{period}:{s['id']}"))
        if len(cur) == 2:
            rows.append(cur)
            cur = []
    if cur:
        rows.append(cur)
    rows.append([btn("بدون مادة", f"mo:ttsub:{cid}:{day}:{period}:0")])
    rows.append([back(f"mo:ttday:{cid}:{day}")])
    await edit_or_send(chat_id, msg_id, "اختر المادة:", kb(rows))


async def tt_add_teachers(chat_id, msg_id, school, cid, day, period, sub_id):
    tea = db.q("SELECT * FROM people WHERE school_id=%s AND role IN ('teacher','deputy','classsup') AND active ORDER BY name LIMIT 30", (school["id"],))
    rows = []
    cur = []
    for t in tea:
        cur.append(btn(t["name"], f"mo:tttea:{cid}:{day}:{period}:{sub_id}:{t['id']}"))
        if len(cur) == 2:
            rows.append(cur)
            cur = []
    if cur:
        rows.append(cur)
    rows.append([btn("بدون معلم", f"mo:tttea:{cid}:{day}:{period}:{sub_id}:0")])
    rows.append([back(f"mo:ttper:{cid}:{day}:{period}")])
    await edit_or_send(chat_id, msg_id, "اختر المعلم:", kb(rows))


async def tt_save_slot(chat_id, msg_id, p, school, cid, day, period, sub_id, teacher_id):
    c = db.q1("SELECT * FROM classes WHERE id=%s AND school_id=%s", (cid, school["id"]))
    if not c:
        return
    db.x("DELETE FROM timetable WHERE class_id=%s AND day=%s AND period=%s", (cid, day, period))
    db.x("INSERT INTO timetable(school_id,class_id,day,period,subject_id,teacher_id) VALUES(%s,%s,%s,%s,%s,%s)",
         (school["id"], cid, day, period, sub_id or None, teacher_id or None))
    await _timetable_view(chat_id, msg_id, p, school, cid)


async def tt_del_list(chat_id, msg_id, school, cid):
    rows = db.q("SELECT t.*, s.name subject_name FROM timetable t LEFT JOIN subjects s ON s.id=t.subject_id WHERE t.class_id=%s AND t.school_id=%s ORDER BY t.day, t.period", (cid, school["id"]))
    btns = []
    cur = []
    for r in rows:
        dn = cfg.DAY_NAMES[r["day"]] if 0 <= r["day"] < 7 else str(r["day"])
        cur.append(btn(f"{dn} ح{r['period']} {r.get('subject_name') or ''}", f"mo:ttdel2:{r['id']}:{cid}"))
        if len(cur) == 2:
            btns.append(cur)
            cur = []
    if cur:
        btns.append(cur)
    if not rows:
        btns.append([btn("لا توجد حصص", "noop")])
    btns.append([back(f"m:ttc:{cid}")])
    await edit_or_send(chat_id, msg_id, "🗑 اختر الحصة لحذفها:", kb(btns))


# ============================================================ manager/staff: homework submissions

async def show_homework_detail(chat_id, msg_id, p, school, hid):
    h = db.q1("SELECT h.*, c.name class_name, s.name subject_name FROM homework h LEFT JOIN classes c ON c.id=h.class_id "
              "LEFT JOIN subjects s ON s.id=h.subject_id WHERE h.id=%s AND h.school_id=%s", (hid, school["id"]))
    if not h:
        await edit_or_send(chat_id, msg_id, "الواجب غير موجود.", kb([[back("menu")]]))
        return
    rows = db.q("SELECT pe.name, (hs.done IS TRUE) done FROM homework h JOIN class_students cs ON cs.class_id=h.class_id "
                "JOIN people pe ON pe.id=cs.student_id LEFT JOIN homework_submissions hs ON hs.homework_id=h.id AND hs.student_id=cs.student_id "
                "WHERE h.id=%s AND h.school_id=%s ORDER BY pe.name", (hid, school["id"]))
    done = [r["name"] for r in rows if r.get("done")]
    notdone = [r["name"] for r in rows if not r.get("done")]
    txt = (f"📖 <b>{esc(h['title'])}</b>\n{esc(h.get('class_name') or '')} — {esc(h.get('subject_name') or '')}\n"
           f"التفاصيل: {esc((h.get('body') or '-')[:300])}\nالموعد: {h.get('due_date') or '-'}\n\n"
           f"سلّموا ({len(done)}/{len(rows)}): {esc('، '.join(done) or '-')}\n"
           f"لم يسلّموا ({len(notdone)}): {esc('، '.join(notdone) or '-')}")
    rows_kb = [[btn("🗑 حذف الواجب", f"mo:hwdel:{hid}")], [back(f"hw:cls:{h['class_id']}")]]
    await edit_or_send(chat_id, msg_id, txt, kb(rows_kb))


# ============================================================ certificates verify

async def cert_verify_start(chat_id, msg_id, tg_id):
    set_state(tg_id, "cert_verify", "q", {})
    await edit_or_send(chat_id, msg_id, "🔎 <b>التحقق من شهادة</b>\nأرسل الرقم التسلسلي (مثل 2026-0001) أو رمز التحقق:", kb([[back("cert:list")]]))


async def _cert_verify(chat_id, tg_id, school, text):
    clear_state(tg_id)
    t = text.strip()
    c = db.q1("SELECT c.*, pe.name student FROM certificates c LEFT JOIN people pe ON pe.id=c.student_id "
              "WHERE c.school_id=%s AND (upper(c.serial)=upper(%s) OR lower(c.token)=lower(%s)) LIMIT 1", (school["id"], t, t))
    if not c:
        await send(chat_id, "❌ لا توجد شهادة بهذا الرقم في مدرستك.", kb([[btn("🔎 تحقق آخر", "mo:certverify")], back("cert:list")]))
        return
    link = f"{cfg.APP_BASE}/verify/{c['token']}"
    txt = (f"🎓 <b>{esc(c['title'])}</b>\nالطالب: {esc(c.get('student') or '')}\nالتسلسل: {c['serial']}\n"
           f"أُصدرت: {c['issued_at'].date()}\nالحالة: {'⚠️ ملغاة (غير صالحة)' if c.get('revoked') else '✅ صالحة'}\n{link}")
    await send(chat_id, txt, kb([[btn("📄 PDF", f"cert:pdf:{c['id']}")], [btn("🔎 تحقق آخر", "mo:certverify")], [back("cert:list")]]))


# ============================================================ student message to school

async def student_msg_start(chat_id, msg_id, tg_id):
    set_state(tg_id, "stu_msg", "body", {})
    await edit_or_send(chat_id, msg_id, "✉️ <b>رسالة للمدرسة</b>\nاكتب رسالتك للمعلم أو الإدارة:", kb([[back("menu")]]))


async def _student_msg(chat_id, tg_id, p, school, text):
    clear_state(tg_id)
    m = db.x("INSERT INTO messages(school_id,from_id,student_id,body) VALUES(%s,%s,%s,%s) RETURNING *",
             (school["id"], p["id"], p["id"], text))
    txt = f"✉️ رسالة من الطالب {esc(p['name'])}:\n{esc(text)}"
    if school.get("manager_tg"):
        await logic.notify(school["manager_tg"], txt, kb([[btn("↩️ رد", f"msg:reply:{m['id']}")]]))
    cls = logic.student_class(p["id"])
    if cls and cls.get("teacher_id") and int(cls["teacher_id"]) != int(p["id"]):
        t = logic.get_person(cls["teacher_id"])
        if t and t.get("tg_id"):
            await logic.notify(t["tg_id"], txt)
    await send(chat_id, "✅ أُرسلت رسالتك للمدرسة.", kb([[back("menu")]]))


# ============================================================ supervisor extras

async def show_codes(chat_id, msg_id, p):
    rows = db.q("SELECT * FROM invites WHERE role='sub_code' ORDER BY created_at DESC LIMIT 20")
    lines = ["🎟 <b>أكواد التجديد</b>"]
    for r in rows:
        meta = r.get("meta") or {}
        plan = logic.plan_info(meta.get("plan", "regular")).get("name", meta.get("plan", "regular"))
        used = "مستخدم" if r["uses"] >= r["max_uses"] else "متاح"
        lines.append(f"• <code>{esc(r['code'])}</code> — {plan} {meta.get('days', 30)} يوم — {used} — {str(r['created_at'])[:10]}")
    if not rows:
        lines.append("لا توجد أكواد بعد.")
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb([[btn("➕ توليد كود", "a:gen")], [back("a:menu")]]))


async def _school_find(chat_id, tg_id, text):
    clear_state(tg_id)
    rows = db.q("SELECT * FROM schools WHERE name ILIKE %s ORDER BY id DESC LIMIT 15", ("%" + text.strip() + "%",))
    if not rows:
        await send(chat_id, "لا توجد مدرسة بهذا الاسم. جرّب جزءاً آخر من الاسم.", kb([[btn("🔎 بحث آخر", "a:find"), back("a:menu")]]))
        return
    lines = ["🔎 نتائج البحث:"]
    btns = []
    for s in rows:
        lines.append(f"• {esc(s['name'])} — {logic.status_text(s)}")
        btns.append([btn(f"{s['name'][:30]} ({s['code']})", f"a:sch:{s['id']}")])
    btns.append([btn("🔎 بحث آخر", "a:find"), back("a:menu")])
    await send(chat_id, "\n".join(lines), kb(btns))


async def _set_plan(chat_id, msg_id, p, sid, plan):
    if plan not in ("regular", "premium"):
        return
    s = logic.get_school(sid)
    if not s:
        return
    sc = logic.extend_subscription(sid, plan, 30)
    if s.get("manager_tg"):
        await logic.notify(s["manager_tg"], f"✅ تم تفعيل باقة {logic.plan_info(plan)['name']} لمدرستك <b>{esc(sc['name'])}</b> لمدة 30 يوماً. تنتهي {sc['plan_expires_at'].date()}")
    await edit_or_send(chat_id, msg_id, f"✅ صارت باقة <b>{esc(sc['name'])}</b>: {logic.plan_info(plan)['name']} حتى {sc['plan_expires_at'].date()}.",
                       kb([[btn("↩️ المدرسة", f"a:sch:{sid}")], back("a:menu")]))


# ============================================================ callback router

async def handle_callback(cb, data, p, school):
    chat_id = cb["message"]["chat"]["id"]
    msg_id = cb["message"].get("message_id")
    tg_id = cb["from"]["id"]

    # ---------- supervisor: try the bot as a school manager
    if data == "a:try":
        sup = db.q1("SELECT * FROM people WHERE role='supervisor' AND tg_id=%s AND active", (tg_id,))
        if not sup:
            return False
        meta = sup.get("meta") or {}
        sid = meta.get("acting_school")
        sch = logic.get_school(sid) if sid else None
        if not sch:
            sch, _mgr = logic.register_school(tg_id, "مدرسة تجريبية", "متكامل", "صنعاء", "")
        meta["acting_school"] = sch["id"]
        db.x("UPDATE people SET meta=%s::jsonb WHERE id=%s", (json.dumps(meta, ensure_ascii=False), sup["id"]))
        mgr = db.q1("SELECT * FROM people WHERE school_id=%s AND role='manager' AND active ORDER BY id LIMIT 1", (sch["id"],))
        if not mgr:
            return True
        import bot as botmod
        await botmod.show_menu(chat_id, mgr, logic.refreshed_school(logic.get_school(sch["id"])), edit_msg=msg_id)
        return True
    if data == "a:menu" and p["role"] != "supervisor":
        sup = db.q1("SELECT * FROM people WHERE role='supervisor' AND tg_id=%s AND active", (tg_id,))
        if not sup:
            return False
        meta = sup.get("meta") or {}
        meta.pop("acting_school", None)
        db.x("UPDATE people SET meta=%s::jsonb WHERE id=%s", (json.dumps(meta, ensure_ascii=False), sup["id"]))
        import bot as botmod
        await botmod.show_menu(chat_id, sup, None, edit_msg=msg_id)
        return True

    # ---------- supervisor extras
    if data == "a:codes":
        if p["role"] != "supervisor":
            return True
        await show_codes(chat_id, msg_id, p)
        return True
    if data == "a:find":
        if p["role"] != "supervisor":
            return True
        set_state(tg_id, "a_find", "q", {})
        await edit_or_send(chat_id, msg_id, "🔎 اكتب اسم المدرسة (أو جزءاً منه):", kb([[back("a:menu")]]))
        return True
    if data.startswith("a:xplan:"):
        if p["role"] != "supervisor":
            return True
        parts = data.split(":")
        plan, sid = parts[2], int(parts[3])
        await _set_plan(chat_id, msg_id, p, sid, plan)
        return True

    # ---------- student message
    if data == "s:msg":
        if p["role"] != "student" or not school:
            return True
        await student_msg_start(chat_id, msg_id, tg_id)
        return True

    if data == "m:anns" and school:
        if not is_manager(p):
            await send(chat_id, "هذه الخدمة لمدير المدرسة.")
            return True
        await show_announcements(chat_id, msg_id, p, school)
        return True

    if not data.startswith("mo:"):
        return False
    if p["role"] == "supervisor" or not school:
        await send(chat_id, "اختر مدرسة أولاً.")
        return True
    parts = data.split(":")
    act = parts[1]

    # staff allowed for homework detail + media delete; manager for the rest
    if act == "hw":
        if not (is_manager(p) or p["role"] in ("teacher", "classsup")):
            return True
        await show_homework_detail(chat_id, msg_id, p, school, int(parts[2]))
        return True
    if act == "hwdel":
        if not (is_manager(p) or p["role"] in ("teacher", "classsup")):
            return True
        hid = int(parts[2])
        await edit_or_send(chat_id, msg_id, "تأكيد حذف الواجب؟", kb([[btn("🗑 نعم احذف", f"mo:hwdel2:{hid}"), back(f"mo:hw:{hid}")]]))
        return True
    if act == "hwdel2":
        if not (is_manager(p) or p["role"] in ("teacher", "classsup")):
            return True
        h = db.q1("SELECT * FROM homework WHERE id=%s AND school_id=%s", (int(parts[2]), school["id"]))
        if h:
            db.x("DELETE FROM homework WHERE id=%s AND school_id=%s", (h["id"], school["id"]))
            await edit_or_send(chat_id, msg_id, "🗑 حُذف الواجب.", kb([[btn("📖 الواجبات", f"hw:cls:{h['class_id']}")], [back("menu")]]))
        return True
    if act == "mdel":
        if not (is_manager(p) or p["role"] in ("teacher", "classsup")):
            return True
        mid = int(parts[2])
        await edit_or_send(chat_id, msg_id, "تأكيد حذف المنشور؟", kb([[btn("🗑 نعم احذف", f"mo:mdel2:{mid}"), back("media:list")]]))
        return True
    if act == "mdel2":
        if not (is_manager(p) or p["role"] in ("teacher", "classsup")):
            return True
        db.x("DELETE FROM media_posts WHERE id=%s AND school_id=%s", (int(parts[2]), school["id"]))
        await edit_or_send(chat_id, msg_id, "🗑 حُذف المنشور.", kb([[btn("📰 المركز الإعلامي", "media:list")], [back("menu")]]))
        return True

    if not (is_manager(p) or p["role"] == "deputy"):
        await send(chat_id, "هذه الخدمة لمدير المدرسة.")
        return True

    if act == "overview":
        await show_overview(chat_id, msg_id, p, school)
    elif act == "import":
        await import_start(chat_id, msg_id, p, school, tg_id)
    elif act == "find":
        set_state(tg_id, "m_find", "q", {})
        await edit_or_send(chat_id, msg_id, "🔎 اكتب اسم الطالب أو المعلم أو الكود:", kb([[back("menu")]]))
    elif act == "stu":
        await show_student_card(chat_id, msg_id, p, school, int(parts[2]))
    elif act == "stupdf":
        sid = int(parts[2])
        s = db.q1("SELECT * FROM people WHERE id=%s AND school_id=%s", (sid, school["id"]))
        if s:
            await send_student_pdf(chat_id, sid, school)
    elif act == "stcls":
        sid = int(parts[2])
        cls = logic.school_classes(school["id"])
        rows = [[btn(c["name"], f"mo:stcls2:{sid}:{c['id']}")] for c in cls]
        rows.append([btn("بدون صف", f"mo:stcls2:{sid}:0")])
        rows.append([back(f"mo:stu:{sid}")])
        await edit_or_send(chat_id, msg_id, "اختر الصف الجديد:", kb(rows))
    elif act == "stcls2":
        sid, cid = int(parts[2]), int(parts[3])
        if cid:
            c = db.q1("SELECT id FROM classes WHERE id=%s AND school_id=%s", (cid, school["id"]))
            if not c:
                cid = 0
        logic.set_student_class(sid, cid or None)
        await show_student_card(chat_id, msg_id, p, school, sid)
    elif act == "stdel":
        sid = int(parts[2])
        await edit_or_send(chat_id, msg_id, "تأكيد حذف الطالب؟ لن يظهر بعدها في القوائم.", kb([[btn("🗑 نعم احذف", f"mo:stdel2:{sid}"), back(f"mo:stu:{sid}")]]))
    elif act == "stdel2":
        sid = int(parts[2])
        db.x("UPDATE people SET active=false WHERE id=%s AND school_id=%s AND role='student'", (sid, school["id"]))
        await edit_or_send(chat_id, msg_id, "🗑 حُذف الطالب.", kb([[btn("👨‍🎓 الطلاب", "m:students"), back("menu")]]))
    elif act == "tea":
        await show_teacher_card(chat_id, msg_id, p, school, int(parts[2]))
    elif act == "tdel":
        tid = int(parts[2])
        await edit_or_send(chat_id, msg_id, "تأكيد حذف المعلم؟", kb([[btn("🗑 نعم احذف", f"mo:tdel2:{tid}"), back(f"mo:tea:{tid}")]]))
    elif act == "tdel2":
        tid = int(parts[2])
        db.x("UPDATE people SET active=false WHERE id=%s AND school_id=%s AND role IN ('teacher','deputy','classsup')", (tid, school["id"]))
        await edit_or_send(chat_id, msg_id, "🗑 حُذف المعلم.", kb([[btn("👩‍🏫 المعلمون", "m:teachers"), back("menu")]]))
    elif act == "classes":
        await show_manage_classes(chat_id, msg_id, p, school)
    elif act == "cls":
        await show_class_card(chat_id, msg_id, p, school, int(parts[2]))
    elif act == "clsren":
        cid = int(parts[2])
        set_state(tg_id, "cls_ren", "name", {"class_id": cid})
        await edit_or_send(chat_id, msg_id, "اكتب الاسم الجديد للصف:", kb([[back(f"mo:cls:{cid}")]]))
    elif act == "clstea":
        cid = int(parts[2])
        tea = db.q("SELECT * FROM people WHERE school_id=%s AND role IN ('teacher','deputy','classsup') AND active ORDER BY name LIMIT 30", (school["id"],))
        rows = [[btn(t["name"], f"mo:clstea2:{cid}:{t['id']}")] for t in tea]
        rows.append([btn("بدون معلم", f"mo:clstea2:{cid}:0")])
        rows.append([back(f"mo:cls:{cid}")])
        await edit_or_send(chat_id, msg_id, "اختر المعلم المسند للصف:", kb(rows))
    elif act == "clstea2":
        cid, tid = int(parts[2]), int(parts[3])
        if tid:
            t = db.q1("SELECT id FROM people WHERE id=%s AND school_id=%s AND active", (tid, school["id"]))
            if not t:
                tid = 0
        db.x("UPDATE classes SET teacher_id=%s WHERE id=%s AND school_id=%s", (tid or None, cid, school["id"]))
        await show_class_card(chat_id, msg_id, p, school, cid)
    elif act == "clsdel":
        cid = int(parts[2])
        await edit_or_send(chat_id, msg_id, "تأكيد حذف الصف؟", kb([[btn("🗑 نعم احذف", f"mo:clsdel2:{cid}"), back(f"mo:cls:{cid}")]]))
    elif act == "clsdel2":
        cid = int(parts[2])
        db.x("DELETE FROM classes WHERE id=%s AND school_id=%s", (cid, school["id"]))
        await show_manage_classes(chat_id, msg_id, p, school)
    elif act == "subjects":
        await show_manage_subjects(chat_id, msg_id, p, school)
    elif act == "subdel":
        sid = int(parts[2])
        s = db.q1("SELECT * FROM subjects WHERE id=%s AND school_id=%s", (sid, school["id"]))
        if s:
            await edit_or_send(chat_id, msg_id, f"تأكيد حذف المادة <b>{esc(s['name'])}</b>؟", kb([[btn("🗑 نعم احذف", f"mo:subdel2:{sid}"), back("mo:subjects")]]))
    elif act == "subdel2":
        db.x("DELETE FROM subjects WHERE id=%s AND school_id=%s", (int(parts[2]), school["id"]))
        await show_manage_subjects(chat_id, msg_id, p, school)
    elif act == "fees":
        await show_fees_list(chat_id, msg_id, p, school)
    elif act == "feedel":
        fid = int(parts[2])
        await edit_or_send(chat_id, msg_id, "تأكيد حذف الرسم؟", kb([[btn("🗑 نعم احذف", f"mo:feedel2:{fid}"), back("mo:fees")]]))
    elif act == "feedel2":
        db.x("DELETE FROM fees WHERE id=%s AND school_id=%s", (int(parts[2]), school["id"]))
        await show_fees_list(chat_id, msg_id, p, school)
    elif act == "pays":
        await show_payments_list(chat_id, msg_id, p, school)
    elif act == "anns":
        await show_announcements(chat_id, msg_id, p, school)
    elif act == "ttadd":
        await tt_add_days(chat_id, msg_id, p, school, int(parts[2]))
    elif act == "ttday":
        await tt_add_periods(chat_id, msg_id, int(parts[2]), int(parts[3]))
    elif act == "ttper":
        await tt_add_subjects(chat_id, msg_id, school, int(parts[2]), int(parts[3]), int(parts[4]))
    elif act == "ttsub":
        await tt_add_teachers(chat_id, msg_id, school, int(parts[2]), int(parts[3]), int(parts[4]), int(parts[5]))
    elif act == "tttea":
        await tt_save_slot(chat_id, msg_id, p, school, int(parts[2]), int(parts[3]), int(parts[4]), int(parts[5]), int(parts[6]))
    elif act == "ttdel":
        await tt_del_list(chat_id, msg_id, school, int(parts[2]))
    elif act == "ttdel2":
        tid, cid = int(parts[2]), int(parts[3])
        db.x("DELETE FROM timetable WHERE id=%s AND school_id=%s", (tid, school["id"]))
        await _timetable_view(chat_id, msg_id, p, school, cid)
    elif act == "certverify":
        await cert_verify_start(chat_id, msg_id, tg_id)
    elif act == "gstat":
        st, gid = parts[2], int(parts[3])
        if st not in ("draft", "approved"):
            return True
        db.x("UPDATE games SET status=%s, approved_by=%s WHERE id=%s AND school_id=%s", (st, p["id"], gid, school["id"]))
        lbl = "نُشرت اللعبة للطلاب" if st == "approved" else "أُوقفت اللعبة (مسودة)"
        await edit_or_send(chat_id, msg_id, f"✅ {lbl}.", kb([[btn("🎮 عرض اللعبة", f"gm:view:{gid}")], [back("gm:list")]]))
    else:
        return False
    return True


# ============================================================ text flows

async def handle_flow_text(chat_id, tg_id, p, school, st, text):
    flow = st.get("flow")
    d = st.get("data") or {}
    text = (text or "").strip()
    if flow == "imp_students":
        if not school or not is_manager(p):
            clear_state(tg_id)
            return True
        await _do_import(chat_id, tg_id, p, school, text)
        return True
    if flow == "m_find":
        clear_state(tg_id)
        if not school or not is_manager(p):
            return True
        await _find_results(chat_id, tg_id, p, school, text)
        return True
    if flow == "cls_ren":
        clear_state(tg_id)
        if not school or not is_manager(p):
            return True
        cid = int(d.get("class_id") or 0)
        if text:
            db.x("UPDATE classes SET name=%s WHERE id=%s AND school_id=%s", (text, cid, school["id"]))
        await show_class_card(chat_id, None, p, school, cid)
        return True
    if flow == "cert_verify":
        if not school:
            clear_state(tg_id)
            return True
        await _cert_verify(chat_id, tg_id, school, text)
        return True
    if flow == "stu_msg":
        if not school or p["role"] != "student":
            clear_state(tg_id)
            return True
        await _student_msg(chat_id, tg_id, p, school, text)
        return True
    if flow == "a_find":
        if p["role"] != "supervisor":
            clear_state(tg_id)
            return True
        await _school_find(chat_id, tg_id, text)
        return True
    return False
