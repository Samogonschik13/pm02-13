"""Бизнес-действия HTTP-сервиса (вариант 13, ПМ.02).

Границы: форма → прикладная операция (действия ниже, проверка прав и
состояния) → расчёт (API/rules.py, без БД и окон). Каждая команда
выполняется в одной транзакции BEGIN IMMEDIATE: проверка commandId →
проверка версии → запись → событие → квитанция команды. При исключении
транзакция откатывается: данные и журнал успеха не сохраняются (П-05),
причина отказа сохраняется отдельно.

Классы отказов: format (400) — ошибка формата; business (422) — штатное
отрицательное решение по предметному правилу; rights (403) — нет прав;
conflict (409) — конфликт команды или версии; internal (500) — сбой.
"""

import json
import re
from datetime import date, datetime, timedelta, timezone

import db
import rules

TZ = timezone(timedelta(hours=7))          # учебное время, UTC+07:00


def now():
    """Момент события с часовым поясом (Ф-19)."""
    return datetime.now(TZ).isoformat(timespec="seconds")


# ---------------------------------------------------------------- ошибки ---
class ApiError(Exception):
    def __init__(self, kind, message, http, **extra):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.http = http
        self.extra = extra

    def payload(self):
        d = {"ok": False, "kind": self.kind, "message": self.message}
        d.update(self.extra)
        return d


def fmt(msg, **kw):
    return ApiError("format", msg, 400, **kw)


def biz(msg, **kw):
    return ApiError("business", msg, 422, **kw)


def rights(msg, **kw):
    return ApiError("rights", msg, 403, **kw)


def conflict(msg, **kw):
    return ApiError("conflict", msg, 409, **kw)


def internal(msg, **kw):
    return ApiError("internal", msg, 500, **kw)


def hook(args, n, done_flag):
    """Учебный сбой П-05: исключение после первой записи операции Ф-06/импорта."""
    if args.get("_fail_after") == n and not done_flag:
        raise internal("Учебный сбой: исключение после первой записи (П-05)")


# ------------------------------------------------------------ аргументы ---
def _int(args, key):
    v = args.get(key)
    if isinstance(v, bool) or not isinstance(v, int):
        raise fmt(f"Поле «{key}» должно быть целым числом")
    return v


def _str(args, key):
    v = args.get(key)
    if not isinstance(v, str) or not v.strip():
        raise fmt(f"Поле «{key}» обязательно для заполнения")
    return v.strip()


DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _date(args, key):
    v = _str(args, key)
    if not DATE_RE.match(v):
        raise fmt(f"Поле «{key}» — дата в формате ГГГГ-ММ-ДД (полная дата)")
    try:
        date.fromisoformat(v)
    except ValueError:
        raise fmt(f"Поле «{key}» — несуществующая дата")
    return v


def _month(args, key):
    v = _str(args, key)
    if not re.match(r"^\d{4}-\d{2}$", v):
        raise fmt(f"Поле «{key}» — месяц в формате ГГГГ-ММ")
    return v


# ------------------------------------------------------------- helper'ы ---
def log_event(conn, profile, object_type, object_id, old, new, cid):
    conn.execute(
        "INSERT INTO event(ts, profile, object_type, object_id, old_state,"
        " new_state, command_id) VALUES(?,?,?,?,?,?,?)",
        (now(), profile, object_type, object_id, old, new, cid),
    )


def current_rule(conn):
    """Версия правила для новых операций: 1 в V1, 2 после миграции (Ф-05)."""
    return 2 if db.version(conn) >= 2 else 1


def get_req(conn, req_id):
    if isinstance(req_id, bool) or not isinstance(req_id, int):
        raise fmt("Поле «reqId» должно быть целым числом")
    r = conn.execute("SELECT * FROM req WHERE id=?", (req_id,)).fetchone()
    if r is None:
        raise biz(f"Дело №{req_id} не найдено")
    return r


def expect_version(req, args):
    ev = args.get("expected_version")
    if isinstance(ev, bool) or not isinstance(ev, int):
        raise fmt("Поле «expected_version» должно быть целым числом")
    if ev != req["version"]:
        raise conflict(
            f"Версия устарела: у дела №{req['id']} действует редакция "
            f"{req['version']}, а не {ev}",
            current={"caseId": req["id"], "version": req["version"],
                     "state": req["state"], "value": req["value"],
                     "rdate": req["rdate"], "reason": req["reason"]},
        )


def set_req_state(conn, req, new_state, profile, cid, return_reason=None):
    conn.execute(
        "UPDATE req SET state=?, version=version+1, "
        "return_reason=COALESCE(?, return_reason) WHERE id=?",
        (new_state, return_reason, req["id"]),
    )
    log_event(conn, profile, "req", req["id"], req["state"], new_state, cid)
    return conn.execute("SELECT * FROM req WHERE id=?", (req["id"],)).fetchone()


def add_edition(conn, req_id, version, profile, rdate=None, value=None,
                reason=None, basis=None):
    conn.execute(
        "INSERT INTO req_edition(req_id, version, rdate, value, reason, basis,"
        " changed_by, changed_at) VALUES(?,?,?,?,?,?,?,?)",
        (req_id, version, rdate, value, reason, basis, profile, now()),
    )


