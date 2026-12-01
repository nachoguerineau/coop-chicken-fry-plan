# Coop Chicken fry plan

A small local web tool that tells the fry station **how many pieces of chicken to drop, and when**, for each store and day of the week. It replaces the fixed schedule of 24 pieces every hour, which throws out a lot of chicken in the afternoon and evening but runs out at lunch.

It reads the Toast hourly sales export, so next week's export can be loaded with one click and the plan updates immediately.

## Run it on your computer

### Requirements
- **Python 3.9 or newer** (`python3 --version`). Only portable standard-library code (tested on Linux; on Windows, type `python` instead of `python3` if that is how Python is installed).
- **No other dependencies:** only the Python standard library. Nothing to `pip install`, no accounts, keys, servers or internet connection.
- Any modern browser.

### 1. Get the code
```
git clone https://github.com/nachoguerineau/coop-chicken-fry-plan.git
cd coop-chicken-fry-plan
```

### 2. Try it straight away with synthetic data (optional)
```
python3 make_sample_data.py
python3 app.py --data sample_data/synthetic_8_weeks.csv
```
`make_sample_data.py` writes two **synthetic** files to `sample_data/` (fictional stores "Sample Store North/South"; not customer data):
- `synthetic_8_weeks.csv`: 8 weeks of hourly sales.
- `synthetic_12_weeks_busier.csv`: the same plus 4 weeks in which lunch got 40% busier. Upload it (step 5) and the lunch drops go up (Sample Store North: 396 to 546 lunch pieces a week) while quiet hours stay put.

### 3. Run it on the assessment data
The tool needs one file from the supplied datasets: **`toast_hourly_sales.csv`** (columns `date, location, hour, fried_chicken_pieces_sold`; stores Fishtown and Northern Liberties).
> In the supplied download this file is in the folder named `greenhouse_bowls/`: the Coop Chicken and Greenhouse Bowls folder names are swapped. The file contents identify it.

Put it anywhere (for example a `data/` folder inside the repo, which git ignores) and start the app pointing at it:
```
python3 app.py --data path/to/toast_hourly_sales.csv
```
You should see: `Coop Chicken fry plan running at http://127.0.0.1:8765  (Ctrl+C to stop)`.
(You can also start with just `python3 app.py` and upload the file in the browser, step 5.)

Options: `--port 8000` to use another port; `--plan-start YYYY-MM-DD` once the kitchen has switched to the plan (see "After the switch"). The app only listens on `127.0.0.1`, your own computer.

### 4. Open it in your browser
- Kitchen view: **http://127.0.0.1:8765**
- Owner dashboard: **http://127.0.0.1:8765/owner**

Stop the app with `Ctrl+C` in the terminal.

### 5. Load next week's export
Each week, export the same Toast hourly report (all history you want included, e.g. the last 8+ weeks) and, on the **Owner** page, under **Data & settings**, click **Load Toast hourly export (CSV)** and choose the file. The file is checked first: if anything is wrong (missing column, bad value, duplicate row) the page says exactly what and on which line, and keeps the previous plan. Otherwise every recommendation, chart and figure is recalculated from the new file immediately. Column names are not case sensitive, extra columns are ignored, and hours with no sales may be left out. (Restarting with `--data newfile.csv` does the same.)

### 6. Run the tests
```
python3 -m unittest -v
```
All tests use built-in synthetic data. Three extra checks run against the assessment file only if it is at `data/coop_chicken/toast_hourly_sales.csv`; otherwise they are skipped.

## What you will see

Two views, switched at the top right.

**Kitchen** (`/`, for the fry station, built for a two-second glance)
- Pick the store and the day (big touch targets). The page opens on **today's weekday in the stores' timezone** (America/New_York, daylight saving handled), marked with a dot.
- One dominant panel: **Start** time, **Fry** N pieces, **Ready** time. A green **LIVE** label means it follows the store clock: it moves to the next drop and counts down ("in 12 min", refreshed every 30 s), shows the first drop before opening and "done for today" after the last one, and rolls over at midnight. Any other day is a grey **PREVIEW** of that day's plan.
- One amber **"If low"** line for the current hour: *fewer than N in the warmer? Fry 6 more now.*
- A compact schedule below: Start / Fry / Ready, one row per drop. Past drops are greyed and the next one is highlighted.
- All quantities come in standard baskets (multiples of 6 by default), at most 24 per load.
- **Print** gives a one-page sheet: store, day, the schedule and the rules.
- Layouts: phone = panel then schedule, stacked; tablet = larger type and touch rows; desktop = sticky panel beside the schedule.

