"""Смоук-проверка комплекса ПМ.02 вариант 13 (интеграция через реальный HTTP).

Поднимает сервис на временной базе и проходит ключевые сценарии:
полный цикл П-07, идемпотентность П-09, импорт П-04, миграция П-11,
исправление П-02 (Ф-06), закрытый месяц П-03 (Ф-07), сбой П-05, Ф-25.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

# Корень проекта — на уровень выше папки scripts; работает на любом ПК,
# где лежит проект (Windows/Linux), путь от текущего каталога не зависит.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8159          # нестандартный порт, чтобы не мешать запущенному сервису
BASE = f"http://127.0.0.1:{PORT}"
FAILED = []


def call(method, path, body=None, profile="A"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, method=method, data=data,
        headers={"Content-Type": "application/json", "X-Profile": profile})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read().decode()
            if (r.headers.get("Content-Type", "").startswith("application/json")
                    and raw):
                return r.status, json.loads(raw)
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
    cid = cid or f"smoke-{_n[0]}"
    return call("POST", "/command", {"commandId": cid, "action": action,
                                     "args": args}, profile)


def check(name, cond, detail=""):
    mark = "OK  " if cond else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILED.append(name)


def main():
    db_path = tempfile.mktemp(suffix=".db")
    env = dict(os.environ, PM02_DB=db_path, PM02_PORT=str(PORT))
    try:
        if call("GET", "/diag")[0] == 200:
            print(f"Порт {PORT} уже занят работающим сервисом — остановите "
                  "его и повторите запуск смоука")
            return 1
    except Exception:
        pass
    srv = subprocess.Popen([sys.executable, "API/server.py"], cwd=ROOT, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            time.sleep(0.2)
            try:
                code, diag = call("GET", "/diag")
                if code == 200:
                    break
            except Exception:
                pass
        else:
            print("Сервис не поднялся")
            return 1

        # --- справочники и импорт -------------------------------------------------
        s, d = cmd("add_account", {"code": "LS1", "address": "ул. Учебная, 1"}, "S")
        check("справочник: счёт LS1", s == 200 and d["ok"])
        s, d = cmd("add_meter", {"code": "M1", "account": "LS1",
                                 "installedOn": "2026-11-01"}, "S")
        check("справочник: прибор M1", s == 200 and d["ok"])
        s, d = cmd("add_meter", {"code": "M2", "account": "LS1",
                                 "installedOn": "2026-11-01"}, "S")
        check("справочник: прибор M2", s == 200 and d["ok"])

        text = open(os.path.join(ROOT, "data", "input.csv"), encoding="utf-8").read()
        invalid = open(os.path.join(ROOT, "data", "invalid.csv"), encoding="utf-8").read()

        s, d = cmd("import_readings", {"filename": "input.csv", "text": text}, "B")
        check("I02: импорт запрещён обычной роли (403)", s == 403, f"code={s}")
        s, d = cmd("import_readings", {"filename": "input.csv", "text": text}, "S")
        check("I04: импорт input.csv — принято 2", s == 200 and d.get("accepted") == 2,
              str(d))
        s, d = cmd("import_readings", {"filename": "input.csv", "text": text}, "S")
        check("I05: повтор импорта — 0 принятых, 2 пропущенных",
              s == 200 and d.get("accepted") == 0 and d.get("skipped") == 2, str(d))
        s, d = cmd("import_readings", {"filename": "invalid.csv", "text": invalid}, "S")
        check("I06/П-04: invalid.csv отклонён (422), причина у строки 4",
              s == 422 and d.get("row") == 4, f"code={s} {d.get('message','')}")
        s, r = call("GET", "/state?entity=readings&meter=M1", profile="S")
        check("П-04: частичных записей нет (2 показания)",
              len(r["items"]) == 2, f"n={len(r['items'])}")

        # --- полный цикл П-07 ------------------------------------------------------
        s, d = cmd("submit_reading", {"account": "LS1", "meter": "M1",
                                      "rdate": "2027-03-01", "value": 20,
                                      "basis": "ежемесячный замер"})
        check("П-07: заявка создана (caseId 1, версия 1)",
              s == 200 and d.get("caseId") == 1 and d.get("version") == 1, str(d))
        s, d = cmd("return_req", {"reqId": 1, "expected_version": 1,
                                  "reason": "Уточните показание за март"}, "B")
        check("П-07: возврат на правку (версия 2)",
              s == 200 and d.get("state") == "returned", str(d))
        s, d = cmd("revise", {"reqId": 1, "expected_version": 2, "value": 23,
                              "rdate": "2027-03-01", "basis": "уточнённый замер"})
        check("П-07: новая редакция (версия 3)",
              s == 200 and d.get("version") == 3, str(d))
        s, acc = cmd("accept_req", {"reqId": 1, "expected_version": 3}, "B")
        check("П-07/П-01: проведение (версия 4), квитанция 14→23 = 220 руб. (V1)",
              s == 200 and acc.get("charge", {}).get("amount") == 220, str(acc))
        acc_version = acc["version"]
        s, d = cmd("decide", {"reqId": 1, "basisVersion": acc_version,
                              "verdict": "confirmed", "comment": "штатный замер"}, "C")
        check("П-07: решение C (версия 5)", s == 200 and d.get("state") == "decided",
              str(d))
        s, d = cmd("confirm_outcome", {"reqId": 1, "expected_version": 5}, "S")
        check("П-07: итог подтверждён в B (версия 6, completed)",
              s == 200 and d.get("state") == "completed", str(d))
        s, d = call("GET", "/case?id=1", profile="A")
        ok_case = ("req" in d and d["req"]["return_reason"]
                   and len(d["editions"]) == 2 and d["decisions"]
                   and "comment" not in d["decisions"][0])
        check("П-07: A видит причину, редакции и итог; заметки C скрыты",
              ok_case, str(d)[:300])

        # --- идемпотентность П-09 --------------------------------------------------
        args_sub = {"account": "LS1", "meter": "M1", "rdate": "2027-04-01",
                    "value": 30, "basis": "ежемесячный замер"}
        s, d = cmd("submit_reading", args_sub, cid="smoke-submit-repeat")
        check("П-09: команда принята (дело 2)", s == 200 and d.get("caseId") == 2,
              str(d))
        s2, d2 = cmd("submit_reading", args_sub, cid="smoke-submit-repeat")
        check("I08/П-09: повтор с тем же кодом даёт исходный ответ без новой записи",
              s2 == 200 and d2.get("repeated") is True
              and d2.get("caseId") == 2, str(d2))
        s3, d3 = cmd("submit_reading", dict(args_sub, value=31),
                     cid="smoke-submit-repeat")
        check("I09: изменённое тело под тем же кодом даёт 409", s3 == 409,
              f"code={s3}")
        s, d = cmd("accept_req", {"reqId": 2, "expected_version": 1}, "B")
        v_after_accept = d["version"]
        s, d = cmd("decide", {"reqId": 2, "basisVersion": v_after_accept,
                              "verdict": "confirmed"}, "C")
        s, d = cmd("decide", {"reqId": 2, "basisVersion": v_after_accept,
                              "verdict": "reread"}, "C")
        check("П-10/I10: правка по устаревшей версии отклонена (409) "
              "с действующей редакцией", s == 409 and "current" in d, f"code={s}")

        # --- I01/Ф-27: перезапуск сервиса — данные сохраняются -------------------------
        s, r0 = call("GET", "/state?entity=readings", profile="S")
        total0 = r0["total"]
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
        srv = subprocess.Popen([sys.executable, "API/server.py"], cwd=ROOT, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            time.sleep(0.2)
            try:
                if call("GET", "/diag")[0] == 200:
                    break
            except Exception:
                pass
        s, r1 = call("GET", "/state?entity=readings", profile="S")
        check("I01/Ф-27: перезапуск сервиса — база сохранена, сервис отвечает",
              s == 200 and r1["total"] == total0 and total0 > 0,
              f"was={total0} now={r1['total']}")

        # --- миграция П-11 ----------------------------------------------------------
        s, before = call("GET", "/state?entity=readings", profile="S")
        s, d = cmd("migrate", {}, "S")
        check("П-11: миграция V1→V2", s == 200 and d.get("schemaVersion") == 2)
        s, d = cmd("migrate", {}, "S")
        check("I03: повтор миграции без изменений",
              s == 200 and d.get("alreadyMigrated") is True)
        s, after = call("GET", "/state?entity=readings", profile="S")
        check("П-11: ключи и число записей прежние",
              before["total"] == after["total"]
              and [x["id"] for x in before["items"]] == [x["id"] for x in after["items"]])

        # --- П-02: исправление внутреннего показания (Ф-06) --------------------------
        text2 = "meter;date;reading\nM2;2027-04-01;10\nM2;2027-05-01;14\nM2;2027-06-01;23\n"
        s, d = cmd("import_readings", {"filename": "p02.csv", "text": text2}, "S")
        check("П-02: импорт 10, 14, 23 (правило V2)", s == 200 and d.get("accepted") == 3)
        s, r = call("GET", "/state?entity=charges&meter=M2", profile="S")
        amounts = sorted(c["amount"] for c in r["items"])
        check("П-02: квитанции 80 и 190 руб. (норма 8)",
              amounts == [80, 190], str(amounts))
        s, r = call("GET", "/state?entity=readings&meter=M2", profile="S")
        mid = [x for x in r["items"] if x["rdate"] == "2027-05-01"][0]
        s, d = cmd("request_correction", {"account": "LS1", "meter": "M2",
                                          "readingId": mid["id"], "newValue": 18,
                                          "reason": "техническая ошибка замера"})
        check("П-02: заявка на исправление создана", s == 200, str(d))
        corr1 = d["caseId"]
        s, d = cmd("accept_req", {"reqId": corr1, "expected_version": 1}, "S")
        new_amounts = sorted(c["newAmount"] for c in d.get("recalculated", []))
        check("П-02: два интервала пересчитаны на 160 и 100 руб.",
              s == 200 and new_amounts == [100, 160],
              str(d.get("recalculated")))
        s, d = cmd("submit_reading", {"account": "LS1", "meter": "M2",
                                      "rdate": "2027-07-01", "value": 24,
                                      "basis": "ежемесячный замер"})
        s, d = cmd("accept_req", {"reqId": d["caseId"], "expected_version": 1}, "B")
        check("П-02: замер 24 принят", s == 200, str(d))
        s, r = call("GET", "/state?entity=charges&meter=M2", profile="S")
        active = [c for c in r["items"] if c["status"] == "active"]
        sup = [c for c in r["items"] if c["status"] == "superseded"]
        check("П-02: старые суммы в истории (2 снятые редакции), новые действуют",
              len(sup) == 2 and len(active) == 3, f"act={len(active)} sup={len(sup)}")

        # --- П-05: сбой внутри операции ---------------------------------------------
        s, r = call("GET", "/state?entity=readings&meter=M2", profile="S")
        mid2 = [x for x in r["items"] if x["rdate"] == "2027-05-01"][0]
        s, d = cmd("request_correction", {"account": "LS1", "meter": "M2",
                                          "readingId": mid2["id"], "newValue": 20,
                                          "reason": "повторная сверка"})
        req3 = d["caseId"]
        s, d = cmd("accept_req", {"reqId": req3, "expected_version": 1,
                                  "_fail_after": 1}, "S")
        check("П-05: сбой внутри операции — технический отказ (500)",
              s == 500 and d.get("kind") == "internal", f"code={s}")
        s, r = call("GET", "/state?entity=charges&meter=M2", profile="S")
        sup_after = len([c for c in r["items"] if c["status"] == "superseded"])
        s, r = call("GET", "/state?entity=readings&meter=M2", profile="S")
        value_now = [x for x in r["items"] if x["rdate"] == "2027-05-01"][0]["value"]
        check("П-05: через новое соединение — откат без частичных изменений",
              sup_after == 2 and value_now == 18,
              f"sup={sup_after} val={value_now}")
        s, d = cmd("accept_req", {"reqId": req3, "expected_version": 1}, "S")
        check("П-05: повтор после отключения сбоя — успех один раз",
              s == 200 and len(d.get("recalculated", [])) == 2, str(d)[:200])

        # --- П-03: закрытый месяц (Ф-07). Данные M1: 10 (01), 14 (02), 23 (03), 30 (04)
        s, d = cmd("close_month", {"account": "LS1", "month": "2027-02"}, "S")
        check("П-03: февраль закрыт (итог 80 руб.)",
              s == 200 and d.get("total") == 80, str(d))
        s, d = cmd("close_month", {"account": "LS1", "month": "2027-02"}, "S")
        check("П-03: повторное закрытие того же месяца отклонено", s == 422)
        s, r = call("GET", "/state?entity=readings&meter=M1", profile="S")
        feb = [x for x in r["items"] if x["rdate"] == "2027-02-01"][0]
        # Нарушение порядка выявляется при проведении B, а не при подаче A.
        s, d = cmd("request_correction", {"account": "LS1", "meter": "M1",
                                          "readingId": feb["id"], "newValue": 8,
                                          "reason": "ошибка порядка"})
        s, d = cmd("accept_req", {"reqId": d["caseId"], "expected_version": 1}, "S")
        check("П-03/Ф-06: порядок слева нарушен (8 < 10) — ни один интервал "
              "не изменён", s == 422 and "порядок" in d.get("message", ""),
              f"code={s} {d.get('message','')}")
        # Исправление вверх: фев (закрытый) — строка разницы; март (открытый) — новая редакция
        s, d = cmd("request_correction", {"account": "LS1", "meter": "M1",
                                          "readingId": feb["id"], "newValue": 16,
                                          "reason": "исправление вверх"})
        s, d = cmd("accept_req", {"reqId": d["caseId"], "expected_version": 1}, "S")
        check("П-03: разница по закрытому месяцу выдана строкой в открытом периоде",
              s == 200 and len(d.get("diffLines", [])) == 1, str(d)[:200])
        diff1 = d["diffLines"][0]["diff"]
        check("П-03: разница +50 руб. (130 − 80: 6 м³ по правилу V1)",
              diff1 == 50, f"diff={diff1}")
        s, r = call("GET", "/state?entity=readings&meter=M1", profile="S")
        feb = [x for x in r["items"] if x["rdate"] == "2027-02-01"][0]
        s, d = cmd("request_correction", {"account": "LS1", "meter": "M1",
                                          "readingId": feb["id"], "newValue": 14,
                                          "reason": "возврат к исходному"})
        s, d = cmd("accept_req", {"reqId": d["caseId"], "expected_version": 1}, "S")
        diff2 = d["diffLines"][0]["diff"]
        check("П-03: итог двух корректировок равен нулю (учёт выданных разниц)",
              s == 200 and diff1 + diff2 == 0, f"{diff1}+{diff2}")
        s, r = call("GET", "/state?entity=charges&meter=M1", profile="S")
        feb_ch = [c for c in r["items"] if c["period"] == "2027-02"
                  and c["kind"] == "period"]
        check("П-03: прежняя квитанция закрытого месяца доступна без изменений",
              feb_ch and feb_ch[0]["amount"] == 80 and feb_ch[0]["closed"] == 1,
              str(feb_ch))

        # --- П-04: конфликт ключа — отказ пакета без скрытой перезаписи ---------------
        s, r = call("GET", "/state?entity=readings&meter=M1", profile="S")
        n_before = r["total"]
        add_text = open(os.path.join(ROOT, "data", "add_readings.csv"),
                        encoding="utf-8").read()
        s, d = cmd("import_readings", {"filename": "add_readings.csv",
                                       "text": add_text}, "S")
        check("I11/П-04: конфликт ключа (M1, 2027-04-01: 30 вместо 27) — "
              "пакет отклонён (422)",
              s == 422 and "уже существует" in d.get("message", ""),
              f"code={s} {str(d.get('message', ''))[:120]}")
        s, r = call("GET", "/state?entity=readings&meter=M1", profile="S")
        check("I11/П-04: после отказа пакета число записей не изменилось",
              r["total"] == n_before, f"was={n_before} now={r['total']}")

        # --- Ф-25: спор и замена прибора ---------------------------------------------
        s, d = cmd("replace_meter", {"account": "LS1", "oldMeter": "M2",
                                     "newMeter": "M2N", "rdate": "2027-08-01",
                                     "oldLastValue": 24, "newFirstValue": 24}, "S")
        check("Ф-25: замена прибора — последний и первый замер за одну дату",
              s == 200, str(d))
        s, r = call("GET", "/state?entity=readings&meter=M2", profile="S")
        old_june = [x for x in r["items"] if x["rdate"] == "2027-06-01"][0]
        s, d = cmd("request_correction", {"account": "LS1", "meter": "M2N",
                                          "readingId": old_june["id"],
                                          "newValue": 21, "reason": "спор расхода"})
        check("Ф-25: привязка исправления по идентификатору чужого прибора "
              "отклонена", s == 422 and "принадлежит прибору" in d.get("message", ""),
              f"code={s} {d.get('message','')}")
        s, d = cmd("submit_reading", {"account": "LS1", "meter": "M2",
                                      "rdate": "2027-09-01", "value": 30,
                                      "basis": "поздний замер"})
        check("Ф-02: новые даты по выведенному прибору запрещены",
              s == 422 and "выведен" in d.get("message", ""), f"code={s}")

        # --- сводка, снимки, выгрузка (Ф-09, П-12) ------------------------------------
        s, d = cmd("save_filter", {"code": "F1", "filter": {"account": "LS1"}}, "C")
        check("Ф-09: отбор сохранён под кодом F1", s == 200)
        s, d = cmd("make_snapshot", {"code": "F1", "filter": {"account": "LS1"}}, "C")
        snap1 = d.get("snapshotId")
        check("Ф-09: снимок создан", s == 200 and snap1)
        s, d = cmd("submit_reading", {"account": "LS1", "meter": "M2N",
                                      "rdate": "2027-09-01", "value": 30,
                                      "basis": "новый замер"})
        s, d = cmd("accept_req", {"reqId": d["caseId"], "expected_version": 1}, "B")
        s, d = cmd("make_snapshot", {"code": "F1", "filter": {"account": "LS1"}}, "C")
        snap2 = d.get("snapshotId")
        check("П-12: два снимка различимы", snap1 != snap2)
        s, r1 = call("GET", f"/report?snapshot={snap1}", profile="S")
        s, r2 = call("GET", f"/report?snapshot={snap2}", profile="S")
        check("П-12: выгрузка старого снимка отражает старые строки",
              isinstance(r1, str) and r1 != r2 and "исправление вверх" in r1,
              str(r1)[:300])
        check("П-12: report.csv с BOM — Excel открывает кириллицу без искажений",
              isinstance(r1, str) and r1.startswith("\ufeff"),
              f"первые символы: {r1[:10]!r}")
        s, d = call("GET", "/report?snapshot=999", profile="B")
        check("Ф-20: выгрузка только контролёром (403)", s == 403, f"code={s}")

        # --- сводка Ф-09: снятые редакции не суммируются ------------------------------
        s, r = call("GET", "/state?entity=summary&account=LS1", profile="S")
        corrected = {c["caseId"]: c for c in r["items"]["corrected"]}
        check("Ф-09: разница = после − до (снятые редакции не суммируются)",
              all(c["diff"] == c["amountAfter"] - c["amountBefore"]
                  for c in corrected.values()), str(corrected)[:200])

        print()
        if FAILED:
            print("ПРОВАЛЕНО:", len(FAILED), "—", "; ".join(FAILED))
            return 1
        print("Все смоук-проверки пройдены")
        return 0
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=3)
        except subprocess.TimeoutExpired:
            srv.kill()
        if os.path.exists(db_path):
            os.remove(db_path)


if __name__ == "__main__":
    sys.exit(main())
