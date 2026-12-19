"""Self-contained HTML report: inline CSS, SVG charts and a little JS (metric toggle, tooltips, sortable tables).
No external requests. Charts follow one palette (light and dark mode via CSS variables)."""
import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime, time as dtime, timedelta

import pricing
import stats as S
import windows as W
from svg import Svg, esc

GROUP_CLASS = {"main": "g-main", "sub": "g-sub", "compact": "g-compact"}
LEVELS = 6
ROW_LIMIT = 8          # rows shown in long tables before "Show all"
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

CSS = """
:root { color-scheme: light;
  --surface:#ffffff; --page:#f9f9f9; --ink:#191919; --ink2:#666666; --grid:#e7e7e7; --axis:#c2c2c2;
  --border:rgba(11,11,11,.10); --s1:#257de0; --s2:#f47230; --s3:#00b894; --s4:#f2a600; --s5:#ee7fac;
  --s6:#008a17; --s7:#6a4ce2; --s8:#ec4647; --crit:#dc3c3d; --band:rgba(37,125,224,.07); --band2:rgba(37,125,224,.13);
  --l0:#efefef; --l1:#cce3fd; --l2:#9dc8f7; --l3:#6aabf1; --l4:#338ced; --l5:#2370cd; --l6:#0f4a96; }
@media (prefers-color-scheme: dark) { :root { color-scheme: dark;
  --surface:#191919; --page:#0b0b0b; --ink:#efefef; --ink2:#9c9c9c; --grid:#303030; --axis:#474747;
  --border:rgba(255,255,255,.10); --s1:#338ced; --s2:#e76624; --s3:#00a888; --s4:#d28e05; --s5:#e24d8b;
  --s6:#0aac23; --s7:#9887ef; --s8:#eb6263; --crit:#dc3c3d; --band:rgba(51,140,237,.10); --band2:rgba(51,140,237,.20);
  --l0:#262626; --l1:#0e3d7e; --l2:#1757ac; --l3:#2370cd; --l4:#338ced; --l5:#6aabf1; --l6:#b6d5f8; } }
* { box-sizing: border-box; }
body { margin:0; background:var(--page); color:var(--ink); font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif; }
main { max-width:1180px; margin:0 auto; padding:24px 20px 60px; }
h1 { font-size:22px; margin:0 0 4px; } h2 { font-size:17px; margin:0 0 4px; } h3 { font-size:14px; margin:14px 0 6px; }
.sub { color:var(--ink2); margin:0 0 12px; }
section { background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:18px 20px; margin:16px 0; overflow-x:auto; }
nav { position:sticky; top:0; z-index:5; background:var(--page); padding:8px 0; display:flex; gap:6px; flex-wrap:wrap; align-items:center; }
nav a { color:var(--ink2); text-decoration:none; font-size:13px; padding:2px 8px; border-radius:6px; }
nav a:hover { background:var(--surface); color:var(--ink); }
.tiles { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; }
.tile { background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:12px 14px; }
.tile .label { color:var(--ink2); font-size:12px; } .tile .value { font-size:22px; font-weight:600; }
.tile.hero .value { font-size:30px; } .tile .value { white-space:nowrap; } .tile .note { color:var(--ink2); font-size:12px; }
.metrics { display:flex; gap:4px; flex-wrap:wrap; margin:6px 0 10px; }
.metrics button { font:inherit; font-size:12px; border:1px solid var(--border); background:var(--surface); color:var(--ink2);
  border-radius:6px; padding:3px 9px; cursor:pointer; }
.metrics button.on { color:var(--ink); border-color:var(--s1); font-weight:600; }
svg.chart { display:block; max-width:none; }
svg text { fill:var(--ink2); font-size:11px; font-family:inherit; }
svg text.ink { fill:var(--ink); }
.cell[data-l="0"] { fill:var(--l0); } .cell[data-l="1"] { fill:var(--l1); } .cell[data-l="2"] { fill:var(--l2); }
.cell[data-l="3"] { fill:var(--l3); } .cell[data-l="4"] { fill:var(--l4); } .cell[data-l="5"] { fill:var(--l5); } .cell[data-l="6"] { fill:var(--l6); }
.cell:hover, [data-tip]:hover { stroke:var(--ink); stroke-width:1; }
.g-main { fill:var(--s1); } .g-sub { fill:var(--s2); } .g-compact { fill:var(--s3); } .prompt { fill:var(--ink); }
.band { fill:var(--band); } .band.anch { fill:var(--band2); }
.band-edge { stroke:var(--s1); stroke-width:1; } .band-edge.inf { stroke-dasharray:3 3; }
.gridl { stroke:var(--grid); stroke-width:1; } .axis { stroke:var(--axis); stroke-width:1; }
.ref { stroke:var(--ink2); stroke-width:1.5; stroke-dasharray:6 4; fill:none; }
.crit { fill:var(--crit); } .critl { stroke:var(--crit); stroke-width:2; }
.cum { stroke:var(--ink); stroke-width:1.5; fill:none; opacity:.55; }
.legend { display:flex; gap:14px; flex-wrap:wrap; color:var(--ink2); font-size:12px; margin:6px 0; align-items:center; }
.key { display:inline-block; width:10px; height:10px; border-radius:2px; vertical-align:-1px; margin-right:5px; }
.key.line { height:2px; width:14px; vertical-align:3px; }
.ramp { display:inline-flex; gap:2px; vertical-align:-1px; } .ramp i { width:10px; height:10px; border-radius:2px; display:inline-block; }
table { border-collapse:collapse; width:100%; font-size:13px; }
th, td { padding:4px 8px; border-bottom:1px solid var(--grid); text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }
th { color:var(--ink2); font-weight:500; cursor:pointer; user-select:none; position:sticky; top:0; background:var(--surface); }
th:first-child, td:first-child, td.l, th.l { text-align:left; }
th[data-dir="asc"]::after { content:" ▲"; } th[data-dir="desc"]::after { content:" ▼"; }
tr.total td { font-weight:600; }
.hb { display:grid; grid-template-columns:minmax(120px,max-content) 1fr max-content; gap:3px 10px; align-items:center; font-size:13px; }
.hb .b { height:10px; border-radius:0 4px 4px 0; background:var(--s1); min-width:1px; }
.hb .b.alt { background:var(--s2); } .hb .v { color:var(--ink2); font-variant-numeric:tabular-nums; text-align:right; }
.cols { display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:8px 28px; }
.compact table { font-size:12px; } .compact td.l { max-width:280px; overflow:hidden; text-overflow:ellipsis; }
.cols td { white-space:normal; } .cols td:last-child { white-space:nowrap; } .cols { overflow-wrap:anywhere; }
tr.more { display:none; } .expanded tr.more { display:table-row; }
.toggle { font:inherit; font-size:12px; margin-top:8px; border:1px solid var(--border); background:var(--surface); color:var(--ink2);
  border-radius:6px; padding:3px 10px; cursor:pointer; } .toggle:hover { color:var(--ink); }
.warn { color:var(--crit); font-weight:600; }
.note { color:var(--ink2); font-size:12px; }
#tip { position:fixed; pointer-events:none; z-index:10; background:var(--surface); color:var(--ink); border:1px solid var(--border);
  border-radius:6px; padding:5px 8px; font-size:12px; box-shadow:0 2px 10px rgba(0,0,0,.18); display:none; white-space:pre; }
"""

