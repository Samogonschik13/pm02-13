"""Одновременный запуск сервиса и трёх клиентов (учебное удобство).
Каждый компонент можно запускать и отдельно: API/server.py, A/launch.py,
B/launch.py, C/launch.py — ТЗ требует отдельные точки запуска.
"""

import os
import signal
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable

COMPONENTS = [
    ("Сервис API", os.path.join("API", "server.py")),
    ("Клиент A", os.path.join("A", "launch.py")),
    ("Клиент B", os.path.join("B", "launch.py")),
    ("Клиент C", os.path.join("C", "launch.py")),
]


def main():
    procs = []
    for name, script in COMPONENTS:
        procs.append(subprocess.Popen([PY, script], cwd=ROOT))
        print(f"{name}: запущен ({script})")
    print("Остановка: Ctrl+C (закроет все процессы)")
    try:
        while True:
            time.sleep(1)
            for p in procs:
                if p.poll() is not None:
                    print("Процесс завершился:", p.args)
    except KeyboardInterrupt:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
        print("Все процессы остановлены")


if __name__ == "__main__":
    main()
