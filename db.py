import json
import logging
from datetime import datetime, date, timezone

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

import config as cfg

log = logging.getLogger("smart.db")

_pool = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value JSONB NOT NULL);
CREATE TABLE IF NOT EXISTS schools (
  id BIGSERIAL PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  stage TEXT DEFAULT '',
  city TEXT DEFAULT '',
  phone TEXT DEFAULT '',
  manager_tg BIGINT,
  plan TEXT DEFAULT 'trial',
  status TEXT DEFAULT 'trial',
  trial_ends_at TIMESTAMPTZ,
  plan_expires_at TIMESTAMPTZ,
  max_students INT DEFAULT 50,
  meta JSONB DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS people (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT REFERENCES schools(id) ON DELETE CASCADE,
  role TEXT NOT NULL,
  name TEXT NOT NULL,
  phone TEXT DEFAULT '',
  tg_id BIGINT,
  token TEXT UNIQUE,
  code TEXT UNIQUE,
  active BOOLEAN DEFAULT TRUE,
  meta JSONB DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_people_school ON people(school_id);
CREATE INDEX IF NOT EXISTS idx_people_tg ON people(tg_id);
CREATE TABLE IF NOT EXISTS classes (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT REFERENCES schools(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  grade TEXT DEFAULT '',
  teacher_id BIGINT,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS subjects (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT REFERENCES schools(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS class_students (
  student_id BIGINT PRIMARY KEY REFERENCES people(id) ON DELETE CASCADE,
  class_id BIGINT REFERENCES classes(id) ON DELETE SET NULL,
  school_id BIGINT
);
CREATE TABLE IF NOT EXISTS class_teachers (
  class_id BIGINT REFERENCES classes(id) ON DELETE CASCADE,
  teacher_id BIGINT REFERENCES people(id) ON DELETE CASCADE,
  PRIMARY KEY (class_id, teacher_id)
);
CREATE TABLE IF NOT EXISTS parent_students (
  parent_id BIGINT REFERENCES people(id) ON DELETE CASCADE,
  student_id BIGINT REFERENCES people(id) ON DELETE CASCADE,
  relation TEXT DEFAULT 'ولي أمر',
  PRIMARY KEY (parent_id, student_id)
);
CREATE TABLE IF NOT EXISTS timetable (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT REFERENCES schools(id) ON DELETE CASCADE,
  class_id BIGINT REFERENCES classes(id) ON DELETE CASCADE,
  day SMALLINT NOT NULL,
  period SMALLINT NOT NULL,
  subject_id BIGINT REFERENCES subjects(id) ON DELETE SET NULL,
  teacher_id BIGINT REFERENCES people(id) ON DELETE SET NULL,
  note TEXT DEFAULT '',
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS attendance (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  class_id BIGINT,
  student_id BIGINT REFERENCES people(id) ON DELETE CASCADE,
  date DATE NOT NULL,
  status TEXT NOT NULL,
  note TEXT DEFAULT '',
  by_id BIGINT,
  created_at TIMESTAMPTZ DEFAULT now(),
  UNIQUE(student_id, date)
);
CREATE TABLE IF NOT EXISTS grades (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  student_id BIGINT REFERENCES people(id) ON DELETE CASCADE,
  subject_id BIGINT REFERENCES subjects(id) ON DELETE CASCADE,
  term TEXT DEFAULT 'الفصل الأول',
  exam_type TEXT DEFAULT 'شهري',
  score NUMERIC,
  max_score NUMERIC DEFAULT 100,
  by_id BIGINT,
  date DATE DEFAULT CURRENT_DATE,
  note TEXT DEFAULT '',
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS homework (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  class_id BIGINT REFERENCES classes(id) ON DELETE CASCADE,
  subject_id BIGINT,
  title TEXT NOT NULL,
  body TEXT DEFAULT '',
  due_date DATE,
  by_id BIGINT,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS announcements (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  title TEXT DEFAULT '',
  body TEXT NOT NULL,
  audience TEXT DEFAULT 'all',
  by_id BIGINT,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS messages (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  from_id BIGINT,
  to_id BIGINT,
  student_id BIGINT,
  body TEXT NOT NULL,
  reply_to BIGINT,
  read_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS payments (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  kind TEXT DEFAULT 'subscription',
  person_id BIGINT,
  title TEXT DEFAULT '',
  amount NUMERIC DEFAULT 0,
  method TEXT DEFAULT 'wallet',
  status TEXT DEFAULT 'pending',
  ref TEXT DEFAULT '',
  period TEXT DEFAULT '',
  meta JSONB DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ DEFAULT now(),
  confirmed_at TIMESTAMPTZ,
  confirmed_by BIGINT
);
CREATE TABLE IF NOT EXISTS fees (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  student_id BIGINT REFERENCES people(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  amount NUMERIC NOT NULL DEFAULT 0,
  paid NUMERIC NOT NULL DEFAULT 0,
  due_date DATE,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS invites (
  code TEXT PRIMARY KEY,
  school_id BIGINT,
  role TEXT NOT NULL,
  max_uses INT DEFAULT 0,
  uses INT DEFAULT 0,
  meta JSONB DEFAULT '{}'::jsonb,
  created_by BIGINT,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS states (
  tg_id BIGINT PRIMARY KEY,
  flow TEXT,
  step TEXT,
  data JSONB DEFAULT '{}'::jsonb,
  updated_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS homework_submissions (
  homework_id BIGINT REFERENCES homework(id) ON DELETE CASCADE,
  student_id BIGINT REFERENCES people(id) ON DELETE CASCADE,
  done BOOLEAN DEFAULT TRUE,
  at TIMESTAMPTZ DEFAULT now(),
  PRIMARY KEY (homework_id, student_id)
);
CREATE TABLE IF NOT EXISTS exams (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  class_id BIGINT REFERENCES classes(id) ON DELETE CASCADE,
  subject_id BIGINT,
  title TEXT DEFAULT '',
  date DATE,
  time_text TEXT DEFAULT '',
  note TEXT DEFAULT '',
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS games (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  class_id BIGINT,
  subject_id BIGINT,
  title TEXT NOT NULL,
  template TEXT DEFAULT 'mcq',
  payload JSONB DEFAULT '[]'::jsonb,
  timer INT DEFAULT 0,
  attempts INT DEFAULT 1,
  status TEXT DEFAULT 'draft',
  note TEXT DEFAULT '',
  by_id BIGINT,
  approved_by BIGINT,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS game_results (
  id BIGSERIAL PRIMARY KEY,
  game_id BIGINT REFERENCES games(id) ON DELETE CASCADE,
  student_id BIGINT,
  score NUMERIC DEFAULT 0,
  max_score NUMERIC DEFAULT 0,
  time_sec INT DEFAULT 0,
  attempt INT DEFAULT 1,
  at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS lessons (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  class_id BIGINT,
  subject_id BIGINT,
  title TEXT NOT NULL,
  body TEXT DEFAULT '',
  status TEXT DEFAULT 'draft',
  note TEXT DEFAULT '',
  by_id BIGINT,
  approved_by BIGINT,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS media_posts (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  kind TEXT DEFAULT 'news',
  title TEXT DEFAULT '',
  body TEXT DEFAULT '',
  class_id BIGINT,
  by_id BIGINT,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS certificates (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  student_id BIGINT,
  kind TEXT DEFAULT 'تفوق دراسي',
  title TEXT DEFAULT '',
  body TEXT DEFAULT '',
  serial TEXT UNIQUE,
  token TEXT UNIQUE,
  issued_by BIGINT,
  issued_at TIMESTAMPTZ DEFAULT now(),
  revoked BOOLEAN DEFAULT FALSE
);
CREATE TABLE IF NOT EXISTS hr_attendance (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  person_id BIGINT REFERENCES people(id) ON DELETE CASCADE,
  date DATE DEFAULT CURRENT_DATE,
  check_in TIMESTAMPTZ,
  check_out TIMESTAMPTZ,
  UNIQUE(person_id, date)
);
CREATE TABLE IF NOT EXISTS leaves (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  person_id BIGINT REFERENCES people(id) ON DELETE CASCADE,
  kind TEXT DEFAULT 'إجازة',
  from_date DATE,
  to_date DATE,
  reason TEXT DEFAULT '',
  status TEXT DEFAULT 'pending',
  decided_by BIGINT,
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS payrolls (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  person_id BIGINT REFERENCES people(id) ON DELETE CASCADE,
  month TEXT,
  basic NUMERIC DEFAULT 0,
  allowances NUMERIC DEFAULT 0,
  bonus NUMERIC DEFAULT 0,
  advance NUMERIC DEFAULT 0,
  deductions NUMERIC DEFAULT 0,
  net NUMERIC DEFAULT 0,
  status TEXT DEFAULT 'draft',
  created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ai_log (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  person_id BIGINT,
  role TEXT,
  prompt TEXT,
  ok BOOLEAN DEFAULT TRUE,
  at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sessions (key TEXT PRIMARY KEY, data JSONB DEFAULT '{}'::jsonb, updated_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS audit (
  id BIGSERIAL PRIMARY KEY,
  school_id BIGINT,
  person_id BIGINT,
  action TEXT,
  details JSONB DEFAULT '{}'::jsonb,
  at TIMESTAMPTZ DEFAULT now()
);
"""


def pool():
    global _pool
    if _pool is None:
        _pool = ConnectionPool(cfg.DATABASE_URL, min_size=1, max_size=6, open=True,
                               kwargs={"row_factory": dict_row, "autocommit": True})
    return _pool


def init():
    with pool().connection() as c:
        c.execute(SCHEMA)
    # defaults
    for k, v in cfg.DEFAULT_SETTINGS.items():
        with pool().connection() as c:
            c.execute("INSERT INTO settings(key,value) VALUES(%s,%s::jsonb) ON CONFLICT (key) DO NOTHING",
                      (k, json.dumps(v, ensure_ascii=False)))


def q(sql, params=None):
    with pool().connection() as c:
        cur = c.execute(sql, params or ())
        try:
            return cur.fetchall()
        except Exception:
            return []


def q1(sql, params=None):
    rows = q(sql, params)
    return rows[0] if rows else None


def x(sql, params=None):
    with pool().connection() as c:
        cur = c.execute(sql, params or ())
        try:
            return cur.fetchone()
        except Exception:
            return None


def setting(key, default=None):
    r = q1("SELECT value FROM settings WHERE key=%s", (key,))
    if r is None:
        return cfg.DEFAULT_SETTINGS.get(key, default)
    return r["value"]


def set_setting(key, value):
    x("INSERT INTO settings(key,value) VALUES(%s,%s::jsonb) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
      (key, json.dumps(value, ensure_ascii=False)))


def plans():
    p = setting("plans")
    return p if isinstance(p, dict) and p else cfg.DEFAULT_SETTINGS["plans"]


def audit(school_id, person_id, action, details=None):
    try:
        x("INSERT INTO audit(school_id,person_id,action,details) VALUES(%s,%s,%s,%s::jsonb)",
          (school_id, person_id, action, json.dumps(details or {}, ensure_ascii=False, default=str)))
    except Exception as e:
        log.warning("audit: %s", e)


def now():
    return datetime.now(timezone.utc)