JS = """
const tip = document.getElementById('tip');
document.addEventListener('mouseover', e => {
  const t = e.target.closest('[data-tip]');
  if (!t) { tip.style.display = 'none'; return; }
  let s = t.dataset.tip;
  const scope = t.closest('.mscope'), m = scope && scope.dataset.metric;
  if (m && t.dataset['t' + m]) s = t.dataset['t' + m];
  tip.textContent = s; tip.style.display = 'block';
});
document.addEventListener('mousemove', e => {
  if (tip.style.display !== 'block') return;
  const x = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8);
  const y = e.clientY + 16 + tip.offsetHeight > innerHeight ? e.clientY - tip.offsetHeight - 10 : e.clientY + 16;
  tip.style.left = x + 'px'; tip.style.top = y + 'px';
});
// Each heat chart has its own metric buttons; a choice changes only that chart (.mscope).
function setMetric(scope, m) {
  scope.dataset.metric = m;
  scope.querySelectorAll('.cell').forEach(c => { c.dataset.l = c.dataset['l' + m] || '0'; });
  scope.querySelectorAll('.metrics button').forEach(b => b.classList.toggle('on', b.dataset.m === m));
  scope.querySelectorAll('[data-max]').forEach(el => { el.textContent = JSON.parse(el.dataset.max)[m] || ''; });
}
document.querySelectorAll('.metrics button').forEach(b => b.addEventListener('click', () => setMetric(b.closest('.mscope'), b.dataset.m)));
document.querySelectorAll('.mscope').forEach(sc => setMetric(sc, sc.dataset.metric));
document.querySelectorAll('table.sort').forEach(tab => {
  tab.querySelectorAll('th').forEach((th, i) => th.addEventListener('click', () => {
    const dir = th.dataset.dir === 'desc' ? 'asc' : 'desc';
    tab.querySelectorAll('th').forEach(h => delete h.dataset.dir); th.dataset.dir = dir;
    const body = tab.tBodies[0], rows = [...body.rows].filter(r => !r.classList.contains('total'));
    const key = r => { const c = r.cells[i]; return c.dataset.v !== undefined ? parseFloat(c.dataset.v) : c.textContent; };
    rows.sort((a, b) => { const x = key(a), y = key(b); const r = typeof x === 'number' ? x - y : String(x).localeCompare(y); return dir === 'asc' ? r : -r; });
    rows.forEach(r => body.insertBefore(r, body.querySelector('tr.total')));
    limitRows(tab);
  }));
});
// Long tables show only their first rows (data-limit) until expanded; sorting keeps the limit on the new order.
function limitRows(tab) {
  const n = parseInt(tab.dataset.limit || '0');
  if (!n) return;
  [...tab.tBodies[0].rows].filter(r => !r.classList.contains('total')).forEach((r, i) => r.classList.toggle('more', i >= n));
}
document.querySelectorAll('table[data-limit]').forEach(limitRows);
document.querySelectorAll('.toggle').forEach(b => b.addEventListener('click', () => {
  const box = b.closest('.limited'), open = box.classList.toggle('expanded');
  b.textContent = open ? b.dataset.less : b.dataset.more;
}));
"""


# ---------------------------------------------------------------- formatting
def e(v, digits=None):
    return pricing.fmt_e(v, digits)


def n(v):
    return f"{int(round(v)):,}".replace(",", " ")


def hm(minutes):
    minutes = int(minutes)
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


def metric_text(m, v):
    return {"cost": e(v), "responses": f"{n(v)} responses", "prompts": f"{n(v)} prompts",
            "output": f"{n(v)} output tokens", "active": f"{hm(v)} active"}[m]


def level(v, top):
    if not v or not top:
        return 0
    return max(1, min(LEVELS, math.ceil(LEVELS * math.sqrt(v / top))))


def ramp_legend():
    return ('<span class="ramp">' + "".join(f'<i style="background:var(--l{i})"></i>' for i in range(LEVELS + 1)) + "</span>")


def metric_buttons(active):
    return '<div class="metrics">' + "".join(
        f'<button data-m="{m}"{" class=on" if m == active else ""}>{esc(label)}</button>' for m, label in S.METRICS.items()) + "</div>"


def cell_attrs(vals, tops, label):
    """data-l<metric> levels and data-t<metric> tooltips for a heat cell."""
    a = {}
    for m in S.METRICS:
        v = vals.get(m, 0)
        a[f"data-l{m}"] = level(v, tops[m])
        a[f"data-t{m}"] = f"{label}\n{metric_text(m, v)}" if v else f"{label}\nno activity"
    return a


