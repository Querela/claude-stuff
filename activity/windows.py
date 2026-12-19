"""5-hour and weekly usage windows.

5h windows: a window starts with the first request after the previous one ended, rounded down to 10 minutes,
and lasts 5 hours. Usage-limit errors give exact windows (anchors): end = resetsAt of a `five_hour` limit.
Inferred windows only see this machine's logs: another device (claude.ai, phone, other computer) may have
started the window earlier, which would move it.

Weekly windows: fixed 7-day periods. The phase comes from a `seven_day` limit's resetsAt if any, else from
--week-start (default Monday 04:00 in the report's time zone).
"""
import bisect
from datetime import datetime, timedelta

FIVE_H = 5 * 3600
WEEK = 7 * 86400
STEP = 600            # window starts are rounded down to 10 minutes
BINS = 10             # profile bins per 5h window (30 minutes each)


def floor_step(t):
    return t - (t % STEP)


class Window:
    __slots__ = ("start", "end", "anchored", "clipped", "hit", "first", "last", "events", "elsewhere")

    def __init__(self, start, end, anchored=False, hit=None):
        self.start, self.end, self.anchored, self.hit = start, end, anchored, hit
        self.clipped = False
        self.first = self.last = None
        self.events = []        # indices into the event list
        self.elsewhere = False  # anchored window starts well before the first local activity

    def __repr__(self):
        return f"Window({self.start}, {self.end}, anchored={self.anchored})"


def five_hour_windows(times, limits, use_anchors=True):
    """times: sorted event timestamps. limits: [(hit_ts, type, resetsAt)]. Returns windows sorted by start;
    each event index is in exactly one window's .events."""
    anchors = {}
    if use_anchors:
        for hit, typ, reset in limits:
            if typ == "five_hour" and reset:
                a = anchors.setdefault(reset, Window(reset - FIVE_H, reset, anchored=True))
                a.hit = min(a.hit, hit) if a.hit and hit else (a.hit or hit)
    anch = sorted(anchors.values(), key=lambda w: w.start)
    starts = [w.start for w in anch]
    out, cur = [], None
    for i, t in enumerate(times):
        k = bisect.bisect_right(starts, t) - 1
        if k >= 0 and t < anch[k].end:
            w = anch[k]
        elif cur is not None and t < cur.end:
            w = cur
        else:
            start = floor_step(t)
            if cur is not None:
                start = max(start, cur.end)
            w = Window(start, start + FIVE_H)
            nxt = bisect.bisect_right(starts, t)
            if nxt < len(anch) and anch[nxt].start < w.end:
                w.end, w.clipped = anch[nxt].start, True
        if w is not cur:
            if not w.events:
                out.append(w)
            cur = w
        w.events.append(i)
        w.first = t if w.first is None else w.first
        w.last = t
    # anchored windows without local events (limit hit elsewhere) still count, e.g. for limit statistics
    for w in anch:
        if not w.events:
            out.append(w)
        elif w.first - w.start > STEP:
            w.elsewhere = True
    out.sort(key=lambda w: w.start)
    return out


def profile(w, events, cost_of):
    """Cost per 30-min bin and a short label describing how the window was used."""
    bins = [0.0] * BINS
    n = 0
    span = FIVE_H / BINS
    for i in w.events:
        c = cost_of(events[i])
        if c is None:
            continue
        b = min(BINS - 1, max(0, int((events[i][0] - w.start) // span)))
        bins[b] += c
        n += events[i][2] != "prompt"
    total = sum(bins)
    if w.hit:
        mins = int((w.hit - w.start) // 60)
        label = f"limit after {mins // 60}h{mins % 60:02d}"
    elif n < 5 or total <= 0:
        label = "sparse"
    elif max(bins) >= 0.7 * total:
        label = "single burst"
    else:
        third = BINS * 3 // 10    # first/last 1.5 h of the window
        head, tail = sum(bins[:third]) / total, sum(bins[-third:]) / total
        label = "front-loaded" if head >= 0.6 else "back-loaded" if tail >= 0.6 else "even"
    return bins, label


def week_anchor(limits, tz, spec="mon 04:00"):
    """Epoch of one weekly reset instant: a seven_day resetsAt if known, else spec in tz."""
    resets = [r for _, typ, r in limits if typ == "seven_day" and r]
    if resets:
        return max(resets), "from a seven_day limit"
    days = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    day, _, hm = spec.strip().lower().partition(" ")
    hh, _, mm = (hm or "00:00").partition(":")
    now = datetime.now(tz)
    d = now.replace(hour=int(hh), minute=int(mm or 0), second=0, microsecond=0)
    d -= timedelta(days=(d.weekday() - days.index(day[:3])) % 7)
    return d.timestamp(), f"--week-start {spec}"


def week_start(t, anchor):
    return anchor + ((t - anchor) // WEEK) * WEEK
