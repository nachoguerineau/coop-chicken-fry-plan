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
   You should see: `Coop Chicken fry plan running at http://127.0.0.1:8765`
4. Open **http://127.0.0.1:8765** in your browser.
5. Stop it with `Ctrl+C`.

Options: `--port 8000` to use a different port. The server only listens on `127.0.0.1` (your own computer).

**Run the tests** (from the repo folder):
```
python3 -m unittest -v
```
The tests that use the real dataset run only if the file is at `data/coop_chicken/toast_hourly_sales.csv`; otherwise they are skipped and all other tests still run.

## What you will see

**Kitchen view (top of the page)**
- A tab for each store and each weekday. It opens on the day after the last date in the data (for the supplied data: Monday).
- One row per drop: **drop time, pieces (big), and "drop early if the warmer has fewer than N"**.
  Drop times are 12 minutes before the chicken is needed. Busy hours are split into two drops of at most 24.
- Three rules: fry at the time shown; if the warmer falls below the number in the last column, drop the next batch now; throw out chicken 90 minutes after it comes out of the fryer.
- **Print this sheet** prints only the drop table for the fry station.

**Owner view (further down)**
- The plan and the current schedule compared on the same simulated weeks: pieces cooked, thrown out, customers left short, hours that ran short, and days that ran out at lunch.
- Savings in pieces, pounds and dollars (cost per piece is editable), a sensitivity table, and a list of which inputs are facts and which are assumptions.

**Loading next week's export:** use "Load new Toast hourly export" at the top. The file is checked first; if something is wrong (missing column, bad value, duplicate row) the page says exactly what and on which line, and keeps the previous plan. Column names are not case sensitive, extra columns are ignored, and hours with no sales may be left out of the file.

## How the plan is made

1. **Data:** pieces sold per store, date and hour. The last 8 weeks are used.
2. **Sell-outs:** under the old schedule, the running stock is rebuilt (24 pieces at the top of each hour, 11 AM to 8 PM). An hour that ended with nothing left sold out, so its sales are only a minimum for real demand.
3. **Demand per hour:** for each store, weekday and hour, the plan takes the 75th percentile of demand: enough to cover the hour on about 3 days out of 4. Sold-out hours are handled with a Kaplan-Meier estimate, the standard method for "at least this many" data, so they push the estimate up instead of being treated as low-demand days.
4. **Why 75%:** running short loses a sale (the margin, assumed around $3 a piece); over-cooking wastes a piece (the cost, assumed around $1). The best coverage level for that trade-off is roughly margin / (margin + cost), about 0.75. The sensitivity table shows 65% and 85% too.
5. **Drops:** each hour's pieces are cooked in batches of at most 24, dropped 12 minutes before they are needed (a second batch is ready at half past). Leftovers carry into the next hour until they reach 90 minutes.
6. **Drop early trigger:** the pieces that typically sell during the 12-minute cook. If the warmer has fewer than that before the next drop, dropping now avoids running empty.

### How it was tested

- **Walk-forward backtest:** each of the last 4 weeks is planned using only the weeks before it (no peeking at the week being tested), then both the plan and the current schedule are run through the same half-hour simulation, with the same demand and the same 90-minute hold. Sold-out hours in the test weeks get the typical demand learned from the earlier weeks, so both schedules are scored against the same, fair demand.
- **Unit tests** cover CSV parsing and validation, the Kaplan-Meier estimate, batching, drop times, the hold-time simulation (including that cooked = sold + thrown out + nothing missing), and that changing a test week's sales does not change that week's plan.

### Results on the supplied data (last 4 weeks, per week, both stores)

| | Current schedule | This plan |
|---|---|---|
| Pieces thrown out | 693 | 195 |
| Pieces short for customers | 53 | 23 |
| Days out at lunch (of 56 store-days) | 20 | 6 |

About **500 fewer pieces thrown out a week (about 210 lb)**, roughly **$26k a year at an assumed $1 per piece** (range $13k to $43k across 65-85% coverage and $0.75-$1.50 per piece), while running short less often. The page recalculates all of this from whatever file is loaded.

## Assumptions

- **Confirmed by the owner:** batches of up to 24 pieces, about 12 minutes to cook, cooked chicken held 90 minutes then thrown out, current schedule 24 pieces every hour from 11 AM to 8 PM, both stores.
- **Estimated:** demand in hours that sold out; sales spread evenly within each half hour.
- **Assumed:** next week looks like the last 8 weeks for the same weekday and hour; cost per piece $1.00 (editable); the 75% coverage level relies on a lost sale being worth roughly three times a wasted piece; 0.42 lb per piece (from the supplied waste file).
- The supplied "waste log" is exactly 240 cooked minus pieces sold on every day, so it is a calculation, not a record of what was thrown out. The tool does not need it.

## Limitations

- **Sell-out detection assumes the old 24-per-hour schedule.** Once the kitchen follows this plan, the sales export alone no longer shows when the warmer ran empty. Next step: record actual drops (or "ran out at" times) and feed those in.
- Lost sales are counted in pieces, not dollars: there are no menu prices in the data.
- The "drop early" rule is not included in the savings numbers, so real shortfalls should be lower than shown.
- No special handling for holidays, events or weather. A week with a one-off event will push the next weeks' plan up a little until it rolls out of the 8-week window.
- Small last drops (1-3 pieces around 8:48 PM) are kept as calculated; a kitchen may prefer to fold them into the previous drop.

## Project layout

```
app.py        local web page (standard library http.server)
planner.py    data loading, validation, demand estimate, batching, simulation, backtest
tests/        unit tests (python3 -m unittest)
```