def section(id_, title, sub, body):
    return f'<section id="{id_}"><h2>{esc(title)}</h2>' + (f'<p class="sub">{sub}</p>' if sub else "") + body + "</section>"


def table(head, rows, cls="sort", total=None, left=1, limit=0, what="rows"):
    """head: column titles; rows: lists of (text, sort value or None). The first `left` columns are left-aligned.
    limit: show only the first `limit` rows, with a button to show all (`what` names the rows on it)."""
    h = "".join(f'<th class="{"l" if i < left else ""}">{esc(t)}</th>' for i, t in enumerate(head))
    body = []
    for r in rows + ([total] if total else []):
        tds = "".join(f'<td class="{"l" if i < left else ""}"' + (f' title="{esc(t)}"' if i < left else "")
                      + (f' data-v="{v}"' if v is not None else "") + f">{esc(t)}</td>"
                      for i, (t, v) in enumerate(r))
        body.append(f'<tr{" class=total" if r is total else ""}>{tds}</tr>')
    tab = (f'<table class="{cls}"' + (f' data-limit="{limit}"' if limit and len(rows) > limit else "")
           + f'><thead><tr>{h}</tr></thead><tbody>{"".join(body)}</tbody></table>')
    if not limit or len(rows) <= limit:
        return tab
    more, less = f"Show all {len(rows)} {what}", f"Show only the first {limit}"
    return (f'<div class="limited">{tab}<button class="toggle" data-more="{esc(more)}" data-less="{esc(less)}">'
            f'{esc(more)}</button></div>')


def hbars(items, fmt, alt=False):
    """[(label, value)] as a horizontal bar list."""
    if not items:
        return '<p class="note">none</p>'
    top = max(v for _, v in items) or 1
    out = ['<div class="hb">']
    for label, v in items:
        out.append(f'<div>{esc(label)}</div><div><div class="b{" alt" if alt else ""}" style="width:{100 * v / top:.1f}%"></div></div>'
                   f'<div class="v">{esc(fmt(v))}</div>')
    return "".join(out) + "</div>"


def legend_groups(prompts=True, limits=True, bands=False):
    parts = ['<span><i class="key" style="background:var(--s1)"></i>main agent</span>',
             '<span><i class="key" style="background:var(--s2)"></i>subagents</span>',
             '<span><i class="key" style="background:var(--s3)"></i>compaction</span>']
    if prompts:
        parts.append('<span><i class="key" style="background:var(--ink);width:3px"></i>your prompt</span>')
    if bands:
        parts.append('<span><i class="key" style="background:var(--band2);border:1px solid var(--s1)"></i>5h window (exact)</span>')
        parts.append('<span><i class="key" style="background:var(--band);border:1px dashed var(--s1)"></i>5h window (inferred)</span>')
    if limits:
        parts.append('<span><i class="key" style="background:var(--crit)"></i>⛔ usage limit hit</span>')
    return '<div class="legend">' + "".join(parts) + "</div>"


# ---------------------------------------------------------------- barcode rows
def barcode(svg, y, h, t0, t1, x0, width, items, tz, prompt_h=None):
    """Draw activity ticks of items [(ts, kind, eur, group)] between t0 and t1 into a row.
    Ticks are binned per pixel column and group; opacity grows with the cost in the column."""
    span = t1 - t0
    cols = defaultdict(lambda: [0, 0.0])
    prompts = {}
    for ts, kind, cost, group in items:
        if not t0 <= ts < t1:
            continue
        px = int((ts - t0) / span * width)
        if kind == "prompt":
            prompts[px] = ts
        else:
            c = cols[(px, group)]
            c[0] += 1
            c[1] += cost
    top = max((c[1] for c in cols.values()), default=0) or 1
    order = {"compact": 0, "sub": 1, "main": 2}
    for (px, group), (cnt, cost) in sorted(cols.items(), key=lambda kv: order[kv[0][1]]):
        op = 0.35 + 0.65 * min(1, math.sqrt(cost / top))
        ts = t0 + (px + 0.5) / width * span
        label = {"main": "main agent", "sub": "subagents", "compact": "compaction"}[group]
        svg.rect(x0 + px, y + 3, 1.2, h - 6, class_=GROUP_CLASS[group], opacity=f"{op:.2f}",
                 data_tip=f"{datetime.fromtimestamp(ts, tz):%a %d.%m. %H:%M} · {label}\n{cnt} responses · {e(cost)}")
    ph = prompt_h or h
    for px, ts in prompts.items():
        svg.rect(x0 + px - 0.5, y + (h - ph) / 2, 2, ph, class_="prompt", data_tip=f"{datetime.fromtimestamp(ts, tz):%a %d.%m. %H:%M:%S} · your prompt")


def limit_marks(svg, y, h, t0, t1, x0, width, hits, tz):
    for hit, typ, reset in hits:
        if t0 <= hit < t1:
            x = x0 + (hit - t0) / (t1 - t0) * width
            label = "5h limit" if typ == "five_hour" else "weekly limit"
            svg.line(x, y, x, y + h, class_="critl")
            svg.el("path", d=f"M{x - 5:.1f},{y - 1:.1f} L{x + 5:.1f},{y - 1:.1f} L{x:.1f},{y + 6:.1f} Z", class_="crit",
                   data_tip=f"⛔ {label} hit {datetime.fromtimestamp(hit, tz):%a %d.%m. %H:%M}\nresets {datetime.fromtimestamp(reset, tz):%a %d.%m. %H:%M}")


def items_of(D):
    return [(ts, kind, pricing.eur(c or 0), group) for ts, c, kind, si, model, group, out in D["events"]]


