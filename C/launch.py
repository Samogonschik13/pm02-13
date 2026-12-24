"""Точка запуска клиента C «Инспектор отклонений». Порт 8153 (Ф-18).
Каждый клиент — отдельный процесс со своей папкой исходников.
"""

import http.server
import os
import socketserver
import sys

PORT = 8153
NAME = "C"


def app_root():
    if getattr(sys, "frozen", False):          # сборка PyInstaller (build_exe.bat)
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


ROOT = app_root()
# Из исходников shared лежит в соседней папке проекта; в сборке PyInstaller —
# внутри распакованного каталога (build_exe.bat: --add-data "shared;shared").
if getattr(sys, "frozen", False):
    SHARED = os.path.join(ROOT, "shared")
else:
    SHARED = os.path.join(os.path.dirname(ROOT), "shared")


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def translate_path(self, path):
        if path.startswith("/shared/"):
            return os.path.join(SHARED, path[len("/shared/"):].lstrip("/"))
        return super().translate_path(path)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


def main():
    with Server(("127.0.0.1", PORT), Handler) as httpd:
        print(f"Клиент {NAME}: http://127.0.0.1:{PORT} (Ctrl+C — остановка)")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("Остановлено")


if __name__ == "__main__":
    main()
