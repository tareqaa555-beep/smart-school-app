import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_env_file(p: Path):
    try:
        for raw in p.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except FileNotFoundError:
        pass


_load_env_file(BASE_DIR / ".env")


def env(k, default=""):
    return os.environ.get(k, default)


BOT_TOKEN = env("BOT_TOKEN")
ADMIN_TG = int(env("ADMIN_TG", "980014796") or 0)
DATABASE_URL = env("DATABASE_URL")
ADMIN_PASSWORD = env("ADMIN_PASSWORD", "school-admin-2026")
SECRET_KEY = env("SECRET_KEY", "smart-school-secret-2026")
CRON_KEY = env("CRON_KEY", "school-cron-2026")
WEBHOOK_BASE = env("WEBHOOK_BASE", "").rstrip("/")
WEBHOOK_SECRET = env("WEBHOOK_SECRET", "ss-hook-2026")
MODE = env("MODE", "webhook" if WEBHOOK_BASE else "polling")
PORT = int(env("PORT", "8000"))
TG_DRY = env("TG_DRY", "0") == "1"
APP_BASE = env("APP_BASE", WEBHOOK_BASE).rstrip("/")

DAY_NAMES = ["السبت", "الأحد", "الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة"]
EXAM_TYPES = ["شهري", "نصفي", "نهائي", "أعمال سنة", "اختبار قصير"]
ATT_STATUS = {"present": "حاضر", "absent": "غائب", "late": "متأخر", "excused": "بعذر"}

DEFAULT_SETTINGS = {
    "plans": {
        "regular": {"name": "العادية", "price_yer": 5000, "stars": 750, "max_students": 200},
        "premium": {"name": "البريميوم", "price_yer": 10000, "stars": 1500, "max_students": 0},
    },
    "trial_days": 14,
    "trial_max_students": 50,
    "periods": 7,
    "wallet_number": "773201030",
    "wallet_name": "جيب / ONE Cash — 773201030",
    "GEMINI_API_KEY": "",
    "brand": "المدرسة الذكية — من Creative Media",
}
