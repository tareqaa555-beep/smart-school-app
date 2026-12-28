"""REST API for the web dashboard (manager/teacher/student/parent/supervisor)."""
import hashlib
import hmac
import json
import logging
import time
from datetime import date, datetime, timedelta
from urllib.parse import parse_qsl

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response

import ai
import config as cfg
import db
import logic
import reports
import tg

log = logging.getLogger("smart.api")
router = APIRouter()
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def auth(request: Request):
    tok = request.headers.get("x-token") or request.query_params.get("t") or ""
    p = logic.person_by_token(tok)
    if not p:
        raise HTTPException(401, "توكن غير صالح")
    return p


def tg_check_init(init_data):
    """Validate Telegram WebApp initData; returns Telegram user dict or None."""
    if not init_data or not cfg.BOT_TOKEN:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        hsh = pairs.pop("hash", "")
        if not hsh:
            return None
        dcs = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hmac.new(b"WebAppData", cfg.BOT_TOKEN.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, hsh):
            return None
        ad = int(pairs.get("auth_date", "0") or 0)
        if abs(time.time() - ad) > 86400:
            return None
        return json.loads(pairs.get("user") or "{}")
    except Exception:
        log.exception("tg init check failed")
        return None


@router.post("/api/tg_login")
async def tg_login(data: dict = Body(...)):
    d = body(data)
    user = tg_check_init(d.get("initData") or "")
    if not user or not user.get("id"):
        raise HTTPException(401, "بيانات تلغرام غير صالحة — افتح التطبيق من زر القائمة داخل البوت")
    tg_id = int(user["id"])
    p = logic.person_by_tg(tg_id)
    if not p and cfg.ADMIN_TG and tg_id == int(cfg.ADMIN_TG):
        p = logic.ensure_supervisor()
    if not p or not p.get("active"):
        raise HTTPException(403, "حسابك غير مرتبط بمدرسة. أرسل /start للبوت واربط كودك أولاً.")
    return {"token": p["token"], "role": p["role"], "name": p["name"]}


def ctx(p):
    if p["role"] == "supervisor":
        return p, None
    s = logic.refreshed_school(logic.get_school(p["school_id"]))
    if not s:
        raise HTTPException(404, "المدرسة غير موجودة")
    return p, s


def need_manager(p):
    if p["role"] not in ("manager", "deputy"):
        raise HTTPException(403, "هذه الخدمة لمدير المدرسة")


def need_supervisor(p):
    if p["role"] != "supervisor":
        raise HTTPException(403, "هذه الخدمة لمشرف المنصة")


def need_staff(p):
    if p["role"] not in ("manager", "deputy", "teacher", "classsup"):
        raise HTTPException(403, "هذه الخدمة للمعلمين والإدارة")


def can_write(school):
    if not logic.can_write(school):
        raise HTTPException(402, "الاشتراك منتهي — جدّد من صفحة الاشتراك")
    return True


def body(d):
    return d if isinstance(d, dict) else {}


# ============================== me / overview

@router.get("/api/me")
async def me(request: Request):
    p = auth(request)
    p, school = ctx(p)
    out = {"person": {k: p.get(k) for k in ("id", "role", "name", "phone", "code", "tg_id", "school_id")}}
    out["role_label"] = {"manager": "مدير المدرسة", "deputy": "وكيل", "classsup": "مشرف فصل", "teacher": "معلم",
                         "student": "طالب", "parent": "ولي أمر", "supervisor": "مشرف المنصة"}.get(p["role"], p["role"])
    if p["role"] == "supervisor":
        out["supervisor"] = True
        out["stats"] = {"schools": db.q1("SELECT count(*) c FROM schools")["c"],
                        "students": db.q1("SELECT count(*) c FROM people WHERE role='student' AND active")["c"]}
        return out
    out["school"] = {k: school.get(k) for k in ("id", "name", "code", "stage", "city", "phone", "plan", "status", "max_students", "trial_ends_at", "plan_expires_at")}
    out["school"]["status_text"] = logic.status_text(school)
    out["school"]["students"] = logic.count_students(school["id"])
    out["school"]["can_write"] = logic.can_write(school)
    out["plans"] = db.plans()
    out["trial_days"] = db.setting("trial_days", 14)
    out["periods"] = db.setting("periods", 7)
    if p["role"] in ("manager", "deputy"):
        out["counts"] = {
            "students": logic.count_students(school["id"]),
            "teachers": db.q1("SELECT count(*) c FROM people WHERE school_id=%s AND role='teacher' AND active", (school["id"],))["c"],
            "classes": db.q1("SELECT count(*) c FROM classes WHERE school_id=%s", (school["id"],))["c"],
            "subjects": db.q1("SELECT count(*) c FROM subjects WHERE school_id=%s", (school["id"],))["c"],
            "pending_approvals": db.q1("SELECT count(*) c FROM lessons WHERE school_id=%s AND status='submitted'", (school["id"],))["c"]
                + db.q1("SELECT count(*) c FROM games WHERE school_id=%s AND status='draft'", (school["id"],))["c"]
                + db.q1("SELECT count(*) c FROM leaves WHERE school_id=%s AND status='pending'", (school["id"],))["c"],
        }
    elif p["role"] in ("teacher", "classsup"):
        out["classes"] = [{"id": c["id"], "name": c["name"]} for c in logic.teacher_classes(school["id"], p["id"])]
    elif p["role"] == "student":
        cls = logic.student_class(p["id"])
        out["class"] = {"id": cls["id"], "name": cls["name"]} if cls else None
    elif p["role"] == "parent":
        out["children"] = [{"id": k["id"], "name": k["name"], "code": k["code"]} for k in
                           db.q("SELECT s.* FROM parent_students ps JOIN people s ON s.id=ps.student_id WHERE ps.parent_id=%s AND s.active ORDER BY s.name", (p["id"],))]
    return out


@router.get("/api/overview")
async def overview(request: Request):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    sid = school["id"]
    today = logic.today()
    att = db.q1("SELECT count(*) FILTER (WHERE status='present') p, count(*) FILTER (WHERE status='absent') a, "
                "count(*) FILTER (WHERE status='late') l, count(*) FILTER (WHERE status='excused') e FROM attendance WHERE school_id=%s AND date=%s", (sid, today)) or {}
    att["done"] = bool(db.q1("SELECT 1 x FROM attendance WHERE school_id=%s AND date=%s LIMIT 1", (sid, today)))
    fees = db.q1("SELECT coalesce(sum(amount),0) total, coalesce(sum(paid),0) paid FROM fees WHERE school_id=%s", (sid,))
    avg = db.q1("SELECT round(avg(g.score/g.max_score*100),1) a FROM grades g WHERE g.school_id=%s AND g.max_score>0", (sid,))
    pend_pay = db.q("SELECT p.*, pe.name person FROM payments p LEFT JOIN people pe ON pe.id=p.person_id WHERE p.school_id=%s AND p.status='pending' ORDER BY p.id DESC LIMIT 10", (sid,))
    cls = logic.school_classes(sid)
    for c in cls:
        c["att"] = db.q1("SELECT count(*) FILTER (WHERE status='absent') a FROM attendance WHERE class_id=%s AND date=%s", (c["id"], today)) or {"a": 0}
    return {"date": str(today), "attendance_today": att, "fees": {"total": float(fees["total"]), "paid": float(fees["paid"]), "due": float(fees["total"]) - float(fees["paid"])},
            "avg": avg.get("a") if avg else None, "pending_payments": [{"id": x["id"], "title": x["title"], "amount": float(x["amount"]), "method": x["method"], "person": x.get("person")} for x in pend_pay],
            "classes": [{"id": c["id"], "name": c["name"], "students": c["students"], "absent_today": c["att"]["a"] if isinstance(c.get("att"), dict) else 0} for c in cls],
            "recent_homework": [{"id": h["id"], "title": h["title"], "class_id": h["class_id"], "created_at": str(h["created_at"])[:10]} for h in db.q("SELECT * FROM homework WHERE school_id=%s ORDER BY id DESC LIMIT 5", (sid,))],
            "announcements": [{"id": a["id"], "title": a["title"], "body": a["body"][:160], "created_at": str(a["created_at"])[:10]} for a in db.q("SELECT * FROM announcements WHERE school_id=%s ORDER BY id DESC LIMIT 5", (sid,))]}


# ============================== students / teachers / classes / subjects

@router.get("/api/students")
async def students_list(request: Request, q: str = "", class_id: int = 0):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    sql = ("SELECT p.*, c.name class_name, cs.class_id FROM people p LEFT JOIN class_students cs ON cs.student_id=p.id "
           "LEFT JOIN classes c ON c.id=cs.class_id WHERE p.school_id=%s AND p.role='student' AND p.active")
    args = [school["id"]]
    if q.strip():
        sql += " AND (p.name ILIKE %s OR p.code ILIKE %s)"
        args += ["%" + q.strip() + "%", "%" + q.strip() + "%"]
    if class_id:
        sql += " AND cs.class_id=%s"
        args.append(class_id)
    sql += " ORDER BY p.id DESC LIMIT 1000"
    rows = db.q(sql, tuple(args))
    return {"students": [{"id": r["id"], "name": r["name"], "code": r["code"], "class_id": r.get("class_id"), "class_name": r.get("class_name"),
                          "tg_linked": bool(r.get("tg_id")), "guardian_phone": (r.get("meta") or {}).get("guardian_phone", ""),
                          "guardian_name": (r.get("meta") or {}).get("guardian_name", "")} for r in rows],
            "quota_left": logic.quota_left(school), "max": logic.max_students(school), "count": logic.count_students(school["id"])}


