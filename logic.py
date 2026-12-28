import json
import logging
import secrets
from datetime import datetime, timedelta, timezone, date

import config as cfg
import db
import tg

log = logging.getLogger("smart.logic")

ALNUM = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def gen_code(n=6):
    return "".join(secrets.choice(ALNUM) for _ in range(n))


def new_token():
    return secrets.token_urlsafe(24)


def now():
    return datetime.now(timezone.utc)


def today():
    return datetime.now(timezone.utc).date()


def ensure_supervisor():
    r = db.q1("SELECT * FROM people WHERE role='supervisor' ORDER BY id LIMIT 1")
    if r:
        if not r.get("token"):
            r = db.x("UPDATE people SET token=%s WHERE id=%s RETURNING *", (new_token(), r["id"]))
        return r
    return db.x("INSERT INTO people(school_id,role,name,tg_id,token,code) VALUES(NULL,'supervisor',%s,%s,%s,%s) RETURNING *",
                ("مشرف المنصة", cfg.ADMIN_TG, new_token(), "SUP-" + gen_code(4)))


def get_school(sid):
    return db.q1("SELECT * FROM schools WHERE id=%s", (sid,))


def get_person(pid):
    return db.q1("SELECT * FROM people WHERE id=%s", (pid,))


def person_by_token(token):
    if not token:
        return None
    return db.q1("SELECT * FROM people WHERE token=%s AND active=TRUE", (token,))


def person_by_tg(tg_id):
    return db.q1("SELECT * FROM people WHERE tg_id=%s AND active=TRUE ORDER BY (role='supervisor') DESC, id LIMIT 1",
                 (tg_id,))


def refreshed_school(school):
    if not school:
        return school
    st = effective_status(school)
    if school.get("status") != st:
        db.x("UPDATE schools SET status=%s WHERE id=%s", (st, school["id"]))
        school = dict(school, status=st)
    return school


def effective_status(school):
    if school.get("status") == "suspended":
        return "suspended"
    n = now()
    if school.get("plan") == "trial":
        te = school.get("trial_ends_at")
        return "trial" if te and te > n else "expired"
    pe = school.get("plan_expires_at")
    return "active" if pe and pe > n else "expired"


def can_write(school):
    return effective_status(school) in ("trial", "active")


def plan_info(plan):
    p = db.plans().get(plan) or db.plans().get("regular")
    return p


def max_students(school):
    if school.get("plan") == "trial":
        return int(db.setting("trial_max_students", 50) or 0)
    return int(plan_info(school.get("plan") or "regular").get("max_students", 0) or 0)


def count_students(school_id):
    r = db.q1("SELECT count(*) c FROM people WHERE school_id=%s AND role='student' AND active=TRUE", (school_id,))
    return int(r["c"]) if r else 0


def quota_left(school):
    mx = max_students(school)
    if mx <= 0:
        return 999999
    return max(0, mx - count_students(school["id"]))


def days_left(dt):
    if not dt:
        return 0
    return max(0, (dt - now()).days)


def status_text(school):
    school = refreshed_school(school)
    st = school.get("status")
    if st == "trial":
        return f"تجربة مجانية — متبقٍ {days_left(school.get('trial_ends_at'))} يوم"
    if st == "active":
        return f"اشتراك {plan_info(school.get('plan'))['name']} — متبقٍ {days_left(school.get('plan_expires_at'))} يوم"
    if st == "suspended":
        return "موقوفة مؤقتاً — تواصل مع إدارة المنصة"
    return "منتهي الاشتراك — جدّد للاستمرار"


def dash_url(token):
    return f"{cfg.APP_BASE}/dash/?t={token}"


def webapp_url():
    return f"{cfg.APP_BASE}/dash/"


def register_school(tg_id, name, stage="", city="", phone=""):
    days = int(db.setting("trial_days", 7) or 7)
    te = now() + timedelta(days=days)
    code = "SCH-" + gen_code(5)
    while db.q1("SELECT 1 FROM schools WHERE code=%s", (code,)):
        code = "SCH-" + gen_code(5)
    school = db.x(
        "INSERT INTO schools(code,name,stage,city,phone,manager_tg,plan,status,trial_ends_at,max_students) "
        "VALUES(%s,%s,%s,%s,%s,%s,'trial','trial',%s,%s) RETURNING *",
        (code, name, stage, city, phone, tg_id, te, int(db.setting("trial_max_students", 50) or 50)))
    mgr = db.x("INSERT INTO people(school_id,role,name,phone,tg_id,token,code) VALUES(%s,'manager',%s,%s,%s,%s,%s) RETURNING *",
               (school["id"], name, phone, tg_id, new_token(), "MGR-" + gen_code(4)))
    # default subjects
    for s in ["اللغة العربية", "الرياضيات", "العلوم", "اللغة الإنجليزية", "التربية الإسلامية", "الاجتماعيات"]:
        db.x("INSERT INTO subjects(school_id,name) VALUES(%s,%s)", (school["id"], s))
    db.audit(school["id"], mgr["id"], "school_registered", {"name": name})
    return school, mgr