def validate_new_reading(conn, meter_code, rdate, value):
    """Проверки нового показания по Ф-01: порядок дат, уникальность ключа,
    неотрицательность и неубывание, запрет дат по выведенному прибору (Ф-02)."""
    meter = conn.execute("SELECT * FROM meter WHERE code=?", (meter_code,)).fetchone()
    if meter is None:
        raise biz(f"Прибор {meter_code} отсутствует в справочнике")
    if meter["removed_on"] and rdate > meter["removed_on"]:
        raise biz(f"Прибор {meter_code} выведен {meter['removed_on']}; "
                  "новые даты по нему не принимаются")
    if rdate < meter["installed_on"]:
        raise biz(f"Дата {rdate} раньше установки прибора {meter_code} "
                  f"({meter['installed_on']})")
    exact = conn.execute(
        "SELECT * FROM reading WHERE meter_code=? AND rdate=?",
        (meter_code, rdate)).fetchone()
    if exact is not None:
        raise biz(f"Ключ ({meter_code}, {rdate}) уже существует; "
                  f"идентификатор существующей записи: {exact['id']}")
    last = conn.execute(
        "SELECT * FROM reading WHERE meter_code=? ORDER BY rdate DESC LIMIT 1",
        (meter_code,)).fetchone()
    if last is not None:
        if rdate < last["rdate"]:
            raise biz(f"Показания добавляются в порядке дат: последняя дата "
                      f"{last['rdate']}, а не {rdate}")
        if value < last["value"]:
            raise biz(f"Показание меньше предыдущего "
                      f"({last['value']} → {value}); прибор {meter_code} "
                      "уже установлен")
    return last


def insert_reading(conn, meter_code, rdate, value, source, profile, cid):
    cur = conn.execute(
        "INSERT INTO reading(meter_code, rdate, value, source, created_at)"
        " VALUES(?,?,?,?,?)", (meter_code, rdate, value, source, now()))
    rid = cur.lastrowid
    log_event(conn, profile, "reading", rid, None,
              f"добавлено {rdate}: {value} м³ ({source})", cid)
    return conn.execute("SELECT * FROM reading WHERE id=?", (rid,)).fetchone()


def create_charge(conn, curr_row, rule, req_id, profile, cid):
    """Квитанция периода: предыдущее и текущее показания одного прибора.
    Первое показание прибора задаёт базу без начисления (Ф-01).
    Разность показаний разных приборов не начисляется (Ф-02)."""
    prev = conn.execute(
        "SELECT * FROM reading WHERE meter_code=? AND rdate < ?"
        " ORDER BY rdate DESC LIMIT 1",
        (curr_row["meter_code"], curr_row["rdate"])).fetchone()
    if prev is None:
        return None
    res = rules.calc(prev["value"], curr_row["value"], rule)
    if not res["ok"]:
        raise biz(res["reason"])
    period = curr_row["rdate"][:7]
    account = conn.execute("SELECT account_code FROM meter WHERE code=?",
                           (curr_row["meter_code"],)).fetchone()[0]
    v = db.version(conn)
    if v >= 2:
        cur = conn.execute(
            "INSERT INTO charge(account_code, meter_code, period,"
            " prev_reading_id, curr_reading_id, prev_value, curr_value,"
            " volume, base_amount, over_amount, amount, closed, req_id,"
            " created_at, rule_version, status, kind)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (account, curr_row["meter_code"], period, prev["id"],
             curr_row["id"], prev["value"], curr_row["value"], res["volume"],
             res["base_amount"], res["over_amount"], res["amount"],
             0, req_id, now(), res["rule_version"], "active", "period"))
    else:
        cur = conn.execute(
            "INSERT INTO charge(account_code, meter_code, period,"
            " prev_reading_id, curr_reading_id, prev_value, curr_value,"
            " volume, base_amount, over_amount, amount, closed, req_id,"
            " created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (account, curr_row["meter_code"], period, prev["id"],
             curr_row["id"], prev["value"], curr_row["value"], res["volume"],
             res["base_amount"], res["over_amount"], res["amount"],
             0, req_id, now()))
    charge_id = cur.lastrowid
    log_event(conn, profile, "charge", charge_id, None,
              f"квитанция {period}: {res['volume']} м³, {res['amount']} руб. "
              f"(норма {res['base_volume']}, сверх {res['over_volume']})", cid)
    return {"id": charge_id, **res, "period": period,
            "prevReadingId": prev["id"], "currReadingId": curr_row["id"]}


def first_open_period(conn, account_code):
    """Первый открытый месяц счёта для строки разницы (Ф-07)."""
    row = conn.execute(
        "SELECT period FROM charge WHERE account_code=? AND closed=0"
        " AND status='active' AND kind='period' ORDER BY period LIMIT 1",
        (account_code,)).fetchone()
    return row["period"] if row else None


def allowed_actions(profile, req):
    """Какие действия доступны профилю на конкретном состоянии дела."""
    s = req["state"]
    if s == "submitted" and profile in ("B", "S"):
        return ["return_req", "reject_req", "accept_req"]
    if s == "returned" and profile == "A" and req["created_by"] == "A":
        return ["revise"]
    if s == "accepted" and profile == "C":
        return ["decide"]
    if s == "decided" and profile in ("B", "S"):
        return ["confirm_outcome"]
    return []


# ------------------------------------------------------------ разбор CSV ---
CSV_HEADER = ["meter", "date", "reading"]


