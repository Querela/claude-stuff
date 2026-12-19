# Claude Code activity summary

A script that reads all your Claude Code session logs and shows when and how much you used Claude: per day, week and month, inside the 5-hour and weekly usage windows, which models and features (subagents, workflows, plan mode, skills) were used, and what the tokens would cost at API list prices.

It prints a compact summary in the terminal and, with `--html`, writes a single self-contained HTML page with charts (no external requests, light and dark mode).

## Quick start

You need Python 3.9 or newer. The script uses only the standard library.

```bash
activity/claude-activity.py                         # all sessions
activity/claude-activity.py --project .             # only sessions started in this folder (or below)
activity/claude-activity.py --html ~/claude-activity.html --open
```

The terminal summary has the totals and limit hits; a token table (main agent, subagents, compaction) with costs; costs per model and per project; the last 14 days as sparklines; the current weekly window; and the current or last 5h window with its cost per half hour.

The HTML report adds:

- **Calendar:** one cell per day (GitHub style), switchable between cost, API responses, prompts, output tokens and active minutes
- **Weekdays × hours:** when during the week Claude is used, summed over all weeks
- **Days, hour by hour:** one barcode row per day (00–24 h) with your prompts, the main agent's, subagents' and compaction requests, the 5h windows as shaded bands, and ⛔ where a usage limit was hit
- **5-hour windows:** one row per window, from its start, with a cumulative-cost line and a profile (front-loaded, even, single burst, limit after 1h39, …); below, where in the window the cost falls, and how much (API-equivalent) the windows that hit the limit used
- **Weekly windows:** one row per week (Monday 04:00 → Monday 04:00)
- **Months:** cost per day
- **Models, tokens and costs:** the token table, a per-model table and the cost per day by model
- **How Claude was used:** prompts, task-notification turns, plan mode, compactions, resumes, skills and slash commands, subagent types, top tools, API errors, workflow runs
- **Projects** and **sessions** tables, sortable by any column

Hover over any mark for its details.

## Options

