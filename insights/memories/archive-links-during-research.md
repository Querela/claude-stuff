---
name: archive-links-during-research
description: Archive cited web links continuously while research runs (e.g. Wayback Machine watcher in the background), not only at the end
metadata:
  type: feedback
---

When research produces reports with web links that should be archived, start archiving **in parallel with the research**: a background watcher (plain script, no LLM, so no tokens) that periodically collects new links from the result files and submits them to the Wayback Machine. Hours later is fine; a day or more later is not.

**Why:** Web pages change; the archived snapshot should match what was actually researched. With usage-limit aborts and resumes, "at the end" can be days later.

**How to apply:** Launch the watcher together with any research workflow. Make it idempotent (remember already archived URLs) and lock it against concurrent runs (`flock`). Anonymous Save Page Now allows only about one URL every 15 s; with an archive.org S3 key (SPN2 API, `IA_ACCESS_KEY`/`IA_SECRET_KEY` in `.env`) it is faster. Related: [[background-jobs-and-credentials]], [[resumable-token-heavy-tasks]].