def parse_csv(text):
    """Разбор файла «Показания прибора» (Ф-08). Уровень 1 — без БД:
    заголовок, формат строк, порядок дат и неубывание внутри файла.
    Номер строки указывается с учётом заголовка (заголовок — строка 1)."""
    errors, rows = [], []
    lines = text.replace("\ufeff", "").splitlines()
    if not lines:
        return rows, [{"row": 1, "field": "файл", "reason": "Файл пуст"}]
    header = [h.strip() for h in lines[0].split(";")]
    if header != CSV_HEADER:
        return rows, [{"row": 1, "field": "заголовок",
                       "reason": "Заголовок должен быть: " + ";".join(CSV_HEADER)}]
    seen = {}
    for i, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split(";")]
        if len(parts) != 3:
            errors.append({"row": i, "field": "строка",
                           "reason": "Ожидается 3 поля: meter;date;reading"})
            continue
        meter, ds, vs = parts
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", meter):
            errors.append({"row": i, "field": "meter",
                           "reason": "Код прибора: буквы, цифры, дефис"})
        if not DATE_RE.match(ds):
            errors.append({"row": i, "field": "date",
                           "reason": "Дата в формате ГГГГ-ММ-ДД"})
        elif _bad_date(ds):
            errors.append({"row": i, "field": "date",
                           "reason": "Несуществующая дата"})
        if not re.fullmatch(r"\d+", vs):
            errors.append({"row": i, "field": "reading",
                           "reason": "Накопленный объём — целое неотрицательное число (м³)"})
            value = None
        else:
            value = int(vs)
        if value is not None and DATE_RE.match(ds) and not _bad_date(ds):
            st = seen.get(meter)
            if st:
                if ds <= st["date"]:
                    errors.append({"row": i, "field": "date",
                                   "reason": "Строки файла идут по времени"})
                elif value < st["value"]:
                    errors.append({"row": i, "field": "reading",
                                   "reason": f"Показание меньше предыдущего "
                                             f"({st['value']} → {value})"})
            seen[meter] = {"date": ds, "value": value}
        rows.append({"row": i, "meter": meter, "date": ds, "value": value})
    return rows, errors


def _bad_date(ds):
    try:
        date.fromisoformat(ds)
        return False
    except ValueError:
        return True


# ------------------------------------------------------------- действия ---
def act_submit_reading(conn, profile, args, cid):
    """A: подать замер (Ф-12). Создаёт дело, показание появится при проведении B."""
    account = _str(args, "account")
    meter_code = _str(args, "meter")
    rdate = _date(args, "rdate")
    value = _int(args, "value")
    basis = _str(args, "basis")
    meter = conn.execute("SELECT * FROM meter WHERE code=?",
                         (meter_code,)).fetchone()
    if meter is None or meter["account_code"] != account:
        raise biz(f"Прибор {meter_code} не относится к счёту {account}")
    if value < 0:
        raise biz("Показание неотрицательно")
    validate_new_reading(conn, meter_code, rdate, value)
    cur = conn.execute(
        "INSERT INTO req(account_code, meter_code, kind, rdate, value, basis,"
        " state, version, created_by, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (account, meter_code, "reading", rdate, value, basis,
         "submitted", 1, profile, now()))
    req_id = cur.lastrowid
    add_edition(conn, req_id, 1, profile, rdate, value, None, basis)
    log_event(conn, profile, "req", req_id, None, "submitted", cid)
    return {"ok": True, "caseId": req_id, "version": 1, "state": "submitted"}


def act_request_correction(conn, profile, args, cid):
    """A: заявка на исправление внутреннего показания с причиной (Ф-06, V2)."""
    if db.version(conn) < 2:
        raise biz("Исправление показания доступно в версии V2 (выполните миграцию)")
    reading_id = _int(args, "readingId")
    new_value = _int(args, "newValue")
    reason = _str(args, "reason")
    account = _str(args, "account")
    meter_code = _str(args, "meter")
    reading = conn.execute("SELECT * FROM reading WHERE id=?",
                           (reading_id,)).fetchone()
    if reading is None:
        raise biz(f"Показание с идентификатором {reading_id} не найдено")
    # Ф-25: исправление привязывается к идентификатору показания; подмена
    # прибора с тем же числом отклоняется по идентификатору.
    if reading["meter_code"] != meter_code or account != _meter_account(conn, meter_code):
        raise biz(f"Показание {reading_id} принадлежит прибору "
                  f"{reading['meter_code']}, а не {meter_code}; "
                  "привязка по идентификатору отклонена")
    if new_value == reading["value"]:
        raise biz("Новое значение совпадает с текущим; исправление не требуется")
    if new_value < 0:
        raise biz("Показание неотрицательно")
    cur = conn.execute(
        "INSERT INTO req(account_code, meter_code, kind, rdate, value, reason,"
        " ref_reading_id, state, version, created_by, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (account, meter_code, "correction", reading["rdate"], new_value, reason,
         reading_id, "submitted", 1, profile, now()))
    req_id = cur.lastrowid
    add_edition(conn, req_id, 1, profile, reading["rdate"], new_value, reason, None)
    log_event(conn, profile, "req", req_id, None,
              f"submitted (исправление показания {reading_id})", cid)
    return {"ok": True, "caseId": req_id, "version": 1, "state": "submitted",
            "refReadingId": reading_id, "oldValue": reading["value"]}


def _meter_account(conn, meter_code):
    row = conn.execute("SELECT account_code FROM meter WHERE code=?",
                       (meter_code,)).fetchone()
    return row["account_code"] if row else None


