# Claude activity summarizer (`activity/`)

## Context

`session-export/export-session.py` gives per-session Markdown, but there is no view across sessions: when and how much Claude Code is used (day, week, month), how the 5h and weekly usage windows fill up, which models and features (subagents, workflows, plan mode, skills) are used, and what it would cost at API prices. The new tool (TODO.md item "claude activity summarizer") reads all session logs and produces a short **colored CLI summary** and, with `--html`, a single **self-contained HTML report** with SVG charts. It uses only the standard library, like the export script.

What the data shows (checked against `~/.claude/projects`, read-only):
- Usage-limit errors (`assistant` records with `isApiErrorMessage`) carry `quotaLimits` / `apiErrorParams.rate_limit_info` = `{rateLimitType: five_hour|seven_day, status: rejected, resetsAt: <epoch>}`. There are 6 distinct `five_hour` and 1 `seven_day` anchors.
- **Weekly window:** `seven_day` resetsAt = 2026-12-14 03:00 UTC = **Monday 04:00 Europe/Berlin**. Weekly windows are this instant ± k·7 days.
- **5h window start = first request after the previous window ended, rounded down to 10 minutes.** All 6 anchors agree (e.g. first activity at 01:28:58, window start 01:20). One anchor (2026-12-14) starts 51 min before the first local activity, which means the window was started from another device.
- Other signals: `permissionMode: "plan"` on prompts, `system/compact_boundary` (`compactMetadata.trigger` auto/manual, `preTokens`), `system/informational` tag `compacted_while_away`, `attributionSkill` and `Skill` tool calls, subagent `agent-*.meta.json` (`agentType`, `model`), `workflows/wf_*.json`, `entrypoint` (`claude-vscode` vs CLI), and per-response `usage` (incl. `speed`, cache 5m/1h).

## Layout

New folder `activity/` (stdlib only, Python ≥ 3.8, run with `/usr/bin/python3`):

| File | Purpose |
|---|---|
| `activity/claude-activity.py` | CLI entry: argument parsing, wiring, output |
| `activity/pricing.py` | Copied price table and cost functions, plus the non-fatal sync check (see below) |
| `activity/collect.py` | Find logs (sessions + all their subagent/workflow/compaction logs), dedupe, parse into compact records, per-file cache |
| `activity/windows.py` | 5h and weekly window detection, window profiles |
| `activity/stats.py` | Aggregations: day/week/month, models, projects, sessions, features |
| `activity/report_cli.py` | Terminal renderer (ANSI colors, Unicode bars/sparklines, aligned tables) |
| `activity/report_html.py` + `activity/svg.py` | HTML page; small SVG helpers (heat grid, barcode rows, bars, stacked bars) with `<title>` tooltips |
| `activity/README.md` | Usage, options, how the window heuristic works, caveats |

