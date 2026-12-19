"""Compact terminal summary: totals, tokens and costs, models, projects, recent days, current windows."""
import time
from datetime import datetime, timedelta

import pricing
import stats as S

SPARK = " ▁▂▃▄▅▆▇█"
BAR = "█▉▊▋▌▍▎▏"


class Style:
    def __init__(self, on):
        self.on = on

    def __call__(self, text, *codes):
        return f"\033[{';'.join(codes)}m{text}\033[0m" if self.on and codes else str(text)

    def bold(self, t): return self(t, "1")
    def dim(self, t): return self(t, "2")
    def accent(self, t): return self(t, "36")
    def warn(self, t): return self(t, "33")
    def bad(self, t): return self(t, "31")


def fmt_n(n):
    return f"{int(n):,}".replace(",", " ")


def fmt_h(minutes):
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


def bar(frac, width):
    """Horizontal bar with eighth-block resolution."""
    cells = max(0.0, min(1.0, frac)) * width
    full = int(cells)
    rest = int((cells - full) * 8)
    return "█" * full + (BAR[8 - rest] if rest else "")


def spark(values):
    top = max(values) if values else 0
    return "".join(SPARK[0] if not v else SPARK[max(1, round(v / top * 8))] for v in values) if top else " " * len(values)


def table(rows, style, align=None, header=True):
    """rows: lists of str; first column left-aligned, others right-aligned unless align says otherwise."""
    import re
    plain = lambda s: re.sub(r"\033\[[0-9;]*m", "", s)
    widths = [max(len(plain(r[i])) for r in rows) for i in range(len(rows[0]))]
    out = []
    for n, r in enumerate(rows):
        cells = []
        for i, c in enumerate(r):
            pad = " " * (widths[i] - len(plain(c)))
            left = (align[i] == "<") if align else i == 0
            cells.append(c + pad if left else pad + c)
        line = "  ".join(cells).rstrip()
        out.append(style.dim(line) if header and n == 0 else line)
    return out