def act_revise(conn, profile, args, cid):
    """A: новая редакция дела после возврата на правку (Ф-13, П-07)."""
    req = get_req(conn, args.get("reqId"))
    if req["created_by"] != profile:
        raise rights("Дело создано другим профилем")
    if req["state"] != "returned":
        raise biz(f"Дело №{req['id']} не возвращено на правку "
                  f"(состояние: {req['state']})")
    expect_version(req, args)
    rdate = _date(args, "rdate") if req["kind"] == "reading" else req["rdate"]
    value = _int(args, "value")
    basis = _str(args, "basis") if req["kind"] == "reading" else req["basis"]
    reason = _str(args, "reason") if req["kind"] == "correction" else req["reason"]
    validate_new_reading(conn, req["meter_code"], rdate, value)
    new_version = req["version"] + 1
    conn.execute(
        "UPDATE req SET rdate=?, value=?, basis=?, reason=?, version=?,"
        " state='submitted' WHERE id=?",
        (rdate, value, basis, reason, new_version, req["id"]))
    add_edition(conn, req["id"], new_version, profile, rdate, value, reason, basis)
    log_event(conn, profile, "req", req["id"], "returned", "submitted", cid)
    return {"ok": True, "caseId": req["id"], "version": new_version,
            "state": "submitted"}


def act_return_req(conn, profile, args, cid):
    """B: вернуть дело на правку с причиной (П-07)."""
    req = get_req(conn, args.get("reqId"))
    if req["state"] != "submitted":
        raise biz(f"Возврат возможен только для поданного дела "
                  f"(состояние: {req['state']})")
    expect_version(req, args)
    reason = _str(args, "reason")
    req2 = set_req_state(conn, req, "returned", profile, cid, return_reason=reason)
    return {"ok": True, "caseId": req["id"], "version": req2["version"],
            "state": "returned", "returnReason": reason}


def act_reject_req(conn, profile, args, cid):
    """B: отказаться от дела с объяснением (Ф-19)."""
    req = get_req(conn, args.get("reqId"))
    if req["state"] != "submitted":
        raise biz(f"Отказ возможен только для поданного дела "
                  f"(состояние: {req['state']})")
    expect_version(req, args)
    reason = _str(args, "reason")
    req2 = set_req_state(conn, req, "rejected", profile, cid, return_reason=reason)
    return {"ok": True, "caseId": req["id"], "version": req2["version"],
            "state": "rejected", "rejectReason": reason}


def act_accept_req(conn, profile, args, cid):
    """B: проверка и проведение (Ф-03, B3). Режем: сначала повторная проверка
    состояния, затем запись. Исправления (Ф-06/Ф-07) подтверждает контролёр."""
    req = get_req(conn, args.get("reqId"))
    if req["state"] != "submitted":
        raise biz(f"Проведение возможно только для поданного дела "
                  f"(состояние: {req['state']})")
    expect_version(req, args)
    if req["kind"] == "correction":
        if profile != "S":
            raise rights("Операцию исправления подтверждает контролёр "
                         "начислений (Ф-06)")
        result = run_correction(conn, req, profile, cid, args)
        req2 = set_req_state(conn, req, "accepted", profile, cid)
        return {"ok": True, "caseId": req["id"], "version": req2["version"],
                "state": "accepted", **result}
    validate_new_reading(conn, req["meter_code"], req["rdate"], req["value"])
    reading = insert_reading(conn, req["meter_code"], req["rdate"],
                             req["value"], "заявка A", profile, cid)
    charge = create_charge(conn, reading, current_rule(conn), req["id"],
                           profile, cid)
    req2 = set_req_state(conn, req, "accepted", profile, cid)
    conn.execute("UPDATE req SET reading_id=? WHERE id=?",
                 (reading["id"], req["id"]))
    return {"ok": True, "caseId": req["id"], "version": req2["version"],
            "state": "accepted", "readingId": reading["id"],
            "charge": charge}


