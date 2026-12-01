"""Hourly fried chicken cook plan for Coop Chicken.

Reads a Toast hourly export (date, location, hour, fried_chicken_pieces_sold),
estimates demand per store, weekday and hour, and turns it into fry-station
drops of at most MAX_BATCH pieces. Pure functions, standard library only.
"""

import csv
import io
import math
from collections import defaultdict
from datetime import date, timedelta

REQUIRED_COLUMNS = ("date", "location", "hour", "fried_chicken_pieces_sold")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

MAX_BATCH = 24          # pieces per fryer batch (confirmed by the owner)
BATCH_STEP = 6          # recommended standard: batches in multiples of 6 (not an owner constraint)
COOK_MINUTES = 12       # drop this many minutes before the hour it is needed
HOLD_MINUTES = 90       # max time under the heat lamp (confirmed by the owner)
SERVICE_LEVEL = 0.6     # plan for a slightly busier than typical hour; spikes are covered by the extra-batch rule (see README)
HISTORY_WEEKS = 8       # weeks of history used for the plan

# Current fixed schedule: 24 pieces at the top of every hour, 11:00-20:00.
# Used to spot hours that sold out (sales then understate demand) and as the
# baseline the new plan is compared against.
BASELINE_HOURS = tuple(range(11, 21))
BASELINE_BATCH = 24
LUNCH_HOURS = (12, 13)


class DataError(ValueError):
    """Input file problem, with a message a non-developer can act on."""


def load_sales(text):
    """Parse CSV text into {(location, date): {hour: pieces_sold}}.

    Hours missing for a store-day that has other rows count as 0 sold
    (POS exports often omit hours with no sales).
    """
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    reader.fieldnames = [c.strip().lower() for c in (reader.fieldnames or [])]
    columns = reader.fieldnames
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    if missing:
        raise DataError(
            "This file is missing the column(s): " + ", ".join(missing)
            + ". Expected the Toast hourly export with columns: "
            + ", ".join(REQUIRED_COLUMNS) + "."
        )

    sales = defaultdict(dict)
    errors = []
    for line_no, raw in enumerate(reader, start=2):
        row = {k.strip(): (v or "").strip() for k, v in raw.items() if k}
        if not any(row.values()):
            continue
        try:
            day = date.fromisoformat(row["date"])
            location = row["location"]
            if not location:
                raise ValueError("empty location")
            hour = _parse_hour(row["hour"])
            sold = int(row["fried_chicken_pieces_sold"])
            if sold < 0:
                raise ValueError("negative pieces sold")
        except ValueError as exc:
            errors.append(f"line {line_no}: {exc}")
            continue
        if hour in sales[(location, day)]:
            errors.append(f"line {line_no}: duplicate row for {location} {day} {hour}:00")
            continue
        sales[(location, day)][hour] = sold

    if errors:
        shown = "; ".join(errors[:5])
        more = f" (and {len(errors) - 5} more)" if len(errors) > 5 else ""
        raise DataError(f"{len(errors)} row(s) could not be read: {shown}{more}.")
    if not sales:
        raise DataError("The file has no data rows.")

    hours = sorted({h for day_sales in sales.values() for h in day_sales})
    for day_sales in sales.values():
        for h in hours:
            day_sales.setdefault(h, 0)
    return dict(sales)


def data_warnings(sales):
    """Plain-language notes on gaps or thin history, per store."""
    notes = []
    for location in sorted({loc for loc, _ in sales}):
        days = sorted(day for loc, day in sales if loc == location)
        span = (days[-1] - days[0]).days + 1
        if span < 7 * 4:
            notes.append(f"{location}: only {span} days of history; the plan gets more reliable with 4+ weeks.")
        if len(days) < span:
            notes.append(f"{location}: {span - len(days)} day(s) missing between {days[0]} and {days[-1]}.")
    last = max(day for _, day in sales)
    stale = [loc for loc in sorted({loc for loc, _ in sales})
             if max(day for l, day in sales if l == loc) < last]
    if stale:
        notes.append("No data for the latest week at: " + ", ".join(stale) + ".")
    return notes


