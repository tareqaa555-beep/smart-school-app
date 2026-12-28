import json
import logging
from datetime import date, timedelta

import config as cfg
import db
import logic
import reports
import tg
from botui import (btn, kb, back, get_state, set_state, update_state, clear_state, get_sess, set_sess, del_sess,
                   ctx_of, main_menu, show_menu, active_child, role_label, is_manager)

log = logging.getLogger("smart.bot")
BOT_USERNAME = "Almadrasahsmart_bot"
ATT_ICON = {"present": "✅", "absent": "❌", "late": "⏰", "excused": "📝"}
ATT_ORDER = ["present", "absent", "late", "excused"]


def esc(s):
    return tg.esc(s)


def person_for(tg_id):
    p = logic.person_by_tg(tg_id)
    if p:
        return p
    if cfg.ADMIN_TG and int(tg_id) == int(cfg.ADMIN_TG):
        return logic.ensure_supervisor()
    return None


async def send(chat_id, text, markup=None):
    return await tg.send_message(chat_id, text, markup)


async def edit_or_send(chat_id, msg_id, text, markup=None):
    if msg_id:
        r = await tg.edit_message(chat_id, msg_id, text, markup)
        if (r or {}).get("ok"):
            return r
    return await tg.send_message(chat_id, text, markup)


# ---------------- update entry ----------------

async def handle_update(upd):
    try:
        if "message" in upd:
            await handle_message(upd["message"])
        elif "callback_query" in upd:
            await handle_callback(upd["callback_query"])
        elif "pre_checkout_query" in upd:
            await handle_pre_checkout(upd["pre_checkout_query"])
    except Exception:
        log.exception("update failed")


def _extract(msg):
    chat_id = msg["chat"]["id"]
    tg_id = msg["from"]["id"]
    text = msg.get("text")
    return chat_id, tg_id, text


async def handle_message(msg):
    chat_id, tg_id, text = _extract(msg)
    if msg.get("successful_payment"):
        await handle_success_payment(msg)
        return
    if text and text.startswith("/start"):
        parts = text.split(maxsplit=1)
        payload = parts[1].strip() if len(parts) > 1 else ""
        await on_start(chat_id, tg_id, payload)
        return
    if text and text.startswith("/help"):
        await send(chat_id, "استخدم أزرار القائمة للوصول لكل الخدمات. /start يعيدك للقائمة الرئيسية.")
        return
    if text and text.startswith("/dash"):
        p = person_for(tg_id)
        if not p:
            await send(chat_id, "اكتب /start للبدء.")
            return
        p, school = ctx_of(p)
        await send(chat_id, "📈 <b>لوحة التحكم</b>\nاضغط الزر لفتح لوحة الويب مباشرة برمز دخولك.", kb([[btn("📈 فتح لوحة الويب", url=logic.dash_url(p["token"]))], [back("menu")]]))
        return
    if text and text.startswith("/id"):
        await send(chat_id, f"معرّف حسابك في تلغرام: <code>{tg_id}</code>")
        return
    p = person_for(tg_id)
    if not p:
        await send(chat_id, "اكتب /start للبدء.")
        return
    p, school = ctx_of(p)
    st = get_state(tg_id)
    if st and st.get("flow"):
        handled = await handle_flow_text(chat_id, tg_id, p, school, st, text or "")
        if handled:
            return
    # free text without state
    if text and not text.startswith("/"):
        await send(chat_id, "اختر من الأزرار في القائمة 👇", main_menu(p, school)[1])


async def on_start(chat_id, tg_id, payload=""):
    p = person_for(tg_id)
    if payload:
        if payload.startswith("t_"):
            await bind_code(chat_id, tg_id, payload[2:])
            return
        if payload.startswith("s_"):
            await bind_code(chat_id, tg_id, payload[2:])
            return
    if p:
        p, school = ctx_of(p)
        clear_state(tg_id)
        await show_menu(chat_id, p, school)
        return
    text = ("🏫 <b>المدرسة الذكية</b> — من Creative Media\n\n"
            "منصة متكاملة لإدارة المدارس عبر تلغرام ولوحة ويب:\n"
            "الحضور والغياب • الدرجات والامتحانات • الواجبات • الرسوم والأقساط • الجدول الذكي • الألعاب التعليمية • "
            "تحضير الدروس • الشهادات بـ QR • المركز الإعلامي • الموارد البشرية • الرسائل والإشعارات • المساعد الذكي.\n\n"
            "المدرسة تجرّب <b>14 يوماً مجاناً</b> ثم اشتراك شهري: العادية 5000 ريال (حتى 200 طالب)، البريميوم 10000 ريال (بلا حد).\n\n"
            "اختر:")
    markup = kb([
        [btn("🏫 تسجيل مدرسة جديدة", "reg:school")],
        [btn("🔑 لدي كود معلم / طالب", "reg:code")],
        [btn("👨‍👩‍👧 ربط ولي أمر", "reg:parent")],
    ])
    if cfg.ADMIN_TG and int(tg_id) == int(cfg.ADMIN_TG):
        markup["inline_keyboard"].append([btn("🛡 لوحة المشرف", "a:menu")])
    await send(chat_id, text, markup)


async def bind_code(chat_id, tg_id, code):
    code = (code or "").strip().upper()
    if code.startswith("CODE:"):
        code = code[5:]
    row = db.q1("SELECT * FROM people WHERE upper(code)=%s AND active", (code,))
    if not row:
        await send(chat_id, "❌ الكود غير صحيح. تأكد من الكود أو اطلبه من إدارة المدرسة.")
        return False
    if row["role"] not in ("student", "teacher", "deputy", "classsup"):
        await send(chat_id, "هذا الكود غير مخصص للربط من هنا.")
        return False
    if row.get("tg_id") and int(row["tg_id"]) != int(tg_id):
        other = db.q1("SELECT id FROM people WHERE tg_id=%s AND id<>%s", (tg_id, row["id"]))
        if not other:
            await send(chat_id, "هذا الكود مرتبط بحساب آخر بالفعل.")
            return False
    db.x("UPDATE people SET tg_id=%s WHERE id=%s", (tg_id, row["id"]))
    # if person already had another row with same tg? leave
    p, school = ctx_of(logic.get_person(row["id"]))
    clear_state(tg_id)
    if row["role"] == "student":
        await notify_role_change(row, "ربط حسابه")
    await send(chat_id, f"✅ تم الربط بنجاح. أهلاً {esc(row['name'])}!")
    await show_menu(chat_id, p, school)
    return True


def notify_role_change(row, what):
    log.info("bind %s %s", row["id"], what)


# ---------------- callbacks ----------------

