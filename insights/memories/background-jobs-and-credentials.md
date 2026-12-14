---
name: background-jobs-and-credentials
description: Non-LLM background jobs keep running through usage limits, so read their logs first on resume; credentials go in a .env that is git-ignored before anything else
metadata:
  type: feedback
---

Non-LLM background jobs (link archiving, link checks, data scripts) keep running when Claude hits its usage limit, which is good. When resuming, first read their logs and state files, integrate the results, and only then continue with the agent work.

Credentials go in `.env`. Make sure `.env` is in `.gitignore` **before** the file is created or anything is committed. Scripts load `.env` themselves and never print the values.

**Why:** On resume, results of background jobs were otherwise easy to overlook. A `.env` was once created while it was not yet git-ignored.

**How to apply:** When starting a background job, note its log/state path in the resume instructions (CLAUDE.md). Before asking the user for an API key, add `.env` to `.gitignore`. Related: [[archive-links-during-research]], [[resumable-token-heavy-tasks]].