def _parse_hour(value):
    """Accept '11:00', '11', '11:00:00'; return the hour as an int."""
    parts = value.split(":")
    if not parts[0].isdigit() or any(p not in ("00", "0") for p in parts[1:]):
        raise ValueError(f"hour '{value}' is not an hour like 11:00")
    hour = int(parts[0])
    if not 0 <= hour <= 23:
        raise ValueError(f"hour '{value}' is out of range")
    return hour


def sold_out_hours(day_sales, cooks=None, step=1):
    """Hours that ended with no chicken left (sales there understate demand).

    cooks=None means the old fixed schedule (24 at the top of each hour,
    11:00-20:00). Otherwise `cooks` is what the kitchen was told to cook that
    day, replayed with the 90-minute hold; an hour also counts as sold out if
    sales exceeded what the plan supplied (the kitchen must have dropped extra).
    """
    out = set()
    if cooks is None:
        stock = 0
        for hour in sorted(day_sales):
            if hour in BASELINE_HOURS:
                stock += BASELINE_BATCH
            stock -= day_sales[hour]
            if stock <= 0:
                out.add(hour)
                stock = 0
        return out
    lots = []
    for hour in sorted(day_sales):
        ready = ready_slots(hour, cooks.get(hour, 0), step)
        unmet = 0.0
        for slot in (hour * 2, hour * 2 + 1):
            lots += [[s, n] for s, n in ready if s == slot]
            lots, _, short = serve(lots, slot, day_sales[hour] / 2, HOLD_MINUTES)
            unmet += short
        if unmet > 0 or sum(n for _, n in lots) < 1:
            out.add(hour)
    return out


def sell_outs(sales, q, plan_start=None, step=BATCH_STEP):
    """{(location, date): sold-out hours} for every store-day.

    Before `plan_start` the kitchen cooked the fixed schedule. From
    `plan_start` on it followed this tool, so each week's sell-outs are
    rebuilt from the plan made with only the data before that week.
    """
    flags = {key: sold_out_hours(v) for key, v in sales.items()
             if plan_start is None or key[1] < plan_start}
    if plan_start is None:
        return flags
    last = max(day for _, day in sales)
    week_start = plan_start
    while week_start <= last:
        week = [k for k in sales if week_start <= k[1] < week_start + timedelta(days=7)]
        history = {k: v for k, v in sales.items() if k[1] < week_start}
        profile = demand_profile(recent_history(history), q, flags) if history else {}
        for key in week:
            slots = profile.get((key[0], key[1].weekday()))
            flags[key] = sold_out_hours(sales[key], hourly_cooks(slots, step) if slots else None, step)
        week_start += timedelta(days=7)
    return flags


def recent_history(sales, weeks=HISTORY_WEEKS):
    """Keep only the last `weeks` weeks before the latest date in the file."""
    last = max(day for _, day in sales)
    first = last - timedelta(days=7 * weeks - 1)
    return {key: v for key, v in sales.items() if key[1] >= first}


def km_quantile(observations, q):
    """q-quantile of demand from (pieces_sold, sold_out) observations.

    Kaplan-Meier estimate: a sold-out hour means demand was *at least* what
    was sold, so it counts as a lower bound instead of a measurement. If the
    quantile lies above every measured value (heavy selling out), the largest
    observation is returned, which is still only a lower bound.
    """
    ordered = sorted(observations)
    at_risk, survival = len(ordered), 1.0
    i = 0
    while i < len(ordered):
        value = ordered[i][0]
        tied = [censored for v, censored in ordered[i:] if v == value]
        events = tied.count(False)
        if events:
            survival *= 1 - events / at_risk
            if 1 - survival >= q - 1e-9:
                return value
        at_risk -= len(tied)
        i += len(tied)
    return ordered[-1][0]


def demand_profile(sales, q, flags=None):
    """{(location, weekday): {hour: (target, typical)}} from history.

    target: pieces to have ready to cover the hour on q of days.
    typical: median demand, used by the backtest to fill in sold-out hours.
    """
    observed = defaultdict(list)
    if flags is None:
        flags = sell_outs(sales, q)
    for (location, day), day_sales in sales.items():
        out = flags[(location, day)]
        for hour, sold in day_sales.items():
            observed[(location, day.weekday(), hour)].append((sold, hour in out))

    profile = defaultdict(dict)
    for (location, weekday, hour), obs in observed.items():
        profile[(location, weekday)][hour] = (km_quantile(obs, q), km_quantile(obs, 0.5))
    return dict(profile)


