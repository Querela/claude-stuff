# Claude Code session export

A Claude Code hook that saves every session log into the project it belongs to, so prompts and solutions stay with the code.

Whenever a turn ends (normally, with an API error such as a usage limit, or by an interrupt), when a session is started or resumed, and when it ends, it writes these files to `<project>/.ai/sessions/`:

- `<date>_<time>_<session>.jsonl` is the complete raw log, copied from `~/.claude/projects/`.
- `<date>_<time>_<session>/` holds the raw logs of the session's subagents (`subagents/`, one `.jsonl` per agent) and workflow runs (`workflows/`), if there are any. Unchanged files are not copied again.
- `<date>_<time>_<session>.md` is a readable version of these logs.

The files are overwritten on each run, so they always hold the latest state of the session. Sessions started in `$HOME` or `/` are skipped.

## The Markdown file

For each turn, the file shows:

- **The prompt.** IDE notes, task notifications and context-compaction summaries are shortened or folded away.
- **The answer:** Claude's text after its last tool call, with a summary line below it:

  `⏱ 0m 54s · 🔧 6 tool calls · 💭 7 thinking · 🪙 5 134 output tokens (≈ 0,0946€) · 💶 ≈ 1,2762€ total`

  These numbers are for the main agent. If the turn started subagents (Agent tool or a workflow), the line also says how many and what they cost: `🤖 17 subagents in 1 workflow run (≈ 17,10€, …)`.
- **Work log** (collapsible): the text between tool calls and one line per tool call.
- **Files** (collapsible): a table of the files that were read (R), written (W) or executed (X).
  - **✓** means Claude used a file tool (Read, Write, Edit). This is exact.
  - **≈** means the access was inferred from a shell command (`cat`, `sed -i`, `>`, `cp`, `python script.py`, …). This is a heuristic: it can miss files (for example inside heredocs or commands built from variables) or list wrong ones.

If the session started subagents, a **Subagents** section follows the turns. Subagents run in the background and often outlast the turn that started them, so their usage is listed here instead of in the turns. There is one table per workflow run (or per turn, for single agents), with one row per agent: phase, start, duration, API responses, tool calls (❌ = failed), output tokens, context tokens, cost and status (✓ done, ⛔ ended by an API error such as a usage limit, ⏹ stopped, ▶ running). An agent stopped by a usage limit still counts with everything it used up to that point.

A statistics section closes the file:

- Number of turns, time span, models, tool calls, thinking blocks and API errors
- Token usage of the main agent and of the subagents, with the estimated cost of each category
- A per-model table, shown only when the session used more than one model
- Calls per tool, for the main agent and the subagents
- A table with one row per turn, with the subagents each turn started and their cost
- All files touched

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

| Option | Default | Effect |
|---|---|---|
| `--full` | off | Work log with each tool call's input and output (cut at 1,500 characters) and any visible thinking |
| `--commands` | off | Also list the executed shell commands below the file table |
| `--usd-per-eur RATE` | `1.0855` | Exchange rate for the cost estimate |

The same options work in hook mode. Append them to the hook `command` in `settings.json`, for example `… export-session.py --full`.

## Maintenance

These constants are at the top of `export-session.py`:

- `PRICES` holds the USD price per million tokens for input, output and cache reads, matched by the longest model-ID prefix. Add new models here; responses from unknown models are left out of the cost, with a note.
- `USD_PER_EUR` is the default exchange rate (the ECB reference rate on 2026-12-10).
- `OUT_LIMIT` and `IN_LIMIT` set how much tool output and input `--full` shows.
