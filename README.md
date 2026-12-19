# Claude stuff

Tools and notes for working with Claude Code. Each folder has its own README with setup and details.

| Folder | What it does |
|---|---|
| [session-export/](session-export/) | A Claude Code hook that saves every session into the project it belongs to (`<project>/.ai/sessions/`): the raw `.jsonl` log, the logs of its subagents, and a **readable Markdown version** with prompts, answers, work log, files touched, token usage and estimated costs. |
| [activity/](activity/) | A summary of your Claude Code activity across all sessions: when and how much you used Claude (per day, week, month, and inside the **5-hour and weekly usage windows**, detected from the logs), models, subagents, plan mode, skills, tokens and estimated costs. Prints a terminal summary; `--html` writes a report with charts. |
| [insights/](insights/) | Lessons from a large multi-agent research project, generalized for any token-heavy work (e.g., `/deep-research`, workflows, long agent runs): make tasks resumable, stagger agents, diversify sources, keep evidence. Comes as a document, as ready-to-install Claude Code memory files, and with a script that audits what subagents actually did. |

## Quick start

**Session export:** symlink the script into `~/.claude/hooks/` and add the hooks from [settings.example.json](session-export/settings.example.json) to `~/.claude/settings.json`:

```bash
mkdir -p ~/.claude/hooks
ln -s "$PWD/session-export/export-session.py" ~/.claude/hooks/export-session.py
```

**Activity:** run the script; add `--html report.html --open` for the charts:

```bash
activity/claude-activity.py
```

**Insights:** reference the lessons in all projects, or install the memories for one project:

```bash
insights/install.sh --global
insights/install.sh ~/path/to/project
```

This repo's own sessions are in [.ai/sessions/](.ai/sessions/). Only the Markdown files are committed (without the raw `.jsonl` logs).
