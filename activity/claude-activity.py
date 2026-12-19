#!/usr/bin/python3
"""Summarize Claude Code activity across sessions: when and how much Claude was used, 5h and weekly usage
windows, models, subagents, plan mode, skills, tokens and costs at API list prices.

  claude-activity.py                          all sessions (~/.claude/projects + <project>/.ai/sessions exports)
  claude-activity.py --project .              only sessions started in this folder (or below)
  claude-activity.py some/dir log.jsonl       only these logs (folders: *.jsonl and */*.jsonl)
  claude-activity.py --html report.html       also write the visual report

See README.md for the options and how the usage windows are detected.
"""
import argparse
import os
import subprocess
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import collect   # noqa: E402
import pricing   # noqa: E402
import report_cli   # noqa: E402
import stats   # noqa: E402


def local_tz(name):
    if name:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    try:
        from zoneinfo import ZoneInfo
        key = os.environ.get("TZ") or open("/etc/timezone").read().strip()
        return ZoneInfo(key)
    except (OSError, ValueError, KeyError, ImportError):
        pass
    try:   # /etc/localtime -> …/zoneinfo/Europe/Berlin
        from zoneinfo import ZoneInfo
        return ZoneInfo(os.path.realpath("/etc/localtime").split("zoneinfo/", 1)[1])
    except (IndexError, ValueError, KeyError, ImportError):
        return datetime.now().astimezone().tzinfo


def day_ts(text, tz, end=False):
    d = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=tz)
    return d.timestamp() + (86400 if end else 0)


def main():
    ap = argparse.ArgumentParser(description="Summarize Claude Code activity, usage windows, tokens and costs.")
    ap.add_argument("paths", nargs="*", help="session logs, folders or globs (default: ~/.claude/projects and the projects' .ai/sessions exports)")
    ap.add_argument("--project", action="append", default=[], metavar="PATH", help="only sessions started in PATH or below (repeatable; . = current folder)")
    ap.add_argument("--since", metavar="YYYY-MM-DD", help="only activity from this day on")
    ap.add_argument("--until", metavar="YYYY-MM-DD", help="only activity up to and including this day")
    ap.add_argument("--include-tmp", action="store_true", help="include sessions started in /tmp (scratchpad test runs)")
    ap.add_argument("--no-exports", action="store_true", help="don't add <project>/.ai/sessions exports to the default sources")
    ap.add_argument("--tz", metavar="ZONE", help="time zone for days, hours and months (default: system zone)")
    ap.add_argument("--week-start", default="mon 04:00", metavar="'DAY HH:MM'", help="weekly reset if no weekly limit is in the logs (default: 'mon 04:00')")
    ap.add_argument("--resume-gap", type=int, default=30, metavar="MIN", help="pause in a session that counts as a resume (default: 30)")
    ap.add_argument("--resume-day", type=int, default=1440, metavar="MIN", help="pause that counts as a resume on a later day (default: 1440 = 1 day)")
    ap.add_argument("--usd-per-eur", type=float, default=pricing.USD_PER_EUR, help=f"exchange rate (default {pricing.USD_PER_EUR})")
    ap.add_argument("--by-project", action="store_true", help="list all projects, not only the top 10")
    ap.add_argument("--sessions", type=int, default=0, metavar="N", help="also list the N latest sessions")
    ap.add_argument("--html", metavar="FILE", help="write the visual HTML report to FILE")
    ap.add_argument("--open", action="store_true", help="open the HTML report (wslview / xdg-open / open)")
    ap.add_argument("--metric", default="cost", choices=list(stats.METRICS), help="initial metric of the HTML activity charts")
    ap.add_argument("--no-color", action="store_true", help="plain text output")
    ap.add_argument("--no-cache", action="store_true", help=f"parse every log again (cache: {collect.CACHE_DIR})")
    ap.add_argument("--debug-windows", action="store_true", help="list the 5h windows, with and without usage-limit anchors")
    a = ap.parse_args()

    pricing.RATE["usd_per_eur"] = a.usd_per_eur
    tz = local_tz(a.tz)
    style = report_cli.Style(sys.stdout.isatty() and not a.no_color and not os.environ.get("NO_COLOR"))

    def progress(i, n, path):
        if sys.stderr.isatty() and n > 5:
            sys.stderr.write(f"\rreading {i + 1}/{n} logs …")
            sys.stderr.flush()

    sessions = collect.load_sessions(a.paths, use_cache=not a.no_cache, include_exports=not a.no_exports, progress=progress)
    if sys.stderr.isatty():
        sys.stderr.write("\r\033[K")
    all_limits = [l for s in sessions for l in s["limits"] + [x for a_ in s["subagents"] for x in a_["limits"]]]
    if not a.include_tmp:
        sessions = [s for s in sessions if not s["cwd"].startswith("/tmp/")]
    if a.project:
        roots = [os.path.realpath(os.path.expanduser(p)).rstrip("/") for p in a.project]
        sessions = [s for s in sessions if any(s["cwd"] == r or s["cwd"].startswith(r + "/") for r in roots)]
    since = day_ts(a.since, tz) if a.since else None
    until = day_ts(a.until, tz, end=True) if a.until else None
    D = stats.build(sessions, tz, since, until, resume_gap=a.resume_gap * 60, resume_day=a.resume_day * 60, week_spec=a.week_start, all_limits=all_limits)

    warn = pricing.check_sync()
    if warn:
        print(style.warn("⚠ " + warn), file=sys.stderr)

    print(report_cli.render(D, style, all_projects=a.by_project, n_sessions=a.sessions))

    if a.debug_windows and D["events"]:
        plain = stats.build(sessions, tz, since, until, resume_gap=a.resume_gap * 60, resume_day=a.resume_day * 60, week_spec=a.week_start, all_limits=all_limits, use_anchors=False)
        starts = {x["start"] for x in plain["windows"]}
        f = lambda t: datetime.fromtimestamp(t, tz).strftime("%Y-%m-%d %H:%M")
        print("\n5h windows (A = exact from a usage limit, E = started elsewhere; heuristic = same start without anchors)")
        for x in D["windows"]:
            check = "" if not x["anchored"] else "heuristic ✓" if x["start"] in starts else "heuristic ✗"
            print(f"  {f(x['start'])} → {f(x['end'])[11:]}  {'A' if x['anchored'] else ' '}{'E' if x['elsewhere'] else ' '}"
                  f"{'C' if x['clipped'] else ' '}  {x['responses']:5d} resp  {pricing.fmt_e(x['cost']):>9}  {x['label']:<22} {check}")
        print(f"  weekly reset anchor: {f(D['week_anchor'])} ({D['week_source']})")

    if a.html:
        import report_html
        with open(a.html, "w", encoding="utf-8") as fh:
            fh.write(report_html.render(D, metric=a.metric, title_paths=a.paths, projects=a.project))
        print(style.dim(f"\nHTML report: {os.path.abspath(a.html)}"))
        if a.open:
            for cmd in ("wslview", "xdg-open", "open"):
                try:
                    subprocess.Popen([cmd, os.path.abspath(a.html)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    break
                except OSError:
                    continue


if __name__ == "__main__":
    t0 = time.time()
    main()
