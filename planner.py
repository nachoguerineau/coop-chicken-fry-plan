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
COOK_MINUTES = 12       # drop this many minutes before the hour it is needed
HOLD_MINUTES = 90       # max time under the heat lamp (confirmed by the owner)
HISTORY_WEEKS = 8       # weeks of history used for the plan

# Current fixed schedule: 24 pieces at the top of every hour, 11:00-20:00.
# Used to spot hours that sold out (sales then understate demand) and as the
# baseline the new plan is compared against.
BASELINE_HOURS = tuple(range(11, 21))
BASELINE_BATCH = 24


class DataError(ValueError):
    """Input file problem, with a message a non-developer can act on."""


def load_sales(text):
    """Parse CSV text into {(location, date): {hour: pieces_sold}}.

    Hours missing for a store-day that has other rows count as 0 sold
    (POS exports often omit hours with no sales).
    """
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    columns = [c.strip() for c in (reader.fieldnames or [])]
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


def _parse_hour(value):
    """Accept '11:00', '11', '11:00:00'; return the hour as an int."""
    parts = value.split(":")
    if not parts[0].isdigit() or any(p not in ("00", "0") for p in parts[1:]):
        raise ValueError(f"hour '{value}' is not an hour like 11:00")
    hour = int(parts[0])
    if not 0 <= hour <= 23:
        raise ValueError(f"hour '{value}' is out of range")
    return hour


def sold_out_hours(day_sales):
    """Hours that ended with no chicken left under the fixed baseline schedule."""
    stock, out = 0, set()
    for hour in sorted(day_sales):
        if hour in BASELINE_HOURS:
            stock += BASELINE_BATCH
        stock -= day_sales[hour]
        if stock <= 0:
            out.add(hour)
            stock = 0
    return out


def recent_history(sales, weeks=HISTORY_WEEKS):
    """Keep only the last `weeks` weeks before the latest date in the file."""
    last = max(day for _, day in sales)
    first = last - timedelta(days=7 * weeks - 1)
    return {key: v for key, v in sales.items() if key[1] >= first}


