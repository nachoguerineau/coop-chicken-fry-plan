# Coop Chicken fry plan

A small local web tool that tells the fry station **how many pieces of chicken to drop, and when**, for each store and day of the week. It replaces the fixed schedule of 24 pieces every hour, which throws out a lot of chicken in the afternoon and evening but runs out at lunch.

It reads the Toast hourly sales export, so next week's export can be loaded with one click and the plan updates immediately.

## Run it on your computer

**Prerequisites:** Python 3.9 or newer. Nothing else: the tool uses only the Python standard library, so there is nothing to install. No accounts, keys or internet connection are needed.

1. Get the code:
   ```
   git clone https://github.com/nachoguerineau/coop-chicken-fry-plan.git
   cd coop-chicken-fry-plan
   ```
2. Find the Coop Chicken sales file among the supplied datasets: **`toast_hourly_sales.csv`**, the file with the columns `date, location, hour, fried_chicken_pieces_sold` (stores Fishtown and Northern Liberties).
   > Note: in the supplied download this file sits in the folder named `greenhouse_bowls/`. The folder names for Coop Chicken and Greenhouse Bowls are swapped; the file contents are what identify it.
3. Start the tool, pointing it at that file (or skip `--data` and upload the file in the browser instead):
   ```
   python3 app.py --data path/to/toast_hourly_sales.csv
   ```
   You should see: `Coop Chicken fry plan running at http://127.0.0.1:8765  (Ctrl+C to stop)`
4. Open **http://127.0.0.1:8765** in your browser (kitchen view). The owner dashboard is at **http://127.0.0.1:8765/owner**.
5. Stop it with `Ctrl+C`.

Options: `--port 8000` to use a different port. The server only listens on `127.0.0.1` (your own computer).

**Run the tests** (from the repo folder):
```
python3 -m unittest -v
```
The tests that use the real dataset run only if the file is at `data/coop_chicken/toast_hourly_sales.csv`; otherwise they are skipped and all other tests still run.

## What you will see

Two views, switched at the top right.

