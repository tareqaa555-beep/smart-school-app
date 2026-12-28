"""المدرسة الذكية — نقطة الدخول: FastAPI + webhook تلغرام + اللوحة + cron."""
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone

import httpx
from fastapi import FastAPI, Request
from urllib.parse import quote
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

import api
import bot
import config as cfg
import db
import logic
import tg

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("smart.app")

COMMANDS = [
    ("start", "القائمة الرئيسية"),
    ("dash", "رابط لوحة الويب"),
    ("id", "معرّف حسابك في تلغرام"),
]

_poll_task = None


async def polling_loop():
    """Long polling when no WEBHOOK_BASE is configured (local dev)."""
    offset = 0
    await tg.delete_webhook()
    while True:
        try:
            async with httpx.AsyncClient(timeout=60) as c:
                r = await c.get(f"{tg.API}/getUpdates", params={"offset": offset, "timeout": 25})
                j = r.json()
            for upd in j.get("result") or []:
                offset = max(offset, int(upd.get("update_id", 0)) + 1)
                asyncio.create_task(bot.handle_update(upd))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("polling error: %s", e)
            await asyncio.sleep(3)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _poll_task
    try:
        db.init()
    except Exception:
        log.exception("db.init failed")
    try:
        if not cfg.TG_DRY and cfg.BOT_TOKEN:
            logic.ensure_supervisor()
            await tg.set_commands(COMMANDS)
            try:
                await tg.api("setChatMenuButton", {"menu_button": json.dumps({"type": "web_app", "text": "📱 التطبيق", "web_app": {"url": logic.webapp_url()}}, ensure_ascii=False)})
            except Exception:
                log.exception("setChatMenuButton failed")
            if cfg.MODE == "webhook" and cfg.WEBHOOK_BASE:
                r = await tg.set_webhook(f"{cfg.WEBHOOK_BASE}/telegram/webhook", cfg.WEBHOOK_SECRET)
                log.info("setWebhook: %s", str(r)[:200])
            else:
                _poll_task = asyncio.create_task(polling_loop())
                log.info("polling started")
    except Exception:
        log.exception("lifespan setup failed")
    yield
    if _poll_task:
        _poll_task.cancel()


app = FastAPI(title="المدرسة الذكية", lifespan=lifespan)
app.include_router(api.router)

STATIC_DIR = cfg.BASE_DIR / "static"
if (STATIC_DIR / "index.html").exists():
    @app.get("/dash")
    async def dash_no_slash(t: str = ""):
        # relative Location keeps https behind the proxy
        return RedirectResponse("/dash/" + ("?t=" + quote(t) if t else ""), status_code=307)
    app.mount("/dash/", StaticFiles(directory=str(STATIC_DIR), html=True), name="dash")


@app.get("/")
async def root():
    if (cfg.BASE_DIR / "static" / "index.html").exists():
        return RedirectResponse("/dash/")
    return HTMLResponse(
        "<html dir='rtl'><body style='font-family:sans-serif;text-align:center;padding:40px'>"
        "<h1>المدرسة الذكية</h1><p>منصة إدارة المدارس من Creative Media.</p>"
        "<p>افتح البوت @Almadrasahsmart_bot أو لوحة الويب <a href='/dash/'>/dash/</a>.</p>"
        "</body></html>")


@app.get("/health")
async def health():
    ok_db = True
    try:
        db.q1("SELECT 1 AS x")
    except Exception as e:
        ok_db = False
        log.warning("health db: %s", e)
    return JSONResponse({"ok": ok_db, "service": "smart-school", "db": ok_db, "time": datetime.now(timezone.utc).isoformat()})


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    if cfg.WEBHOOK_SECRET:
        got = request.headers.get("x-telegram-bot-api-secret-token", "")
        if got != cfg.WEBHOOK_SECRET:
            return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    try:
        upd = await request.json()
    except Exception:
        return JSONResponse({"ok": False}, status_code=400)
    asyncio.create_task(bot.handle_update(upd))
    return {"ok": True}


async def _notify_manager(school, text):
    mg = school.get("manager_tg")
    if not mg:
        p = db.q1("SELECT tg_id FROM people WHERE school_id=%s AND role='manager' AND tg_id IS NOT NULL AND active ORDER BY id LIMIT 1", (school["id"],))
        mg = p["tg_id"] if p else None
    if mg:
        await logic.notify(mg, text)


async def run_cron():
    """Reminders: trial ending <=2 days, paid subscription ending <=3 days. Dedup per day."""
    sent = db.setting("cron_sent", {}) or {}
    today_s = date.today().isoformat()
    sent = {k: v for k, v in sent.items() if v == today_s}  # keep only today's
    n = 0
    schools = db.q("SELECT * FROM schools WHERE status NOT IN ('suspended')")
    now = db.now()
    for s in schools:
        s = logic.refreshed_school(s)
        sid = str(s["id"])
        if not logic.can_write(s) or s.get("status") == "suspended":
            continue
        if s.get("plan") == "trial" and s.get("trial_ends_at"):
            left = (s["trial_ends_at"] - now).total_seconds() / 86400
            key = f"{sid}:trial"
            if 0 <= left <= 2 and sent.get(key) != today_s:
                await _notify_manager(
                    s,
                    f"⏳ <b>{tg.esc(s['name'])}</b>\nتجربة المدرسة الذكية تنتهي بعد {logic.days_left(s['trial_ends_at']) + 1} يوم.\n"
                    f"للاشتراك افتح /start ← 💳 الاشتراك.")
                sent[key] = today_s
                n += 1
        elif s.get("plan") != "trial" and s.get("plan_expires_at"):
            left = (s["plan_expires_at"] - now).total_seconds() / 86400
            key = f"{sid}:plan"
            if 0 <= left <= 3 and sent.get(key) != today_s:
                await _notify_manager(
                    s,
                    f"🔔 <b>{tg.esc(s['name'])}</b>\nاشتراك {logic.plan_info(s.get('plan'))['name']} ينتهي بعد {logic.days_left(s['plan_expires_at']) + 1} يوم.\n"
                    f"للتجديد افتح /start ← 💳 الاشتراك.")
                sent[key] = today_s
                n += 1
    db.set_setting("cron_sent", sent)
    return {"ok": True, "sent": n, "time": datetime.now(timezone.utc).isoformat()}


@app.get("/cron")
async def cron(request: Request, key: str = ""):
    if cfg.CRON_KEY and key != cfg.CRON_KEY:
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    try:
        return await run_cron()
    except Exception as e:
        log.exception("cron failed")
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=cfg.PORT)
