"""Coop Chicken fry plan: a small local web app for the kitchen and the owner.

Run:  python3 app.py --data path/to/toast_hourly_sales.csv
Then open http://127.0.0.1:8765  (kitchen view)  and  /owner  (owner dashboard)
"""

import argparse
import html
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import planner

HOST = "127.0.0.1"
DEFAULT_COST = 1.00        # ASSUMED $ per piece (raw chicken, breading, oil)
LBS_PER_PIECE = 0.42       # from the supplied waste file (lbs / pieces)
MAX_UPLOAD_BYTES = 5_000_000
STATIC = Path(__file__).with_name("static")
STORE_TZ = "America/New_York"   # both stores are in Philadelphia (assumption; one setting for all stores)
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

STEPS = {6: "Baskets of 6 (recommended)", 8: "Baskets of 8", 1: "Any size"}

state = {"sales": None, "source": None, "error": None, "plan_start": None, "step": planner.BATCH_STEP}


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


def hour_label(hour):
    return f"{(hour - 1) % 12 + 1} {'AM' if hour < 12 else 'PM'}"


def esc(value):
    return html.escape(str(value))


# ---------------------------------------------------------------- shared

def page(title, active, body, query):
    """Wrap a view in the shared shell: header with the two views."""
    keep = {k: query[k] for k in ("store", "day") if k in query}
    suffix = ("?" + "&amp;".join(f"{k}={quote(str(v))}" for k, v in keep.items())) if keep else ""
    nav = "".join(
        f'<a href="{href}{suffix}" class="{"on" if key == active else ""}">{label}</a>'
        for key, href, label in (("kitchen", "/", "Kitchen"), ("owner", "/owner", "Owner")))
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)} · Coop Chicken fry plan</title>
<link rel="stylesheet" href="/static/app.css"></head>
<body class="view-{active}">
<header class="topbar"><div class="brand"><span class="logo" aria-hidden="true"></span>
<span><b>Coop Chicken</b> <span class="muted">Fry plan</span></span></div>
<nav class="views" aria-label="Views">{nav}</nav></header>
<main>{body}</main></body></html>"""


def store_today():
    try:
        return datetime.now(ZoneInfo(STORE_TZ)).weekday()
    except Exception:  # no timezone database (e.g. some Windows installs): use this computer's clock
        return datetime.now().weekday()


def selection(query, plan, sales):
    """Store, chosen weekday (default: today in the stores' timezone)."""
    stores = sorted(plan)
    store = query.get("store") if query.get("store") in plan else stores[0]
    today = store_today()
    return stores, store, as_int(query.get("day"), today, 0, 6), today


def store_day_picker(base, stores, store, day, next_day, extra=""):
    store_links = "".join(
        f'<a role="tab" aria-selected="{str(s == store).lower()}" class="{"on" if s == store else ""}" '
        f'href="{base}?store={quote(s)}&amp;day={day}{extra}">{esc(s)}</a>' for s in stores)
    day_links = "".join(
        f'<a role="tab" aria-selected="{str(i == day).lower()}" class="{"on" if i == day else ""}" '
        f'data-weekday="{i}" href="{base}?store={quote(store)}&amp;day={i}{extra}">'
        f'<span class="long">{name}</span><span class="short">{name[:2]}</span></a>'
        for i, name in enumerate(planner.WEEKDAYS))
    return (f'<div class="pickers"><div class="segmented stores" role="tablist" aria-label="Store">{store_links}</div>'
            f'<div class="segmented days" role="tablist" aria-label="Day">{day_links}</div></div>')


def empty_state(query, active):
    msg = f'<div class="alert error">{esc(state["error"])}</div>' if state["error"] else ""
    body = f"""{msg}<section class="card empty"><h1>No sales data loaded yet</h1>
<p>Load the Toast hourly sales export (CSV with date, location, hour, fried_chicken_pieces_sold).</p>
{upload_control()}</section>"""
    return page("Load data", active, body, query)


def upload_control():
    return """<label class="button primary upload">Load Toast hourly export (CSV)
<input type="file" accept=".csv,text/csv" onchange="upload(this.files[0])"></label>
<script>
function upload(file) {
  if (!file) return;
  file.text().then(text => fetch('/upload?name=' + encodeURIComponent(file.name), {method: 'POST', body: text}))
      .then(() => location.reload());
}
</script>"""


# ---------------------------------------------------------------- kitchen

def kitchen(query):
    sales = state["sales"]
    if not sales:
        return empty_state(query, "kitchen")
    step = state["step"]
    plan = planner.build_plan(sales, planner.SERVICE_LEVEL, state["plan_start"], step)
    stores, store, day, next_day = selection(query, plan, sales)
    rows = plan[store].get(day, [])
    total = sum(r["pieces"] for r in rows)
    drops = [(time, pieces, r) for r in rows for time, pieces in r["batches"]]

    def ready(time):
        h, m = map(int, time.split(":"))
        m += planner.COOK_MINUTES
        return clock(f"{h + m // 60}:{m % 60:02d}")

    items = []
    for time, pieces, r in drops:
        h, m = map(int, time.split(":"))
        items.append(f'<li data-min="{h * 60 + m}" data-low="{r["low_mark"]}" data-extra="{r["extra"]}">'
                     f'<span class="t">{clock(time)}</span><span class="n">{pieces}</span>'
                     f'<span class="r">{ready(time)}</span></li>')
    first_time, first_pieces, first_row = drops[0]
    body = f"""
{store_day_picker('/', stores, store, day, next_day)}
<section class="kitchen-grid">
  <div class="now">
    <div class="card hero" aria-live="polite">
      <p class="eyebrow"><span class="mode {'live' if day == next_day else 'preview'}" id="mode">{'Live' if day == next_day else 'Preview'}</span>
        <span id="hero-label">{'Today' if day == next_day else DAY_NAMES[day] + ' plan'} &middot; {esc(store)}</span></p>
      <div class="hero-main">
        <div><span class="k">Start</span><span class="big" id="hero-time">{clock(first_time)}</span><span class="sub" id="hero-in">{'first drop' if day == next_day else 'first drop · preview'}</span></div>
        <div class="fry"><span class="k">Fry</span><span class="big" id="hero-qty">{first_pieces}</span><span class="sub">pieces</span></div>
        <div><span class="k">Ready</span><span class="mid" id="hero-ready">{ready(first_time)}</span></div>
      </div>
    </div>
    <div class="card low"><span class="badge">If low</span>
      <span>Fewer than <b id="low-n">{first_row['low_mark']}</b> in the warmer? Fry <b id="low-x">{first_row['extra']}</b> more now.</span></div>
    <p class="rules-line">Max {planner.MAX_BATCH} per load &middot; {planner.COOK_MINUTES} min cook &middot; toss after {planner.HOLD_MINUTES} min
      <button class="button ghost small-btn" onclick="window.print()">Print</button></p>
  </div>
  <section class="schedule card" aria-label="Today's drops">
    <h1 class="print-only">{esc(store)} &middot; {DAY_NAMES[day]}</h1>
    <div class="sched-head"><span>Start</span><span>Fry</span><span>Ready</span></div>
    <ol class="sched">{''.join(items)}</ol>
    <p class="muted small">{len(drops)} drops &middot; {total} pieces &middot; extras only when low</p>
  </section>
</section>
<script>
(function () {{
  const TZ = "{STORE_TZ}", DAY = {day};
  const set = (id, v) => document.getElementById(id).textContent = v;
  function local() {{                       // weekday (Mon = 0) and minutes in the stores' timezone, DST-aware
    const p = Object.fromEntries(new Intl.DateTimeFormat('en-US', {{timeZone: TZ, weekday: 'short',
      hour: 'numeric', minute: 'numeric', hourCycle: 'h23'}}).formatToParts(new Date()).map(x => [x.type, x.value]));
    return {{day: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].indexOf(p.weekday), mins: +p.hour * 60 + +p.minute,
            clock: new Intl.DateTimeFormat('en-US', {{timeZone: TZ, hour: 'numeric', minute: '2-digit'}}).format(new Date())}};
  }}
  const start = local();
  document.querySelectorAll('.days [data-weekday="' + start.day + '"]').forEach(a => a.classList.add('today'));
  function tick() {{
    const now = local();
    if (now.day !== start.day && DAY === start.day) {{ location.href = location.pathname + '?store={quote(store)}'; return; }}
    if (now.day !== DAY) return;           // preview of another day: static
    const rows = [...document.querySelectorAll('.sched li')];
    let next = null;
    rows.forEach(li => {{ li.classList.remove('next', 'done');
      if (+li.dataset.min < now.mins) li.classList.add('done'); else if (!next) next = li; }});
    set('hero-label', 'Now ' + now.clock + ' · {esc(store)}');
    if (!next) {{ set('hero-in', 'done for today'); set('hero-time', '—'); set('hero-qty', '0'); set('hero-ready', '—'); return; }}
    next.classList.add('next');
    set('hero-time', next.querySelector('.t').textContent);
    set('hero-qty', next.querySelector('.n').textContent);
    set('hero-ready', next.querySelector('.r').textContent);
    set('low-n', next.dataset.low); set('low-x', next.dataset.extra);
    const wait = +next.dataset.min - now.mins;
    set('hero-in', wait <= 0 ? 'drop now' : wait < 60 ? 'in ' + wait + ' min'
        : 'in ' + Math.floor(wait / 60) + ' h ' + (wait % 60) + ' min' + (next === rows[0] ? ' · first drop' : ''));
  }}
  tick(); setInterval(tick, 30000);
}})();
</script>"""
    return page(f"{store} {DAY_NAMES[day]}", "kitchen", body, query)


# ---------------------------------------------------------------- owner

def totals(results):
    keys = next(iter(results.values()))
    return {k: sum(r[k] for r in results.values()) for k in keys}


def bars_by_store(results):
    """Grouped horizontal bars: pieces thrown out per week, now vs plan, per store."""
    rows = []
    for name, r in sorted(results.items()):
        weeks = r["days"] / 7
        rows.append((name, r["base_waste"] / weeks, r["plan_waste"] / weeks))
    top = max(max(b, p) for _, b, p in rows) or 1
    width, label_w, bar_h, gap = 560, 150, 22, 2
    y, parts = 4, []
    for name, base, plan in rows:
        parts.append(f'<text x="0" y="{y + bar_h + 5}" class="axis-label">{esc(name)}</text>')
        for value, cls, label in ((base, "base", "Now"), (plan, "plan", "Plan")):
            w = max(2, (width - label_w - 70) * value / top)
            parts.append(
                f'<g class="mark"><title>{esc(name)}, {label}: {value:.0f} pieces a week</title>'
                f'<rect x="{label_w}" y="{y}" width="{w:.1f}" height="{bar_h}" rx="4" class="{cls}"/>'
                f'<text x="{label_w + w + 8:.1f}" y="{y + bar_h - 6}" class="value">{value:.0f} {label.lower()}</text></g>')
            y += bar_h + gap
        y += 20
    return (f'<svg viewBox="0 0 {width} {y - 16}" role="img" aria-label="Pieces thrown out per week by store, '
            f'now versus plan">{"".join(parts)}</svg>')


def hourly_chart(rows):
    """Pieces cooked per hour: plan bars vs the fixed 24-per-hour schedule (step line)."""
    def old(hour):
        return planner.BASELINE_BATCH if hour in planner.BASELINE_HOURS else 0

    top = max([planner.BASELINE_BATCH] + [r["pieces"] for r in rows]) * 1.12
    width, height, left, bottom = 560, 230, 32, 28
    step = (width - left) / len(rows)
    bar_w = step - 8
    plot_h = height - bottom - 8

    def ypos(v):
        return 8 + plot_h * (1 - v / top)

    parts = []
    for tick in (12, 24, 36):
        if tick < top:
            parts.append(f'<line x1="{left}" x2="{width}" y1="{ypos(tick):.1f}" y2="{ypos(tick):.1f}" class="grid"/>'
                         f'<text x="{left - 8}" y="{ypos(tick) + 4:.1f}" class="tick" text-anchor="end">{tick}</text>')
    for i, r in enumerate(rows):
        x = left + i * step + 4
        parts.append(
            f'<g class="mark"><title>{hour_label(r["hour"])}: plan {r["pieces"]} pieces, now {old(r["hour"])}</title>'
            f'<rect x="{left + i * step:.1f}" y="8" width="{step:.1f}" height="{plot_h}" class="hit"/>'
            f'<rect x="{x:.1f}" y="{ypos(r["pieces"]):.1f}" width="{bar_w:.1f}" height="{ypos(0) - ypos(r["pieces"]):.1f}" rx="4" class="plan"/>'
            f'<text x="{x + bar_w / 2:.1f}" y="{height - 8}" class="tick" text-anchor="middle">{(r["hour"] - 1) % 12 + 1}</text></g>')
    points = []
    for i, r in enumerate(rows):
        y = ypos(old(r["hour"]))
        points += [f"{left + i * step:.1f},{y:.1f}", f"{left + (i + 1) * step:.1f},{y:.1f}"]
    parts.append(f'<polyline points="{" ".join(points)}" class="base-line"/>')
    parts.append(f'<line x1="{left}" x2="{width}" y1="{ypos(0):.1f}" y2="{ypos(0):.1f}" class="baseline"/>')
    return (f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Pieces cooked per hour, plan versus '
            f'the current 24 per hour">{"".join(parts)}</svg>')


def owner(query):
    sales = state["sales"]
    if not sales:
        return empty_state(query, "owner")
    cost = as_money(query.get("cost"), DEFAULT_COST)
    if "plan_start" in query:
        state["plan_start"] = as_date(query["plan_start"])
    if as_int(query.get("step"), 0, 0, 99) in STEPS:
        state["step"] = int(query["step"])
    plan_start, step = state["plan_start"], state["step"]
    plan = planner.build_plan(sales, planner.SERVICE_LEVEL, plan_start, step)
    stores, store, day, next_day = selection(query, plan, sales)
    extra = f"&amp;cost={cost:.2f}"
    alerts = "".join(f'<div class="alert warn">{esc(n)}</div>' for n in planner.data_warnings(sales))
    if state["error"]:
        alerts = f'<div class="alert error">{esc(state["error"])}</div>' + alerts

    try:
        results = planner.backtest(sales, planner.SERVICE_LEVEL, planner.HOLD_MINUTES, plan_start=plan_start, step=step)
    except planner.DataError as exc:
        results = None
        alerts += f'<div class="alert warn">{esc(exc)} Savings appear once there is more history.</div>'

    first, last = min(d for _, d in sales), max(d for _, d in sales)
    settings = f"""<section class="card settings" id="settings"><h2>Data &amp; settings</h2>
<p class="muted">Sales data: <b>{esc(state['source'])}</b> &middot; {first:%b %d} to {last:%b %d, %Y} &middot; {len(stores)} stores</p>
<div class="settings-row">{upload_control()}
<form method="get" action="/owner" class="form">
<input type="hidden" name="store" value="{esc(store)}"><input type="hidden" name="day" value="{day}">
<label><span>Cost per piece <i class="hint">assumption</i></span><span class="input-wrap">$<input name="cost" inputmode="decimal" value="{cost:.2f}"></span></label>
<label><span>Batch standard <i class="hint">our recommendation, not an owner rule</i></span>
<select name="step">{''.join(f'<option value="{k}"{" selected" if k == step else ""}>{v}</option>' for k, v in STEPS.items())}</select></label>
<label><span>Kitchen started this plan on <i class="hint">empty = still on 24 every hour</i></span>
<input type="date" name="plan_start" value="{plan_start or ''}"></label>
<button class="button primary">Update</button></form></div></section>"""

    if not results:
        body = f"{alerts}{settings}"
        return page("Owner", "owner", body, query)

    t = totals(results)
    weeks = t["days"] / 7 / len(results)
    per_wk = {k: t[k] / weeks for k in t}
    saved = per_wk["base_waste"] - per_wk["plan_waste"]
    test_days = t["days"] // len(results)

    def kpi(label, now, new, unit, fmt="{:.0f}"):
        change = (new - now) / now if now else 0
        good = change <= 0
        return f"""<div class="card kpi"><p class="eyebrow">{label}</p>
<p class="kpi-main">{fmt.format(new)}<span class="unit">{unit}</span></p>
<p class="kpi-sub"><span class="delta {'good' if good else 'bad'}">{'&darr;' if change <= 0 else '&uarr;'} {abs(change):.0%}</span>
vs {fmt.format(now)} today</p></div>"""

    kpis = (
        kpi("Thrown out / week", per_wk["base_waste"], per_wk["plan_waste"], " pcs")
        + kpi("Customers short / week", per_wk["base_short"], per_wk["plan_short"], " pcs")
        + kpi("Days out at lunch", t["base_lunch_out_days"], t["plan_lunch_out_days"], f" of {t['days']} store-days")
        + f"""<div class="card kpi money"><p class="eyebrow">Projected saving / year</p>
<p class="kpi-main">${saved * cost * 52:,.0f}</p>
<p class="kpi-sub">{saved:.0f} pcs ({saved * LBS_PER_PIECE:.0f} lb) less waste a week at ${cost:.2f}/pc &middot; <a href="#settings">change</a></p></div>""")

    store_rows = []
    for name, r in sorted(results.items()):
        w = r["days"] / 7
        for label, p in (("Now: 24 every hour", "base"), ("Plan", "plan")):
            store_rows.append(
                f"<tr class='{p}'><th scope='row'>{esc(name) if p == 'base' else ''}</th><td><span class='key {p}'></span>{label}</td>"
                f"<td>{r[p + '_cooked'] / w:.0f}</td><td>{r[p + '_waste'] / w:.0f}</td>"
                f"<td>{r[p + '_short'] / w:.0f}</td><td>{r[p + '_lunch_out_days']} of {r['days']}</td>"
                f"<td>{r[p + '_loads'] / w:.0f}</td></tr>")

    sens = []
    for q in (0.5, planner.SERVICE_LEVEL, 0.75):
        s = totals(planner.backtest(sales, q, planner.HOLD_MINUTES, plan_start=plan_start, step=step))
        s_saved = (s["base_waste"] - s["plan_waste"]) / weeks
        mark = ' <span class="chip used">used</span>' if q == planner.SERVICE_LEVEL else ""
        sens.append(f"<tr><th scope='row'>{q:.0%}{mark}</th><td>{s_saved:.0f}</td>"
                    f"<td>{s['plan_short'] / weeks:.0f} <span class='muted'>vs {s['base_short'] / weeks:.0f}</span></td>"
                    + "".join(f"<td>${s_saved * c * 52:,.0f}</td>" for c in (0.75, 1.00, 1.50)) + "</tr>")

    compare = []
    base_t = None
    for k, label in STEPS.items():
        c = totals(planner.backtest(sales, planner.SERVICE_LEVEL, planner.HOLD_MINUTES, plan_start=plan_start, step=k))
        base_t = base_t or c
        cw = c["days"] / 7 / len(results)
        mark = ' <span class="chip used">in use</span>' if k == step else ""
        compare.append(f"<tr><th scope='row'>{label}{mark}</th><td>{c['plan_waste'] / cw:.0f}</td><td>{c['plan_short'] / cw:.0f}</td>"
                       f"<td>{c['plan_lunch_out_days']}</td><td>{c['plan_loads'] / cw / 7 / len(results):.1f}</td>"
                       f"<td>${(c['base_waste'] - c['plan_waste']) / cw * cost * 52:,.0f}</td></tr>")
    bw = base_t["days"] / 7 / len(results)
    compare.insert(0, f"<tr class='base'><th scope='row'>Today: 24 every hour</th><td>{base_t['base_waste'] / bw:.0f}</td>"
                      f"<td>{base_t['base_short'] / bw:.0f}</td><td>{base_t['base_lunch_out_days']}</td>"
                      f"<td>{base_t['base_loads'] / bw / 7 / len(results):.1f}</td><td>&ndash;</td></tr>")

    rows = plan[store].get(day, [])
    schedule_note = ("is still on 24 every hour" if not plan_start
                     else f"switched to this plan on {plan_start:%b %d}")
    body = f"""{alerts}
<section class="owner-head"><div><h1>What the new plan is worth</h1>
<p class="muted">The last {test_days} days, one week at a time: each week planned only from the weeks before it, then the plan
and today's schedule run through the same simulation (same demand, same {planner.HOLD_MINUTES}-minute hold).</p></div>
<a class="button ghost" href="#settings">Data &amp; settings</a></section>
<section class="kpis">{kpis}</section>
<section class="owner-grid">
<div class="card"><h2>Thrown out per week, by store</h2>
<p class="legend"><span class="key base"></span>Now: 24 every hour <span class="key plan"></span>Plan</p>
{bars_by_store(results)}</div>
<div class="card"><h2>Pieces cooked per hour</h2>
{store_day_picker('/owner', stores, store, day, next_day, extra)}
<p class="legend"><span class="key plan"></span>Plan &middot; {esc(store)} {DAY_NAMES[day]} <span class="key line"></span>Now: 24 every hour</p>
{hourly_chart(rows)}
<p class="muted small">Chicken moves out of the quiet afternoon and into the lunch and dinner peaks.</p></div>
</section>
<section class="card"><h2>Store by store, per week</h2><div class="table-wrap"><table>
<thead><tr><th>Store</th><th>Schedule</th><th>Cooked</th><th>Thrown out</th><th>Customers short</th><th>Days out at lunch</th><th>Fryer loads</th></tr></thead>
<tbody>{''.join(store_rows)}</tbody></table></div></section>
<section class="card"><h2>Batch standard</h2>
<p class="muted small">Both stores, per week, same test. Standard baskets make every drop and every "if low" extra a fixed size the
kitchen can learn; they give up a little of the theoretical saving. Recommended: baskets of 6 (an operating standard we propose, not a constraint from the owner).</p>
<div class="table-wrap"><table><thead><tr><th>Schedule</th><th>Thrown out</th><th>Customers short</th><th>Days out at lunch (of {t['days']})</th>
<th>Fryer loads / store / day</th><th>Saving / yr at ${cost:.2f}</th></tr></thead><tbody>{''.join(compare)}</tbody></table></div></section>
<section class="owner-grid">
<div class="card"><h2>How sure is this?</h2>
<p class="muted small">Coverage: how busy an hour the plan cooks for before the "if low" rule kicks in.</p>
<div class="table-wrap"><table><thead><tr><th>Coverage</th><th>Pcs saved / wk</th><th>Short / wk</th>
<th>$/yr at $0.75</th><th>$/yr at $1.00</th><th>$/yr at $1.50</th></tr></thead><tbody>{''.join(sens)}</tbody></table></div></div>
<div class="card"><h2>Facts and assumptions</h2><ul class="facts">
<li><span class="chip fact">Data</span><span>Pieces sold per store, day and hour, {first:%b %d} to {last:%b %d}.</span></li>
<li><span class="chip fact">Confirmed</span><span>Batches up to {planner.MAX_BATCH}, {planner.COOK_MINUTES} min to cook, {planner.HOLD_MINUTES}-min hold; today 24 every hour, 11 AM to 8 PM.</span></li>
<li><span class="chip est">Estimated</span><span>Demand in hours that sold out (sales only show a minimum); sales even within each half hour.</span></li>
<li><span class="chip assume">Proposed</span><span>{STEPS[step]}: our recommended operating standard, not a constraint from the owner.</span></li>
<li><span class="chip assume">Assumed</span><span>${cost:.2f} per piece; next week looks like the last {planner.HISTORY_WEEKS} weeks; the kitchen follows the drops and the "if low" rule; the kitchen {schedule_note}.</span></li>
<li><span class="chip assume">Not valued</span><span>Lost sales are counted in pieces, not dollars: no menu prices in the data.</span></li>
</ul></div></section>
{settings}"""
    return page("Owner", "owner", body, query)


# ---------------------------------------------------------------- server

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        if url.path == "/":
            self.respond(200, kitchen(query))
        elif url.path == "/owner":
            self.respond(200, owner(query))
        elif url.path == "/static/app.css":
            self.respond(200, (STATIC / "app.css").read_text(encoding="utf-8"), "text/css")
        else:
            self.send_error(404)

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

    def respond(self, status, body, content_type="text/html"):
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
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
