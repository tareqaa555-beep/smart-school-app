import json
import logging

import config as cfg
import db
import logic
import tg

log = logging.getLogger("smart.ui")


def btn(text, data=None, url=None, web_app=None):
    if web_app:
        return {"text": text, "web_app": {"url": web_app}}
    if url:
        return {"text": text, "url": url}
    return {"text": text, "callback_data": data}


def kb(rows):
    return {"inline_keyboard": rows}


def back(data="menu"):
    return btn("🔙 رجوع", data)


def get_state(tg_id):
    return db.q1("SELECT * FROM states WHERE tg_id=%s", (tg_id,))


def set_state(tg_id, flow, step="", data=None):
    db.x("INSERT INTO states(tg_id,flow,step,data,updated_at) VALUES(%s,%s,%s,%s::jsonb,now()) "
         "ON CONFLICT (tg_id) DO UPDATE SET flow=EXCLUDED.flow, step=EXCLUDED.step, data=EXCLUDED.data, updated_at=now()",
         (tg_id, flow, step, json.dumps(data or {}, ensure_ascii=False, default=str)))


def update_state(tg_id, step=None, data=None):
    s = get_state(tg_id)
    if not s:
        return None
    nd = data if data is not None else (s.get("data") or {})
    nstep = step if step is not None else s.get("step")
    db.x("UPDATE states SET step=%s, data=%s::jsonb, updated_at=now() WHERE tg_id=%s",
         (nstep, json.dumps(nd, ensure_ascii=False, default=str), tg_id))
    return {"flow": s["flow"], "step": nstep, "data": nd}


def clear_state(tg_id):
    db.x("DELETE FROM states WHERE tg_id=%s", (tg_id,))


def get_sess(key):
    r = db.q1("SELECT data FROM sessions WHERE key=%s", (key,))
    return r["data"] if r else None


def set_sess(key, data):
    db.x("INSERT INTO sessions(key,data,updated_at) VALUES(%s,%s::jsonb,now()) "
         "ON CONFLICT (key) DO UPDATE SET data=EXCLUDED.data, updated_at=now()",
         (key, json.dumps(data or {}, ensure_ascii=False, default=str)))


def del_sess(key):
    db.x("DELETE FROM sessions WHERE key=%s", (key,))


def ctx_of(person):
    """Returns (person, school) where person may be supervisor (school None)."""
    if not person:
        return None, None
    if person["role"] == "supervisor":
        acting = (person.get("meta") or {}).get("acting_school")
        if acting:
            mgr = db.q1("SELECT * FROM people WHERE school_id=%s AND role IN ('manager','deputy') AND active "
                        "ORDER BY (role='manager') DESC, id LIMIT 1", (acting,))
            sch = logic.get_school(acting)
            if mgr and sch:
                return mgr, logic.refreshed_school(sch)
        return person, None
    school = logic.refreshed_school(logic.get_school(person["school_id"]))
    return person, school


def is_manager(p):
    return p and p["role"] in ("manager", "deputy")


def role_label(role):
    return {"manager": "مدير المدرسة", "deputy": "وكيل المدرسة", "classsup": "مشرف فصل", "teacher": "معلم",
            "student": "طالب", "parent": "ولي أمر", "supervisor": "مشرف المنصة"}.get(role, role)


