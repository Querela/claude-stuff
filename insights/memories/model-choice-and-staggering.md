---
name: model-choice-and-staggering
description: Before multi-agent runs, propose a per-stage model plan and ask before any model change; stagger subagents (~3 at a time) and stop launching after the first limit failure
metadata:
  type: feedback
---

Before token-heavy multi-agent runs, decide which model fits each stage and **ask the user before changing the model**, also between runs. A pattern that worked: the cheaper model (Sonnet) for web search, extraction, overviews and indexes; the strongest model (Opus) for fact-checking hard (e.g. legal) questions, synthesis, drafting, critique and final reports. Sonnet's research quality was good (sources cited, uncertainty marked, contradictions named).

Stagger subagents instead of starting them all at once: about 3 in parallel, in priority order. The workflow's limit of 10 parallel agents is a ceiling, not a target. Units that depend on others (synthesis, final report) start later. Stop launching new agents after the first failure (e.g. usage limit), so no tokens are burnt on agents that cannot finish.

**Why:** A silent switch to Sonnet surprised the user. ~20 parallel agents ran into the 5-hour plan limit together and wasted their tokens. The usage limit was reached because too many agents ran at once, not because of the model.

**How to apply:** Present a short per-stage model plan (AskUserQuestion) before launching. Keep models visible in the workflow script (e.g. a `MODELS` constant, overridable via `args.models`) and concurrency in `args.maxParallel`. The remaining plan quota cannot be queried; staggered starts plus halt-on-first-failure stand in for dynamic scaling. Rough reference values: 12 mixed-model agents used ~1.6M tokens in 40 min; 16 mostly-Sonnet agents ~1.75M tokens in 7 min. Related: [[resumable-token-heavy-tasks]].