def quantile(values, q):
    """Linear-interpolated quantile of a non-empty list."""
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    low = math.floor(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def demand_profile(sales, q):
    """{(location, weekday): {hour: (target, typical)}} from history.

    target: the q-quantile of pieces sold in that slot (what to have ready).
    typical: the median (expected sales, used to estimate leftovers).
    Sold-out hours only show a lower bound on demand, so they are raised to
    the median of non-sold-out days in the same slot.
    """
    observed = defaultdict(list)
    for (location, day), day_sales in sales.items():
        out = sold_out_hours(day_sales)
        for hour, sold in day_sales.items():
            observed[(location, day.weekday(), hour)].append((sold, hour in out))

    profile = defaultdict(dict)
    for (location, weekday, hour), obs in observed.items():
        clean = [s for s, censored in obs if not censored]
        typical = quantile(clean, 0.5) if clean else max(s for s, _ in obs)
        values = [max(s, typical) if censored else s for s, censored in obs]
        profile[(location, weekday)][hour] = (quantile(values, q), quantile(values, 0.5))
    return dict(profile)


def ready_slots(hour, pieces):
    """[(slot, pieces)] for one hour's cook. Slots are half hours (hour * 2):
    the first batch is ready on the hour, a second one at half past."""
    batches = split_batches(pieces)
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


def simulate(cooks, demand, hold_minutes):
    """Run one store-day in half-hour steps, demand split evenly per half hour.

    cooks/demand: {hour: pieces}. A piece is discarded `hold_minutes` after
    it is ready. Returns (waste, shortfall, short_hours).
    """
    lots, waste, short, short_hours = [], 0.0, 0.0, 0
    for hour in sorted(set(cooks) | set(demand)):
        ready = ready_slots(hour, cooks.get(hour, 0))
        hour_short = 0.0
        for slot in (hour * 2, hour * 2 + 1):
            lots += [[s, n] for s, n in ready if s == slot]
            lots, expired, unmet = serve(lots, slot, demand.get(hour, 0) / 2, hold_minutes)
            waste += expired
            hour_short += unmet
        short += hour_short
        short_hours += hour_short > 0
    waste += sum(n for _, n in lots)
    return waste, short, short_hours


def hourly_cooks(slots, hold_minutes):
    """Pieces to cook per hour for one store-day: top up to the hour's target,
    counting chicken expected to still be good from earlier hours."""
    cooks, lots = {}, []
    for hour in sorted(slots):
        target, typical = slots[hour]
        usable = [[s, n] for s, n in lots if s > hour * 2 - hold_minutes // 30]
        cooks[hour] = max(0, math.ceil(target - sum(n for _, n in usable)))
        ready = ready_slots(hour, cooks[hour])
        for slot in (hour * 2, hour * 2 + 1):
            lots += [[s, n] for s, n in ready if s == slot]
            lots, _, _ = serve(lots, slot, typical / 2, hold_minutes)
    return cooks


def split_batches(pieces):
    """Split pieces into the fewest batches of at most MAX_BATCH, as even as possible."""
    if pieces <= 0:
        return []
    count = math.ceil(pieces / MAX_BATCH)
    base, extra = divmod(pieces, count)
    return [base + 1] * extra + [base] * (count - extra)


def drop_time(hour, batch_index, batch_count):
    """Clock time to drop a batch so it is ready for its slot within the hour."""
    ready = hour * 60 + batch_index * 60 // batch_count
    minutes = ready - COOK_MINUTES
    return f"{minutes // 60}:{minutes % 60:02d}"


def build_plan(sales, q, hold_minutes):
    """{location: {weekday: [{'hour', 'pieces', 'batches': [(time, pieces)]}]}}."""
    plan = defaultdict(dict)
    for (location, weekday), slots in sorted(demand_profile(recent_history(sales), q).items()):
        rows = []
        for hour, pieces in hourly_cooks(slots, hold_minutes).items():
            batches = split_batches(pieces)
            rows.append({
                "hour": hour,
                "pieces": pieces,
                "batches": [(drop_time(hour, i, len(batches)), n) for i, n in enumerate(batches)],
            })
        plan[location][weekday] = rows
    return dict(plan)


def backtest(sales, q, hold_minutes, test_days=14):
    """Plan from earlier data, score it on the last `test_days` days.

    Returns per-location totals for the plan and the current fixed schedule
    (24/hour 11:00-20:00, held until close, which is what the waste log shows:
    discarded = 240 - sold). Sold-out hours in the test period understate
    demand, so plan shortfalls are a lower bound.
    """
    last = max(day for _, day in sales)
    split = last - timedelta(days=test_days - 1)
    train = {k: v for k, v in sales.items() if k[1] < split}
    test = {k: v for k, v in sales.items() if k[1] >= split}
    if len({d for _, d in train}) < 7 or not test:
        raise DataError(f"Need at least {test_days + 7} days of data to test the plan.")
    profile = demand_profile(recent_history(train), q)

    keys = ("days", "sold", "plan_cooked", "plan_waste", "plan_short", "plan_short_hours",
            "base_cooked", "base_waste", "base_soldout_days")
    results = defaultdict(lambda: dict.fromkeys(keys, 0))
    for (location, day), day_sales in test.items():
        r = results[location]
        cooks = hourly_cooks(profile.get((location, day.weekday()), {}), hold_minutes)
        waste, short, short_hours = simulate(cooks, day_sales, hold_minutes)
        base_cooked = BASELINE_BATCH * len(BASELINE_HOURS)
        r["days"] += 1
        r["sold"] += sum(day_sales.values())
        r["plan_cooked"] += sum(cooks.values())
        r["plan_waste"] += waste
        r["plan_short"] += short
        r["plan_short_hours"] += short_hours
        r["base_cooked"] += base_cooked
        r["base_waste"] += base_cooked - sum(day_sales.values())
        r["base_soldout_days"] += bool(sold_out_hours(day_sales) & {12, 13})
    return dict(results)