def run_correction(conn, req, profile, cid, args):
    """Ф-06: пересчёт соседних интервалов по тарифу каждого из них;
    Ф-07: разница по закрытому месяцу в первом открытом месяце.
    Если порядок нарушен хотя бы с одной стороны — не меняется ни один
    интервал. Старые суммы остаются в истории (квитанции superseded)."""
    reading = conn.execute("SELECT * FROM reading WHERE id=?",
                           (req["ref_reading_id"],)).fetchone()
    if reading is None:
        raise biz(f"Показание {req['ref_reading_id']} не найдено")
    new_value = req["value"]
    old_value = reading["value"]
    meter = reading["meter_code"]
    prev_r = conn.execute(
        "SELECT * FROM reading WHERE meter_code=? AND rdate < ?"
        " ORDER BY rdate DESC LIMIT 1", (meter, reading["rdate"])).fetchone()
    next_r = conn.execute(
        "SELECT * FROM reading WHERE meter_code=? AND rdate > ?"
        " ORDER BY rdate ASC LIMIT 1", (meter, reading["rdate"])).fetchone()
    if prev_r is not None and new_value < prev_r["value"]:
        raise biz(f"Исправление нарушает порядок слева "
                  f"({new_value} < {prev_r['value']}); интервалы не изменены")
    if next_r is not None and new_value > next_r["value"]:
        raise biz(f"Исправление нарушает порядок справа "
                  f"({new_value} > {next_r['value']}); интервалы не изменены")
    affected = conn.execute(
        "SELECT * FROM charge WHERE meter_code=? AND kind='period'"
        " AND status='active' AND (prev_reading_id=? OR curr_reading_id=?)"
        " ORDER BY period", (meter, reading["id"], reading["id"])).fetchall()
    if not affected:
        raise biz("Показание не входит ни в одно действующее начисление")
    recalculated, diff_lines = [], []
    replaced_any = False
    for ch in affected:
        if ch["curr_reading_id"] == reading["id"]:
            p, c = ch["prev_value"], new_value
        else:
            p, c = new_value, ch["curr_value"]
        rule = ch["rule_version"] or 1
        if ch["closed"]:
            # Закрытое начисление не перезаписывается: строка разницы (Ф-07)
            issued = conn.execute(
                "SELECT COALESCE(SUM(amount),0) AS s FROM charge"
                " WHERE kind='correction' AND corrected_charge_id=?"
                " AND status='active'", (ch["id"],)).fetchone()["s"]
            res, diff = rules.correction_diff(ch["amount"], p, c, rule, issued)
            if diff != 0:
                op = first_open_period(conn, ch["account_code"])
                if op is None:
                    raise biz("Нет открытого периода для начисления разницы")
                cur = conn.execute(
                    "INSERT INTO charge(account_code, meter_code, period,"
                    " prev_reading_id, curr_reading_id, prev_value, curr_value,"
                    " volume, base_amount, over_amount, amount, closed,"
                    " req_id, created_at, rule_version, status, kind,"
                    " corrected_charge_id)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (ch["account_code"], ch["meter_code"], op,
                     ch["prev_reading_id"], ch["curr_reading_id"],
                     ch["prev_value"], ch["curr_value"], 0, 0, 0, diff,
                     0, req["id"], now(), rule, "active", "correction",
                     ch["id"]))
                log_event(conn, profile, "charge", cur.lastrowid, None,
                          f"разница {diff:+d} руб. по закрытой квитанции "
                          f"№{ch['id']} в открытом периоде {op}", cid)
                diff_lines.append({"chargeId": cur.lastrowid,
                                   "correctedChargeId": ch["id"],
                                   "period": op, "diff": diff})
        else:
            hook(args, 1, replaced_any)          # П-05: сбой после первой записи
            conn.execute(
                "UPDATE charge SET status='superseded', superseded_by_req=?"
                " WHERE id=?", (req["id"], ch["id"]))
            res = rules.calc(p, c, rule)
            if not res["ok"]:
                raise biz(res["reason"])
            cur = conn.execute(
                "INSERT INTO charge(account_code, meter_code, period,"
                " prev_reading_id, curr_reading_id, prev_value, curr_value,"
                " volume, base_amount, over_amount, amount, closed, req_id,"
                " created_at, rule_version, status, kind)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ch["account_code"], ch["meter_code"], ch["period"],
                 ch["prev_reading_id"], ch["curr_reading_id"],
                 p, c, res["volume"], res["base_amount"], res["over_amount"],
                 res["amount"], 0, req["id"], now(), res["rule_version"],
                 "active", "period"))
            log_event(conn, profile, "charge", cur.lastrowid, None,
                      f"новая редакция квитанции {ch['period']}: "
                      f"{res['volume']} м³, {res['amount']} руб. "
                      f"(была {ch['amount']} руб.)", cid)
            recalculated.append({"oldChargeId": ch["id"],
                                 "newChargeId": cur.lastrowid,
                                 "period": ch["period"],
                                 "oldAmount": ch["amount"],
                                 "newAmount": res["amount"]})
            replaced_any = True
    conn.execute("UPDATE reading SET value=? WHERE id=?", (new_value, reading["id"]))
    log_event(conn, profile, "reading", reading["id"], old_value, new_value, cid)
    conn.execute(
        "INSERT INTO correction(req_id, reading_id, old_value, new_value,"
        " reason, author, created_at) VALUES(?,?,?,?,?,?,?)",
        (req["id"], reading["id"], old_value, new_value, req["reason"],
         profile, now()))
    return {"recalculated": recalculated, "diffLines": diff_lines,
            "readingId": reading["id"], "oldValue": old_value,
            "newValue": new_value}


def act_decide(conn, profile, args, cid):
    """C: решение по конкретной редакции дела (Ф-15, Ф-19). Сначала проверяется
    версия основания, затем состояние (П-10: второе окно должно увидеть,
    какие данные устарели, и не затереть принятую запись)."""
    req = get_req(conn, args.get("reqId"))
    basis_version = args.get("basisVersion")
    if isinstance(basis_version, bool) or not isinstance(basis_version, int):
        raise fmt("Поле «basisVersion» должно быть целым числом")
    if basis_version != req["version"]:
        raise conflict(
            f"Версия основания устарела: у дела №{req['id']} действует "
            f"редакция {req['version']}, а не {basis_version}; обновите "
            "основание и решите заново",
            current={"caseId": req["id"], "version": req["version"],
                     "state": req["state"]})
    if req["state"] != "accepted":
        raise biz(f"Решение принимается по принятому делу "
                  f"(состояние: {req['state']})")
    verdict = _str(args, "verdict")
    if verdict not in ("confirmed", "reread"):
        raise fmt("Поле «verdict»: confirmed или reread")
    comment = args.get("comment")
    if comment is not None and not isinstance(comment, str):
        raise fmt("Поле «comment» должно быть строкой")
    reading_id = req["reading_id"] or req["ref_reading_id"]
    cur = conn.execute(
        "INSERT INTO decision(req_id, reading_id, basis_version, verdict,"
        " comment, author, created_at) VALUES(?,?,?,?,?,?,?)",
        (req["id"], reading_id, basis_version, verdict, comment, profile, now()))
    log_event(conn, profile, "decision", cur.lastrowid, None,
              f"{verdict} по делу №{req['id']} (редакция {basis_version})", cid)
    req2 = set_req_state(conn, req, "decided", profile, cid)
    return {"ok": True, "decisionId": cur.lastrowid, "caseId": req["id"],
            "version": req2["version"], "state": "decided",
            "verdict": verdict}


