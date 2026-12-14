---
name: search-diversity
description: Web research must use several search engines plus the sites' own search, log the search routes, and follow a source hierarchy (official/primary first)
metadata:
  type: feedback
---

Don't rely on the single built-in WebSearch tool (one provider, the engine behind it is not visible, and its quota can run out early). Every research agent prompt should also require:

- other engines via WebFetch: DuckDuckGo (HTML version, `html.duckduckgo.com/html/?q=`), Bing, Mojeek, Qwant, Brave. Google usually blocks automated fetches, so say so instead of silently skipping it.
- the **site-internal search** of each key institution or website.
- a search log per unit and a "search evidence" section per report: which routes, queries, results.

"Nothing found" from a single search route is weak evidence; confirm it with a second route.

Source hierarchy: official and primary sources first (official journals, legislation databases, authorities, courts, the institution's own pages), then scientific literature and quality press. Vendor pages only for claims about their own products. Secondary sources (blogs, law-firm pages, unofficial commentary sites, wikis) only supplement; if one is the sole support for a claim, mark it. An institution's own statements are authoritative for its own rules, not for their legal correctness.

**Why:** An audit of agent transcripts showed ~580 searches all through one provider and zero site searches, which undermined the "nothing found" conclusions. Several claims initially rested on an unofficial commentary site instead of the official legal text.

**How to apply:** Put the search-diversity rule and the source hierarchy into the shared agent instructions. Verify afterwards that it really happened by counting WebSearch/WebFetch calls in the agent transcripts. Report the search routes in the final report's confidence section. Related: [[resumable-token-heavy-tasks]], [[post-cutoff-fact-check]].
