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

    def test_split_batches_in_standard_steps(self):
        for step in (6, 8):
            for pieces in range(step, 73, step):
                batches = p.split_batches(pieces, step)
                self.assertEqual(sum(batches), pieces)
                self.assertTrue(all(b % step == 0 and 0 < b <= p.MAX_BATCH for b in batches))
        self.assertEqual(p.split_batches(30, 6), [18, 12])
        self.assertEqual(p.split_batches(32, 8), [16, 16])

    def test_hourly_cooks_round_to_nearest_step(self):
        slots = {11: (4, 0), 12: (31, 0), 13: (2, 0), 14: (9, 0)}
        self.assertEqual(p.hourly_cooks(slots, 6), {11: 6, 12: 30, 13: 0, 14: 12})
        self.assertEqual(p.hourly_cooks(slots, 8), {11: 8, 12: 32, 13: 0, 14: 8})

    def test_drop_time_is_cook_time_before_slot(self):
        self.assertEqual(p.drop_time(11, 0, 1), "10:48")
        self.assertEqual(p.drop_time(18, 1, 2), "18:18")

    def test_sold_out_hours_under_fixed_schedule(self):
        # 24 in at 11 and 12; 20 + 28 sold leaves 0 after 12:00.
        self.assertEqual(p.sold_out_hours({11: 20, 12: 28, 13: 5}), {12})
        self.assertEqual(p.sold_out_hours({11: 10, 12: 10}), set())

    def test_km_quantile_without_sellouts_is_the_plain_quantile(self):
        obs = [(v, False) for v in (1, 2, 3, 4, 5)]
        self.assertEqual(p.km_quantile(obs, 0.5), 3)
        self.assertEqual(p.km_quantile(obs, 0.75), 4)
        self.assertEqual(p.km_quantile([(7, False)], 0.9), 7)

    def test_km_quantile_treats_sellouts_as_lower_bounds(self):
        # Ignoring censoring, the median of 10, 20, 30 is 20. But 20 sold out,
        # so demand that day was >= 20: half the probability mass sits above 20.
        obs = [(10, False), (20, True), (30, False)]
        self.assertEqual(p.km_quantile(obs, 0.5), 30)
        # Sell-outs never pull the estimate below the uncensored answer.
        clean = [(10, False), (20, False), (30, False)]
        self.assertGreaterEqual(p.km_quantile(obs, 0.5), p.km_quantile(clean, 0.5))

    def test_km_quantile_all_sold_out_returns_lower_bound(self):
        self.assertEqual(p.km_quantile([(24, True), (20, True)], 0.75), 24)

    def test_simulate_fifo_and_hold_expiry(self):
        # 10 ready at 11:00, 4 sold 11-12. With a 60-min hold the other 6
        # expire at 12:00, so all 4 sold in 12-13 are short.
        self.assertEqual(p.simulate({11: 10}, {11: 4, 12: 4}, 60), (6, 4, 1, True, 0, 1))
        # With 90 minutes they still cover 12:00-12:30 (2 pieces), then 4 expire.
        self.assertEqual(p.simulate({11: 10}, {11: 4, 12: 4}, 90), (4, 2, 1, True, 0, 1))
        # With 120 minutes they cover the whole 12:00 hour.
        self.assertEqual(p.simulate({11: 10}, {11: 4, 12: 4}, 120), (2, 0, 0, False, 0, 1))

    def test_simulate_conserves_pieces(self):
        cooks, demand = {11: 30, 12: 10, 13: 0}, {11: 12, 12: 25, 13: 9}
        waste, short, _, _, _, _ = p.simulate(cooks, demand, 90)
        self.assertAlmostEqual(sum(cooks.values()) - waste, sum(demand.values()) - short)

    def test_second_batch_is_ready_at_half_past(self):
        self.assertEqual(p.ready_slots(12, 40), [(24, 20), (25, 20)])
        self.assertEqual(p.ready_slots(12, 0), [])

    def test_hourly_cooks_is_each_hours_target(self):
        self.assertEqual(p.hourly_cooks({12: (30, 25), 11: (13, 8)}, 1), {11: 13, 12: 30})

    def test_top_up_rule_sizes(self):
        # 30/hour: 6 sell during a 12-minute cook; extra is a quarter hour's sales.
        self.assertEqual(p.top_up_rule({12: (30, 25), 21: (2, 1)}, 1), {12: (6, 8), 21: (1, 1)})
        # In baskets of 6: one basket, or two when a quarter hour sells more than 6.
        self.assertEqual(p.top_up_rule({12: (30, 25), 21: (2, 1)}, 6), {12: (6, 12), 21: (1, 6)})

    def test_extra_batch_rule_covers_a_spike(self):
        cooks, spike = {11: 10, 12: 10}, {11: 20, 12: 10}
        without = p.simulate(cooks, spike, 90)
        with_rule = p.simulate(cooks, spike, 90, {11: (2, 6), 12: (2, 6)})
        self.assertLess(with_rule[1], without[1])
        self.assertGreater(with_rule[4], 0)
        # Conservation still holds with extra batches.
        waste, short, _, _, extra, _ = with_rule
        self.assertAlmostEqual(sum(cooks.values()) + extra - waste, sum(spike.values()) - short)

    def test_demand_profile_flags_sellouts_from_the_fixed_schedule(self):
        sales = {
            ("A", date(2026, 10, 5)): {11: 24, 12: 30},   # sold out at 11 (24 cooked)
            ("A", date(2026, 10, 12)): {11: 10, 12: 10},
            ("A", date(2026, 10, 19)): {11: 14, 12: 10},
        }
        target, typical = p.demand_profile(sales, 0.5)[("A", 0)][11]
        self.assertEqual(typical, 14)


