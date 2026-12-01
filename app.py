"""Coop Chicken fry plan: a small local web page for the kitchen.

Run:  python3 app.py --data path/to/toast_hourly_sales.csv
Then open http://127.0.0.1:8765
"""

import argparse
import html
import sys
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import planner

HOST = "127.0.0.1"
DEFAULT_COST = 1.00        # ASSUMED $ per piece (raw chicken, breading, oil)
LBS_PER_PIECE = 0.42       # from the supplied waste file (lbs / pieces)
MAX_UPLOAD_BYTES = 5_000_000

state = {"sales": None, "source": None, "error": None, "plan_start": None}


def load(text, source):
    """Replace the loaded data, or keep the old data and record the error."""
    try:
        state["sales"] = planner.load_sales(text)
        state["source"], state["error"] = source, None
    except planner.DataError as exc:
        state["error"] = f"Could not use {source}: {exc}"


def as_int(value, default, low, high):
    try:
        return min(max(int(value), low), high)
    except (TypeError, ValueError):
        return default


def as_money(value, default):
    try:
        return min(max(float(value), 0.0), 100.0)
    except (TypeError, ValueError):
        return default


def as_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def clock(hhmm):
    """'13:48' -> '1:48 PM'."""
    hour, minute = map(int, hhmm.split(":"))
    return f"{(hour - 1) % 12 + 1}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def render(query):
    sales = state["sales"]
    parts = [PAGE_HEAD, upload_form()]
    if state["error"]:
        parts.append(f'<p class="error">{html.escape(state["error"])}</p>')
    if not sales:
        parts.append("<p>Load the Toast hourly sales export (CSV) to see the plan.</p>")
        return "".join(parts) + PAGE_FOOT
    for note in planner.data_warnings(sales):
        parts.append(f'<p class="warn">{html.escape(note)}</p>')

    cost = as_money(query.get("cost"), DEFAULT_COST)
    if "plan_start" in query:
        state["plan_start"] = as_date(query["plan_start"])
    plan_start = state["plan_start"]
    plan = planner.build_plan(sales, planner.SERVICE_LEVEL, plan_start)
    stores = sorted(plan)
    store = query.get("store") if query.get("store") in plan else stores[0]
    last_day = max(day for _, day in sales)
    day = as_int(query.get("day"), (last_day + timedelta(days=1)).weekday(), 0, 6)

    def link(**changes):
        params = {"store": store, "day": day, "cost": f"{cost:.2f}", **changes}
        return "/?" + "&amp;".join(f"{k}={quote(str(v))}" for k, v in params.items())

    parts.append('<nav class="tabs">' + "".join(
        f'<a class="{"on" if s == store else ""}" href="{link(store=s)}">{html.escape(s)}</a>'
        for s in stores) + "</nav>")
    parts.append('<nav class="tabs days">' + "".join(
        f'<a class="{"on" if i == day else ""}" href="{link(day=i)}">{name}</a>'
        for i, name in enumerate(planner.WEEKDAYS)) + "</nav>")

    rows = plan[store].get(day, [])
    total = sum(r["pieces"] for r in rows)
    parts.append(f"<h2>{html.escape(store)} &middot; {planner.WEEKDAYS[day]} &middot; {total} pieces</h2>")
    parts.append('<table class="plan"><tr><th>Drop at</th><th>Pieces</th>'
                 "<th>Running low? If fewer than&hellip;</th><th>&hellip;fry extra now</th></tr>")
    for r in rows:
        for time, pieces in r["batches"]:
            parts.append(f'<tr><td>{clock(time)}</td><td class="big">{pieces}</td>'
                         f'<td>{r["low_mark"]} left</td><td>{r["extra"]}</td></tr>')
    parts.append("</table>")
    parts.append(
        '<ul class="rules">'
        f"<li>Fry each batch at the time shown. Max {planner.MAX_BATCH} pieces, about {planner.COOK_MINUTES} minutes.</li>"
        "<li>Busier than usual? If the warmer has fewer pieces left than shown, fry the extra pieces right away "
        "(once per half hour), then keep to the drop times.</li>"
        f"<li>Throw out chicken {planner.HOLD_MINUTES} minutes after it comes out of the fryer.</li></ul>"
        '<button onclick="window.print()">Print this sheet</button>')
    parts.append(owner_section(sales, cost, store, day, plan_start))
    return "".join(parts) + PAGE_FOOT


