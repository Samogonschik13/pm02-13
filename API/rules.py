"""Расчётное ядро варианта 13 «Показания счётчика воды» (Ф-04, Ф-05).

Граница модуля: на вход подаются предыдущее и текущее показания (целые м³)
и версия правила; на выходе — структурированный результат или структурированная
причина отказа. Модуль не открывает окон, не обращается к БД и не изменяет
переданные значения. Экранные подписи составляются из полей результата,
разбор текстовых сообщений не используется.
"""

NORMS = {1: 5, 2: 8}   # базовая норма, м³: V1 — 5 (Ф-04), V2 — 8 (Ф-05)
RATE_BASE = 20         # руб. за м³ в пределах нормы
RATE_OVER = 30         # руб. за м³ сверх нормы


def calc(prev, cur, rule_version=1):
    """Стоимость периода по одному прибору.

    Возвращает dict с полями ok, volume, base_volume, over_volume,
    base_amount, over_amount, amount, rule_version либо
    ok=False, code ('format' | 'value'), reason.
    Повышенная ставка применяется только к превышению нормы (вопрос варианта).
    """
    if isinstance(prev, bool) or isinstance(cur, bool) \
            or not isinstance(prev, int) or not isinstance(cur, int):
        return {"ok": False, "code": "format",
                "reason": "Показания должны быть целыми числами (м³)"}
    if prev < 0 or cur < 0:
        return {"ok": False, "code": "value", "reason": "Показания неотрицательны"}
    if cur < prev:
        return {"ok": False, "code": "value",
                "reason": "Показание меньше предыдущего"}
    norm = NORMS.get(rule_version)
    if norm is None:
        return {"ok": False, "code": "format", "reason": "Неизвестная версия правила"}
    volume = cur - prev
    base = min(volume, norm)
    over = volume - base
    return {
        "ok": True,
        "volume": volume,
        "base_volume": base,
        "over_volume": over,
        "base_amount": base * RATE_BASE,
        "over_amount": over * RATE_OVER,
        "amount": base * RATE_BASE + over * RATE_OVER,
        "rule_version": rule_version,
    }


def correction_diff(old_amount, prev_value, cur_value, rule_version, issued_diffs):
    """Разница по закрытому начислению (Ф-07).

    new_amount — сколько стоил бы период после исправления границы,
    diff = new_amount - old_amount - уже выданные разницы, чтобы повторная
    корректировка не оплатилась дважды (П-03: итог двух правок равен нулю).
    """
    res = calc(prev_value, cur_value, rule_version)
    if not res["ok"]:
        return res, 0
    return res, res["amount"] - old_amount - issued_diffs
