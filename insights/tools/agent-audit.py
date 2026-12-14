#!/usr/bin/env python3
"""Audit what Claude Code subagents actually did, from their transcripts.

  agent-audit.py [--project DIR] [--reports DIR] [--urls]

--project DIR   project whose transcripts to read (default: current directory).
                Transcripts live in ~/.claude/projects/<encoded-path>/<session>/subagents/.
--reports DIR   also list URLs that agents fetched (WebFetch) but that appear in no
                file under DIR, i.e. sources that were possibly lost after an abort.
--urls          print every fetched URL with the number of fetches.

Prints per tool the number of calls (e.g. to check whether agents really used several
search routes) and per model the number of agents.
"""
import argparse
import collections
import glob
import json
import os
import re

SEARCH_HOSTS = ("duckduckgo.com", "bing.com", "mojeek.com", "qwant.com", "google.",
                "search.brave.com", "startpage.com", "yandex.", "ecosia.org", "web.archive.org")


def transcripts(project):
    enc = re.sub(r"[/.]", "-", os.path.abspath(project))
    base = os.path.expanduser(f"~/.claude/projects/{enc}")
    return glob.glob(f"{base}/*/subagents/**/agent-*.jsonl", recursive=True)


def tool_uses(path):
    for line in open(path, errors="replace"):
        try:
            msg = json.loads(line).get("message") or {}
        except json.JSONDecodeError:
            continue
        if msg.get("role") == "assistant":
            yield msg.get("model"), None, None
        content = msg.get("content")
        for c in content if isinstance(content, list) else []:
            if isinstance(c, dict) and c.get("type") == "tool_use":
                yield msg.get("model"), c.get("name"), c.get("input") or {}


def norm(u):
    return u.rstrip("/.,;")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", default=".")
    ap.add_argument("--reports")
    ap.add_argument("--urls", action="store_true")
    a = ap.parse_args()

    files = transcripts(a.project)
    if not files:
        raise SystemExit(f"no subagent transcripts found for {os.path.abspath(a.project)}")
    tools, models, fetched = collections.Counter(), collections.Counter(), collections.Counter()
    search_routes = collections.Counter()
    for f in files:
        model = None
        for m, name, inp in tool_uses(f):
            model = model or (m if m and not m.startswith("<") else None)
            if name is None:
                continue
            tools[name] += 1
            if name == "WebSearch":
                search_routes["WebSearch (built-in)"] += 1
            if name == "WebFetch" and str(inp.get("url", "")).startswith("http"):
                u = norm(inp["url"])
                host = re.sub(r"^https?://(www\.)?", "", u).split("/")[0]
                engine = next((h for h in SEARCH_HOSTS if h in host), None)
                if engine:
                    search_routes[f"WebFetch {engine}"] += 1
                elif re.search(r"[?&](q|query|s|search|suche)=", u):
                    search_routes["WebFetch site search"] += 1
                else:
                    fetched[u] += 1
        models[model or "(no model response, e.g. aborted)"] += 1

    print(f"{len(files)} agent transcripts\n\nagents per model:")
    for m, n in models.most_common():
        print(f"  {n:6}  {m}")
    print("\ntool calls:")
    for t, n in tools.most_common():
        print(f"  {n:6}  {t}")
    print("\nsearch routes:")
    for r, n in search_routes.most_common() or [("(none)", 0)]:
        print(f"  {n:6}  {r}")
    print(f"\n{len(fetched)} distinct pages fetched (search pages excluded)")
    if a.urls:
        for u, n in fetched.most_common():
            print(f"  {n:4}  {u}")

    if a.reports:
        texts = []
        for root, _, names in os.walk(a.reports):
            for n in names:
                try:
                    texts.append(open(os.path.join(root, n), errors="replace").read())
                except OSError:
                    continue
        alltext = "\n".join(texts)
        lost = sorted(u for u in fetched if u not in alltext)
        print(f"\n{len(lost)} of {len(fetched)} fetched pages are not linked in {a.reports}:")
        for u in lost:
            print(f"  {u}")


if __name__ == "__main__":
    main()
