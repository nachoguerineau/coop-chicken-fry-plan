"""Write SYNTHETIC Toast-style hourly sales files for trying the tool.

    python3 make_sample_data.py

Creates, in ./sample_data/ (not real customer data; stores are fictional):
  synthetic_8_weeks.csv          8 weeks of hourly sales for two sample stores
  synthetic_12_weeks_busier.csv  the same plus 4 more weeks in which lunch got
                                 40% busier, to see the plan change after an upload
"""

import csv
import random
from datetime import date, timedelta
from pathlib import Path

STORES = {"Sample Store North": 1.0, "Sample Store South": 0.75}
HOURLY = {11: 13, 12: 29, 13: 23, 14: 12, 15: 9, 16: 10, 17: 23, 18: 30, 19: 24, 20: 16, 21: 4}
WEEKDAY = (0.85, 0.85, 0.9, 1.0, 1.1, 1.15, 1.05)   # Monday .. Sunday
START = date(2026, 8, 24)                            # a Monday


def rows(weeks, busier_from_week=None, seed=7):
    rng = random.Random(seed)
    for offset in range(7 * weeks):
        day = START + timedelta(days=offset)
        lunch_boost = 1.4 if busier_from_week and offset >= 7 * (busier_from_week - 1) else 1.0
        for store, size in STORES.items():
            for hour, base in HOURLY.items():
                mean = base * size * WEEKDAY[day.weekday()] * (lunch_boost if hour in (12, 13) else 1.0)
                yield day.isoformat(), store, f"{hour}:00", max(0, round(rng.gauss(mean, mean * 0.15)))


def write(path, data):
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["date", "location", "hour", "fried_chicken_pieces_sold"])
        writer.writerows(data)


def main():
    out = Path("sample_data")
    out.mkdir(exist_ok=True)
    write(out / "synthetic_8_weeks.csv", rows(8))
    write(out / "synthetic_12_weeks_busier.csv", rows(12, busier_from_week=9))
    print(f"Wrote SYNTHETIC sample files to {out.resolve()}")


if __name__ == "__main__":
    main()