**Kitchen** (`/`, for the fry station)
- Pick the store and the day (big touch targets; today's weekday is marked with a dot, and the page opens on the next service day after the data).
- A dark **"Next drop"** card shows the next time and quantity. On today's weekday, past drops are dimmed and the next one is highlighted.
- One card per drop: **drop time and pieces in large type**. Busy hours have two drops of at most 24, dropped 12 minutes before they are needed.
- Each card has a separate amber **"If low"** instruction, so scheduled drops are never confused with conditional ones: *fewer than N left, fry M extra now*.
- House rules: drop at the time shown, max 24 per batch, "If low" only when running low (at most once per half hour), toss after 90 minutes.
- **Print sheet** prints only the store, day, drops and rules.
- Layouts: phone = one column, tablet = two columns of touch cards, desktop = sticky summary panel beside a grid of drops.

**Owner** (`/owner`)
- KPI cards: thrown out per week, customers short per week, days out at lunch, and projected saving per year, each against today's schedule.
- Charts: pieces thrown out per week by store (now vs plan), and pieces cooked per hour for any store and day (plan bars vs today's 24-per-hour line). Hover for values.
- Store-by-store table, sensitivity table (coverage and cost per piece), and facts vs assumptions.
- **Data & settings:** load a new export, set the cost per piece, and set "Kitchen started this plan on" (see "After the switch" below; also `--plan-start YYYY-MM-DD`).

**Loading next week's export:** on the Owner view, use "Load Toast hourly export (CSV)" under Data & settings (or start the app with `--data`). The file is checked first; if something is wrong (missing column, bad value, duplicate row) the page says exactly what and on which line, and keeps the previous plan. Column names are not case sensitive, extra columns are ignored, and hours with no sales may be left out of the file.

## How the plan is made

1. **Data:** pieces sold per store, date and hour. The last 8 weeks are used, separately for each store, weekday and hour.
2. **Sell-outs:** sales in an hour that ran out only show a minimum for real demand. Under the old schedule the running stock is rebuilt (24 pieces at the top of each hour, 11 AM to 8 PM) to find those hours.
3. **Demand per hour:** the 60th percentile of demand for that store, weekday and hour (a slightly busier than typical hour). Sold-out hours are handled with a Kaplan-Meier estimate, the standard method for "at least this many" data, so they push the estimate up instead of being read as quiet hours.
4. **Drops:** each hour's pieces are fried in batches of at most 24, dropped 12 minutes before they are needed (a second batch is ready at half past). Leftovers are sold first and thrown out at 90 minutes.
5. **Running-low rule (covers spikes):** N = what sells during one 12-minute cook; M = about a quarter hour's sales. If the warmer has fewer than N pieces, the kitchen fries M extra straight away. This is what lets the base plan be lean: on a normal day it rarely fires, on a busy day it adds chicken before the warmer is empty.
6. **Why 60%:** tested from 50% to 85% with the running-low rule in place. Going higher saves few short pieces for a lot more waste; going lower wastes less but leaves more customers waiting. 60% is a judgement call between the two, since running out at lunch is the owner's other main complaint. The owner view shows 50% and 75% alongside.

### After the switch: how forecasts keep learning

Once the kitchen follows this plan instead of 24 every hour, the sales file alone no longer says when the warmer ran empty. Set **"Kitchen started using this plan on"** to the switch date: for every week from that date, the tool rebuilds the plan it gave the kitchen that week (using only the data before it) and judges sell-outs against that plan, not the old schedule. Hours that sold everything the plan supplied are treated as "demand was at least this much", so the next plan goes up instead of copying a capped number.

### How it was tested

- **Walk-forward backtest:** each of the last 4 weeks is planned using only the weeks before it (no peeking at the week being tested). The plan (with the running-low rule) and the current schedule are run through the same half-hour simulation, with the same demand and the same 90-minute hold. Sold-out hours in the test weeks get the typical demand learned from earlier weeks, so both schedules face the same, fair demand.
- **Stress tests** (the same 4 weeks with demand scaled; sales as recorded, no sell-out correction; totals for both stores):

  | Scenario | Old schedule: short / thrown out | Plan without running-low rule | Plan with rule |
  |---|---|---|---|
  | Normal | 114 / 2,774 | 172 / 516 | 54 / 1,182 |
  | Busy day +30% | 1,840 / 1,265 | 2,922 / 32 | 551 / 407 |
  | Lunch rush +50% | 1,222 / 2,417 | 1,431 / 312 | 352 / 918 |
  | Slow day -30% | 68 / 5,961 | 0 / 3,578 | 0 / 3,629 |

  Without the running-low rule a lean plan runs short more than the old schedule; with it, it runs short far less in every scenario and still throws out less than half as much. The rule costs some waste on normal days, which is the price of not running out.
- **Unit tests (29)** cover CSV parsing and validation, the Kaplan-Meier estimate, batching and drop times, the hold-time simulation (cooked + extra = sold + thrown out, nothing lost), the running-low rule, plans after the switch date, and that changing a test week's sales does not change the drops planned for it.
- **End to end:** loading a new export through the page (including different header capitalisation and omitted zero hours), a broken file (rejected with the line number, previous plan kept), a one-week file (warnings, no crash), and the print layout.

### Results on the supplied data (last 4 weeks, per week)

| | Current schedule | This plan |
|---|---|---|
| Pieces thrown out (both stores) | 693 | 287 |
| Pieces short for customers | 53 | 14 |
| Days out at lunch (of 56 store-days over 4 weeks) | 20 | 1 |

About **400 fewer pieces thrown out a week (about 170 lb)**, roughly **$21k a year at an assumed $1 per piece** (about $14k to $35k across 50-75% coverage and $0.75-$1.50 per piece), with about three quarters fewer pieces short. Every plan is specific to the store, weekday and hour. The page recalculates all of this from whatever file is loaded.

## Assumptions

- **Confirmed by the owner:** batches of up to 24 pieces, about 12 minutes to cook, cooked chicken held 90 minutes then thrown out, current schedule 24 pieces every hour from 11 AM to 8 PM, both stores.
- **Estimated:** demand in hours that sold out; sales spread evenly within each half hour.
- **Assumed:** next week looks like the last 8 weeks for the same weekday and hour; cost per piece $1.00 (editable); the kitchen follows the drop times and the running-low rule; 0.42 lb per piece (from the supplied waste file).
- The supplied "waste log" is exactly 240 cooked minus pieces sold on every day, so it is a calculation, not a record of what was thrown out. The tool does not need it.

## Limitations

- **After the switch, sell-outs are inferred from the plan, assuming the kitchen followed it.** If the kitchen deviates a lot, a simple log of actual drops (or "ran out at" times) would make this exact. That is the next step.
- Lost sales are counted in pieces, not dollars: there are no menu prices in the data.
- The 60% coverage level is a judgement call (see above), not an optimum, because the value of a lost sale is unknown.
- No special handling for holidays, events or weather. A week with a one-off event will push the next weeks' plan up a little until it rolls out of the 8-week window.
- Small last drops (1-3 pieces around 8:48 PM) are kept as calculated; a kitchen may prefer to fold them into the previous drop.

## Project layout

```
app.py        local web app: kitchen view and owner dashboard (standard library http.server)
static/       stylesheet
planner.py    data loading, validation, demand estimate, batching, simulation, backtest
tests/        unit tests (python3 -m unittest)
```