# ---------------------------------------------------------------- sections
def kpis(D):
    use = D["usage"]
    hits5 = sum(1 for h in D["limit_hits"] if h[1] == "five_hour")
    hits7 = sum(1 for h in D["limit_hits"] if h[1] == "seven_day")
    tz = D["tz"]
    days_active = sum(1 for v in D["day"].values() if v["responses"])
    span = (datetime.fromtimestamp(D["last"], tz).date() - datetime.fromtimestamp(D["first"], tz).date()).days + 1
    sub = D["groups"]["sub"].usd["total"]
    b = D["budget"]
    tiles = [
        ("hero", "Cost at API prices", "≈ " + pricing.fmt_eur(D["total_usd"]), f"{e(pricing.eur(D['total_usd']) / max(days_active, 1))} per active day"),
        ("", "Active days", f"{days_active} / {span}", f"{hm(D['active_minutes'])} Claude working"),
        ("", "Sessions", n(len(D["sessions"])), f"{n(use['turn_kinds']['user'])} prompts"),
        ("", "Subagents", pricing.fmt_eur(sub), f"{sum(use['agent_types'].values())} agents · {len(use['workflows'])} workflow runs"),
        ("", "5h windows", str(len(D["windows"])), f"{hits5} hit the limit" if hits5 else "no limit hit"),
        ("", "Weekly limit", f"{hits7}× hit" if hits7 else "not hit", f"resets {datetime.fromtimestamp(D['week_anchor'], tz):%a %H:%M}"),
    ]
    if b:
        tiles.append(("", "5h limit reached after", f"≈ {e(b['median'])}", f"{e(b['min'])}–{e(b['max'])} API-equivalent, {b['n']} windows"))
    return '<div class="tiles">' + "".join(
        f'<div class="tile {c}"><div class="label">{esc(l)}</div><div class="value">{esc(v)}</div><div class="note">{esc(no)}</div></div>'
        for c, l, v, no in tiles) + "</div>"


def calendar(D, metric):
    tz = D["tz"]
    d0 = datetime.fromtimestamp(D["first"], tz).date()
    d1 = datetime.fromtimestamp(D["last"], tz).date()
    start = d0 - timedelta(days=d0.weekday())
    weeks = (d1 - start).days // 7 + 1
    cs, gap, left, top = 14, 3, 34, 22
    svg = Svg(max(left + weeks * (cs + gap) + 10, 220), top + 7 * (cs + gap) + 6, "Activity per day")
    tops = {m: max((v.get(m, 0) for v in D["day"].values()), default=0) for m in S.METRICS}
    for i, wd in enumerate(WEEKDAYS):
        if i % 2 == 0:
            svg.text(0, top + i * (cs + gap) + cs - 3, wd)
    last_month = None
    for w in range(weeks):
        for i in range(7):
            d = start + timedelta(days=w * 7 + i)
            if d < d0 or d > d1:
                continue
            if d.month != last_month and i == 0 or (w == 0 and i == 0):
                svg.text(left + w * (cs + gap), 12, f"{d:%b %Y}" if d.month == 1 or last_month is None else f"{d:%b}")
                last_month = d.month
            vals = D["day"].get(d.isoformat(), {})
            label = f"{d:%a %d.%m.%Y}" + (f" · {D['day_sessions'].get(d.isoformat(), 0)} sessions" if vals else "")
            a = cell_attrs(vals, tops, label)
            attrs = " ".join(f'{k}="{esc(v)}"' for k, v in a.items())
            svg.raw(f'<rect class="cell" x="{left + w * (cs + gap)}" y="{top + i * (cs + gap)}" width="{cs}" height="{cs}" rx="3" '
                    f'data-l="{a["data-l" + metric]}" data-tip="{esc(label)}" {attrs}/>')
    maxes = json.dumps({m: f"max {metric_text(m, tops[m])}/day" for m in S.METRICS})
    return (f'<div class="mscope" data-metric="{esc(metric)}">' + metric_buttons(metric) + svg.render() +
            f'<div class="legend"><span>less {ramp_legend()} more</span><span data-max="{esc(maxes)}"></span>'
            f'<span>Weekly windows start {esc(datetime.fromtimestamp(D["week_anchor"], tz).strftime("%a %H:%M"))} ({esc(D["week_source"])}).</span></div></div>')


def punchcard(D, metric):
    cs, gap, left, top = 26, 3, 36, 18
    svg = Svg(left + 24 * (cs + gap) + 4, top + 7 * (cs - 8 + gap) + 4, "Activity by weekday and hour")
    tops = {m: max((v.get(m, 0) for v in D["how"].values()), default=0) for m in S.METRICS}
    ch = cs - 8
    maxes = json.dumps({m: f"max {metric_text(m, tops[m])} in one hour slot" for m in S.METRICS})
    for h in range(0, 24, 3):
        svg.text(left + h * (cs + gap), 11, f"{h:02d}:00")
    for i, wd in enumerate(WEEKDAYS):
        svg.text(0, top + i * (ch + gap) + ch - 5, wd)
        for h in range(24):
            vals = D["how"].get((i, h), {})
            label = f"{wd} {h:02d}:00–{h + 1:02d}:00 (all weeks)"
            a = cell_attrs(vals, tops, label)
            attrs = " ".join(f'{k}="{esc(v)}"' for k, v in a.items())
            svg.raw(f'<rect class="cell" x="{left + h * (cs + gap)}" y="{top + i * (ch + gap)}" width="{cs}" height="{ch}" rx="3" '
                    f'data-l="{a["data-l" + metric]}" data-tip="{esc(label)}" {attrs}/>')
    return (f'<div class="mscope" data-metric="{esc(metric)}">' + metric_buttons(metric) + svg.render()
            + f'<div class="legend"><span>less {ramp_legend()} more</span><span data-max="{esc(maxes)}"></span></div></div>')