class FryerCapacityTests(unittest.TestCase):
    def test_extra_blocked_when_a_full_load_is_due(self):
        # 11:00: 6 ready, all sell -> fry 6 extra (own load, ready 11:30).
        # 11:30: low again, but a full 24 is due at 12:00, so nothing fits.
        _, _, _, _, extra, loads = p.simulate({11: 6, 12: 24}, {11: 12}, 90, {11: (6, 6)}, 6)
        self.assertEqual((extra, loads), (6, 3))

    def test_extra_rides_along_with_a_partial_load(self):
        # Same, but only 6 are due at 12:00: the second extra goes in with
        # them (same fryer cycle, so no extra load).
        _, _, _, _, extra, loads = p.simulate({11: 6, 12: 6}, {11: 12}, 90, {11: (6, 6)}, 6)
        self.assertEqual((extra, loads), (12, 3))


class PlanStartTests(unittest.TestCase):
    """Once the kitchen follows the plan, sell-outs must be judged against the
    plan it was given, not the old 24-per-hour schedule."""

    def setUp(self):
        start = date(2026, 8, 3)  # a Monday
        self.sales = {("A", start + p.timedelta(days=d)): {11: 12, 12: 18, 13: 12}
                      for d in range(35)}
        self.plan_start = start + p.timedelta(days=28)

    def test_old_schedule_sees_no_sellout(self):
        flags = p.sell_outs(self.sales, 0.75)
        self.assertFalse(any(flags.values()))

    def test_plan_weeks_flag_hours_where_the_plan_ran_out(self):
        # Plan for week 5 cooks exactly 12/18/12; selling all of it is a sell-out.
        flags = p.sell_outs(self.sales, 0.75, self.plan_start)
        plan_week = [k for k in flags if k[1] >= self.plan_start]
        self.assertEqual(len(plan_week), 7)
        self.assertTrue(all(13 in flags[k] for k in plan_week))
        self.assertTrue(all(not flags[k] for k in flags if k[1] < self.plan_start))

    def test_plan_start_reaches_build_plan_and_backtest(self):
        plan = p.build_plan(self.sales, 0.75, self.plan_start)
        self.assertEqual([r["pieces"] for r in plan["A"][0]], [12, 18, 12])
        r = p.backtest(self.sales, 0.75, 90, test_weeks=1, plan_start=self.plan_start)["A"]
        self.assertEqual(r["days"], 7)


class NewExportTests(unittest.TestCase):
    """Synthetic data only: a new export must change the plan through the same
    path the app uses (CSV text -> load_sales -> build_plan)."""

    @staticmethod
    def export(lunch, weeks=6):
        start = date(2026, 9, 7)  # a Monday
        rows = []
        for d in range(7 * weeks):
            day = start + p.timedelta(days=d)
            for loc in ("Store A", "Store B"):
                for hour in range(11, 22):
                    sold = lunch if hour in (12, 13) else 8
                    rows.append((day.isoformat(), loc, f"{hour}:00", sold))
        return csv_rows(rows)

    def test_busier_lunch_in_new_export_raises_lunch_drops(self):
        quiet = p.build_plan(p.load_sales(self.export(lunch=12)), p.SERVICE_LEVEL)
        busy = p.build_plan(p.load_sales(self.export(lunch=30)), p.SERVICE_LEVEL)
        noon = lambda plan: next(r["pieces"] for r in plan["Store A"][0] if r["hour"] == 12)
        three = lambda plan: next(r["pieces"] for r in plan["Store A"][0] if r["hour"] == 15)
        self.assertEqual(noon(quiet), 12)
        self.assertEqual(noon(busy), 30)
        self.assertEqual(three(quiet), three(busy))   # only the changed hours move
        self.assertTrue(all(n % p.BATCH_STEP == 0 for r in busy["Store A"][0] for _, n in r["batches"]))

    def test_every_plan_respects_kitchen_rules_and_weekday_mapping(self):
        start = date(2026, 9, 7)  # a Monday
        rows = []
        for d in range(42):
            day = start + p.timedelta(days=d)
            for loc, scale in (("Store A", 1.0), ("Store B", 0.6)):
                for hour in range(11, 22):
                    base = {12: 30, 13: 22, 18: 28}.get(hour, 9)
                    rows.append((day.isoformat(), loc, f"{hour}:00", round(base * scale * (1.5 if day.weekday() == 5 else 1))))
        plan = p.build_plan(p.load_sales(csv_rows(rows)), p.SERVICE_LEVEL)
        self.assertEqual(sum(len(days) for days in plan.values()), 14)
        for loc, days in plan.items():
            totals = {wd: sum(r["pieces"] for r in rows_) for wd, rows_ in days.items()}
            self.assertEqual(max(totals, key=totals.get), 5)          # Saturday spike lands on Saturday
            for rows_ in days.values():
                for r in rows_:
                    self.assertEqual(r["pieces"] % p.BATCH_STEP, 0)
                    self.assertTrue(r["extra"] % p.BATCH_STEP == 0 and 0 < r["extra"] <= p.MAX_BATCH)
                    self.assertGreaterEqual(r["low_mark"], 1)
                    for i, (time, n) in enumerate(r["batches"]):
                        h, m = map(int, time.split(":"))
                        offset = i * 60 // len(r["batches"])
                        self.assertEqual(h * 60 + m, r["hour"] * 60 + offset - p.COOK_MINUTES)
                        self.assertTrue(n % p.BATCH_STEP == 0 and n <= p.MAX_BATCH)
        self.assertGreater(sum(r["pieces"] for r in plan["Store A"][0]), sum(r["pieces"] for r in plan["Store B"][0]))

    def test_new_stores_in_export_appear_in_plan(self):
        plan = p.build_plan(p.load_sales(self.export(lunch=12)), p.SERVICE_LEVEL)
        self.assertEqual(sorted(plan), ["Store A", "Store B"])


