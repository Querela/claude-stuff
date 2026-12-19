# Claude Code session export

A Claude Code hook that saves every session log into the project it belongs to, so prompts and solutions stay with the code.

Whenever a turn ends (normally, with an API error such as a usage limit, or by an interrupt), when a session is started or resumed, and when it ends, it writes these files to `<project>/.ai/sessions/`:

- `<date>_<time>_<session>.jsonl` is the complete raw log, copied from `~/.claude/projects/`.
- `<date>_<time>_<session>/` holds the raw logs of the session's subagents (`subagents/`, one `.jsonl` per agent) and workflow runs (`workflows/`), if there are any. Unchanged files are not copied again.
- `<date>_<time>_<session>.md` is a readable version of these logs.

The files are overwritten on each run, so they always hold the latest state of the session. Sessions started in `$HOME` or `/` are skipped.

## The Markdown file

Below the title, a line links to every turn and to the sections at the end. Marks after a turn number: 🔔 the turn was started by task notifications (background jobs, monitors) rather than a prompt, 🗜 the context was compacted, 📋 the turn started in plan mode, ⛔ the turn ended with an API error. The turn headings use the same icons (🧑 for a prompt by the user), with "📋 plan mode" appended for plan-mode turns; the per-turn statistics table marks them with 📋 as well.

For each turn, the file shows:

- **The prompt.** IDE notes, task notifications and context-compaction summaries are shortened or folded away.
- **The answer:** Claude's text after its last tool call, with a summary line below it:

  `⏱ 0m 54s · 🔧 6 tool calls · 💭 7 thinking · 🪙 5 134 output tokens (≈ 0,0946€) · 💶 ≈ 1,2762€ total`

  These numbers are for the main agent. If the turn started subagents (Agent tool or a workflow), the line also says how many and what they cost: `🤖 17 subagents in 1 workflow run (≈ 17,10€, …)`.
- **Work log** (collapsible): the text between tool calls and one line per tool call.
- **Files** (collapsible): a table of the files that were read (R), written (W) or executed (X).
  - **✓** means Claude used a file tool (Read, Write, Edit). This is exact.
  - **≈** means the access was inferred from a shell command (`cat`, `sed -i`, `>`, `cp`, `python script.py`, …). This is a heuristic: it can miss files (for example inside heredocs or commands built from variables) or list wrong ones.

If the session started subagents, a **Subagents** section follows the turns. Subagents run in the background and often outlast the turn that started them, so their usage is listed here instead of in the turns. There is one table per workflow run (or per turn, for single agents), collapsed under a line with its totals (agents, responses, tool calls, output tokens, cost, status counts); it has one row per agent: phase, start, duration, API responses, tool calls (❌ = failed), output tokens, context tokens, cost and status (✓ done, ⛔ ended by an API error such as a usage limit, ⏹ stopped, ▶ running). An agent stopped by a usage limit still counts with everything it used up to that point.

A statistics section closes the file:

- Number of turns (and how many were started by task notifications), time span, models, tool calls, context compactions, turns in plan mode, thinking blocks and API errors; counts that are zero (failed tool calls, compactions, plan-mode turns, API errors) are left out
- An **API errors** table, if there were any, with one row per reason (for example `usage_limit_reached` or `Connection error (ENOTFOUND)`). It shows how often each error ended a turn (⛔), ended a subagent, or was retried automatically (⚠️), with links to the turns and workflow runs where it happened
- Token usage of the main agent and of the subagents, with the estimated cost of each category
- A per-model table, shown only when the session used more than one model
- Calls per tool, for the main agent and the subagents
- A table with one row per turn, with the subagents each turn started and their cost; the turn numbers link to the turns
- All files touched, grouped into project files, other files, Claude's own files (`~/.claude`) and temporary files (`/tmp`). With subagents, the main agent's files come first (🤖 marks those a subagent touched too), then a second collapsible table with the files only subagents touched

**About the costs:** they are estimated from Anthropic's list prices for the API, for the raw tokens in the log. They show what the same requests would cost on the API, not what a subscription is billed. Prices are in USD and converted to EUR at a fixed rate.

## Setup

You need Python 3.8 or newer. The script uses only the standard library.

1. Copy the script, or symlink it so that changes made in this repo take effect right away:

   ```bash
   mkdir -p ~/.claude/hooks
   ln -s "$PWD/export-session.py" ~/.claude/hooks/export-session.py   # or: cp
   ```