def day_barcodes(D, max_days=62):
    tz = D["tz"]
    items = items_of(D)
    days = sorted(k for k, v in D["day"].items() if v["responses"] or v["prompts"])
    shown = days[-max_days:]
    left, width, rh, gap, top = 92, 960, 18, 4, 20
    right = 70
    svg = Svg(left + width + right, top + len(shown) * (rh + gap) + 4, "Activity per day over 24 hours")
    for h in range(0, 25, 3):
        x = left + h / 24 * width
        svg.line(x, top - 4, x, top + len(shown) * (rh + gap), class_="gridl")
        svg.text(x - 12, 11, f"{h:02d}:00")
    for r, k in enumerate(shown):
        d = date.fromisoformat(k)
        t0 = datetime.combine(d, dtime(0), tz).timestamp()
        t1 = datetime.combine(d + timedelta(days=1), dtime(0), tz).timestamp()
        y = top + r * (rh + gap)
        svg.text(0, y + rh - 5, f"{d:%a %d.%m.%y}", class_="ink" if d.weekday() < 5 else None)
        svg.line(left, y + rh, left + width, y + rh, class_="gridl")
        for x in D["windows"]:
            a, b = max(x["start"], t0), min(x["end"], t1)
            if a >= b:
                continue
            xa, xb = left + (a - t0) / (t1 - t0) * width, left + (b - t0) / (t1 - t0) * width
            tipx = (f"5h window {datetime.fromtimestamp(x['start'], tz):%a %H:%M} → {datetime.fromtimestamp(x['end'], tz):%H:%M}"
                    f" ({'exact' if x['anchored'] else 'inferred'})\n{e(x['cost'])} · {x['label']}")
            svg.rect(xa, y, xb - xa, rh, class_="band anch" if x["anchored"] else "band", data_tip=tipx)
            if x["start"] >= t0:
                svg.line(xa, y, xa, y + rh, class_="band-edge" + ("" if x["anchored"] else " inf"))
        barcode(svg, y, rh, t0, t1, left, width, items, tz)
        limit_marks(svg, y, rh, t0, t1, left, width, D["limit_hits"], tz)
        v = D["day"][k]
        svg.text(left + width + 8, y + rh - 5, e(v["cost"]), class_="ink")
    note = f"Showing the last {len(shown)} of {len(days)} active days. " if len(days) > len(shown) else ""
    return legend_groups(bands=True) + svg.render() + f'<p class="note">{note}Each tick is one pixel column (≈ 1.5 min); darker = more cost in that minute.</p>'


def window_rows(D, max_rows=80):
    tz = D["tz"]
    items = items_of(D)
    wins = D["windows"][-max_rows:]
    left, width, rh, gap, top, right = 140, 700, 20, 5, 20, 270
    top_cost = max((x["cost"] for x in wins), default=0) or 1
    svg = Svg(left + width + right, top + len(wins) * (rh + gap) + 4, "Activity inside each 5-hour window")
    for h in range(0, 6):
        x = left + h / 5 * width
        svg.line(x, top - 4, x, top + len(wins) * (rh + gap), class_="gridl")
        svg.text(x - 6, 11, f"+{h}h")
    for r, x in enumerate(wins):
        y = top + r * (rh + gap)
        t0, t1 = x["start"], x["start"] + W.FIVE_H
        svg.text(0, y + rh - 6, f"{datetime.fromtimestamp(t0, tz):%a %d.%m. %H:%M}", class_="ink")
        svg.rect(left, y, (x["end"] - t0) / W.FIVE_H * width, rh,
                 class_="band anch" if x["anchored"] else "band",
                 data_tip=(f"{'exact window (from a usage limit)' if x['anchored'] else 'inferred window'}"
                           + (" · started before the first local activity (other device?)" if x["elsewhere"] else "")
                           + (" · cut short by the next exact window" if x["clipped"] else "")
                           + f"\n{x['responses']} responses · {x['prompts']} prompts · {x['sessions']} sessions · {hm(x['active'])} active"))
        barcode(svg, y, rh, t0, t1, left, width, items, tz, prompt_h=rh)
        # cumulative cost line, one scale for all rows
        pts, acc = [(left, y + rh)], 0.0
        for ts, kind, cost in x["times"]:
            if kind == "prompt":
                continue
            acc += cost
            pts.append((left + (ts - t0) / W.FIVE_H * width, y + rh - acc / top_cost * (rh - 2)))
        if len(pts) > 1:
            svg.el("polyline", points=" ".join(f"{a:.1f},{b:.1f}" for a, b in pts), class_="cum")
        limit_marks(svg, y, rh, t0, t1, left, width, D["limit_hits"], tz)
        mark = ("⛔ " if x["hit"] or x["hit7"] else "") + x["label"]
        svg.text(left + width + 10, y + rh - 6, e(x["cost"]), class_="ink")
        svg.text(left + width + 70, y + rh - 6, mark + (" · other device?" if x["elsewhere"] else ""))
    # aggregate: cost per half hour over all windows
    bins = [sum(x["bins"][i] for x in D["windows"]) for i in range(W.BINS)]
    agg = Svg(left + width + right, 130, "Cost per half hour, summed over all 5h windows")
    top_b = max(bins) or 1
    bw = width / W.BINS
    for i, v in enumerate(bins):
        h = v / top_b * 90
        agg.bar(left + i * bw + bw * 0.2, 10 + 90 - h, min(24, bw * 0.6), h, class_="g-main",
                data_tip=f"+{i * 30 // 60}h{i * 30 % 60:02d} – +{(i + 1) * 30 // 60}h{(i + 1) * 30 % 60:02d}\n{e(v)} over {len(D['windows'])} windows")
        agg.text(left + i * bw + bw * 0.2, 116, f"+{i * 30 // 60}:{i * 30 % 60:02d}")
    agg.line(left, 100, left + width, 100, class_="axis")
    agg.text(0, 60, "all windows", class_="ink")
    hits = [x for x in D["windows"] if x["hit"]]
    budget = ""
    if D["budget"]:
        b = D["budget"]
        budget = (f'<p>Windows that hit the 5h limit used <b>≈ {e(b["min"])} – {e(b["max"])}</b> (median {e(b["median"])}) at API prices before the limit, '
                  f'reached after {", ".join(x["label"].split("after ")[-1] for x in hits)}. A rough measure of the 5h budget in API-equivalent euros; '
                  'the real limit counts usage differently (and includes use on other devices).</p>')
    labels = Counter(x["label"] if not x["label"].startswith(("limit", "weekly")) else "hit a limit" for x in D["windows"])
    prof = " · ".join(f"{v}× {k}" for k, v in labels.most_common())
    note = f"Showing the last {len(wins)} of {len(D['windows'])} windows. " if len(D["windows"]) > len(wins) else ""
    return (legend_groups(bands=True) + '<div class="legend"><span><i class="key line" style="background:var(--ink);opacity:.55"></i>cumulative cost (same scale in all rows)</span></div>'
            + svg.render() + f'<p class="note">{note}Profiles: {esc(prof)}.</p><h3>Where in the window the cost falls</h3>' + agg.render() + budget)


