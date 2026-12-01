import unittest
from datetime import date
from pathlib import Path

import planner as p

HEADER = "date,location,hour,fried_chicken_pieces_sold\n"


def csv_rows(rows):
    return HEADER + "".join(f"{d},{loc},{h},{n}\n" for d, loc, h, n in rows)


class LoadSalesTests(unittest.TestCase):
    def test_parses_and_fills_missing_hours_with_zero(self):
        sales = p.load_sales(csv_rows([
            ("2026-10-12", "Fishtown", "11:00", 5),
            ("2026-10-12", "Fishtown", "12:00", 7),
            ("2026-10-13", "Fishtown", "11:00", 3),
        ]))
        self.assertEqual(sales[("Fishtown", date(2026, 10, 13))], {11: 3, 12: 0})

    def test_accepts_bom_and_extra_columns(self):
        text = "﻿date,location,hour,fried_chicken_pieces_sold,extra\n2026-10-12,A,11:00,4,x\n"
        self.assertEqual(p.load_sales(text), {("A", date(2026, 10, 12)): {11: 4}})

    def test_missing_column_is_reported(self):
        with self.assertRaisesRegex(p.DataError, "fried_chicken_pieces_sold"):
            p.load_sales("date,location,hour\n2026-10-12,A,11:00\n")

    def test_bad_values_are_reported_with_line_numbers(self):
        for bad in ("-1", "abc", "2.5"):
            with self.assertRaisesRegex(p.DataError, "line 2"):
                p.load_sales(csv_rows([("2026-10-12", "A", "11:00", bad)]))
        with self.assertRaisesRegex(p.DataError, "line 2"):
            p.load_sales(csv_rows([("2026-10-12", "A", "11:30", 1)]))
        with self.assertRaisesRegex(p.DataError, "line 2"):
            p.load_sales(csv_rows([("12/10/2026", "A", "11:00", 1)]))

    def test_duplicate_rows_are_rejected(self):
        with self.assertRaisesRegex(p.DataError, "duplicate"):
            p.load_sales(csv_rows([("2026-10-12", "A", "11:00", 1)] * 2))

    def test_empty_file(self):
        with self.assertRaisesRegex(p.DataError, "no data"):
            p.load_sales(HEADER)


class CalculationTests(unittest.TestCase):
    def test_split_batches_never_exceeds_max_and_keeps_total(self):
        for pieces in range(0, 120):
            batches = p.split_batches(pieces)
            self.assertEqual(sum(batches), pieces)
            self.assertTrue(all(0 < b <= p.MAX_BATCH for b in batches))
            if batches:
                self.assertLessEqual(max(batches) - min(batches), 1)
        self.assertEqual(p.split_batches(40), [20, 20])

    def test_drop_time_is_cook_time_before_slot(self):
        self.assertEqual(p.drop_time(11, 0, 1), "10:48")
        self.assertEqual(p.drop_time(18, 1, 2), "18:18")

    def test_sold_out_hours_under_fixed_schedule(self):
        # 24 in at 11 and 12; 20 + 28 sold leaves 0 after 12:00.
        self.assertEqual(p.sold_out_hours({11: 20, 12: 28, 13: 5}), {12})
        self.assertEqual(p.sold_out_hours({11: 10, 12: 10}), set())

    def test_quantile(self):
        self.assertEqual(p.quantile([1, 2, 3, 4, 5], 0.5), 3)
        self.assertEqual(p.quantile([0, 10], 0.8), 8)
        self.assertEqual(p.quantile([7], 0.9), 7)

    def test_simulate_fifo_and_hold_expiry(self):
        # 10 ready at 11:00, 4 sold 11-12. With a 60-min hold the other 6
        # expire at 12:00, so all 4 sold in 12-13 are short.
        self.assertEqual(p.simulate({11: 10}, {11: 4, 12: 4}, 60), (6, 4, 1))
        # With 90 minutes they still cover 12:00-12:30 (2 pieces), then 4 expire.
        self.assertEqual(p.simulate({11: 10}, {11: 4, 12: 4}, 90), (4, 2, 1))
        # With 120 minutes they cover the whole 12:00 hour.
        self.assertEqual(p.simulate({11: 10}, {11: 4, 12: 4}, 120), (2, 0, 0))

    def test_simulate_conserves_pieces(self):
        cooks, demand = {11: 30, 12: 10, 13: 0}, {11: 12, 12: 25, 13: 9}
        waste, short, _ = p.simulate(cooks, demand, 90)
        self.assertAlmostEqual(sum(cooks.values()) - waste, sum(demand.values()) - short)

    def test_second_batch_is_ready_at_half_past(self):
        self.assertEqual(p.ready_slots(12, 40), [(24, 20), (25, 20)])
        self.assertEqual(p.ready_slots(12, 0), [])

    def test_hourly_cooks_counts_expected_leftovers(self):
        slots = {11: (12, 8), 12: (12, 8)}
        self.assertEqual(p.hourly_cooks(slots, 60), {11: 12, 12: 12})
        # 4 pieces expected left from 11:00 are still good at 12:00.
        self.assertEqual(p.hourly_cooks(slots, 90), {11: 12, 12: 8})

    def test_sold_out_hours_are_raised_to_typical_demand(self):
        sales = {
            ("A", date(2026, 10, 5)): {11: 24, 12: 30},   # sold out at 11
            ("A", date(2026, 10, 12)): {11: 10, 12: 10},
            ("A", date(2026, 10, 19)): {11: 14, 12: 10},
        }
        target, typical = p.demand_profile(sales, 0.5)[("A", 0)][11]
        self.assertEqual(typical, 14)   # 24 is not lowered; 10 and 14 are clean


class RealDataTests(unittest.TestCase):
    """Runs only when the supplied export is present (it is not in the repo)."""

    DATA = Path(__file__).resolve().parents[1] / "data" / "coop_chicken" / "toast_hourly_sales.csv"

    @classmethod
    def setUpClass(cls):
        if not cls.DATA.exists():
            raise unittest.SkipTest("supplied dataset not found")
        cls.sales = p.load_sales(cls.DATA.read_text())

    def test_baseline_waste_matches_waste_log_definition(self):
        for day_sales in self.sales.values():
            self.assertLessEqual(sum(day_sales.values()), 240)

    def test_plan_respects_batch_limit_and_covers_every_hour(self):
        plan = p.build_plan(self.sales, 0.8, p.HOLD_MINUTES)
        self.assertEqual(set(plan), {"Fishtown", "Northern Liberties"})
        for days in plan.values():
            self.assertEqual(set(days), set(range(7)))
            for rows in days.values():
                self.assertEqual([r["hour"] for r in rows], list(range(11, 22)))
                for r in rows:
                    self.assertEqual(sum(n for _, n in r["batches"]), r["pieces"])
                    self.assertTrue(all(n <= p.MAX_BATCH for _, n in r["batches"]))

    def test_backtest_beats_fixed_schedule_on_waste(self):
        results = p.backtest(self.sales, 0.8, p.HOLD_MINUTES)
        for r in results.values():
            self.assertEqual(r["days"], 14)
            self.assertLess(r["plan_waste"], r["base_waste"])


if __name__ == "__main__":
    unittest.main()
