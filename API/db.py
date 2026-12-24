"""Схема БД, соединения и миграция V1 → V2 (Ф-05…Ф-07).

Версия схемы хранится в PRAGMA user_version: 1 — рабочая версия V1,
2 — после обновления (правило 8 м³, исправления, разницы закрытых месяцев).
Миграция аддитивная и идемпотентная: повторный запуск не меняет ключи,
число записей и связи (П-11). Повторная инициализация справочников
вместо миграции не используется.
"""

import os
import sqlite3
import sys

# Путь к корню: из исходников — папка проекта; в сборке PyInstaller (build_exe.bat)
# — папка рядом с exe, чтобы база не терялась во временном каталоге распаковки.
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("PM02_DB", os.path.join(BASE_DIR, "data", "pm02.db"))

SCHEMA_V1 = """
PRAGMA foreign_keys = ON;

CREATE TABLE account(
    code    TEXT PRIMARY KEY,
    address TEXT NOT NULL
);

CREATE TABLE meter(
    code         TEXT PRIMARY KEY,
    account_code TEXT NOT NULL REFERENCES account(code),
    installed_on TEXT NOT NULL,
    removed_on   TEXT,
    CHECK(removed_on IS NULL OR removed_on >= installed_on)
);

CREATE TABLE reading(
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    meter_code TEXT NOT NULL REFERENCES meter(code),
    rdate      TEXT NOT NULL,
    value      INTEGER NOT NULL CHECK(value >= 0),
    source     TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(meter_code, rdate)
);

CREATE TABLE req(                -- дело (заявка); caseId = req.id
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    account_code  TEXT NOT NULL REFERENCES account(code),
    meter_code    TEXT NOT NULL REFERENCES meter(code),
    kind          TEXT NOT NULL CHECK(kind IN ('reading', 'correction')),
    rdate         TEXT,
    value         INTEGER,
    basis         TEXT,
    reason        TEXT,
    return_reason TEXT,
    state         TEXT NOT NULL
                    CHECK(state IN ('submitted','returned','accepted',
                                    'decided','completed','rejected')),
    version       INTEGER NOT NULL DEFAULT 1,
    reading_id    INTEGER REFERENCES reading(id),
    ref_reading_id INTEGER REFERENCES reading(id),
    created_by    TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE req_edition(         -- редакции дела (Ф-20)
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    req_id     INTEGER NOT NULL REFERENCES req(id),
    version    INTEGER NOT NULL,
    rdate      TEXT,
    value      INTEGER,
    reason     TEXT,
    basis      TEXT,
    changed_by TEXT NOT NULL,
    changed_at TEXT NOT NULL,
    UNIQUE(req_id, version)
);

CREATE TABLE decision(            -- решения инспектора C
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    req_id        INTEGER NOT NULL REFERENCES req(id),
    reading_id    INTEGER REFERENCES reading(id),
    basis_version INTEGER NOT NULL,
    verdict       TEXT NOT NULL CHECK(verdict IN ('confirmed', 'reread')),
    comment       TEXT,             -- внутренняя заметка C, в A не передаётся
    author        TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE charge(              -- квитанция (начисление периода)
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_code    TEXT NOT NULL REFERENCES account(code),
    meter_code      TEXT NOT NULL REFERENCES meter(code),
    period          TEXT NOT NULL,
    prev_reading_id INTEGER NOT NULL REFERENCES reading(id),
    curr_reading_id INTEGER NOT NULL REFERENCES reading(id),
    prev_value      INTEGER NOT NULL,
    curr_value      INTEGER NOT NULL,
    volume          INTEGER NOT NULL CHECK(volume >= 0),
    base_amount     INTEGER NOT NULL,
    over_amount     INTEGER NOT NULL,
    amount          INTEGER NOT NULL,
    closed          INTEGER NOT NULL DEFAULT 0,   -- 1: закреплено закрытием месяца
    req_id          INTEGER REFERENCES req(id),
    created_at      TEXT NOT NULL
);

-- одно действующее начисление на интервал (пара показаний одного прибора)
CREATE UNIQUE INDEX one_active_charge ON charge(meter_code, prev_reading_id);

CREATE TABLE event(               -- журнал значимых действий (Ф-20)
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,    -- момент с часовым поясом
    profile     TEXT NOT NULL,
    object_type TEXT NOT NULL,
    object_id   INTEGER NOT NULL,
    old_state   TEXT,
    new_state   TEXT,
    command_id  TEXT
);

CREATE TABLE command(             -- команды клиентов: идемпотентность (П-09)
    id         TEXT PRIMARY KEY,  -- commandId, выдаётся клиентом один раз
    action     TEXT NOT NULL,
    payload    TEXT NOT NULL,
    response   TEXT NOT NULL,     -- сохранённый ответ (квитанция команды)
    ok         INTEGER NOT NULL,
    profile    TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE import_run(          -- журнал загрузок файлов (Ф-08)
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    filename   TEXT NOT NULL,
    profile    TEXT NOT NULL,
    accepted   INTEGER NOT NULL DEFAULT 0,
    skipped    INTEGER NOT NULL DEFAULT 0,
    rejected   INTEGER NOT NULL DEFAULT 0,
    reason     TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE closing(             -- закрытие месяца (Ф-07)
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_code TEXT NOT NULL REFERENCES account(code),
    month        TEXT NOT NULL,
    closed_on    TEXT NOT NULL,
    total        INTEGER NOT NULL,
    UNIQUE(account_code, month)
);

CREATE TABLE snapshot(            -- снимок сводки C для выгрузки в B (Ф-09, П-12)
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    filter_code TEXT,
    filter_json TEXT NOT NULL,
    payload     TEXT NOT NULL,
    author      TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE saved_filter(        -- отбор, сохранённый под кодом (Ф-09)
    code        TEXT PRIMARY KEY,
    filter_json TEXT NOT NULL,
    author      TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
"""

