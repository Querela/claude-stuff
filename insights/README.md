# Insights for token-heavy and multi-agent work

What Claude Code learned in a large, multi-day research project with workflows of many subagents, generalized so that it helps with any similar task: `/deep-research`, Workflows, long agent runs, web research.

The main points:

- **Make it resumable.** Small units that write results to disk at once, status files, resume instructions in `CLAUDE.md`. A usage limit can abort everything after minutes.
- **Stagger agents.** About 3 at a time, stop on the first failure, and ask the user before changing models.
- **Diversify and verify.** Several search engines and site searches, official sources first, systematic checks of claims newer than the model's knowledge cutoff.
- **Keep the evidence.** Archive links while researching, audit what agents actually did, report bias and limits.

| File | Content |
|---|---|
| [lessons-learned.md](lessons-learned.md) | the full lessons, with what went wrong and reference values |
| [memories/](memories/) | the same rules as Claude Code memory files (with frontmatter), ready to install |
| [install.sh](install.sh) | installs the memories for a project, or references the lessons globally |
| [tools/agent-audit.py](tools/agent-audit.py) | reads subagent transcripts: agents per model, tool calls, search routes used, fetched pages missing from the results |

## Usage

**For all projects:** reference the lessons from your global `~/.claude/CLAUDE.md`:

```bash
insights/install.sh --global
```

**For one project:** copy the memories into that project's Claude Code memory folder, so Claude treats them as its own memories and keeps them up to date:

```bash
insights/install.sh ~/path/to/project   # default: current directory
```

Or import the lessons in the project's `CLAUDE.md` with a line `@path/to/insights/lessons-learned.md`.

**Audit agent runs** (run it in the project directory, or pass `--project`):

```bash
python3 insights/tools/agent-audit.py                      # agents per model, tool calls, search routes
python3 insights/tools/agent-audit.py --reports docs/      # + fetched pages that are linked nowhere in docs/
python3 insights/tools/agent-audit.py --urls               # + every fetched URL
```

## Maintenance

When a new lesson comes up in a project, add it to `lessons-learned.md` and as a memory file in `memories/` (plus its line in `memories/MEMORY.md`). Keep both general: no project-specific scripts or paths, no personal data ("the user" for the person who gave the task).