def act_confirm_outcome(conn, profile, args, cid):
    """B: подтвердить итог после решения C; результат становится виден в A (П-07)."""
    req = get_req(conn, args.get("reqId"))
    if req["state"] != "decided":
        raise biz(f"Подтверждение возможно после решения инспектора "
                  f"(состояние: {req['state']})")
    expect_version(req, args)
    dec = conn.execute("SELECT * FROM decision WHERE req_id=?"
                       " ORDER BY id DESC LIMIT 1", (req["id"],)).fetchone()
    req2 = set_req_state(conn, req, "completed", profile, cid)
    return {"ok": True, "caseId": req["id"], "version": req2["version"],
            "state": "completed",
            "outcome": dec["verdict"] if dec else None}


def act_preview_import(conn, profile, args, cid):
    """B: предварительный просмотр файла без изменения базы (Ф-08, П-04)."""
    filename = _str(args, "filename")
    text = _str(args, "text")
    rows, errors = parse_csv(text)
    return {"ok": True, "filename": filename, "valid": not errors,
            "totalRows": len(rows), "rows": rows, "errors": errors}


def act_import_readings(conn, profile, args, cid):
    """S: подтверждённый импорт «Показания прибора» (Ф-08, П-04).
    Отказ по любой строке отклоняет весь пакет без скрытой перезаписи:
    частичной загрузки нет, отдельный журнал ошибок ею не считается."""
    filename = _str(args, "filename")
    text = _str(args, "text")
    rows, errors = parse_csv(text)

    def journal(accepted, skipped, rejected, reason):
        return {"accepted": accepted, "skipped": skipped,
                "rejected": rejected, "reason": reason}

    if errors:
        reason = "; ".join(f"строка {e['row']}, поле {e['field']}: "
                           f"{e['reason']}" for e in errors)
        raise biz("Пакет отклонён целиком. " + reason,
                  importRun=journal(0, 0, len(rows), reason),
                  row=errors[0]["row"], field=errors[0]["field"],
                  totalRows=len(rows))
    accepted = skipped = 0
    existing_ids, charge_ids = [], []
    inserted_any = False
    for r in rows:
        meter = conn.execute("SELECT * FROM meter WHERE code=?",
                             (r["meter"],)).fetchone()
        if meter is None:
            raise biz(f"Строка {r['row']}: прибор {r['meter']} отсутствует "
                      "в справочнике",
                      importRun=journal(0, skipped, len(rows),
                                        f"Строка {r['row']}: прибор не найден"))
        if meter["removed_on"] and r["date"] > meter["removed_on"]:
            raise biz(f"Строка {r['row']}: прибор {r['meter']} выведен; "
                      "новые даты не принимаются",
                      importRun=journal(0, skipped, len(rows),
                                        f"Строка {r['row']}: прибор выведен"))
        ex = conn.execute("SELECT * FROM reading WHERE meter_code=? AND rdate=?",
                          (r["meter"], r["date"])).fetchone()
        if ex is not None:
            if ex["value"] == r["value"]:
                skipped += 1
                existing_ids.append(ex["id"])
                continue
            raise biz(f"Строка {r['row']}: ключ ({r['meter']}, {r['date']}) "
                      f"уже существует с другим значением "
                      f"({ex['value']} вместо {r['value']}); идентификатор "
                      f"существующей записи: {ex['id']}; пакет отклонён "
                      "без скрытой перезаписи",
                      importRun=journal(0, skipped, len(rows),
                                        f"Строка {r['row']}: конфликт ключа"))
        last = conn.execute(
            "SELECT * FROM reading WHERE meter_code=? ORDER BY rdate DESC"
            " LIMIT 1", (r["meter"],)).fetchone()
        if last is not None and r["date"] < last["rdate"]:
            raise biz(f"Строка {r['row']}: дата {r['date']} раньше последнего "
                      f"показания {last['rdate']}",
                      importRun=journal(0, skipped, len(rows),
                                        f"Строка {r['row']}: порядок дат"))
        if last is not None and r["value"] < last["value"]:
            raise biz(f"Строка {r['row']}: показание меньше предыдущего "
                      f"({last['value']} → {r['value']}); прибор {r['meter']} "
                      "уже установлен",
                      importRun=journal(0, skipped, len(rows),
                                        f"Строка {r['row']}: показание меньше "
                                        "предыдущего"))
        reading = insert_reading(conn, r["meter"], r["date"], r["value"],
                                 "импорт", profile, cid)
        charge = create_charge(conn, reading, current_rule(conn), None,
                               profile, cid)
        if charge:
            charge_ids.append(charge["id"])
        if not inserted_any:
            hook(args, 1, False)                 # П-05: сбой после первой записи
            inserted_any = True
        accepted += 1
    reason = None
    if accepted == 0 and skipped == len(rows) and rows:
        reason = "Повторный импорт: все строки уже существуют"
    cur = conn.execute(
        "INSERT INTO import_run(filename, profile, accepted, skipped,"
        " rejected, reason, created_at) VALUES(?,?,?,?,0,?,?)",
        (filename, profile, accepted, skipped, reason, now()))
    log_event(conn, profile, "import", cur.lastrowid, None,
              f"импорт {filename}: принято {accepted}, пропущено {skipped}", cid)
    return {"ok": True, "importId": cur.lastrowid, "accepted": accepted,
            "skipped": skipped, "rejected": 0, "existingIds": existing_ids,
            "chargeIds": charge_ids, "reason": reason}