| Option | Default | Effect |
|---|---|---|
| `paths …` | – | Only these logs: `.jsonl` files, folders (their `*.jsonl` and `*/*.jsonl`) or glob patterns. Without paths: the default sources (below) |
| `--project PATH` | – | Only sessions started in `PATH` or below; repeatable; `.` is the current folder |
| `--since`, `--until YYYY-MM-DD` | – | Only activity in this date range (both days included) |
| `--include-tmp` | off | Include sessions started in `/tmp` (e.g. test runs in a scratchpad) |
| `--no-exports` | off | Don't add the projects' `.ai/sessions` exports to the default sources |
| `--tz ZONE` | system zone | Time zone for days, hours and months, e.g. `UTC` |
| `--week-start 'DAY HH:MM'` | `mon 04:00` | Weekly reset, used only if no weekly limit is in the logs |
| `--resume-gap MIN` | `30` | A prompt after a longer pause in the same session counts as a resume (see [Resumes](#resumes)) |
| `--resume-day MIN` | `1440` | A resume after at least this pause counts as "on a later day" (e.g. `360` to count overnight pauses) |
| `--usd-per-eur RATE` | `1.0855` | Exchange rate for the cost estimate |
| `--by-project` | off | List all projects in the terminal, not only the top 10 |
| `--sessions N` | `0` | Also list the N latest sessions in the terminal |
| `--html FILE` | – | Write the HTML report |
| `--open` | off | Open the report (`wslview`, `xdg-open` or `open`) |
| `--metric` | `cost` | Initial metric of the calendar and the weekday × hour chart |
| `--no-color` | off | Plain terminal output (also when `NO_COLOR` is set or the output isn't a terminal) |
| `--no-cache` | off | Parse every log again |
| `--debug-windows` | off | List all 5h windows and check the heuristic against the exact ones |

## Where the data comes from

By default the script reads every session in `~/.claude/projects/`, plus the exports of [session-export](../session-export/) in `<project>/.ai/sessions/` of every project found there. Claude Code deletes old logs after a while (30 days by default), so the exports keep older sessions. Sessions that exist in both places are counted once (the copy with the latest record wins).

For each session it also reads the session's folder of side logs:

- `subagents/agent-*.jsonl`: subagents started with the Agent tool
- `subagents/workflows/<run>/agent-*.jsonl` and `workflows/<run>.json`: workflow agents and runs
- `subagents/model-calls/calls.jsonl.record`: the requests that compact a conversation. These are large (the whole context is sent once more) and are listed as **Compaction**. The session export doesn't count them, so a session's total here can be a little higher than in its Markdown file.

Subagent and compaction requests count for the session and project that started them, at their own time, since background agents often run longer than the turn that started them.

Parsed logs are cached in `~/.cache/claude-activity/` (about 2 MB for 500 MB of logs), one file per log. A log is parsed again when its size or modification time changes, so a run after the first one takes well under a second.

## How the usage windows are found

**5-hour windows.** A window starts with the first request after the previous window ended, rounded down to 10 minutes, and lasts 5 hours. When a usage limit is hit, the error in the log has the exact reset time (`resetsAt` with `rateLimitType: five_hour`), so that window is known exactly. These windows are marked "exact" (solid edge). Every other window is inferred (dashed edge).

On the logs this was developed with, the rule reproduces 5 of 6 exact windows to the minute (check with `--debug-windows`). The sixth started 51 minutes before the first request on this computer: Claude was used on another device first. The script can't see that, so an inferred window may really have started earlier, and ended earlier, than shown. Where an exact window starts more than 10 minutes before the first local request, the report says "other device?".

A window's **profile** comes from its cost per half hour: *front-loaded* (≥ 60 % in the first 1.5 h), *back-loaded* (≥ 60 % in the last 1.5 h), *single burst* (≥ 70 % in one half hour), *even*, or *sparse* (fewer than 5 requests). Windows that ended in a usage limit show when it was hit.

**Weekly windows** are fixed 7-day periods. Their phase comes from a weekly limit's reset time (`rateLimitType: seven_day`) if one is in the logs; it was Monday 04:00 Europe/Berlin. Without one, `--week-start` is used.

**Limit budget.** For windows that ended in a limit, the report shows how much the requests up to the limit would have cost at API prices. This is a rough measure of a 5h window's budget: the real limit weighs usage differently and also counts use on other devices.

## Resumes

Claude Code's logs don't record whether a session was continued with `/resume` or `claude --continue`. Instead, a prompt that comes more than `--resume-gap` minutes (default 30) after the previous turn of the same session ended counts as a **resume**. Each resume is one of three kinds:

- **⛔ after a usage limit:** a 5h or weekly limit was hit between the start of the previous turn and the prompt. Limits block every session, so a limit hit in any session counts, also with `--project`.
- **🌙 on a later day:** otherwise, if the pause was at least `--resume-day` minutes long (default 1440 = 1 day).
- **after a break:** everything else, e.g. lunch, a meeting or changing locations.

The Sessions table shows them as e.g. `4 (⛔ 2 · 🌙 1)`: 4 resumes, 2 after a limit, 1 on a later day, so 1 after a break. Resumes only affect these counts, nothing else in the report.

## Costs

Costs are estimated from Anthropic's list prices for the API, for the raw tokens in the logs, converted to EUR. They show what the same requests would cost on the API, not what a subscription is billed. Requests to models without a known price are counted, but left out of the cost.

"Active" time is the minutes in which a turn or a subagent was running, merged across parallel sessions.

## Files

| File | Purpose |
|---|---|
| `claude-activity.py` | Command line, filters, output |
| `collect.py` | Finding, deduplicating and parsing logs; cache |
| `windows.py` | 5h and weekly windows, window profiles |
| `stats.py` | All aggregations |
| `report_cli.py` | Terminal summary |
| `report_html.py`, `svg.py` | HTML report and its SVG charts |
| `pricing.py` | Prices and cost formula |
| `PLAN.md` | The design plan this tool was built from |

## Maintenance

`pricing.py` holds a copy of `PRICES`, `LONG_PROMPT` and `USD_PER_EUR` from [session-export/export-session.py](../session-export/export-session.py), so changes to the hook can't break this tool. When you change prices in one, change them in the other. If the two differ, the script prints a warning naming the models. It reads the hook's file as text and never runs it, and stays silent if the file isn't there.

The parsing follows the same rules as the export (what counts as a prompt, turn ends, usage per message ID). Places that must match are marked with `keep in sync with session-export/export-session.py`. If the log format changes, increase `PARSER_VERSION` in `collect.py` so that cached results are parsed again.
