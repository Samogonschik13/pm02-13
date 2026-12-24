"""Модульные проверки расчётного ядра (Ф-27: уровень «модульные», 10 штук).

Запуск: python tests/test_rules.py
Ожидания записаны до запуска (Ф-04: «Ожидания запишите до запуска»).
Буквы A/B/C/D в названиях — тесты из ТЗ, не клиентские приложения.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "API"))

import rules  # noqa: E402


class TestRules(unittest.TestCase):
    def test_m01_v1_case_a(self):
        """M01. V1, случай A ТЗ: 13;22 -> 9 м³, 220 руб."""
        r = rules.calc(13, 22, 1)
        self.assertTrue(r["ok"])
        self.assertEqual((r["volume"], r["amount"]), (9, 220))

    def test_m02_v1_case_b(self):
        """M02. V1, случай B: 45;50 -> 5 м³, 100 руб. (весь расход в норме)."""
        r = rules.calc(45, 50, 1)
        self.assertTrue(r["ok"])
        self.assertEqual((r["volume"], r["amount"]), (5, 100))
        self.assertEqual(r["over_volume"], 0)

    def test_m03_v1_case_c(self):
        """M03. V1, случай C: 8;6 -> отказ: показание меньше предыдущего."""
        r = rules.calc(8, 6, 1)
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "value")

    def test_m04_v2_case_a(self):
        """M04. V2 (норма 8), повтор A: 13;22 -> 9 м³, 190 руб. (Ф-05)."""
        r = rules.calc(13, 22, 2)
        self.assertTrue(r["ok"])
        self.assertEqual((r["volume"], r["amount"]), (9, 190))
        self.assertEqual((r["base_volume"], r["over_volume"]), (8, 1))

    def test_m05_v2_case_d(self):
        """M05. V2, случай D: 18;26 -> 8 м³, 160 руб."""
        r = rules.calc(18, 26, 2)
        self.assertTrue(r["ok"])
        self.assertEqual((r["volume"], r["amount"]), (8, 160))

    def test_m06_v2_case_b_unchanged(self):
        """M06. V2, повтор B: 45;50 -> ответ совпадает с V1 (100 руб.)."""
        self.assertEqual(rules.calc(45, 50, 1)["amount"],
                         rules.calc(45, 50, 2)["amount"])

    def test_m07_v2_case_c_unchanged(self):
        """M07. V2, повтор C: 8;6 -> отказ, как в V1 (Ф-05)."""
        r1, r2 = rules.calc(8, 6, 1), rules.calc(8, 6, 2)
        self.assertEqual((r1["ok"], r1["code"]), (r2["ok"], r2["code"]))

    def test_m08_boundary_zero(self):
        """M08. Собственная граница: 0;0 -> 0 м³, 0 руб. (нулевое начисление
        валидно, П-06: запись не исчезает)."""
        r = rules.calc(0, 0, 1)
        self.assertTrue(r["ok"])
        self.assertEqual((r["volume"], r["amount"]), (0, 0))

    def test_m09_closed_month_diff_net_zero(self):
        """M09. Условие Ф-07: разница по закрытому начислению с учётом уже
        выданных корректировок; вторая правка «назад» гасит первую (П-03)."""
        old_amount = rules.calc(14, 18, 1)["amount"]          # 80 руб.
        _, diff_up = rules.correction_diff(old_amount, 16, 18, 1, 0)
        self.assertEqual(diff_up, rules.calc(16, 18, 1)["amount"] - old_amount)
        # Возврат к первоначальному значению: разница гасит предыдущую.
        _, diff_back = rules.correction_diff(old_amount, 14, 18, 1, diff_up)
        self.assertEqual(diff_up + diff_back, 0)

    def test_m10_over_rate_split(self):
        """M10. Дефект Ф-26: повышенная ставка применяется к превышению,
        а не ко всему расходу. Первая единица сверх нормы разделяет части."""
        r = rules.calc(13, 22, 1)                             # 9 м³
        self.assertEqual((r["base_amount"], r["over_amount"]), (100, 120))
        self.assertEqual(r["amount"], r["base_amount"] + r["over_amount"])
        first_over = rules.calc(12, 18, 1)                    # 6 м³: 5+1
        self.assertEqual((first_over["base_amount"], first_over["over_amount"]),
                         (100, 30))
        whole = 6 * rules.RATE_OVER                           # дефект: всё по 30
        self.assertNotEqual(first_over["amount"], whole)


if __name__ == "__main__":
    unittest.main(verbosity=2)