# Аддитивные изменения V1 → V2: поля новых операций и таблица исправлений.
MIGRATION_V2 = [
    "ALTER TABLE charge ADD COLUMN rule_version INTEGER",
    "ALTER TABLE charge ADD COLUMN status TEXT",
    "ALTER TABLE charge ADD COLUMN kind TEXT",
    "ALTER TABLE charge ADD COLUMN corrected_charge_id INTEGER REFERENCES charge(id)",
    "ALTER TABLE charge ADD COLUMN superseded_by_req INTEGER REFERENCES req(id)",
    "ALTER TABLE req ADD COLUMN ref_decision INTEGER REFERENCES decision(id)",
    """CREATE TABLE correction(
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        req_id     INTEGER NOT NULL REFERENCES req(id),
        reading_id INTEGER NOT NULL REFERENCES reading(id),
        old_value  INTEGER NOT NULL,
        new_value  INTEGER NOT NULL,
        reason     TEXT NOT NULL,
        author     TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    # Явные значения для старых записей (П-11)
    "UPDATE charge SET rule_version = 1, status = 'active', kind = 'period'",
    # Уникальность теперь только для действующих периодических начислений
    "DROP INDEX one_active_charge",
    "CREATE UNIQUE INDEX one_active_charge ON charge(meter_code, prev_reading_id) "
    "WHERE status = 'active' AND kind = 'period'",
]


def connect(path=None):
    # Папка data/ создаётся при необходимости: в сборке exe (build_exe.bat)
    # база лежит рядом с exe, и папки там может ещё не быть.
    target = path or DB_PATH
    parent = os.path.dirname(os.path.abspath(target))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(target, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def version(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def init_db(path=None):
    """Создать пустую базу версии V1 (скрипт создания пустой БД)."""
    conn = connect(path)
    conn.executescript(SCHEMA_V1)
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()


def migrate(conn=None):
    """V1 → V2. Безопасно вызывать повторно (проверка I03)."""
    own = conn is None
    conn = conn or connect()
    if version(conn) >= 2:
        if own:
            conn.close()
        return 2
    for stmt in MIGRATION_V2:
        conn.execute(stmt)
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    if own:
        conn.close()
    return 2
