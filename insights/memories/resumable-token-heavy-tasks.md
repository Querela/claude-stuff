---
name: resumable-token-heavy-tasks
description: Token-heavy tasks (workflows, /deep-research, multi-agent research) must be resumable from on-disk checkpoints and transparent about usage-limit aborts
metadata:
  type: feedback
---

Build token-heavy work (Workflows, /deep-research, multi-agent research) so it can be resumed at any point, also in a new session or on another machine:

- Split it into small units. Each unit writes its results to disk **as it goes** and a status/marker file when done (e.g. `.status/<unit>.json`).
- A rerun skips finished units. A partially finished unit reads its existing files and only adds what is missing.
- Provide a status command (a script or a documented `ls`/`jq` one-liner) and write the resume steps into the project's CLAUDE.md, so "resume" works from any fresh session.
- The synthesis step reads results from the status/result files, not from workflow memory.

**Why:** A 5-hour usage limit aborted a workflow of 11 parallel agents after ~8 minutes and ~1.5M tokens; no agent had finished, and it was unclear what was lost and how to continue. Workflow `resumeFromRunId` only works within the same session and only reuses agents that fully finished.

**How to apply:** Design checkpoints, status command and resume instructions *before* launching. When the built-in deep-research flow is used, wrap or adapt it so results land on disk incrementally. When an abort happens, report plainly what persisted, what was lost (tokens, in-flight work) and the exact resume steps. After an abort, reconcile lost work, don't just rerun: compare the URLs the aborted agents fetched (their transcripts under `~/.claude/projects/<project>/<session>/subagents/`) with the links in the results, and triage each missing one into adopted or discarded, with a reason. Related: [[model-choice-and-staggering]], [[background-jobs-and-credentials]].
