"""Проверки интерфейса U01–U07 (Ф-27, уровень «6 через UI» + П-08).

По две проверки на клиента — успешное действие с чтением результата
и отказ с сохранением ввода:
  U01 A: подача показания — предварительный расчёт и номер дела на экране;
  U02 A: отказ на отрицательном значении — ошибка видна, ввод сохранён;
  U03 B: проведение дела — квитанция с суммой в уведомлении;
  U04 B: импорт неверного файла — отказ 422, файл остаётся выбранным;
  U05 C: решение по делу — вердикт виден на экране;
  U06 C: отказ по устаревшей версии (409) — решения не создано скрыто;
  U07 (П-08, дополнительно): черновик A переживает перезапуск сервиса,
      при недоступном сервисе нет ложного сообщения об успехе.

Взаимодействие — через экран (клики и поля), вызовы функций не засчитываются
(Ф-27). Страницы открываются с параметром ?api= — адрес тестового сервиса.
Тесты самодостаточны: свой сервис на порту 8162 и свои страницы на 8163–8165,
запущенному комплексу не мешают. Браузер: msedge → chrome → chromium (headless).

Запуск: python tests/test_browser.py
Перед первым запуском: pip install playwright (браузер отдельной установкой
не требуется — используется предустановленный Edge, канал msedge).
"""

import http.server
import json
import os
import shutil
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API_PORT = 8162
PAGE_PORTS = {"A": 8163, "B": 8164, "C": 8165}
BASE = f"http://127.0.0.1:{API_PORT}"

try:
    from playwright.sync_api import sync_playwright, expect
    HAVE_PLAYWRIGHT = True
except ImportError:
    HAVE_PLAYWRIGHT = False


def call(method, path, body=None, profile="A"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, method=method, data=data,
        headers={"Content-Type": "application/json", "X-Profile": profile})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read().decode()
            try:
                return r.status, (json.loads(raw) if raw else raw)
            except ValueError:
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw


_n = [0]


def cmd(action, args, profile="A"):
    _n[0] += 1
    return call("POST", "/command", {"commandId": f"ui-test-{_n[0]}",
                                     "action": action, "args": args}, profile)