def act_replace_meter(conn, profile, args, cid):
    """S: замена счётчика (Ф-02): последний замер старого и первый нового
    за одну дату; разность показаний разных приборов не начисляется."""
    account = _str(args, "account")
    old_code = _str(args, "oldMeter")
    new_code = _str(args, "newMeter")
    rdate = _date(args, "rdate")
    old_value = _int(args, "oldLastValue")
    new_value = _int(args, "newFirstValue")
    old_meter = conn.execute("SELECT * FROM meter WHERE code=?",
                             (old_code,)).fetchone()
    if old_meter is None or old_meter["account_code"] != account:
        raise biz(f"Прибор {old_code} не относится к счёту {account}")
    if old_meter["removed_on"]:
        raise biz(f"Прибор {old_code} уже выведен {old_meter['removed_on']}")
    if new_value < 0 or old_value < 0:
        raise biz("Показания неотрицательны")
    new_meter = conn.execute("SELECT * FROM meter WHERE code=?",
                             (new_code,)).fetchone()
    if new_meter is not None and new_meter["account_code"] != account:
        raise biz(f"Прибор {new_code} относится к другому счёту")
    if new_meter is not None and conn.execute(
            "SELECT 1 FROM reading WHERE meter_code=?", (new_code,)).fetchone():
        raise biz(f"Прибор {new_code} уже имеет показания")
    validate_new_reading(conn, old_code, rdate, old_value)
    if new_meter is None:
        conn.execute("INSERT INTO meter(code, account_code, installed_on)"
                     " VALUES(?,?,?)", (new_code, account, rdate))
        log_event(conn, profile, "meter", 0, None,
                  f"установлен прибор {new_code} на счёте {account}", cid)
    r_old = insert_reading(conn, old_code, rdate, old_value,
                           "замена прибора", profile, cid)
    create_charge(conn, r_old, current_rule(conn), None, profile, cid)
    r_new = insert_reading(conn, new_code, rdate, new_value,
                           "замена прибора", profile, cid)
    # Первое показание нового прибора — база без начисления.
    conn.execute("UPDATE meter SET removed_on=? WHERE code=?", (rdate, old_code))
    log_event(conn, profile, "meter", 0, "действующий",
              f"выведен {old_code}, установлен {new_code} с {rdate}", cid)
    return {"ok": True, "oldReadingId": r_old["id"],
            "newReadingId": r_new["id"], "removedMeter": old_code,
            "installedMeter": new_code, "date": rdate}


def act_close_month(conn, profile, args, cid):
    """S: закрытие месяца счёта (Ф-07): квитанции месяца закрепляются."""
    account = _str(args, "account")
    month = _month(args, "month")
    if conn.execute("SELECT 1 FROM closing WHERE account_code=? AND month=?",
                    (account, month)).fetchone():
        raise biz(f"Месяц {month} по счёту {account} уже закрыт")
    v = db.version(conn)
    if v >= 2:
        rows = conn.execute(
            "SELECT * FROM charge WHERE account_code=? AND period=?"
            " AND closed=0 AND status='active' AND kind='period'",
            (account, month)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM charge WHERE account_code=? AND period=? AND closed=0",
            (account, month)).fetchall()
    if not rows:
        raise biz(f"За {month} по счёту {account} нет открытых начислений")
    total = sum(r["amount"] for r in rows)
    for r in rows:
        conn.execute("UPDATE charge SET closed=1 WHERE id=?", (r["id"],))
    cur = conn.execute(
        "INSERT INTO closing(account_code, month, closed_on, total)"
        " VALUES(?,?,?,?)", (account, month, now(), total))
    log_event(conn, profile, "closing", cur.lastrowid, None,
              f"закрыт {month}: {len(rows)} квитанций, итог {total} руб.", cid)
    return {"ok": True, "closingId": cur.lastrowid, "month": month,
            "charges": len(rows), "total": total}


def act_add_account(conn, profile, args, cid):
    """S: справочник счетов."""
    code = _str(args, "code")
    address = _str(args, "address")
    if conn.execute("SELECT 1 FROM account WHERE code=?", (code,)).fetchone():
        raise biz(f"Счёт {code} уже существует")
    conn.execute("INSERT INTO account(code, address) VALUES(?,?)",
                 (code, address))
    log_event(conn, profile, "account", 0, None, f"добавлен счёт {code}", cid)
    return {"ok": True, "code": code}


def act_add_meter(conn, profile, args, cid):
    """S: справочник приборов."""
    code = _str(args, "code")
    account = _str(args, "account")
    installed = _date(args, "installedOn")
    if conn.execute("SELECT 1 FROM account WHERE code=?", (account,)).fetchone() is None:
        raise biz(f"Счёт {account} не найден")
    if conn.execute("SELECT 1 FROM meter WHERE code=?", (code,)).fetchone():
        raise biz(f"Прибор {code} уже существует")
    conn.execute("INSERT INTO meter(code, account_code, installed_on)"
                 " VALUES(?,?,?)", (code, account, installed))
    log_event(conn, profile, "meter", 0, None,
              f"добавлен прибор {code} ({account})", cid)
    return {"ok": True, "code": code}