def render(D, style, top=10, all_projects=False, n_sessions=0):
    if not D["events"]:
        return "No Claude Code activity found for this selection."
    tz = D["tz"]
    loc = lambda t: datetime.fromtimestamp(t, tz)
    out = []
    use = D["usage"]
    prompts = use["turn_kinds"]["user"]
    hits5 = sum(1 for h in D["limit_hits"] if h[1] == "five_hour")
    hits7 = sum(1 for h in D["limit_hits"] if h[1] == "seven_day")
    out.append(style.bold("Claude Code activity") + style.dim(f" · {loc(D['first']):%Y-%m-%d} → {loc(D['last']):%Y-%m-%d} ({tz})"))
    facts = [f"{len(D['sessions'])} session{'s' if len(D['sessions']) != 1 else ''}", f"{fmt_n(prompts)} prompts", f"{fmt_h(D['active_minutes'])} active",
             style.bold("≈ " + pricing.fmt_eur(D["total_usd"])) + " at API prices"]
    lim = []
    if hits5:
        lim.append(style.bad(f"5h limit hit {hits5}×"))
    if hits7:
        lim.append(style.bad(f"weekly limit hit {hits7}×"))
    out += [" · ".join(facts) + (" · " + " · ".join(lim) if lim else ""), ""]

    # ---- tokens
    G = D["groups"]
    groups = [g for g in S.GROUPS if G[g].n["calls"]]
    rows = [["Tokens"] + [S.GROUP_LABEL[g] for g in groups] + ["Cost (≈)", "per 1M"]]
    rows.append(["API responses"] + [fmt_n(G[g].n["calls"]) for g in groups] + ["", ""])
    for key, label in S.TOKEN_ROWS:
        usd = sum(G[g].usd[key] for g in groups)
        tok = sum(G[g].priced[key] for g in groups)
        rate = pricing.fmt_eur(usd / tok * 1e6, 2) if tok else ""
        rows.append([label] + [fmt_n(G[g].n[key]) for g in groups] + [pricing.fmt_eur(usd), rate])
    rows.append([style.bold("Total")] + [pricing.fmt_eur(G[g].usd["total"]) for g in groups] + [style.bold(pricing.fmt_eur(D["total_usd"])), ""])
    out += table(rows, style) + [""]

    # ---- models
    models = sorted(D["models"].items(), key=lambda kv: -sum(t.usd["total"] for t in kv[1].values()))
    rows = [["Model", "Responses", "Output", "Main", "Subagents", "Cost (≈)", ""]]
    for m, toks in models:
        tot = sum(t.usd["total"] for t in toks.values())
        rows.append([S.short_model(m), fmt_n(sum(t.n["calls"] for t in toks.values())),
                     fmt_n(sum(t.n["output"] for t in toks.values())),
                     pricing.fmt_eur(toks["main"].usd["total"] + toks["compact"].usd["total"]),
                     pricing.fmt_eur(toks["sub"].usd["total"]) if toks["sub"].n["calls"] else "–",
                     pricing.fmt_eur(tot) if not sum(t.n["unpriced"] for t in toks.values()) else "?",
                     style.accent(bar(tot / D["total_usd"], 12)) if D["total_usd"] else ""])
    out += table(rows, style, align="<>>>>><") + [""]

    # ---- projects
    projs = D["projects"] if all_projects else D["projects"][:top]
    rows = [["Project", "Sessions", "Prompts", "Active", "Subagents", "Cost (≈)", ""]]
    for p in projs:
        rows.append([p["project"], str(p["sessions"]), fmt_n(p["turns"]), fmt_h(p["active"]),
                     pricing.fmt_eur(p["sub_cost"]) if p["sub_cost"] else "–", pricing.fmt_eur(p["cost"]),
                     style.accent(bar(p["cost"] / D["total_usd"], 12)) if D["total_usd"] else ""])
    rest = len(D["projects"]) - len(projs)
    out += table(rows, style, align="<>>>>><") + ([style.dim(f"… {rest} more (--by-project)")] if rest else []) + [""]

    # ---- sessions (optional)
    if n_sessions:
        rows = [["Session", "Project", "Start", "Prompts", "Active", "Resumes", "Compact.", "Cost (≈)"]]
        for r in sorted(D["sessions"], key=lambda r: r["start"])[-n_sessions:]:
            rows.append([r["sid"][:8], r["project"], f"{loc(r['start']):%m-%d %H:%M}", str(r["user_turns"]), fmt_h(r["active"]),
                         S.resume_text(r), str(r["compactions"] or ""), pricing.fmt_eur(r["cost"])])
        out += table(rows, style, align="<<<>>>>>") + [""]

    # ---- last 14 days
    today = loc(min(time.time(), D["last"] + 86400)).date()
    days = [today - timedelta(days=i) for i in range(13, -1, -1)]
    vals = [D["day"].get(d.isoformat(), {}).get("cost", 0) for d in days]
    act = [D["day"].get(d.isoformat(), {}).get("active", 0) for d in days]
    out.append(style.bold("Last 14 days") + style.dim(f"  {days[0]:%d.%m.} – {days[-1]:%d.%m.}  · max {pricing.fmt_e(max(vals))}/day"))
    out.append("  cost    " + style.accent(spark(vals)) + "   " + pricing.fmt_e(sum(vals)))
    out.append("  active  " + style.accent(spark(act)) + "   " + fmt_h(sum(act)))
    out.append("          " + style.dim("".join("MTWTFSS"[d.weekday()] for d in days)))
    out.append("")

    # ---- current week and 5h window
    now = time.time()
    wk = D["weeks"][-1]
    cur = wk["start"] <= now < wk["end"]
    out.append(style.bold("This week" if cur else "Last week") + style.dim(f"  {loc(wk['start']):%a %d.%m. %H:%M} → {loc(wk['end']):%a %d.%m. %H:%M}")
               + f"  · {len(wk['days'])} days active · {fmt_h(wk['active'])} · ≈ {pricing.fmt_e(wk['cost'])}"
               + (" · " + style.bad(f"{wk['hits5']}× 5h limit") if wk["hits5"] else "")
               + (" · " + style.bad("weekly limit hit") if wk["hits7"] else ""))
    w = D["windows"][-1]
    cur = w["start"] <= now < w["end"]
    kind = "exact (from a usage limit)" if w["anchored"] else "inferred"
    line = (style.bold("5h window " + ("now" if cur else "last")) + style.dim(f"  {loc(w['start']):%a %H:%M} → {loc(w['end']):%H:%M}, {kind}")
            + f"  · ≈ {pricing.fmt_e(w['cost'])} · {w['label']}")
    if cur:
        left = int((w["end"] - now) // 60)
        line += style.dim(f" · resets in {fmt_h(left)}")
    out.append(line)
    out.append("  " + style.accent(spark(w["bins"])) + style.dim("  (cost per 30 min)"))
    if D["budget"]:
        b = D["budget"]
        out.append(style.dim(f"  5h limit reached after ≈ {pricing.fmt_e(b['min'])}–"
                             f"{pricing.fmt_e(b['max'])} at API prices "
                             f"(median {pricing.fmt_e(b['median'])}, {b['n']} windows)"))
    out.append("")
    out.append(style.dim("Costs: Anthropic list prices for the raw tokens, not what a subscription is billed."))
    return "\n".join(out)
