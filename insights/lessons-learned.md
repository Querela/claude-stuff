# Lessons learned: token-heavy and multi-agent work with Claude Code

These lessons come from a large web research project (December 2026, Claude Code in VS Code): workflows with more than 150 subagents, 66 work units in 8 runs, about 9.2M subagent tokens. They apply to any task that needs many tokens or subagents, including `/deep-research`.

## 1. Plan for resuming up front, not afterwards

- **What went wrong:** The first run started 11 Opus agents in parallel. After about 8 minutes the 5-hour usage limit hit, at about 1.56M tokens. No agent finished. Only files the agents had already written survived.
- **Why the built-in mechanism is not enough:** `resumeFromRunId` only works within the same session and only reuses agents that fully finished.
- **Solution:**
  - Split the work into **small units** (one per topic, institution, source, …).
  - Each unit writes its files **immediately** and a **status file** at the end (e.g. `.status/<unit>.json`).
  - The workflow script gets the finished units as `args.done` (from a status script or `ls .status`) and skips them.
  - A unit that was aborted reads its existing files on restart and only adds what is missing.
- Put the **resume instructions** into the project's `CLAUDE.md`. Then any new session on any machine can continue with "resume".
- The **synthesis** reads results from the status/result files, not from the workflow's memory.

## 2. After an abort: reconstruct what was lost, don't just report it

- Researching again does not mean finding the same sources again.
- Compare the URLs fetched in the agents' transcripts (`~/.claude/projects/<project>/<session>/subagents/workflows/wf_*/agent-*.jsonl`) with the links in the results: [tools/agent-audit.py](tools/agent-audit.py) `--reports <dir>`. In our case, 184 of 418 fetched URLs were in no report. A dedicated unit checks each one: adopt or discard, with a reason.
- Say openly what cannot be reconstructed: search result lists without a page fetch, and the agents' intermediate reasoning.
- Keep a run log: runs, models, concurrency, aborts, tokens.

## 3. Choose models deliberately and ask the user

- **Before every run:** present a model plan per stage and **get it confirmed**. No silent model switches.
- **Worked well:** Sonnet for web search, extraction, overview files and indexes. Opus for fact-checking hard (legal) questions, synthesis, drafting, critique and the final report.
- Sonnet's research quality was good: sources cited, uncertainty marked, contradictions named. The limit was hit because too many agents ran at once, not because of the model.
- Keep the models per stage visible in the script (`MODELS`) and overridable via `args.models`.

## 4. Stagger subagents instead of starting them all at once

- **Limit concurrency:** about 3 at a time, in priority order. The workflow limit of 10 parallel agents is not a target.
- **Stop on the first failure:** if an agent fails, e.g. on the usage limit, the workflow starts no new ones. No tokens are burnt on agents that cannot finish anyway.
- **What doesn't work:** the remaining plan quota cannot be queried. Staggered starts with stop-on-first-failure are the practical stand-in for dynamic scaling.
- **Dependencies:** units that build on others (synthesis, final report) start afterwards.
- **Reference values:** 12 agents with mixed models used about 1.6M tokens in 40 minutes. 16 mostly-Sonnet agents used about 1.75M tokens in 7 minutes.

## 5. Search diversity

- The built-in WebSearch tool is **a single provider**; the engine behind it is not visible. Several agents also reported that their search quota ran out early.
- **Rule for every research prompt:**
  - also use DuckDuckGo (HTML version), Bing, Mojeek, Qwant or Brave via WebFetch; Google usually blocks automated fetches
  - for important institutions, use **the website's own search**
  - one "search evidence" section per report and one search log per unit
- **Check that it really happened:** count WebSearch and WebFetch calls in the agent transcripts ([tools/agent-audit.py](tools/agent-audit.py) lists the search routes). In our first audit, ~580 searches all went through one provider, with zero site searches.
- "Nothing found" is weak evidence without a second search route.
- Optional: a self-hosted meta search (e.g. SearXNG) gives agents several engines through one endpoint.

## 6. Archive links right away

