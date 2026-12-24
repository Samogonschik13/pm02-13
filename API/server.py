"""HTTP-сервис комплекса (вариант 13). Только сервис читает и меняет БД;
клиенты A, B, C обращаются к нему по HTTP (Ф-18, Ф-19).

Порт 8150. Профиль передаётся в заголовке X-Profile: A, B, S (контролёр
начислений), C. Коды ответов: 200 — успех; 400 — ошибка формата;
403 — нет прав; 409 — конфликт команды или версии; 422 — штатный отказ
по предметному правилу; 500 — технический сбой.
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import actions
import db

PORT = int(os.environ.get("PM02_PORT", "8150"))

# Последний отказ для панели диагностики B (Ф-20): момент, действие, причина.
LAST_REFUSAL = None

REPORT_HEADER = ["Лицевой счёт", "Прибор", "Месяц",
                 "Объём до, м³", "Объём после, м³",
                 "Плата до, руб.", "Плата после, руб.",
                 "Разница, руб.", "Причина"]


def csv_cell(v):
    s = "" if v is None else str(v)
    if ";" in s or '"' in s or "\n" in s:
        return '"' + s.replace('"', '""') + '"'
    return s


def summary_to_csv(payload):
    """Выгрузка report.csv из сохранённого снимка: заголовки и единицы.
    Две секции: коррекции (до/после/разница/причина) и действующие начисления.
    Пустая выборка даёт только заголовки (Ф-09).
    Файл начинается с BOM: без него Excel по двойному щелчку открывает
    UTF-8 как ANSI, и кириллица превращается в «кракозябры»."""
    lines = ["Секция: коррекции"]
    lines.append(";".join(REPORT_HEADER))
    for r in payload.get("corrected", []):
        lines.append(";".join(csv_cell(x) for x in (
            r["account"], r["meter"], ", ".join(r["periods"]),
            r["volumeBefore"], r["volumeAfter"],
            r["amountBefore"], r["amountAfter"], r["diff"], r["reason"])))
    lines.append("Секция: действующие начисления")
    lines.append("Лицевой счёт;Прибор;Месяц;Объём, м³;Плата, руб.;Месяц закрыт")
    for r in payload.get("periods", []):
        lines.append(";".join(csv_cell(x) for x in (
            r["account"], r["meter"], r["period"],
            r["volume"], r["amount"], "да" if r["closed"] else "нет")))
    return "\ufeff" + "\n".join(lines) + "\n"


class Handler(BaseHTTPRequestHandler):
    server_version = "PM02-13/1.0"

    # ------------------------------------------------------------- вывод ---
    def _send(self, code, obj, content_type="application/json; charset=utf-8",
              headers=None):
        if isinstance(obj, bytes):
            body = obj
        elif isinstance(obj, str):
            body = obj.encode("utf-8")
        else:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Profile")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmtstr, *args):
        sys.stderr.write("[api] %s\n" % (fmtstr % args))

    # ------------------------------------------------------------ запрос ---
    def _profile(self):
        p = self.headers.get("X-Profile", "")
        if p not in ("A", "B", "S", "C"):
            actions.raise_for_send = None
            return None
        return p

    def _qs(self):
        return {k: v[0] for k, v in
                parse_qs(urlparse(self.path).query, keep_blank_values=True).items()}

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Profile")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # --------------------------------------------------------------- GET ---
    def do_GET(self):
        path = urlparse(self.path).path
        profile = self._profile()
        if profile is None:
            return self._send(400, actions.fmt(
                "Заголовок X-Profile: A, B, S или C").payload())
        try:
            if path == "/diag":
                return self.route_diag(profile)
            if path == "/state":
                return self.route_state(profile, self._qs())
            if path == "/case":
                return self.route_case(profile, self._qs())
            if path == "/preview_charge":
                return self.route_preview(profile, self._qs())
            if path == "/report":
                return self.route_report(profile, self._qs())
            return self._send(404, actions.fmt("Неизвестный маршрут").payload())
        except actions.ApiError as e:
            return self._send(e.http, e.payload())
        except Exception as e:                                   # noqa: BLE001
            # Технический сбой чтения: отвечаем 500 вместо обрыва соединения.
            return self._send(500, actions.internal(
                f"Технический сбой: {e}").payload())

    # -------------------------------------------------------------- POST ---
    def do_POST(self):
        if urlparse(self.path).path != "/command":
            return self._send(404, actions.fmt("Неизвестный маршрут").payload())
        profile = self._profile()
        if profile is None:
            return self._send(400, actions.fmt(
                "Заголовок X-Profile: A, B, S или C").payload())
        try:
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._send(400, actions.fmt(
                "Тело запроса должно быть корректным JSON").payload())
        if not isinstance(body, dict):
            return self._send(400, actions.fmt(
                "Тело запроса — объект {commandId, action, args}").payload())
        return self.handle_command(profile, body)

    def handle_command(self, profile, body):
        global LAST_REFUSAL
        command_id = body.get("commandId")
        action = body.get("action")
        args = body.get("args") or {}
        if not isinstance(command_id, str) or not command_id.strip():
            return self._send(400, actions.fmt(
                "Поле «commandId» обязательно: клиент выдаёт код один раз "
                "и переживает повторную отправку").payload())
        if not isinstance(action, str) or not action:
            return self._send(400, actions.fmt(
                "Поле «action» обязательно").payload())
        if not isinstance(args, dict):
            return self._send(400, actions.fmt(
                "Поле «args» должно быть объектом").payload())
        command_id = command_id.strip()
        payload_key = json.dumps({"action": action, "args": args},
                                 sort_keys=True, ensure_ascii=False)
        fn = actions.ACTIONS.get(action)
        if fn is None:
            return self._send(400, actions.fmt(
                f"Неизвестное действие «{action}»").payload())
        if profile not in actions.RIGHTS.get(action, []):
            return self._send(403, actions.rights(
                f"Профиль {profile} не может выполнять «{action}»; "
                f"разрешено: {', '.join(actions.RIGHTS[action])}").payload())

        conn = db.connect()
        try:
            # 1. Повтор: сначала код команды, затем версия (П-09).
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM command WHERE id=?",
                               (command_id,)).fetchone()
            if row is not None:
                if row["payload"] == payload_key:
                    conn.execute("ROLLBACK")
                    answer = json.loads(row["response"])
                    answer["repeated"] = True
                    return self._send(200, answer)
                conn.execute("ROLLBACK")
                return self._send(409, actions.conflict(
                    "Код команды уже использован с другим содержимым; "
                    "выдайте новый commandId",
                    storedAction=row["action"]).payload())
            # 2. Исполнение в транзакции.
            result = fn(conn, profile, args, command_id)
            result["commandId"] = command_id
            conn.execute(
                "INSERT INTO command(id, action, payload, response, ok,"
                " profile, created_at) VALUES(?,?,?,?,1,?,?)",
                (command_id, action, payload_key,
                 json.dumps(result, ensure_ascii=False, sort_keys=True),
                 profile, actions.now()))
            conn.commit()
            return self._send(200, result)
        except actions.ApiError as e:
            conn.rollback()
            # Причина отказа сохраняется отдельно (журнал импорта); запись
            # успеха не создаётся, код команды остаётся свободным (П-05).
            LAST_REFUSAL = {"commandId": command_id, "action": action,
                            "message": e.message, "kind": e.kind}
            try:
                run = e.extra.get("importRun")
                if run:
                    c2 = db.connect()
                    c2.execute("BEGIN IMMEDIATE")
                    c2.execute(
                        "INSERT INTO import_run(filename, profile, accepted,"
                        " skipped, rejected, reason, created_at)"
                        " VALUES(?,?,?,?,?,?,?)",
                        (args.get("filename", "?"), profile,
                         run.get("accepted", 0), run.get("skipped", 0),
                         run.get("rejected", 0), run.get("reason"),
                         actions.now()))
                    c2.commit()
                    c2.close()
            except Exception:
                pass
            return self._send(e.http, e.payload())
        except Exception as e:                                   # noqa: BLE001
            conn.rollback()
            LAST_REFUSAL = {"commandId": command_id, "action": action,
                            "message": f"Технический сбой: {e}", "kind": "internal"}
            return self._send(500, actions.internal(
                f"Технический сбой: {e}").payload())
        finally:
            conn.close()

    # ----------------------------------------------------------- GET-маршруты
    def route_diag(self, profile):
        conn = db.connect()
        last = conn.execute("SELECT id, action, created_at FROM command"
                            " ORDER BY created_at DESC, id LIMIT 1").fetchone()
        schema_version = db.version(conn)
        conn.close()
        data = {"ok": True, "service": "running",
                "schemaVersion": schema_version,
                "dbPath": db.DB_PATH,
                "lastCommand": dict(last) if last else None,
                "lastRefusal": LAST_REFUSAL}
        return self._send(200, data)

    def route_state(self, profile, qs):
        entity = qs.get("entity", "")
        conn = db.connect()
        try:
            if entity == "accounts":
                rows = [dict(r) for r in conn.execute(
                    "SELECT * FROM account ORDER BY code")]
            elif entity == "meters":
                rows = [dict(r) for r in conn.execute(
                    "SELECT * FROM meter WHERE (? IS NULL OR account_code=?)"
                    " ORDER BY code", (qs.get("account"), qs.get("account")))]
            elif entity == "readings":
                rows = [dict(r) for r in conn.execute(
                    "SELECT * FROM reading WHERE (? IS NULL OR meter_code=?)"
                    " ORDER BY meter_code, rdate",
                    (qs.get("meter"), qs.get("meter")))]
            elif entity == "charges":
                rows = [dict(r) for r in conn.execute(
                    "SELECT * FROM charge WHERE"
                    " (:acc IS NULL OR account_code=:acc)"
                    " AND (:met IS NULL OR meter_code=:met)"
                    " AND (:per IS NULL OR period=:per)"
                    " ORDER BY account_code, period, id",
                    {"acc": qs.get("account"), "met": qs.get("meter"),
                     "per": qs.get("period")})]
            elif entity == "cases":
                cond = ["1=1"]
                params = {}
                if qs.get("state"):
                    cond.append("state=:state")
                    params["state"] = qs["state"]
                if qs.get("kind"):
                    cond.append("kind=:kind")
                    params["kind"] = qs["kind"]
                if qs.get("account"):
                    cond.append("account_code=:account")
                    params["account"] = qs["account"]
                if profile == "A":                       # A меняет только свои записи
                    cond.append("created_by='A'")
                if qs.get("q"):
                    cond.append("(CAST(id AS TEXT)=:q OR meter_code=:q OR"
                                " account_code=:q)")
                    params["q"] = qs["q"].strip()
                sql = ("SELECT * FROM req WHERE " + " AND ".join(cond) +
                       " ORDER BY id")
                items = []
                for r in conn.execute(sql, params):
                    d = dict(r)
                    d["allowedActions"] = actions.allowed_actions(profile, r)
                    items.append(d)
                rows = items
            elif entity == "decisions":
                rows = []
                for r in conn.execute("SELECT * FROM decision ORDER BY id"):
                    d = dict(r)
                    if profile == "A":
                        d.pop("comment")                 # внутренние заметки C не для A
                    rows.append(d)
            elif entity == "events":
                if profile == "A":
                    raise actions.rights("Журнал событий доступен профилям B, S, C")
                cond, params = ["1=1"], {}
                if qs.get("objectType"):
                    cond.append("object_type=:t")
                    params["t"] = qs["objectType"]
                if qs.get("objectId"):
                    cond.append("object_id=:o")
                    params["o"] = int(qs["objectId"])
                sql = ("SELECT * FROM event WHERE " + " AND ".join(cond) +
                       " ORDER BY id")
                rows = [dict(r) for r in conn.execute(sql, params)]
            elif entity == "imports":
                rows = [dict(r) for r in conn.execute(
                    "SELECT * FROM import_run ORDER BY id DESC")]
            elif entity == "closings":
                rows = [dict(r) for r in conn.execute(
                    "SELECT * FROM closing WHERE (:a IS NULL OR account_code=:a)"
                    " ORDER BY month", {"a": qs.get("account")})]
            elif entity == "snapshots":
                rows = [dict(r) for r in conn.execute(
                    "SELECT id, filter_code, filter_json, author, created_at"
                    " FROM snapshot ORDER BY id DESC")]
            elif entity == "filters":
                rows = [dict(r) for r in conn.execute(
                    "SELECT * FROM saved_filter ORDER BY code")]
            elif entity == "signals":
                rows = build_signals(conn, qs)
            elif entity == "periods":
                rows = build_periods(conn, qs)
            elif entity == "summary":
                if db.version(conn) < 2:
                    raise actions.biz("Сводка и выгрузка доступны в версии V2")
                rows = actions.build_summary(conn, {"account": qs.get("account")})
            elif entity == "reconciliation":
                if db.version(conn) < 2:
                    raise actions.biz("Акт сверки доступен в версии V2")
                rows = build_reconciliation(conn, qs.get("account"))
            else:
                raise actions.fmt("Параметр entity: accounts, meters, readings,"
                                  " charges, cases, decisions, events, imports,"
                                  " closings, snapshots, filters, signals,"
                                  " periods, summary, reconciliation")
            return self._send(200, {"ok": True, "entity": entity,
                                    "items": rows, "total": len(rows)})
        finally:
            conn.close()

    def route_case(self, profile, qs):
        try:
            req_id = int(qs.get("id", ""))
        except ValueError:
            raise actions.fmt("Параметр id — номер дела")
        conn = db.connect()
        try:
            req = conn.execute("SELECT * FROM req WHERE id=?",
                               (req_id,)).fetchone()
            if req is None:
                raise actions.biz(f"Дело №{req_id} не найдено")
            if profile == "A" and req["created_by"] != "A":
                raise actions.rights("Доступны только собственные дела")
            editions = [dict(r) for r in conn.execute(
                "SELECT * FROM req_edition WHERE req_id=? ORDER BY version",
                (req_id,))]
            v = db.version(conn)
            if v >= 2:
                charges = [dict(r) for r in conn.execute(
                    "SELECT * FROM charge WHERE req_id=? OR superseded_by_req=?"
                    " ORDER BY id", (req_id, req_id))]
            else:
                charges = [dict(r) for r in conn.execute(
                    "SELECT * FROM charge WHERE req_id=? ORDER BY id", (req_id,))]
            reading_ids = {req["reading_id"], req["ref_reading_id"]} - {None}
            charge_ids = {c["id"] for c in charges} | {
                c["corrected_charge_id"] for c in charges
                if c.get("corrected_charge_id")}
            ev = [dict(r) for r in conn.execute(
                "SELECT * FROM event WHERE object_type='req' AND object_id=?"
                " ORDER BY id", (req_id,))]
            for rid in reading_ids:
                ev += [dict(r) for r in conn.execute(
                    "SELECT * FROM event WHERE object_type='reading'"
                    " AND object_id=?", (rid,))]
            for chid in charge_ids:
                ev += [dict(r) for r in conn.execute(
                    "SELECT * FROM event WHERE object_type='charge'"
                    " AND object_id=?", (chid,))]
            ev.sort(key=lambda x: x["id"])
            decisions = []
            for r in conn.execute("SELECT * FROM decision WHERE req_id=?"
                                  " ORDER BY id", (req_id,)):
                d = dict(r)
                if profile == "A":
                    d.pop("comment")
                decisions.append(d)
            corrections = [dict(r) for r in conn.execute(
                "SELECT * FROM correction WHERE req_id=?", (req_id,))] \
                if db.version(conn) >= 2 else []
            data = {"ok": True, "req": dict(req), "editions": editions,
                    "events": ev, "charges": charges, "decisions": decisions,
                    "corrections": corrections,
                    "allowedActions": actions.allowed_actions(profile, req)}
            return self._send(200, data)
        finally:
            conn.close()

    def route_preview(self, profile, qs):
        meter = qs.get("meter")
        value = int(qs.get("value", ""))
        rdate = qs.get("rdate", "")
        if not actions.DATE_RE.match(rdate):
            raise actions.fmt("Параметр rdate — дата ГГГГ-ММ-ДД")
        conn = db.connect()
        try:
            meter_row = conn.execute("SELECT * FROM meter WHERE code=?",
                                     (meter,)).fetchone()
            prev = conn.execute(
                "SELECT * FROM reading WHERE meter_code=? ORDER BY rdate DESC"
                " LIMIT 1", (meter,)).fetchone()
            prev_data = None
            rule = actions.current_rule(conn)
            res = None
            if prev is not None:
                res = actions.rules.calc(prev["value"], value, rule)
                prev_data = {"id": prev["id"], "rdate": prev["rdate"],
                             "value": prev["value"]}
            return self._send(200, {"ok": True, "meter": dict(meter_row) if meter_row else None,
                                    "ruleVersion": rule, "prev": prev_data,
                                    "result": res,
                                    "note": "Расчёт без изменения базы (Ф-03)"})
        finally:
            conn.close()

    def route_report(self, profile, qs):
        if profile != "S":
            raise actions.rights("Выгрузку сводки выполняет контролёр начислений")
        try:
            snap_id = int(qs.get("snapshot", ""))
        except ValueError:
            raise actions.fmt("Параметр snapshot — номер снимка")
        conn = db.connect()
        try:
            row = conn.execute("SELECT * FROM snapshot WHERE id=?",
                               (snap_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            raise actions.biz(f"Снимок №{snap_id} не найден")
        payload = json.loads(row["payload"])
        csv_text = summary_to_csv(payload)
        return self._send(200, csv_text, "text/csv; charset=utf-8",
                          {"Content-Disposition":
                           'attachment; filename="report.csv"'})


def build_signals(conn, qs):
    """C2: скачки расхода строго выше порога, только на том же приборе (Ф-15)."""
    try:
        threshold = int(qs.get("threshold", "5"))
    except ValueError:
        raise actions.fmt("Параметр threshold — целое число кубометров")
    v = db.version(conn)
    if v >= 2:
        rows = conn.execute(
            "SELECT * FROM charge WHERE status='active' AND kind='period'"
            " ORDER BY meter_code, period").fetchall()
    else:
        rows = conn.execute("SELECT * FROM charge ORDER BY meter_code, period").fetchall()
    signals, prev = [], {}
    for r in rows:
        p = prev.get(r["meter_code"])
        prev[r["meter_code"]] = r
        if p is None:
            continue
        jump = r["volume"] - p["volume"]
        if jump > threshold:
            signals.append({
                "account": r["account_code"], "meter": r["meter_code"],
                "period": r["period"], "prevPeriod": p["period"],
                "prevVolume": p["volume"], "volume": r["volume"],
                "jump": jump, "threshold": threshold,
                "chargeId": r["id"], "closed": bool(r["closed"]),
            })
    return signals


def build_periods(conn, qs):
    """C1: интервалы счёта по прибору, открытые и закрытые отдельно."""
    account = qs.get("account")
    meter = qs.get("meter")
    if not account:
        raise actions.fmt("Параметр account обязателен")
    v = db.version(conn)
    cond = "account_code=?"
    params = [account]
    if meter:
        cond += " AND meter_code=?"
        params.append(meter)
    if v >= 2:
        cond += " AND status='active' AND kind='period'"
    rows = conn.execute(
        f"SELECT * FROM charge WHERE {cond} ORDER BY meter_code, period",
        params).fetchall()
    out = []
    for r in rows:
        out.append({
            "chargeId": r["id"], "account": r["account_code"],
            "meter": r["meter_code"], "period": r["period"],
            "prevValue": r["prev_value"], "currValue": r["curr_value"],
            "volume": r["volume"], "amount": r["amount"],
            "closed": bool(r["closed"]),
            "openClosed": "закрытый" if r["closed"] else "открытый",
        })
    return out


def build_reconciliation(conn, account):
    """C4: сверка исходного и нового расчётов с учётом выданных разниц (Ф-09)."""
    q = ("SELECT * FROM req WHERE kind='correction' AND"
         " state IN ('accepted','decided','completed')")
    params = []
    if account:
        q += " AND account_code=?"
        params.append(account)
    q += " ORDER BY id"
    rows = []
    for req in conn.execute(q, params):
        superseded = conn.execute(
            "SELECT * FROM charge WHERE superseded_by_req=?", (req["id"],)).fetchall()
        new_charges = conn.execute(
            "SELECT * FROM charge WHERE req_id=? AND status='active'",
            (req["id"],)).fetchall()
        diff_lines = conn.execute(
            "SELECT * FROM charge WHERE req_id=? AND kind='correction'",
            (req["id"],)).fetchall()
        before = sum(c["amount"] for c in superseded)
        after = sum(c["amount"] for c in new_charges if c["kind"] == "period")
        diffs = sum(c["amount"] for c in diff_lines)
        rows.append({
            "caseId": req["id"], "account": req["account_code"],
            "reason": req["reason"],
            "before": before, "after": after, "diffIssued": diffs,
            "balance": after + diffs - before,
            "charges": [dict(c) for c in
                        superseded + new_charges + diff_lines],
        })
    return rows


def main():
    if not os.path.exists(db.DB_PATH):
        db.init_db()
        print("Создана пустая база:", db.DB_PATH)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Сервис ПМ.02 (вариант 13): http://127.0.0.1:{PORT}  БД: {db.DB_PATH}")
    print("Профили: A — абонент, B — расчётчик, S — контролёр, C — инспектор")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("Остановлено")


if __name__ == "__main__":
    main()
