"""Создание пустой базы данных V1 (материал к первой сдаче, раздел 2 ТЗ).

Запуск: python tools/init_db.py [--db ПУТЬ]
Результат: файл data/pm02.db со схемой V1 (PRAGMA user_version = 1).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "API"))

import db  # noqa: E402


def main():
    path = db.DB_PATH
    if "--db" in sys.argv:
        path = sys.argv[sys.argv.index("--db") + 1]
    if os.path.exists(path):
        print(f"База уже существует: {path}; удалите файл или используйте ctl.py reset")
        return
    db.init_db(path)
    print(f"Создана пустая база V1: {path}")


if __name__ == "__main__":
    main()
