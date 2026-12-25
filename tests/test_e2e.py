"""Сквозные проверки E01–E04 (Ф-27, уровень «4 сквозных»).

E01 — полный путь П-07: заявка A → возврат B → правка A → проведение B →
      решение C → подтверждение S; видимость результата в A; разрешённые
      действия соответствуют состоянию на каждом шаге.
E02 — восстановление П-08 (контракт хранилища): команда сохранена в БД,
      после перезапуска сервиса повтор с тем же кодом возвращает исходный
      ответ, изменённое тело под тем же кодом отклоняется (409).
E03 — согласование снимков П-12: отбор и снимок в C, изменение записи в B,
      выгрузка старого снимка отражает старые строки, снимки различимы.
E04 — предметный случай Ф-25: спор по идентификатору замера и замена
      прибора за одну дату; разность показаний разных приборов не
      начисляется; новые даты по выведенному прибору запрещены (Ф-02).

Тесты самодостаточны: свой сервис на порту 8161, своя временная база.
Запуск: python tests/test_e2e.py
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
PORT = 8161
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
    return call("POST", "/command", {"commandId": cid or f"e2e-{_n[0]}",
                                     "action": action, "args": args}, profile)


class Fixture:
    """Сервис на временной базе с поддержкой перезапуска (E02)."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="pm02-e2e-test-")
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


def setUpModule():
    FX.start()
    assert cmd("add_account", {"code": "LS1", "address": "ул. Сквозная, 1"}, "S")[0] == 200
    assert cmd("add_meter", {"code": "M1", "account": "LS1",
                             "installedOn": "2026-11-01"}, "S")[0] == 200
    assert cmd("add_meter", {"code": "M2", "account": "LS1",
                             "installedOn": "2026-11-01"}, "S")[0] == 200
    s, d = cmd("import_readings", {"filename": "input.csv", "text": INPUT_CSV}, "S")
    assert s == 200 and d.get("accepted") == 2, str(d)


def tearDownModule():
    FX.cleanup()