def totals(results):
    keys = next(iter(results.values()))
    return {k: sum(r[k] for r in results.values()) for k in keys}


def owner_section(sales, cost, store, day, plan_start):
    """Plan vs current schedule on the same simulated weeks, plus sensitivity."""
    try:
        results = planner.backtest(sales, planner.SERVICE_LEVEL, planner.HOLD_MINUTES, plan_start=plan_start)
    except planner.DataError as exc:
        return f'<section class="owner"><h2>For the owner</h2><p>{html.escape(str(exc))}</p></section>'

    def per_week(r, key):
        return r[key] / (r["days"] / 7)

    rows = []
    for name, r in sorted(results.items()):
        for label, prefix in (("Now (24 every hour)", "base"), ("With this plan", "plan")):
            rows.append(
                f"<tr><td>{html.escape(name) if prefix == 'base' else ''}</td><td>{label}</td>"
                f"<td>{per_week(r, prefix + '_cooked'):.0f}</td><td>{per_week(r, prefix + '_waste'):.0f}</td>"
                f"<td>{per_week(r, prefix + '_short'):.0f}</td><td>{per_week(r, prefix + '_short_hours'):.1f}</td>"
                f"<td>{r[prefix + '_lunch_out_days']} of {r['days']}</td></tr>")
    t = totals(results)
    weeks = t["days"] / 7 / len(results)
    saved = (t["base_waste"] - t["plan_waste"]) / weeks
    short_cut = 1 - t["plan_short"] / t["base_short"] if t["base_short"] else 0

    sens = []
    for q in (0.5, planner.SERVICE_LEVEL, 0.75):
        s = totals(planner.backtest(sales, q, planner.HOLD_MINUTES, plan_start=plan_start))
        s_saved = (s["base_waste"] - s["plan_waste"]) / weeks
        mark = " (used)" if q == planner.SERVICE_LEVEL else ""
        sens.append(f"<tr><td>{q:.0%}{mark}</td><td>{s_saved:.0f}</td>"
                    f"<td>{s['plan_short'] / weeks:.0f} vs {s['base_short'] / weeks:.0f}</td>"
                    f"<td>{s['plan_lunch_out_days']} vs {s['base_lunch_out_days']}</td>"
                    + "".join(f"<td>${s_saved * c * 52:,.0f}</td>" for c in (0.75, 1.00, 1.50)) + "</tr>")

    return f"""
<section class="owner"><h2>For the owner: what this is worth</h2>
<p>Tested on the last {t['days'] // len(results)} days of sales, one week at a time. Each week was planned using only
the weeks before it, and both schedules were run through the same simulation (same demand, same {planner.HOLD_MINUTES}-minute hold).
Figures are per store per week.</p>
<table><tr><th>Store</th><th>Schedule</th><th>Cooked</th><th>Thrown out</th><th>Customers short (pcs)</th>
<th>Hours that ran short</th><th>Days out at lunch</th></tr>{''.join(rows)}</table>
<p class="money">Both stores: about <b>{saved:.0f} fewer pieces thrown out a week</b> ({saved * LBS_PER_PIECE:.0f} lb),
worth <b>${saved * cost:,.0f} a week / ${saved * cost * 52:,.0f} a year</b> at ${cost:.2f} a piece,
and <b>{short_cut:.0%} fewer pieces short</b> for customers.</p>
<form method="get" action="/">
<input type="hidden" name="store" value="{html.escape(store)}"><input type="hidden" name="day" value="{day}">
<label>Cost per piece $ <input name="cost" value="{cost:.2f}" size="5"></label>
<label>Kitchen started using this plan on <input type="date" name="plan_start" value="{plan_start or ''}"></label>
<button>Update</button></form>
<p class="note">Set the start date once the kitchen follows this plan. Sales only show when chicken ran out if we know
what was cooked, so from that date the tool judges sell-outs against the plan it gave the kitchen, not the old 24-per-hour schedule.
Leave it empty while the kitchen is still on the old schedule.</p>
<h3>How sure is this?</h3>
<table><tr><th>Coverage</th><th>Pieces saved / week</th><th>Short / week (plan vs now)</th>
<th>Days out at lunch (plan vs now)</th><th>$/yr at $0.75</th><th>$/yr at $1.00</th><th>$/yr at $1.50</th></tr>
{''.join(sens)}</table>
<h3>Facts and assumptions</h3>
<ul class="note">
<li><b>From your data:</b> pieces sold per store, day and hour ({min(d for _, d in sales)} to {max(d for _, d in sales)}).</li>
<li><b>Kitchen schedule:</b> {"old 24-per-hour schedule throughout" if not plan_start else f"old schedule until {plan_start}, this plan from then on"}.</li>
<li><b>Confirmed by you:</b> batches up to {planner.MAX_BATCH} pieces, about {planner.COOK_MINUTES} minutes to cook,
{planner.HOLD_MINUTES}-minute hold, current schedule 24 pieces every hour 11 AM-8 PM.</li>
<li><b>Estimated:</b> demand in hours that sold out (sales only show a minimum there); sales spread evenly within each half hour.</li>
<li><b>Assumed:</b> cost per piece (change it above); next week looks like the last {planner.HISTORY_WEEKS} weeks for the same weekday.
Lost sales are counted in pieces, not dollars (no menu prices in the data). The kitchen follows the drop times and the extra-batch rule.</li>
</ul></section>"""


