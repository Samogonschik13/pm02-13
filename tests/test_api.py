"""Формализованные проверки БД/API I01–I10 (Ф-27, уровень «10 с БД и API»).

Порядок и смысл — из ТЗ: перезапуск; запрет импорта для обычной роли;
повтор миграции; импорт; повтор импорта; откат неверного файла; сбой П-05;
повтор команды; изменение тела под тем же кодом; устаревшая версия.

Тесты самодостаточны: поднимают свой сервис на порту 8160 со своей
временной базой — запущенному комплексу (8150–8153) не мешают.
Запуск: python tests/test_api.py
Конфликт ключа при импорте — I11, проверяется в scripts/smoke_api.py.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8160
BASE = f"http://127.0.0.1:{PORT}"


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
            except ValueError:          # не JSON (например, report.csv с BOM)
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw


_n = [0]


def cmd(action, args, profile="A", cid=None):
    _n[0] += 1
    return call("POST", "/command", {"commandId": cid or f"api-{_n[0]}",
                                     "action": action, "args": args}, profile)


class Fixture:
    """Сервис на временной базе с поддержкой перезапуска (I01, E02)."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="pm02-api-test-")
        self.db = os.path.join(self.dir, "test.db")
        self.proc = None

    def _check_port_free(self):
        """Чужой сервис на порту? Молча не подключаемся — сообщаем ясно:
        иначе тест пойдёт по чужой базе и «зелёный» результат будет ложным."""
        try:
            if call("GET", "/diag")[0] == 200:
                raise RuntimeError(
                    f"Порт {PORT} уже занят работающим сервисом — "
                    "остановите его (возможно, это незавершённый прошлый "
                    "запуск теста) и повторите")
        except RuntimeError:
            raise
        except Exception:
            pass

    def start(self):
        env = dict(os.environ, PM02_DB=self.db, PM02_PORT=str(PORT))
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

    def restart(self):
        self.stop()
        self.start()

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


FX = Fixture()
INPUT_CSV = open(os.path.join(ROOT, "data", "input.csv"), encoding="utf-8").read()
INVALID_CSV = open(os.path.join(ROOT, "data", "invalid.csv"), encoding="utf-8").read()


def setUpModule():
    FX.start()
    assert cmd("add_account", {"code": "LS1", "address": "ул. Тестовая, 1"}, "S")[0] == 200
    assert cmd("add_meter", {"code": "M1", "account": "LS1",
                             "installedOn": "2026-11-01"}, "S")[0] == 200
    assert cmd("add_meter", {"code": "M2", "account": "LS1",
                             "installedOn": "2026-11-01"}, "S")[0] == 200


def tearDownModule():
    FX.cleanup()


def readings_total(meter=None):
    q = "/state?entity=readings" + (f"&meter={meter}" if meter else "")
    return call("GET", q, profile="S")[1]["total"]


