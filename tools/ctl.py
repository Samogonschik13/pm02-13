"""Служебные команды работы с учебной базой.

python tools/ctl.py init     — создать пустую базу V1
python tools/ctl.py seed     — наполнить малым и массовым наборами
python tools/ctl.py reset    — удалить базу и создать заново с наполнением
python tools/ctl.py migrate  — обновить схему V1 → V2
python tools/ctl.py info     — версия схемы и число записей
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "API"))

import db  # noqa: E402
import seed  # noqa: E402


def counts(conn):
    out = {}
    for table in ("account", "meter", "reading", "charge", "req",
                  "decision", "event", "command", "import_run"):
        out[table] = conn.execute(
            f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
    return out


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "info"
    if cmd == "init":
        if os.path.exists(db.DB_PATH):
            print("База уже существует:", db.DB_PATH)
        else:
            db.init_db()
            print("Создана пустая база V1:", db.DB_PATH)
        return
    if cmd == "reset":
        if os.path.exists(db.DB_PATH):
            os.remove(db.DB_PATH)
        db.init_db()
        conn = db.connect()
        seed.run(conn)
        conn.close()
        print("База пересоздана с наполнением:", db.DB_PATH)
        return
    conn = db.connect()
    if cmd == "seed":
        seed.run(conn)
        print("Наполнение выполнено")
    elif cmd == "migrate":
        v = db.migrate(conn)
        print("Версия схемы:", v)
    elif cmd == "info":
        print("БД:", db.DB_PATH)
        print("Версия схемы:", db.version(conn))
        for k, v in counts(conn).items():
            print(f"  {k}: {v}")
    else:
        print("Команды: init, seed, reset, migrate, info")
    conn.close()


if __name__ == "__main__":
    main()