def add_teacher(school_id, name, phone=""):
    code = "T-" + gen_code(5)
    while db.q1("SELECT 1 FROM people WHERE code=%s", (code,)):
        code = "T-" + gen_code(5)
    p = db.x("INSERT INTO people(school_id,role,name,phone,token,code) VALUES(%s,'teacher',%s,%s,%s,%s) RETURNING *",
             (school_id, name, phone or "", new_token(), code))
    return p


def add_student(school_id, name, class_id=None, guardian_name="", guardian_phone=""):
    code = "S-" + gen_code(5)
    while db.q1("SELECT 1 FROM people WHERE code=%s", (code,)):
        code = "S-" + gen_code(5)
    p = db.x("INSERT INTO people(school_id,role,name,token,code,meta) VALUES(%s,'student',%s,%s,%s,%s::jsonb) RETURNING *",
             (school_id, name, new_token(), code,
              json.dumps({"guardian_name": guardian_name or "", "guardian_phone": guardian_phone or ""}, ensure_ascii=False)))
    if class_id:
        db.x("INSERT INTO class_students(student_id,class_id,school_id) VALUES(%s,%s,%s) "
             "ON CONFLICT (student_id) DO UPDATE SET class_id=EXCLUDED.class_id", (p["id"], class_id, school_id))
    return p


def set_student_class(student_id, class_id):
    if class_id:
        db.x("INSERT INTO class_students(student_id,class_id,school_id) VALUES(%s,%s,(SELECT school_id FROM people WHERE id=%s)) "
             "ON CONFLICT (student_id) DO UPDATE SET class_id=EXCLUDED.class_id", (student_id, class_id, student_id))
    else:
        db.x("DELETE FROM class_students WHERE student_id=%s", (student_id,))


def link_parent(student, parent_tg, name, relation="ولي أمر"):
    parent = db.q1("SELECT * FROM people WHERE school_id=%s AND role='parent' AND tg_id=%s", (student["school_id"], parent_tg))
    if not parent:
        parent = db.x("INSERT INTO people(school_id,role,name,phone,tg_id,token,code) VALUES(%s,'parent',%s,%s,%s,%s,%s) RETURNING *",
                      (student["school_id"], name or "ولي أمر", student.get("phone") or "", parent_tg, new_token(), "P-" + gen_code(5)))
    db.x("INSERT INTO parent_students(parent_id,student_id,relation) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
         (parent["id"], student["id"], relation))
    return parent


def student_parents(student_id):
    return db.q("SELECT p.* FROM parent_students ps JOIN people p ON p.id=ps.parent_id WHERE ps.student_id=%s AND p.active", (student_id,))


def school_classes(school_id):
    return db.q("SELECT c.*, t.name AS teacher_name, "
                "(SELECT count(*) FROM class_students cs WHERE cs.class_id=c.id) AS students "
                "FROM classes c LEFT JOIN people t ON t.id=c.teacher_id WHERE c.school_id=%s ORDER BY c.id", (school_id,))


def school_subjects(school_id):
    return db.q("SELECT * FROM subjects WHERE school_id=%s ORDER BY id", (school_id,))


def student_class(student_id):
    return db.q1("SELECT c.* FROM class_students cs JOIN classes c ON c.id=cs.class_id WHERE cs.student_id=%s", (student_id,))


def class_students(class_id):
    return db.q("SELECT p.* FROM class_students cs JOIN people p ON p.id=cs.student_id "
                "WHERE cs.class_id=%s AND p.active=TRUE ORDER BY p.name", (class_id,))


def teacher_classes(school_id, teacher_id):
    return db.q("SELECT DISTINCT c.* FROM classes c WHERE c.school_id=%s AND (c.teacher_id=%s OR EXISTS "
                "(SELECT 1 FROM class_teachers ct WHERE ct.class_id=c.id AND ct.teacher_id=%s) OR EXISTS "
                "(SELECT 1 FROM timetable t WHERE t.class_id=c.id AND t.teacher_id=%s)) ORDER BY c.id",
                (school_id, teacher_id, teacher_id, teacher_id))