class TestEndToEnd(unittest.TestCase):

    def test_e01_full_cycle_p07(self):
        """E01/П-07: полный путь через все роли, видимость в A, действия по состоянию."""
        # A: заявка (проверочный расчёт Ф-03 делает B в карточке)
        s, d = cmd("submit_reading", {"account": "LS1", "meter": "M1",
                                      "rdate": "2027-03-01", "value": 20,
                                      "basis": "e01 замер"}, "A")
        self.assertEqual(s, 200, str(d))
        case = d["caseId"]
        self.assertEqual(d["version"], 1)
        # B: разрешённые действия для поданного дела (возврат, отказ, проведение)
        s, c = call("GET", f"/case?id={case}", profile="B")
        self.assertEqual(s, 200)
        self.assertEqual(c["allowedActions"],
                         ["return_req", "reject_req", "accept_req"])
        # A: собственных действий на поданном деле нет
        s, c = call("GET", f"/case?id={case}", profile="A")
        self.assertEqual(c["allowedActions"], [])
        # B: возврат на правку с причиной
        s, d = cmd("return_req", {"reqId": case, "expected_version": 1,
                                  "reason": "Уточните показание"}, "B")
        self.assertEqual(s, 200)
        self.assertEqual(d["state"], "returned")
        # A: причина видна, действие — правка
        s, c = call("GET", f"/case?id={case}", profile="A")
        self.assertEqual(c["req"]["return_reason"], "Уточните показание")
        self.assertEqual(c["allowedActions"], ["revise"])
        # A: новая редакция
        s, d = cmd("revise", {"reqId": case, "expected_version": 2, "value": 23,
                              "rdate": "2027-03-01", "basis": "уточнённый"}, "A")
        self.assertEqual(s, 200)
        self.assertEqual(d["version"], 3)
        # B: проведение — квитанция 220 руб. (V1: 23-14=9)
        s, acc = cmd("accept_req", {"reqId": case, "expected_version": 3}, "B")
        self.assertEqual(s, 200)
        self.assertEqual(acc["charge"]["amount"], 220)
        self.assertEqual(acc["charge"]["volume"], 9)
        self.assertEqual(acc["state"], "accepted")
        self.assertEqual(acc["version"], 4)
        # C: решение; заметки C не видны A
        s, c = call("GET", f"/case?id={case}", profile="C")
        self.assertEqual(c["allowedActions"], ["decide"])
        s, d = cmd("decide", {"reqId": case, "basisVersion": acc["version"],
                              "verdict": "confirmed", "comment": "штатный замер"}, "C")
        self.assertEqual(s, 200, str(d))
        self.assertEqual(d["state"], "decided")
        # B: подтверждение итога
        s, c = call("GET", f"/case?id={case}", profile="B")
        self.assertEqual(c["allowedActions"], ["confirm_outcome"])
        s, d = cmd("confirm_outcome", {"reqId": case, "expected_version": 5}, "S")
        self.assertEqual(s, 200)
        self.assertEqual(d["state"], "completed")
        # A: причина, обе редакции, итог; заметки C скрыты; действий больше нет
        s, c = call("GET", f"/case?id={case}", profile="A")
        self.assertTrue(c["req"]["return_reason"])
        self.assertEqual(len(c["editions"]), 2)
        self.assertEqual(c["editions"][0]["value"], 20)      # предыдущий ввод доступен
        self.assertEqual(c["editions"][1]["value"], 23)
        self.assertTrue(c["decisions"])
        self.assertNotIn("comment", c["decisions"][0])
        self.assertTrue(c["charges"])
        self.assertEqual(c["allowedActions"], [])
        self.assertEqual(c["req"]["state"], "completed")

    def test_e02_recovery_p08(self):
        """E02/П-08: команда сохранена в хранилище; перезапуск — исходный ответ."""
        args = {"account": "LS1", "meter": "M1", "rdate": "2027-06-01",
                "value": 40, "basis": "e02 черновик"}
        s, d = cmd("submit_reading", args, "A", cid="e02-draft-1")
        self.assertEqual(s, 200, str(d))
        case = d["caseId"]
        # контракт хранилища: команда с ответом записана в БД
        with sqlite3.connect(f"file:{FX.db}?mode=ro", uri=True) as conn:
            row = conn.execute("SELECT id, action, response, ok FROM command"
                               " WHERE id='e02-draft-1'").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row[0], "e02-draft-1")
        self.assertEqual(row[1], "submit_reading")
        self.assertTrue(row[3])
        self.assertIn("caseId", row[2])
        # перезапуск сервиса
        FX.restart()
        s, diag = call("GET", "/diag")
        self.assertEqual(s, 200)
        s, cases = call("GET", "/state?entity=cases", profile="S")
        total_before = cases["total"]
        s, readings = call("GET", "/state?entity=readings", profile="S")
        read_before = readings["total"]
        # повтор черновика с тем же кодом — исходный ответ, без новой записи
        s, d2 = cmd("submit_reading", args, "A", cid="e02-draft-1")
        self.assertEqual(s, 200)
        self.assertTrue(d2.get("repeated"))
        self.assertEqual(d2.get("caseId"), case)
        s, cases = call("GET", "/state?entity=cases", profile="S")
        self.assertEqual(cases["total"], total_before)
        # изменённое тело под тем же кодом — 409
        s, d3 = cmd("submit_reading", dict(args, value=41), "A", cid="e02-draft-1")
        self.assertEqual(s, 409)
        # данные после перезапуска целы
        s, readings = call("GET", "/state?entity=readings", profile="S")
        self.assertEqual(readings["total"], read_before)

    def test_e03_snapshots_p12(self):
        """E03/П-12: снимок фиксирует строки; старый снимок выгружает старые данные."""
        s, d = cmd("migrate", {}, "S")
        self.assertEqual(s, 200)
        self.assertEqual(d.get("schemaVersion"), 2)
        # C: отбор по счёту и снимок №1
        s, d = cmd("save_filter", {"code": "F1", "filter": {"account": "LS1"}}, "C")
        self.assertEqual(s, 200)
        s, d = cmd("make_snapshot", {"code": "F1", "filter": {"account": "LS1"}}, "C")
        self.assertEqual(s, 200)
        snap1 = d["snapshotId"]
        # B: изменение записи — исправление замера февраля
        s, r = call("GET", "/state?entity=readings&meter=M1", profile="B")
        feb = [x for x in r["items"] if x["rdate"] == "2027-02-01"][0]
        s, d = cmd("request_correction", {"account": "LS1", "meter": "M1",
                                          "readingId": feb["id"], "newValue": 16,
                                          "reason": "е03 правка февраля"}, "A")
        self.assertEqual(s, 200, str(d))
        # проведение исправления подтверждает контролёр (профиль S в клиенте B)
        s, d = cmd("accept_req", {"reqId": d["caseId"], "expected_version": 1}, "S")
        self.assertEqual(s, 200, str(d))
        # C: снимок №2 после изменения
        s, d = cmd("make_snapshot", {"code": "F1", "filter": {"account": "LS1"}}, "C")
        snap2 = d["snapshotId"]
        self.assertNotEqual(snap1, snap2)
        # выгрузка: старый снимок отражает старые строки, новый — исправление
        s, r1 = call("GET", f"/report?snapshot={snap1}", profile="S")
        s, r2 = call("GET", f"/report?snapshot={snap2}", profile="S")
        self.assertEqual(s, 200)
        self.assertIsInstance(r1, str)
        self.assertNotEqual(r1, r2)
        self.assertNotIn("е03 правка февраля", r1)
        self.assertIn("е03 правка февраля", r2)
        self.assertIn("Секция: действующие начисления", r1)
        # выгрузка только контролёром (Ф-20)
        s, _ = call("GET", f"/report?snapshot={snap1}", profile="B")
        self.assertEqual(s, 403)

    def test_e04_dispute_and_replacement_f25(self):
        """E04/Ф-25: спор по идентификатору, замена прибора за одну дату, Ф-02."""
        text = "meter;date;reading\nM2;2027-04-01;10\nM2;2027-05-01;14\nM2;2027-06-01;23\n"
        s, d = cmd("import_readings", {"filename": "e04.csv", "text": text}, "S")
        self.assertEqual(s, 200)
        self.assertEqual(d.get("accepted"), 3)
        s, d = cmd("submit_reading", {"account": "LS1", "meter": "M2",
                                      "rdate": "2027-07-01", "value": 24,
                                      "basis": "e04 замер"}, "A")
        self.assertEqual(s, 200)
        s, d = cmd("accept_req", {"reqId": d["caseId"], "expected_version": 1}, "B")
        self.assertEqual(s, 200, str(d))
        # спор: исправление по идентификатору замера M1 под именем M2N отклоняется
        s, r = call("GET", "/state?entity=readings&meter=M1", profile="S")
        m1_id = r["items"][0]["id"]
        s, d = cmd("request_correction", {"account": "LS1", "meter": "M2N",
                                          "readingId": m1_id, "newValue": 12,
                                          "reason": "спор расхода"}, "A")
        self.assertEqual(s, 422)
        self.assertIn("принадлежит прибору", d.get("message", ""))
        # замена прибора: последний замер старого и первый нового за одну дату
        s, d = cmd("replace_meter", {"account": "LS1", "oldMeter": "M2",
                                     "newMeter": "M2N", "rdate": "2027-08-01",
                                     "oldLastValue": 24, "newFirstValue": 24}, "S")
        self.assertEqual(s, 200, str(d))
        s, r = call("GET", "/state?entity=meters&account=LS1", profile="S")
        meters = {m["code"]: m for m in r["items"]}
        self.assertEqual(meters["M2"]["removed_on"], "2027-08-01")
        self.assertEqual(meters["M2N"]["installed_on"], "2027-08-01")
        s, r = call("GET", "/state?entity=readings&account=LS1", profile="S")
        on_date = [(x["meter_code"], x["value"]) for x in r["items"]
                   if x["rdate"] == "2027-08-01"]
        self.assertIn(("M2", 24), on_date)
        self.assertIn(("M2N", 24), on_date)
        # межприборной разницы нет: у нового прибора начислений с объёмом нет
        s, r = call("GET", "/state?entity=charges&meter=M2N", profile="S")
        self.assertTrue(all(c["volume"] == 0 for c in r["items"]),
                        str(r["items"]))
        # Ф-02: новые даты по выведенному прибору запрещены
        s, d = cmd("submit_reading", {"account": "LS1", "meter": "M2",
                                      "rdate": "2027-09-01", "value": 30,
                                      "basis": "поздний замер"}, "A")
        self.assertEqual(s, 422)
        self.assertIn("выведен", d.get("message", ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
