"""Smoke test for المدرسة الذكية: DB logic + FastAPI endpoints (TG_DRY=1)."""
import asyncio
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TG_DRY", "1")
os.environ.setdefault("BOT_TOKEN", "123:abc")
os.environ.setdefault("ADMIN_TG", "980014796")

import db
import logic
import reports
import config as cfg

FAILS = []


def check(name, cond, extra=""):
    if cond:
        print("OK  ", name)
    else:
        print("FAIL", name, extra)
        FAILS.append(name)


async def seed():
    db.init()
    sup = logic.ensure_supervisor()
    school, mgr = logic.register_school(980014796, "مدرسة الاختبار")
    t = logic.add_teacher(school["id"], "أستاذ أحمد", "770000001")
    c = db.x("INSERT INTO classes(school_id,name,grade,teacher_id) VALUES(%s,%s,%s,%s) RETURNING *",
             (school["id"], "الصف السادس أ", "ابتدائي", t["id"]))
    s1 = logic.add_student(school["id"], "محمد علي", c["id"], "علي محمد", "771111111")
    s2 = logic.add_student(school["id"], "سارة حسن", c["id"], "حسن", "772222222")
    subs = logic.school_subjects(school["id"])
    sub = subs[0]
    await logic.save_attendance(school, c["id"], date.today(), {s1["id"]: "present", s2["id"]: "absent"}, mgr["id"])
    g = await logic.add_grade(school, s1["id"], sub["id"], "الفصل الأول", "شهري", 85, 100, mgr["id"])
    hw = await logic.add_homework(school, c["id"], sub["id"], "واجب القراءة", "اقرأ الدرس الأول", date.today() + timedelta(days=2), mgr["id"])
    ann = await logic.add_announcement(school, "اجتماع", "اجتماع أولياء الأمور الخميس", "all", mgr["id"])
    game = db.x("INSERT INTO games(school_id,class_id,subject_id,title,template,payload,status,by_id) VALUES(%s,%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING *",
                (school["id"], c["id"], sub["id"], "لعبة الكسور", "mcq",
                 '[{"q":"1/2 + 1/2 = ?","o":["1","1/2","2","0"],"a":0}]', "approved", mgr["id"]))
    db.x("INSERT INTO game_results(game_id,student_id,score,max_score) VALUES(%s,%s,%s,%s)", (game["id"], s1["id"], 10, 10))
    les = db.x("INSERT INTO lessons(school_id,class_id,subject_id,title,body,status,by_id) VALUES(%s,%s,%s,%s,%s,'approved',%s) RETURNING *",
               (school["id"], c["id"], sub["id"], "الكسور", "مقدمة في الكسور", t["id"]))
    media = db.x("INSERT INTO media_posts(school_id,kind,title,body,by_id) VALUES(%s,'news',%s,%s,%s) RETURNING *",
                 (school["id"], "فوز المدرسة", "حصلت المدرسة على المركز الأول", mgr["id"]))
    fee = db.x("INSERT INTO fees(school_id,student_id,title,amount,due_date) VALUES(%s,%s,%s,%s,%s) RETURNING *",
               (school["id"], s1["id"], "قسط أول", 20000, date.today() + timedelta(days=10)))
    cert = db.x("INSERT INTO certificates(school_id,student_id,kind,title,serial,token,issued_by,body) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (school["id"], s1["id"], "تفوق دراسي", "شهادة تفوق", "2026-0001", "tok1234567890", mgr["id"], ""));
    cert["student"] = s1["name"]
    db.x("INSERT INTO leaves(school_id,person_id,kind,from_date,to_date,reason,status) VALUES(%s,%s,'إجازة',%s,%s,%s,'pending')",
         (school["id"], t["id"], date.today(), date.today() + timedelta(days=1), "ظرف طارئ"))
    db.x("INSERT INTO hr_attendance(school_id,person_id,date,check_in) VALUES(%s,%s,%s,now())", (school["id"], t["id"], date.today()))
    db.x("INSERT INTO messages(school_id,from_id,student_id,body) VALUES(%s,%s,%s,%s)", (school["id"], s1["id"], s1["id"], "متى الاختبار؟"))

    # reports
    grades = db.q("SELECT g.*, s.name subject_name FROM grades g JOIN subjects s ON s.id=g.subject_id WHERE g.student_id=%s ORDER BY g.date", (s1["id"],))
    att = db.q("SELECT * FROM attendance WHERE student_id=%s ORDER BY date", (s1["id"],))
    fees = db.q("SELECT * FROM fees WHERE student_id=%s", (s1["id"],))
    pdf = reports.pdf_bytes(school, s1, grades, att, fees)
    check("pdf_bytes", isinstance(pdf, (bytes, bytearray)) and pdf[:4] == b"%PDF" and len(pdf) > 2000, len(pdf))
    xls = reports.school_xlsx(school)
    check("school_xlsx", xls[:2] == b"PK" and len(xls) > 2000, len(xls))
    xc = reports.class_xlsx(school, c)
    check("class_xlsx", xc[:2] == b"PK" and len(xc) > 1000, len(xc))
    xs = reports.student_xlsx(school, s1)
    check("student_xlsx", xs[:2] == b"PK" and len(xs) > 1000, len(xs))
    cp = reports.cert_pdf(school, s1, cert, "https://example.com/verify/tok1234567890")
    check("cert_pdf", cp[:4] == b"%PDF" and len(cp) > 2000, len(cp))
    return dict(sup=sup, school=school, mgr=mgr, teacher=t, cls=c, s1=s1, s2=s2, sub=sub, game=game, lesson=les, cert=cert, fee=fee, hw=hw)


def run_api(ctx):
    from fastapi.testclient import TestClient
    import app as appmod

    with TestClient(appmod.app) as cl:
        r = cl.get("/health")
        check("/health", r.status_code == 200 and r.json().get("ok") is True, r.text[:200])
        r = cl.get("/")
        check("/ root", r.status_code in (200, 307, 302), r.status_code)
        r = cl.get("/dash/")
        check("/dash/", r.status_code == 200 and "المدرسة الذكية" in r.text, r.status_code)
        r = cl.get("/dash/app.js")
        check("/dash/app.js", r.status_code == 200 and len(r.text) > 5000, r.status_code)

        H = {"X-Token": ctx["mgr"]["token"]}
        r = cl.get("/api/me", headers=H)
        j = r.json() if r.status_code == 200 else {}
        check("/api/me", r.status_code == 200 and j.get("person", {}).get("role") == "manager", r.text[:200])
        r = cl.get("/api/me")
        check("/api/me 401", r.status_code == 401, r.status_code)

        r = cl.get("/api/overview", headers=H)
        check("/api/overview", r.status_code == 200 and "fees" in r.json(), r.text[:200])

        r = cl.post("/api/students", headers=H, json={"name": "طالب جديد", "class_id": ctx["cls"]["id"], "guardian_phone": "773333333"})
        check("POST /api/students", r.status_code == 200 and r.json().get("ok"), r.text[:200])
        new_sid = r.json().get("student", {}).get("id") if r.status_code == 200 else None

        r = cl.post("/api/students/import", headers=H, json={"rows": [{"name": "طالب مستورد 1", "class": "الصف الأول"}, {"name": "طالب مستورد 2", "class": "الصف السادس أ"}]})
        check("POST /api/students/import", r.status_code == 200 and r.json().get("added") == 2, r.text[:200])

        r = cl.get("/api/students", headers=H)
        check("GET /api/students", r.status_code == 200 and len(r.json().get("students", [])) >= 4, r.text[:200])

        r = cl.get("/api/teachers", headers=H)
        check("GET /api/teachers", r.status_code == 200 and len(r.json().get("teachers", [])) >= 1)
        r = cl.get("/api/classes", headers=H)
        check("GET /api/classes", r.status_code == 200 and len(r.json().get("classes", [])) >= 2)
        r = cl.get("/api/subjects", headers=H)
        check("GET /api/subjects", r.status_code == 200 and len(r.json().get("subjects", [])) >= 1)

        # timetable auto
        r = cl.post("/api/timetable/auto", headers=H, json={"class_id": ctx["cls"]["id"]})
        check("POST /api/timetable/auto", r.status_code == 200 and r.json().get("ok"), r.text[:200])
        r = cl.get(f"/api/timetable?class_id={ctx['cls']['id']}", headers=H)
        check("GET /api/timetable", r.status_code == 200 and len(r.json().get("slots", [])) > 0, r.text[:200])

        # attendance
        r = cl.get(f"/api/attendance?class_id={ctx['cls']['id']}", headers=H)
        check("GET /api/attendance", r.status_code == 200 and len(r.json().get("students", [])) >= 2, r.text[:200])
        marks = {str(ctx["s1"]["id"]): "present", str(ctx["s2"]["id"]): "late"}
        if new_sid:
            marks[str(new_sid)] = "excused"
        r = cl.post("/api/attendance", headers=H, json={"class_id": ctx["cls"]["id"], "day": str(date.today()), "marks": marks})
        check("POST /api/attendance", r.status_code == 200, r.text[:200])

        # grades
        r = cl.get(f"/api/grades?class_id={ctx['cls']['id']}&subject_id={ctx['sub']['id']}&exam_type=شهري&term=الفصل الأول", headers=H)
        check("GET /api/grades", r.status_code == 200 and len(r.json().get("students", [])) >= 2, r.text[:200])
        r = cl.post("/api/grades/bulk", headers=H, json={"class_id": ctx["cls"]["id"], "subject_id": ctx["sub"]["id"], "exam_type": "نصفي",
                                                          "term": "الفصل الأول", "max_score": 50, "scores": {str(ctx["s1"]["id"]): 45, str(ctx["s2"]["id"]): 30}})
        check("POST /api/grades/bulk", r.status_code == 200 and r.json().get("saved") == 2, r.text[:200])

        # homework
        r = cl.get("/api/homework", headers=H)
        check("GET /api/homework", r.status_code == 200 and len(r.json().get("homework", [])) >= 1)
        r = cl.post("/api/homework", headers=H, json={"class_id": ctx["cls"]["id"], "subject_id": ctx["sub"]["id"], "title": "واجب رياضيات", "body": "حل التمارين", "due_date": str(date.today() + timedelta(days=3))})
        check("POST /api/homework", r.status_code == 200 and r.json().get("ok"), r.text[:200])

        # announcements, media, lessons, games
        r = cl.get("/api/announcements", headers=H)
        check("GET /api/announcements", r.status_code == 200 and len(r.json().get("announcements", [])) >= 1)
        r = cl.post("/api/announcements", headers=H, json={"title": "عطلة", "body": "غداً عطلة رسمية", "audience": "all"})
        check("POST /api/announcements", r.status_code == 200)
        r = cl.get("/api/media", headers=H)
        check("GET /api/media", r.status_code == 200 and len(r.json().get("posts", [])) >= 1)
        r = cl.post("/api/media", headers=H, json={"kind": "achievement", "title": "إنجاز", "body": "فاز طلابنا"})
        check("POST /api/media", r.status_code == 200)
        r = cl.get("/api/lessons", headers=H)
        check("GET /api/lessons", r.status_code == 200 and len(r.json().get("lessons", [])) >= 1)
        r = cl.post("/api/lessons", headers=H, json={"class_id": ctx["cls"]["id"], "subject_id": ctx["sub"]["id"], "title": "درس تجريبي", "body": "نص"})
        check("POST /api/lessons", r.status_code == 200)
        r = cl.get("/api/games", headers=H)
        check("GET /api/games", r.status_code == 200 and len(r.json().get("games", [])) >= 1)
        r = cl.get(f"/api/games/{ctx['game']['id']}", headers=H)
        check("GET /api/games/{id}", r.status_code == 200 and len(r.json().get("game", {}).get("payload", [])) == 1, r.text[:200])

        # fees & pay
        r = cl.get("/api/fees", headers=H)
        check("GET /api/fees", r.status_code == 200 and len(r.json().get("fees", [])) >= 1)
        r = cl.post(f"/api/fees/{ctx['fee']['id']}/pay", headers=H, json={"amount": 5000, "method": "cash"})
        check("POST /api/fees/pay", r.status_code == 200 and r.json().get("paid") == 5000, r.text[:200])

        # messages
        r = cl.get("/api/messages", headers=H)
        check("GET /api/messages", r.status_code == 200 and len(r.json().get("messages", [])) >= 1)

        # certificates + verify
        r = cl.post("/api/certificates", headers=H, json={"student_id": ctx["s2"]["id"], "kind": "حضور ممتاز", "title": "شهادة حضور"})
        check("POST /api/certificates", r.status_code == 200 and r.json().get("ok"), r.text[:200])
        tok = r.json().get("certificate", {}).get("token") if r.status_code == 200 else None
        if tok:
            r = cl.get(f"/verify/{tok}")
            check("GET /verify/{token}", r.status_code == 200 and "شهادة" in r.text, r.status_code)
        r = cl.get(f"/api/certificates/{ctx['cert']['id']}/pdf", headers=H)
        check("GET /api/certificates/{id}/pdf", r.status_code == 200 and r.content[:4] == b"%PDF", r.status_code)

        # HR
        r = cl.get("/api/hr", headers=H)
        j = r.json() if r.status_code == 200 else {}
        check("GET /api/hr", r.status_code == 200 and len(j.get("staff", [])) >= 1 and len(j.get("leaves", [])) >= 1, r.text[:200])
        r = cl.post("/api/hr/attendance", headers=H, json={"kind": "in"})
        check("POST /api/hr/attendance", r.status_code == 200)
        r = cl.post("/api/hr/payroll", headers=H, json={"person_id": ctx["teacher"]["id"], "month": "2026-12", "basic": 100000, "allowances": 10000, "bonus": 5000, "advance": 2000, "deductions": 0})
        check("POST /api/hr/payroll", r.status_code == 200 and r.json().get("net") == 113000, r.text[:200])
        lid = j.get("leaves", [{}])[0].get("id") if j.get("leaves") else None
        if lid:
            r = cl.post(f"/api/hr/leaves/{lid}/decide", headers=H, json={"approve": True})
            check("POST /api/hr/leaves/decide", r.status_code == 200, r.text[:200])

        # reports via API
        r = cl.get(f"/api/reports/student/{ctx['s1']['id']}.pdf", headers=H)
        check("GET report student.pdf", r.status_code == 200 and r.content[:4] == b"%PDF", r.status_code)
        r = cl.get("/api/reports/school.xlsx", headers=H)
        check("GET report school.xlsx", r.status_code == 200 and r.content[:2] == b"PK", r.status_code)
        r = cl.get(f"/api/reports/class/{ctx['cls']['id']}.xlsx", headers=H)
        check("GET report class.xlsx", r.status_code == 200 and r.content[:2] == b"PK", r.status_code)
        r = cl.get(f"/api/reports/student/{ctx['s1']['id']}.xlsx", headers=H)
        check("GET report student.xlsx", r.status_code == 200 and r.content[:2] == b"PK", r.status_code)

        # subscription
        r = cl.get("/api/subscription", headers=H)
        check("GET /api/subscription", r.status_code == 200 and r.json().get("plans"), r.text[:200])
        r = cl.post("/api/subscription/local", headers=H, json={"plan": "regular", "method": "jeeb", "ref": "REF12345"})
        check("POST /api/subscription/local", r.status_code == 200 and r.json().get("payment_id"), r.text[:200])
        pid = r.json().get("payment_id") if r.status_code == 200 else None

        # supervisor
        SH = {"X-Token": ctx["sup"]["token"]}
        r = cl.get("/api/admin/stats", headers=SH)
        check("GET /api/admin/stats", r.status_code == 200 and r.json().get("schools", 0) >= 1, r.text[:200])
        r = cl.get("/api/admin/schools", headers=SH)
        check("GET /api/admin/schools", r.status_code == 200 and len(r.json().get("schools", [])) >= 1)
        r = cl.get("/api/admin/settings", headers=SH)
        check("GET /api/admin/settings", r.status_code == 200 and "plans" in r.json())
        r = cl.post("/api/admin/codes", headers=SH, json={"plan": "regular", "days": 30, "max_uses": 1})
        check("POST /api/admin/codes", r.status_code == 200 and r.json().get("code"))
        code = r.json().get("code") if r.status_code == 200 else None
        if pid:
            r = cl.post(f"/api/admin/payments/{pid}/decide", headers=SH, json={"approve": True})
            check("POST /api/admin/payments/decide", r.status_code == 200, r.text[:200])
        if code:
            r = cl.post("/api/subscription/code", headers=H, json={"code": code})
            check("POST /api/subscription/code", r.status_code == 200, r.text[:200])
        r = cl.get("/api/admin/stats", headers=H)
        check("supervisor-only 403", r.status_code == 403, r.status_code)

        # my views
        r = cl.get("/api/my", headers=H)
        check("GET /api/my (manager → 400/200)", r.status_code in (200, 400, 403), r.status_code)
        stud_tok = db.q1("SELECT token FROM people WHERE role='student' AND id=%s", (ctx["s1"]["id"],))["token"]
        r = cl.get("/api/my", headers={"X-Token": stud_tok})
        check("GET /api/my (student)", r.status_code == 200 and r.json().get("student", {}).get("name") == "محمد علي", r.text[:200])
        r = cl.post(f"/api/my/homework/{ctx['hw']['id']}/done", headers={"X-Token": stud_tok}, json={})
        check("POST /api/my/homework/done", r.status_code == 200, r.text[:200])
        r = cl.post("/api/my/message", headers={"X-Token": stud_tok}, json={"text": "رسالة تجربة"})
        check("POST /api/my/message", r.status_code == 200, r.text[:200])

        teacher_tok = db.q1("SELECT token FROM people WHERE id=%s", (ctx["teacher"]["id"],))["token"]
        r = cl.get("/api/my", headers={"X-Token": teacher_tok})
        check("GET /api/my (teacher)", r.status_code == 200 and r.json().get("teacher") is True, r.text[:200])

        r = cl.post("/api/ai/ask", headers=H, json={"q": "مرحبا"})
        check("POST /api/ai/ask (no key → 503)", r.status_code in (200, 502, 503), r.status_code)

        # cron
        r = cl.get("/cron?key=" + cfg.CRON_KEY)
        check("GET /cron", r.status_code == 200 and r.json().get("ok") is True, r.text[:200])
        r = cl.get("/cron?key=wrong")
        check("GET /cron forbidden", r.status_code == 403, r.status_code)

        # webhook security
        r = cl.post("/telegram/webhook", json={"update_id": 1})
        check("webhook rejects bad secret", r.status_code == 403, r.status_code)
        r = cl.post("/telegram/webhook", headers={"X-Telegram-Bot-Api-Secret-Token": cfg.WEBHOOK_SECRET}, json={"update_id": 2, "message": {"chat": {"id": 1}, "from": {"id": 2}, "text": "/start"}})
        check("webhook accepts good secret", r.status_code == 200, r.status_code)

        # unnamed error handling: no token on api/students
        r = cl.get("/api/students")
        check("/api/students 401", r.status_code == 401, r.status_code)


async def run_bot_subscription_flow():
    """Bot flow: manager requests manual renewal → supervisor confirms with one tap."""
    import bot
    school, mgr = logic.register_school(555000111, "مدرسة البوت")
    tgm = 555000111
    admin = int(cfg.ADMIN_TG)

    async def cb(who, data, mid=10):
        await bot.handle_update({"update_id": 1, "callback_query": {"id": "c1", "from": {"id": who},
                                 "message": {"chat": {"id": who}, "message_id": mid}, "data": data}})

    async def txt(who, text):
        await bot.handle_update({"update_id": 2, "message": {"chat": {"id": who}, "from": {"id": who}, "text": text}})

    await cb(tgm, "sub:view")
    await cb(tgm, "sub:lp:regular", 11)
    st = db.q1("SELECT * FROM states WHERE tg_id=%s", (tgm,))
    check("bot sub:lp sets pay_ref state", bool(st) and st["flow"] == "pay_ref", st)
    await txt(tgm, "حوالة 555111")
    pay = db.q1("SELECT * FROM payments WHERE school_id=%s ORDER BY id DESC LIMIT 1", (school["id"],))
    check("bot local payment pending", bool(pay) and pay["status"] == "pending" and pay["ref"] == "حوالة 555111" and pay["method"] == "wallet", pay)
    pid = pay["id"] if pay else 0
    await cb(tgm, "pay:ok:%s" % pid, 12)
    pay2 = db.q1("SELECT * FROM payments WHERE id=%s", (pid,))
    check("manager cannot confirm payment", bool(pay2) and pay2["status"] == "pending", pay2 and pay2["status"])
    await cb(admin, "pay:ok:%s" % pid, 13)
    pay3 = db.q1("SELECT * FROM payments WHERE id=%s", (pid,))
    sc = logic.get_school(school["id"])
    check("supervisor confirm activates subscription", bool(pay3) and pay3["status"] == "confirmed" and sc["plan"] == "regular" and sc.get("plan_expires_at") is not None,
          (pay3 and pay3["status"], sc and sc.get("plan")))
    rp = db.x("INSERT INTO payments(school_id,kind,title,amount,method,status,ref,meta) VALUES(%s,'subscription','تجديد بريميوم',10000,'wallet','pending','x','{\"plan\":\"premium\",\"days\":30}'::jsonb) RETURNING *", (school["id"],))
    await cb(admin, "pay:no:%s" % rp["id"], 14)
    rp2 = db.q1("SELECT * FROM payments WHERE id=%s", (rp["id"],))
    check("supervisor reject payment", bool(rp2) and rp2["status"] == "rejected", rp2 and rp2["status"])


def main():
    ctx = asyncio.run(seed())
    run_api(ctx)
    asyncio.run(run_bot_subscription_flow())
    print()
    if FAILS:
        print("FAILED:", len(FAILS), FAILS)
        sys.exit(1)
    print("ALL SMOKE TESTS PASSED")


if __name__ == "__main__":
    main()