2. Add the `hooks` block from [settings.example.json](settings.example.json) to `~/.claude/settings.json`. If that file already has hooks, merge its entries into them. Each event covers a different case:

   | Event | Covers |
   |---|---|
   | `Stop` | A turn that ends normally |
   | `StopFailure` | A turn that ends with an API error (usage or rate limit, authentication, billing, server error, …), where `Stop` doesn't fire |
   | `Interrupt` | A turn that ends because you interrupted it |
   | `SessionStart` | Resuming a session: catches up after a crash or a closed window, where no other hook ran |
   | `SessionEnd` | `/clear`, logout or exit. All `SessionEnd` hooks share a 1.5-second budget, so the final export of a very large session can be cut off; `Stop` has usually exported it already. |
3. In Claude Code, open `/hooks` once, or restart Claude Code, so the configuration is reloaded.

The example calls `/usr/bin/python3` directly, so that an active virtualenv's `python3` isn't used instead.

The `.jsonl` files contain everything from the session, including local paths and anything that showed up in tool output. Subagent logs can be large (tens of MB for a research workflow). To commit only the Markdown, add this to the project's `.gitignore`:

```gitignore
.ai/**/*.jsonl
.ai/sessions/*/
```

## Manual use

```bash
/usr/bin/python3 export-session.py [--full] [--commands] [--usd-per-eur RATE] <log.jsonl> [out.md]
```

Without `out.md`, the output is written next to the `.jsonl`. Subagent logs are read from the folder with the same name as the `.jsonl` (as the hook writes it), or else from the session's folder in `~/.claude/projects/`.

### Re-exporting all sessions of a project

After changing `export-session.py`, regenerate every Markdown file of a project by passing its sessions folder instead of a single log. Use the same options as your hook command (in particular the mask paths), so the output matches what the hook writes:

```bash
cd ~/path/to/project
/usr/bin/python3 ~/.claude/hooks/export-session.py --mask-path ~/work .ai/sessions
```

This re-renders each `*.jsonl` directly in that folder into the `.md` next to it. It does not copy anything from `~/.claude/projects/`, so it uses the logs as they were last exported. A log that fails is reported and skipped, and the exit code is then 1.

| Option | Default | Effect |
|---|---|---|
| `--full` | off | Work log with each tool call's input and output (cut at 1,500 characters) and any visible thinking |
| `--commands` | off | Also list the executed shell commands below the file table |
| `--usd-per-eur RATE` | `1.0855` | Exchange rate for the cost estimate |
| `--mask` | off | Mask private path prefixes in the Markdown (see below) |
| `--mask-path PATH` | – | Another prefix to mask; repeatable, implies `--mask` |
| `--mask-as TEXT` | `<masked>` | Replacement text |

The same options work in hook mode. Append them to the hook `command` in `settings.json`, for example `… export-session.py --full`.

### Masking paths for publishing

Absolute paths show your user name and folder layout. With `--mask`, the Markdown replaces these prefixes with `<masked>`:

- your home folder (`$HOME`)
- the folder that contains the project
- each `--mask-path`

The longest matching prefix wins, so the last folder before the project stays readable. For example, with the project `/home/me/work/app`:

| In the log | In the Markdown |
|---|---|
| `/home/me/work/app/src/main.py` | `<masked>/app/src/main.py` |
| `/home/me/.config/foo.toml` | `<masked>/.config/foo.toml` |
| `/tmp/claude-1000/-home-me-work-app/…/scratchpad/x.md` | `/tmp/claude-1000/-<masked>-app/…/scratchpad/x.md` |
| `~/work/other/notes.md` | `<masked>/other/notes.md` (`~/` on its own stays) |

If your projects live in several folders, name each of them so that every project keeps its own name, for example in all five hook commands:

```
/usr/bin/python3 ~/.claude/hooks/export-session.py --mask-path ~/work --mask-path ~/private
```

Only the Markdown is masked. The `.jsonl` files stay unchanged, so they can be rendered again; keep them out of anything you publish (see the `.gitignore` above). Masking only covers paths: with `--full`, tool output can still show your user name in other places, for example in the owner column of `ls -l`.

## Maintenance

These constants are at the top of `export-session.py`:

- `PRICES` (with `LONG_PROMPT` and `USD_PER_EUR`) is copied in [activity/pricing.py](../activity/pricing.py); change both. The activity script warns when they differ.
- `PRICES` holds the USD price per million tokens for input, output and cache reads, matched by the longest model-ID prefix. Add new models here; responses from unknown models are left out of the cost, with a note.
- `USD_PER_EUR` is the default exchange rate (the ECB reference rate on 2026-12-10).
- `OUT_LIMIT` and `IN_LIMIT` set how much tool output and input `--full` shows.
