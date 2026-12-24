"""Учебное наполнение базы (раздел 2 ТЗ).

Малый набор — для ручной сверки: счета LS1–LS3 с приборами и показаниями,
на которых выполняются П-01, К2 и демонстрация.
Массовый набор — для испытаний: не менее 100 связанных событий по разным
делам. Генератор детерминированный: то же начальное число даёт те же данные.
Сведения реальных людей не используются.

Запуск: python tools/seed.py [--seed 13]
"""

import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "API"))

import actions  # noqa: E402
import db  # noqa: E402


def seed_small(conn, cid_prefix="seed-s"):
    """Малый набор для ручной сверки."""
    for code, addr in (("LS1", "ул. Учебная, д. 1, кв. 1"),
                       ("LS2", "ул. Учебная, д. 2"),
                       ("LS3", "ул. Полевая, д. 5")):
        conn.execute("INSERT INTO account(code, address) VALUES(?,?)",
                     (code, addr))
    for code, acc in (("M1", "LS1"), ("M2", "LS2"), ("M3", "LS3")):
        conn.execute("INSERT INTO meter(code, account_code, installed_on)"
                     " VALUES(?,?,?)", (code, acc, "2026-11-01"))
    plan = [
        ("M1", [("2026-12-01", 10), ("2027-01-01", 14), ("2027-02-01", 18)]),
        ("M2", [("2026-12-01", 12)]),
        ("M3", [("2026-12-01", 30), ("2027-01-01", 42), ("2027-02-01", 60)]),
    ]
    n = 0
    for meter, readings in plan:
        for rdate, value in readings:
            r = actions.insert_reading(conn, meter, rdate, value,
                                       "наполнение", "S", f"{cid_prefix}-{n}")
            actions.create_charge(conn, r, actions.current_rule(conn),
                                  None, "S", f"{cid_prefix}-{n}")
            n += 1


def seed_mass(conn, seed=13):
    """Массовый набор: 20 счетов, по 6 показаний и 5 квитанций на приборе,
    плюс 10 дел с полными цепочками событий. Событий получается > 100."""
    rng = random.Random(seed)
    months = [(2026, 12), (2027, 1), (2027, 2), (2027, 3), (2027, 4), (2027, 5)]
    meters = []
    for i in range(20):
        acc = f"LS{10 + i}"
        meter = f"MA{i + 1:02d}"
        meters.append((acc, meter))
        conn.execute("INSERT INTO account(code, address) VALUES(?,?)",
                     (acc, f"ул. Массовая, д. {i + 1}"))
        conn.execute("INSERT INTO meter(code, account_code, installed_on)"
                     " VALUES(?,?,?)", (meter, acc, "2026-11-01"))
        value = rng.randint(5, 30)
        for m, (y, mo) in enumerate(months):
            step = rng.randint(0, 12)
            if rng.random() < 0.25:
                step += rng.randint(5, 15)          # скачок расхода для C2
            value += step
            rdate = f"{y}-{mo:02d}-01"
            cid = f"seed-m-{i}-{m}"
            r = actions.insert_reading(conn, meter, rdate, value,
                                       "наполнение", "S", cid)
            actions.create_charge(conn, r, actions.current_rule(conn),
                                  None, "S", cid)
    # Дела с разными исходами: submitted / completed / decided / returned.
    for k in range(10):
        acc, meter = meters[k * 2]
        value = conn.execute(
            "SELECT value FROM reading WHERE meter_code=?"
            " ORDER BY rdate DESC LIMIT 1", (meter,)).fetchone()[0]
        value += rng.randint(1, 10)
        args = {"account": acc, "meter": meter, "rdate": "2027-06-01",
                "value": value, "basis": "массовое наполнение"}
        res = actions.act_submit_reading(conn, "A", args, f"seed-c{k}-1")
        req_id = res["caseId"]
        mode = k % 4
        if mode == 0:
            continue                                  # остаётся submitted
        actions.act_accept_req(conn, "B", {"reqId": req_id,
                                           "expected_version": res["version"]},
                               f"seed-c{k}-2")
        req = actions.get_req(conn, req_id)
        if mode == 2:                                 # решён C, без подтверждения
            actions.act_decide(conn, "C", {"reqId": req_id,
                                           "basisVersion": req["version"],
                                           "verdict": "confirmed",
                                           "comment": "массовое наполнение"},
                               f"seed-c{k}-3")
            continue
        if mode == 3:                                 # возвращён и завершён
            actions.act_decide(conn, "C", {"reqId": req_id,
                                           "basisVersion": req["version"],
                                           "verdict": "confirmed"},
                               f"seed-c{k}-3")
            req = actions.get_req(conn, req_id)
            actions.act_confirm_outcome(conn, "S", {"reqId": req_id,
                                                    "expected_version": req["version"]},
                                        f"seed-c{k}-4")
            continue
        # mode == 1: дело остаётся в состоянии accepted


def run(conn, seed=13):
    seed_small(conn)
    seed_mass(conn, seed)
    conn.commit()


def main():
    conn = db.connect()
    if db.version(conn) == 0:
        db.init_db()
        conn = db.connect()
    run(conn, 13)
    counts = {}
    for table in ("account", "meter", "reading", "charge", "req",
                  "decision", "event"):
        counts[table] = conn.execute(
            f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
    conn.close()
    print("Наполнение завершено (seed=13):")
    for k, v in counts.items():
        print(f"  {k}: {v}")
    if counts["event"] < 100:
        print("ВНИМАНИЕ: событий меньше 100")
    else:
        print(f"Событий {counts['event']} — требование >= 100 выполнено")


if __name__ == "__main__":
    main()