async def handle_callback(cb):
    cb_id = cb["id"]
    chat_id = cb["message"]["chat"]["id"]
    msg_id = cb["message"].get("message_id")
    tg_id = cb["from"]["id"]
    data = cb.get("data") or ""
    await tg.answer_cb(cb_id)
    p = person_for(tg_id)
    if not p:
        r = await on_start(chat_id, tg_id, "")
        return
    p, school = ctx_of(p)
    if data == "menu":
        clear_state(tg_id)
        await show_menu(chat_id, p, school, edit_msg=msg_id)
        return
    if data == "noop":
        return
    # registration & welcome
    if data == "reg:school":
        if p and p["role"] != "supervisor":
            await show_menu(chat_id, p, school, edit_msg=msg_id)
            return
        set_state(tg_id, "reg_school", "name", {})
        await edit_or_send(chat_id, msg_id, "🏫 <b>تسجيل مدرسة جديدة</b>\nما اسم المدرسة؟", kb([[back("reg:cancel")]]))
        return
    if data == "reg:cancel":
        clear_state(tg_id)
        await on_start(chat_id, tg_id, "")
        return
    if data == "reg:code":
        if p and p["role"] != "supervisor":
            await send(chat_id, "أنت مرتبط بالفعل. أرسل /start للقائمة.")
            return
        set_state(tg_id, "reg_code", "code", {})
        await edit_or_send(chat_id, msg_id, "🔑 أرسل كود المعلم أو الطالب (مثل T-XXXXX أو S-XXXXX).", kb([[back("menu")]]))
        return
    if data == "reg:parent":
        if p and p["role"] not in ("supervisor", "parent"):
            await send(chat_id, "حسابك مرتبط بالفعل.")
            return
        set_state(tg_id, "reg_parent", "code", {})
        await edit_or_send(chat_id, msg_id, "👨‍👩‍👧 أرسل <b>كود الطالب</b> (من ملف ابنك في المدرسة، يبدأ بـ S-).", kb([[back("menu")]]))
        return
    if data.startswith("code:"):
        await bind_code(chat_id, tg_id, data[5:])
        return

    # paid confirmation buttons (supervisor) — checked before the supervisor guard below
    if data.startswith("pay:ok:") or data.startswith("pay:no:"):
        orig = person_for(tg_id)
        if not orig or orig["role"] != "supervisor":
            return
        pid = int(data.split(":")[2])
        if data.startswith("pay:ok"):
            pay = await logic.confirm_payment(pid, tg_id)
            if not pay:
                await edit_or_send(chat_id, msg_id, f"⚠️ الدفعة #{pid} ليست معلقة (ربما تأكدت أو رُفضت سابقاً).",
                                   kb([[btn("💳 المدفوعات", "a:payments"), back("a:menu")]]))
                return
            sc = logic.get_school(pay["school_id"])
            extra = ""
            if sc:
                extra = f"\nالمدرسة: <b>{esc(sc['name'])}</b> — الباقة: {logic.plan_info(sc.get('plan'))['name']}"
                if sc.get("plan_expires_at"):
                    extra += f" حتى {sc['plan_expires_at'].date()}"
            await edit_or_send(chat_id, msg_id, f"✅ تم تأكيد الدفع رقم {pid} وتفعيل الاشتراك.{extra}",
                               kb([[btn("💳 المدفوعات", "a:payments"), back("a:menu")]]))
        else:
            await logic.reject_payment(pid, tg_id)
            await edit_or_send(chat_id, msg_id, f"❌ تم رفض الدفع رقم {pid}.",
                               kb([[btn("💳 المدفوعات", "a:payments"), back("a:menu")]]))
        return

    # extended services: overview, imports, search & management, timetable edit, announcements log...
    import bot_more
    if await bot_more.handle_callback(cb, data, p, school):
        return

    # supervisor callbacks go to extra or built-ins
    if data.startswith("a:"):
        import bot_extra
        if await bot_extra.handle_callback(cb, data, p, school):
            return
        return

    if p["role"] == "supervisor" or not school:
        await send(chat_id, "استخدم /start.")
        return

    # student class pick in add_student flow
    if data.startswith("st_cls:"):
        cid = int(data.split(":")[1])
        st = get_state(tg_id)
        if st and st.get("flow") == "add_student":
            d = st["data"]
            d["class_id"] = cid or None
            update_state(tg_id, "phone", d)
            await edit_or_send(chat_id, msg_id, "📱 رقم جوال ولي الأمر؟ (أو - للتخطي)", kb([[back("menu")]]))
        return

    # manager-only guard for m:
    if data.startswith("m:") and not is_manager(p):
        await send(chat_id, "هذه الخدمة لمدير المدرسة.")
        return

    handler = None
    for prefix in ("m:", "att:", "g:", "hw:", "ann:", "fee:", "sub:", "t:", "s:", "p:", "rep:", "msg:", "menu:",
                   "gm:", "les:", "cert:", "media:", "hr:", "ai:"):
        if data.startswith(prefix):
            handler = prefix
            break
    if handler == "m:":
        await cb_manager(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "att:":
        await cb_attendance(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "g:":
        await cb_grades(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "hw:":
        await cb_homework(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "ann:":
        await cb_ann(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "fee:":
        await cb_fees(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "sub:":
        await cb_sub(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "t:":
        await cb_teacher(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "s:":
        await cb_student(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "p:":
        await cb_parent(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "rep:":
        await cb_report(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "msg:":
        await cb_msg(cb, data, p, school, chat_id, msg_id, tg_id)
        return
    if handler == "menu:":
        await show_menu(chat_id, p, school, edit_msg=msg_id)
        return
    if handler in ("gm:", "les:", "cert:", "media:", "hr:", "ai:"):
        import bot_extra
        if not await bot_extra.handle_callback(cb, data, p, school):
            await send(chat_id, "خيار غير معروف.")
        return


# ---------------- manager menu items ----------------

async def cb_manager(cb, data, p, school, chat_id, msg_id, tg_id):
    if data == "m:students":
        rows = db.q("SELECT p.*, c.name class_name FROM people p LEFT JOIN class_students cs ON cs.student_id=p.id "
                    "LEFT JOIN classes c ON c.id=cs.class_id WHERE p.school_id=%s AND p.role='student' AND p.active ORDER BY p.id DESC LIMIT 30",
                    (school["id"],))
        lines = [f"👨‍🎓 <b>الطلاب</b> ({logic.count_students(school['id'])}/{logic.max_students(school) or '∞'})"]
        for s in rows:
            lines.append(f"• {esc(s['name'])} — {esc(s.get('class_name') or 'بدون صف')} — <code>{esc(s['code'])}</code>")
        if len(lines) == 1:
            lines.append("لا يوجد طلاب بعد.")
        await edit_or_send(chat_id, msg_id, "\n".join(lines),
                           kb([[btn("➕ إضافة طالب", "m:addstudent"), btn("📥 استيراد أسماء", "mo:import")],
                               [btn("🔎 بحث وإدارة", "mo:find"), btn("📊 استيراد Excel", url=logic.dash_url(p["token"]))], [back("menu")]]))
    elif data == "m:addstudent":
        if not logic.can_write(school):
            await send(chat_id, "⛔ الاشتراك منتهي. جدّد من «الاشتراك» لإضافة طلاب.")
            return
        if logic.quota_left(school) <= 0:
            await send(chat_id, f"وصلت حد باقتك ({logic.max_students(school)} طالب). رقّي إلى البريميوم أو تواصل معنا.",
                       kb([[btn("💳 الاشتراك", "sub:view"), back("menu")]]))
            return
        set_state(tg_id, "add_student", "name", {})
        await edit_or_send(chat_id, msg_id, "👤 اسم الطالب الكامل؟", kb([[back("m:students")]]))
    elif data == "m:teachers":
        rows = db.q("SELECT * FROM people WHERE school_id=%s AND role IN ('teacher','deputy','classsup') AND active ORDER BY id", (school["id"],))
        lines = ["👩‍🏫 <b>المعلمون والفريق</b>"]
        for t in rows:
            lines.append(f"• {esc(t['name'])} — {role_label(t['role'])} — <code>{esc(t['code'])}</code>")
        await edit_or_send(chat_id, msg_id, "\n".join(lines),
                           kb([[btn("➕ إضافة معلم", "m:addteacher")], [back("menu")]]))
    elif data == "m:addteacher":
        set_state(tg_id, "add_teacher", "name", {})
        await edit_or_send(chat_id, msg_id, "👩‍🏫 اسم المعلم؟", kb([[back("m:teachers")]]))
    elif data == "m:classes":
        cls = logic.school_classes(school["id"])
        lines = ["🏫 <b>الصفوف</b>"] + [f"• {esc(c['name'])} — {c['students']} طالب" for c in cls] or []
        if not cls:
            lines.append("لا توجد صفوف بعد.")
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb([[btn("➕ إضافة صف", "m:addclass"), btn("⚙️ إدارة الصفوف", "mo:classes")], [back("menu")]]))
    elif data == "m:addclass":
        set_state(tg_id, "add_class", "name", {})
        await edit_or_send(chat_id, msg_id, "🏫 اسم الصف (مثل: الرابع أ)؟", kb([[back("m:classes")]]))
    elif data == "m:subjects":
        subs = logic.school_subjects(school["id"])
        lines = ["📚 <b>المواد</b>"] + [f"• {esc(s['name'])}" for s in subs]
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb([[btn("➕ إضافة مادة", "m:addsubject"), btn("⚙️ إدارة المواد", "mo:subjects")], [back("menu")]]))
    elif data == "m:addsubject":
        set_state(tg_id, "add_subject", "name", {})
        await edit_or_send(chat_id, msg_id, "📚 اسم المادة؟", kb([[back("m:subjects")]]))
    elif data == "m:ann":
        set_state(tg_id, "ann", "title", {"audience": "all"})
        await edit_or_send(chat_id, msg_id, "📢 <b>إعلان جديد</b>\nالعنوان؟ (أرسل - بدون عنوان)", kb([[back("menu")]]))
    elif data == "m:tt":
        await show_timetable_pick(chat_id, msg_id, p, school)
    elif data == "m:fees":
        await show_fees(chat_id, msg_id, p, school)
    elif data == "m:reports":
        await edit_or_send(chat_id, msg_id, "📊 <b>التقارير</b>\nاختر نوع التقرير:",
                           kb([[btn("📊 Excel لكل المدرسة", "rep:school")],
                               [btn("📊 Excel لصف", "rep:class"), btn("📄 كشف طالب PDF", "rep:student")],
                               [back("menu")]]))
    elif data == "m:msgs":
        rows = db.q("SELECT m.*, p.name sender FROM messages m LEFT JOIN people p ON p.id=m.from_id "
                    "WHERE m.school_id=%s AND m.to_id IS NULL ORDER BY m.id DESC LIMIT 8", (school["id"],))
        if not rows:
            await edit_or_send(chat_id, msg_id, "✉️ لا توجد رسائل من أولياء الأمور بعد.", kb([[back("menu")]]))
            return
        lines = ["✉️ <b>رسائل أولياء الأمور</b>"]
        buttons = []
        for r in rows[:6]:
            lines.append(f"#{r['id']} — {esc(r.get('sender') or '')}: {esc(r['body'][:120])}")
            buttons.append([btn(f"↩️ رد على #{r['id']}", f"msg:reply:{r['id']}")])
        buttons.append([back("menu")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(buttons))
    elif data == "m:team":
        await show_team(chat_id, msg_id, p, school)
    else:
        import bot_extra
        if not await bot_extra.handle_callback(cb, data, p, school):
            await send(chat_id, "خيار غير معروف.")


async def show_team(chat_id, msg_id, p, school):
    rows = db.q("SELECT * FROM people WHERE school_id=%s AND role IN ('manager','deputy','classsup') AND active ORDER BY id", (school["id"],))
    lines = ["👤 <b>الفريق والصلاحيات</b>"]
    for r in rows:
        lines.append(f"• {esc(r['name'])} — {role_label(r['role'])} — <code>{esc(r.get('code') or '')}</code>")
    lines.append("\nأضف وكيل مدرسة أو مشرف فصل عبر كود ربط خاص، ويرسل المدير للمستخدم الكود ليعمل /start ويدخله.")
    rows_kb = [[btn("➕ إضافة وكيل مدرسة", "m:staff:deputy"), btn("➕ إضافة مشرف فصل", "m:staff:classsup")], [back("menu")]]
    # handled via m:staff: prefix in cb_manager? add route
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(rows_kb))


async def show_timetable_pick(chat_id, msg_id, p, school):
    cls = logic.school_classes(school["id"]) if is_manager(p) else logic.teacher_classes(school["id"], p["id"])
    if not cls:
        await edit_or_send(chat_id, msg_id, "لا توجد صفوف بعد. أضف صفاً أولاً.", kb([[back("menu")]]))
        return
    rows = [[btn(c["name"], f"m:ttc:{c['id']}")] for c in cls]
    rows.append([back("menu")])
    await edit_or_send(chat_id, msg_id, "🗓 اختر الصف لعرض/توليد جدوله:", kb(rows))


def timetable_text(school_id, class_id):
    rows = db.q("SELECT t.*, s.name subject_name, p.name teacher_name FROM timetable t "
                "LEFT JOIN subjects s ON s.id=t.subject_id LEFT JOIN people p ON p.id=t.teacher_id "
                "WHERE t.class_id=%s ORDER BY t.day, t.period", (class_id,))
    if not rows:
        return None
    by_day = {}
    for r in rows:
        by_day.setdefault(r["day"], []).append(f"ح{r['period']}: {r['subject_name'] or ''}" + (f" ({r['teacher_name']})" if r['teacher_name'] else ""))
    lines = []
    for d in sorted(by_day):
        lines.append(f"<b>{cfg.DAY_NAMES[d] if 0 <= d < 7 else d}</b>\n" + " • ".join(esc(x) for x in by_day[d]))
    return "\n".join(lines)


def auto_generate_timetable(school):
    """Round-robin distribute school subjects across class periods Sat..Thu avoiding teacher clashes."""
    classes = logic.school_classes(school["id"])
    subs = logic.school_subjects(school["id"])
    periods = int(db.setting("periods", 7) or 7)
    days = [0, 1, 2, 3, 4]
    if not classes or not subs:
        return 0
    occupied = set()  # (teacher_id, day, period)
    inserted = 0
    for c in classes:
        teacher = c.get("teacher_id")
        k = 0
        for d in days:
            for pr in range(1, periods + 1):
                sub = subs[k % len(subs)]
                k += 1
                if teacher and (teacher, d, pr) in occupied:
                    continue
                if teacher:
                    occupied.add((teacher, d, pr))
                db.x("DELETE FROM timetable WHERE class_id=%s AND day=%s AND period=%s", (c["id"], d, pr))
                db.x("INSERT INTO timetable(school_id,class_id,day,period,subject_id,teacher_id) VALUES(%s,%s,%s,%s,%s,%s)",
                     (school["id"], c["id"], d, pr, sub["id"], teacher))
                inserted += 1
    return inserted


async def show_timetable(chat_id, msg_id, person, school, class_id):
    c = db.q1("SELECT * FROM classes WHERE id=%s AND school_id=%s", (class_id, school["id"]))
    if not c:
        return
    txt = timetable_text(school["id"], class_id)
    body = f"🗓 جدول <b>{esc(c['name'])}</b>\n\n" + (txt or "لا يوجد جدول بعد.")
    rows = [[btn("🤖 توليد تلقائي", f"m:ttauto:{class_id}")], [btn("✏️ تعديل من الويب", url=logic.dash_url(person["token"]) + "#timetable")], [back("m:tt")]]
    if txt:
        rows.insert(0, [btn("📊 Excel", f"rep:tt:{class_id}")])
    if is_manager(person):
        rows.insert(0, [btn("➕ إضافة حصة", f"mo:ttadd:{class_id}"), btn("🗑 حذف حصة", f"mo:ttdel:{class_id}")])
    await edit_or_send(chat_id, msg_id, body, kb(rows))


# ---------------- attendance ----------------

async def cb_attendance(cb, data, p, school, chat_id, msg_id, tg_id):
    if data.startswith("att:pick") or data == "m:att":
        if not (is_manager(p) or p["role"] in ("teacher", "classsup")):
            return
        cls = logic.school_classes(school["id"]) if is_manager(p) else logic.teacher_classes(school["id"], p["id"])
        if not cls:
            await edit_or_send(chat_id, msg_id, "لا توجد صفوف مسندة إليك بعد.", kb([[back("menu")]]))
            return
        rows = [[btn(f"{c['name']} ({c.get('students', 0)})", f"att:cls:{c['id']}")] for c in cls]
        rows.append([back("menu")])
        await edit_or_send(chat_id, msg_id, "✅ <b>الحضور والغياب</b>\nاختر الصف:", kb(rows))
    elif data.startswith("att:cls:"):
        cid = int(data.split(":")[2])
        c = db.q1("SELECT * FROM classes WHERE id=%s AND school_id=%s", (cid, school["id"]))
        if not c:
            return
        studs = logic.class_students(cid)
        if not studs:
            await edit_or_send(chat_id, msg_id, "لا يوجد طلاب في هذا الصف. أضف طلاباً أولاً.", kb([[back("att:pick")]]))
            return
        day = logic.today()
        marks = {}
        for s in studs:
            cur = db.q1("SELECT status FROM attendance WHERE student_id=%s AND date=%s", (s["id"], day))
            marks[str(s["id"])] = cur["status"] if cur else "present"
        set_sess(f"att:{tg_id}", {"class_id": cid, "date": str(day), "marks": marks, "by": p["id"]})
        await render_att(chat_id, msg_id, tg_id, school, c)
    elif data.startswith("att:t:"):
        sid = data.split(":")[2]
        sess = get_sess(f"att:{tg_id}")
        if not sess:
            await edit_or_send(chat_id, msg_id, "انتهت الجلسة. ابدأ من جديد.", kb([[btn("✅ الحضور", "att:pick")]]))
            return
        cur = sess["marks"].get(sid, "present")
        nxt = ATT_ORDER[(ATT_ORDER.index(cur) + 1) % len(ATT_ORDER)]
        sess["marks"][sid] = nxt
        set_sess(f"att:{tg_id}", sess)
        c = db.q1("SELECT * FROM classes WHERE id=%s", (sess["class_id"],))
        await render_att(chat_id, msg_id, tg_id, school, c)
    elif data == "att:save":
        sess = get_sess(f"att:{tg_id}")
        if not sess:
            return
        c = db.q1("SELECT * FROM classes WHERE id=%s", (sess["class_id"],))
        res = await logic.save_attendance(school, sess["class_id"], sess["date"], sess["marks"], p["id"])
        del_sess(f"att:{tg_id}")
        if not res.get("ok"):
            await edit_or_send(chat_id, msg_id, "تعذر الحفظ: " + esc(res.get("error", "")))
            return
        sv = res["saved"]
        txt = (f"✅ <b>تم حفظ حضور {esc(c['name'])}</b> — {sess['date']}\n"
               f"حاضر {sv['present']} • غائب {sv['absent']} • متأخر {sv['late']} • بعذر {sv['excused']}\n"
               f"أُشعر أولياء الأمور بالغياب والتأخر: {res['notified']}")
        await edit_or_send(chat_id, msg_id, txt, kb([[btn("✅ تسجيل صف آخر", "att:pick")], [back("menu")]]))


async def render_att(chat_id, msg_id, tg_id, school, c):
    sess = get_sess(f"att:{tg_id}")
    studs = logic.class_students(c["id"])
    marks = sess["marks"]
    lines = [f"✅ <b>حضور {esc(c['name'])}</b> — {sess['date']}",
             "اضغط على اسم الطالب لتبديل الحالة: ✅ حاضر • ❌ غائب • ⏰ متأخر • 📝 بعذر"]
    rows = []
    row = []
    for s in studs:
        st = marks.get(str(s["id"]), "present")
        row.append(btn(f"{ATT_ICON.get(st, '')} {s['name']}", f"att:t:{s['id']}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    counts = {k: sum(1 for v in marks.values() if v == k) for k in ATT_ORDER}
    lines.append(f"\nالملخص: حاضر {counts['present']} • غائب {counts['absent']} • متأخر {counts['late']} • بعذر {counts['excused']}")
    rows.append([btn("💾 حفظ وإرسال الإشعارات", "att:save")])
    rows.append([back("att:pick")])
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(rows))


# ---------------- grades picker + entry ----------------

async def cb_grades(cb, data, p, school, chat_id, msg_id, tg_id):
    if not (is_manager(p) or p["role"] in ("teacher", "classsup")):
        return
    if data in ("g:skip", "g:end"):
        st = get_state(tg_id)
        if not st or st.get("flow") != "grades":
            await edit_or_send(chat_id, msg_id, "انتهت الجلسة.", kb([[btn("📝 الدرجات", "g:pick")]]))
            return
        if data == "g:skip":
            await cb_skip_grade(chat_id, msg_id, tg_id, p, school, st)
        else:
            await finish_grades(chat_id, msg_id, tg_id, p, school)
        return
    if data == "g:pick":
        cls = logic.school_classes(school["id"]) if is_manager(p) else logic.teacher_classes(school["id"], p["id"])
        if not cls:
            await edit_or_send(chat_id, msg_id, "لا توجد صفوف.", kb([[back("menu")]]))
            return
        await edit_or_send(chat_id, msg_id, "📝 <b>الدرجات</b>\nاختر الصف:", kb([[btn(c["name"], f"g:cls:{c['id']}")] for c in cls] + [[back("menu")]]))
    elif data.startswith("g:cls:"):
        cid = int(data.split(":")[2])
        subs = logic.school_subjects(school["id"])
        if not subs:
            await edit_or_send(chat_id, msg_id, "لا توجد مواد. أضف مواد أولاً.", kb([[back("g:pick")]]))
            return
        set_state(tg_id, "grades", "subject", {"class_id": cid})
        rows = [[btn(s["name"], f"g:sub:{s['id']}")] for s in subs]
        rows.append([back("g:pick")])
        await edit_or_send(chat_id, msg_id, "اختر المادة:", kb(rows))
    elif data.startswith("g:sub:"):
        sub_id = int(data.split(":")[2])
        st = get_state(tg_id)
        if not st or st.get("flow") != "grades":
            return
        d = st["data"]
        d["subject_id"] = sub_id
        update_state(tg_id, "exam", d)
        rows = [[btn(t, f"g:exam:{i}")] for i, t in enumerate(cfg.EXAM_TYPES)]
        rows.append([back("g:pick")])
        await edit_or_send(chat_id, msg_id, "اختر نوع التقييم:", kb(rows))
    elif data.startswith("g:exam:"):
        idx = int(data.split(":")[2])
        st = get_state(tg_id)
        if not st or st.get("flow") != "grades":
            return
        d = st["data"]
        d["exam_type"] = cfg.EXAM_TYPES[idx]
        studs = logic.class_students(d["class_id"])
        if not studs:
            await edit_or_send(chat_id, msg_id, "لا يوجد طلاب في الصف.", kb([[back("menu")]]))
            return
        d.update({"students": [s["id"] for s in studs], "names": {str(s["id"]): s["name"] for s in studs}, "idx": 0, "max": 100})
        update_state(tg_id, "score", d)
        await prompt_score(chat_id, None, d)
    elif data.startswith("g:del:"):
        gid = int(data.split(":")[2])
        if is_manager(p):
            db.x("DELETE FROM grades WHERE id=%s AND school_id=%s", (gid, school["id"]))
            await edit_or_send(chat_id, msg_id, "🗑 حُذفت الدرجة.")


async def prompt_score(chat_id, msg_id, d):
    i = d["idx"]
    sid = d["students"][i]
    name = d["names"].get(str(sid), "")
    txt = (f"📝 <b>{d['exam_type']}</b> — {i + 1}/{len(d['students'])}\n"
           f"أدخل درجة <b>{esc(name)}</b> من {d.get('max', 100)}\n"
           f"مثال: 88 أو 88/100 — أو أرسل «تخطي».")
    await edit_or_send(chat_id, msg_id, txt, kb([[btn("⏭ تخطي", "g:skip")], [btn("⏹ إنهاء", "g:end")]]))


async def cb_skip_grade(chat_id, msg_id, tg_id, p, school, state):
    d = state["data"]
    d["idx"] += 1
    if d["idx"] >= len(d["students"]):
        await finish_grades(chat_id, msg_id, tg_id, p, school)
        return
    update_state(tg_id, "score", d)
    await prompt_score(chat_id, msg_id, d)


async def finish_grades(chat_id, msg_id, tg_id, p, school):
    clear_state(tg_id)
    await edit_or_send(chat_id, msg_id, "✅ انتهى إدخال الدرجات وأُرسلت الإشعارات لأولياء الأمور.",
                       kb([[btn("📝 إدخال درجات أخرى", "g:pick")], [back("menu")]]))


# ---------------- homework ----------------

async def cb_homework(cb, data, p, school, chat_id, msg_id, tg_id):
    if data.startswith("hw:done:"):
        hid = int(data.split(":")[2])
        h = db.q1("SELECT * FROM homework WHERE id=%s AND school_id=%s", (hid, school["id"]))
        sid = p["id"] if p["role"] == "student" else None
        if p["role"] == "parent":
            ch, _ = active_child(p)
            sid = ch["id"] if ch else None
        if h and sid:
            db.x("INSERT INTO homework_submissions(homework_id,student_id,done) VALUES(%s,%s,true) "
                 "ON CONFLICT (homework_id,student_id) DO UPDATE SET done=true, at=now()", (hid, sid))
            await edit_or_send(chat_id, msg_id, f"✅ تم تسجيل تسليم الواجب: <b>{esc(h['title'])}</b>", kb([[btn("📖 واجباتي", "s:hw")], [btn("🏠 القائمة", "menu")]]))
        else:
            await edit_or_send(chat_id, msg_id, "تعذر العثور على الواجب.", kb([[back("menu")]]))
        return
    if not (is_manager(p) or p["role"] in ("teacher", "classsup")):
        return
    if data == "hw:pick":
        cls = logic.school_classes(school["id"]) if is_manager(p) else logic.teacher_classes(school["id"], p["id"])
        if not cls:
            await edit_or_send(chat_id, msg_id, "لا توجد صفوف.", kb([[back("menu")]]))
            return
        await edit_or_send(chat_id, msg_id, "📖 <b>الواجبات</b>\nاختر الصف:", kb([[btn(c["name"], f"hw:cls:{c['id']}")] for c in cls] + [[back("menu")]]))
    elif data.startswith("hw:cls:"):
        cid = int(data.split(":")[2])
        c = db.q1("SELECT * FROM classes WHERE id=%s", (cid,))
        hws = db.q("SELECT h.*, s.name subject_name FROM homework h LEFT JOIN subjects s ON s.id=h.subject_id WHERE h.class_id=%s ORDER BY h.id DESC LIMIT 10", (cid,))
        lines = [f"📖 واجبات {esc(c['name'])}"]
        for h in hws:
            lines.append(f"• {esc(h['title'])}" + (f" — {esc(h['subject_name'])}" if h.get('subject_name') else "") + (f" — التسليم {h['due_date']}" if h.get('due_date') else ""))
        if not hws:
            lines.append("لا توجد واجبات بعد.")
        hw_rows = [[btn(f"📖 {h['title'][:28]}", f"mo:hw:{h['id']}")] for h in hws]
        hw_rows.append([btn("➕ إضافة واجب", f"hw:new:{cid}")])
        hw_rows.append([back("hw:pick")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(hw_rows))
    elif data.startswith("hw:new:"):
        cid = int(data.split(":")[2])
        set_state(tg_id, "hw", "title", {"class_id": cid})
        await edit_or_send(chat_id, msg_id, "عنوان الواجب؟", kb([[back("hw:pick")]]))


# ---------------- announcements ----------------

async def cb_ann(cb, data, p, school, chat_id, msg_id, tg_id):
    if data == "ann:new":
        if not (is_manager(p) or p["role"] in ("teacher", "classsup")):
            return
        set_state(tg_id, "ann", "title", {"audience": "all", "by": p["id"]})
        await edit_or_send(chat_id, msg_id, "📢 <b>إعلان جديد</b>\nالعنوان؟ (أو أرسل - بدون عنوان)", kb([[back("menu")]]))
    elif data.startswith("ann:aud:"):
        aud = data.split(":")[2]
        st = get_state(tg_id)
        if not st or st.get("flow") != "ann":
            return
        d = st["data"]
        a = await logic.add_announcement(school, d.get("title", ""), d.get("body", ""), aud, p["id"])
        clear_state(tg_id)
        await edit_or_send(chat_id, msg_id, "✅ نُشر الإعلان وأُرسل للمستهدفين.", kb([[btn("📢 إعلان آخر", "ann:new")], [back("menu")]]))


# ---------------- fees ----------------

async def show_fees(chat_id, msg_id, p, school):
    r = db.q1("SELECT coalesce(sum(amount),0) total, coalesce(sum(paid),0) paid FROM fees WHERE school_id=%s", (school["id"],))
    total, paid = float(r["total"]), float(r["paid"])
    lines = [f"💰 <b>الرسوم والأقساط</b>\nالإجمالي: {total:g} ريال\nالمحصّل: {paid:g}\nالمتبقي: {total - paid:g}"]
    rows = [[btn("➕ إضافة رسم لطالب", "fee:new"), btn("💳 تسجيل دفعة", "fee:pay")],
            [btn("📋 قائمة الرسوم", "mo:fees"), btn("🧾 سجل الدفعات", "mo:pays")],
            [btn("📊 Excel الرسوم", "rep:fees")], [back("menu")]]
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(rows))


async def cb_fees(cb, data, p, school, chat_id, msg_id, tg_id):
    if data == "fee:new" or data == "fee:pay":
        cls = logic.school_classes(school["id"])
        if not cls:
            await edit_or_send(chat_id, msg_id, "أضف صفوفاً وطلاباً أولاً.", kb([[back("menu")]]))
            return
        kind = "new" if data == "fee:new" else "pay"
        rows = [[btn(c["name"], f"fee:{kind}:cls:{c['id']}")] for c in cls] + [[back("menu")]]
        await edit_or_send(chat_id, msg_id, "اختر الصف:", kb(rows))
    elif data.startswith("fee:new:cls:") or data.startswith("fee:pay:cls:"):
        kind = "new" if ":new:" in data else "pay"
        cid = int(data.split(":")[-1])
        studs = logic.class_students(cid)
        if not studs:
            await edit_or_send(chat_id, msg_id, "لا يوجد طلاب في الصف.", kb([[back("menu")]]))
            return
        rows = [[btn(s["name"], f"fee:{kind}:stu:{s['id']}")] for s in studs[:30]] + [[back("menu")]]
        await edit_or_send(chat_id, msg_id, "اختر الطالب:", kb(rows))
    elif data.startswith("fee:new:stu:"):
        sid = int(data.split(":")[-1])
        set_state(tg_id, "fee_new", "amount", {"student_id": sid})
        await edit_or_send(chat_id, msg_id, "المبلغ بالريال؟", kb([[back("m:fees")]]))
    elif data.startswith("fee:pay:stu:"):
        sid = int(data.split(":")[-1])
        fees = db.q("SELECT * FROM fees WHERE student_id=%s AND paid < amount ORDER BY id", (sid,))
        if not fees:
            await edit_or_send(chat_id, msg_id, "لا توجد رسوم مستحقة على هذا الطالب.", kb([[back("m:fees")]]))
            return
        rows = [[btn(f"{f['title']} — متبقٍ {float(f['amount']) - float(f['paid']):g}", f"fee:pay:fee:{f['id']}")] for f in fees]
        rows.append([back("m:fees")])
        await edit_or_send(chat_id, msg_id, "اختر الرسم:", kb(rows))
    elif data.startswith("fee:pay:fee:"):
        fid = int(data.split(":")[-1])
        set_state(tg_id, "fee_pay", "amount", {"fee_id": fid})
        await edit_or_send(chat_id, msg_id, "مبلغ الدفعة بالريال؟", kb([[back("m:fees")]]))


# ---------------- subscription ----------------

def wallet_info():
    num = db.setting("wallet_number", "773201030") or "773201030"
    name = db.setting("wallet_name", "") or "إدارة المدرسة الذكية"
    return str(num), str(name)


def sub_text(school):
    st = logic.refreshed_school(school)
    plans = db.plans()
    reg, prem = plans.get("regular", {}), plans.get("premium", {})
    num, name = wallet_info()
    return (f"💳 <b>اشتراك {esc(school['name'])}</b>\n"
            f"الحالة: {logic.status_text(st)}\n"
            f"الباقة: {logic.plan_info(st.get('plan') or 'regular')['name'] if st.get('plan') != 'trial' else 'تجربة'}\n"
            f"حد الطلاب: {logic.max_students(st) or 'بلا حد'} (المسجلون {logic.count_students(st['id'])})\n\n"
            f"الأسعار الشهرية:\n• العادية: {reg.get('price_yer', 5000)} ريال — حتى {reg.get('max_students', 200)} طالب\n"
            f"• البريميوم: {prem.get('price_yer', 10000)} ريال — طلاب بلا حد\n"
            f"الدفع: حوّل المبلغ إلى محفظة <b>{esc(num)}</b> (جيب / ONE Cash) باسم {esc(name)}، "
            f"ثم اختر الباقة هنا وأرسل رقم العملية، ويُفعّل اشتراكك فور مراجعته.")


async def cb_sub(cb, data, p, school, chat_id, msg_id, tg_id):
    if data == "sub:view":
        if not is_manager(p):
            return
        pl = db.plans()
        rows = [
            [btn(f"💳 تجديد العادية — {pl.get('regular', {}).get('price_yer', 5000)} ريال", "sub:lp:regular")],
            [btn(f"💎 تجديد البريميوم — {pl.get('premium', {}).get('price_yer', 10000)} ريال", "sub:lp:premium")],
            [btn("🎟 عندي كود تجديد", "sub:code")],
            [back("menu")],
        ]
        await edit_or_send(chat_id, msg_id, sub_text(school), kb(rows))
    elif data.startswith("sub:stars:"):
        await edit_or_send(chat_id, msg_id, "الدفع الآن عبر التحويل المحلي فقط.", kb([[btn("💳 الاشتراك", "sub:view")]]))
    elif data == "sub:local":
        await edit_or_send(chat_id, msg_id, "اختر الباقة:", kb([
            [btn("العادية — " + str(db.plans()['regular'].get('price_yer', 5000)) + " ريال", "sub:lp:regular")],
            [btn("البريميوم — " + str(db.plans()['premium'].get('price_yer', 10000)) + " ريال", "sub:lp:premium")],
            [back("sub:view")]]))
    elif data.startswith("sub:lp:"):
        if not is_manager(p):
            return
        plan = data.split(":")[2]
        info = logic.plan_info(plan)
        amount = int(info.get("price_yer", 5000))
        num, name = wallet_info()
        set_state(tg_id, "pay_ref", "ref", {"plan": plan, "method": "wallet", "amount": amount})
        await edit_or_send(chat_id, msg_id,
                           f"💳 <b>تجديد {info['name']}</b>\nالمبلغ: <b>{amount} ريال</b>\n\n"
                           f"حوّل إلى المحفظة: <b>{esc(num)}</b> (جيب / ONE Cash) باسم {esc(name)}\n"
                           f"وبعد التحويل أرسل هنا <b>رقم العملية أو اسم المحوّل</b>.",
                           kb([[back("sub:view")]]))
    elif data.startswith("sub:lm:"):
        _, _, plan, method = data.split(":")
        info = logic.plan_info(plan)
        amount = int(info.get("price_yer", 5000))
        wn = db.setting("wallet_number", "773201030")
        set_state(tg_id, "pay_ref", "ref", {"plan": plan, "method": method, "amount": amount})
        mname = {"jeeb": "جيب", "onecash": "ONE Cash", "cash": "كاش"}.get(method, method)
        await edit_or_send(chat_id, msg_id,
                           f"💳 <b>الدفع المحلي — {info['name']}</b>\nالمبلغ: <b>{amount} ريال</b>\n"
                           f"حوّل إلى المحفظة: <b>{esc(wn)}</b> ({mname}) باسم إدارة المدرسة الذكية،\n"
                           f"ثم أرسل <b>رقم العملية / اسم المحوّل</b> هنا.", kb([[back("sub:view")]]))
    elif data == "sub:code":
        set_state(tg_id, "sub_code", "code", {})
        await edit_or_send(chat_id, msg_id, "🎟 أرسل كود التجديد:", kb([[back("sub:view")]]))


async def deliver_stars(school, plan, tg_id):
    school = logic.extend_subscription(school["id"], plan, 30)
    db.x("INSERT INTO payments(school_id,kind,title,amount,method,status,ref,meta) VALUES(%s,'subscription',%s,%s,'stars','confirmed',%s,%s::jsonb)",
         (school["id"], f"اشتراك {logic.plan_info(plan)['name']}", logic.plan_info(plan).get("price_yer", 0), "telegram_stars",
          json.dumps({"plan": plan, "days": 30}, ensure_ascii=False)))
    await notify_admins(f"⭐ دفع نجوم من {esc(school['name'])} — باقة {logic.plan_info(plan)['name']}")
    await send(tg_id, f"✅ تم تأكيد الدفع وتفعيل باقة <b>{logic.plan_info(plan)['name']}</b>.\nينتهي الاشتراك: {school['plan_expires_at'].date()}", kb([[back("menu")]]))


async def notify_admins(text, markup=None):
    ids = set()
    if cfg.ADMIN_TG:
        ids.add(cfg.ADMIN_TG)
    for r in db.q("SELECT tg_id FROM people WHERE role='supervisor' AND tg_id IS NOT NULL"):
        ids.add(r["tg_id"])
    for tid in ids:
        await logic.notify(tid, text, markup)


async def handle_pre_checkout(q):
    try:
        await tg.api("answerPreCheckoutQuery", {"pre_checkout_query_id": q["id"], "ok": True})
    except Exception:
        pass


async def handle_success_payment(msg):
    sp = msg.get("successful_payment") or {}
    payload = sp.get("invoice_payload", "")
    chat_id = msg["chat"]["id"]
    tg_id = msg["from"]["id"]
    parts = payload.split(":")
    if len(parts) == 3 and parts[0] == "sub":
        school = logic.get_school(int(parts[1]))
        if school:
            await deliver_stars(school, parts[2], tg_id)


# ---------------- teacher / student / parent callbacks ----------------

async def cb_teacher(cb, data, p, school, chat_id, msg_id, tg_id):
    if data == "t:approvals":
        import bot_extra
        if await bot_extra.handle_callback(cb, data, p, school):
            return
    if data == "t:classes":
        cls = logic.teacher_classes(school["id"], p["id"])
        if not cls:
            cls = logic.school_classes(school["id"])[:1] if is_manager(p) else []
        lines = ["🏫 <b>صفوفي</b>"]
        rows = []
        for c in cls:
            n = db.q1("SELECT count(*) c FROM class_students WHERE class_id=%s", (c["id"],))["c"]
            lines.append(f"• {esc(c['name'])} — {n} طالب")
            rows.append([btn(c["name"], f"m:ttc:{c['id']}")])
        if not cls:
            lines.append("لا توجد صفوف مسندة إليك. المدير يسند الصفوف من لوحة الويب.")
        rows.append([back("menu")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(rows))
    elif data == "t:tt":
        rows = db.q("SELECT t.*, c.name class_name, s.name subject_name FROM timetable t JOIN classes c ON c.id=t.class_id "
                    "LEFT JOIN subjects s ON s.id=t.subject_id WHERE t.teacher_id=%s ORDER BY t.day, t.period", (p["id"],))
        if not rows:
            await edit_or_send(chat_id, msg_id, "لا توجد حصص مسندة إليك في الجدول بعد.", kb([[back("menu")]]))
            return
        by = {}
        for r in rows:
            by.setdefault(r["day"], []).append(f"ح{r['period']}: {r['subject_name'] or ''} — {r['class_name']}")
        lines = ["🗓 <b>جدولي</b>"]
        for d in sorted(by):
            lines.append(f"<b>{cfg.DAY_NAMES[d]}</b>\n" + " • ".join(esc(x) for x in by[d]))
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb([[back("menu")]]))
    elif data == "t:report":
        cls = logic.teacher_classes(school["id"], p["id"])
        if not cls:
            cls = logic.school_classes(school["id"])
        rows = [[btn(c["name"], f"rep:class:{c['id']}")] for c in cls] + [[back("menu")]]
        await edit_or_send(chat_id, msg_id, "📊 اختر الصف للتقرير (Excel):", kb(rows))
    elif data == "t:msg":
        cls = logic.school_classes(school["id"]) if is_manager(p) else logic.teacher_classes(school["id"], p["id"])
        rows = [[btn(c["name"], f"msg:tcls:{c['id']}")] for c in cls] + [[back("menu")]]
        await edit_or_send(chat_id, msg_id, "✉️ اختر الصف:", kb(rows))


async def cb_msg(cb, data, p, school, chat_id, msg_id, tg_id):
    if data.startswith("msg:reply:"):
        if not is_manager(p):
            return
        mid = int(data.split(":")[2])
        set_state(tg_id, "msg_reply", "text", {"msg_id": mid})
        await edit_or_send(chat_id, msg_id, "اكتب نص الرد على ولي الأمر:", kb([[back("m:msgs")]]))
    elif data.startswith("msg:tcls:"):
        cid = int(data.split(":")[2])
        studs = logic.class_students(cid)
        rows = [[btn(s["name"], f"msg:tstu:{s['id']}")] for s in studs[:30]] + [[back("menu")]]
        await edit_or_send(chat_id, msg_id, "اختر الطالب:", kb(rows))
    elif data.startswith("msg:tstu:"):
        sid = int(data.split(":")[2])
        set_state(tg_id, "t_msg", "text", {"student_id": sid})
        await edit_or_send(chat_id, msg_id, "اكتب رسالتك لولي أمر الطالب:", kb([[back("menu")]]))


async def cb_student(cb, data, p, school, chat_id, msg_id, tg_id, stu_id=None):
    sid = stu_id or p["id"]
    if data == "s:today":
        d = logic.today()
        wd = (d.weekday() + 2) % 7  # python Monday=0 -> Saturday=0
        rows = db.q("SELECT t.*, s.name subject_name, c.name class_name FROM timetable t LEFT JOIN subjects s ON s.id=t.subject_id "
                    "LEFT JOIN classes c ON c.id=t.class_id WHERE t.class_id=(SELECT class_id FROM class_students WHERE student_id=%s) AND t.day=%s ORDER BY t.period",
                    (sid, wd))
        lines = [f"📅 <b>حصص اليوم — {cfg.DAY_NAMES[wd]}</b>"]
        if rows:
            for r in rows:
                lines.append(f"ح{r['period']}: {esc(r['subject_name'] or '-')}")
        else:
            lines.append("لا توجد حصص اليوم (أو الجدول لم يُنشر بعد).")
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb([[back("menu")]]))
    elif data == "s:tt":
        cid = db.q1("SELECT class_id FROM class_students WHERE student_id=%s", (sid,))
        txt = timetable_text(school["id"], cid["class_id"]) if cid and cid.get("class_id") else None
        await edit_or_send(chat_id, msg_id, "🗓 <b>جدولي الأسبوعي</b>\n\n" + (txt or "لم يُنشر الجدول بعد."), kb([[back("menu")]]))
    elif data == "s:grades":
        rows = db.q("SELECT g.*, s.name subject_name FROM grades g JOIN subjects s ON s.id=g.subject_id WHERE g.student_id=%s ORDER BY g.id DESC LIMIT 20", (sid,))
        avg = db.q1("SELECT round(avg(score/max_score*100),1) a FROM grades WHERE student_id=%s AND max_score>0", (sid,))
        lines = ["📝 <b>درجاتي</b>"]
        for g in rows:
            lines.append(f"• {esc(g['subject_name'])} — {esc(g['exam_type'])}: <b>{g['score']}/{g['max_score']}</b>")
        if not rows:
            lines.append("لا توجد درجات بعد.")
        else:
            lines.append(f"\nالمعدل: <b>{avg['a'] if avg and avg.get('a') is not None else '-'}%</b>")
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb([[back("menu")]]))
    elif data == "s:hw":
        cid = db.q1("SELECT class_id FROM class_students WHERE student_id=%s", (sid,))
        if not cid or not cid.get("class_id"):
            await edit_or_send(chat_id, msg_id, "لم تُسند لك صفاً بعد.", kb([[back("menu")]]))
            return
        rows = db.q("SELECT h.*, s.name subject_name, hs.done FROM homework h LEFT JOIN subjects s ON s.id=h.subject_id "
                    "LEFT JOIN homework_submissions hs ON hs.homework_id=h.id AND hs.student_id=%s WHERE h.class_id=%s ORDER BY h.id DESC LIMIT 10",
                    (sid, cid["class_id"]))
        if not rows:
            await edit_or_send(chat_id, msg_id, "📖 لا توجد واجبات.", kb([[back("menu")]]))
            return
        lines = ["📖 <b>واجباتي</b>"]
        btns = []
        for h in rows:
            mark = "✅ مُسلّم" if h.get("done") else "⏳ لم يُسلّم"
            lines.append(f"• <b>{esc(h['title'])}</b> ({esc(h.get('subject_name') or '')}) — {mark}" + (f" — التسليم {h['due_date']}" if h.get('due_date') else ""))
            if not h.get("done"):
                btns.append([btn(f"✅ تم تسليم: {h['title'][:25]}", f"hw:done:{h['id']}")])
        btns.append([back("menu")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data == "s:att":
        rows = db.q("SELECT * FROM attendance WHERE student_id=%s ORDER BY date DESC LIMIT 15", (sid,))
        cnt = db.q1("SELECT count(*) FILTER (WHERE status='present') p, count(*) FILTER (WHERE status='absent') ab, "
                    "count(*) FILTER (WHERE status='late') l, count(*) FILTER (WHERE status='excused') ex FROM attendance WHERE student_id=%s AND date >= date_trunc('month', CURRENT_DATE)", (sid,))
        lines = [f"✅ <b>حضوري</b> — هذا الشهر\nحاضر {cnt['p']} • غائب {cnt['ab']} • متأخر {cnt['l']} • بعذر {cnt['ex']}"]
        for r in rows:
            lines.append(f"• {r['date']}: {cfg.ATT_STATUS.get(r['status'], r['status'])}")
        if not rows:
            lines.append("لا توجد سجلات حضور بعد.")
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb([[back("menu")]]))


async def cb_parent(cb, data, p, school, chat_id, msg_id, tg_id):
    child, kids = active_child(p)
    if data.startswith("p:child:"):
        cid = int(data.split(":")[2])
        meta = p.get("meta") or {}
        meta["child_id"] = cid
        db.x("UPDATE people SET meta=%s::jsonb WHERE id=%s", (json.dumps(meta, ensure_ascii=False), p["id"]))
        p = logic.get_person(p["id"])
        await show_menu(chat_id, p, school, edit_msg=msg_id)
        return
    if not child:
        await edit_or_send(chat_id, msg_id, "لم يُربط أي ابن بحسابك بعد. اضغط ربط ولي أمر في /start.", kb([[back("menu")]]))
        return
    if data == "p:home":
        sid = child["id"]
        cls = logic.student_class(sid)
        att = db.q1("SELECT count(*) FILTER (WHERE status='present') p, count(*) FILTER (WHERE status='absent') ab, "
                    "count(*) FILTER (WHERE status='late') l FROM attendance WHERE student_id=%s AND date >= date_trunc('month', CURRENT_DATE)", (sid,))
        avg = db.q1("SELECT round(avg(score/max_score*100),1) a FROM grades WHERE student_id=%s AND max_score>0", (sid,))
        fees = db.q1("SELECT coalesce(sum(amount-paid),0) due FROM fees WHERE student_id=%s", (sid,))
        hw = db.q1("SELECT count(*) c FROM homework h LEFT JOIN homework_submissions hs ON hs.homework_id=h.id AND hs.student_id=%s "
                   "WHERE h.class_id=%s AND COALESCE(hs.done,false)=false", (sid, cls["id"] if cls else 0))
        txt = (f"🏠 <b>ملخص {esc(child['name'])}</b> — {esc(cls['name'] if cls else 'بدون صف')}\n"
               f"الحضور هذا الشهر: حاضر {att['p']} • غائب {att['ab']} • متأخر {att['l']}\n"
               f"المعدل: {avg['a'] if avg and avg.get('a') is not None else '-'}%\n"
               f"واجبات لم تُسلّم: {hw['c']} • الرسوم المتبقية: {float(fees['due']):g} ريال")
        await edit_or_send(chat_id, msg_id, txt, kb([[btn("🏠 الرئيسية", "p:home"), btn("✅ الحضور", "p:att")],
                                                      [btn("📝 الدرجات", "p:grades"), btn("📖 الواجبات", "p:hw")],
                                                      [back("menu")]]))
    elif data == "p:att":
        await cb_student(cb, "s:att", p, school, chat_id, msg_id, tg_id, stu_id=child["id"])
    elif data == "p:grades":
        await cb_student(cb, "s:grades", p, school, chat_id, msg_id, tg_id, stu_id=child["id"])
    elif data == "p:hw":
        await cb_student(cb, "s:hw", p, school, chat_id, msg_id, tg_id, stu_id=child["id"])
    elif data == "p:tt":
        await cb_student(cb, "s:tt", p, school, chat_id, msg_id, tg_id, stu_id=child["id"])
    elif data == "p:fees":
        fees = db.q("SELECT * FROM fees WHERE student_id=%s ORDER BY id", (child["id"],))
        lines = [f"💰 <b>رسوم {esc(child['name'])}</b>"]
        tot = 0.0
        for f in fees:
            rem = float(f["amount"]) - float(f["paid"])
            tot += rem
            lines.append(f"• {esc(f['title'])}: المبلغ {float(f['amount']):g} — مدفوع {float(f['paid']):g} — متبقٍ {rem:g}" + (f" — الاستحقاق {f['due_date']}" if f.get('due_date') else ""))
        if not fees:
            lines.append("لا توجد رسوم مسجلة.")
        else:
            lines.append(f"\nإجمالي المتبقي: <b>{tot:g} ريال</b>")
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb([[btn("✉️ تواصل مع المدرسة", "p:msg")], [back("menu")]]))
    elif data == "p:msg":
        set_state(tg_id, "msg_school", "text", {"student_id": child["id"]})
        await edit_or_send(chat_id, msg_id, "✉️ اكتب رسالتك للمدرسة وستصل لمدير المدرسة ومعلم الصف:", kb([[back("menu")]]))
    elif data == "p:report":
        st = db.q("SELECT g.*, s.name subject_name FROM grades g JOIN subjects s ON s.id=g.subject_id WHERE g.student_id=%s ORDER BY g.date", (child["id"],))
        att = db.q("SELECT * FROM attendance WHERE student_id=%s ORDER BY date", (child["id"],))
        fees = db.q("SELECT * FROM fees WHERE student_id=%s", (child["id"],))
        pdf = reports.pdf_bytes(school, child, st, att, fees)
        await tg.send_document(chat_id, pdf, f"student-{child['id']}.pdf", f"📄 تقرير {esc(child['name'])}", mime="application/pdf")
    elif data == "p:acct":
        meta = p.get("meta") or {}
        notif = meta.get("notif", True)
        txt = (f"⚙️ <b>حسابي</b>\nالاسم: {esc(p['name'])}\nالمدرسة: {esc(school['name'])}\n"
               f"الأبناء المرتبطون: {len(kids)}\nالإشعارات: {'مفعلة ✅' if notif else 'موقوفة 🔕'}")
        await edit_or_send(chat_id, msg_id, txt, kb([[btn("🔕 إيقاف/تفعيل الإشعارات", "p:notif")],
                                                      [btn("👨‍👩‍👧 ربط ابن آخر", "reg:parent")], [back("menu")]]))
    elif data == "p:notif":
        meta = p.get("meta") or {}
        meta["notif"] = not meta.get("notif", True)
        db.x("UPDATE people SET meta=%s::jsonb WHERE id=%s", (json.dumps(meta, ensure_ascii=False), p["id"]))
        await cb_parent(cb, "p:acct", logic.get_person(p["id"]), school, chat_id, msg_id, tg_id)


# ---------------- reports callbacks ----------------

async def cb_report(cb, data, p, school, chat_id, msg_id, tg_id):
    if data == "rep:school":
        xls = reports.school_xlsx(school)
        await tg.send_document(chat_id, xls, "school-report.xlsx", "📊 تقرير المدرسة", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    elif data == "rep:class":
        cls = logic.school_classes(school["id"])
        rows = [[btn(c["name"], f"rep:class:{c['id']}")] for c in cls] + [[back("menu")]]
        await edit_or_send(chat_id, msg_id, "اختر الصف:", kb(rows))
    elif data.startswith("rep:class:"):
        cid = int(data.split(":")[2])
        c = db.q1("SELECT * FROM classes WHERE id=%s", (cid,))
        if c:
            await tg.send_document(chat_id, reports.class_xlsx(school, c), f"class-{cid}.xlsx", f"📊 تقرير {esc(c['name'])}",
                                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    elif data.startswith("rep:tt:"):
        cid = int(data.split(":")[2])
        txt = timetable_text(school["id"], cid)
        await send(chat_id, "🗓 " + (txt or "لا جدول"))
    elif data == "rep:student":
        cls = logic.school_classes(school["id"])
        rows = [[btn(c["name"], f"rep:stuc:{c['id']}")] for c in cls] + [[back("menu")]]
        await edit_or_send(chat_id, msg_id, "اختر الصف:", kb(rows))
    elif data.startswith("rep:stuc:"):
        cid = int(data.split(":")[2])
        studs = logic.class_students(cid)
        rows = [[btn(s["name"], f"rep:stus:{cid}:{s['id']}")] for s in studs[:30]] + [[back("m:reports")]]
        await edit_or_send(chat_id, msg_id, "اختر الطالب:", kb(rows))
    elif data.startswith("rep:stus:"):
        _, _, cid, sid = data.split(":")
        sid = int(sid)
        s = logic.get_person(sid)
        st = db.q("SELECT g.*, s.name subject_name FROM grades g JOIN subjects s ON s.id=g.subject_id WHERE g.student_id=%s ORDER BY g.date", (sid,))
        att = db.q("SELECT * FROM attendance WHERE student_id=%s ORDER BY date", (sid,))
        fees = db.q("SELECT * FROM fees WHERE student_id=%s", (sid,))
        await tg.send_document(chat_id, reports.pdf_bytes(school, s, st, att, fees), f"student-{sid}.pdf", f"📄 تقرير {esc(s['name'])}", mime="application/pdf")
    elif data == "rep:fees":
        if is_manager(p):
            await tg.send_document(chat_id, reports.school_xlsx(school), "fees.xlsx", "📊 تقرير المدرسة (ورقة الرسوم)",
                                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------- text flows ----------------

def _skip(t):
    return (t or "").strip() in ("-", "تخطي", "skip", "بدون")


async def handle_flow_text(chat_id, tg_id, p, school, st, text):
    flow, step, d = st["flow"], st.get("step"), (st.get("data") or {})
    text = (text or "").strip()
    if flow == "reg_school":
        if step == "name":
            d["name"] = text
            set_state(tg_id, flow, "stage", d)
            await send(chat_id, "المرحلة الدراسية؟ (ابتدائي / إعدادي / ثانوي / متكامل)", kb([[back("reg:cancel")]]))
        elif step == "stage":
            d["stage"] = text
            set_state(tg_id, flow, "city", d)
            await send(chat_id, "المدينة / المنطقة؟")
        elif step == "city":
            d["city"] = text
            set_state(tg_id, flow, "phone", d)
            await send(chat_id, "رقم هاتف المدرسة؟ (أو - للتخطي)")
        elif step == "phone":
            d["phone"] = "" if _skip(text) else text
            school, mgr = logic.register_school(tg_id, d["name"], d.get("stage", ""), d.get("city", ""), d.get("phone", ""))
            clear_state(tg_id)
            days = int(db.setting("trial_days", 14) or 14)
            await notify_admins(f"🏫 مدرسة جديدة: <b>{esc(school['name'])}</b>\nالمدير: {esc(mgr['name'])} — هاتف {esc(school.get('phone') or '-')}\n"
                                f"تجربة {days} يوم حتى {school['trial_ends_at'].date()}")
            await send(chat_id,
                       f"🎉 تم تسجيل <b>{esc(school['name'])}</b>!\nتمنحك تجربة مجانية <b>{days} يوماً</b> (حتى {school['trial_ends_at'].date()}).\n"
                       f"كود المدرسة: <code>{school['code']}</code>\n"
                       f"أضف الصفوف والطلاب من الأزرار، أو افتح لوحة الويب الكاملة.", kb([[btn("📈 لوحة الويب", url=logic.dash_url(mgr["token"]))], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "reg_code":
        clear_state(tg_id)
        ok = await bind_code(chat_id, tg_id, text)
        if not ok:
            await on_start(chat_id, tg_id, "")
        return True
    if flow == "reg_parent":
        if step == "code":
            code = text.upper()
            s = db.q1("SELECT * FROM people WHERE upper(code)=%s AND role='student' AND active", (code,))
            if not s:
                await send(chat_id, "❌ كود الطالب غير صحيح. تأكد منه أو اطلبه من المدرسة.")
                return True
            d["student_id"] = s["id"]
            phone = ((s.get("meta") or {}) or {}).get("guardian_phone") or ""
            if phone:
                set_state(tg_id, flow, "phone", d)
                set_state(tg_id, flow, "phone", d)
                await send(chat_id, "للتأكيد، أرسل رقم جوال ولي الأمر المسجل في المدرسة (آخر 9 أرقام):")
            else:
                set_state(tg_id, flow, "name", d)
                await send(chat_id, "أرسل اسمك (ولي أمر الطالب):")
        elif step == "phone":
            s = logic.get_person(d["student_id"])
            gphone = str(((s.get("meta") or {}) or {}).get("guardian_phone") or "")
            norm = lambda x: "".join(ch for ch in str(x) if ch.isdigit())[-9:]
            if norm(text) != norm(gphone):
                await send(chat_id, "❌ الرقم لا يطابق المسجل. حاول مرة أخرى أو تواصل مع المدرسة.")
                return True
            set_state(tg_id, flow, "name", d)
            await send(chat_id, "✅ مطابق. أرسل اسمك (ولي أمر الطالب):")
        elif step == "name":
            s = logic.get_person(d["student_id"])
            par = logic.link_parent(s, tg_id, text or "ولي أمر")
            clear_state(tg_id)
            p2, school2 = ctx_of(logic.get_person(par["id"]))
            await send(chat_id, f"✅ تم ربطك بولي أمر الطالب <b>{esc(s['name'])}</b>.")
            await show_menu(chat_id, p2, school2)
        return True
    if flow == "add_student":
        if step == "name":
            d["name"] = text
            set_state(tg_id, flow, "class", d)
            cls = logic.school_classes(school["id"])
            rows = [[btn(c["name"], f"st_cls:{c['id']}")] for c in cls]
            rows.append([btn("بدون صف", "st_cls:0")])
            await send(chat_id, "اختر الصف:", kb(rows))
        elif step == "phone":
            d["guardian_phone"] = "" if _skip(text) else text
            s = logic.add_student(school["id"], d["name"], d.get("class_id") or None, "", d.get("guardian_phone", ""))
            clear_state(tg_id)
            await send(chat_id,
                       f"✅ أُضيف الطالب <b>{esc(s['name'])}</b>\nكود الطالب للطالب/ولي الأمر: <code>{esc(s['code'])}</code>\n"
                       f"يرسل الكود للبوت عبر /start ليرتبط حسابه.",
                       kb([[btn("➕ إضافة طالب آخر", "m:addstudent")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "add_teacher":
        if step == "name":
            d["name"] = text
            set_state(tg_id, flow, "phone", d)
            await send(chat_id, "رقم هاتف المعلم؟ (أو - للتخطي)")
        elif step == "phone":
            t = logic.add_teacher(school["id"], d["name"], "" if _skip(text) else text)
            clear_state(tg_id)
            await send(chat_id,
                       f"✅ أُضيف المعلم <b>{esc(t['name'])}</b>\nكود الدخول للبوت: <code>{esc(t['code'])}</code>\n"
                       f"رابط مباشر: https://t.me/{BOT_USERNAME}?start=t_{esc(t['code'])}",
                       kb([[btn("➕ إضافة معلم آخر", "m:addteacher")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "add_class":
        if step == "name":
            d["name"] = text
            set_state(tg_id, flow, "grade", d)
            await send(chat_id, "المرحلة/الصف (مثل: ابتدائي)؟ (أو - للتخطي)")
        elif step == "grade":
            c = db.x("INSERT INTO classes(school_id,name,grade) VALUES(%s,%s,%s) RETURNING *",
                     (school["id"], d["name"], "" if _skip(text) else text))
            clear_state(tg_id)
            await send(chat_id, f"✅ أُضيف الصف <b>{esc(c['name'])}</b>", kb([[btn("➕ إضافة صف آخر", "m:addclass")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "add_subject":
        s = db.x("INSERT INTO subjects(school_id,name) VALUES(%s,%s) RETURNING *", (school["id"], text))
        clear_state(tg_id)
        await send(chat_id, f"✅ أُضيفت المادة <b>{esc(s['name'])}</b>", kb([[btn("➕ إضافة مادة", "m:addsubject")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "grades" and step == "score":
        # handled below via handle_score_text
        return await handle_score_text(chat_id, tg_id, p, school, d, text)
    if flow == "hw":
        if step == "title":
            d["title"] = text
            set_state(tg_id, flow, "body", d)
            await send(chat_id, "تفاصيل الواجب؟ (أو - بدون تفاصيل)")
        elif step == "body":
            d["body"] = "" if _skip(text) else text
            set_state(tg_id, flow, "due", d)
            await send(chat_id, "موعد التسليم بعد كم يوم؟ (اكتب رقماً مثل 3 أو - بدون موعد)")
        elif step == "due":
            due = None
            if not _skip(text):
                try:
                    due = logic.today() + timedelta(days=int(text))
                except Exception:
                    due = None
            h = await logic.add_homework(school, d["class_id"], d.get("subject_id"), d["title"], d.get("body", ""), due, p["id"])
            clear_state(tg_id)
            await send(chat_id, "✅ نُشر الواجب وأُرسل لأولياء الأمور والطلاب.", kb([[btn("📖 واجبات الصف", f"hw:cls:{d['class_id']}")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "ann":
        if step == "title":
            d["title"] = "" if _skip(text) else text
            set_state(tg_id, flow, "body", d)
            await send(chat_id, "نص الإعلان؟")
        elif step == "body":
            d["body"] = text
            set_state(tg_id, flow, "aud", d)
            await send(chat_id, "لمن يُرسل الإعلان؟", kb([[btn("الجميع", "ann:aud:all")],
                                                            [btn("أولياء الأمور", "ann:aud:parents"), btn("المعلمون", "ann:aud:teachers")],
                                                            [btn("الطلاب", "ann:aud:students")]]))
        return True
    if flow == "fee_new":
        if step == "amount":
            try:
                amt = float(text.replace(",", ""))
            except Exception:
                await send(chat_id, "اكتب المبلغ رقماً (مثل 50000).")
                return True
            d["amount"] = amt
            set_state(tg_id, flow, "title", d)
            await send(chat_id, "اسم الرسم (مثل: القسط الأول / رسوم تسجيل)؟")
        elif step == "title":
            f = db.x("INSERT INTO fees(school_id,student_id,title,amount) VALUES(%s,%s,%s,%s) RETURNING *",
                     (school["id"], d["student_id"], text, d["amount"]))
            clear_state(tg_id)
            s = logic.get_person(d["student_id"])
            await notify_student_guardians(s["id"], f"💰 <b>{esc(school['name'])}</b>\nرسم جديد على <b>{esc(s['name'])}</b>: {esc(text)} — {d['amount']:g} ريال")
            await send(chat_id, "✅ أُضيف الرسم وأُشعر ولي الأمر.", kb([[btn("💰 الرسوم", "m:fees")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "fee_pay":
        if step == "amount":
            try:
                amt = float(text.replace(",", ""))
            except Exception:
                await send(chat_id, "اكتب المبلغ رقماً.")
                return True
            f = db.q1("SELECT * FROM fees WHERE id=%s", (d["fee_id"],))
            rem = float(f["amount"]) - float(f["paid"])
            amt = min(amt, rem) if rem > 0 else amt
            db.x("UPDATE fees SET paid = LEAST(amount, paid + %s) WHERE id=%s", (amt, f["id"]))
            db.x("INSERT INTO payments(school_id,kind,title,amount,method,status,confirmed_at,confirmed_by,meta) "
                 "VALUES(%s,'fee',%s,%s,'cash','confirmed',now(),%s,%s::jsonb)",
                 (school["id"], f["title"], amt, tg_id, json.dumps({"fee_id": f["id"]}, ensure_ascii=False)))
            clear_state(tg_id)
            s = logic.get_person(f["student_id"])
            await notify_student_guardians(s["id"], f"✅ <b>{esc(school['name'])}</b>\nسُددت دفعة {amt:g} ريال من {esc(f['title'])} لـ {esc(s['name'])}. شكراً لكم.")
            await send(chat_id, f"✅ سُجلت الدفعة {amt:g} ريال.", kb([[btn("💰 الرسوم", "m:fees")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "pay_ref":
        method = d.get("method", "wallet")
        plan = d.get("plan", "regular")
        amount = int(d.get("amount", 5000))
        mname = {"jeeb": "جيب", "onecash": "ONE Cash", "cash": "كاش", "wallet": "جيب / ONE Cash"}.get(method, method)
        pay = logic.create_payment(school["id"], "subscription", amount, method, title=f"اشتراك {logic.plan_info(plan)['name']} — {school['name']}",
                                   ref=text, person_id=p["id"], meta={"plan": plan, "days": 30})
        clear_state(tg_id)
        await notify_admins(f"💳 <b>طلب دفع محلي جديد #{pay['id']}</b>\nالمدرسة: {esc(school['name'])}\nالباقة: {logic.plan_info(plan)['name']} — {amount} ريال ({mname})\nالمرجع: {esc(text)}\nمن: {esc(p['name'])}\n\nإذا وصل المبلغ اضغط ✅ تأكيد لتفعيل الاشتراك فوراً.",
                            kb([[btn("✅ تأكيد", f"pay:ok:{pay['id']}"), btn("❌ رفض", f"pay:no:{pay['id']}")]]))
        await send(chat_id, f"✅ استلمنا طلب الدفع #{pay['id']} وسيراجعه مشرف المنصة قريباً، ويصلك إشعار فور التفعيل.",
                   kb([[btn("💳 الاشتراك", "sub:view")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "sub_code":
        code = text.upper().strip()
        inv = db.q1("SELECT * FROM invites WHERE upper(code)=%s AND role='sub_code'", (code,))
        if not inv or inv["uses"] >= inv["max_uses"]:
            await send(chat_id, "❌ الكود غير صحيح أو مستخدم.")
            return True
        meta = inv.get("meta") or {}
        plan = meta.get("plan", "regular")
        days = int(meta.get("days", 30))
        db.x("UPDATE invites SET uses=uses+1 WHERE code=%s", (code,))
        sc = logic.extend_subscription(school["id"], plan, days)
        clear_state(tg_id)
        await send(chat_id, f"✅ تم تجديد الاشتراك بباقة {logic.plan_info(plan)['name']} لمدة {days} يوم.\nينتهي: {sc['plan_expires_at'].date()}",
                   kb([[back("menu")]]))
        return True
    if flow == "msg_school":
        mid = db.x("INSERT INTO messages(school_id,from_id,student_id,body) VALUES(%s,%s,%s,%s) RETURNING *",
                   (school["id"], p["id"], d.get("student_id"), text))
        clear_state(tg_id)
        s = logic.get_person(d["student_id"]) if d.get("student_id") else None
        txt = f"✉️ رسالة من ولي أمر {esc(p['name'])}" + (f" عن الطالب {esc(s['name'])}" if s else "") + f":\n{esc(text)}"
        await notify(school.get("manager_tg"), txt, kb([[btn("↩️ رد", f"msg:reply:{mid['id']}")]]))
        for m in db.q("SELECT mgr.* FROM people mgr WHERE mgr.school_id=%s AND mgr.role='manager' AND mgr.active AND mgr.id<>%s", (school["id"], p["id"])):
            await notify(m.get("tg_id"), txt)
        if s:
            cls = logic.student_class(s["id"])
            if cls and cls.get("teacher_id"):
                t = logic.get_person(cls["teacher_id"])
                if t:
                    await notify(t.get("tg_id"), txt)
        await send(chat_id, "✅ أُرسلت رسالتك للمدرسة.", kb([[back("menu")]]))
        return True
    if flow == "msg_reply":
        m = db.q1("SELECT * FROM messages WHERE id=%s", (d.get("msg_id"),))
        if not m:
            clear_state(tg_id)
            return True
        db.x("INSERT INTO messages(school_id,from_id,to_id,student_id,body,reply_to) VALUES(%s,%s,%s,%s,%s,%s)",
             (school["id"], p["id"], m["from_id"], m.get("student_id"), text, m["id"]))
        db.x("UPDATE messages SET read_at=now() WHERE id=%s", (m["id"],))
        clear_state(tg_id)
        parent = logic.get_person(m["from_id"])
        if parent and parent.get("tg_id"):
            await notify(parent["tg_id"], f"↩️ <b>رد من إدارة {esc(school['name'])}</b>\n{esc(text)}")
        await send(chat_id, "✅ أُرسل الرد لولي الأمر.", kb([[btn("✉️ الرسائل", "m:msgs")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "t_msg":
        s = logic.get_person(d.get("student_id"))
        parents = logic.student_parents(d.get("student_id"))
        txt = f"✉️ <b>رسالة من معلم — {esc(school['name'])}</b>\nعن الطالب: {esc(s['name'])}\n{esc(text)}"
        sent = 0
        for par in parents:
            if par.get("tg_id"):
                await notify(par["tg_id"], txt)
                sent += 1
        if s.get("tg_id"):
            await notify(s["tg_id"], txt)
        db.x("INSERT INTO messages(school_id,from_id,student_id,body) VALUES(%s,%s,%s,%s)", (school["id"], p["id"], d.get("student_id"), text))
        clear_state(tg_id)
        await send(chat_id, f"✅ أُرسلت الرسالة ({sent} ولي أمر).", kb([[back("menu")]]))
        return True
    if flow == "add_staff":
        if step == "name":
            d["name"] = text
            set_state(tg_id, flow, "phone", d)
            await send(chat_id, "رقم الهاتف؟ (أو -)")
        elif step == "phone":
            role = d.get("role", "deputy")
            person = db.x("INSERT INTO people(school_id,role,name,phone,token,code) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *",
                          (school["id"], role, d["name"], "" if _skip(text) else text, logic.new_token(), ("D-" if role == "deputy" else "C-") + logic.gen_code(5)))
            clear_state(tg_id)
            await send(chat_id, f"✅ أُضيف {role_label(role)}: <b>{esc(person['name'])}</b>\nكود الربط: <code>{esc(person['code'])}</code>\nرابط: https://t.me/{BOT_USERNAME}?start=t_{esc(person['code'])}",
                       kb([[btn("🏠 القائمة", "menu")]]))
        return True
    # delegate to extra flows
    import bot_extra
    if await bot_extra.handle_flow_text(chat_id, tg_id, p, school, st, text):
        return True
    import bot_more
    return await bot_more.handle_flow_text(chat_id, tg_id, p, school, st, text)


async def handle_score_text(chat_id, tg_id, p, school, d, text):
    i = d["idx"]
    sid = d["students"][i]
    if _skip(text):
        return await cb_skip_grade(chat_id, None, tg_id, p, school, {"data": d})
    raw = text.replace(" ", "")
    try:
        if "/" in raw:
            sc, mx = raw.split("/", 1)
            score, maxs = float(sc), float(mx)
        else:
            score, maxs = float(raw), float(d.get("max", 100))
        if maxs <= 0 or score < 0 or score > maxs:
            raise ValueError
    except Exception:
        await send(chat_id, "أدخل درجة صحيحة مثل 88 أو 88/100، أو «تخطي».")
        return True
    await logic.add_grade(school, sid, d["subject_id"], d.get("term", "الفصل الأول"), d["exam_type"], score, maxs, p["id"])
    d["max"] = maxs
    d["idx"] += 1
    if d["idx"] >= len(d["students"]):
        await finish_grades(chat_id, None, tg_id, p, school)
    else:
        update_state(tg_id, "score", d)
        await prompt_score(chat_id, None, d)
    return True


# callbacks needed by flow (st_cls, g:skip, etc.) are routed through handle_callback prefix dispatch:
# add sc: prefix handling inside handle_callback via wrapper