async def notify(tg_id, text, markup=None):
    if not tg_id:
        return
    try:
        await tg.send_message(tg_id, text, markup)
    except Exception as e:
        log.warning("notify %s: %s", tg_id, e)


def role_tg_ids(school_id, roles):
    rows = db.q("SELECT DISTINCT tg_id FROM people WHERE school_id=%s AND role = ANY(%s) AND tg_id IS NOT NULL AND active",
                (school_id, list(roles)))
    return [r["tg_id"] for r in rows if r["tg_id"]]


async def notify_roles(school_id, roles, text, exclude_tg=None):
    for tid in role_tg_ids(school_id, roles):
        if exclude_tg and tid == exclude_tg:
            continue
        await notify(tid, text)


async def notify_student_guardians(student_id, text):
    s = get_person(student_id)
    if not s:
        return
    sent = set()
    if s.get("tg_id"):
        await notify(s["tg_id"], text)
        sent.add(s["tg_id"])
    for p in student_parents(student_id):
        if p.get("tg_id") and p["tg_id"] not in sent:
            await notify(p["tg_id"], text)
            sent.add(p["tg_id"])


async def save_attendance(school, class_id, day, marks, by_id, notify_absent=True):
    """marks: {student_id: status}. Upsert rows, notify guardians of absent/late."""
    c = db.q1("SELECT * FROM classes WHERE id=%s AND school_id=%s", (class_id, school["id"]))
    if not c:
        return {"ok": False, "error": "الصف غير موجود"}
    students = {s["id"]: s for s in class_students(class_id)}
    saved = {"present": 0, "absent": 0, "late": 0, "excused": 0}
    absent_ids = []
    for sid_str, st in marks.items():
        try:
            sid = int(sid_str)
        except Exception:
            continue
        if sid not in students or st not in cfg.ATT_STATUS:
            continue
        prev = db.q1("SELECT status FROM attendance WHERE student_id=%s AND date=%s", (sid, day))
        db.x("INSERT INTO attendance(school_id,class_id,student_id,date,status,by_id) VALUES(%s,%s,%s,%s,%s,%s) "
             "ON CONFLICT (student_id,date) DO UPDATE SET status=EXCLUDED.status, class_id=EXCLUDED.class_id, by_id=EXCLUDED.by_id",
             (school["id"], class_id, sid, day, st, by_id))
        saved[st] += 1
        if notify_absent and st in ("absent", "late") and (not prev or prev["status"] != st):
            absent_ids.append((sid, st))
    if notify_absent:
        for sid, st in absent_ids:
            s = students[sid]
            label = cfg.ATT_STATUS[st]
            txt = (f"📌 <b>{tg.esc(school['name'])}</b>\nإشعار حضور: <b>{tg.esc(s['name'])}</b> — {label} اليوم {day}.\n"
                   f"الصف: {tg.esc(c['name'])}")
            await notify_student_guardians(sid, txt)
    return {"ok": True, "saved": saved, "notified": len(absent_ids)}


async def add_grade(school, student_id, subject_id, term, exam_type, score, max_score, by_id, notify_it=True, note=""):
    s = get_person(student_id)
    sub = db.q1("SELECT * FROM subjects WHERE id=%s AND school_id=%s", (subject_id, school["id"]))
    if not s or not sub:
        return None
    g = db.x("INSERT INTO grades(school_id,student_id,subject_id,term,exam_type,score,max_score,by_id,note) "
             "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
             (school["id"], student_id, subject_id, term or "الفصل الأول", exam_type or "شهري", score, max_score or 100, by_id, note or ""))
    if notify_it:
        txt = (f"📝 <b>{tg.esc(school['name'])}</b>\nدرجة جديدة: <b>{tg.esc(s['name'])}</b>\n"
               f"{tg.esc(sub['name'])} — {tg.esc(exam_type)}: <b>{score}/{max_score or 100}</b>")
        await notify_student_guardians(student_id, txt)
    return g