class ApiFixture:
    """Тестовый сервис на временной базе (останавливается в U07)."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="pm02-ui-test-")
        self.db = os.path.join(self.dir, "test.db")
        self.proc = None

    def _check_port_free(self):
        """Чужой сервис на порту? Молча не подключаемся — сообщаем ясно:
        иначе тест пойдёт по чужой базе и «зелёный» результат будет ложным."""
        try:
            if call("GET", "/diag")[0] == 200:
                raise RuntimeError(
                    f"Порт {API_PORT} уже занят работающим сервисом — "
                    "остановите его (возможно, это незавершённый прошлый "
                    "запуск теста) и повторите")
        except RuntimeError:
            raise
        except Exception:
            pass

    def start(self):
        env = dict(os.environ, PM02_DB=self.db, PM02_PORT=str(API_PORT))
        for _ in range(3):
            self._check_port_free()
            self.proc = subprocess.Popen(
                [sys.executable, "API/server.py"], cwd=ROOT, env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(60):
                time.sleep(0.2)
                try:
                    if call("GET", "/diag")[0] == 200:
                        return
                except Exception:
                    pass
            self.proc.terminate()
            self.proc.wait(timeout=5)
        raise RuntimeError("Сервис не поднялся")

    def stop(self):
        if self.proc is None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.proc = None

    def cleanup(self):
        self.stop()
        shutil.rmtree(self.dir, ignore_errors=True)


def make_page_server(client, port):
    """Раздача страниц клиента — та же схема, что в launch.py."""
    root = os.path.join(ROOT, client)
    shared = os.path.join(ROOT, "shared")

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=root, **kwargs)

        def translate_path(self, path):
            if path.startswith("/shared/"):
                return os.path.join(shared, path[len("/shared/"):].lstrip("/"))
            return super().translate_path(path)

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def log_message(self, *args):
            pass

    socketserver.ThreadingTCPServer.allow_reuse_address = True
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


FX = ApiFixture()
PAGES = {}


def page_url(client):
    return (f"http://127.0.0.1:{PAGE_PORTS[client]}/index.html"
            f"?api={BASE}")


def setUpModule():
    if not HAVE_PLAYWRIGHT:
        raise unittest.SkipTest(
            "Playwright не установлен: pip install playwright")
    FX.start()
    for client, port in PAGE_PORTS.items():
        PAGES[client] = make_page_server(client, port)
    assert cmd("add_account", {"code": "LS1", "address": "ул. Экранная, 1"}, "S")[0] == 200
    assert cmd("add_meter", {"code": "M1", "account": "LS1",
                             "installedOn": "2026-11-01"}, "S")[0] == 200
    assert cmd("add_meter", {"code": "M2", "account": "LS1",
                             "installedOn": "2026-11-01"}, "S")[0] == 200
    text = open(os.path.join(ROOT, "data", "input.csv"), encoding="utf-8").read()
    s, d = cmd("import_readings", {"filename": "input.csv", "text": text}, "S")
    assert s == 200 and d.get("accepted") == 2, str(d)
    # скачок расхода по M2 для сигнала Ф-15 на экране В2
    jumps = "meter;date;reading\nM2;2027-01-01;10\nM2;2027-02-01;14\nM2;2027-03-01;30\n"
    s, d = cmd("import_readings", {"filename": "jump.csv", "text": jumps}, "S")
    assert s == 200 and d.get("accepted") == 3, str(d)


def tearDownModule():
    browser = getattr(TestUI, "browser", None)
    if browser is not None:
        browser.close()
    pw = getattr(TestUI, "pw", None)
    if pw is not None:
        pw.stop()
    for srv in PAGES.values():
        srv.shutdown()
        srv.server_close()
    FX.cleanup()


@unittest.skipUnless(HAVE_PLAYWRIGHT, "Playwright не установлен: pip install playwright")
class TestUI(unittest.TestCase):

    def setUp(self):
        if not hasattr(TestUI, "browser"):
            self._launch_browser()
        self.ctx = TestUI.browser.new_context()
        self.page = self.ctx.new_page()
        self.page.set_default_timeout(15000)

    def _launch_browser(self):
        pw = sync_playwright().start()
        TestUI.pw = pw
        for channel in ("msedge", "chrome", None):
            try:
                TestUI.browser = pw.chromium.launch(channel=channel,
                                                    headless=True)
                TestUI._channel = channel or "chromium"
                return
            except Exception:
                continue
        pw.stop()
        raise unittest.SkipTest(
            "Не найден браузер: установите Edge/Chrome или выполните "
            "playwright install chromium")

    def tearDown(self):
        self.ctx.close()

    # ------------------------------------------------------------- helpers --

    def open(self, client):
        self.page.goto(page_url(client))
        expect(self.page.locator("#status")).to_contain_text(
            "Сервис работает", timeout=20000)

    def screen_title(self, text):
        """Заголовок экрана (первый h2; подзаголовки label2 — тоже h2)."""
        return expect(self.page.locator("#screen h2").first).to_contain_text(text)

    def toast_bad(self):
        return self.page.locator(".toast.bad").last

    def toast_ok(self):
        return self.page.locator(".toast.ok").last

    # ------------------------------------------------------------- U01–U07 --

    def test_u01_a_submit_with_result(self):
        """U01: A, успешное действие — расчёт и номер дела читаются на экране."""
        self.open("A")
        self.page.click("nav >> text=А2 Ввод показаний")
        self.screen_title("А2. Ввод показаний")
        self.page.fill("#screen input[type=date]", "2027-03-01")
        self.page.fill("#screen input[type=number]", "22")
        self.page.click("#screen >> text=Рассчитать (без записи)")
        expect(self.page.locator("#screen .ok-box").first).to_contain_text(
            "Предварительный расчёт")
        # 22-14=8 м³ по правилу V1: 5*20 + 3*30 = 190
        expect(self.page.locator("#screen")).to_contain_text("190")
        self.page.click("#screen >> text=Подать заявку")
        expect(self.toast_ok()).to_contain_text("Выполнено: submit_reading")
        expect(self.page.locator("#screen .ok-box").last).to_contain_text(
            "Заявка подана: дело №")

    def test_u02_a_rejection_keeps_input(self):
        """U02: A, отказ — ошибка видна, введённые данные не очищены."""
        self.open("A")
        self.page.click("nav >> text=А2 Ввод показаний")
        self.screen_title("А2. Ввод показаний")
        self.page.fill("#screen input[type=date]", "2027-03-02")
        self.page.fill("#screen input[type=number]", "-3")
        self.page.click("#screen >> text=Подать заявку")
        expect(self.toast_bad()).to_contain_text("Отказ 422")
        expect(self.toast_bad()).to_contain_text("Показание неотрицательно")
        self.assertEqual(self.page.input_value("#screen input[type=number]"), "-3")
        self.assertEqual(self.page.input_value("#screen input[type=date]"),
                         "2027-03-02")
        draft = self.page.evaluate("localStorage.getItem('pm02-draft-a2')")
        self.assertIn("-3", draft)                       # черновик тоже сохранён

    def test_u03_b_conduct_with_receipt(self):
        """U03: B, проведение дела — квитанция с суммой читается в уведомлении."""
        self.open("B")
        self.page.click("nav >> text=Б3 Проверка и проведение")
        self.screen_title("Б3. Проверка и проведение")
        self.page.click("#screen >> button:has-text('Открыть')")
        expect(self.page.locator("#screen .ok-box")).to_contain_text(
            "Проверочный расчёт (Ф-03)")
        self.page.click("#screen >> button:has-text('Провести (записать начисление)')")
        expect(self.page.locator(".dialog")).to_be_visible()
        self.assertEqual(self.page.input_value(".dialog input[type=number]"), "1")
        self.page.click(".dialog button[type=submit]")
        expect(self.toast_ok()).to_contain_text("проведено")
        expect(self.toast_ok()).to_contain_text("190")   # 22-14=8 м³ → 190 руб.

    def test_u04_b_import_rejection_keeps_file(self):
        """U04: B (S), импорт неверного файла — отказ 422, файл не сброшен."""
        _, imp = call("GET", "/state?entity=imports", profile="S")
        n_before = imp["total"]
        _, r0 = call("GET", "/state?entity=readings&meter=M1", profile="S")
        n_read = r0["total"]
        self.open("B")
        self.page.select_option("#profile", "S")
        self.page.click("nav >> text=Б4 История операции")
        self.screen_title("Б4. История операции")
        self.page.set_input_files(
            "#screen input[type=file]",
            os.path.join(ROOT, "data", "invalid.csv"))
        expect(self.page.locator("#screen .error-box")).to_contain_text(
            "Найдены ошибки")
        expect(self.page.locator("#screen")).to_contain_text("строка 4")
        self.page.click("#screen >> button:has-text('Импортировать пакет (S)')")
        expect(self.toast_bad()).to_contain_text("Отказ 422")
        name = self.page.evaluate(
            "() => { const f = document.querySelector('#screen input[type=file]');"
            " return f && f.files[0] ? f.files[0].name : null; }")
        self.assertEqual(name, "invalid.csv")            # ввод сохранён
        # отказ зафиксирован в журнале: принято 0, отклонено 3 — без частичной загрузки
        _, imp2 = call("GET", "/state?entity=imports", profile="S")
        self.assertEqual(imp2["total"], n_before + 1)
        refused = imp2["items"][0]
        self.assertEqual(refused["accepted"], 0)
        self.assertEqual(refused["rejected"], 3)
        self.assertIn("строка 4", refused["reason"] or "")
        _, r = call("GET", "/state?entity=readings&meter=M1", profile="S")
        self.assertEqual(r["total"], n_read)             # записи не изменились

    def test_u05_c_decision_visible(self):
        """U05: C, успешное действие — вердикт решения виден на экране."""
        self.open("C")
        self.page.click("nav >> text=В3 Проверка замера")
        self.screen_title("В3. Проверка замера")
        self.page.click("#screen >> button:has-text('Проверить')")
        expect(self.page.locator("#screen h2", has_text="Решение по делу №1")
               ).to_contain_text("Решение по делу №1")
        self.page.click("#screen >> button:has-text('Принять решение')")
        expect(self.page.locator(".dialog")).to_be_visible()
        self.page.fill(".dialog textarea", "u05: замер подтверждён")
        self.page.click(".dialog button[type=submit]")
        expect(self.toast_ok()).to_contain_text("Выполнено: decide")
        expect(self.page.locator("#screen")).to_contain_text("замер подтверждён")

    def test_u06_c_stale_version_no_hidden_write(self):
        """U06: C, отказ по устаревшей версии — 409 виден, лишнего решения нет."""
        # подготовка второго дела через API
        s, d = cmd("submit_reading", {"account": "LS1", "meter": "M1",
                                      "rdate": "2027-04-01", "value": 26,
                                      "basis": "u06 замер"}, "A")
        self.assertEqual(s, 200, str(d))
        case = d["caseId"]
        s, d = cmd("accept_req", {"reqId": case, "expected_version": 1}, "B")
        self.assertEqual(s, 200, str(d))
        self.open("C")
        self.page.click("nav >> text=В3 Проверка замера")
        self.screen_title("В3. Проверка замера")
        # два дела в списке (№1 и №2) — открываем последнее
        self.page.locator("#screen >> button:has-text('Проверить')").last.click()
        expect(self.page.locator("#screen h2", has_text=f"Решение по делу №{case}")
               ).to_contain_text(f"Решение по делу №{case}")
        self.page.click("#screen >> button:has-text('Принять решение')")
        expect(self.page.locator(".dialog")).to_be_visible()
        # параллельно решение принимает другой инспектор через API
        s, d = cmd("decide", {"reqId": case, "basisVersion": 2,
                              "verdict": "confirmed", "comment": "опережение"}, "C")
        self.assertEqual(s, 200)
        # теперь решение из экрана идёт по устаревшей версии
        self.page.click(".dialog button[type=submit]")
        expect(self.toast_bad()).to_contain_text("Отказ 409")
        expect(self.toast_bad()).to_contain_text("Версия основания устарела")
        expect(self.toast_bad()).to_contain_text("действует редакция 3")
        # перезагрузка: решение ровно одно — экранная попытка не записана скрыто
        self.page.reload()
        expect(self.page.locator("#status")).to_contain_text("Сервис работает")
        self.page.click("nav >> text=В3 Проверка замера")
        self.screen_title("В3. Проверка замера")
        self.page.locator("#screen >> button:has-text('Проверить')").last.click()
        expect(self.page.locator("#screen h2", has_text=f"Решение по делу №{case}")
               ).to_contain_text(f"Решение по делу №{case}")
        self.assertEqual(self.page.get_by_text("замер подтверждён").count(), 1)

    def test_u07_p08_draft_survives_restart(self):
        """U07/П-08: черновик переживает выключение сервиса; ложного успеха нет."""
        self.open("A")
        self.page.click("nav >> text=А2 Ввод показаний")
        self.screen_title("А2. Ввод показаний")
        self.page.fill("#screen input[type=date]", "2027-05-01")
        self.page.fill("#screen input[type=number]", "30")
        draft = self.page.evaluate("localStorage.getItem('pm02-draft-a2')")
        self.assertIn("30", draft)
        # сервис выключен: подача — явный отказ, без ложного успеха
        FX.stop()
        self.page.click("#screen >> text=Подать заявку")
        expect(self.toast_bad()).to_contain_text("Сервис недоступен")
        self.assertEqual(self.page.locator(".toast.ok").count(), 0)
        # перезагрузка страницы при недоступном сервисе — экран строится
        self.page.reload()
        self.page.click("nav >> text=А2 Ввод показаний")
        self.screen_title("А2. Ввод показаний")
        self.assertEqual(self.page.input_value("#screen input[type=date]"),
                         "2027-05-01")
        self.assertEqual(self.page.input_value("#screen input[type=number]"), "30")
        # сервис снова работает: оба черновика доставлены, у каждого свой результат
        FX.start()
        self.page.reload()
        expect(self.page.locator("#status")).to_contain_text("Сервис работает",
                                                             timeout=20000)
        self.page.click("nav >> text=А2 Ввод показаний")
        self.screen_title("А2. Ввод показаний")
        self.page.click("#screen >> text=Подать заявку")
        expect(self.page.locator("#screen .ok-box")).to_contain_text(
            "Заявка подана: дело №")
        self.page.fill("#screen input[type=date]", "2027-06-01")
        self.page.fill("#screen input[type=number]", "31")
        self.page.click("#screen >> text=Подать заявку")
        expect(self.page.locator("#screen .ok-box")).to_contain_text(
            "Заявка подана: дело №")
        s, cases = call("GET", "/state?entity=cases", profile="S")
        delivered = [(c["rdate"], c["value"]) for c in cases["items"]
                     if c["rdate"] in ("2027-05-01", "2027-06-01")]
        self.assertIn(("2027-05-01", 30), delivered)
        self.assertIn(("2027-06-01", 31), delivered)
        with sqlite3.connect(f"file:{FX.db}?mode=ro", uri=True) as conn:
            ui_sent = conn.execute(
                "SELECT COUNT(DISTINCT id) FROM command"
                " WHERE action='submit_reading' AND id LIKE 'ui-%'").fetchone()[0]
        self.assertGreaterEqual(ui_sent, 2)              # у каждого свой код


if __name__ == "__main__":
    unittest.main(verbosity=2)