def week_rows(D):
    tz = D["tz"]
    items = items_of(D)
    left, width, rh, gap, top, right = 120, 840, 24, 6, 20, 150
    weeks = D["weeks"]
    svg = Svg(left + width + right, top + len(weeks) * (rh + gap) + 4, "Activity inside each weekly window")
    a0 = weeks[0]["start"]
    for dd in range(8):
        x = left + dd / 7 * width
        svg.line(x, top - 4, x, top + len(weeks) * (rh + gap), class_="gridl")
        if dd < 7:
            svg.text(x + 4, 11, f"{datetime.fromtimestamp(a0 + dd * 86400, tz):%a %H:%M}")
    top_cost = max((w["cost"] for w in weeks), default=0) or 1
    for r, w in enumerate(weeks):
        y = top + r * (rh + gap)
        svg.text(0, y + rh - 8, f"{datetime.fromtimestamp(w['start'], tz):%d.%m.%y} →", class_="ink")
        for x in D["windows"]:
            a, b = max(x["start"], w["start"]), min(x["end"], w["end"])
            if a < b:
                svg.rect(left + (a - w["start"]) / W.WEEK * width, y, (b - a) / W.WEEK * width, rh, class_="band anch" if x["anchored"] else "band")
        barcode(svg, y, rh, w["start"], w["end"], left, width, items, tz, prompt_h=rh * 0.6)
        limit_marks(svg, y, rh, w["start"], w["end"], left, width, D["limit_hits"], tz)
        bw = w["cost"] / top_cost * 60
        svg.bar(left + width + 10, y + 4, bw, rh - 8, r=0, class_="g-main", opacity="0.85",
                data_tip=f"{e(w['cost'])} · {len(w['days'])} days active · {hm(w['active'])} · {w['windows']} 5h windows")
        svg.text(left + width + 76, y + rh - 8, e(w["cost"]), class_="ink")
    return legend_groups(bands=True) + svg.render()


def months(D):
    tz = D["tz"]
    out = ['<div class="cols">']
    top = max((v["cost"] for v in D["day"].values()), default=0) or 1
    for mk, m in D["months"].items():
        y0, mo = int(mk[:4]), int(mk[5:])
        first = date(y0, mo, 1)
        nd = ((first.replace(day=28) + timedelta(days=4)).replace(day=1) - first).days
        bw, gap, h = 9, 2, 80
        svg = Svg(30 + nd * (bw + gap) + 4, h + 34, f"Cost per day in {mk}")
        svg.line(30, h + 8, 30 + nd * (bw + gap), h + 8, class_="axis")
        svg.text(0, 14, e(top, 0))
        svg.line(30, 10, 30 + nd * (bw + gap), 10, class_="gridl")
        for d in range(nd):
            day = first + timedelta(days=d)
            v = D["day"].get(day.isoformat(), {})
            c = v.get("cost", 0)
            hh = c / top * (h - 2)
            x = 30 + d * (bw + gap)
            if c:
                svg.bar(x, h + 8 - hh, bw, hh, r=3, class_="g-main",
                        data_tip=f"{day:%a %d.%m.%Y}\n{e(c)} · {n(v.get('responses', 0))} responses · {hm(v.get('active', 0))} active")
            if d % 7 == 0 or d == nd - 1:
                svg.text(x, h + 24, f"{d + 1}")
            if day.weekday() >= 5:
                svg.rect(x, h + 10, bw, 2, fill="var(--grid)")
        out.append(f'<div><h3>{first:%B %Y} · {esc(e(m["cost"]))} · {m["days"]} active days · {esc(hm(m["active"]))}</h3>{svg.render()}</div>')
    out.append("</div>")
    return "".join(out) + '<p class="note">One scale for all months. Grey marks under the axis: weekends.</p>'


