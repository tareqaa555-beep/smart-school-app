"""Extra bot features: supervisor panel, games, lessons, certificates, media, HR, AI, approvals."""
import json
import logging
from datetime import date, timedelta

import config as cfg
import db
import logic
import reports
import tg
import ai
from botui import (btn, kb, back, get_state, set_state, update_state, clear_state, get_sess, set_sess, del_sess,
                   ctx_of, main_menu, show_menu, active_child, role_label, is_manager)

log = logging.getLogger("smart.extra")
BOT_USERNAME = "Almadrasahsmart_bot"
GAME_TPL = {"mcq": "اختيار من متعدد", "tf": "صح أم خطأ", "fill": "أكمل الفراغ",
            "match": "مطابقة", "memory": "بطاقات ذاكرة", "wheel": "عجلة الحظ"}
CERT_KINDS = ["تفوق دراسي", "حضور ممتاز", "شكر وتقدير", "مشاركة متميزة", "إتمام حفظ"]
MEDIA_KINDS = {"news": "خبر", "activity": "نشاط", "achievement": "إنجاز"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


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


def can_teach(p):
    return is_manager(p) or p["role"] in ("teacher", "classsup")


def my_classes(p, school):
    return logic.school_classes(school["id"]) if is_manager(p) else logic.teacher_classes(school["id"], p["id"])


def h(text):
    return str(text or "").strip()


def parse_date(s):
    s = h(s).replace("/", "-")
    try:
        y, m, d = [int(x) for x in s.split("-")]
        return date(y, m, d)
    except Exception:
        return None


# ============================================================ supervisor

async def cb_admin(cb, data, p, school, chat_id, msg_id, tg_id):
    if p["role"] != "supervisor":
        await send(chat_id, "هذه اللوحة لمشرف المنصة.")
        return True
    if data == "a:menu":
        await show_menu(chat_id, p, None, edit_msg=msg_id)
    elif data == "a:schools":
        rows = db.q("SELECT s.*, (SELECT count(*) FROM people p WHERE p.school_id=s.id AND p.role='student' AND p.active) st, "
                    "(SELECT count(*) FROM people p WHERE p.school_id=s.id AND p.role='teacher' AND p.active) tt FROM schools s ORDER BY s.id DESC LIMIT 40")
        st_label = {"trial": "تجربة", "active": "نشطة", "expired": "منتهية", "suspended": "موقوفة"}
        if not rows:
            await edit_or_send(chat_id, msg_id, "لا توجد مدارس بعد.", kb([[back("a:menu")]]))
            return True
        lines = ["🏫 <b>المدارس</b>"]
        btns = []
        for s in rows:
            st = logic.refreshed_school(s).get("status")
            lines.append(f"• <b>{esc(s['name'])}</b> — {logic.status_text(s)} — طلاب {s['st']} • معلمون {s['tt']}")
            btns.append([btn(f"{s['name']} ({st_label.get(st, st)})", f"a:sch:{s['id']}")])
        btns.append([back("a:menu")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data.startswith("a:sch:"):
        sid = int(data.split(":")[2])
        s = logic.get_school(sid)
        if not s:
            return True
        mgr = db.q1("SELECT * FROM people WHERE school_id=%s AND role='manager' ORDER BY id LIMIT 1", (sid,))
        n_s = logic.count_students(sid)
        n_pay = db.q1("SELECT count(*) c FROM payments WHERE school_id=%s AND status='pending'", (sid,))["c"]
        txt = (f"🏫 <b>{esc(s['name'])}</b>\nالكود: <code>{esc(s['code'])}</code>\nالمرحلة: {esc(s.get('stage') or '-')} • المدينة: {esc(s.get('city') or '-')}\n"
               f"الهاتف: {esc(s.get('phone') or '-')}\nالمدير: {esc(mgr['name'] if mgr else '-')} ({mgr['tg_id'] if mgr else '-'})\n"
               f"الحالة: {logic.status_text(s)}\nالباقة: {s.get('plan')} • الطلاب: {n_s}/{logic.max_students(s) or '∞'}\n"
               f"دفعات معلقة: {n_pay}\nأُنشئت: {s['created_at'].date()}")
        rows = [[btn("⏸ إيقاف مؤقت" if s["status"] != "suspended" else "▶️ إعادة تشغيل", f"a:susp:{sid}:{0 if s['status']=='suspended' else 1}")],
                [btn("🎁 تمديد التجربة 14 يوم", f"a:ext:{sid}"), btn("📅 +30 يوم اشتراك", f"a:add30:{sid}")],
                [btn("✉️ رسالة للمدير", f"a:msg:{sid}"), btn("🎟 كود تجديد", f"a:gen:school:{sid}")],
                [btn("⭐ عادية 30 يوم", f"a:xplan:regular:{sid}"), btn("💎 بريميوم 30 يوم", f"a:xplan:premium:{sid}")],
                [btn("↩️ المدارس", "a:schools"), back("a:menu")]]
        await edit_or_send(chat_id, msg_id, txt, kb(rows))
    elif data.startswith("a:susp:"):
        _, _, sid, v = data.split(":")
        sid = int(sid)
        new = "suspended" if v == "1" else "trial"
        db.x("UPDATE schools SET status=%s WHERE id=%s", (new, sid))
        s = logic.get_school(sid)
        if s.get("manager_tg"):
            await logic.notify(s["manager_tg"], "⏸ تم إيقاف مدرستك مؤقتاً. تواصل مع إدارة المنصة." if v == "1" else "✅ أُعيد تشغيل مدرستك. أهلاً بك.")
        await edit_or_send(chat_id, msg_id, "✅ تم التحديث.", kb([[btn("↩️ المدرسة", f"a:sch:{sid}")], back("a:menu")]))
    elif data.startswith("a:ext:"):
        sid = int(data.split(":")[2])
        s = logic.get_school(sid)
        base = max(s.get("trial_ends_at") or logic.now(), logic.now()) if s.get("plan") == "trial" else logic.now()
        db.x("UPDATE schools SET plan='trial', status='trial', trial_ends_at=%s WHERE id=%s", (base + timedelta(days=14), sid))
        await edit_or_send(chat_id, msg_id, "✅ مُددت التجربة 14 يوم.", kb([[btn("↩️ المدرسة", f"a:sch:{sid}")]]))
    elif data.startswith("a:add30:"):
        sid = int(data.split(":")[2])
        s = logic.get_school(sid)
        logic.extend_subscription(sid, "premium" if s.get("plan") == "premium" else "regular", 30)
        await edit_or_send(chat_id, msg_id, "✅ أُضيف 30 يوم اشتراك.", kb([[btn("↩️ المدرسة", f"a:sch:{sid}")]]))
    elif data.startswith("a:msg:"):
        sid = int(data.split(":")[2])
        set_state(tg_id, "a_msg", "text", {"school_id": sid})
        await edit_or_send(chat_id, msg_id, "اكتب الرسالة لمدير المدرسة:", kb([[btn("↩️ المدرسة", f"a:sch:{sid}")]]))
    elif data == "a:payments":
        rows = db.q("SELECT p.*, s.name school_name FROM payments p LEFT JOIN schools s ON s.id=p.school_id WHERE p.status='pending' ORDER BY p.id DESC LIMIT 25")
        if not rows:
            await edit_or_send(chat_id, msg_id, "💳 لا توجد دفعات معلقة.", kb([[back("a:menu")]]))
            return True
        lines = ["💳 <b>الدفعات المعلقة</b>"]
        btns = []
        for r in rows:
            lines.append(f"#{r['id']} — {esc(r.get('school_name') or '')} — {esc(r['title'])} — {float(r['amount']):g} ({r['method']})\nالمرجع: {esc(r.get('ref') or '-')}")
            btns.append([btn(f"✅ تأكيد #{r['id']}", f"pay:ok:{r['id']}"), btn(f"❌ رفض #{r['id']}", f"pay:no:{r['id']}")])
        btns.append([back("a:menu")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data == "a:plans":
        pl = db.plans()
        lines = ["⚙️ <b>الأسعار والحدود</b>"]
        btns = []
        for k in ("regular", "premium"):
            x = pl.get(k, {})
            lines.append(f"• {x.get('name', k)}: {x.get('price_yer')} ريال / {x.get('stars')} نجمة — حد الطلاب: {x.get('max_students') or 'بلا حد'}")
            btns.append([btn(f"💰 سعر {x.get('name', k)}", f"a:pe:{k}:price_yer"), btn(f"⭐ نجوم {x.get('name', k)}", f"a:pe:{k}:stars")])
            btns.append([btn(f"👥 حد طلاب {x.get('name', k)}", f"a:pe:{k}:max_students")])
        lines.append(f"\nأيام التجربة: {db.setting('trial_days', 14)} • حد طلاب التجربة: {db.setting('trial_max_students', 50)}")
        lines.append(f"المحفظة: {db.setting('wallet_number', '')}")
        btns.append([btn("🎁 أيام التجربة", "a:se:trial_days"), btn("👥 حد التجربة", "a:se:trial_max_students")])
        btns.append([btn("💳 رقم المحفظة", "a:se:wallet_number"), btn("⏱ الحصص اليومية", "a:se:periods")])
        btns.append([back("a:menu")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data.startswith("a:pe:"):
        _, _, plan, field = data.split(":")
        set_state(tg_id, "a_set", "value", {"plan": plan, "field": field})
        await edit_or_send(chat_id, msg_id, f"أرسل القيمة الجديدة لـ {field} ({plan}):", kb([[btn("↩️ الأسعار", "a:plans")]]))
    elif data.startswith("a:se:"):
        field = data.split(":")[2]
        set_state(tg_id, "a_set", "value", {"setting": field})
        await edit_or_send(chat_id, msg_id, f"أرسل القيمة الجديدة لـ {field}:", kb([[btn("↩️ الأسعار", "a:plans")]]))
    elif data == "a:stats":
        ns = db.q1("SELECT count(*) c FROM schools")["c"]
        act = db.q1("SELECT count(*) c FROM schools WHERE plan<>'trial' AND plan_expires_at>now() AND status<>'suspended'")["c"]
        tr = db.q1("SELECT count(*) c FROM schools WHERE plan='trial' AND trial_ends_at>now() AND status<>'suspended'")["c"]
        st = db.q1("SELECT count(*) c FROM people WHERE role='student' AND active")["c"]
        tc = db.q1("SELECT count(*) c FROM people WHERE role='teacher' AND active")["c"]
        rev = db.q1("SELECT coalesce(sum(amount),0) s FROM payments WHERE status='confirmed' AND kind='subscription'")["s"]
        pend = db.q1("SELECT count(*) c FROM payments WHERE status='pending'")["c"]
        g = db.q1("SELECT count(*) c FROM games")["c"]
        cert = db.q1("SELECT count(*) c FROM certificates")["c"]
        txt = (f"📊 <b>إحصائيات المنصة</b>\nالمدارس: {ns} (نشطة {act} • تجربة {tr})\nالطلاب: {st} • المعلمون: {tc}\n"
               f"إيراد الاشتراكات المؤكد: {float(rev):g} ريال\nدفعات معلقة: {pend}\nألعاب: {g} • شهادات: {cert}")
        await edit_or_send(chat_id, msg_id, txt, kb([[btn("📈 لوحة الويب", url=logic.dash_url(p["token"]))], [back("a:menu")]]))
    elif data.startswith("a:gen"):
        parts = data.split(":")
        if len(parts) >= 4 and parts[2] == "school":
            sid = int(parts[3])
            code = "SUB-" + logic.gen_code(3) + "-" + logic.gen_code(3)
            db.x("INSERT INTO invites(code,school_id,role,max_uses,meta,created_by) VALUES(%s,%s,'sub_code',1,%s::jsonb,%s)",
                 (code, sid, json.dumps({"plan": "regular", "days": 30}), p["id"]))
            await edit_or_send(chat_id, msg_id, f"🎟 كود تجديد 30 يوم (العادية) لمدرسة #{sid}:\n<code>{code}</code>",
                               kb([[btn("↩️ المدرسة", f"a:sch:{sid}")]]))
            return True
        rows = [[btn("عادية 30 يوم", "a:gen:plan:regular:30"), btn("بريميوم 30 يوم", "a:gen:plan:premium:30")],
                [btn("عادية 90 يوم", "a:gen:plan:regular:90"), btn("بريميوم 90 يوم", "a:gen:plan:premium:90")],
                [back("a:menu")]]
        await edit_or_send(chat_id, msg_id, "🎟 اختر نوع كود التجديد (كود عام لأي مدرسة تستخدمه مرة واحدة):", kb(rows))
    elif data.startswith("a:gen:plan:"):
        _, _, _, plan, days = data.split(":")
        code = "SUB-" + logic.gen_code(3) + "-" + logic.gen_code(3)
        db.x("INSERT INTO invites(code,school_id,role,max_uses,meta,created_by) VALUES(%s,NULL,'sub_code',1,%s::jsonb,%s)",
             (code, json.dumps({"plan": plan, "days": int(days)}), p["id"]))
        await edit_or_send(chat_id, msg_id, f"🎟 كود تجديد {logic.plan_info(plan)['name']} {days} يوم:\n<code>{code}</code>\nيرسله المدير من «الاشتراك ← كود تجديد».",
                           kb([[btn("🎟 كود آخر", "a:gen")], [back("a:menu")]]))
    elif data == "a:bc":
        set_state(tg_id, "a_bc", "text", {})
        await edit_or_send(chat_id, msg_id, "📣 اكتب نص البث لكل مديري المدارس:", kb([[back("a:menu")]]))
    else:
        return False
    return True


# ============================================================ manager extras: timetable, staff, approvals

async def cb_manager_extra(cb, data, p, school, chat_id, msg_id, tg_id):
    import bot as botmod
    if data.startswith("m:ttc:"):
        cid = int(data.split(":")[2])
        await botmod.show_timetable(chat_id, msg_id, p, school, cid)
        return True
    if data.startswith("m:ttauto:"):
        cid = int(data.split(":")[2])
        n = botmod.auto_generate_timetable(school)
        await notify_tg(chat_id, f"🤖 وُلّد الجدول ({n} حصة).")
        await botmod.show_timetable(chat_id, msg_id, p, school, cid)
        return True
    if data.startswith("m:staff:"):
        role = data.split(":")[2]
        if role not in ("deputy", "classsup") or not is_manager(p):
            return True
        set_state(tg_id, "add_staff", "name", {"role": role})
        await edit_or_send(chat_id, msg_id, f"اسم {role_label(role)}؟", kb([[back("menu")]]))
        return True
    if data == "t:approvals":
        await show_approvals(chat_id, msg_id, p, school)
        return True
    return False


async def show_approvals(chat_id, msg_id, p, school):
    les = db.q("SELECT l.*, pe.name teacher FROM lessons l LEFT JOIN people pe ON pe.id=l.by_id WHERE l.school_id=%s AND l.status='submitted' ORDER BY l.id DESC LIMIT 10", (school["id"],))
    gm = db.q("SELECT g.*, pe.name teacher FROM games g LEFT JOIN people pe ON pe.id=g.by_id WHERE g.school_id=%s AND g.status='draft' ORDER BY g.id DESC LIMIT 10", (school["id"],))
    lv = db.q("SELECT l.*, pe.name person FROM leaves l JOIN people pe ON pe.id=l.person_id WHERE l.school_id=%s AND l.status='pending' ORDER BY l.id DESC LIMIT 10", (school["id"],))
    lines = ["📥 <b>طلبات بانتظار الموافقة</b>",
             f"تحضير دروس: {len(les)} • ألعاب: {len(gm)} • إجازات: {len(lv)}"]
    btns = []
    for l in les:
        lines.append(f"📋 درس: {esc(l['title'])} — {esc(l.get('teacher') or '')}")
        btns.append([btn(f"✅ اعتماد الدرس: {l['title'][:20]}", f"les:appr:{l['id']}"), btn("↩️ إرجاع", f"les:ret:{l['id']}")])
    for g in gm:
        lines.append(f"🎮 لعبة: {esc(g['title'])} — {esc(g.get('teacher') or '')}")
        btns.append([btn(f"✅ اعتماد اللعبة: {g['title'][:20]}", f"gm:appr:{g['id']}"), btn("❌ رفض", f"gm:rej:{g['id']}")])
    for v in lv:
        lines.append(f"🏖 إجازة: {esc(v['person'])} — {v.get('from_date')} إلى {v.get('to_date')}")
        btns.append([btn(f"✅ موافقة #{v['id']}", f"hr:la:{v['id']}"), btn(f"❌ رفض #{v['id']}", f"hr:lr:{v['id']}")])
    btns.append([back("menu")])
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))


# ============================================================ games

def tpl_items(tpl, raw):
    """Normalize question list for play."""
    items = raw or []
    if tpl in ("mcq", "tf", "fill", "wheel"):
        return items
    return items


async def cb_games(cb, data, p, school, chat_id, msg_id, tg_id):
    role = p["role"]
    if data == "gm:list":
        if can_teach(p):
            rows = db.q("SELECT g.*, c.name class_name, s.name subject_name, pe.name teacher FROM games g "
                        "LEFT JOIN classes c ON c.id=g.class_id LEFT JOIN subjects s ON s.id=g.subject_id LEFT JOIN people pe ON pe.id=g.by_id "
                        "WHERE g.school_id=%s ORDER BY g.id DESC LIMIT 20", (school["id"],))
            st_lbl = {"draft": "مسودة", "submitted": "بانتظار الاعتماد", "approved": "معتمدة", "rejected": "مرفوضة"}
            lines = ["🎮 <b>الألعاب التعليمية</b>"]
            btns = []
            for g in rows:
                lines.append(f"• {esc(g['title'])} — {GAME_TPL.get(g['template'], g['template'])} — {esc(g.get('class_name') or '-')} — {st_lbl.get(g['status'], g['status'])}")
                btns.append([btn(f"{st_lbl.get(g['status'], g['status'])}: {g['title'][:24]}", f"gm:view:{g['id']}")])
            if not rows:
                lines.append("لا توجد ألعاب بعد.")
            btns.append([btn("➕ لعبة جديدة بالذكاء الاصطناعي", "gm:new")])
            btns.append([btn("✍️ إضافة سؤال يدوي", "gm:manual"), btn("📊 النتائج", "gm:results")])
            btns.append([btn("📥 طلبات الاعتماد", "t:approvals"), back("menu")])
            await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
        else:
            rows = db.q("SELECT g.*, s.name subject_name FROM games g LEFT JOIN subjects s ON s.id=g.subject_id "
                        "WHERE g.school_id=%s AND g.status='approved' ORDER BY g.id DESC LIMIT 20", (school["id"],))
            lines = ["🎮 <b>الألعاب التعليمية</b>\nاختر لعبة للعب:"]
            btns = [[btn(f"▶️ {g['title']} ({g.get('subject_name') or ''})", f"gm:play:{g['id']}")] for g in rows]
            if not rows:
                lines.append("لا توجد ألعاب معتمدة بعد.")
            btns.append([btn("🏆 المتصدرون", "gm:results"), back("menu")])
            await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data == "gm:new":
        if not can_teach(p):
            return True
        rows = [[btn(v, f"gm:tpl:{k}") for k, v in list(GAME_TPL.items())[i:i + 2]] for i in range(0, 6, 2)]
        rows.append([back("gm:list")])
        await edit_or_send(chat_id, msg_id, "🎮 <b>لعبة جديدة</b>\nاختر القالب:", kb(rows))
    elif data.startswith("gm:tpl:"):
        if not can_teach(p):
            return True
        tpl = data.split(":")[2]
        cls = my_classes(p, school)
        if not cls:
            await edit_or_send(chat_id, msg_id, "لا توجد صفوف مسندة إليك.", kb([[back("gm:list")]]))
            return True
        rows = [[btn(c["name"], f"gm:cls:{tpl}:{c['id']}")] for c in cls] + [[back("gm:list")]]
        await edit_or_send(chat_id, msg_id, "اختر الصف:", kb(rows))
    elif data.startswith("gm:cls:"):
        _, _, tpl, cid = data.split(":")
        subs = logic.school_subjects(school["id"])
        rows = [[btn(s["name"], f"gm:sub:{tpl}:{cid}:{s['id']}")] for s in subs] + [[back("gm:list")]]
        await edit_or_send(chat_id, msg_id, "اختر المادة:", kb(rows))
    elif data.startswith("gm:sub:"):
        _, _, tpl, cid, sid = data.split(":")
        set_state(tg_id, "gm_topic", "topic", {"template": tpl, "class_id": int(cid), "subject_id": int(sid)})
        sub = db.q1("SELECT name FROM subjects WHERE id=%s", (int(sid),))
        await edit_or_send(chat_id, msg_id, f"📚 موضوع الدرس في مادة {esc(sub['name'] if sub else '')}؟\n(مثل: جمع الكسور، الخلية النباتية)", kb([[back("gm:list")]]))
    elif data.startswith("gm:view:"):
        gid = int(data.split(":")[2])
        g = db.q1("SELECT g.*, c.name class_name, s.name subject_name FROM games g LEFT JOIN classes c ON c.id=g.class_id LEFT JOIN subjects s ON s.id=g.subject_id WHERE g.id=%s AND g.school_id=%s", (gid, school["id"]))
        if not g:
            return True
        items = g.get("payload") or []
        lines = [f"🎮 <b>{esc(g['title'])}</b>", f"القالب: {GAME_TPL.get(g['template'], g['template'])} • {esc(g.get('class_name') or '-')} • {esc(g.get('subject_name') or '')}",
                 f"عدد الأسئلة: {len(items)} • الحالة: {g['status']}"]
        for i, it in enumerate(items[:5], 1):
            if g["template"] in ("match", "memory"):
                lines.append(f"{i}. {esc(it.get('l'))} ⇄ {esc(it.get('r'))}")
            elif g["template"] == "mcq":
                lines.append(f"{i}. {esc(it.get('q'))}\n" + " / ".join(esc(o) for o in (it.get("o") or []))[:150])
            else:
                lines.append(f"{i}. {esc(it.get('q'))} ← {esc(it.get('a'))}")
        btns = []
        if is_manager(p) or (can_teach(p) and g.get("by_id") == p["id"]):
            if g["status"] in ("draft", "submitted"):
                if is_manager(p):
                    btns.append([btn("✅ اعتماد", f"gm:appr:{gid}"), btn("❌ رفض", f"gm:rej:{gid}")])
                else:
                    btns.append([btn("📤 إرسال للاعتماد", f"gm:subm:{gid}")])
            btns.append([btn("➕ إضافة سؤال يدوي", f"gm:addq:{gid}"), btn("▶️ تجربة", f"gm:play:{gid}")])
            btns.append([btn("🗑 حذف", f"gm:del:{gid}")])
            if is_manager(p):
                if g["status"] == "approved":
                    btns.append([btn("⏸ إيقاف اللعبة (مسودة)", f"mo:gstat:draft:{gid}")])
                else:
                    btns.append([btn("✅ نشر اللعبة للطلاب", f"mo:gstat:approved:{gid}")])
        btns.append([btn("📊 النتائج", f"gm:res:{gid}")])
        btns.append([back("gm:list")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data.startswith("gm:subm:"):
        gid = int(data.split(":")[2])
        db.x("UPDATE games SET status='submitted' WHERE id=%s AND school_id=%s", (gid, school["id"]))
        g = db.q1("SELECT * FROM games WHERE id=%s", (gid,))
        await notify_tg(school["manager_tg"], f"🎮 لعبة بانتظار الاعتماد: <b>{esc(g['title'])}</b> من {esc(p['name'])}",
                        kb([[btn("✅ اعتماد", f"gm:appr:{gid}"), btn("❌ رفض", f"gm:rej:{gid}")]]))
        await edit_or_send(chat_id, msg_id, "✅ أُرسلت للاعتماد.", kb([[btn("↩️ اللعبة", f"gm:view:{gid}")]]))
    elif data.startswith("gm:appr:") or data.startswith("gm:rej:"):
        if not is_manager(p):
            return True
        gid = int(data.split(":")[2])
        st = "approved" if ":appr:" in data else "rejected"
        g = db.x("UPDATE games SET status=%s, approved_by=%s WHERE id=%s AND school_id=%s RETURNING *", (st, p["id"], gid, school["id"]))
        if g:
            if g.get("by_id"):
                t = logic.get_person(g["by_id"])
                if t and t.get("tg_id"):
                    await notify(t["tg_id"], f"{'✅ اعتُمدت' if st == 'approved' else '❌ رُفضت'} لعبتك <b>{esc(g['title'])}</b>.")
            if st == "approved":
                await notify_class_games(school, g, p)
        await edit_or_send(chat_id, msg_id, "✅ تم.", kb([[btn("↩️ اللعبة", f"gm:view:{gid}"), back("gm:list")]]))
    elif data.startswith("gm:del:"):
        gid = int(data.split(":")[2])
        if can_teach(p):
            db.x("DELETE FROM games WHERE id=%s AND school_id=%s AND (by_id=%s OR %s)", (gid, school["id"], p["id"], is_manager(p)))
        await edit_or_send(chat_id, msg_id, "🗑 حُذفت.", kb([[back("gm:list")]]))
    elif data.startswith("gm:addq:"):
        gid = int(data.split(":")[2])
        g = db.q1("SELECT * FROM games WHERE id=%s AND school_id=%s", (gid, school["id"]))
        if not g:
            return True
        set_state(tg_id, "gm_addq", "item", {"game_id": gid, "template": g["template"]})
        await edit_or_send(chat_id, msg_id, "✍️ " + manual_hint(g["template"]), kb([[btn("✅ إنهاء", f"gm:view:{gid}")]]))
    elif data == "gm:manual":
        if not can_teach(p):
            return True
        set_state(tg_id, "gm_manual", "title", {})
        await edit_or_send(chat_id, msg_id, "✍️ عنوان اللعبة:", kb([[back("gm:list")]]))
    elif data.startswith("gm:mtpl:"):
        tpl = data.split(":")[2]
        st = get_state(tg_id)
        if not st or st.get("flow") != "gm_manual":
            await edit_or_send(chat_id, msg_id, "انتهت الجلسة.", kb([[back("gm:list")]]))
            return True
        title = (st.get("data") or {}).get("title") or "لعبة"
        g = db.x("INSERT INTO games(school_id,title,template,payload,status,by_id) VALUES(%s,%s,%s,'[]'::jsonb,%s,%s) RETURNING *",
                 (school["id"], title, tpl, "approved" if is_manager(p) else "submitted", p["id"]))
        set_state(tg_id, "gm_addq", "item", {"game_id": g["id"], "template": tpl})
        await edit_or_send(chat_id, msg_id, f"✍️ {manual_hint(tpl)}", kb([[btn("✅ إنهاء", f"gm:view:{g['id']}")]]))
    elif data == "gm:results":
        await show_leaderboard(chat_id, msg_id, school, None)
    elif data.startswith("gm:res:"):
        gid = int(data.split(":")[2])
        await show_leaderboard(chat_id, msg_id, school, gid)
    elif data.startswith("gm:play:"):
        gid = int(data.split(":")[2])
        await start_play(chat_id, msg_id, p, school, gid)
    elif data.startswith("gm:ans:") or data in ("gm:show", "gm:gr", "gm:gw", "gm:next"):
        await play_step(chat_id, msg_id, p, school, data)
    else:
        return False
    return True


def manual_hint(tpl):
    return {
        "mcq": "أرسل السؤال بهذا الشكل:\nالسؤال | خيار1 | خيار2 | خيار3 | خيار4 | رقم الصحيح (1-4)",
        "tf": "أرسل: العبارة | صح أو خطأ",
        "fill": "أرسل: الجملة فيها ___ | الإجابة",
        "match": "أرسل: العنصر | المطابق",
        "memory": "أرسل: الوجه الأول | الوجه المطابق",
        "wheel": "أرسل: السؤال | الإجابة",
    }.get(tpl, "أرسل العنصر.")


def parse_manual_item(tpl, text):
    parts = [h(x) for x in text.replace("؛", "|").split("|")]
    if tpl == "mcq":
        if len(parts) < 4:
            return None, "تحتاج: السؤال | خيار1 | خيار2 | خيار3 | خيار4 | رقم الصحيح"
        q = parts[0]
        if len(parts) >= 6 and parts[-1].isdigit():
            opts, ai_ = parts[1:-1], int(parts[-1]) - 1
        else:
            opts, ai_ = parts[1:], 0
        if not (0 <= ai_ < len(opts)):
            return None, "رقم الصحيح غير صالح."
        return {"q": q, "o": opts, "a": ai_}, None
    if tpl == "tf":
        if len(parts) < 2:
            return None, "أرسل: العبارة | صح أو خطأ"
        v = parts[1].lower() in ("صح", "true", "صحيح", "نعم", "1")
        return {"q": parts[0], "a": v}, None
    if tpl in ("fill", "wheel"):
        if len(parts) < 2:
            return None, "أرسل: السؤال/الجملة | الإجابة"
        return {"q": parts[0], "a": parts[1]}, None
    if len(parts) < 2:
        return None, "أرسل: العنصر | المطابق"
    return {"l": parts[0], "r": parts[1]}, None


def build_steps(game):
    tpl = game.get("template") or "mcq"
    items = game.get("payload") or []
    steps = []
    if tpl == "mcq":
        for it in items:
            steps.append({"q": it.get("q", ""), "opts": it.get("o") or [], "a": int(it.get("a", 0)), "show": False})
    elif tpl == "tf":
        for it in items:
            a = it.get("a")
            if isinstance(a, str):
                a = a.lower() in ("true", "صح", "صحيح", "1", "نعم")
            steps.append({"q": it.get("q", ""), "opts": ["صح", "خطأ"], "a": 0 if a else 1, "show": False})
    elif tpl in ("fill", "wheel"):
        for it in items:
            steps.append({"q": it.get("q", ""), "opts": None, "a": it.get("a", ""), "show": True})
    else:  # match / memory
        rights = [it.get("r", "") for it in items]
        uniq = []
        for r in rights:
            if r not in uniq:
                uniq.append(r)
        for it in items:
            opts = uniq[:6]
            if it.get("r") not in opts:
                continue
            steps.append({"q": f"أي مما يلي يطابق: {it.get('l', '')}؟", "opts": opts, "a": opts.index(it.get("r")), "show": False})
    return steps


async def start_play(chat_id, msg_id, p, school, gid):
    g = db.q1("SELECT * FROM games WHERE id=%s AND school_id=%s", (gid, school["id"]))
    if not g:
        return
    if not (is_manager(p) or can_teach(p) or g["status"] == "approved"):
        await edit_or_send(chat_id, msg_id, "اللعبة غير معتمدة للعب بعد.", kb([[back("gm:list")]]))
        return
    steps = build_steps(g)
    if not steps:
        await edit_or_send(chat_id, msg_id, "اللعبة بلا أسئلة.", kb([[back("gm:list")]]))
        return
    sess = {"gid": gid, "steps": steps, "i": 0, "score": 0, "max": len(steps)}
    set_sess(f"gp:{p['tg_id']}", sess)
    await render_play(chat_id, msg_id, p, g, sess)


async def render_play(chat_id, msg_id, p, g, sess):
    i = sess["i"]
    if i >= len(sess["steps"]):
        await finish_play(chat_id, msg_id, p, g, sess)
        return
    s = sess["steps"][i]
    head = f"🎮 <b>{esc(g['title'])}</b> — سؤال {i + 1}/{len(sess['steps'])}"
    if s["opts"] is None:
        txt = f"{head}\n\n{s['q']}"
        await edit_or_send(chat_id, msg_id, txt, kb([[btn("🔍 أظهر الإجابة", "gm:show")], [btn("⏹ إنهاء", "gm:next")]]))
    else:
        txt = f"{head}\n\n{s['q']}"
        rows = []
        row = []
        for j, o in enumerate(s["opts"]):
            row.append(btn(str(o)[:30], f"gm:ans:{j}"))
            if len(row) == 2:
                rows.append(row); row = []
        if row:
            rows.append(row)
        await edit_or_send(chat_id, msg_id, txt, kb(rows))


async def play_step(chat_id, msg_id, p, school, data):
    sess = get_sess(f"gp:{p['tg_id']}")
    if not sess:
        await edit_or_send(chat_id, msg_id, "انتهت الجلسة.", kb([[btn("🎮 الألعاب", "gm:list")]]))
        return
    g = db.q1("SELECT * FROM games WHERE id=%s", (sess["gid"],))
    s = sess["steps"][sess["i"]] if sess["i"] < len(sess["steps"]) else None
    if not s:
        await finish_play(chat_id, msg_id, p, g, sess)
        return
    if data.startswith("gm:ans:"):
        j = int(data.split(":")[2])
        ok = (j == s["a"])
        if ok:
            sess["score"] += 1
        sess["i"] += 1
        set_sess(f"gp:{p['tg_id']}", sess)
        await tg.send_message(chat_id, f"{'✅ إجابة صحيحة!' if ok else '❌ خطأ — الصحيح: ' + esc(str(s['opts'][s['a']] if isinstance(s['a'], int) and s['opts'] and s['a'] < len(s['opts']) else s['a']))}")
        await render_play(chat_id, msg_id, p, g, sess)
    elif data == "gm:show":
        await tg.send_message(chat_id, f"💡 الإجابة: <b>{esc(str(s['a']))}</b>")
        await edit_or_send(chat_id, msg_id, f"{s['q']}\nهل أجبت صحيحاً؟", kb([[btn("✅ نعم", "gm:gr"), btn("❌ لا", "gm:gw")]]))
    elif data in ("gm:gr", "gm:gw"):
        if data == "gm:gr":
            sess["score"] += 1
        sess["i"] += 1
        set_sess(f"gp:{p['tg_id']}", sess)
        await render_play(chat_id, msg_id, p, g, sess)
    elif data == "gm:next":
        sess["i"] = len(sess["steps"])
        await finish_play(chat_id, msg_id, p, g, sess)


async def finish_play(chat_id, msg_id, p, g, sess):
    del_sess(f"gp:{p['tg_id']}")
    sc, mx = sess["score"], sess["max"]
    att = 1
    if p["role"] in ("student", "parent"):
        prev = db.q1("SELECT count(*) c FROM game_results WHERE game_id=%s AND student_id=%s", (g["id"], p["id"]))
        att = int(prev["c"]) + 1
        db.x("INSERT INTO game_results(game_id,student_id,score,max_score,attempt) VALUES(%s,%s,%s,%s,%s)", (g["id"], p["id"], sc, mx, att))
    pct = round(sc * 100 / mx) if mx else 0
    emoji = "🏆" if pct >= 80 else ("👍" if pct >= 50 else "💪")
    await edit_or_send(chat_id, msg_id, f"{emoji} <b>نتيجتك في {esc(g['title'])}</b>\n{sc} من {mx} ({pct}%)",
                       kb([[btn("🔁 إعادة", f"gm:play:{g['id']}")], [btn("🏆 المتصدرون", "gm:results")], [btn("🎮 الألعاب", "gm:list")], [back("menu")]]))


async def show_leaderboard(chat_id, msg_id, school, gid):
    if gid:
        rows = db.q("SELECT gr.*, pe.name FROM game_results gr LEFT JOIN people pe ON pe.id=gr.student_id WHERE gr.game_id=%s ORDER BY gr.score DESC, gr.at LIMIT 10", (gid,))
    else:
        rows = db.q("SELECT gr.*, pe.name, g.title FROM game_results gr LEFT JOIN people pe ON pe.id=gr.student_id JOIN games g ON g.id=gr.game_id "
                    "WHERE g.school_id=%s ORDER BY gr.score DESC, gr.at DESC LIMIT 10", (school["id"],))
    lines = ["🏆 <b>المتصدرون</b>"]
    for i, r in enumerate(rows, 1):
        lines.append(f"{i}. {esc(r.get('name') or '')} — {float(r['score']):g}/{float(r['max_score']):g}" + (f" — {esc(r.get('title') or '')}" if r.get("title") else ""))
    if not rows:
        lines.append("لا نتائج بعد.")
    await edit_or_send(chat_id, msg_id, "\n".join(lines), kb([[back("gm:list")]]))


async def notify_tg(tg_id, text, markup=None):
    if tg_id:
        try:
            await tg.send_message(tg_id, text, markup)
        except Exception as e:
            log.warning("notify_tg: %s", e)


async def notify_class_games(school, g, p):
    if not g.get("class_id"):
        return
    txt = f"🎮 <b>{esc(school['name'])}</b>\nلعبة جديدة معتمدة: <b>{esc(g['title'])}</b> — العب الآن!"
    for s in logic.class_students(g["class_id"]):
        if s.get("tg_id"):
            await notify_tg(s["tg_id"], txt, kb([[btn("▶️ العب", f"gm:play:{g['id']}")]]))


# ============================================================ lessons

async def cb_lessons(cb, data, p, school, chat_id, msg_id, tg_id):
    if data == "les:list":
        if can_teach(p):
            if is_manager(p):
                rows = db.q("SELECT l.*, c.name class_name, s.name subject_name, pe.name teacher FROM lessons l LEFT JOIN classes c ON c.id=l.class_id "
                            "LEFT JOIN subjects s ON s.id=l.subject_id LEFT JOIN people pe ON pe.id=l.by_id WHERE l.school_id=%s ORDER BY l.id DESC LIMIT 20", (school["id"],))
            else:
                rows = db.q("SELECT l.*, c.name class_name, s.name subject_name, pe.name teacher FROM lessons l LEFT JOIN classes c ON c.id=l.class_id "
                            "LEFT JOIN subjects s ON s.id=l.subject_id LEFT JOIN people pe ON pe.id=l.by_id WHERE l.school_id=%s AND l.by_id=%s ORDER BY l.id DESC LIMIT 20", (school["id"], p["id"]))
            st_lbl = {"draft": "مسودة", "submitted": "بانتظار الاعتماد", "approved": "معتمد", "returned": "مُعاد للمراجعة"}
            lines = ["📋 <b>تحضير الدروس</b>"]
            btns = []
            for l in rows:
                lines.append(f"• {esc(l['title'])} — {esc(l.get('subject_name') or '')} — {esc(l.get('class_name') or '')} — {st_lbl.get(l['status'], l['status'])}")
                btns.append([btn(f"{esc(l['title'][:26])} ({st_lbl.get(l['status'], l['status'])})", f"les:view:{l['id']}")])
            if not rows:
                lines.append("لا توجد دروس بعد.")
            btns.append([btn("➕ تحضير درس جديد", "les:new")])
            if is_manager(p):
                btns.append([btn("📥 طلبات الاعتماد", "t:approvals")])
            btns.append([back("menu")])
            await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
        else:
            rows = db.q("SELECT l.*, s.name subject_name FROM lessons l LEFT JOIN subjects s ON s.id=l.subject_id WHERE l.school_id=%s AND l.status='approved' ORDER BY l.id DESC LIMIT 20", (school["id"],))
            lines = ["📋 <b>الدروس المعتمدة</b>"]
            btns = [[btn(esc(l["title"][:28]), f"les:view:{l['id']}")] for l in rows]
            if not rows:
                lines.append("لا توجد دروس معتمدة بعد.")
            btns.append([back("menu")])
            await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data == "les:new":
        if not can_teach(p):
            return True
        cls = my_classes(p, school)
        if not cls:
            await edit_or_send(chat_id, msg_id, "لا توجد صفوف مسندة إليك.", kb([[back("les:list")]]))
            return True
        await edit_or_send(chat_id, msg_id, "اختر الصف:", kb([[btn(c["name"], f"les:cls:{c['id']}")] for c in cls] + [[back("les:list")]]))
    elif data.startswith("les:cls:"):
        cid = int(data.split(":")[2])
        subs = logic.school_subjects(school["id"])
        await edit_or_send(chat_id, msg_id, "اختر المادة:", kb([[btn(s["name"], f"les:sub:{cid}:{s['id']}")] for s in subs] + [[back("les:list")]]))
    elif data.startswith("les:sub:"):
        _, _, cid, sid = data.split(":")
        set_state(tg_id, "les_new", "title", {"class_id": int(cid), "subject_id": int(sid)})
        await edit_or_send(chat_id, msg_id, "📋 عنوان الدرس:", kb([[back("les:list")]]))
    elif data.startswith("les:view:"):
        lid = int(data.split(":")[2])
        l = db.q1("SELECT l.*, c.name class_name, s.name subject_name, pe.name teacher FROM lessons l LEFT JOIN classes c ON c.id=l.class_id "
                  "LEFT JOIN subjects s ON s.id=l.subject_id LEFT JOIN people pe ON pe.id=l.by_id WHERE l.id=%s AND l.school_id=%s", (lid, school["id"]))
        if not l:
            return True
        txt = (f"📋 <b>{esc(l['title'])}</b>\n{esc(l.get('subject_name') or '')} — {esc(l.get('class_name') or '')} — {esc(l.get('teacher') or '')}\n"
               f"الحالة: {l['status']}\n\n{esc((l.get('body') or '')[:3500])}" + (f"\n\nملاحظة: {esc(l['note'])}" if l.get("note") else ""))
        btns = []
        if is_manager(p) and l["status"] == "submitted":
            btns.append([btn("✅ اعتماد", f"les:appr:{lid}"), btn("↩️ إرجاع لملاحظة", f"les:ret:{lid}")])
        if can_teach(p) and (l["status"] in ("approved", "draft", "returned")):
            btns.append([btn("🎮 تحويل إلى لعبة بالذكاء الاصطناعي", f"les:togame:{lid}")])
        if l["status"] == "submitted" and l.get("by_id") == p["id"]:
            pass
        btns.append([back("les:list")])
        await edit_or_send(chat_id, msg_id, txt, kb(btns))
    elif data.startswith("les:appr:"):
        if not is_manager(p):
            return True
        lid = int(data.split(":")[2])
        l = db.x("UPDATE lessons SET status='approved', approved_by=%s WHERE id=%s AND school_id=%s RETURNING *", (p["id"], lid, school["id"]))
        if l:
            await notify_teacher_of_lesson(school, l, "✅ اعتُمد تحضير درسك")
            await tg.send_message(chat_id, "✅ اعتُمد الدرس.")
            await cb_lessons(cb, f"les:view:{lid}", p, school, chat_id, msg_id, tg_id)
    elif data.startswith("les:ret:"):
        if not is_manager(p):
            return True
        lid = int(data.split(":")[2])
        set_state(tg_id, "les_ret", "note", {"lesson_id": lid})
        await edit_or_send(chat_id, msg_id, "اكتب ملاحظتك للمعلم:", kb([[btn("↩️ الدرس", f"les:view:{lid}")]]))
    elif data.startswith("les:togame:"):
        if not can_teach(p):
            return True
        lid = int(data.split(":")[2])
        rows = [[btn(v, f"les:tg:{k}:{lid}") for k, v in list(GAME_TPL.items())[i:i + 2]] for i in range(0, 6, 2)]
        rows.append([back("les:list")])
        await edit_or_send(chat_id, msg_id, "🎮 اختر قالب اللعبة:", kb(rows))
    elif data.startswith("les:tg:"):
        _, _, tpl, lid = data.split(":")
        lid = int(lid)
        l = db.q1("SELECT * FROM lessons WHERE id=%s AND school_id=%s", (lid, school["id"]))
        if not l:
            return True
        sub = db.q1("SELECT name FROM subjects WHERE id=%s", (l.get("subject_id"),)) if l.get("subject_id") else None
        await edit_or_send(chat_id, msg_id, "🤖 جاري توليد الأسئلة بالذكاء الاصطناعي...")
        items = await ai.generate_questions(sub["name"] if sub else "عام", l["title"] + " — " + (l.get("body") or "")[:300], tpl, 5)
        if not items:
            await edit_or_send(chat_id, msg_id, "تعذر توليد الأسئلة (المساعد الذكي غير متاح).", kb([[back("les:list")]]))
            return True
        g = db.x("INSERT INTO games(school_id,class_id,subject_id,title,template,payload,status,by_id) VALUES(%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING *",
                 (school["id"], l.get("class_id"), l.get("subject_id"), l["title"], tpl, json.dumps(items, ensure_ascii=False), "submitted" if not is_manager(p) else "approved", p["id"]))
        db.x("UPDATE lessons SET status='approved' WHERE id=%s AND status IN ('draft','returned')", (lid,))
        await edit_or_send(chat_id, msg_id, f"✅ أُنشئت اللعبة <b>{esc(g['title'])}</b> ({len(items)} أسئلة).", kb([[btn("🎮 عرض اللعبة", f"gm:view:{g['id']}")], [back("les:list")]]))
    else:
        return False
    return True


async def notify_teacher_of_lesson(school, l, head):
    if l.get("by_id"):
        t = logic.get_person(l["by_id"])
        if t and t.get("tg_id"):
            await notify_tg(t["tg_id"], f"{head}: <b>{esc(l['title'])}</b>" + (f"\nملاحظة: {esc(l.get('note') or '')}" if l.get("note") else ""))


# ============================================================ certificates

async def cb_certs(cb, data, p, school, chat_id, msg_id, tg_id):
    role = p["role"]
    if data == "cert:list":
        if is_manager(p):
            rows = db.q("SELECT c.*, pe.name student FROM certificates c LEFT JOIN people pe ON pe.id=c.student_id WHERE c.school_id=%s ORDER BY c.id DESC LIMIT 20", (school["id"],))
            lines = ["🎓 <b>الشهادات</b>"]
            btns = []
            for c in rows:
                lines.append(f"• #{c['id']} {esc(c['title'])} — {esc(c.get('student') or '')} — {c.get('serial')}" + (" (ملغاة)" if c.get("revoked") else ""))
                btns.append([btn(f"📄 {c['title'][:20]} — {esc(c.get('student') or '')[:14]}", f"cert:view:{c['id']}")])
            if not rows:
                lines.append("لا توجد شهادات بعد.")
            btns.append([btn("➕ إصدار شهادة", "cert:new"), btn("🔎 التحقق من شهادة", "mo:certverify")])
            btns.append([back("menu")])
            await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
        else:
            sid = p["id"] if role == "student" else (active_child(p)[0] or {}).get("id")
            rows = db.q("SELECT * FROM certificates WHERE school_id=%s AND student_id=%s AND revoked=false ORDER BY id DESC LIMIT 20", (school["id"], sid or 0))
            lines = ["🎓 <b>شهاداتي</b>"]
            btns = [[btn(f"📄 {c['title']}", f"cert:pdf:{c['id']}")] for c in rows]
            if not rows:
                lines.append("لا توجد شهادات بعد.")
            btns.append([back("menu")])
            await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data == "cert:new":
        if not is_manager(p):
            return True
        cls = logic.school_classes(school["id"])
        rows = [[btn(c["name"], f"cert:cls:{c['id']}")] for c in cls] + [[back("cert:list")]]
        await edit_or_send(chat_id, msg_id, "اختر الصف:", kb(rows))
    elif data.startswith("cert:cls:"):
        cid = int(data.split(":")[2])
        studs = logic.class_students(cid)
        rows = [[btn(s["name"], f"cert:stu:{s['id']}")] for s in studs[:30]] + [[back("cert:new")]]
        await edit_or_send(chat_id, msg_id, "اختر الطالب:", kb(rows))
    elif data.startswith("cert:stu:"):
        sid = int(data.split(":")[2])
        rows = [[btn(k, f"cert:kind:{sid}:{i}")] for i, k in enumerate(CERT_KINDS)] + [[back("cert:new")]]
        await edit_or_send(chat_id, msg_id, "نوع الشهادة:", kb(rows))
    elif data.startswith("cert:kind:"):
        _, _, sid, i = data.split(":")
        sid, i = int(sid), int(i)
        set_state(tg_id, "cert_title", "title", {"student_id": sid, "kind": CERT_KINDS[i]})
        await edit_or_send(chat_id, msg_id, f"عنوان الشهادة (أو - للافتراضي: {CERT_KINDS[i]})؟", kb([[back("cert:list")]]))
    elif data.startswith("cert:view:"):
        cid = int(data.split(":")[2])
        c = db.q1("SELECT c.*, pe.name student FROM certificates c LEFT JOIN people pe ON pe.id=c.student_id WHERE c.id=%s AND c.school_id=%s", (cid, school["id"]))
        if not c:
            return True
        link = f"{cfg.APP_BASE}/verify/{c['token']}"
        txt = (f"🎓 <b>{esc(c['title'])}</b>\nالطالب: {esc(c.get('student') or '')}\nالتسلسل: {c['serial']}\n"
               f"أُصدرت: {c['issued_at'].date()}\nرابط التحقق: {link}" + ("\n⚠️ ملغاة" if c.get("revoked") else ""))
        btns = [[btn("📄 PDF", f"cert:pdf:{cid}"), btn("🌐 رابط التحقق", url=link)], [btn("📤 إرسال لولي الأمر", f"cert:send:{cid}")]]
        if not c.get("revoked") and is_manager(p):
            btns.append([btn("🗑 إلغاء الشهادة", f"cert:rev:{cid}")])
        btns.append([back("cert:list")])
        await edit_or_send(chat_id, msg_id, txt, kb(btns))
    elif data.startswith("cert:pdf:"):
        cid = int(data.split(":")[2])
        await send_cert_pdf(chat_id, cid, school, msg_id)
    elif data.startswith("cert:send:"):
        cid = int(data.split(":")[2])
        c = db.q1("SELECT * FROM certificates WHERE id=%s AND school_id=%s", (cid, school["id"]))
        if c:
            pdf, fname = cert_file(c, school)
            for g in logic.student_parents(c["student_id"]):
                if g.get("tg_id"):
                    await tg.send_document(g["tg_id"], pdf, fname, f"🎓 شهادة {esc(c['title'])}", mime="application/pdf")
            await send(chat_id, "📤 أُرسلت الشهادة لأولياء الأمور.")
    elif data.startswith("cert:rev:"):
        if is_manager(p):
            cid = int(data.split(":")[2])
            db.x("UPDATE certificates SET revoked=true WHERE id=%s AND school_id=%s", (cid, school["id"]))
            await edit_or_send(chat_id, msg_id, "🗑 أُلغيت الشهادة (رابط التحقق سيُظهر ملغاة).", kb([[back("cert:list")]]))
    else:
        return False
    return True


def cert_file(c, school):
    student = logic.get_person(c["student_id"]) or {"name": ""}
    link = f"{cfg.APP_BASE}/verify/{c['token']}"
    pdf = reports.cert_pdf(school, student, c, link)
    return pdf, f"certificate-{c['serial']}.pdf"


async def send_cert_pdf(chat_id, cid, school, msg_id=None):
    c = db.q1("SELECT * FROM certificates WHERE id=%s AND school_id=%s", (cid, school["id"]))
    if not c:
        return
    if c.get("revoked"):
        await tg.send_message(chat_id, "⚠️ الشهادة ملغاة ولا يُصدر لها PDF.")
        return
    pdf, fname = cert_file(c, school)
    await tg.send_document(chat_id, pdf, fname, f"🎓 {esc(c['title'])}", mime="application/pdf")


async def issue_certificate(school, student_id, kind, title, by_id):
    serial = f"{date.today().year}-{logic.gen_code(4)}"
    token = logic.new_token()[:16].replace("-", "").replace("_", "")
    while db.q1("SELECT 1 FROM certificates WHERE token=%s", (token,)):
        token = logic.new_token()[:16]
    c = db.x("INSERT INTO certificates(school_id,student_id,kind,title,serial,token,issued_by) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",
             (school["id"], student_id, kind, title or kind, serial, token, by_id))
    return c


# ============================================================ media

async def cb_media(cb, data, p, school, chat_id, msg_id, tg_id):
    if data == "media:list":
        rows = db.q("SELECT m.*, c.name class_name FROM media_posts m LEFT JOIN classes c ON c.id=m.class_id WHERE m.school_id=%s ORDER BY m.id DESC LIMIT 10", (school["id"],))
        lines = ["📰 <b>المركز الإعلامي</b>"]
        btns = []
        for m in rows:
            lbl = MEDIA_KINDS.get(m["kind"], m["kind"])
            lines.append(f"• [{lbl}] <b>{esc(m['title'])}</b> — {esc((m['body'] or '')[:120])}")
            btns.append([btn(f"{lbl}: {m['title'][:28]}", f"media:view:{m['id']}")])
        if not rows:
            lines.append("لا توجد منشورات بعد.")
        if can_teach(p):
            btns.append([btn("➕ منشور جديد", "media:new")])
        btns.append([back("menu")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data == "media:new":
        if not can_teach(p):
            return True
        rows = [[btn(v, f"media:kind:{k}") for k, v in MEDIA_KINDS.items()], [back("media:list")]]
        await edit_or_send(chat_id, msg_id, "نوع المنشور:", kb(rows))
    elif data.startswith("media:kind:"):
        kind = data.split(":")[2]
        cls = logic.school_classes(school["id"])
        rows = [[btn("كل المدرسة", f"media:cls:{kind}:0")]] + [[btn(c["name"], f"media:cls:{kind}:{c['id']}")] for c in cls] + [[back("media:list")]]
        await edit_or_send(chat_id, msg_id, "لمن المنشور؟", kb(rows))
    elif data.startswith("media:cls:"):
        _, _, kind, cid = data.split(":")
        set_state(tg_id, "media_new", "title", {"kind": kind, "class_id": int(cid) or None})
        await edit_or_send(chat_id, msg_id, "عنوان المنشور:", kb([[back("media:list")]]))
    elif data.startswith("media:view:"):
        mid = int(data.split(":")[2])
        m = db.q1("SELECT m.*, c.name class_name FROM media_posts m LEFT JOIN classes c ON c.id=m.class_id WHERE m.id=%s AND m.school_id=%s", (mid, school["id"]))
        if not m:
            return True
        txt = f"[{MEDIA_KINDS.get(m['kind'], m['kind'])}] <b>{esc(m['title'])}</b>\n{esc(m.get('class_name') or 'كل المدرسة')} — {m['created_at'].date()}\n\n{esc(m['body'])}"
        await edit_or_send(chat_id, msg_id, txt, kb([[btn("🗑 حذف المنشور", f"mo:mdel:{mid}")], [back("media:list")]]))
    else:
        return False
    return True


# ============================================================ HR

async def cb_hr(cb, data, p, school, chat_id, msg_id, tg_id):
    role = p["role"]
    if data == "hr:menu":
        today = logic.today()
        mine = db.q1("SELECT * FROM hr_attendance WHERE person_id=%s AND date=%s", (p["id"], today))
        lines = ["💼 <b>الموارد البشرية</b>"]
        btns = []
        if role in ("teacher", "classsup", "manager", "deputy"):
            stt = "لم تسجل حضورك اليوم"
            if mine:
                stt = f"حضور {mine['check_in'].strftime('%H:%M') if mine.get('check_in') else '-'} / انصراف {mine['check_out'].strftime('%H:%M') if mine.get('check_out') else '-'}"
            lines.append(f"تسجيلك اليوم: {stt}")
            btns.append([btn("🟢 تسجيل حضور", "hr:in"), btn("🔴 تسجيل انصراف", "hr:out")])
            btns.append([btn("🏖 طلب إجازة", "hr:leave")])
            my_l = db.q("SELECT * FROM leaves WHERE person_id=%s ORDER BY id DESC LIMIT 5", (p["id"],))
            for l in my_l:
                lines.append(f"• إجازة {l['from_date']} إلى {l['to_date']} — {l['status']}")
        if is_manager(p):
            pend = db.q1("SELECT count(*) c FROM leaves WHERE school_id=%s AND status='pending'", (school["id"],))["c"]
            lines.append(f"طلبات إجازة معلقة: {pend}")
            btns.append([btn("📥 طلبات الإجازات", "hr:leaves"), btn("🕒 حضور اليوم", "hr:att")])
            btns.append([btn("💰 الرواتب", "hr:pay"), btn("👥 الموظفون", "hr:staff")])
            pz = db.q("SELECT pr.*, pe.name FROM payrolls pr JOIN people pe ON pe.id=pr.person_id WHERE pr.school_id=%s ORDER BY pr.id DESC LIMIT 5", (school["id"],))
            for z in pz:
                lines.append(f"• راتب {esc(z['name'])} — {esc(z.get('month') or '')} — صافي {float(z['net']):g} ({z['status']})")
        btns.append([back("menu")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data == "hr:in":
        r = db.x("INSERT INTO hr_attendance(school_id,person_id,date,check_in) VALUES(%s,%s,%s,now()) "
                 "ON CONFLICT (person_id,date) DO UPDATE SET check_in=COALESCE(hr_attendance.check_in, now()) RETURNING *", (school["id"], p["id"], logic.today()))
        await edit_or_send(chat_id, msg_id, f"🟢 سُجل حضورك {logic.now().strftime('%H:%M')} (UTC).", kb([[btn("↩️ الموارد البشرية", "hr:menu")]]))
    elif data == "hr:out":
        db.x("INSERT INTO hr_attendance(school_id,person_id,date,check_out) VALUES(%s,%s,%s,now()) "
             "ON CONFLICT (person_id,date) DO UPDATE SET check_out=now() RETURNING *", (school["id"], p["id"], logic.today()))
        await edit_or_send(chat_id, msg_id, f"🔴 سُجل انصرافك {logic.now().strftime('%H:%M')} (UTC).", kb([[btn("↩️ الموارد البشرية", "hr:menu")]]))
    elif data == "hr:leave":
        set_state(tg_id, "hr_leave", "info", {})
        await edit_or_send(chat_id, msg_id, "🏖 أرسل تفاصيل الإجازة بسطر واحد:\nمن تاريخ إلى تاريخ — النوع — السبب\nمثال: 2026-12-28 2026-12-30 سنوية ظرف سفر", kb([[btn("↩️ الموارد البشرية", "hr:menu")]]))
    elif data == "hr:leaves":
        if not is_manager(p):
            return True
        rows = db.q("SELECT l.*, pe.name FROM leaves l JOIN people pe ON pe.id=l.person_id WHERE l.school_id=%s ORDER BY (l.status='pending') DESC, l.id DESC LIMIT 12", (school["id"],))
        lines = ["📥 <b>طلبات الإجازات</b>"]
        btns = []
        for l in rows:
            lines.append(f"#{l['id']} {esc(l['name'])} — {l['from_date']} إلى {l['to_date']} — {esc(l.get('kind') or '')} — {l['status']}\n{esc(l.get('reason') or '')}")
            if l["status"] == "pending":
                btns.append([btn(f"✅ موافقة #{l['id']}", f"hr:la:{l['id']}"), btn(f"❌ رفض #{l['id']}", f"hr:lr:{l['id']}")])
        btns.append([back("hr:menu")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data.startswith("hr:la:") or data.startswith("hr:lr:"):
        if not is_manager(p):
            return True
        lid = int(data.split(":")[2])
        st = "approved" if ":la:" in data else "rejected"
        l = db.x("UPDATE leaves SET status=%s, decided_by=%s WHERE id=%s AND school_id=%s RETURNING *", (st, p["id"], lid, school["id"]))
        if l:
            per = logic.get_person(l["person_id"])
            if per and per.get("tg_id"):
                await notify_tg(per["tg_id"], f"{'✅ وُوفق على' if st == 'approved' else '❌ رُفض'} طلب إجازتك {l['from_date']} إلى {l['to_date']}.")
        await tg.send_message(chat_id, "✅ تم.")
        await cb_hr(cb, "hr:leaves", p, school, chat_id, msg_id, tg_id)
    elif data == "hr:att":
        if not is_manager(p):
            return True
        rows = db.q("SELECT p.name, p.role, h.check_in, h.check_out FROM people p LEFT JOIN hr_attendance h ON h.person_id=p.id AND h.date=%s "
                    "WHERE p.school_id=%s AND p.role IN ('teacher','classsup','deputy','manager') AND p.active ORDER BY p.name", (logic.today(), school["id"]))
        lines = [f"🕒 <b>حضور الموظفين — {logic.today()}</b>"]
        for r in rows:
            stt = "لم يسجل" if not r.get("check_in") else f"حضور {r['check_in'].strftime('%H:%M')} / انصراف {r['check_out'].strftime('%H:%M') if r.get('check_out') else '-'}"
            lines.append(f"• {esc(r['name'])} — {stt}")
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb([[back("hr:menu")]]))
    elif data == "hr:staff":
        if not is_manager(p):
            return True
        rows = db.q("SELECT p.* FROM people p WHERE p.school_id=%s AND p.role IN ('teacher','classsup','deputy','manager') AND p.active ORDER BY p.name", (school["id"],))
        lines = ["👥 <b>الموظفون</b>"]
        btns = []
        for r in rows:
            last = db.q1("SELECT * FROM payrolls WHERE person_id=%s ORDER BY id DESC LIMIT 1", (r["id"],))
            lines.append(f"• {esc(r['name'])} — {role_label(r['role'])}" + (f" — آخر راتب {float(last['net']):g}" if last else ""))
            btns.append([btn(f"💰 راتب {r['name'][:22]}", f"hr:pay:{r['id']}")])
        btns.append([back("hr:menu")])
        await edit_or_send(chat_id, msg_id, "\n".join(lines), kb(btns))
    elif data == "hr:pay":
        if not is_manager(p):
            return True
        rows = db.q("SELECT p.* FROM people p WHERE p.school_id=%s AND p.role IN ('teacher','classsup','deputy','manager') AND p.active ORDER BY p.name", (school["id"],))
        rows_kb = [[btn(f"💰 {r['name']}", f"hr:pay:{r['id']}")] for r in rows] + [[back("hr:menu")]]
        await edit_or_send(chat_id, msg_id, "اختر الموظف لإعداد الراتب:", kb(rows_kb))
    elif data.startswith("hr:pay:"):
        if not is_manager(p):
            return True
        pid = int(data.split(":")[2])
        per = logic.get_person(pid)
        if not per or per["school_id"] != school["id"]:
            return True
        last = db.q1("SELECT * FROM payrolls WHERE person_id=%s ORDER BY id DESC LIMIT 1", (pid,))
        month = logic.now().strftime("%Y-%m")
        set_state(tg_id, "hr_pay", "basic", {"person_id": pid, "month": month})
        await edit_or_send(chat_id, msg_id,
                           f"💰 <b>راتب {esc(per['name'])}</b> — {month}\nأرسل: الأساسي | البدلات | المكافأة | السلف | الخصومات\nمثال: 80000 | 10000 | 0 | 0 | 0\n(أو أرسل الأساسي فقط)",
                           kb([[btn("↩️ الموارد البشرية", "hr:menu")]]))
    else:
        return False
    return True


# ============================================================ AI assistant

def ai_context(person, school):
    role = person["role"]
    if role == "supervisor" or not school:
        ns = db.q1("SELECT count(*) c FROM schools")["c"]
        st = db.q1("SELECT count(*) c FROM people WHERE role='student' AND active")["c"]
        return f"أنت مشرف منصة المدرسة الذكية. عدد المدارس {ns}، الطلاب {st}."
    lines = [f"المدرسة: {school['name']} — الحالة: {logic.status_text(school)}"]
    if role in ("manager", "deputy"):
        lines.append(f"الطلاب: {logic.count_students(school['id'])}، المعلمون: {db.q1('SELECT count(*) c FROM people WHERE school_id=%s AND role=%s AND active', (school['id'],'teacher'))['c']}، الصفوف: {db.q1('SELECT count(*) c FROM classes WHERE school_id=%s', (school['id'],))['c']}")
        f = db.q1("SELECT coalesce(sum(amount),0) t, coalesce(sum(paid),0) p FROM fees WHERE school_id=%s", (school["id"],))
        lines.append(f"الرسوم: إجمالي {float(f['t']):g}، محصّل {float(f['p']):g}")
        for c in logic.school_classes(school["id"])[:10]:
            lines.append(f"صف {c['name']}: {c['students']} طالب")
    elif role in ("teacher", "classsup"):
        for c in logic.teacher_classes(school["id"], person["id"])[:5]:
            lines.append(f"صف {c['name']}: {db.q1('SELECT count(*) c FROM class_students WHERE class_id=%s', (c['id'],))['c']} طالب")
    elif role == "student":
        sid = person["id"]
        avg = db.q1("SELECT round(avg(score/max_score*100),1) a FROM grades WHERE student_id=%s AND max_score>0", (sid,))
        cls = logic.student_class(sid)
        lines.append(f"الطالب: {person['name']} — الصف: {cls['name'] if cls else '-'} — المعدل: {avg['a'] if avg else '-'}%")
    elif role == "parent":
        child, _ = active_child(person)
        if child:
            avg = db.q1("SELECT round(avg(score/max_score*100),1) a FROM grades WHERE student_id=%s AND max_score>0", (child["id"],))
            cls = logic.student_class(child["id"])
            lines.append(f"الابن: {child['name']} — الصف: {cls['name'] if cls else '-'} — المعدل: {avg['a'] if avg else '-'}%")
            lines.append(f"آخر درجات: " + "، ".join(f"{g['subject_name']} {float(g['score']):g}" for g in db.q("SELECT g.score, s.name subject_name FROM grades g JOIN subjects s ON s.id=g.subject_id WHERE g.student_id=%s ORDER BY g.id DESC LIMIT 5", (child["id"],))))
    return "\n".join(lines)


async def cb_ai(cb, data, p, school, chat_id, msg_id, tg_id):
    if data == "ai:ask":
        set_state(tg_id, "ai", "q", {})
        await edit_or_send(chat_id, msg_id, "🤖 <b>المساعد الذكي</b>\nاكتب سؤالك (أو أرسل /start للخروج).", kb([[back("menu")]]))
        return True
    return False


async def handle_ai_text(chat_id, tg_id, p, school, text):
    clear_state(tg_id)
    if text.startswith("/"):
        return False
    if not ai.enabled():
        await notify_tg(chat_id, "المساعد الذكي غير مفعّل حالياً (مفتاح Gemini غير مضبوط).")
        return True
    await notify_tg(chat_id, "🤖 جاري التفكير...")
    ctx = ai_context(p, school)
    ans = await ai.tutor(text, ctx, p["role"])
    db.x("INSERT INTO ai_log(school_id,person_id,role,prompt,ok) VALUES(%s,%s,%s,%s,%s)",
         (school["id"] if school else None, p["id"], p["role"], text[:500], bool(ans)))
    if not ans:
        await notify_tg(chat_id, "تعذر الاتصال بالمساعد الذكي الآن. حاول لاحقاً.")
    else:
        await tg.send_message(chat_id, "🤖 " + ans[:4000], kb([[btn("❓ سؤال آخر", "ai:ask")], [back("menu")]]))
    return True


# ============================================================ text flows

async def handle_flow_text(chat_id, tg_id, p, school, st, text):
    flow, step, d = st["flow"], st.get("step"), (st.get("data") or {})
    text = h(text)
    if flow == "a_bc":
        clear_state(tg_id)
        n = 0
        for m in db.q("SELECT DISTINCT tg_id FROM people WHERE role='manager' AND tg_id IS NOT NULL AND active"):
            await notify_tg(m["tg_id"], "📣 <b>رسالة من إدارة المنصة</b>\n" + esc(text))
            n += 1
        await send(chat_id, f"✅ أُرسل البث لـ {n} مدير مدرسة.", kb([[back("a:menu")]]))
        return True
    if flow == "a_msg":
        clear_state(tg_id)
        s = logic.get_school(d.get("school_id"))
        if s and s.get("manager_tg"):
            await notify_tg(s["manager_tg"], "✉️ <b>رسالة من إدارة المنصة</b>\n" + esc(text))
        await send(chat_id, "✅ أُرسلت الرسالة.", kb([[btn("↩️ المدرسة", f"a:sch:{d.get('school_id')}")]]))
        return True
    if flow == "a_set":
        clear_state(tg_id)
        if d.get("plan"):
            pl = db.plans()
            plan = d["plan"]; field = d["field"]
            try:
                val = float(text.replace(",", "")) if field != "max_students" else int(float(text))
                if field == "max_students":
                    val = int(val)
                elif val.is_integer():
                    val = int(val)
            except Exception:
                await send(chat_id, "أرسل رقماً صحيحاً.", kb([[btn("↩️ الأسعار", "a:plans")]]))
                set_state(tg_id, "a_set", "value", d)
                return True
            pl.setdefault(plan, {})[field] = val
            db.set_setting("plans", pl)
            await send(chat_id, f"✅ حُدّث {field} لخطة {plan} إلى {val}.", kb([[btn("↩️ الأسعار", "a:plans")], back("a:menu")]))
        else:
            key = d.get("setting")
            try:
                val = text if key == "wallet_number" else int(float(text.replace(",", "")))
            except Exception:
                await send(chat_id, "أرسل رقماً صحيحاً.")
                set_state(tg_id, "a_set", "value", d)
                return True
            db.set_setting(key, val)
            await send(chat_id, f"✅ حُدّث {key} إلى {val}.", kb([[btn("↩️ الأسعار", "a:plans")], back("a:menu")]))
        return True
    if flow == "gm_topic":
        clear_state(tg_id)
        tpl, cid, sid = d.get("template", "mcq"), d.get("class_id"), d.get("subject_id")
        sub = db.q1("SELECT name FROM subjects WHERE id=%s", (sid,)) if sid else None
        await send(chat_id, "🤖 جاري توليد الأسئلة بالذكاء الاصطناعي...")
        items = await ai.generate_questions(sub["name"] if sub else "عام", text, tpl, 5)
        if not items:
            await send(chat_id, "⚠️ تعذر التوليد الآلي (المساعد الذكي غير متاح أو الرد غير صالح).\nأضف الأسئلة يدوياً.",
                       kb([[btn("➕ إضافة سؤال يدوي", "gm:manual")], [back("gm:list")]]))
            return True
        title = f"{sub['name'] if sub else 'عام'}: {text[:40]}"
        g = db.x("INSERT INTO games(school_id,class_id,subject_id,title,template,payload,status,by_id) VALUES(%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING *",
                 (school["id"], cid, sid, title, tpl, json.dumps(items, ensure_ascii=False), "approved" if is_manager(p) else "submitted", p["id"]))
        if is_manager(p):
            await notify_class_games(school, g, p)
        else:
            await notify_tg(school.get("manager_tg"), f"🎮 لعبة جديدة بانتظار الاعتماد: <b>{esc(title)}</b> من {esc(p['name'])}",
                            kb([[btn("✅ اعتماد", f"gm:appr:{g['id']}"), btn("❌ رفض", f"gm:rej:{g['id']}")]]))
        await send(chat_id, f"✅ أُنشئت اللعبة <b>{esc(title)}</b> ({len(items)} أسئلة) — {'معتمدة وجاهزة' if is_manager(p) else 'بانتظار اعتماد المدير'}.",
                   kb([[btn("🎮 عرض اللعبة", f"gm:view:{g['id']}")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "gm_manual":
        if step == "title":
            d["title"] = text
            set_state(tg_id, flow, "template", d)
            rows = [[btn(v, f"gm:mtpl:{k}") for k, v in list(GAME_TPL.items())[i:i + 2]] for i in range(0, 6, 2)]
            await send(chat_id, "اختر القالب:", kb(rows))
        return True
    if flow == "gm_addq":
        tpl, gid = d.get("template"), d.get("game_id")
        item, err = parse_manual_item(tpl, text)
        if err:
            await send(chat_id, "⚠️ " + err + "\n" + manual_hint(tpl), kb([[btn("✅ إنهاء", f"gm:view:{gid}")]]))
            return True
        g = db.q1("SELECT * FROM games WHERE id=%s AND school_id=%s", (gid, school["id"]))
        if not g:
            clear_state(tg_id)
            return True
        if step != "item":
            set_state(tg_id, "gm_addq", "item", d)
        cur = db.q1("SELECT payload FROM games WHERE id=%s", (gid,))
        items = cur["payload"] or []
        items.append(item)
        db.x("UPDATE games SET payload=%s::jsonb, status=%s WHERE id=%s", (json.dumps(items, ensure_ascii=False), "approved" if is_manager(p) else "submitted", gid))
        await send(chat_id, f"✅ أُضيف السؤال ({len(items)}). أرسل سؤالاً آخر أو اضغط إنهاء.", kb([[btn("✅ إنهاء", f"gm:view:{gid}")]]))
        return True
    if flow == "les_new":
        if step == "title":
            d["title"] = text
            set_state(tg_id, flow, "body", d)
            await send(chat_id, "اكتب نص التحضير: الأهداف، الأنشطة، التقييم، الواجب (أو أرسل - وإنهاء لاحقاً)", kb([[back("les:list")]]))
        elif step == "body":
            body = "" if text in ("-", "تخطي") else text
            l = db.x("INSERT INTO lessons(school_id,class_id,subject_id,title,body,status,by_id) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                     (school["id"], d.get("class_id"), d.get("subject_id"), d["title"], body, "submitted", p["id"]))
            clear_state(tg_id)
            if is_manager(p):
                db.x("UPDATE lessons SET status='approved', approved_by=%s WHERE id=%s", (p["id"], l["id"]))
                await send(chat_id, "✅ حُفظ الدرس واعتُمد (لأنك المدير).",
                           kb([[btn("🎮 تحويله للعبة", f"les:togame:{l['id']}"), btn("📋 الدروس", "les:list")], [btn("🏠 القائمة", "menu")]]))
            else:
                await notify_tg(school.get("manager_tg"), f"📋 تحضير درس بانتظار الاعتماد: <b>{esc(d['title'])}</b> من {esc(p['name'])}",
                                kb([[btn("✅ اعتماد", f"les:appr:{l['id']}"), btn("↩️ إرجاع", f"les:ret:{l['id']}")]]))
                await send(chat_id, "✅ أُرسل التحضير لمدير المدرسة للاعتماد.",
                           kb([[btn("📋 الدروس", "les:list")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "les_ret":
        clear_state(tg_id)
        lid = d.get("lesson_id")
        l = db.x("UPDATE lessons SET status='returned', note=%s WHERE id=%s AND school_id=%s RETURNING *", (text, lid, school["id"]))
        if l:
            await notify_teacher_of_lesson(school, l, "↩️ أُعيد تحضير درسك للمراجعة")
        await send(chat_id, "✅ أُعيد للمعلم مع ملاحظتك.", kb([[btn("↩️ الدرس", f"les:view:{lid}")]]))
        return True
    if flow == "cert_title":
        clear_state(tg_id)
        title = None if text in ("-", "تخطي", "بدون") else text
        c = await issue_certificate(school, d["student_id"], d.get("kind") or "تفوق دراسي", title or d.get("kind") or "تفوق دراسي", p["id"])
        s = logic.get_person(d["student_id"])
        await send(chat_id, f"🎓 أُصدرت الشهادة <b>{esc(c['title'])}</b> للطالب {esc(s['name'] if s else '')} — {c['serial']}.\nرابط التحقق: {cfg.APP_BASE}/verify/{c['token']}")
        try:
            pdf, fname = cert_file(c, school)
            await tg.send_document(chat_id, pdf, fname, "🎓 " + esc(c["title"]), mime="application/pdf")
        except Exception as e:
            log.warning("cert pdf: %s", e)
        return True
    if flow == "media_new":
        if step == "title":
            d["title"] = text
            set_state(tg_id, flow, "body", d)
            await send(chat_id, "نص المنشور؟", kb([[back("media:list")]]))
        elif step == "body":
            m = db.x("INSERT INTO media_posts(school_id,kind,title,body,class_id,by_id) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *",
                     (school["id"], d.get("kind", "news"), d["title"], text, d.get("class_id"), p["id"]))
            clear_state(tg_id)
            txt = f"📰 <b>{esc(school['name'])}</b> — [{MEDIA_KINDS.get(d.get('kind'), '')}] <b>{esc(d['title'])}</b>\n{esc(text[:800])}"
            if d.get("class_id"):
                for s in logic.class_students(d["class_id"]):
                    await notify_student_guardians(s["id"], txt)
            else:
                await logic.notify_roles(school["id"], ["teacher", "student", "parent"], txt)
            await send(chat_id, "✅ نُشر في المركز الإعلامي وأُرسل للجمهور.", kb([[btn("📰 المركز الإعلامي", "media:list")], [btn("🏠 القائمة", "menu")]]))
        return True
    if flow == "hr_leave":
        clear_state(tg_id)
        parts = text.replace("—", "-").split("-", 1)
        toks = text.split()
        frm = to = None
        kind = "إجازة"
        reason = text
        try:
            # find two dates in text
            import re as _re
            dates = _re.findall(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", text)
            if len(dates) >= 2:
                frm, to = parse_date(dates[0]), parse_date(dates[1])
                rest = text
                for dt in dates:
                    rest = rest.replace(dt, " ", 1)
                rest = rest.strip(" -—")
                rp = [x for x in rest.split("—", 1)]
                if len(rp) >= 2:
                    kind, reason = rp[0].strip() or kind, rp[1].strip()
                else:
                    reason = rest or ""
        except Exception:
            pass
        if not frm or not to or to < frm:
            await send(chat_id, "⚠️ لم أفهم التاريخين. أرسل هكذا:\n2026-12-28 2026-12-30 — سنوية — السبب")
            set_state(tg_id, "hr_leave", "info", {})
            return True
        l = db.x("INSERT INTO leaves(school_id,person_id,kind,from_date,to_date,reason,status) VALUES(%s,%s,%s,%s,%s,%s,'pending') RETURNING *",
                 (school["id"], p["id"], kind, frm, to, reason))
        await notify_tg(school.get("manager_tg"), f"🏖 طلب إجازة من {esc(p['name'])}: {frm} إلى {to} — {esc(kind)}\n{esc(reason)}",
                        kb([[btn("✅ موافقة", f"hr:la:{l['id']}"), btn("❌ رفض", f"hr:lr:{l['id']}")]]))
        await send(chat_id, "✅ أُرسل طلب الإجازة للمدير.", kb([[btn("↩️ الموارد البشرية", "hr:menu")]]))
        return True
    if flow == "hr_pay":
        clear_state(tg_id)
        per = logic.get_person(d.get("person_id"))
        if not per:
            return True
        vals = [x.strip() for x in text.replace("،", "|").replace("/", "|").split("|")]
        try:
            nums = [float(v.replace(",", "")) for v in vals if v != ""]
            while len(nums) < 5:
                nums.append(0.0)
            basic, allow, bonus, adv, ded = nums[:5]
        except Exception:
            await send(chat_id, "⚠️ أرسل أرقاماً: الأساسي | البدلات | المكافأة | السلف | الخصومات")
            set_state(tg_id, "hr_pay", "basic", d)
            return True
        net = basic + allow + bonus - adv - ded
        z = db.x("INSERT INTO payrolls(school_id,person_id,month,basic,allowances,bonus,advance,deductions,net,status) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'issued') RETURNING *",
                 (school["id"], per["id"], d.get("month") or logic.now().strftime("%Y-%m"), basic, allow, bonus, adv, ded, net))
        if per.get("tg_id"):
            await notify_tg(per["tg_id"], f"💰 <b>قسيمة راتب — {esc(school['name'])}</b>\nالشهر: {z['month']}\nالأساسي: {basic:g}\nالبدلات: {allow:g}\nالمكافأة: {bonus:g}\nالسلف: {adv:g}\nالخصومات: {ded:g}\n<b>الصافي: {net:g} ريال</b>")
        await send(chat_id, f"✅ سُجل راتب {esc(per['name'])} — الصافي {net:g} ريال وأُرسلت القسيمة له.",
                   kb([[btn("💰 الرواتب", "hr:pay"), btn("↩️ الموارد البشرية", "hr:menu")]]))
        return True
    if flow == "ai":
        return await handle_ai_text(chat_id, tg_id, p, school, text)
    return False


# ============================================================ callback router

async def handle_callback(cb, data, p, school):
    chat_id = cb["message"]["chat"]["id"]
    msg_id = cb["message"].get("message_id")
    tg_id = cb["from"]["id"]
    if data.startswith("a:"):
        return await cb_admin(cb, data, p, school, chat_id, msg_id, tg_id)
    if p["role"] == "supervisor" or not school:
        if data == "menu":
            await show_menu(chat_id, p, None, edit_msg=msg_id)
        return True
    if data.startswith("m:ttc:") or data.startswith("m:ttauto:") or data.startswith("m:staff:") or data == "t:approvals":
        return await cb_manager_extra(cb, data, p, school, chat_id, msg_id, tg_id)
    if data.startswith("gm:"):
        return await cb_games(cb, data, p, school, chat_id, msg_id, tg_id)
    if data.startswith("les:"):
        return await cb_lessons(cb, data, p, school, chat_id, msg_id, tg_id)
    if data.startswith("cert:"):
        return await cb_certs(cb, data, p, school, chat_id, msg_id, tg_id)
    if data.startswith("media:"):
        return await cb_media(cb, data, p, school, chat_id, msg_id, tg_id)
    if data.startswith("hr:"):
        return await cb_hr(cb, data, p, school, chat_id, msg_id, tg_id)
    if data.startswith("ai:"):
        return await cb_ai(cb, data, p, school, chat_id, msg_id, tg_id)
    if data.startswith("gm_mtpl:"):
        return True
    return False
