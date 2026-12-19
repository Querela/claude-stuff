"""Aggregate parsed sessions into everything the reports show."""
import bisect
import os
from collections import Counter, defaultdict
from datetime import datetime

import pricing
import windows as W

GROUPS = ("main", "sub", "compact")          # main agent, subagents (incl. workflow agents), compaction calls
GROUP_LABEL = {"main": "Main agent", "sub": "Subagents", "compact": "Compaction"}
TOKEN_ROWS = (("input", "Input (uncached)"), ("cache_write", "Cache write"), ("cache_read", "Cache read"),
              ("output", "Output"), ("thinking", "… of which thinking"))
RESUME_LABEL = {"break": "after a break", "day": "on a later day", "limit": "after a usage limit"}
METRICS = {"cost": "Cost (€, API prices)", "responses": "API responses", "prompts": "Prompts",
           "output": "Output tokens", "active": "Active minutes"}


def short_model(m):
    return m.replace("claude-", "")


def project_name(cwd):
    home = os.path.expanduser("~")
    return "~" + cwd[len(home):] if cwd.startswith(home + "/") else cwd or "?"


class Tokens:
    """Token counts and USD costs per category for a set of responses."""

    def __init__(self):
        self.n = Counter()     # calls, input, cache_write, cache_read, output, thinking, unpriced
        self.usd = Counter()   # same categories + total
        self.priced = Counter()

    def add(self, r):
        _, model, inp, cw5, cw1h, cr, out, think, fast = r
        self.n["calls"] += 1
        vals = {"input": inp, "cache_write": cw5 + cw1h, "cache_read": cr, "output": out, "thinking": think}
        self.n.update(vals)
        c = pricing.cost_parts(model, inp, cw5, cw1h, cr, out, think, fast)
        if c is None:
            self.n["unpriced"] += 1
            return None
        self.usd.update(c)
        self.priced.update(vals)
        total = c["input"] + c["cache_write"] + c["cache_read"] + c["output"]
        self.usd["total"] += total
        return total

    def __iadd__(self, other):
        self.n.update(other.n)
        self.usd.update(other.usd)
        self.priced.update(other.priced)
        return self

    @property
    def context(self):
        return self.n["input"] + self.n["cache_write"] + self.n["cache_read"]