def ready_slots(hour, pieces, step=1):
    """[(slot, pieces)] for one hour's cook. Slots are half hours (hour * 2):
    the first batch is ready on the hour, a second one at half past."""
    batches = split_batches(pieces, step)
    return [(hour * 2 + i * 2 // len(batches), n) for i, n in enumerate(batches)]


def serve(lots, slot, need, hold_minutes):
    """Drop expired lots, then sell `need` pieces oldest-first.
    Returns (remaining lots, expired pieces, unmet demand)."""
    hold_slots = hold_minutes // 30
    expired = sum(n for s, n in lots if s <= slot - hold_slots)
    lots = [[s, n] for s, n in lots if s > slot - hold_slots]
    for lot in lots:
        used = min(lot[1], need)
        lot[1] -= used
        need -= used
    return [lot for lot in lots if lot[1] > 0], expired, need


def simulate(cooks, demand, hold_minutes, top_up=None, step=1):
    """Run one store-day in half-hour steps, demand split evenly per half hour.

    cooks/demand: {hour: pieces}. A piece is discarded `hold_minutes` after
    it is ready. top_up: {hour: (low_mark, extra)}: whenever fewer than
    low_mark good pieces are left at a half-hour check and nothing extra is
    already frying, `extra` pieces are fried for the next half hour. If a
    scheduled load is due then, the extra shares the fryer with it, capped
    at MAX_BATCH in total.
    Returns (waste, shortfall, short_hours, ran_short_at_lunch, extra_fried, fryer_loads).
    """
    lots, waste, short, short_hours, lunch_out, extra_fried = [], 0.0, 0.0, 0, False, 0
    pending, loads = [], 0
    scheduled = {}
    for hour, pieces in cooks.items():
        for slot, n in ready_slots(hour, pieces, step):
            scheduled[slot] = scheduled.get(slot, 0) + n
            loads += 1
    for hour in sorted(set(cooks) | set(demand)):
        hour_short = 0.0
        for slot in (hour * 2, hour * 2 + 1):
            if scheduled.get(slot):
                lots.append([slot, scheduled[slot]])
            lots += [[s, n] for s, n in pending if s == slot]
            pending = [[s, n] for s, n in pending if s > slot]
            lots, expired, unmet = serve(lots, slot, demand.get(hour, 0) / 2, hold_minutes)
            waste += expired
            hour_short += unmet
            if top_up and hour in top_up and not pending:
                low_mark, extra = top_up[hour]
                room = MAX_BATCH - scheduled.get(slot + 1, 0)
                extra = min(extra, room // step * step)
                if sum(n for _, n in lots) < low_mark and extra > 0:
                    pending.append([slot + 1, extra])
                    extra_fried += extra
                    loads += 0 if scheduled.get(slot + 1) else 1
        short += hour_short
        short_hours += hour_short > 0
        lunch_out |= hour in LUNCH_HOURS and hour_short > 0
    waste += sum(n for _, n in lots) + sum(n for _, n in pending)
    return waste, short, short_hours, lunch_out, extra_fried, loads


def top_up_rule(slots, step=BATCH_STEP):
    """{hour: (low_mark, extra)}: if the warmer has fewer than low_mark pieces
    (what sells while a batch cooks), fry `extra` now: one standard basket,
    or two at the busiest hours (a quarter hour's sales, rounded up)."""
    return {hour: (max(1, math.ceil(target * COOK_MINUTES / 60)), step * max(1, math.ceil(target / 4 / step)))
            for hour, (target, _) in slots.items()}


def hourly_cooks(slots, step=BATCH_STEP):
    """Pieces to cook per hour for one store-day: the hour's target, rounded
    to the nearest multiple of `step` (standard basket sizes).

    Leftovers are deliberately not netted off: busy days tend to be busy all
    day, so the buffer cooked for one hour is usually sold, not carried over.
    (Netting off expected leftovers was tested and ran short more often than
    the current schedule.)
    """
    return {hour: step * math.floor(target / step + 0.5) for hour, (target, _) in sorted(slots.items())}


def split_batches(pieces, step=1):
    """Split pieces into the fewest fryer loads of at most MAX_BATCH, each a
    multiple of `step`, as even as possible."""
    if pieces <= 0:
        return []
    units, per_load = math.ceil(pieces / step), MAX_BATCH // step
    count = math.ceil(units / per_load)
    base, extra = divmod(units, count)
    return [step * (base + 1)] * extra + [step * base] * (count - extra)


def drop_time(hour, batch_index, batch_count):
    """Clock time to drop a batch so it is ready for its slot within the hour."""
    ready = hour * 60 + batch_index * 60 // batch_count
    minutes = ready - COOK_MINUTES
    return f"{minutes // 60}:{minutes % 60:02d}"


def build_plan(sales, q, plan_start=None, step=BATCH_STEP):
    """{location: {weekday: [{'hour', 'pieces', 'low_mark', 'extra', 'batches': [(time, pieces)]}]}}."""
    plan = defaultdict(dict)
    profile = demand_profile(recent_history(sales), q, sell_outs(sales, q, plan_start, step))
    for (location, weekday), slots in sorted(profile.items()):
        rows = []
        rule = top_up_rule(slots, step)
        for hour, pieces in hourly_cooks(slots, step).items():
            batches = split_batches(pieces, step)
            rows.append({
                "hour": hour,
                "pieces": pieces,
                "low_mark": rule[hour][0],
                "extra": rule[hour][1],
                "batches": [(drop_time(hour, i, len(batches)), n) for i, n in enumerate(batches)],
            })
        plan[location][weekday] = rows
    return dict(plan)


def baseline_cooks(hours):
    """The current fixed schedule for one store-day."""
    return {h: (BASELINE_BATCH if h in BASELINE_HOURS else 0) for h in hours}


def backtest(sales, q, hold_minutes, test_weeks=4, plan_start=None, step=BATCH_STEP):
    """Walk-forward test: each of the last `test_weeks` weeks is planned using
    only the data before it, then the plan and the current schedule are run
    through the same simulation against the same demand.

    Demand is pieces sold, except hours that sold out under the current
    schedule, where demand is raised to the typical (median) demand learned
    from the earlier weeks. That keeps both schedules on equal terms without
    using the test week to set its own plan.
    """
    last = max(day for _, day in sales)
    first = min(day for _, day in sales)
    keys = ("days", "demand", "plan_cooked", "plan_extra", "plan_loads", "base_loads", "plan_waste", "plan_short", "plan_short_hours",
            "plan_lunch_out_days", "base_cooked", "base_waste", "base_short",
            "base_short_hours", "base_lunch_out_days")
    results = defaultdict(lambda: dict.fromkeys(keys, 0))
    flags = sell_outs(sales, q, plan_start, step)
    for week in range(test_weeks, 0, -1):
        start = last - timedelta(days=7 * week - 1)
        train = {k: v for k, v in sales.items() if k[1] < start}
        if (start - first).days < 14:
            continue
        profile = demand_profile(recent_history(train), q, flags)
        for (location, day), day_sales in sales.items():
            if not start <= day < start + timedelta(days=7):
                continue
            slots = profile.get((location, day.weekday()))
            if not slots:
                continue
            out = flags[(location, day)]
            demand = {h: max(s, slots[h][1]) if h in out and h in slots else s
                      for h, s in day_sales.items()}
            r = results[location]
            r["days"] += 1
            r["demand"] += sum(demand.values())
            for name, cooks, rule in (("plan", hourly_cooks(slots, step), top_up_rule(slots, step)),
                                      ("base", baseline_cooks(day_sales), None)):
                waste, short, short_hours, lunch_out, extra, loads = simulate(
                    cooks, demand, hold_minutes, rule, step if name == "plan" else 1)
                r[name + "_loads"] += loads
                r[name + "_cooked"] += sum(cooks.values()) + extra
                if name == "plan":
                    r["plan_extra"] += extra
                r[name + "_waste"] += waste
                r[name + "_short"] += short
                r[name + "_short_hours"] += short_hours
                r[name + "_lunch_out_days"] += lunch_out
    if not results:
        raise DataError("Need at least three weeks of data to test the plan.")
    return dict(results)