class TestIntegration(unittest.TestCase):

    def test_i01_restart_keeps_data(self):
        """I01/Ф-27: перезапуск — база, справочники и журнал команд сохраняются."""
        s, acc = call("GET", "/state?entity=accounts", profile="S")
        self.assertEqual(s, 200)
        before = len(acc["items"])
        FX.restart()
        s, diag = call("GET", "/diag")
        self.assertEqual(s, 200)
        s, acc2 = call("GET", "/state?entity=accounts", profile="S")
        self.assertEqual(len(acc2["items"]), before)
        self.assertEqual([a["code"] for a in acc2["items"]],
                         [a["code"] for a in acc["items"]])

    def test_i02_import_rights(self):
        """I02/Ф-27: запрет импорта для обычной роли (403), превью — доступно."""
        s, d = cmd("import_readings", {"filename": "input.csv",
                                       "text": INPUT_CSV}, "B")
        self.assertEqual(s, 403, str(d))
        self.assertEqual(readings_total(), 0)            # ничего не записано
        s, d = cmd("preview_import", {"filename": "input.csv",
                                      "text": INPUT_CSV}, "B")
        self.assertEqual(s, 200)                         # превью разрешено расчётчику
        self.assertTrue(d.get("valid"))

    def test_i03_migration_repeatable(self):
        """I03/Ф-27: повтор миграции без изменений ключей и записей."""
        s, d = cmd("migrate", {}, "S")
        self.assertEqual(s, 200)
        self.assertEqual(d.get("schemaVersion"), 2)
        s, d2 = cmd("migrate", {}, "S")
        self.assertEqual(s, 200)
        self.assertTrue(d2.get("alreadyMigrated"))
        with sqlite3.connect(f"file:{FX.db}?mode=ro", uri=True) as conn:
            ver = conn.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(ver, 2)

    def test_i04_import_accepted(self):
        """I04/Ф-27: импорт input.csv — принято 2, записи в базе."""
        s, d = cmd("import_readings", {"filename": "input.csv",
                                       "text": INPUT_CSV}, "S")
        self.assertEqual(s, 200, str(d))
        self.assertEqual(d.get("accepted"), 2)
        self.assertEqual(d.get("skipped"), 0)
        self.assertEqual(readings_total("M1"), 2)

    def test_i05_reimport_no_duplicates(self):
        """I05/Ф-27: повтор импорта — 0/2, без дублей, с пояснением."""
        s, d = cmd("import_readings", {"filename": "input.csv",
                                       "text": INPUT_CSV}, "S")
        self.assertEqual(s, 200)
        self.assertEqual(d.get("accepted"), 0)
        self.assertEqual(d.get("skipped"), 2)
        self.assertIn("Повторный импорт", d.get("reason") or "")
        self.assertEqual(readings_total("M1"), 2)

    def test_i06_invalid_file_rolled_back(self):
        """I06/Ф-27: откат неверного файла — пакет целиком, без частичных записей."""
        before = readings_total()
        s, d = cmd("import_readings", {"filename": "invalid.csv",
                                       "text": INVALID_CSV}, "S")
        self.assertEqual(s, 422, str(d))
        self.assertEqual(d.get("row"), 4)
        self.assertIn("Пакет отклонён", d.get("message", ""))
        self.assertEqual(readings_total(), before)       # ни одной частичной записи

    def test_i07_p05_failure_rollback(self):
        """I07/Ф-27: сбой П-05 внутри операции — откат, повтор даёт результат один раз."""
        text = "meter;date;reading\nM2;2027-04-01;10\nM2;2027-05-01;14\nM2;2027-06-01;23\n"
        s, d = cmd("import_readings", {"filename": "p02.csv", "text": text}, "S")
        self.assertEqual(s, 200)
        self.assertEqual(d.get("accepted"), 3)
        s, r = call("GET", "/state?entity=readings&meter=M2", profile="S")
        mid = [x for x in r["items"] if x["rdate"] == "2027-05-01"][0]
        # исправление Ф-06: пересчёт соседних интервалов по правилу V2
        s, d = cmd("request_correction", {"account": "LS1", "meter": "M2",
                                          "readingId": mid["id"], "newValue": 18,
                                          "reason": "i07 исправление"}, "A")
        self.assertEqual(s, 200, str(d))
        case = d["caseId"]
        s, d = cmd("accept_req", {"reqId": case, "expected_version": 1}, "S")
        self.assertEqual(s, 200)
        self.assertEqual(sorted(c["newAmount"] for c in d.get("recalculated", [])),
                         [100, 160])
        s, r = call("GET", "/state?entity=charges&meter=M2", profile="S")
        sup_before = len([c for c in r["items"] if c["status"] == "superseded"])
        # повторный сбой: исключение после первой записи (П-05)
        s, d = cmd("request_correction", {"account": "LS1", "meter": "M2",
                                          "readingId": mid["id"], "newValue": 20,
                                          "reason": "i07 сбой"}, "A")
        self.assertEqual(s, 200, str(d))
        case2 = d["caseId"]
        s, d = cmd("accept_req", {"reqId": case2, "expected_version": 1,
                                  "_fail_after": 1}, "S")
        self.assertEqual(s, 500)
        self.assertEqual(d.get("kind"), "internal")
        s, r = call("GET", "/state?entity=charges&meter=M2", profile="S")
        sup_after = len([c for c in r["items"] if c["status"] == "superseded"])
        s, r = call("GET", "/state?entity=readings&meter=M2", profile="S")
        value_now = [x for x in r["items"] if x["rdate"] == "2027-05-01"][0]["value"]
        self.assertEqual(sup_after, sup_before)          # откат без частичных изменений
        self.assertEqual(value_now, 18)
        s, d = cmd("accept_req", {"reqId": case2, "expected_version": 1}, "S")
        self.assertEqual(s, 200)
        self.assertEqual(len(d.get("recalculated", [])), 2)   # повтор — один раз

    def test_i08_command_replay(self):
        """I08/Ф-27: повтор команды с тем же кодом — исходный ответ без новой записи."""
        args = {"account": "LS1", "meter": "M1", "rdate": "2027-03-01",
                "value": 20, "basis": "i08 замер"}
        s, d = cmd("submit_reading", args, "A", cid="api-i08-case")
        self.assertEqual(s, 200, str(d))
        case = d["caseId"]
        s, cases = call("GET", "/state?entity=cases", profile="S")
        total_before = cases["total"]
        s, d2 = cmd("submit_reading", args, "A", cid="api-i08-case")
        self.assertEqual(s, 200)
        self.assertTrue(d2.get("repeated"))
        self.assertEqual(d2.get("caseId"), case)
        s, cases2 = call("GET", "/state?entity=cases", profile="S")
        self.assertEqual(cases2["total"], total_before)  # новая запись не создана

    def test_i09_changed_body_conflict(self):
        """I09/Ф-27: изменённое тело под тем же кодом команды — 409."""
        s, d = cmd("submit_reading",
                   {"account": "LS1", "meter": "M1", "rdate": "2027-03-01",
                    "value": 21, "basis": "i09 замер"}, "A", cid="api-i08-case")
        self.assertEqual(s, 409, str(d))

    def test_i10_stale_version_rejected(self):
        """I10/Ф-27: правка по устаревшей версии — 409 с действующей редакцией."""
        s, cases = call("GET", "/state?entity=cases&state=submitted", profile="S")
        target = [c for c in cases["items"]
                  if c["meter_code"] == "M1" and c["value"] == 20][0]
        rid, ver = target["id"], target["version"]
        s, d = cmd("accept_req", {"reqId": rid, "expected_version": ver}, "B")
        self.assertEqual(s, 200, str(d))
        s, d = cmd("decide", {"reqId": rid, "basisVersion": ver,
                              "verdict": "confirmed"}, "C")
        self.assertEqual(s, 409, str(d))
        self.assertIn("current", d)
        self.assertEqual(d["current"].get("version"), ver + 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