@router.post("/api/students")
async def students_add(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    can_write(school)
    d = body(data)
    name = (d.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "اسم الطالب مطلوب")
    if logic.quota_left(school) <= 0 and not d.get("force"):
        raise HTTPException(402, f"وصلت حد باقتك ({logic.max_students(school)} طالب)")
    s = logic.add_student(school["id"], name, d.get("class_id") or None, d.get("guardian_name") or "", d.get("guardian_phone") or "")
    return {"ok": True, "student": {"id": s["id"], "name": s["name"], "code": s["code"]}}


@router.post("/api/students/import")
async def students_import(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    can_write(school)
    rows = body(data).get("rows") or []
    cls = {c["name"].strip(): c["id"] for c in logic.school_classes(school["id"])}
    added, skipped, errs = 0, 0, []
    for i, r in enumerate(rows[:2000]):
        if not isinstance(r, dict):
            continue
        name = str(r.get("name") or r.get("الاسم") or r.get("اسم") or "").strip()
        if not name:
            skipped += 1
            continue
        if logic.quota_left(school) <= 0:
            errs.append(f"توقف عند الحد ({logic.max_students(school)} طالب)")
            break
        cname = str(r.get("class") or r.get("الصف") or r.get("class_name") or "").strip()
        cid = cls.get(cname)
        if cname and not cid:
            c = db.x("INSERT INTO classes(school_id,name) VALUES(%s,%s) RETURNING *", (school["id"], cname))
            cid = cls[cname] = c["id"]
        logic.add_student(school["id"], name, cid, str(r.get("guardian_name") or r.get("ولي الأمر") or ""), str(r.get("guardian_phone") or r.get("هاتف") or r.get("phone") or ""))
        added += 1
    return {"ok": True, "added": added, "skipped": skipped, "errors": errs}


@router.delete("/api/students/{sid}")
async def student_del(request: Request, sid: int):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    db.x("UPDATE people SET active=false WHERE id=%s AND school_id=%s AND role='student'", (sid, school["id"]))
    return {"ok": True}


@router.get("/api/teachers")
async def teachers_list(request: Request):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    rows = db.q("SELECT * FROM people WHERE school_id=%s AND role IN ('teacher','deputy','classsup') AND active ORDER BY role, id", (school["id"],))
    out = []
    for r in rows:
        cls = db.q("SELECT c.name FROM classes c WHERE c.teacher_id=%s OR EXISTS (SELECT 1 FROM class_teachers ct WHERE ct.class_id=c.id AND ct.teacher_id=%s) OR EXISTS (SELECT 1 FROM timetable t WHERE t.class_id=c.id AND t.teacher_id=%s)", (r["id"], r["id"], r["id"]))
        out.append({"id": r["id"], "name": r["name"], "role": r["role"], "code": r["code"], "phone": r["phone"], "tg_linked": bool(r.get("tg_id")), "classes": [c["name"] for c in cls]})
    return {"teachers": out}


@router.post("/api/teachers")
async def teachers_add(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    can_write(school)
    d = body(data)
    name = (d.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "الاسم مطلوب")
    role = d.get("role") if d.get("role") in ("teacher", "deputy", "classsup") else "teacher"
    if role == "teacher":
        t = logic.add_teacher(school["id"], name, d.get("phone") or "")
    else:
        code = ("D-" if role == "deputy" else "C-") + logic.gen_code(5)
        t = db.x("INSERT INTO people(school_id,role,name,phone,token,code) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *", (school["id"], role, name, d.get("phone") or "", logic.new_token(), code))
    return {"ok": True, "teacher": {"id": t["id"], "name": t["name"], "code": t["code"]}}


@router.delete("/api/teachers/{tid}")
async def teacher_del(request: Request, tid: int):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    db.x("UPDATE people SET active=false WHERE id=%s AND school_id=%s AND role IN ('teacher','deputy','classsup')", (tid, school["id"]))
    return {"ok": True}


@router.get("/api/classes")
async def classes_list(request: Request):
    p = auth(request)
    p, school = ctx(p)
    if p["role"] in ("teacher", "classsup"):
        rows = logic.teacher_classes(school["id"], p["id"])
    else:
        need_manager(p)
        rows = logic.school_classes(school["id"])
    out = []
    for c in rows:
        n = db.q1("SELECT count(*) c FROM class_students WHERE class_id=%s", (c["id"],))["c"]
        out.append({"id": c["id"], "name": c["name"], "grade": c.get("grade") or "", "teacher_id": c.get("teacher_id"), "students": n,
                    "teacher_name": c.get("teacher_name") or ""})
    emps = db.q("SELECT id, name FROM people WHERE school_id=%s AND role IN ('teacher','deputy','classsup') AND active ORDER BY name", (school["id"],)) if is_mgr(p) else []
    return {"classes": out, "employees": emps}


def is_mgr(p):
    return p["role"] in ("manager", "deputy")


@router.post("/api/classes")
async def classes_add(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    d = body(data)
    name = (d.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "اسم الصف مطلوب")
    c = db.x("INSERT INTO classes(school_id,name,grade,teacher_id) VALUES(%s,%s,%s,%s) RETURNING *",
             (school["id"], name, d.get("grade") or "", d.get("teacher_id") or None))
    return {"ok": True, "class": {"id": c["id"], "name": c["name"]}}


@router.put("/api/classes/{cid}")
async def class_update(request: Request, cid: int, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    d = body(data)
    db.x("UPDATE classes SET name=COALESCE(%s,name), grade=COALESCE(%s,grade), teacher_id=%s WHERE id=%s AND school_id=%s",
         (d.get("name"), d.get("grade"), d.get("teacher_id") or None, cid, school["id"]))
    return {"ok": True}


@router.delete("/api/classes/{cid}")
async def class_del(request: Request, cid: int):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    db.x("DELETE FROM classes WHERE id=%s AND school_id=%s", (cid, school["id"]))
    return {"ok": True}


@router.get("/api/classes/{cid}/students")
async def class_students_api(request: Request, cid: int):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    c = db.q1("SELECT * FROM classes WHERE id=%s AND school_id=%s", (cid, school["id"]))
    if not c:
        raise HTTPException(404, "الصف غير موجود")
    return {"class": {"id": c["id"], "name": c["name"]}, "students": [{"id": s["id"], "name": s["name"], "code": s["code"]} for s in logic.class_students(cid)]}


@router.post("/api/classes/{cid}/students")
async def class_assign(request: Request, cid: int, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    d = body(data)
    s = logic.get_person(int(d.get("student_id") or 0))
    if not s or s["school_id"] != school["id"]:
        raise HTTPException(404, "الطالب غير موجود")
    logic.set_student_class(s["id"], cid or None)
    return {"ok": True}


@router.get("/api/subjects")
async def subjects_list(request: Request):
    p = auth(request)
    p, school = ctx(p)
    return {"subjects": [{"id": s["id"], "name": s["name"]} for s in logic.school_subjects(school["id"])]}


@router.post("/api/subjects")
async def subject_add(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    name = (body(data).get("name") or "").strip()
    if not name:
        raise HTTPException(400, "اسم المادة مطلوب")
    s = db.x("INSERT INTO subjects(school_id,name) VALUES(%s,%s) RETURNING *", (school["id"], name))
    return {"ok": True, "subject": {"id": s["id"], "name": s["name"]}}


@router.delete("/api/subjects/{sid}")
async def subject_del(request: Request, sid: int):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    db.x("DELETE FROM subjects WHERE id=%s AND school_id=%s", (sid, school["id"]))
    return {"ok": True}


# ============================== timetable

@router.get("/api/timetable")
async def timetable_get(request: Request, class_id: int = 0):
    p = auth(request)
    p, school = ctx(p)
    if not class_id and p["role"] in ("teacher", "classsup"):
        cl = logic.teacher_classes(school["id"], p["id"])
        class_id = cl[0]["id"] if cl else 0
    if not class_id:
        raise HTTPException(400, "class_id مطلوب")
    rows = db.q("SELECT t.*, s.name subject_name, pe.name teacher_name FROM timetable t LEFT JOIN subjects s ON s.id=t.subject_id "
                "LEFT JOIN people pe ON pe.id=t.teacher_id WHERE t.class_id=%s AND t.school_id=%s ORDER BY t.day, t.period", (class_id, school["id"]))
    return {"slots": [{"id": r["id"], "day": r["day"], "period": r["period"], "subject_id": r["subject_id"], "subject_name": r.get("subject_name") or "",
                       "teacher_id": r.get("teacher_id"), "teacher_name": r.get("teacher_name") or "", "note": r.get("note") or ""} for r in rows],
            "days": cfg.DAY_NAMES, "periods": db.setting("periods", 7)}


@router.post("/api/timetable")
async def timetable_set(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    d = body(data)
    cid, day, period = int(d.get("class_id") or 0), int(d.get("day") if d.get("day") is not None else 0), int(d.get("period") or 1)
    c = db.q1("SELECT * FROM classes WHERE id=%s AND school_id=%s", (cid, school["id"]))
    if not c:
        raise HTTPException(404, "الصف غير موجود")
    if d.get("clear"):
        db.x("DELETE FROM timetable WHERE class_id=%s AND day=%s AND period=%s", (cid, day, period))
        return {"ok": True}
    db.x("DELETE FROM timetable WHERE class_id=%s AND day=%s AND period=%s", (cid, day, period))
    r = db.x("INSERT INTO timetable(school_id,class_id,day,period,subject_id,teacher_id,note) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",
             (school["id"], cid, day, period, d.get("subject_id") or None, d.get("teacher_id") or None, d.get("note") or ""))
    return {"ok": True, "slot": {"id": r["id"], "day": day, "period": period}}


@router.delete("/api/timetable/{tid}")
async def timetable_del(request: Request, tid: int):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    db.x("DELETE FROM timetable WHERE id=%s AND school_id=%s", (tid, school["id"]))
    return {"ok": True}


@router.post("/api/timetable/auto")
async def timetable_auto(request: Request, data: dict = Body(default={})):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    import bot
    n = bot.auto_generate_timetable(school)
    return {"ok": True, "inserted": n}


# ============================== attendance

@router.get("/api/attendance")
async def attendance_get(request: Request, class_id: int = 0, day: str = ""):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    if not class_id:
        cls = logic.school_classes(school["id"]) if is_mgr(p) else logic.teacher_classes(school["id"], p["id"])
        return {"classes": [{"id": c["id"], "name": c["name"], "students": db.q1("SELECT count(*) c FROM class_students WHERE class_id=%s", (c["id"],))["c"]} for c in cls]}
    c = db.q1("SELECT * FROM classes WHERE id=%s AND school_id=%s", (class_id, school["id"]))
    if not c:
        raise HTTPException(404, "الصف غير موجود")
    d = day or str(logic.today())
    studs = logic.class_students(class_id)
    marks = {r["student_id"]: r["status"] for r in db.q("SELECT student_id, status FROM attendance WHERE class_id=%s AND date=%s", (class_id, d))}
    return {"class": {"id": c["id"], "name": c["name"]}, "date": d, "statuses": cfg.ATT_STATUS,
            "students": [{"id": s["id"], "name": s["name"], "status": marks.get(s["id"], "present")} for s in studs]}


@router.post("/api/attendance")
async def attendance_save(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    can_write(school)
    d = body(data)
    class_id = int(d.get("class_id") or 0)
    day = d.get("day") or str(logic.today())
    marks = d.get("marks") or {}
    if p["role"] in ("teacher", "classsup"):
        mine = [c["id"] for c in logic.teacher_classes(school["id"], p["id"])]
        if class_id not in mine:
            raise HTTPException(403, "هذا الصف غير مسند إليك")
    res = await logic.save_attendance(school, class_id, day, {str(k): v for k, v in marks.items()}, p["id"])
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "فشل الحفظ")
    return res


# ============================== grades

@router.get("/api/grades")
async def grades_get(request: Request, class_id: int = 0, subject_id: int = 0, exam_type: str = "", term: str = ""):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    if not class_id or not subject_id:
        cls = logic.school_classes(school["id"]) if is_mgr(p) else logic.teacher_classes(school["id"], p["id"])
        return {"classes": [{"id": c["id"], "name": c["name"]} for c in cls], "subjects": [{"id": s["id"], "name": s["name"]} for s in logic.school_subjects(school["id"])], "exam_types": cfg.EXAM_TYPES}
    studs = logic.class_students(class_id)
    rows = db.q("SELECT * FROM grades WHERE class_students_dummy IS NULL AND school_id=%s AND subject_id=%s AND student_id = ANY(%s) AND exam_type=%s AND term=%s",
                (school["id"], subject_id, [s["id"] for s in studs] or [0], exam_type or "شهري", term or "الفصل الأول")) if False else db.q(
        "SELECT g.* FROM grades g WHERE g.school_id=%s AND g.subject_id=%s AND g.exam_type=%s AND g.term=%s AND g.student_id IN (SELECT student_id FROM class_students WHERE class_id=%s)",
        (school["id"], subject_id, exam_type or "شهري", term or "الفصل الأول", class_id))
    by = {}
    for r in rows:
        by.setdefault(r["student_id"], []).append(r)
    return {"students": [{"id": s["id"], "name": s["name"], "scores": [{"id": r["id"], "score": float(r["score"]) if r["score"] is not None else None, "max_score": float(r["max_score"] or 100)} for r in by.get(s["id"], [])]} for s in studs],
            "recent": [{"id": g["id"], "student": g["student_name"], "subject": g["subject_name"], "exam_type": g["exam_type"], "score": float(g["score"]) if g["score"] is not None else None, "max_score": float(g["max_score"] or 100), "date": str(g["date"])}
                       for g in db.q("SELECT g.*, pe.name student_name, s.name subject_name FROM grades g JOIN people pe ON pe.id=g.student_id JOIN subjects s ON s.id=g.subject_id WHERE g.school_id=%s ORDER BY g.id DESC LIMIT 20", (school["id"],))]}


@router.post("/api/grades/bulk")
async def grades_bulk(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    can_write(school)
    d = body(data)
    class_id = int(d.get("class_id") or 0)
    subject_id = int(d.get("subject_id") or 0)
    exam_type = d.get("exam_type") or "شهري"
    term = d.get("term") or "الفصل الأول"
    max_score = float(d.get("max_score") or 100)
    scores = d.get("scores") or {}
    studs = {s["id"] for s in logic.class_students(class_id)}
    n = 0
    for sid, sc in scores.items():
        try:
            sid_i = int(sid)
        except Exception:
            continue
        if sid_i not in studs or sc in (None, ""):
            continue
        try:
            score = float(sc)
        except Exception:
            continue
        if score < 0 or score > max_score:
            continue
        await logic.add_grade(school, sid_i, subject_id, term, exam_type, score, max_score, p["id"], notify_it=True)
        n += 1
    return {"ok": True, "saved": n}


@router.delete("/api/grades/{gid}")
async def grades_del(request: Request, gid: int):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    db.x("DELETE FROM grades WHERE id=%s AND school_id=%s", (gid, school["id"]))
    return {"ok": True}


# ============================== homework

@router.get("/api/homework")
async def homework_list(request: Request, class_id: int = 0):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    rows = db.q("SELECT h.*, c.name class_name, s.name subject_name, "
                "(SELECT count(*) FROM homework_submissions hs WHERE hs.homework_id=h.id AND hs.done) done_count, "
                "(SELECT count(*) FROM class_students cs WHERE cs.class_id=h.class_id) students "
                "FROM homework h LEFT JOIN classes c ON c.id=h.class_id LEFT JOIN subjects s ON s.id=h.subject_id WHERE h.school_id=%s ORDER BY h.id DESC LIMIT 100", (school["id"],))
    return {"homework": [{"id": r["id"], "title": r["title"], "body": r.get("body") or "", "class_id": r["class_id"], "class_name": r.get("class_name") or "",
                          "subject_name": r.get("subject_name") or "", "due_date": str(r["due_date"]) if r.get("due_date") else "", "done": r["done_count"], "students": r["students"],
                          "created_at": str(r["created_at"])[:10]} for r in rows]}


@router.post("/api/homework")
async def homework_add(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    can_write(school)
    d = body(data)
    due = d.get("due_date") or None
    if due:
        try:
            due = date.fromisoformat(str(due)[:10])
        except Exception:
            due = None
    h = await logic.add_homework(school, int(d.get("class_id") or 0), d.get("subject_id") or None, (d.get("title") or "").strip(), d.get("body") or "", due, p["id"])
    if not h:
        raise HTTPException(400, "تعذر إضافة الواجب")
    return {"ok": True, "id": h["id"]}


@router.delete("/api/homework/{hid}")
async def homework_del(request: Request, hid: int):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    db.x("DELETE FROM homework WHERE id=%s AND school_id=%s", (hid, school["id"]))
    return {"ok": True}


@router.get("/api/homework/{hid}/submissions")
async def homework_subs(request: Request, hid: int):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    rows = db.q("SELECT cs.student_id, pe.name, (hs.done IS TRUE) done FROM homework h JOIN class_students cs ON cs.class_id=h.class_id "
                "JOIN people pe ON pe.id=cs.student_id LEFT JOIN homework_submissions hs ON hs.homework_id=h.id AND hs.student_id=cs.student_id "
                "WHERE h.id=%s AND h.school_id=%s ORDER BY pe.name", (hid, school["id"]))
    return {"submissions": [{"student_id": r["student_id"], "name": r["name"], "done": r["done"]} for r in rows]}


# ============================== announcements

@router.get("/api/announcements")
async def ann_list(request: Request):
    p = auth(request)
    p, school = ctx(p)
    rows = db.q("SELECT a.*, pe.name author FROM announcements a LEFT JOIN people pe ON pe.id=a.by_id WHERE a.school_id=%s ORDER BY a.id DESC LIMIT 50", (school["id"],))
    return {"announcements": [{"id": a["id"], "title": a["title"], "body": a["body"], "audience": a["audience"], "author": a.get("author") or "", "created_at": str(a["created_at"])[:16]} for a in rows]}


@router.post("/api/announcements")
async def ann_add(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    can_write(school)
    d = body(data)
    if not (d.get("body") or "").strip():
        raise HTTPException(400, "نص الإعلان مطلوب")
    a = await logic.add_announcement(school, d.get("title") or "", d.get("body"), d.get("audience") or "all", p["id"])
    return {"ok": True, "id": a["id"]}


# ============================== fees & payments

@router.get("/api/fees")
async def fees_list(request: Request):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    rows = db.q("SELECT f.*, pe.name student, c.name class_name FROM fees f JOIN people pe ON pe.id=f.student_id "
                "LEFT JOIN class_students cs ON cs.student_id=pe.id LEFT JOIN classes c ON c.id=cs.class_id WHERE f.school_id=%s ORDER BY f.id DESC LIMIT 300", (school["id"],))
    return {"fees": [{"id": r["id"], "student": r["student"], "student_id": r["student_id"], "class_name": r.get("class_name") or "", "title": r["title"],
                      "amount": float(r["amount"]), "paid": float(r["paid"]), "due_date": str(r["due_date"]) if r.get("due_date") else ""} for r in rows]}


@router.post("/api/fees")
async def fees_add(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    d = body(data)
    s = logic.get_person(int(d.get("student_id") or 0))
    if not s or s["school_id"] != school["id"]:
        raise HTTPException(404, "الطالب غير موجود")
    due = None
    if d.get("due_date"):
        try:
            due = date.fromisoformat(str(d["due_date"])[:10])
        except Exception:
            due = None
    f = db.x("INSERT INTO fees(school_id,student_id,title,amount,due_date) VALUES(%s,%s,%s,%s,%s) RETURNING *",
             (school["id"], s["id"], d.get("title") or "رسم", float(d.get("amount") or 0), due))
    await logic.notify_student_guardians(s["id"], f"💰 <b>{tg.esc(school['name'])}</b>\nرسم جديد على <b>{tg.esc(s['name'])}</b>: {tg.esc(f['title'])} — {float(f['amount']):g} ريال")
    return {"ok": True, "id": f["id"]}


@router.post("/api/fees/{fid}/pay")
async def fees_pay(request: Request, fid: int, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    f = db.q1("SELECT * FROM fees WHERE id=%s AND school_id=%s", (fid, school["id"]))
    if not f:
        raise HTTPException(404, "الرسم غير موجود")
    amt = float(body(data).get("amount") or 0)
    rem = float(f["amount"]) - float(f["paid"])
    if amt <= 0:
        amt = rem
    amt = min(amt, rem) if rem > 0 else amt
    db.x("UPDATE fees SET paid = LEAST(amount, paid + %s) WHERE id=%s", (amt, fid))
    db.x("INSERT INTO payments(school_id,kind,title,amount,method,status,confirmed_at,confirmed_by,meta) VALUES(%s,'fee',%s,%s,%s,'confirmed',now(),%s,%s::jsonb)",
         (school["id"], f["title"], amt, body(data).get("method") or "cash", p.get("tg_id"), json.dumps({"fee_id": fid})))
    s = logic.get_person(f["student_id"])
    await logic.notify_student_guardians(s["id"], f"✅ <b>{tg.esc(school['name'])}</b>\nسُددت دفعة {amt:g} ريال من {tg.esc(f['title'])} لـ {tg.esc(s['name'])}. شكراً لكم.")
    return {"ok": True, "paid": amt, "remaining": max(0.0, rem - amt)}


@router.delete("/api/fees/{fid}")
async def fees_del(request: Request, fid: int):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    db.x("DELETE FROM fees WHERE id=%s AND school_id=%s", (fid, school["id"]))
    return {"ok": True}


@router.get("/api/payments")
async def payments_list(request: Request):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    rows = db.q("SELECT * FROM payments WHERE school_id=%s ORDER BY id DESC LIMIT 100", (school["id"],))
    return {"payments": [{"id": r["id"], "kind": r["kind"], "title": r["title"], "amount": float(r["amount"]), "method": r["method"], "status": r["status"], "ref": r.get("ref") or "", "created_at": str(r["created_at"])[:16]} for r in rows]}


# ============================== messages

@router.get("/api/messages")
async def messages_list(request: Request):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    rows = db.q("SELECT m.*, pe.name sender, s.name student FROM messages m LEFT JOIN people pe ON pe.id=m.from_id LEFT JOIN people s ON s.id=m.student_id WHERE m.school_id=%s ORDER BY m.id DESC LIMIT 50", (school["id"],))
    return {"messages": [{"id": r["id"], "from": r.get("sender") or "", "student": r.get("student") or "", "body": r["body"], "reply_to": r.get("reply_to"), "by_school": r.get("from_id") != None and r.get("to_id") is not None, "created_at": str(r["created_at"])[:16]} for r in rows]}


@router.post("/api/messages/reply")
async def messages_reply(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    d = body(data)
    m = db.q1("SELECT * FROM messages WHERE id=%s AND school_id=%s", (int(d.get("id") or 0), school["id"]))
    if not m:
        raise HTTPException(404, "الرسالة غير موجودة")
    text = (d.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "نص الرد مطلوب")
    db.x("INSERT INTO messages(school_id,from_id,to_id,student_id,body,reply_to) VALUES(%s,%s,%s,%s,%s,%s)",
         (school["id"], p["id"], m["from_id"], m.get("student_id"), text, m["id"]))
    parent = logic.get_person(m["from_id"])
    if parent and parent.get("tg_id"):
        await logic.notify(parent["tg_id"], f"↩️ <b>رد من إدارة {tg.esc(school['name'])}</b>\n{tg.esc(text)}")
    return {"ok": True}


# ============================== games

@router.get("/api/games")
async def games_list(request: Request):
    p = auth(request)
    p, school = ctx(p)
    rows = db.q("SELECT g.*, c.name class_name, s.name subject_name, pe.name teacher, "
                "(SELECT count(*) FROM game_results r WHERE r.game_id=g.id) plays FROM games g "
                "LEFT JOIN classes c ON c.id=g.class_id LEFT JOIN subjects s ON s.id=g.subject_id LEFT JOIN people pe ON pe.id=g.by_id "
                "WHERE g.school_id=%s ORDER BY g.id DESC LIMIT 100", (school["id"],))
    return {"games": [{"id": g["id"], "title": g["title"], "template": g["template"], "class_name": g.get("class_name") or "", "subject_name": g.get("subject_name") or "",
                       "teacher": g.get("teacher") or "", "status": g["status"], "count": len(g.get("payload") or []), "plays": g["plays"]} for g in rows],
            "templates": {"mcq": "اختيار من متعدد", "tf": "صح أم خطأ", "fill": "أكمل الفراغ", "match": "مطابقة", "memory": "بطاقات ذاكرة", "wheel": "عجلة الحظ"}}


@router.post("/api/games/ai")
async def game_ai(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    can_write(school)
    d = body(data)
    if not ai.enabled():
        raise HTTPException(503, "المساعد الذكي غير مفعّل (مفتاح Gemini غير مضبوط)")
    sub = db.q1("SELECT name FROM subjects WHERE id=%s AND school_id=%s", (int(d.get("subject_id") or 0), school["id"]))
    items = await ai.generate_questions(sub["name"] if sub else "عام", d.get("topic") or "", d.get("template") or "mcq", int(d.get("count") or 5))
    if not items:
        raise HTTPException(502, "تعذر توليد الأسئلة")
    title = d.get("title") or f"{sub['name'] if sub else 'عام'}: {(d.get('topic') or '')[:40]}"
    g = db.x("INSERT INTO games(school_id,class_id,subject_id,title,template,payload,status,by_id) VALUES(%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING *",
             (school["id"], d.get("class_id") or None, d.get("subject_id") or None, title, d.get("template") or "mcq", json.dumps(items, ensure_ascii=False),
              "approved" if is_mgr(p) else "submitted", p["id"]))
    return {"ok": True, "id": g["id"], "count": len(items)}


@router.get("/api/games/{gid}")
async def game_get(request: Request, gid: int):
    p = auth(request)
    p, school = ctx(p)
    g = db.q1("SELECT g.*, c.name class_name, s.name subject_name FROM games g LEFT JOIN classes c ON c.id=g.class_id LEFT JOIN subjects s ON s.id=g.subject_id WHERE g.id=%s AND g.school_id=%s", (gid, school["id"]))
    if not g:
        raise HTTPException(404, "اللعبة غير موجودة")
    res = db.q("SELECT r.*, pe.name FROM game_results r LEFT JOIN people pe ON pe.id=r.student_id WHERE r.game_id=%s ORDER BY r.score DESC, r.at LIMIT 20", (gid,))
    return {"game": {"id": g["id"], "title": g["title"], "template": g["template"], "status": g["status"], "class_name": g.get("class_name") or "",
                     "subject_name": g.get("subject_name") or "", "payload": g.get("payload") or []},
            "results": [{"name": r.get("name") or "", "score": float(r["score"]), "max_score": float(r["max_score"]), "at": str(r["at"])[:16]} for r in res]}


@router.post("/api/games/{gid}/status")
async def game_status(request: Request, gid: int, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    st = body(data).get("status")
    if st not in ("draft", "submitted", "approved", "rejected"):
        raise HTTPException(400, "حالة غير صالحة")
    if st in ("approved", "rejected") and not is_mgr(p):
        raise HTTPException(403, "الاعتماد للمدير")
    g = db.x("UPDATE games SET status=%s, approved_by=%s WHERE id=%s AND school_id=%s RETURNING *", (st, p["id"], gid, school["id"]))
    return {"ok": bool(g)}


@router.put("/api/games/{gid}")
async def game_update(request: Request, gid: int, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    d = body(data)
    db.x("UPDATE games SET title=COALESCE(%s,title), payload=COALESCE(%s::jsonb,payload), class_id=COALESCE(%s,class_id) WHERE id=%s AND school_id=%s",
         (d.get("title"), json.dumps(d["payload"], ensure_ascii=False) if isinstance(d.get("payload"), list) else None, d.get("class_id"), gid, school["id"]))
    return {"ok": True}


@router.delete("/api/games/{gid}")
async def game_del(request: Request, gid: int):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    db.x("DELETE FROM games WHERE id=%s AND school_id=%s", (gid, school["id"]))
    return {"ok": True}


# ============================== lessons

@router.get("/api/lessons")
async def lessons_list(request: Request):
    p = auth(request)
    p, school = ctx(p)
    rows = db.q("SELECT l.*, c.name class_name, s.name subject_name, pe.name teacher FROM lessons l LEFT JOIN classes c ON c.id=l.class_id "
                "LEFT JOIN subjects s ON s.id=l.subject_id LEFT JOIN people pe ON pe.id=l.by_id WHERE l.school_id=%s ORDER BY l.id DESC LIMIT 100", (school["id"],))
    return {"lessons": [{"id": l["id"], "title": l["title"], "body": l.get("body") or "", "class_name": l.get("class_name") or "", "subject_name": l.get("subject_name") or "",
                         "teacher": l.get("teacher") or "", "status": l["status"], "note": l.get("note") or "", "by_id": l.get("by_id"), "created_at": str(l["created_at"])[:10]} for l in rows]}


@router.post("/api/lessons")
async def lessons_add(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    can_write(school)
    d = body(data)
    if not (d.get("title") or "").strip():
        raise HTTPException(400, "عنوان الدرس مطلوب")
    l = db.x("INSERT INTO lessons(school_id,class_id,subject_id,title,body,status,by_id) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING *",
             (school["id"], d.get("class_id") or None, d.get("subject_id") or None, d.get("title"), d.get("body") or "",
              "approved" if is_mgr(p) else "submitted", p["id"]))
    if not is_mgr(p) and school.get("manager_tg"):
        await logic.notify(school["manager_tg"], f"📋 تحضير درس بانتظار الاعتماد: <b>{tg.esc(l['title'])}</b> من {tg.esc(p['name'])}")
    return {"ok": True, "id": l["id"]}


@router.post("/api/lessons/{lid}/decide")
async def lessons_decide(request: Request, lid: int, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    d = body(data)
    approve = bool(d.get("approve"))
    l = db.x("UPDATE lessons SET status=%s, note=%s, approved_by=%s WHERE id=%s AND school_id=%s RETURNING *",
             ("approved" if approve else "returned", d.get("note") or "", p["id"], lid, school["id"]))
    if l and l.get("by_id"):
        t = logic.get_person(l["by_id"])
        if t and t.get("tg_id"):
            await logic.notify(t["tg_id"], f"{'✅ اعتُمد' if approve else '↩️ أُعيد'} تحضير درسك <b>{tg.esc(l['title'])}</b>" + (f"\nملاحظة: {tg.esc(d.get('note') or '')}" if d.get("note") else ""))
    return {"ok": bool(l)}


@router.post("/api/lessons/{lid}/togame")
async def lesson_togame(request: Request, lid: int, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    d = body(data)
    l = db.q1("SELECT * FROM lessons WHERE id=%s AND school_id=%s", (lid, school["id"]))
    if not l:
        raise HTTPException(404, "الدرس غير موجود")
    if not ai.enabled():
        raise HTTPException(503, "المساعد الذكي غير مفعّل")
    sub = db.q1("SELECT name FROM subjects WHERE id=%s", (l.get("subject_id"),)) if l.get("subject_id") else None
    tpl = d.get("template") or "mcq"
    items = await ai.generate_questions(sub["name"] if sub else "عام", l["title"] + " — " + (l.get("body") or "")[:300], tpl, 5)
    if not items:
        raise HTTPException(502, "تعذر توليد الأسئلة")
    g = db.x("INSERT INTO games(school_id,class_id,subject_id,title,template,payload,status,by_id) VALUES(%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING *",
             (school["id"], l.get("class_id"), l.get("subject_id"), l["title"], tpl, json.dumps(items, ensure_ascii=False), "approved" if is_mgr(p) else "submitted", p["id"]))
    return {"ok": True, "game_id": g["id"]}


@router.delete("/api/lessons/{lid}")
async def lesson_del(request: Request, lid: int):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    db.x("DELETE FROM lessons WHERE id=%s AND school_id=%s AND (by_id=%s OR %s)", (lid, school["id"], p["id"], is_mgr(p)))
    return {"ok": True}


# ============================== media

@router.get("/api/media")
async def media_list(request: Request):
    p = auth(request)
    p, school = ctx(p)
    rows = db.q("SELECT m.*, c.name class_name FROM media_posts m LEFT JOIN classes c ON c.id=m.class_id WHERE m.school_id=%s ORDER BY m.id DESC LIMIT 50", (school["id"],))
    return {"posts": [{"id": m["id"], "kind": m["kind"], "title": m["title"], "body": m["body"], "class_name": m.get("class_name") or "", "created_at": str(m["created_at"])[:16]} for m in rows]}


@router.post("/api/media")
async def media_add(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    can_write(school)
    d = body(data)
    if not (d.get("title") or "").strip():
        raise HTTPException(400, "العنوان مطلوب")
    m = db.x("INSERT INTO media_posts(school_id,kind,title,body,class_id,by_id) VALUES(%s,%s,%s,%s,%s,%s) RETURNING *",
             (school["id"], d.get("kind") or "news", d.get("title"), d.get("body") or "", d.get("class_id") or None, p["id"]))
    if d.get("notify", True):
        kinds = {"news": "خبر", "activity": "نشاط", "achievement": "إنجاز"}
        txt = f"📰 <b>{tg.esc(school['name'])}</b> — [{kinds.get(d.get('kind'), '')}] <b>{tg.esc(m['title'])}</b>\n{tg.esc((m['body'] or '')[:800])}"
        if m.get("class_id"):
            for s in logic.class_students(m["class_id"]):
                await logic.notify_student_guardians(s["id"], txt)
        else:
            await logic.notify_roles(school["id"], ["teacher", "student", "parent"], txt)
    return {"ok": True, "id": m["id"]}


@router.delete("/api/media/{mid}")
async def media_del(request: Request, mid: int):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    db.x("DELETE FROM media_posts WHERE id=%s AND school_id=%s", (mid, school["id"]))
    return {"ok": True}


# ============================== certificates

def _cert_out(c):
    return {"id": c["id"], "student_id": c["student_id"], "student": c.get("student") or "", "kind": c.get("kind") or "", "title": c["title"],
            "serial": c.get("serial") or "", "token": c.get("token") or "", "revoked": bool(c.get("revoked")), "issued_at": str(c["issued_at"])[:10],
            "verify_url": f"{cfg.APP_BASE}/verify/{c.get('token')}"}


@router.get("/api/certificates")
async def certs_list(request: Request):
    p = auth(request)
    p, school = ctx(p)
    rows = db.q("SELECT c.*, pe.name student FROM certificates c LEFT JOIN people pe ON pe.id=c.student_id WHERE c.school_id=%s ORDER BY c.id DESC LIMIT 200", (school["id"],))
    return {"certificates": [_cert_out(c) for c in rows], "kinds": ["تفوق دراسي", "حضور ممتاز", "شكر وتقدير", "مشاركة متميزة", "إتمام حفظ"]}


@router.post("/api/certificates")
async def certs_issue(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    d = body(data)
    s = logic.get_person(int(d.get("student_id") or 0))
    if not s or s["school_id"] != school["id"]:
        raise HTTPException(404, "الطالب غير موجود")
    kind = d.get("kind") or "تفوق دراسي"
    serial = f"{date.today().year}-{logic.gen_code(4)}"
    token = logic.new_token()[:16].replace("-", "").replace("_", "")
    c = db.x("INSERT INTO certificates(school_id,student_id,kind,title,serial,token,issued_by,body) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
             (school["id"], s["id"], kind, d.get("title") or kind, serial, token, p["id"], d.get("body") or ""))
    c["student"] = s["name"]
    return {"ok": True, "certificate": _cert_out(c)}


@router.post("/api/certificates/{cid}/revoke")
async def certs_revoke(request: Request, cid: int):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    db.x("UPDATE certificates SET revoked=true WHERE id=%s AND school_id=%s", (cid, school["id"]))
    return {"ok": True}


@router.get("/api/certificates/{cid}/pdf")
async def certs_pdf(request: Request, cid: int):
    p = auth(request)
    p, school = ctx(p)
    c = db.q1("SELECT c.*, pe.name student FROM certificates c LEFT JOIN people pe ON pe.id=c.student_id WHERE c.id=%s AND c.school_id=%s", (cid, school["id"]))
    if not c or c.get("revoked"):
        raise HTTPException(404, "الشهادة غير متاحة")
    s = logic.get_person(c["student_id"]) or {"name": c.get("student") or ""}
    pdf = reports.cert_pdf(school, s, c, f"{cfg.APP_BASE}/verify/{c['token']}")
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="certificate-{c.get("serial")}.pdf"'})


# ============================== HR

@router.get("/api/hr")
async def hr_get(request: Request, day: str = ""):
    p = auth(request)
    p, school = ctx(p)
    d = day or str(logic.today())
    staff = db.q("SELECT p.id, p.name, p.role, h.check_in, h.check_out FROM people p LEFT JOIN hr_attendance h ON h.person_id=p.id AND h.date=%s "
                 "WHERE p.school_id=%s AND p.role IN ('teacher','classsup','deputy','manager') AND p.active ORDER BY p.name", (d, school["id"]))
    leaves = db.q("SELECT l.*, pe.name FROM leaves l JOIN people pe ON pe.id=l.person_id WHERE l.school_id=%s ORDER BY (l.status='pending') DESC, l.id DESC LIMIT 50", (school["id"],))
    pays = db.q("SELECT pr.*, pe.name FROM payrolls pr JOIN people pe ON pe.id=pr.person_id WHERE pr.school_id=%s ORDER BY pr.id DESC LIMIT 50", (school["id"],))
    return {"date": d, "staff": [{"id": s["id"], "name": s["name"], "role": s["role"], "check_in": str(s["check_in"])[11:16] if s.get("check_in") else "",
                                  "check_out": str(s["check_out"])[11:16] if s.get("check_out") else ""} for s in staff],
            "leaves": [{"id": l["id"], "person_id": l["person_id"], "name": l["name"], "kind": l.get("kind") or "", "from_date": str(l["from_date"]), "to_date": str(l["to_date"]),
                        "reason": l.get("reason") or "", "status": l["status"]} for l in leaves],
            "payrolls": [{"id": r["id"], "person_id": r["person_id"], "name": r["name"], "month": r.get("month") or "", "basic": float(r["basic"] or 0), "allowances": float(r["allowances"] or 0),
                          "bonus": float(r["bonus"] or 0), "advance": float(r["advance"] or 0), "deductions": float(r["deductions"] or 0), "net": float(r["net"] or 0), "status": r["status"]} for r in pays]}


@router.post("/api/hr/attendance")
async def hr_check(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    if p["role"] not in ("manager", "deputy", "teacher", "classsup"):
        raise HTTPException(403, "غير متاح")
    kind = body(data).get("kind") or "in"
    if kind == "in":
        db.x("INSERT INTO hr_attendance(school_id,person_id,date,check_in) VALUES(%s,%s,%s,now()) ON CONFLICT (person_id,date) DO UPDATE SET check_in=COALESCE(hr_attendance.check_in, now())", (school["id"], p["id"], logic.today()))
    else:
        db.x("INSERT INTO hr_attendance(school_id,person_id,date,check_out) VALUES(%s,%s,%s,now()) ON CONFLICT (person_id,date) DO UPDATE SET check_out=now()", (school["id"], p["id"], logic.today()))
    return {"ok": True}


@router.post("/api/hr/leaves")
async def hr_leave(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    d = body(data)
    try:
        frm = date.fromisoformat(str(d.get("from_date"))[:10])
        to = date.fromisoformat(str(d.get("to_date"))[:10])
    except Exception:
        raise HTTPException(400, "تواريخ غير صالحة")
    if to < frm:
        raise HTTPException(400, "تاريخ النهاية قبل البداية")
    l = db.x("INSERT INTO leaves(school_id,person_id,kind,from_date,to_date,reason,status) VALUES(%s,%s,%s,%s,%s,%s,'pending') RETURNING *",
             (school["id"], p["id"], d.get("kind") or "إجازة", frm, to, d.get("reason") or ""))
    if school.get("manager_tg"):
        import bot
        await logic.notify(school["manager_tg"], f"🏖 طلب إجازة من {tg.esc(p['name'])}: {frm} إلى {to} — {tg.esc(d.get('kind') or '')}\n{tg.esc(d.get('reason') or '')}",
                           {"inline_keyboard": [[{"text": "✅ موافقة", "callback_data": f"hr:la:{l['id']}"}, {"text": "❌ رفض", "callback_data": f"hr:lr:{l['id']}"}]]})
    return {"ok": True, "id": l["id"]}


@router.post("/api/hr/leaves/{lid}/decide")
async def hr_leave_decide(request: Request, lid: int, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    st = "approved" if body(data).get("approve") else "rejected"
    l = db.x("UPDATE leaves SET status=%s, decided_by=%s WHERE id=%s AND school_id=%s RETURNING *", (st, p["id"], lid, school["id"]))
    if l:
        per = logic.get_person(l["person_id"])
        if per and per.get("tg_id"):
            await logic.notify(per["tg_id"], f"{'✅ وُوفق على' if st == 'approved' else '❌ رُفض'} طلب إجازتك {l['from_date']} إلى {l['to_date']}.")
    return {"ok": bool(l)}


@router.post("/api/hr/payroll")
async def hr_payroll(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    d = body(data)
    per = logic.get_person(int(d.get("person_id") or 0))
    if not per or per["school_id"] != school["id"]:
        raise HTTPException(404, "الموظف غير موجود")
    nums = [float(d.get(k) or 0) for k in ("basic", "allowances", "bonus", "advance", "deductions")]
    basic, allow, bonus, adv, ded = nums
    net = basic + allow + bonus - adv - ded
    z = db.x("INSERT INTO payrolls(school_id,person_id,month,basic,allowances,bonus,advance,deductions,net,status) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'issued') RETURNING *",
             (school["id"], per["id"], d.get("month") or logic.now().strftime("%Y-%m"), basic, allow, bonus, adv, ded, net))
    if per.get("tg_id"):
        await logic.notify(per["tg_id"], f"💰 <b>قسيمة راتب — {tg.esc(school['name'])}</b>\nالشهر: {z['month']}\nالأساسي: {basic:g}\nالبدلات: {allow:g}\nالمكافأة: {bonus:g}\nالسلف: {adv:g}\nالخصومات: {ded:g}\n<b>الصافي: {net:g} ريال</b>")
    return {"ok": True, "id": z["id"], "net": net}


# ============================== reports

@router.get("/api/reports/student/{sid}.pdf")
async def rep_student(request: Request, sid: int):
    p = auth(request)
    p, school = ctx(p)
    s = logic.get_person(sid)
    if not s or s["school_id"] != school["id"]:
        raise HTTPException(404, "الطالب غير موجود")
    if p["role"] in ("student", "parent") and p["id"] != sid and p["role"] != "student":
        pass
    st = db.q("SELECT g.*, s.name subject_name FROM grades g JOIN subjects s ON s.id=g.subject_id WHERE g.student_id=%s ORDER BY g.date", (sid,))
    att = db.q("SELECT * FROM attendance WHERE student_id=%s ORDER BY date", (sid,))
    fees = db.q("SELECT * FROM fees WHERE student_id=%s", (sid,))
    pdf = reports.pdf_bytes(school, s, st, att, fees)
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="student-{sid}.pdf"'})


@router.get("/api/reports/school.xlsx")
async def rep_school(request: Request):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    return Response(reports.school_xlsx(school), media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="school.xlsx"'})


@router.get("/api/reports/class/{cid}.xlsx")
async def rep_class(request: Request, cid: int):
    p = auth(request)
    p, school = ctx(p)
    need_staff(p)
    c = db.q1("SELECT * FROM classes WHERE id=%s AND school_id=%s", (cid, school["id"]))
    if not c:
        raise HTTPException(404, "الصف غير موجود")
    return Response(reports.class_xlsx(school, c), media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="class-{cid}.xlsx"'})


@router.get("/api/reports/student/{sid}.xlsx")
async def rep_student_xlsx(request: Request, sid: int):
    p = auth(request)
    p, school = ctx(p)
    s = logic.get_person(sid)
    if not s or s["school_id"] != school["id"]:
        raise HTTPException(404, "الطالب غير موجود")
    return Response(reports.student_xlsx(school, s), media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="student-{sid}.xlsx"'})


# ============================== my (student/parent/teacher read views)

@router.get("/api/my")
async def my_view(request: Request, student_id: int = 0):
    p = auth(request)
    p, school = ctx(p)
    sid = p["id"] if p["role"] == "student" else None
    if p["role"] == "parent":
        kid, kids = __import__("botui").active_child(p) if False else (None, None)
        ch = student_id or (p.get("meta") or {}).get("child_id")
        own = db.q("SELECT s.id FROM parent_students ps JOIN people s ON s.id=ps.student_id WHERE ps.parent_id=%s AND s.active ORDER BY s.name", (p["id"],))
        ids = [r["id"] for r in own]
        if not ids:
            return {"error": "لم يُربط أي ابن بحسابك"}
        sid = ch if ch in ids else ids[0]
    elif p["role"] in ("teacher", "classsup"):
        cls = logic.teacher_classes(school["id"], p["id"])
        today = logic.today()
        wd = (today.weekday() + 2) % 7
        out = []
        for c in cls:
            row = db.q("SELECT t.period, s.name subject_name FROM timetable t LEFT JOIN subjects s ON s.id=t.subject_id WHERE t.class_id=%s AND t.day=%s ORDER BY t.period", (c["id"], wd))
            out.append({"id": c["id"], "name": c["name"], "students": db.q1("SELECT count(*) c FROM class_students WHERE class_id=%s", (c["id"],))["c"],
                        "today": [{"period": r["period"], "subject": r.get("subject_name") or ""} for r in row]})
        return {"teacher": True, "classes": out, "day": cfg.DAY_NAMES[wd]}
    if not sid:
        raise HTTPException(400, "student_id مطلوب")
    s = logic.get_person(sid)
    if not s or s["school_id"] != school["id"]:
        raise HTTPException(404, "الطالب غير موجود")
    cls = logic.student_class(sid)
    grades = db.q("SELECT g.*, s.name subject_name FROM grades g JOIN subjects s ON s.id=g.subject_id WHERE g.student_id=%s ORDER BY g.id DESC LIMIT 40", (sid,))
    att = db.q("SELECT date, status FROM attendance WHERE student_id=%s ORDER BY date DESC LIMIT 30", (sid,))
    cnt = db.q1("SELECT count(*) FILTER (WHERE status='present') p, count(*) FILTER (WHERE status='absent') a, count(*) FILTER (WHERE status='late') l, count(*) FILTER (WHERE status='excused') e FROM attendance WHERE student_id=%s AND date >= date_trunc('month', CURRENT_DATE)", (sid,)) or {}
    avg = db.q1("SELECT round(avg(score/max_score*100),1) a FROM grades WHERE student_id=%s AND max_score>0", (sid,))
    hw = db.q("SELECT h.*, s.name subject_name, (hs.done IS TRUE) done FROM homework h LEFT JOIN subjects s ON s.id=h.subject_id LEFT JOIN homework_submissions hs ON hs.homework_id=h.id AND hs.student_id=%s WHERE h.class_id=%s ORDER BY h.id DESC LIMIT 10", (sid, cls["id"] if cls else 0))
    fees = db.q("SELECT * FROM fees WHERE student_id=%s ORDER BY id", (sid,))
    tt = []
    if cls:
        tt = db.q("SELECT t.day, t.period, s.name subject_name FROM timetable t LEFT JOIN subjects s ON s.id=t.subject_id WHERE t.class_id=%s ORDER BY t.day, t.period", (cls["id"],))
    certs = db.q("SELECT id, title, serial, token, issued_at FROM certificates WHERE student_id=%s AND revoked=false ORDER BY id DESC", (sid,))
    ann = db.q("SELECT title, body, created_at FROM announcements WHERE school_id=%s AND audience IN ('all','students','parents') ORDER BY id DESC LIMIT 10", (school["id"],))
    media = db.q("SELECT id, kind, title, body, created_at FROM media_posts WHERE school_id=%s ORDER BY id DESC LIMIT 10", (school["id"],))
    return {"student": {"id": s["id"], "name": s["name"], "code": s["code"], "class_name": cls["name"] if cls else ""},
            "avg": avg.get("a") if avg else None, "attendance_summary": cnt,
            "grades": [{"subject": g["subject_name"], "exam_type": g["exam_type"], "term": g["term"], "score": float(g["score"]) if g["score"] is not None else None, "max_score": float(g["max_score"] or 100), "date": str(g["date"])} for g in grades],
            "attendance": [{"date": str(a["date"]), "status": a["status"], "label": cfg.ATT_STATUS.get(a["status"], a["status"])} for a in att],
            "homework": [{"id": h["id"], "title": h["title"], "body": h.get("body") or "", "subject": h.get("subject_name") or "", "due_date": str(h["due_date"]) if h.get("due_date") else "", "done": h["done"]} for h in hw],
            "fees": [{"id": f["id"], "title": f["title"], "amount": float(f["amount"]), "paid": float(f["paid"]), "due_date": str(f["due_date"]) if f.get("due_date") else ""} for f in fees],
            "timetable": [{"day": r["day"], "period": r["period"], "subject": r.get("subject_name") or ""} for r in tt], "days": cfg.DAY_NAMES,
            "certificates": [{"id": c["id"], "title": c["title"], "serial": c["serial"], "verify_url": f"{cfg.APP_BASE}/verify/{c['token']}"} for c in certs],
            "announcements": [{"title": a["title"], "body": a["body"], "created_at": str(a["created_at"])[:10]} for a in ann],
            "media": [{"id": m["id"], "kind": m["kind"], "title": m["title"], "body": m["body"]} for m in media]}


@router.post("/api/my/homework/{hid}/done")
async def my_hw_done(request: Request, hid: int):
    p = auth(request)
    p, school = ctx(p)
    h = db.q1("SELECT * FROM homework WHERE id=%s AND school_id=%s", (hid, school["id"]))
    if not h:
        raise HTTPException(404, "الواجب غير موجود")
    sid = p["id"] if p["role"] == "student" else None
    if p["role"] == "parent":
        ids = [r["student_id"] for r in db.q("SELECT student_id FROM parent_students WHERE parent_id=%s", (p["id"],))]
        sid = (p.get("meta") or {}).get("child_id") or (ids[0] if ids else None)
    if not sid:
        raise HTTPException(403, "غير متاح")
    db.x("INSERT INTO homework_submissions(homework_id,student_id,done) VALUES(%s,%s,true) ON CONFLICT (homework_id,student_id) DO UPDATE SET done=true, at=now()", (hid, sid))
    return {"ok": True}


@router.post("/api/my/message")
async def my_message(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    text = (body(data).get("text") or "").strip()
    if not text:
        raise HTTPException(400, "نص الرسالة مطلوب")
    sid = None
    if p["role"] == "parent":
        ids = [r["student_id"] for r in db.q("SELECT student_id FROM parent_students WHERE parent_id=%s", (p["id"],))]
        sid = (p.get("meta") or {}).get("child_id") or (ids[0] if ids else None)
    m = db.x("INSERT INTO messages(school_id,from_id,student_id,body) VALUES(%s,%s,%s,%s) RETURNING *", (school["id"], p["id"], sid, text))
    s = logic.get_person(sid) if sid else None
    txt = f"✉️ رسالة من {tg.esc(p['name'])}" + (f" عن الطالب {tg.esc(s['name'])}" if s else "") + f":\n{tg.esc(text)}"
    if school.get("manager_tg"):
        await logic.notify(school["manager_tg"], txt)
    return {"ok": True, "id": m["id"]}


# ============================== AI

@router.post("/api/ai/ask")
async def ai_ask(request: Request, data: dict = Body(...)):
    import bot_extra
    p = auth(request)
    p, school = ctx(p)
    q = (body(data).get("q") or "").strip()
    if not q:
        raise HTTPException(400, "اكتب سؤالك")
    if not ai.enabled():
        raise HTTPException(503, "المساعد الذكي غير مفعّل حالياً")
    ctx_txt = bot_extra.ai_context(p, school)
    ans = await ai.tutor(q, ctx_txt, p["role"])
    db.x("INSERT INTO ai_log(school_id,person_id,role,prompt,ok) VALUES(%s,%s,%s,%s,%s)",
         (school["id"] if school else None, p["id"], p["role"], q[:500], bool(ans)))
    if not ans:
        raise HTTPException(502, "تعذر الاتصال بالمساعد الذكي")
    return {"ok": True, "answer": ans}


# ============================== subscription

@router.get("/api/subscription")
async def subscription_view(request: Request):
    p = auth(request)
    p, school = ctx(p)
    pay = db.q("SELECT * FROM payments WHERE school_id=%s ORDER BY id DESC LIMIT 10", (school["id"],))
    return {"status_text": logic.status_text(school), "plan": school.get("plan"), "plan_name": logic.plan_info(school.get("plan") or "regular")["name"] if school.get("plan") != "trial" else "تجربة",
            "expires": str(school.get("plan_expires_at") or school.get("trial_ends_at") or "")[:10], "max_students": logic.max_students(school),
            "students": logic.count_students(school["id"]), "plans": db.plans(), "trial_days": db.setting("trial_days", 14),
            "wallet_number": db.setting("wallet_number", ""), "wallet_name": db.setting("wallet_name", ""),
            "payments": [{"id": x["id"], "title": x["title"], "amount": float(x["amount"]), "method": x["method"], "status": x["status"], "ref": x.get("ref") or "", "created_at": str(x["created_at"])[:16]} for x in pay]}


@router.post("/api/subscription/local")
async def subscription_local(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    d = body(data)
    plan = d.get("plan") if d.get("plan") in ("regular", "premium") else "regular"
    method = d.get("method") or "jeeb"
    ref = (d.get("ref") or "").strip()
    if not ref:
        raise HTTPException(400, "رقم العملية / المرجع مطلوب")
    amount = int(logic.plan_info(plan).get("price_yer", 5000))
    pay = logic.create_payment(school["id"], "subscription", amount, method, title=f"اشتراك {logic.plan_info(plan)['name']} — {school['name']}",
                               ref=ref, person_id=p["id"], meta={"plan": plan, "days": 30})
    if cfg.ADMIN_TG:
        mname = {"jeeb": "جيب", "onecash": "ONE Cash", "cash": "كاش"}.get(method, method)
        await logic.notify(cfg.ADMIN_TG, f"💳 <b>طلب دفع محلي جديد #{pay['id']}</b>\nالمدرسة: {tg.esc(school['name'])}\nالباقة: {logic.plan_info(plan)['name']} — {amount} ريال ({mname})\nالمرجع: {tg.esc(ref)}\nمن: {tg.esc(p['name'])}",
                           {"inline_keyboard": [[{"text": "✅ تأكيد", "callback_data": f"pay:ok:{pay['id']}"}, {"text": "❌ رفض", "callback_data": f"pay:no:{pay['id']}"}]]})
    return {"ok": True, "payment_id": pay["id"]}


@router.post("/api/subscription/code")
async def subscription_code(request: Request, data: dict = Body(...)):
    p = auth(request)
    p, school = ctx(p)
    need_manager(p)
    code = (body(data).get("code") or "").strip().upper()
    inv = db.q1("SELECT * FROM invites WHERE upper(code)=%s AND role='sub_code'", (code,))
    if not inv or inv["uses"] >= inv["max_uses"]:
        raise HTTPException(400, "الكود غير صحيح أو مستخدم")
    meta = inv.get("meta") or {}
    plan = meta.get("plan", "regular")
    days = int(meta.get("days", 30))
    db.x("UPDATE invites SET uses=uses+1 WHERE code=%s", (code,))
    sc = logic.extend_subscription(school["id"], plan, days)
    return {"ok": True, "plan": plan, "days": days, "expires": str(sc["plan_expires_at"])[:10]}


# ============================== supervisor admin

@router.get("/api/admin/stats")
async def admin_stats(request: Request):
    p = auth(request)
    need_supervisor(p)
    return {"schools": db.q1("SELECT count(*) c FROM schools")["c"],
            "active": db.q1("SELECT count(*) c FROM schools WHERE plan<>'trial' AND plan_expires_at>now() AND status<>'suspended'")["c"],
            "trial": db.q1("SELECT count(*) c FROM schools WHERE plan='trial' AND trial_ends_at>now() AND status<>'suspended'")["c"],
            "expired": db.q1("SELECT count(*) c FROM schools WHERE status<>'suspended' AND ((plan='trial' AND (trial_ends_at IS NULL OR trial_ends_at<=now())) OR (plan<>'trial' AND (plan_expires_at IS NULL OR plan_expires_at<=now())))")["c"],
            "suspended": db.q1("SELECT count(*) c FROM schools WHERE status='suspended'")["c"],
            "students": db.q1("SELECT count(*) c FROM people WHERE role='student' AND active")["c"],
            "teachers": db.q1("SELECT count(*) c FROM people WHERE role='teacher' AND active")["c"],
            "revenue": float(db.q1("SELECT coalesce(sum(amount),0) s FROM payments WHERE status='confirmed' AND kind='subscription'")["s"]),
            "pending_payments": db.q1("SELECT count(*) c FROM payments WHERE status='pending'")["c"],
            "games": db.q1("SELECT count(*) c FROM games")["c"], "certificates": db.q1("SELECT count(*) c FROM certificates")["c"],
            "ai_calls": db.q1("SELECT count(*) c FROM ai_log")["c"]}


@router.get("/api/admin/schools")
async def admin_schools(request: Request, q: str = ""):
    p = auth(request)
    need_supervisor(p)
    sql = ("SELECT s.*, (SELECT count(*) FROM people p WHERE p.school_id=s.id AND p.role='student' AND p.active) students, "
           "(SELECT count(*) FROM people p WHERE p.school_id=s.id AND p.role='teacher' AND p.active) teachers, "
           "(SELECT name FROM people p WHERE p.school_id=s.id AND p.role='manager' ORDER BY id LIMIT 1) manager, "
           "(SELECT tg_id FROM people p WHERE p.school_id=s.id AND p.role='manager' ORDER BY id LIMIT 1) manager_tg, "
           "(SELECT count(*) FROM payments p WHERE p.school_id=s.id AND p.status='pending') pending "
           "FROM schools s")
    args = ()
    if q.strip():
        sql += " WHERE s.name ILIKE %s OR s.code ILIKE %s"
        args = ("%" + q.strip() + "%", "%" + q.strip() + "%")
    sql += " ORDER BY s.id DESC LIMIT 200"
    rows = db.q(sql, args)
    out = []
    for s in rows:
        s2 = logic.refreshed_school(s)
        out.append({"id": s["id"], "code": s["code"], "name": s["name"], "stage": s.get("stage") or "", "city": s.get("city") or "", "phone": s.get("phone") or "",
                    "manager": s.get("manager") or "", "manager_tg": s.get("manager_tg"), "plan": s.get("plan"), "status": s2.get("status"),
                    "status_text": logic.status_text(s2), "students": s["students"], "teachers": s["teachers"], "max_students": logic.max_students(s2),
                    "trial_ends_at": str(s.get("trial_ends_at") or "")[:10], "plan_expires_at": str(s.get("plan_expires_at") or "")[:10], "pending": s["pending"],
                    "created_at": str(s["created_at"])[:10]})
    return {"schools": out}


@router.post("/api/admin/schools/{sid}/action")
async def admin_school_action(request: Request, sid: int, data: dict = Body(...)):
    p = auth(request)
    need_supervisor(p)
    d = body(data)
    act = d.get("action")
    s = logic.get_school(sid)
    if not s:
        raise HTTPException(404, "المدرسة غير موجودة")
    if act == "suspend":
        db.x("UPDATE schools SET status='suspended' WHERE id=%s", (sid,))
        if s.get("manager_tg"):
            await logic.notify(s["manager_tg"], "⏸ تم إيقاف مدرستك مؤقتاً. تواصل مع إدارة المنصة.")
    elif act == "activate":
        db.x("UPDATE schools SET status=%s WHERE id=%s", ("trial" if s.get("plan") == "trial" else "active", sid))
        if s.get("manager_tg"):
            await logic.notify(s["manager_tg"], "✅ أُعيد تشغيل مدرستك. أهلاً بك.")
    elif act == "extend_trial":
        days = int(d.get("days") or 14)
        base = max(s.get("trial_ends_at") or logic.now(), logic.now()) if s.get("plan") == "trial" else logic.now()
        db.x("UPDATE schools SET plan='trial', status='trial', trial_ends_at=%s, max_students=%s WHERE id=%s", (base + timedelta(days=days), int(db.setting("trial_max_students", 50) or 50), sid))
        if s.get("manager_tg"):
            await logic.notify(s["manager_tg"], f"🎁 مُددت تجربتك {days} يوماً حتى {base.date() + timedelta(days=days)}.")
    elif act == "extend_plan":
        plan = d.get("plan") or ("premium" if s.get("plan") == "premium" else "regular")
        days = int(d.get("days") or 30)
        sc = logic.extend_subscription(sid, plan, days)
        if s.get("manager_tg"):
            await logic.notify(s["manager_tg"], f"✅ فُعّل اشتراك {logic.plan_info(plan)['name']} لمدة {days} يوم. ينتهي {sc['plan_expires_at'].date()}.")
    elif act == "message":
        if s.get("manager_tg"):
            await logic.notify(s["manager_tg"], "✉️ <b>رسالة من إدارة المنصة</b>\n" + tg.esc(d.get("text") or ""))
    else:
        raise HTTPException(400, "إجراء غير معروف")
    s2 = logic.refreshed_school(logic.get_school(sid))
    return {"ok": True, "status": s2.get("status"), "status_text": logic.status_text(s2)}


@router.get("/api/admin/payments")
async def admin_payments(request: Request):
    p = auth(request)
    need_supervisor(p)
    rows = db.q("SELECT p.*, s.name school_name FROM payments p LEFT JOIN schools s ON s.id=p.school_id ORDER BY (p.status='pending') DESC, p.id DESC LIMIT 100")
    return {"payments": [{"id": r["id"], "school_id": r["school_id"], "school": r.get("school_name") or "", "kind": r["kind"], "title": r["title"], "amount": float(r["amount"]),
                          "method": r["method"], "status": r["status"], "ref": r.get("ref") or "", "created_at": str(r["created_at"])[:16]} for r in rows]}


@router.post("/api/admin/payments/{pid}/decide")
async def admin_payment_decide(request: Request, pid: int, data: dict = Body(...)):
    p = auth(request)
    need_supervisor(p)
    if body(data).get("approve"):
        r = await logic.confirm_payment(pid, p.get("tg_id"))
        return {"ok": bool(r), "status": "confirmed" if r else "unchanged"}
    await logic.reject_payment(pid, p.get("tg_id"))
    return {"ok": True, "status": "rejected"}


@router.get("/api/admin/settings")
async def admin_settings_get(request: Request):
    p = auth(request)
    need_supervisor(p)
    return {"plans": db.plans(), "trial_days": db.setting("trial_days", 14), "trial_max_students": db.setting("trial_max_students", 50),
            "periods": db.setting("periods", 7), "wallet_number": db.setting("wallet_number", ""), "wallet_name": db.setting("wallet_name", ""),
            "ai_enabled": ai.enabled()}


@router.put("/api/admin/settings")
async def admin_settings_set(request: Request, data: dict = Body(...)):
    p = auth(request)
    need_supervisor(p)
    d = body(data)
    if isinstance(d.get("plans"), dict):
        pl = db.plans()
        for k in ("regular", "premium"):
            if isinstance(d["plans"].get(k), dict):
                for f in ("name", "price_yer", "stars", "max_students"):
                    if f in d["plans"][k]:
                        v = d["plans"][k][f]
                        pl.setdefault(k, {})[f] = v if f == "name" else int(float(v or 0))
        db.set_setting("plans", pl)
    for k in ("trial_days", "trial_max_students", "periods"):
        if d.get(k) is not None:
            db.set_setting(k, int(float(d[k])))
    for k in ("wallet_number", "wallet_name"):
        if d.get(k) is not None:
            db.set_setting(k, str(d[k]))
    return {"ok": True}


@router.get("/api/admin/codes")
async def admin_codes(request: Request):
    p = auth(request)
    need_supervisor(p)
    rows = db.q("SELECT i.*, s.name school_name FROM invites i LEFT JOIN schools s ON s.id=i.school_id WHERE i.role='sub_code' ORDER BY i.created_at DESC LIMIT 50")
    return {"codes": [{"code": r["code"], "plan": (r.get("meta") or {}).get("plan", "regular"), "days": (r.get("meta") or {}).get("days", 30),
                       "uses": r["uses"], "max_uses": r["max_uses"], "school": r.get("school_name") or "عام", "created_at": str(r["created_at"])[:16]} for r in rows]}


@router.post("/api/admin/codes")
async def admin_codes_create(request: Request, data: dict = Body(...)):
    p = auth(request)
    need_supervisor(p)
    d = body(data)
    plan = d.get("plan") if d.get("plan") in ("regular", "premium") else "regular"
    days = int(d.get("days") or 30)
    school_id = d.get("school_id") or None
    max_uses = int(d.get("max_uses") or 1)
    code = "SUB-" + logic.gen_code(3) + "-" + logic.gen_code(3)
    db.x("INSERT INTO invites(code,school_id,role,max_uses,meta,created_by) VALUES(%s,%s,'sub_code',%s,%s::jsonb,%s)",
         (code, school_id, max_uses, json.dumps({"plan": plan, "days": days}), p["id"]))
    return {"ok": True, "code": code}


@router.post("/api/admin/broadcast")
async def admin_broadcast(request: Request, data: dict = Body(...)):
    p = auth(request)
    need_supervisor(p)
    text = (body(data).get("text") or "").strip()
    if not text:
        raise HTTPException(400, "نص الرسالة مطلوب")
    n = 0
    for m in db.q("SELECT DISTINCT tg_id FROM people WHERE role='manager' AND tg_id IS NOT NULL AND active"):
        await logic.notify(m["tg_id"], "📣 <b>رسالة من إدارة المنصة</b>\n" + tg.esc(text))
        n += 1
    return {"ok": True, "sent": n}


@router.get("/api/admin/schools/{sid}/detail")
async def admin_school_detail(request: Request, sid: int):
    p = auth(request)
    need_supervisor(p)
    s = logic.get_school(sid)
    if not s:
        raise HTTPException(404, "المدرسة غير موجودة")
    pay = db.q("SELECT * FROM payments WHERE school_id=%s ORDER BY id DESC LIMIT 10", (sid,))
    return {"school": {k: (str(v)[:19] if hasattr(v, "isoformat") else v) for k, v in s.items()},
            "payments": [{"id": x["id"], "title": x["title"], "amount": float(x["amount"]), "method": x["method"], "status": x["status"], "ref": x.get("ref") or "", "created_at": str(x["created_at"])[:16]} for x in pay]}


@router.get("/verify/{token}", response_class=HTMLResponse)
async def verify_cert(token: str):
    c = db.q1("SELECT c.*, pe.name student, s.name school FROM certificates c LEFT JOIN people pe ON pe.id=c.student_id LEFT JOIN schools s ON s.id=c.school_id WHERE c.token=%s", (token,))
    if not c:
        return HTMLResponse(_verify_html("غير موجودة", "لم نعثر على شهادة بهذا الرابط.", False), status_code=404)
    if c.get("revoked"):
        return HTMLResponse(_verify_html("شهادة ملغاة", "هذه الشهادة أُلغيت من المدرسة.", False))
    return HTMLResponse(_verify_html(c["title"], f"ممنوحة للطالب/ة: {c.get('student') or ''}\\nالمدرسة: {c.get('school') or ''}\\nالنوع: {c.get('kind') or ''}\\nرقم التسلسل: {c.get('serial')}\\nتاريخ الإصدار: {str(c.get('issued_at'))[:10]}", True))


def _verify_html(title, lines, ok):
    cls = "#1c7c54" if ok else "#b3261e"
    icon = "✅" if ok else "⚠️"
    li = "".join(f"<li>{tg.esc(x)}</li>" for x in str(lines).split("\n"))
    return f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>تحقق من شهادة — المدرسة الذكية</title>
<style>body{{font-family:system-ui,'Segoe UI',Tahoma,sans-serif;background:#f7f6f2;color:#12243b;margin:0;display:flex;min-height:100vh;align-items:center;justify-content:center}}
.card{{background:#fff;border-radius:18px;padding:32px 26px;max-width:420px;width:90%;box-shadow:0 10px 30px rgba(18,36,59,.12);text-align:center;border-top:6px solid {cls}}}
h1{{font-size:22px;margin:6px 0 14px}}.ic{{font-size:44px}}ul{{list-style:none;padding:0;margin:0;line-height:2;font-size:15px}}
.f{{margin-top:20px;font-size:12px;color:#8a8f98}}</style></head><body><div class="card"><div class="ic">{icon}</div>
<h1>شهادة: {tg.esc(title)}</h1><ul>{li}</ul><div class="f">التحقق الإلكتروني — المدرسة الذكية من Creative Media</div></div></body></html>"""