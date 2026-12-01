"""Coop Chicken fry plan: a small local web page for the kitchen.

Run:  python3 app.py --data path/to/toast_hourly_sales.csv
Then open http://127.0.0.1:8765
"""

import argparse
import html
import sys
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import planner

HOST = "127.0.0.1"
SERVICE_LEVEL = 0.8        # plan to cover the 80th-percentile hour (see README)
DEFAULT_HOLD_HOURS = 2     # assumption until the owner confirms hold time
DEFAULT_COST = 1.00        # assumed $ per piece (raw chicken, breading, oil)
LBS_PER_PIECE = 0.42       # from the supplied waste log (lbs / pieces)
MAX_UPLOAD_BYTES = 5_000_000

state = {"sales": None, "source": None, "error": None}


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
        return max(float(value), 0.0)
    except (TypeError, ValueError):
        return default


def render(query):
    sales = state["sales"]
    parts = [PAGE_HEAD, upload_form()]
    if state["error"]:
        parts.append(f'<p class="error">{html.escape(state["error"])}</p>')
    if not sales:
        parts.append("<p>Load the Toast hourly sales export (CSV) to see the plan.</p>")
        return "".join(parts) + PAGE_FOOT

    hold = as_int(query.get("hold"), DEFAULT_HOLD_HOURS, 1, 4)
    cost = as_money(query.get("cost"), DEFAULT_COST)
    plan = planner.build_plan(sales, SERVICE_LEVEL, hold)
    stores = sorted(plan)
    store = query.get("store") if query.get("store") in plan else stores[0]
    last_day = max(day for _, day in sales)
    day = as_int(query.get("day"), (last_day + timedelta(days=1)).weekday(), 0, 6)

    def link(**changes):
        params = {"store": store, "day": day, "hold": hold, "cost": f"{cost:.2f}", **changes}
        return "/?" + "&amp;".join(f"{k}={html.escape(str(v))}" for k, v in params.items())

    parts.append('<nav class="tabs">' + "".join(
        f'<a class="{"on" if s == store else ""}" href="{link(store=s)}">{html.escape(s)}</a>'
        for s in stores) + "</nav>")
    parts.append('<nav class="tabs days">' + "".join(
        f'<a class="{"on" if i == day else ""}" href="{link(day=i)}">{name}</a>'
        for i, name in enumerate(planner.WEEKDAYS)) + "</nav>")

    rows = plan[store].get(day, [])
    total = sum(r["pieces"] for r in rows)
    parts.append(f'<h2>{html.escape(store)} &middot; {planner.WEEKDAYS[day]} &middot; {total} pieces today</h2>')
    parts.append('<table class="plan"><tr><th>Drop at</th><th>Pieces</th><th>Ready for</th></tr>')
    for r in rows:
        for time, pieces in r["batches"]:
            parts.append(f"<tr><td>{time}</td><td class=\"big\">{pieces}</td><td>{r['hour']}:00 hour</td></tr>")
        if not r["batches"]:
            parts.append(f"<tr class=\"skip\"><td>-</td><td>0</td><td>{r['hour']}:00 hour (warmer covers it)</td></tr>")
    parts.append("</table>")
    parts.append(
        f'<ul class="rules"><li>Max {planner.MAX_BATCH} pieces per batch. Each batch takes '
        f"{planner.COOK_MINUTES} min.</li>"
        f"<li>Throw out chicken that has been in the warmer more than {hold} hour{'s' if hold > 1 else ''}.</li>"
        "<li>Warmer empty before the next drop time? Drop the next batch now.</li></ul>"
        '<button onclick="window.print()">Print this sheet</button>')
    parts.append(owner_section(sales, hold, cost, store, day))
    return "".join(parts) + PAGE_FOOT


def owner_section(sales, hold, cost, store, day):
    """Backtest summary for the owner: last 2 weeks, plan vs current schedule."""
    try:
        results = planner.backtest(sales, SERVICE_LEVEL, hold)
    except planner.DataError as exc:
        return f'<section class="owner"><h2>For the owner</h2><p>{html.escape(str(exc))}</p></section>'

    rows, saved_total = [], 0.0
    for name, r in sorted(results.items()):
        weeks = r["days"] / 7
        saved = (r["base_waste"] - r["plan_waste"]) / weeks
        saved_total += saved
        rows.append(
            f"<tr><td>{html.escape(name)}</td>"
            f"<td>{r['base_waste'] / weeks:.0f}</td><td>{r['plan_waste'] / weeks:.0f}</td>"
            f"<td>{saved:.0f} pcs / {saved * LBS_PER_PIECE:.0f} lb</td>"
            f"<td>{r['base_soldout_days']} of {r['days']}</td>"
            f"<td>{r['plan_short'] / max(r['sold'], 1):.1%}</td></tr>")
    first = max(day for _, day in sales) - timedelta(days=13)
    return f"""
<section class="owner"><h2>For the owner: what this is worth</h2>
<p>Tested on the last 14 days of sales (from {first:%b %d}), using a plan built only from the weeks before them.</p>
<table><tr><th>Store</th><th>Thrown out per week now</th><th>With this plan</th><th>Saved per week</th>
<th>Days sold out at lunch now</th><th>Pieces short with plan</th></tr>{''.join(rows)}</table>
<form method="get" action="/">
<input type="hidden" name="store" value="{html.escape(store)}"><input type="hidden" name="day" value="{day}">
<label>Cost per piece $ <input name="cost" value="{cost:.2f}" size="5"></label>
<label>Max hold (hours) <input name="hold" value="{hold}" size="2"></label>
<button>Update</button></form>
<p class="money">Both stores: about <b>{saved_total:.0f} pieces</b> less waste a week, worth
<b>${saved_total * cost:,.0f} a week / ${saved_total * cost * 52:,.0f} a year</b> at ${cost:.2f} a piece.</p>
<p class="note">"Thrown out now" assumes the current 24-every-hour schedule (11:00-20:00) and that unsold chicken is
discarded at close. On sold-out days real lunch demand was higher than sales show, so shortfalls are a lower bound.
Cost per piece is an assumption: change it above.</p></section>"""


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
.rules{font-size:18px}.error{background:#fee;border:2px solid #c00;padding:10px}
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
    args = parser.parse_args()
    if args.data:
        if not args.data.is_file():
            sys.exit(f"File not found: {args.data}")
        load(args.data.read_text(encoding="utf-8"), args.data.name)
        if state["error"]:
            sys.exit(state["error"])
    server = ThreadingHTTPServer((HOST, args.port), Handler)
    print(f"Coop Chicken fry plan running at http://{HOST}:{args.port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