def upload_form():
    source = html.escape(state["source"] or "no file loaded")
    return f"""<header><h1>Coop Chicken fry plan</h1>
<p class="src">Data: {source}</p>
<label class="upload">Load new Toast hourly export (CSV):
<input type="file" accept=".csv,text/csv" onchange="upload(this.files[0])"></label></header>
<script>
function upload(file) {{
  if (!file) return;
  file.text().then(text => fetch('/upload?name=' + encodeURIComponent(file.name), {{method: 'POST', body: text}}))
      .then(() => location.reload());
}}
</script>"""


PAGE_HEAD = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Coop Chicken fry plan</title><style>
body{font-family:system-ui,sans-serif;max-width:760px;margin:0 auto;padding:16px;color:#111;background:#fff}
h1{margin:0 0 4px}.src{color:#555;margin:0 0 8px}.upload{font-size:14px}
.tabs{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0}
.tabs a{padding:10px 16px;border:2px solid #111;border-radius:8px;text-decoration:none;color:#111;font-weight:600}
.tabs a.on{background:#111;color:#fff}.days a{padding:8px 12px}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid #ccc;padding:8px;text-align:left}
.plan td{font-size:26px}.plan .big{font-size:40px;font-weight:800}.skip td{color:#777;font-size:20px}
.rules{font-size:18px}.warn{background:#fff6d6;border:2px solid #b80;padding:8px}.error{background:#fee;border:2px solid #c00;padding:10px}
.owner{margin-top:40px;border-top:4px solid #111}.owner td,.owner th{font-size:14px}
.money{font-size:18px}.note{color:#555;font-size:13px}button{font-size:16px;padding:8px 14px}
@media print{header,.days,.owner,button,.tabs{display:none}}
</style></head><body>"""
PAGE_FOOT = "</body></html>"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        if url.path != "/":
            self.send_error(404)
            return
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        self.respond(200, render(query))

    def do_POST(self):
        url = urlparse(self.path)
        if url.path != "/upload":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD_BYTES:
            state["error"] = "That file is too large to be a Toast hourly export."
        else:
            name = parse_qs(url.query).get("name", ["uploaded file"])[0]
            try:
                load(self.rfile.read(length).decode("utf-8"), name)
            except UnicodeDecodeError:
                state["error"] = f"Could not use {name}: it is not a text CSV file."
        self.respond(200, "ok")

    def respond(self, status, body):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    parser = argparse.ArgumentParser(description="Coop Chicken hourly fry plan")
    parser.add_argument("--data", type=Path, help="Toast hourly sales CSV to load at start")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--plan-start", type=date.fromisoformat, metavar="YYYY-MM-DD",
                        help="date the kitchen started following this plan (default: still on the old schedule)")
    args = parser.parse_args()
    if args.data:
        if not args.data.is_file():
            sys.exit(f"File not found: {args.data}")
        load(args.data.read_text(encoding="utf-8"), args.data.name)
        if state["error"]:
            sys.exit(state["error"])
    state["plan_start"] = args.plan_start
    server = ThreadingHTTPServer((HOST, args.port), Handler)
    print(f"Coop Chicken fry plan running at http://{HOST}:{args.port}  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