- Web pages change. Don't archive links only at the end, but **during** the research: a background watcher (plain shell/Python, no tokens) collects the links from the result files every 10 minutes and submits new ones to the Wayback Machine. Make it idempotent and lock it against parallel runs (`flock`).
- Anonymously, the Wayback Machine allows only about one URL every 15 seconds. With an archive.org key (`IA_ACCESS_KEY`, `IA_SECRET_KEY`, SPN2 API) it is faster.

## 7. Fact-checking beyond the model's knowledge cutoff

- The model cannot check claims dated after its knowledge cutoff against its own knowledge. They come only from web search and are especially error-prone, e.g. a proposal mistaken for an adopted law, or wrong dates.
- A script finds such claims (sentences with dates between cutoff and today), merges duplicates and bundles them into check packages, one agent each.
- **Rule:** primary source plus a second source via a different search route. If in doubt: "not verifiable". Corrections go to every place the claim occurs, and there is one central verification register.
- **Limits:** new facts without a date are not caught, and the same model family checks itself. A real cross-check needs other models (e.g. Mistral or open-weight models) or domain experts.

## 8. Bias and transparency

- Anthropic models come from a US company and were trained on mostly English data. They tend towards large, well-indexed institutions and towards US concepts (e.g. "fair use" instead of the copyright exceptions of other jurisdictions). When evaluating AI vendors, there is a conflict of interest.
- So every final report includes: coverage and limits, suggestions for continuing, confidence per area, the search routes used, bias and countermeasures.

## 9. Practical notes (VS Code)

- Workflows run in the background. Progress: `/workflows` or your status script.
- Messages sent while a workflow runs do arrive. But a running workflow doesn't pick up script changes; new units only run on the next start.
- Don't move files while agents write to them. Restructure after the run, then check relative links.

## 10. Background jobs and credentials

- Jobs without an LLM part (archive watcher, link check, scripts) keep running when Claude's usage limit is reached. Good. On resume, read their logs and status files first, integrate the results, then continue.
- Credentials go in a `.env` that is in `.gitignore` **before** it is created or anything is committed. Scripts load the `.env` themselves and never print the values.

## 11. Resume automatically after the limit

- An hourly Claude Code cron job (`CronCreate`, at a minute shortly after the observed reset times) checks:
  - If a workflow is still running, it does nothing.
  - If all units are done, it deletes itself and summarizes the result.
  - Otherwise it resumes the work as described in `CLAUDE.md`, without changing models and with at most 3 agents.
- **Caveat:** by default the job is bound to the session and is gone when Claude Code exits. A durable job (`durable: true`) survives restarts.

## 12. Readability

- Spell out abbreviations on first use; a script plus an agent can build a central glossary of abbreviations.
- Every report longer than ~600 words starts right after the heading with a **TL;DR**: 3 to 5 bullet points. Put the rule into the agents' shared instructions. Retrofit existing reports at the end of the workflow, after all fact corrections.

## 13. Source hierarchy

- Support claims first with **official sources** (official journals, legislation databases, authorities, courts) or the **institution's own source**. Then scientific literature and quality press. Vendor pages only for claims about their own products. Secondary sources (blogs, law-firm pages, unofficial commentary sites, wikis) only supplement; if one of them is the only support, mark it.
- An institution's own statements are authoritative for its own rules, not for their legal correctness.
- A script can assign every link to a tier; a unit then replaces secondary-only support, and a report rates reliability. Example: in the legal part of our project, 17 links initially pointed to an unofficial commentary site instead of the official legal text.

## 14. Cross-checking with other models (via API)

- Reasoning models (DeepSeek, Qwen, Mistral Large, …) often return **empty** answers when `max_tokens` is tight, because the thinking phase uses up the budget. Detect empty answers, retry with a larger budget, and label them `EMPTY` instead of "not evaluable".
- Respect rate limits: read the `x-ratelimit-*` headers, pause in bounded steps (reset values are only estimates), and stop cleanly when a daily quota is exhausted.
- Save after **every** request, so aborts cost nothing.
- Keep results per model in separate files and **merge** new runs. Always build the comparison table from all existing results (`--rebuild`, no API calls). Only fetch what is missing (`--retry-missing`), so no call is made twice.