def act_save_filter(conn, profile, args, cid):
    """C: сохранить отбор под кодом (Ф-09)."""
    code = _str(args, "code")
    flt = args.get("filter")
    if not isinstance(flt, dict):
        raise fmt("Поле «filter» должно быть объектом отбора")
    conn.execute("INSERT OR REPLACE INTO saved_filter(code, filter_json,"
                 " author, created_at) VALUES(?,?,?,?)",
                 (code, json.dumps(flt, ensure_ascii=False), profile, now()))
    log_event(conn, profile, "filter", 0, None, f"сохранён отбор {code}", cid)
    return {"ok": True, "code": code}


def build_summary(conn, flt):
    """Сводка Ф-09: объём и плата до и после коррекции, разница и причина.
    Снятые редакции не суммируются с действующими."""
    account = (flt or {}).get("account")
    corrected = []
    q = ("SELECT * FROM req WHERE kind='correction' AND"
         " state IN ('accepted','decided','completed')")
    params = []
    if account:
        q += " AND account_code=?"
        params.append(account)
    for req in conn.execute(q + " ORDER BY id", params):
        before = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS s, COALESCE(SUM(volume),0) AS v"
            " FROM charge WHERE superseded_by_req=?",
            (req["id"],)).fetchone()
        after = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS s, COALESCE(SUM(volume),0) AS v"
            " FROM charge WHERE req_id=? AND status='active'",
            (req["id"],)).fetchone()
        periods = [r["period"] for r in conn.execute(
            "SELECT DISTINCT period FROM charge WHERE req_id=? OR"
            " superseded_by_req=? ORDER BY period", (req["id"], req["id"]))]
        corrected.append({
            "caseId": req["id"], "account": req["account_code"],
            "meter": req["meter_code"], "periods": periods,
            "volumeBefore": before["v"], "volumeAfter": after["v"],
            "amountBefore": before["s"], "amountAfter": after["s"],
            "diff": after["s"] - before["s"], "reason": req["reason"],
        })
    q = ("SELECT account_code, meter_code, period, SUM(volume) AS v,"
         " SUM(amount) AS a, MAX(closed) AS closed FROM charge"
         " WHERE status='active' AND kind='period'")
    params = []
    if account:
        q += " AND account_code=?"
        params.append(account)
    q += " GROUP BY account_code, meter_code, period ORDER BY account_code, period"
    periods = [{"account": r["account_code"], "meter": r["meter_code"],
                "period": r["period"], "volume": r["v"], "amount": r["a"],
                "closed": bool(r["closed"])} for r in conn.execute(q, params)]
    return {"generatedAt": now(), "corrected": corrected, "periods": periods}


def act_make_snapshot(conn, profile, args, cid):
    """C: снимок сводки на момент сохранения (Ф-09, П-12)."""
    flt = args.get("filter")
    if flt is not None and not isinstance(flt, dict):
        raise fmt("Поле «filter» должно быть объектом отбора")
    code = args.get("code")
    if code is not None and not isinstance(code, str):
        raise fmt("Поле «code» должно быть строкой")
    payload = build_summary(conn, flt)
    cur = conn.execute(
        "INSERT INTO snapshot(filter_code, filter_json, payload, author,"
        " created_at) VALUES(?,?,?,?,?)",
        (code, json.dumps(flt or {}, ensure_ascii=False),
         json.dumps(payload, ensure_ascii=False), profile, now()))
    log_event(conn, profile, "snapshot", cur.lastrowid, None,
              f"снимок сводки №{cur.lastrowid}", cid)
    return {"ok": True, "snapshotId": cur.lastrowid,
            "rows": len(payload["corrected"]) + len(payload["periods"])}


def act_migrate(conn, profile, args, cid):
    """S: обновление базы V1 → V2 (П-11). Повтор безопасен."""
    if db.version(conn) >= 2:
        return {"ok": True, "schemaVersion": 2, "alreadyMigrated": True}
    for stmt in db.MIGRATION_V2:
        conn.execute(stmt)
    conn.execute("PRAGMA user_version = 2")
    log_event(conn, profile, "schema", 0, 1, 2, cid)
    return {"ok": True, "schemaVersion": 2, "alreadyMigrated": False}


RIGHTS = {
    "submit_reading": ["A"],
    "request_correction": ["A"],
    "revise": ["A"],
    "return_req": ["B", "S"],
    "reject_req": ["B", "S"],
    "accept_req": ["B", "S"],
    "decide": ["C"],
    "confirm_outcome": ["B", "S"],
    "preview_import": ["B", "S"],
    "import_readings": ["S"],
    "replace_meter": ["S"],
    "close_month": ["S"],
    "add_account": ["S"],
    "add_meter": ["S"],
    "save_filter": ["C"],
    "make_snapshot": ["C"],
    "migrate": ["S"],
}

ACTIONS = {
    "submit_reading": act_submit_reading,
    "request_correction": act_request_correction,
    "revise": act_revise,
    "return_req": act_return_req,
    "reject_req": act_reject_req,
    "accept_req": act_accept_req,
    "decide": act_decide,
    "confirm_outcome": act_confirm_outcome,
    "preview_import": act_preview_import,
    "import_readings": act_import_readings,
    "replace_meter": act_replace_meter,
    "close_month": act_close_month,
    "add_account": act_add_account,
    "add_meter": act_add_meter,
    "save_filter": act_save_filter,
    "make_snapshot": act_make_snapshot,
    "migrate": act_migrate,
}