**Owner** (`/owner`)
- KPI cards: thrown out per week, customers short per week, days out at lunch, and projected saving per year, each against today's schedule.
- Charts: pieces thrown out per week by store (now vs plan), and pieces cooked per hour for any store and day (plan bars vs today's 24-per-hour line). Hover for values.
- **Batch standard** comparison: today's schedule vs baskets of 6, baskets of 8 and any size (waste, customers short, lunch sell-outs, fryer loads, savings).
- Store-by-store table (including fryer loads), sensitivity table (coverage and cost per piece), and facts vs assumptions.
- **Data & settings:** load a new export, set the cost per piece, choose the batch standard, and set "Kitchen started this plan on" (see "After the switch" below; also `--plan-start YYYY-MM-DD`).

**Loading next week's export:** see step 5 above. On the Owner view, use "Load Toast hourly export (CSV)" under Data & settings (or start the app with `--data`). The file is checked first; if something is wrong (missing column, bad value, duplicate row) the page says exactly what and on which line, and keeps the previous plan. Column names are not case sensitive, extra columns are ignored, and hours with no sales may be left out of the file.

## How the plan is made

1. **Data:** pieces sold per store, date and hour. The last 8 weeks are used, separately for each store, weekday and hour.
2. **Sell-outs:** sales in an hour that ran out only show a minimum for real demand. Under the old schedule the running stock is rebuilt (24 pieces at the top of each hour, 11 AM to 8 PM) to find those hours.
3. **Demand per hour:** the 60th percentile of demand for that store, weekday and hour (a slightly busier than typical hour). Sold-out hours are handled with a Kaplan-Meier estimate, the standard method for "at least this many" data, so they push the estimate up instead of being read as quiet hours.
4. **Drops in standard baskets:** each hour's target is rounded to the nearest multiple of 6 and fried in loads of at most 24 (a second load is ready at half past), dropped 12 minutes before it is needed. Leftovers are sold first and thrown out at 90 minutes.
5. **"If low" rule (covers spikes):** N = what sells during one 12-minute cook. If the warmer has fewer than N pieces, the kitchen fries one more basket of 6 (two at the busiest hours) straight away. Only one extra at a time; if a load is due at the same time the extra shares the fryer with it, never above 24. On a normal day it rarely fires; on a busy day it adds chicken before the warmer is empty.
6. **Why 60%:** tested from 50% to 85% with the "if low" rule in place. Going higher saves few short pieces for a lot more waste; going lower wastes less but leaves more customers waiting. 60% is a judgement call between the two, since running out at lunch is the owner's other main complaint. The owner view shows 50% and 75% alongside.

### Batch standard: baskets of 6 (our recommendation, not an owner constraint)

Frying "13" or "2" pieces is not how a kitchen works. Standard baskets make every drop and every extra a size staff can learn. Tested on the same 4 weeks (per week, both stores):

| Schedule | Thrown out | Customers short | Days out at lunch (of 56) | Fryer loads / store / day | Saving / yr at $1 |
|---|---|---|---|---|---|
| Today: 24 every hour | 693 | 53 | 20 | 10.0 | - |
| **Baskets of 6** | **342** | **12** | 4 | 13.2 | **$18.2k** |
| Baskets of 8 | 403 | 28 | 2 | 13.0 | $15.1k |
| Any size | 266 | 14 | 1 | 14.0 | $22.2k |

Baskets of 6 beat baskets of 8 on waste and on customers left short, for almost the same number of fryer loads; 8 forces bigger extras and coarser rounding. Compared with "any size", baskets of 6 give up about $4k a year for a process staff can follow. All plans use about 3 more fryer loads per store per day than today: that is the labour cost of cooking to demand. The standard is a setting on the owner page.

### After the switch: how forecasts keep learning

Once the kitchen follows this plan instead of 24 every hour, the sales file alone no longer says when the warmer ran empty. Set **"Kitchen started using this plan on"** to the switch date: for every week from that date, the tool rebuilds the plan it gave the kitchen that week (using only the data before it) and judges sell-outs against that plan, not the old schedule. Hours that sold everything the plan supplied are treated as "demand was at least this much", so the next plan goes up instead of copying a capped number.

### How it was tested

- **Walk-forward backtest:** each of the last 4 weeks is planned using only the weeks before it (no peeking at the week being tested). The plan (with the "if low" rule) and the current schedule are run through the same half-hour simulation, with the same demand and the same 90-minute hold. Sold-out hours in the test weeks get the typical demand learned from earlier weeks, so both schedules face the same, fair demand.
- **Stress tests** (the same 4 weeks with demand scaled; sales as recorded, no sell-out correction; totals for both stores, 4 weeks):

  | Scenario | Old schedule: short / thrown out | Plan (baskets of 6) without "if low" | Plan with "if low" |
  |---|---|---|---|
  | Normal | 114 / 2,774 | 162 / 890 | 50 / 1,431 |
  | Busy day +30% | 1,840 / 1,265 | 2,623 / 115 | 648 / 600 |
  | Lunch rush +50% | 1,222 / 2,417 | 1,378 / 641 | 525 / 1,223 |
  | Slow day -30% | 68 / 5,961 | 4 / 3,965 | 4 / 4,037 |

  Without the "if low" rule a lean plan runs short more than the old schedule; with it, it runs short far less than the old schedule in every scenario and throws out less in every scenario (about half as much on normal and busy days). The rule costs some waste on normal days, which is the price of not running out.
- **Unit tests (36)** cover CSV parsing and validation, the Kaplan-Meier estimate, batching and drop times, the hold-time simulation (cooked + extra = sold + thrown out, nothing lost), the "if low" rule, basket rounding and fryer capacity, plans after the switch date, that a new export (synthetic) changes the plan only where demand changed, that every store-weekday plan keeps baskets, load sizes, drop times and weekday mapping right, and that changing a test week's sales does not change the drops planned for it.
- **End to end:** loading a new export through the page (including different header capitalisation and omitted zero hours), a broken file (rejected with the line number, previous plan kept), a one-week file (warnings, no crash), and the print layout.

### Results on the supplied data (baskets of 6, last 4 weeks, per week)

| | Current schedule | This plan |
|---|---|---|
| Pieces thrown out (both stores) | 693 | 342 |
| Pieces short for customers | 53 | 12 |
| Days out at lunch (of 56 store-days over 4 weeks) | 20 | 4 |
| Fryer loads per store per day | 10 | 13.2 |

About **350 fewer pieces thrown out a week (about 147 lb)**, roughly **$18k a year at an assumed $1 per piece**, with about three quarters fewer pieces short. By store: Fishtown $3.9k, Northern Liberties $14.3k a year (Northern Liberties over-cooks most today). Every plan is specific to the store, weekday and hour, and the page recalculates all of this from whatever file is loaded and whatever settings are chosen.

## Assumptions

- **Confirmed by the owner:** batches of up to 24 pieces, about 12 minutes to cook, cooked chicken held 90 minutes then thrown out, current schedule 24 pieces every hour from 11 AM to 8 PM, both stores.
- **Estimated:** demand in hours that sold out; sales spread evenly within each half hour.
- **Proposed by us (not confirmed by the owner):** baskets of 6 as the operating standard.
- **Assumed:** both stores run on America/New_York time (Philadelphia); one setting (`STORE_TZ` in `app.py`).
- **Assumed:** next week looks like the last 8 weeks for the same weekday and hour; cost per piece $1.00 (editable); the kitchen follows the drop times and the "if low" rule; 0.42 lb per piece (from the supplied waste file).
- The supplied "waste log" is exactly 240 cooked minus pieces sold on every day, so it is a calculation, not a record of what was thrown out. The tool does not need it.

## Limitations

- **After the switch, sell-outs are inferred from the plan, assuming the kitchen followed it.** If the kitchen deviates a lot, a simple log of actual drops (or "ran out at" times) would make this exact. That is the next step.
- Lost sales are counted in pieces, not dollars: there are no menu prices in the data.
- The 60% coverage level is a judgement call (see above), not an optimum, because the value of a lost sale is unknown.
- No special handling for holidays, events or weather. A week with a one-off event will push the next weeks' plan up a little until it rolls out of the 8-week window.
- Small last drops (1-3 pieces around 8:48 PM) are kept as calculated; a kitchen may prefer to fold them into the previous drop.

## Project layout

```
app.py               local web app: kitchen view and owner dashboard (standard library http.server)
planner.py           data loading, validation, demand estimate, batching, simulation, backtest
static/app.css       stylesheet
make_sample_data.py  writes synthetic sample exports to sample_data/
tests/               unit tests (python3 -m unittest)
```