Also add a row to the root `README.md` table. Leave `TODO.md` alone (it isn't tracked).

**Self-contained, no import of `session-export/export-session.py`**, so later changes to the hook can't break this tool. The few pieces needed are copied into `activity/pricing.py`: `PRICES`, `LONG_PROMPT`, `USD_PER_EUR`, `price_for`, `response_cost`, and the logic of `is_prompt`, `fatal_reason` and the sidecar layout. Each copied block gets a comment `# keep in sync with session-export/export-session.py`.

**Sync check (non-fatal):** if `../session-export/export-session.py` exists next to the tool, `pricing.py` reads its `PRICES = {...}`, `LONG_PROMPT` and `USD_PER_EUR` as text (`ast.literal_eval` on the assignment found with `ast.parse`; nothing is executed or imported). If they differ, the CLI prints a one-line warning: `prices differ from session-export/export-session.py (claude-xyz) — update activity/pricing.py`. If the file is missing or can't be parsed, nothing happens. Both READMEs' maintenance sections mention the pair.

## Data collection (`collect.py`)

- **Default sources:** `~/.claude/projects/*/*.jsonl` (top-level session logs) plus `<cwd>/.ai/sessions/*.jsonl` for every project cwd seen in those logs (exports keep sessions that Claude Code has cleaned up). Positional args (files, folders, globs) replace the defaults.
- **Subagent usage is always included.** It is often the bigger part: the `saw-ki-richtlinie` session's workflow agents are 91 MB of the 222 MB. For each session, the tool reads its sidecar folder:
  - `subagents/agent-*.jsonl` (Agent/Task tool) and `subagents/workflows/<wf>/agent-*.jsonl` (workflow agents), with `agent-*.meta.json` (agentType, model) and `workflows/wf_*.json` (run name, status)
  - `subagents/model-calls/calls.jsonl.record`: **compaction calls** (`attachment.type == "model_call"`, `source: "compact"`, usage in `attachment.came.usage`, model in `sent.model`), each ≈ 360k context + 9k output tokens. The export script doesn't count these yet; here they become their own category "compaction".

  Every subagent/compaction response is attributed to its parent session and project, and counts in all time buckets and windows at its own timestamp (background agents often outlast the turn that started them). Usage is reported in three groups: main agent / subagents (incl. workflow agents) / compaction.
- **Dedupe** by `sessionId`: keep the copy with the latest last timestamp, and the larger file on ties. The sidecar is the folder next to the chosen file (`<base>/`, as the export hook writes it), else `~/.claude/projects/*/<sid>/`. When both exist, take the per-file newer copy, matched by relative path.
- **Filters:** `--project PATH` (repeatable; cwd prefix match; `.` = current dir), `--since/--until DATE`, `--exclude-tmp` (on by default: skip `/tmp/claude-*` scratchpad projects; `--include-tmp` turns it off).
- **Per-file compact extraction** (one JSON parse per line, fast path: skip lines whose `"type"` is not one of the needed types by substring check before `json.loads`):
  - responses: ts, model, usage → cost parts, sidechain/agent id, speed
  - prompts: ts, kind (user / notification / compact), plan mode, entrypoint
  - turn ends (as in `parse()`: last user/assistant/system/attachment record, excluding `stop_hook_summary`)
  - tool calls by name (incl. `Skill` → skill name, `Agent`/`Task` → subagent type, `Workflow`), `attributionSkill`
  - compactions (trigger, preTokens), API errors (fatal code / retried reason), rate-limit anchors (type, resetsAt, hit time)
  - subagent meta (agentType, model, workflow run)
- **Cache:** `~/.cache/claude-activity/` holds one JSON per source file, keyed by (realpath, size, mtime). Unchanged files are not re-parsed (the 222 MB workflow session parses once). `--no-cache` turns it off.

## Windows (`windows.py`)

**Activity events** = every API response (main + subagents) and every user prompt.

**5h windows:**
1. Anchored windows from `five_hour` anchors: `[resetsAt − 5h, resetsAt)`, with the limit-hit time.
2. Sweep the sorted events. An event inside an anchored window is assigned to it. Otherwise, if it is at or after the current window's end, a new inferred window starts at `floor10min(event)`; its end is clipped to the next anchored window's start if they would overlap (marked "clipped").
3. Flags: `anchored` / `inferred`. `started elsewhere?` when an anchored window starts > 10 min before its first local event. Inferred windows note that the start is a lower bound of local activity only: another device may have started the window earlier.
4. Per window: prompts, responses, sessions, active minutes, tokens, API-equivalent cost, limit hit at offset. **Profile** from cost over 10 half-hour bins: `limit hit after 2h10m`, `front-loaded` (≥ 60 % in the first third), `back-loaded`, `even`, `single burst` (≥ 70 % in one bin), `sparse` (< N responses).
5. **Rough budget estimate:** API-equivalent cost consumed in windows that hit the limit (min/median), labelled as an estimate.

**Weekly windows:** anchor = `seven_day` resetsAt if found, else `--week-start "mon 04:00"` in `--tz`. Windows are anchor ± k·7d, as exact UTC instants, so a DST change doesn't shift them. Per week: cost, active days, 5h windows used, limit hits.

**Time zone:** `--tz` (default: system local zone via `zoneinfo`, here Europe/Berlin). Days and months are computed in that zone.

## Statistics (`stats.py`)

- Totals and per day / week window / month / 5h window: sessions, turns (user / notification / compact), responses, active time (union of turn intervals), tokens by category, cost.
- **Models:** responses, tokens, cost; split main agent / subagents (Agent tool vs workflow agents) / compaction.
- **Usage modes:** plan-mode turns, skills (name → count), subagent types, workflow runs (agents, cost), top tools, entrypoints (VS Code vs CLI).
- **Sessions:** project, start, wall time, active time, turns, continuations (resumes = gap > `--resume-gap` (30 min) between a turn end and the next prompt), compactions (auto/manual/while away), API errors, limit hits, cost.
- **Projects:** sessions, turns, active time, tokens, cost.
- **Activity metric** for the grids: `cost` (default), `responses`, `prompts`, `output` tokens, `active` minutes (`--metric`; the HTML shows all metrics via a toggle).

## CLI output (`report_cli.py`, default)

Compact, ~40 lines; colors only when stdout is a TTY (`--no-color`):
- Header: period, sessions, turns, active hours, total cost ≈ €, 5h/7d limit hits
- Token table like the export's "Token usage" (rows input/cache write/cache read/output/thinking; columns main / subagents / compaction / cost / rate)
- Per model; per project (top 10, `--by-project` for all)
- Last 14 days as a sparkline bar row + this week's window (start, cost, days active)
- Current/last 5h window: start (anchored or inferred), cost so far, reset time, profile
- `--html FILE` writes the report and prints its path (`--open` opens it with `xdg-open`/`wslview`)

## HTML report (`report_html.py`)

One file with inline CSS, SVG and a few lines of JS (metric toggle, sortable tables), and no external requests. Before writing it, load the `dataviz` skill for palette and chart rules. Sections:
1. KPI tiles (period, sessions, active hours, cost, limit hits)
2. **Calendar grid** (GitHub style: 7 weekday rows × N weeks, Monday first), color = metric; weekly-window boundaries marked
3. **Punch card**: weekday × hour heatmap (aggregated over all weeks)
4. **Day barcodes**: one row per day, x = 0–24 h, a tick per response (prompts emphasized), 5h windows as shaded bands (anchored = solid edge, inferred = dashed), ⛔ at limit hits
5. **5h windows**: one row per window, x = 0–5 h, barcode + cumulative-cost line, profile label; below, a stacked histogram of all windows (cost per half-hour bin), plus the budget estimate
6. **Week windows**: one row per week (Mon 04:00 →), x = 7 days, barcode + cost bar; seven_day limit marks
7. **Months**: cost per day as bars, one small multiple per month, with month totals
8. **Models and costs**: per-model table, stacked bar per day by model, main vs subagent split
9. **How Claude was used**: plan mode, skills, subagent types, workflow runs, tools, compactions, API errors
10. **Sessions** and **projects** tables (sortable)

## Verification

1. `python3 activity/claude-activity.py examples .ai/sessions`: CLI runs, and the per-session costs of main agent + subagents match the "Token usage" totals in the existing exported `.md` files (e.g. `examples/2026-12-17_0026_8c63fba2.md`, which includes subagents). Compaction is shown separately, since the export doesn't count it. The sync check stays silent with the current files, and warns after temporarily changing one price in a scratch copy.
2. Full default run (all of `~/.claude/projects` + exports): the 6 anchored 5h windows and the weekly anchor are found, and the inferred windows reproduce the anchored starts when anchors are ignored (`--debug-windows` prints both). Time the first run and the cached rerun.
3. `--project ~/privat/pkmn/card-straightener` restricts to that project; passing one file works.
4. `--html /tmp/…/report.html`: the file parses as XML/HTML (`xml.etree` on the SVGs), has no external URLs (grep for `http`), and I check it visually (open it via `wslview`, or ask you to).
5. `--tz UTC` vs the default: day boundaries shift and window instants stay the same.