def models_section(D):
    models = sorted(D["models"].items(), key=lambda kv: -sum(t.usd["total"] for t in kv[1].values()))
    slot = {S.short_model(m): f"var(--s{i + 1})" if i < 7 else "var(--ink2)" for i, (m, _) in enumerate(models)}
    rows = []
    for m, toks in models:
        allt = S.Tokens()
        for t in toks.values():
            allt += t
        unpriced = allt.n["unpriced"]
        rows.append([(S.short_model(m), None), (n(allt.n["calls"]), allt.n["calls"]),
                     (n(toks["main"].n["calls"]), toks["main"].n["calls"]), (n(toks["sub"].n["calls"]), toks["sub"].n["calls"]),
                     (n(allt.context), allt.context), (n(allt.n["output"]), allt.n["output"]), (n(allt.n["thinking"]), allt.n["thinking"]),
                     (pricing.fmt_eur(allt.usd["total"]) if not unpriced else "? (no price)", allt.usd["total"])])
    t_models = table(["Model", "Responses", "Main", "Subagents", "Context tokens", "Output", "Thinking", "Cost (≈)"], rows)

    # token table like the export's
    G = D["groups"]
    groups = [g for g in S.GROUPS if G[g].n["calls"]]
    trows = [[("API responses", None)] + [(n(G[g].n["calls"]), None) for g in groups] + [("", None), ("", None)]]
    for key, label in S.TOKEN_ROWS:
        usd = sum(G[g].usd[key] for g in groups)
        tok = sum(G[g].priced[key] for g in groups)
        trows.append([(label, None)] + [(n(G[g].n[key]), None) for g in groups]
                     + [(pricing.fmt_eur(usd), None), (pricing.fmt_eur(usd / tok * 1e6) if tok else "", None)])
    total = [("Total", None)] + [(pricing.fmt_eur(G[g].usd["total"]), None) for g in groups] + [(pricing.fmt_eur(D["total_usd"]), None), ("", None)]
    t_tokens = table(["Tokens"] + [S.GROUP_LABEL[g] for g in groups] + ["Cost (≈)", "Rate per 1M"], trows, cls="", total=total)

    # stacked columns: cost per day by model
    tz = D["tz"]
    d0 = datetime.fromtimestamp(D["first"], tz).date()
    d1 = datetime.fromtimestamp(D["last"], tz).date()
    nd = (d1 - d0).days + 1
    width = 960
    step = max(4.0, min(28.0, width / nd))
    bw = min(24, step - 2)
    h, left = 150, 50
    svg = Svg(left + nd * step + 10, h + 40, "Cost per day by model")
    top = max((sum(v.values()) for v in D["day_models"].values()), default=0) or 1
    for frac in (0.5, 1):
        y = 10 + h - frac * h
        svg.line(left, y, left + nd * step, y, class_="gridl")
        svg.text(0, y + 4, e(top * frac, 0))
    for i in range(nd):
        day = d0 + timedelta(days=i)
        vals = D["day_models"].get(day.isoformat(), {})
        y = 10 + h
        order = [S.short_model(m) for m, _ in models]
        stack = [(m, vals[m]) for m in order if vals.get(m)]
        for j, (m, v) in enumerate(stack):
            hh = v / top * h
            seg_h = hh - (2 if j < len(stack) - 1 else 0)
            tipx = f"{day:%a %d.%m.} · {m}\n{e(v)} (day total {e(sum(vals.values()))})"
            if j == len(stack) - 1:
                svg.bar(left + i * step, y - hh, bw, hh, r=min(4, bw / 2), fill=slot[m], data_tip=tipx)
            else:
                svg.rect(left + i * step, y - seg_h, bw, max(seg_h, 0.5), fill=slot[m], data_tip=tipx)
            y -= hh
        every = max(1, math.ceil(42 / step))   # a label needs ~40 px
        if i % every == 0:
            svg.text(left + i * step, h + 26, f"{day:%d.%m.}")
    svg.line(left, 10 + h, left + nd * step, 10 + h, class_="axis")
    leg = '<div class="legend">' + "".join(f'<span><i class="key" style="background:{slot[S.short_model(m)]}"></i>{esc(S.short_model(m))}</span>' for m, _ in models) + "</div>"
    return (t_tokens + '<p class="note">Input, cache write and cache read together are the context sent with each request, summed over all requests. '
            'Compaction = the requests that summarize a conversation when its context is compacted.</p>'
            + "<h3>Per model</h3>" + t_models + "<h3>Cost per day by model</h3>" + leg + svg.render())


def usage_section(D):
    use = D["usage"]
    tk = use["turn_kinds"]
    turns = sum(tk.values())
    comp = use["compactions"]
    blocks = []
    facts = [("Prompts by you", tk["user"]), ("Turns started by task notifications", tk["notification"]),
             ("Turns continuing after a compaction", tk["compact"]), ("Turns in plan mode", use["plan_turns"]),
             ("Plans presented (ExitPlanMode)", use["plans_approved"]), ("Context compactions", sum(v for k, v in comp.items() if k != "while away")),
             ("… of them compacted while you were away", comp["while away"]),
             ("Resumes after a break (no usage limit)", D["resume_kinds"]["break"]),
             ("Resumes on a later day 🌙", D["resume_kinds"]["day"]),
             ("Resumes after a usage limit ⛔", D["resume_kinds"]["limit"]),
             ("Tool calls (main / subagents)", f"{n(sum(use['tools_main'].values()))} / {n(sum(use['tools_sub'].values()))}"),
             ("Failed tool calls (main / subagents)", f"{use['tool_errors']['main']} / {use['tool_errors']['sub']}")]
    blocks.append("<div><h3>Turns and modes</h3>" + table(["", ""], [[(k, None), (str(v), None)] for k, v in facts], cls="") +
                  f'<p class="note">{turns} turns in total. Entry points: ' + esc(", ".join(f"{k} ({v} sessions)" for k, v in use["entry"].most_common())) + "</p></div>")
    sk = [(f"/{k}", v) for k, v in use["commands"].most_common()] + [(f"Skill: {k}", v) for k, v in use["skills"].most_common()]
    blocks.append("<div><h3>Skills and slash commands</h3>" + hbars(sk, lambda v: f"{v}×") + "</div>")
    ag = [(k, v) for k, v in use["agent_types"].most_common()]
    blocks.append("<div><h3>Subagents by type</h3>" + hbars(ag, lambda v: f"{v} agents", alt=True) +
                  '<p class="note">Cost: ' + esc(", ".join(f"{k} {pricing.fmt_eur(v)}" for k, v in use["agent_cost"].most_common())) + "</p></div>")
    tools = (use["tools_main"] + use["tools_sub"]).most_common(15)
    blocks.append("<div><h3>Top tools (main + subagents)</h3>" + hbars(tools, lambda v: n(v)) + "</div>")
    errs = [(f"⛔ {k}", v) for k, v in use["fatal"].most_common()] + [(f"⚠ {k}", v) for k, v in use["retries"].most_common(8)]
    blocks.append("<div><h3>API errors</h3>" + hbars(errs, lambda v: f"{v}×") +
                  '<p class="note">⛔ ended a turn or subagent (usage limits included) · ⚠ retried automatically.</p></div>')
    out = '<div class="cols">' + "".join(blocks) + "</div>"
    if use["workflows"]:
        tz = D["tz"]
        rows = [[(w["name"], None), (D["sessions"][w["session"]]["project"], None),
                 (f"{datetime.fromtimestamp(w['start'], tz):%Y-%m-%d %H:%M}", w["start"]), (w["status"], None),
                 (str(w["agents"]), w["agents"]), (pricing.fmt_eur(w["cost"]), w["cost"])]
                for w in sorted(use["workflows"], key=lambda w: -w["start"])]
        out += ("<h3>Workflow runs</h3>" + '<p class="note">Latest first. Click a column title to sort.</p><div class="compact">'
                + table(["Workflow", "Project", "Start", "Status", "Agents", "Cost (≈)"], rows, left=2, limit=ROW_LIMIT, what="workflow runs") + "</div>")
    return out


