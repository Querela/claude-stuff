---
name: post-cutoff-fact-check
description: Claims dated after the model's knowledge cutoff come only from web search; extract and verify them systematically (primary source + independent second route) and keep a register
metadata:
  type: feedback
---

Claims about events after the model's knowledge cutoff cannot be checked against the model's own knowledge. They come only from web search and are especially error-prone (proposal vs. adopted law, wrong dates, outdated status).

Verify them systematically:

- Extract such claims from the results with a script (e.g. sentences with dates between the cutoff and today), merge duplicates and bundle them into check packages, one agent per package.
- Rule: primary source plus a second source found via a different search route. If in doubt, mark it "not verifiable".
- Apply corrections at every place the claim occurs, and keep a central verification register.

**Why:** The user asked for this in a research project where much of the topic (regulation still in progress) was newer than the model.

**How to apply:** Plan a fact-check stage before the synthesis in any research workflow on recent topics. Be open about the limits: undated new facts are not caught, and the same model family checking itself is no independent review. For that, cross-check with other models (e.g. Mistral or open-weight models via an API) or domain experts. Related: [[search-diversity]], [[resumable-token-heavy-tasks]].