class DataQualityTests(unittest.TestCase):
    def test_headers_are_case_insensitive(self):
        text = "Date,Location,Hour,Fried_Chicken_Pieces_Sold\n2026-10-12,A,11:00,4\n"
        self.assertEqual(p.load_sales(text), {("A", date(2026, 10, 12)): {11: 4}})

    def test_warnings_for_short_history_and_gaps(self):
        sales = {("A", date(2026, 10, 1)): {11: 1}, ("A", date(2026, 10, 3)): {11: 1}}
        notes = " ".join(p.data_warnings(sales))
        self.assertIn("only 3 days", notes)
        self.assertIn("1 day(s) missing", notes)


class BacktestTests(unittest.TestCase):
    def test_no_leakage_test_week_does_not_change_its_own_plan(self):
        """Changing sales inside the last test week must not change the plan
        that week is scored against, only the score."""
        base = {}
        start = date(2026, 8, 3)
        for d in range(35):
            day = start + p.timedelta(days=d)
            base[("A", day)] = {h: 10 for h in range(11, 21)}
        spiked = {k: dict(v) for k, v in base.items()}
        last_week = sorted(k for k in spiked)[-7:]
        for k in last_week:
            spiked[k] = {h: 20 for h in range(11, 21)}
        a = p.backtest(base, 0.75, 90, test_weeks=1)["A"]
        b = p.backtest(spiked, 0.75, 90, test_weeks=1)["A"]
        # Scheduled drops are fixed in advance; only reactive extra batches may differ.
        self.assertEqual(a["plan_cooked"] - a["plan_extra"], b["plan_cooked"] - b["plan_extra"])
        self.assertGreater(b["plan_short"], a["plan_short"])

    def test_both_schedules_face_the_same_demand(self):
        sales = {("A", date(2026, 8, 3) + p.timedelta(days=d)): {h: 10 for h in range(11, 22)}
                 for d in range(28)}
        r = p.backtest(sales, 0.75, 90, test_weeks=1)["A"]
        self.assertAlmostEqual(r["plan_cooked"] - r["plan_waste"] + r["plan_short"], r["demand"])
        self.assertEqual(r["base_cooked"] - r["base_waste"] + r["base_short"], r["demand"])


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
        plan = p.build_plan(self.sales, p.SERVICE_LEVEL)
        self.assertEqual(set(plan), {"Fishtown", "Northern Liberties"})
        for days in plan.values():
            self.assertEqual(set(days), set(range(7)))
            for rows in days.values():
                self.assertEqual([r["hour"] for r in rows], list(range(11, 22)))
                for r in rows:
                    self.assertEqual(sum(n for _, n in r["batches"]), r["pieces"])
                    self.assertTrue(all(n <= p.MAX_BATCH for _, n in r["batches"]))

    def test_backtest_beats_fixed_schedule_on_waste(self):
        results = p.backtest(self.sales, p.SERVICE_LEVEL, p.HOLD_MINUTES)
        for r in results.values():
            self.assertEqual(r["days"], 28)
            self.assertLess(r["plan_waste"], r["base_waste"])
            self.assertLess(r["plan_short"], r["base_short"])
            self.assertLess(r["plan_lunch_out_days"], r["base_lunch_out_days"])


if __name__ == "__main__":
    unittest.main()