def projects_section(D):
    rows = []
    for p in D["projects"]:
        rows.append([(p["project"], None), (str(p["sessions"]), p["sessions"]), (n(p["turns"]), p["turns"]),
                     (hm(p["active"]), p["active"]), (n(p["tok"].n["output"]), p["tok"].n["output"]),
                     (pricing.fmt_eur(p["sub_cost"]) if p["sub_cost"] else "–", p["sub_cost"]), (pricing.fmt_eur(p["cost"]), p["cost"]),
                     (f"{datetime.fromtimestamp(p['last'], D['tz']):%Y-%m-%d}", p["last"])])
    return table(["Project", "Sessions", "Prompts", "Active", "Output tokens", "Subagents", "Cost (≈)", "Last used"], rows)


def sessions_section(D):
    tz = D["tz"]
    rows = []
    for r in sorted(D["sessions"], key=lambda r: -r["start"]):
        models = ", ".join(m for m, _ in r["models"].most_common())
        rows.append([(f"{datetime.fromtimestamp(r['start'], tz):%Y-%m-%d %H:%M}", r["start"]), (r["project"], None), (r["sid"][:8], None),
                     (hm((r["end"] - r["start"]) // 60), r["end"] - r["start"]), (hm(r["active"]), r["active"]),
                     (str(r["user_turns"]), r["user_turns"]), (str(r["plan_turns"] or ""), r["plan_turns"]),
                     (S.resume_text(r), r["resumes"]), (str(r["compactions"] or ""), r["compactions"]),
                     (str(r["subagents"] or ""), r["subagents"]), (("⛔ " * bool(r["limits"])) + (str(r["fatal"]) if r["fatal"] else ""), r["fatal"]),
                     (models, None), (pricing.fmt_eur(r["cost"]), r["cost"])])
    return ('<div class="compact">' + table(["Start", "Project", "Session", "Wall time", "Active", "Prompts", "Plan", "Resumes",
                                           "Compactions", "Subagents", "Errors", "Models", "Cost (≈)"], rows, left=3, limit=ROW_LIMIT, what="sessions") + "</div>"
            + '<p class="note">Wall time: first to last record (incl. subagents). Active: minutes in which a turn or subagent was running. '
              'Resumes: prompts after a pause longer than --resume-gap (30 min), with how many came after a usage limit (⛔) '
              'and how many after a pause of at least --resume-day (🌙, 1 day). Errors: turns ended by an API error (⛔ = usage limit).</p>')


def render(D, metric="cost", title_paths=(), projects=()):
    tz = D["tz"]
    if not D["events"]:
        body = "<p>No Claude Code activity found for this selection.</p>"
        return f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Claude Code activity</title></head><body><main>{body}</main></body></html>"
    scope = ("Projects: " + ", ".join(projects)) if projects else ("Logs: " + ", ".join(title_paths)) if title_paths else "All sessions"
    head = (f"<h1>Claude Code activity</h1><p class='sub'>{datetime.fromtimestamp(D['first'], tz):%a %d.%m.%Y} → "
            f"{datetime.fromtimestamp(D['last'], tz):%a %d.%m.%Y} · times in {esc(str(tz))} · {esc(scope)} · "
            f"generated {datetime.now(tz):%Y-%m-%d %H:%M}</p>")
    nav = "<nav>" + "".join(f'<a href="#{i}">{t}</a>' for i, t in [
        ("calendar", "Calendar"), ("hours", "Hours"), ("days", "Days"), ("windows", "5h windows"), ("weeks", "Weeks"),
        ("months", "Months"), ("models", "Models & costs"), ("usage", "How"), ("projects", "Projects"), ("sessions", "Sessions")]) + "</nav>"
    parts = [
        head, nav, kpis(D),
        section("calendar", "Calendar", "One cell per day, Monday on top. Switch the metric with the buttons.", calendar(D, metric)),
        section("hours", "Weekdays × hours", "When during the week Claude was used, summed over all weeks. Switch the metric with the buttons.", punchcard(D, metric)),
        section("days", "Days, hour by hour", "Each row is a day from 00:00 to 24:00. Shaded: 5h usage windows (solid edge = exact, from a usage limit; dashed = inferred).", day_barcodes(D)),
        section("windows", "5-hour windows", "Each row is one 5h usage window, from its start. A window starts with the first request after the previous one ended (rounded down to 10 min); "
                "a usage limit's reset time gives it exactly. Inferred windows only see this computer: use on another device can start a window earlier.", window_rows(D)),
        section("weeks", "Weekly windows", f"Each row is one weekly usage window (resets {datetime.fromtimestamp(D['week_anchor'], tz):%A %H:%M}, {esc(D['week_source'])}).", week_rows(D)),
        section("months", "Months", "Cost per day at API prices.", months(D)),
        section("models", "Models, tokens and costs", "Estimated at Anthropic's list API prices for the raw tokens, converted to EUR: what the same requests would cost on the API, "
                "not what a subscription is billed.", models_section(D)),
        section("usage", "How Claude was used", "", usage_section(D)),
        section("projects", "Projects", "Click a column title to sort.", projects_section(D)),
        section("sessions", "Sessions", "Latest first. Click a column title to sort.", sessions_section(D)),
    ]
    return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>Claude Code activity</title><style>{CSS}</style></head><body><main>"
            + "".join(parts) + f"</main><div id='tip'></div><script>{JS}</script></body></html>")