def _main_menu(person, school):
    """Returns (text, inline keyboard) for the person's main menu."""
    role = person["role"]
    if role == "supervisor":
        text = ("🛡 <b>لوحة مشرف المنصة — المدرسة الذكية</b>\nاختر ما تريد إدارته:")
        rows = [
            [btn("🏫 المدارس", "a:schools"), btn("💳 المدفوعات", "a:payments")],
            [btn("⚙️ الأسعار والحدود", "a:plans"), btn("📊 الإحصائيات", "a:stats")],
            [btn("🎟 توليد كود تجديد", "a:gen"), btn("📣 بث للمدارس", "a:bc")],
            [btn("🎟 أكواد التفعيل", "a:codes"), btn("🔎 بحث مدرسة", "a:find")],
            [btn("🧪 تجربة كمدرسة (مدير)", "a:try")],
            [btn("📈 لوحة المشرف", url=logic.dash_url(person["token"]))],
        ]
        return text, kb(rows)
    if role in ("manager", "deputy"):
        texts = [f"🏫 <b>{tg.esc(school['name'])}</b>", f"الحالة: {logic.status_text(school)}"]
        try:
            n_s = logic.count_students(school["id"])
            n_t = db.q1("SELECT count(*) c FROM people WHERE school_id=%s AND role='teacher' AND active", (school["id"],))["c"]
            n_c = db.q1("SELECT count(*) c FROM classes WHERE school_id=%s", (school["id"],))["c"]
            mx = logic.max_students(school)
            texts.append(f"الطلاب: {n_s}" + (f" / {mx}" if mx else " (بلا حد)") + f" • المعلمون: {n_t} • الصفوف: {n_c}")
        except Exception:
            pass
        text = "\n".join(texts)
        rows = [
            [btn("👨‍🎓 الطلاب", "m:students"), btn("👩‍🏫 المعلمون", "m:teachers")],
            [btn("📊 نظرة عامة", "mo:overview"), btn("📥 استيراد طلاب", "mo:import")],
            [btn("🏫 الصفوف", "m:classes"), btn("📚 المواد", "m:subjects")],
            [btn("🗓 الجدول", "m:tt"), btn("✅ الحضور", "att:pick")],
            [btn("📝 الدرجات", "g:pick"), btn("📖 الواجبات", "hw:pick")],
            [btn("📢 الإعلانات", "m:ann"), btn("💰 الرسوم", "m:fees")],
            [btn("🎮 الألعاب", "gm:list"), btn("📋 تحضير الدروس", "les:list")],
            [btn("🎓 الشهادات", "cert:list"), btn("📰 المركز الإعلامي", "media:list")],
            [btn("💼 الموارد البشرية", "hr:menu"), btn("✉️ الرسائل", "m:msgs")],
            [btn("📊 التقارير", "m:reports"), btn("👤 الفريق والصلاحيات", "m:team")],
            [btn("📥 بانتظار الاعتماد", "t:approvals")],
            [btn("🤖 المساعد الذكي", "ai:ask"), btn("💳 الاشتراك", "sub:view")],
            [btn("📈 لوحة الويب", url=logic.dash_url(person["token"]))],
        ]
        if role == "deputy":
            rows = [r for r in rows if not any(b.get("callback_data") in ("m:team", "sub:view") for b in r)]
            rows.append([btn("📈 لوحة الويب", url=logic.dash_url(person["token"]))])
        if cfg.ADMIN_TG and person.get("tg_id") == cfg.ADMIN_TG:
            rows.append([btn("🛡 لوحة المشرف", "a:menu")])
        return text, kb(rows)
    if role in ("teacher", "classsup"):
        text = f"👩‍🏫 <b>{tg.esc(person['name'])}</b>\n{tg.esc(school['name'])} — {role_label(role)}"
        rows = [
            [btn("🏫 صفوفي", "t:classes"), btn("✅ الحضور", "att:pick")],
            [btn("📝 الدرجات", "g:pick"), btn("📖 الواجبات", "hw:pick")],
            [btn("📢 إعلان", "ann:new"), btn("🗓 جدولي", "t:tt")],
            [btn("📋 تحضير الدروس", "les:list"), btn("🎮 الألعاب", "gm:list")],
            [btn("📰 المركز الإعلامي", "media:list"), btn("✉️ رسالة لولي أمر", "t:msg")],
            [btn("📊 تقرير صفي", "t:report"), btn("💼 الموارد البشرية", "hr:menu")],
            [btn("🤖 المساعد الذكي", "ai:ask"), btn("📈 لوحة الويب", url=logic.dash_url(person["token"]))],
        ]
        return text, kb(rows)
    if role == "student":
        text = f"🎒 <b>{tg.esc(person['name'])}</b>\n{tg.esc(school['name'])} — طالب"
        rows = [
            [btn("📅 حصص اليوم", "s:today"), btn("🗓 جدولي", "s:tt")],
            [btn("📝 درجاتي", "s:grades"), btn("📖 واجباتي", "s:hw")],
            [btn("✅ حضوري", "s:att"), btn("🎮 الألعاب", "gm:list")],
            [btn("🎓 شهاداتي", "cert:list"), btn("📰 المركز الإعلامي", "media:list")],
            [btn("✉️ رسالة للمدرسة", "s:msg")],
            [btn("🤖 مدرس ذكي", "ai:ask"), btn("📈 لوحة الويب", url=logic.dash_url(person["token"]))],
        ]
        return text, kb(rows)
    if role == "parent":
        kids = db.q("SELECT p.* FROM parent_students ps JOIN people p ON p.id=ps.student_id WHERE ps.parent_id=%s AND p.active ORDER BY p.name", (person["id"],))
        text = f"👨‍👩‍👧 <b>ولي الأمر — {tg.esc(person['name'])}</b>\n{tg.esc(school['name'])}\nأبناؤك: " + ("، ".join(k["name"] for k in kids) if kids else "لم يُربط بعد")
        rows = [
            [btn("🏠 الرئيسية", "p:home"), btn("✅ الحضور", "p:att")],
            [btn("📝 الدرجات", "p:grades"), btn("📖 الواجبات", "p:hw")],
            [btn("💰 الرسوم", "p:fees"), btn("📅 الجدول", "p:tt")],
            [btn("✉️ تواصل مع المدرسة", "p:msg"), btn("🎓 الشهادات", "cert:list")],
            [btn("📰 المركز الإعلامي", "media:list"), btn("📊 تقرير PDF", "p:report")],
            [btn("🤖 مساعد ذكي", "ai:ask"), btn("⚙️ حسابي", "p:acct")],
            [btn("📈 لوحة الويب", url=logic.dash_url(person["token"]))],
        ]
        if len(kids) > 1:
            rows.insert(0, [btn(f"👦 {k['name']}", f"p:child:{k['id']}") for k in kids[:3]])
        return text, kb(rows)
    return "مرحباً", kb([[btn("🏠 القائمة", "menu")]])



def main_menu(person, school):
    text, markup = _main_menu(person, school)
    try:
        markup["inline_keyboard"].append([btn("📱 التطبيق", web_app=logic.webapp_url())])
    except Exception:
        pass
    return text, markup

def active_child(person):
    kids = db.q("SELECT p.* FROM parent_students ps JOIN people p ON p.id=ps.student_id WHERE ps.parent_id=%s AND p.active ORDER BY p.name", (person["id"],))
    if not kids:
        return None, kids
    meta = person.get("meta") or {}
    cid = meta.get("child_id")
    for k in kids:
        if k["id"] == cid:
            return k, kids
    # default: first
    return kids[0], kids


async def show_menu(chat_id, person, school, edit_msg=None, prefix=None):
    text, markup = main_menu(person, school)
    if prefix:
        text = prefix + "\n\n" + text
    if edit_msg:
        res = await tg.edit_message(chat_id, edit_msg, text, markup)
        if not (res or {}).get("ok"):
            await tg.send_message(chat_id, text, markup)
        return res
    return await tg.send_message(chat_id, text, markup)