async def add_homework(school, class_id, subject_id, title, body, due_date, by_id, notify_it=True):
    c = db.q1("SELECT * FROM classes WHERE id=%s AND school_id=%s", (class_id, school["id"]))
    if not c:
        return None
    sub = db.q1("SELECT * FROM subjects WHERE id=%s", (subject_id,)) if subject_id else None
    h = db.x("INSERT INTO homework(school_id,class_id,subject_id,title,body,due_date,by_id) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",
             (school["id"], class_id, subject_id, title, body or "", due_date, by_id))
    if notify_it:
        for s in class_students(class_id):
            txt = (f"📚 <b>{tg.esc(school['name'])}</b>\nواجب جديد — {tg.esc(c['name'])}\n"
                   f"<b>{tg.esc(title)}</b>" + (f"\nالمادة: {tg.esc(sub['name'])}" if sub else "") +
                   (f"\n{body}" if body else "") + (f"\nالتسليم: {due_date}" if due_date else ""))
            await notify_student_guardians(s["id"], txt)
    return h


async def add_announcement(school, title, body, audience, by_id, notify_it=True):
    a = db.x("INSERT INTO announcements(school_id,title,body,audience,by_id) VALUES(%s,%s,%s,%s,%s) RETURNING *",
             (school["id"], title or "", body, audience or "all", by_id))
    if notify_it:
        roles = {"all": ["manager", "teacher", "student", "parent"], "teachers": ["teacher"], "students": ["student"],
                 "parents": ["parent"]}.get(audience or "all", ["manager", "teacher", "student", "parent"])
        txt = f"📢 <b>{tg.esc(school['name'])}</b>\n" + (f"<b>{tg.esc(title)}</b>\n" if title else "") + tg.esc(body)
        await notify_roles(school["id"], roles, txt, exclude_tg=by_id_tg(by_id))
    return a


def by_id_tg(person_id):
    p = get_person(person_id)
    return p.get("tg_id") if p else None


def extend_subscription(school_id, plan, days=30):
    school = get_school(school_id)
    base = now()
    if school.get("plan") == plan and school.get("plan_expires_at") and school["plan_expires_at"] > base:
        base = school["plan_expires_at"]
    new_exp = base + timedelta(days=days)
    mx = int(plan_info(plan).get("max_students", 0) or 0)
    db.x("UPDATE schools SET plan=%s, status='active', plan_expires_at=%s, max_students=%s WHERE id=%s",
         (plan, new_exp, mx, school_id))
    return get_school(school_id)


def create_payment(school_id, kind, amount, method, title="", ref="", person_id=None, meta=None, period=""):
    return db.x("INSERT INTO payments(school_id,kind,person_id,title,amount,method,status,ref,period,meta) "
                "VALUES(%s,%s,%s,%s,%s,%s,'pending',%s,%s,%s::jsonb) RETURNING *",
                (school_id, kind, person_id, title, amount, method, ref or "", period or "",
                 json.dumps(meta or {}, ensure_ascii=False, default=str)))


async def confirm_payment(pid, by_tg=None):
    p = db.q1("SELECT * FROM payments WHERE id=%s", (pid,))
    if not p or p["status"] != "pending":
        return None
    db.x("UPDATE payments SET status='confirmed', confirmed_at=now(), confirmed_by=%s WHERE id=%s", (by_tg, pid))
    if p["kind"] == "subscription":
        plan = (p.get("meta") or {}).get("plan") or "regular"
        days = int((p.get("meta") or {}).get("days") or 30)
        school = extend_subscription(p["school_id"], plan, days)
        mgr = db.q1("SELECT * FROM people WHERE school_id=%s AND role='manager' AND active ORDER BY id LIMIT 1", (school["id"],))
        if mgr and mgr.get("tg_id"):
            txt = (f"✅ تم تأكيد دفعتك وتفعيل اشتراك <b>{tg.esc(school['name'])}</b>\n"
                   f"الخطة: {plan_info(plan)['name']} — ينتهي {school['plan_expires_at'].date()}\nشكراً لك.")
            await notify(mgr["tg_id"], txt)
    elif p["kind"] == "fee":
        fee_id = (p.get("meta") or {}).get("fee_id")
        if fee_id:
            db.x("UPDATE fees SET paid = LEAST(amount, paid + %s) WHERE id=%s", (p["amount"], fee_id))
    return db.q1("SELECT * FROM payments WHERE id=%s", (pid,))


async def reject_payment(pid, by_tg=None):
    p = db.q1("SELECT * FROM payments WHERE id=%s AND status='pending'", (pid,))
    if not p:
        return None
    db.x("UPDATE payments SET status='rejected', confirmed_at=now(), confirmed_by=%s WHERE id=%s", (by_tg, pid))
    school = get_school(p["school_id"])
    if school and school.get("manager_tg"):
        await notify(school["manager_tg"], f"❌ لم يُعتمد طلب الدفع رقم {pid} لمدرسة {tg.esc(school['name'])}. راجع البيانات أو تواصل مع إدارة المنصة.")
    return True