def union_minutes(intervals):
    """Set of epoch minutes covered by any (start, end) interval."""
    mins = set()
    for a, b in intervals:
        if a and b and b >= a:
            mins.update(range(int(a // 60), int(b // 60) + 1))
    return mins


def resume_text(row):
    """e.g. "4 (⛔ 2 · 🌙 1)": all resumes, then those after a usage limit and those on a later day."""
    k = row["resume_kinds"]
    if not row["resumes"]:
        return ""
    parts = [f"⛔ {k['limit']}"] * bool(k["limit"]) + [f"🌙 {k['day']}"] * bool(k["day"])
    return str(row["resumes"]) + (f" ({' · '.join(parts)})" if parts else "")


def build(sessions, tz, since=None, until=None, resume_gap=1800, resume_day=86400, week_spec="mon 04:00",
          use_anchors=True, all_limits=None):
    """all_limits: limit hits [(ts, type, resetsAt)] of all sessions, not only the selected ones. A usage limit
    blocks every session, so it is used to tell resumes after a limit from resumes after a break."""
    lo, hi = since or float("-inf"), until or float("inf")
    inside = lambda t: t is not None and lo <= t < hi
    local = lambda t: datetime.fromtimestamp(t, tz)

    D = {"tz": tz, "sessions": [], "events": [], "models": defaultdict(lambda: {g: Tokens() for g in GROUPS}),
         "groups": {g: Tokens() for g in GROUPS}, "limits": [], "projects": {}, "usage": {}}
    events = D["events"]          # (ts, cost_usd or None, kind, session index, model, group, output tokens)
    intervals = []                # (start, end) of main turns and subagent runs: "Claude is working"
    use = {k: Counter() for k in ("turn_kinds", "skills", "commands", "agent_types", "agent_cost", "tools_main", "tools_sub",
                                  "compactions", "fatal", "retries", "entry", "tool_errors")}
    use["workflows"] = []
    use["plan_turns"] = use["plans_approved"] = 0

    for s in sessions:
        turns = [t for t in s["turns"] if inside(t[0])]
        subs = [a for a in s["subagents"] if any(inside(r[0]) for r in a["resp"])]
        if not turns and not subs and not any(inside(r[0]) for r in s["resp"] + s["compaction"]):
            continue
        si = len(D["sessions"])
        row = {"sid": s["sid"], "project": project_name(s["cwd"]), "cwd": s["cwd"], "entry": s["entry"] or "cli",
               "path": s["path"], "tok": {g: Tokens() for g in GROUPS}, "models": Counter(), "turns": len(turns),
               "user_turns": sum(t[2] == "user" for t in turns), "plan_turns": sum(t[3] for t in turns),
               "resumes": 0, "pauses": [], "compactions": 0, "fatal": 0, "limits": 0, "subagents": len(subs),
               "runs": len({a["run"] for a in subs if a["run"]})}
        times = [t for t in [s["first"], s["last"]] + [a["last"] for a in subs] if t]
        row["start"], row["end"] = s["first"], max(times)

        def add_resp(r, group, model_counter=row["models"]):
            if not inside(r[0]):
                return None
            c = row["tok"][group].add(r)
            D["groups"][group].add(r)
            D["models"][r[1]][group].add(r)
            model_counter[short_model(r[1])] += 1
            events.append((r[0], c, "resp", si, r[1], group, r[6]))
            return c

        for r in s["resp"]:
            add_resp(r, "main")
        for r in s["compaction"]:
            add_resp(r, "compact")
        for a in subs:
            cost = sum(add_resp(r, "sub") or 0 for r in a["resp"])
            use["agent_types"][a["type"]] += 1
            use["agent_cost"][a["type"]] += cost
            use["tools_sub"].update(a["tools"])
            use["skills"].update(a["skills"])
            if a["first"] and a["last"]:
                intervals.append((max(a["first"], lo), min(a["last"], hi)))
            for f in a["fatal"]:
                if inside(f[0]):
                    use["fatal"][f[1]] += 1
            for r in a["retries"]:
                if inside(r[0]):
                    use["retries"][r[1]] += 1
            D["limits"] += [l for l in a["limits"] if inside(l[0])]
        for run, info in s["runs"].items():
            agents = [a for a in subs if a["run"] == run]
            if agents:
                use["workflows"].append({"run": run, "name": info.get("workflowName") or run, "status": info.get("status") or "?",
                                         "agents": len(agents), "session": si, "start": min(a["first"] or 0 for a in agents),
                                         "cost": sum(pricing.cost_usd(r[1], *r[2:7], r[8]) or 0 for a in agents for r in a["resp"])})

        prev_start = prev_end = None
        for t in turns:
            use["turn_kinds"][t[2]] += 1
            use["plan_turns"] += t[3]
            if t[2] == "user":
                events.append((t[0], None, "prompt", si, "", "main", 0))
            intervals.append((t[0], min(t[1], hi)))
            if prev_end and t[2] != "compact" and t[0] - prev_end > resume_gap:
                row["pauses"].append((prev_start, prev_end, t[0]))   # classified below, once all limit hits are known
            prev_start, prev_end = t[0], t[1]
            if t[4]:
                row["fatal"] += 1
        for f in s["fatal"]:
            if inside(f[0]):
                use["fatal"][f[1]] += 1
        for r in s["retries"]:
            if inside(r[0]):
                use["retries"][r[1]] += 1
        lims = [l for l in s["limits"] if inside(l[0])]
        row["limits"] = len(lims)
        D["limits"] += lims
        comps = [c for c in s["compactions"] if inside(c[0])]
        row["compactions"] = len(comps)
        use["compactions"].update(c[1] for c in comps)
        use["compactions"]["while away"] += s["away"]
        use["plans_approved"] += s["plans"]
        use["skills"].update(s["skills"])
        use["commands"].update(s["commands"])
        use["tools_main"].update(s["tools"])
        use["tool_errors"]["main"] += s["tool_errors"]
        use["tool_errors"]["sub"] += sum(a["tool_errors"] for a in subs)
        use["entry"][row["entry"]] += 1
        row["mins"] = union_minutes([(t[0], min(t[1], hi)) for t in turns] +
                                    [(max(a["first"], lo), min(a["last"], hi)) for a in subs if a["first"] and a["last"]])
        row["active"] = len(row["mins"])
        row["cost"] = sum(row["tok"][g].usd["total"] for g in GROUPS)
        D["sessions"].append(row)

    events.sort(key=lambda e: e[0])
    D["usage"] = use
    if not events:
        return D
    D["first"], D["last"] = events[0][0], events[-1][0]

    # ---- distinct limit hits (one per reset time and type)
    seen = {}
    for hit, typ, reset in D["limits"]:
        seen.setdefault((typ, reset), hit)
    D["limit_hits"] = sorted([(hit, typ, reset) for (typ, reset), hit in seen.items()])

    # ---- resumes: a prompt after a pause > resume_gap in the same session. Kinds: after a usage limit (a limit
    # was hit, in any session, between the start of the previous turn and the prompt), on a later day (pause of
    # at least resume_day), else after a break.
    hits = sorted({h for h, _, _ in (all_limits if all_limits is not None else D["limit_hits"])})
    D["resume_kinds"] = Counter()
    for row in D["sessions"]:
        row["resume_kinds"] = Counter()
        for ps, pe, nxt in row.pop("pauses"):
            k = bisect.bisect_left(hits, ps)
            kind = "limit" if k < len(hits) and hits[k] < nxt else "day" if nxt - pe >= resume_day else "break"
            row["resume_kinds"][kind] += 1
        row["resumes"] = sum(row["resume_kinds"].values())
        D["resume_kinds"].update(row["resume_kinds"])

    # ---- time buckets (local time zone)
    minutes = union_minutes(intervals)
    D["active_minutes"] = len(minutes)
    day = defaultdict(Counter)
    how = defaultdict(Counter)                 # (weekday, hour) -> metrics, over all weeks
    day_models = defaultdict(Counter)
    day_sessions = defaultdict(set)
    for ts, c, kind, si, model, group, out in events:
        d = local(ts)
        k, hw = d.date().isoformat(), (d.weekday(), d.hour)
        if kind == "prompt":
            day[k]["prompts"] += 1
            how[hw]["prompts"] += 1
            continue
        e = pricing.eur(c or 0)
        for bucket in (day[k], how[hw]):
            bucket["cost"] += e
            bucket["responses"] += 1
            bucket["output"] += out
        day_models[k][short_model(model)] += e
        day_sessions[k].add(si)
    for m in minutes:
        d = local(m * 60)
        day[d.date().isoformat()]["active"] += 1
        how[(d.weekday(), d.hour)]["active"] += 1
    D["day"], D["how"], D["day_models"] = day, how, day_models
    D["day_sessions"] = {k: len(v) for k, v in day_sessions.items()}
    D["minutes"] = minutes

    # ---- 5h windows
    times = [e[0] for e in events]
    wins = W.five_hour_windows(times, D["limit_hits"], use_anchors)
    D["windows"] = []
    for w in wins:
        bins, label = W.profile(w, events, lambda e: pricing.eur(e[1]) if e[1] is not None else (0.0 if e[2] == "prompt" else None))
        hit7 = min((h for h, typ, _ in D["limit_hits"] if typ == "seven_day" and w.start <= h < w.end), default=None)
        if hit7 and not w.hit:
            mins = int((hit7 - w.start) // 60)
            label = f"weekly limit after {mins // 60}h{mins % 60:02d}"
        evs = [events[i] for i in w.events]
        resp = [e for e in evs if e[2] == "resp"]
        until_hit = sum(pricing.eur(e[1] or 0) for e in resp if w.hit and e[0] <= w.hit)
        D["windows"].append({
            "w": w, "start": w.start, "end": w.end, "anchored": w.anchored, "clipped": w.clipped, "hit": w.hit, "hit7": hit7,
            "elsewhere": w.elsewhere, "bins": bins, "label": label, "cost": sum(bins),
            "responses": len(resp), "prompts": len(evs) - len(resp), "sessions": len({e[3] for e in evs}),
            "active": sum(1 for m in range(int(w.start // 60), int(w.end // 60)) if m in minutes),
            "cost_until_hit": until_hit, "times": [(e[0], e[2], pricing.eur(e[1] or 0)) for e in evs]})
    hits = sorted(x["cost_until_hit"] for x in D["windows"] if x["hit"] and x["responses"])
    D["budget"] = {"n": len(hits), "min": hits[0], "median": hits[len(hits) // 2], "max": hits[-1]} if hits else None

    # ---- weekly windows
    anchor, source = W.week_anchor(D["limit_hits"], tz, week_spec)
    D["week_anchor"], D["week_source"] = anchor, source
    weeks = {}
    w0, w1 = W.week_start(D["first"], anchor), W.week_start(D["last"], anchor)
    k = w0
    while k <= w1:
        weeks[k] = {"start": k, "end": k + W.WEEK, "cost": 0.0, "responses": 0, "prompts": 0, "days": set(),
                    "windows": 0, "hits5": 0, "hits7": 0, "times": [], "active": 0}
        k += W.WEEK
    for ts, c, kind, si, model, group, out in events:
        wk = weeks[W.week_start(ts, anchor)]
        if kind == "prompt":
            wk["prompts"] += 1
        else:
            wk["cost"] += pricing.eur(c or 0)
            wk["responses"] += 1
        wk["days"].add(local(ts).date())
        wk["times"].append((ts, kind, pricing.eur(c or 0)))
    for x in D["windows"]:
        weeks[W.week_start(max(x["start"], D["first"]), anchor)]["windows"] += 1
    for hit, typ, reset in D["limit_hits"]:
        ws = W.week_start(hit, anchor)
        if ws in weeks:
            weeks[ws]["hits5" if typ == "five_hour" else "hits7"] += 1
    for m in minutes:
        ws = W.week_start(m * 60, anchor)
        if ws in weeks:
            weeks[ws]["active"] += 1
    D["weeks"] = [weeks[k] for k in sorted(weeks)]

    # ---- months
    months = defaultdict(lambda: {"cost": 0.0, "days": 0, "responses": 0, "prompts": 0, "active": 0})
    for k, v in day.items():
        m = months[k[:7]]
        m["cost"] += v["cost"]
        m["responses"] += v["responses"]
        m["prompts"] += v["prompts"]
        m["active"] += v["active"]
        m["days"] += v["responses"] > 0
    D["months"] = dict(sorted(months.items()))

    # ---- projects
    proj = {}
    for r in D["sessions"]:
        p = proj.setdefault(r["project"], {"project": r["project"], "sessions": 0, "turns": 0, "active": 0, "cost": 0.0,
                                           "tok": Tokens(), "sub_cost": 0.0, "last": 0, "mins": set()})
        p["sessions"] += 1
        p["turns"] += r["user_turns"]
        p["mins"] |= r["mins"]
        p["active"] = len(p["mins"])   # union: concurrent sessions don't count twice
        p["cost"] += r["cost"]
        p["sub_cost"] += r["tok"]["sub"].usd["total"]
        p["last"] = max(p["last"], r["end"] or 0)
        for g in GROUPS:
            p["tok"] += r["tok"][g]
    D["projects"] = sorted(proj.values(), key=lambda p: -p["cost"])
    D["total_usd"] = sum(D["groups"][g].usd["total"] for g in GROUPS)
    return D
