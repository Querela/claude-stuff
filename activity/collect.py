"""Find Claude Code session logs, parse them into compact records and cache the result per file.

A session is its main log (<sid>.jsonl) plus a sidecar folder (<sid>/ in ~/.claude/projects, or <base>/
next to an export in <project>/.ai/sessions) with:
  subagents/agent-*.jsonl                    Agent/Task tool subagents (+ agent-*.meta.json)
  subagents/workflows/<run>/agent-*.jsonl    workflow agents (+ meta)
  subagents/model-calls/calls.jsonl.record   compaction calls (usage of the summarizing request)
  workflows/<run>.json                       workflow run record (name, status, agent count)
"""
import glob
import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime, timezone

PARSER_VERSION = 3
CACHE_DIR = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "claude-activity")
PROJECTS = os.path.expanduser("~/.claude/projects")


# ---------------------------------------------------------------- small helpers
def parse_ts(ts):
    """ISO timestamp ("2026-12-11T02:08:43.089Z") -> epoch seconds (float), or None."""
    if not ts or len(ts) < 19:
        return None
    try:
        dt = datetime(int(ts[0:4]), int(ts[5:7]), int(ts[8:10]), int(ts[11:13]), int(ts[14:16]), int(ts[17:19]),
                      tzinfo=timezone.utc)
    except ValueError:
        return None
    frac = ts[19:].lstrip(".").rstrip("Z")
    ms = int(frac[:3].ljust(3, "0")) if frac[:3].isdigit() else 0
    return dt.timestamp() + ms / 1000


def text_of(content):
    if isinstance(content, str):
        return content
    return "\n".join(c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text")


def usage_row(ts, model, u):
    """Compact response record: [ts, model, input, cache_write_5m, cache_write_1h, cache_read, output, thinking, fast]."""
    cw = u.get("cache_creation_input_tokens", 0) or 0
    det = u.get("cache_creation") or {}
    cw1h = det.get("ephemeral_1h_input_tokens", 0) or 0
    cw5 = det.get("ephemeral_5m_input_tokens", cw - cw1h) if det else cw
    think = (u.get("output_tokens_details") or {}).get("thinking_tokens", 0) or 0
    return [ts, model, u.get("input_tokens", 0) or 0, cw5 or 0, cw1h, u.get("cache_read_input_tokens", 0) or 0,
            u.get("output_tokens", 0) or 0, think, 1 if u.get("speed") == "fast" else 0]


def limit_info(e):
    """(type, resetsAt) of a usage-limit record, or None. keep in sync with fatal_reason() in export-session.py."""
    for q in (e.get("quotaLimits"), (e.get("apiErrorParams") or {}).get("rate_limit_info"),
              (e.get("error") or {}).get("rateLimits") if isinstance(e.get("error"), dict) else None):
        if isinstance(q, dict) and q.get("rateLimitType") and q.get("resetsAt"):
            return q["rateLimitType"], q["resetsAt"]
    return None


def retry_reason(e):
    """keep in sync with retry_reason() in session-export/export-session.py"""
    er = e.get("error")
    if not isinstance(er, dict):
        return str(er or "error")[:80]
    code = (er.get("connection") or {}).get("code") or (f"HTTP {er['status']}" if er.get("status") else "")
    return (er.get("message") or "error").rstrip(".") + (f" ({code})" if code else "")


# keep in sync with is_prompt() in session-export/export-session.py
def is_prompt(e):
    if e.get("type") != "user" or e.get("isSidechain") or e.get("isMeta"):
        return False
    c = e.get("message", {}).get("content")
    if isinstance(c, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c):
            return False
        c = text_of(c)
    c = (c or "").strip()
    return bool(c) and not c.startswith("<system-reminder>") and not c.startswith("<local-command")


def prompt_kind(e):
    """user / notification (only task notifications) / compact (summary after a compaction)."""
    if e.get("isCompactSummary"):
        return "compact"
    t = text_of(e["message"].get("content"))
    t = re.sub(r"<(system-reminder|ide_opened_file|ide_selection)>.*?</\1>", "", t, flags=re.S)
    rest = re.sub(r"<task-notification>.*?</task-notification>", "", t, flags=re.S).strip()
    return "notification" if not rest and "<task-notification>" in t else "user"


# ---------------------------------------------------------------- parsing one file
def _records(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            # Fast path: bookkeeping records (api-request, ai-title, mode, …) start with their type; none is needed.
            if line.startswith('{"type":"'):
                continue
            try:
                yield json.loads(line)
            except ValueError:
                continue


def parse_log(path):
    """Main or subagent log -> dict of compact, JSON-serializable facts."""
    d = {"sid": "", "cwd": "", "entry": "", "agent": "", "first": None, "last": None,
         "resp": {}, "turns": [], "tools": Counter(), "tool_errors": 0, "skills": Counter(), "commands": Counter(),
         "agents": Counter(), "workflows": 0, "plans": 0, "compactions": [], "away": 0,
         "fatal": [], "retries": [], "limits": [], "finished": False}
    cur = None
    for e in _records(path):
        t = e.get("type")
        ts = parse_ts(e.get("timestamp"))
        d["sid"] = d["sid"] or e.get("sessionId", "")
        d["cwd"] = d["cwd"] or e.get("cwd", "")
        d["entry"] = d["entry"] or e.get("entrypoint", "")
        d["agent"] = d["agent"] or e.get("agentId", "")
        if ts and t in ("user", "assistant", "system", "attachment"):
            d["first"] = d["first"] or ts
            d["last"] = ts
        if is_prompt(e) and ts:
            cmd = re.search(r"<command-name>/?([^<\s]+)</command-name>", text_of(e["message"].get("content")))
            if cmd:
                d["commands"][cmd.group(1)] += 1
            # turn: [start, end, kind, plan, failed_code]
            cur = [ts, ts, prompt_kind(e), 1 if e.get("permissionMode") == "plan" else 0, ""]
            d["turns"].append(cur)
            continue
        if cur and ts and t in ("user", "assistant", "system", "attachment") and e.get("subtype") != "stop_hook_summary":
            cur[1] = ts
        if t == "assistant":
            msg = e.get("message") or {}
            if e.get("isApiErrorMessage") or e.get("apiError"):
                code = str(e.get("apiError") or e.get("error") or "error")
                d["fatal"].append([ts, code])
                lim = limit_info(e)
                if lim:
                    d["limits"].append([ts, lim[0], lim[1]])
                if cur:
                    cur[4] = code
                continue
            u = msg.get("usage")
            if u and msg.get("id") and msg.get("model") not in (None, "<synthetic>"):
                d["resp"][msg["id"]] = usage_row(ts, msg["model"], u)   # last record of a message has the final usage
            d["finished"] = msg.get("stop_reason") == "end_turn"
            for c in msg.get("content") or []:
                if not isinstance(c, dict) or c.get("type") != "tool_use":
                    continue
                name, inp = c.get("name", "?"), c.get("input") or {}
                d["tools"][name] += 1
                if name == "Skill" and inp.get("skill"):
                    d["skills"][str(inp["skill"])] += 1
                elif name in ("Agent", "Task"):
                    d["agents"][str(inp.get("subagent_type") or "general-purpose")] += 1
                elif name == "Workflow":
                    d["workflows"] += 1
                elif name == "ExitPlanMode":
                    d["plans"] += 1
        elif t == "user":
            c = (e.get("message") or {}).get("content")
            if isinstance(c, list):
                d["tool_errors"] += sum(1 for x in c if isinstance(x, dict) and x.get("type") == "tool_result" and x.get("is_error"))
        elif t == "system":
            st = e.get("subtype")
            if st == "compact_boundary":
                m = e.get("compactMetadata") or {}
                d["compactions"].append([ts, m.get("trigger") or "auto", m.get("preTokens") or 0])
            elif st == "informational" and e.get("tag") == "compacted_while_away":
                d["away"] += 1
            elif st == "api_error":
                d["retries"].append([ts, retry_reason(e)])
                lim = limit_info(e)
                if lim:
                    d["limits"].append([ts, lim[0], lim[1]])
    d["resp"] = sorted(d["resp"].values(), key=lambda r: r[0] or 0)
    return d


def parse_compactions(path):
    """subagents/model-calls/calls.jsonl.record -> response rows of the compaction requests."""
    rows, model = [], "?"
    for e in _records(path):
        a = e.get("attachment") if e.get("type") == "attachment" else None
        if not isinstance(a, dict) or a.get("type") != "model_call":
            continue
        if a.get("sent"):
            model = a["sent"].get("model") or model
        came = a.get("came") or {}
        if came.get("usage"):
            rows.append(usage_row(parse_ts(e.get("timestamp")), model, came["usage"]))
    return {"resp": rows}


# ---------------------------------------------------------------- cache
def cached(path, fn, use_cache=True):
    st = os.stat(path)
    key = hashlib.sha1(os.path.realpath(path).encode()).hexdigest()
    cfile = os.path.join(CACHE_DIR, key[:2], key + ".json")
    stamp = [PARSER_VERSION, fn.__name__, st.st_size, st.st_mtime]
    if use_cache:
        try:
            with open(cfile, encoding="utf-8") as f:
                c = json.load(f)
            if c.get("stamp") == stamp:
                return c["data"]
        except (OSError, ValueError):
            pass
    data = fn(path)
    data = json.loads(json.dumps(data))   # Counters -> dicts, same shape as when read from the cache
    if use_cache:
        try:
            os.makedirs(os.path.dirname(cfile), exist_ok=True)
            tmp = cfile + f".{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"stamp": stamp, "path": os.path.realpath(path), "data": data}, f)
            os.replace(tmp, cfile)
        except OSError:
            pass
    return data


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------- discovery
def _main_logs_in(d):
    """Session logs in a folder: d/*.jsonl and d/*/*.jsonl (~/.claude/projects layout); never subagent logs."""
    found = glob.glob(os.path.join(d, "*.jsonl")) + glob.glob(os.path.join(d, "*", "*.jsonl"))
    return [p for p in found if not os.path.basename(p).startswith("agent-")]


def find_logs(paths):
    """Expand files, folders and glob patterns; empty -> the default sources (projects; exports added later)."""
    out = []
    for p in paths:
        p = os.path.expanduser(p)
        for m in sorted(glob.glob(p)) or [p]:
            if os.path.isdir(m):
                out += _main_logs_in(m)
            elif m.endswith(".jsonl") and os.path.isfile(m):
                out.append(m)
    return sorted(set(os.path.abspath(p) for p in out))


def sidecar_files(main_path, sid):
    """{relative path: absolute path} of a session's sidecar files; per file the newer/larger copy wins."""
    dirs = [os.path.splitext(main_path)[0]] + glob.glob(os.path.join(PROJECTS, "*", sid))
    files = {}
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for pat in ("subagents/**/agent-*.jsonl", "subagents/model-calls/calls.jsonl.record", "workflows/wf_*.json"):
            for f in glob.glob(os.path.join(d, pat), recursive=True):
                rel = os.path.relpath(f, d)
                old = files.get(rel)
                if old is None or (os.path.getsize(f), os.path.getmtime(f)) > (os.path.getsize(old), os.path.getmtime(old)):
                    files[rel] = f
    return files


def load_sessions(paths, use_cache=True, include_exports=True, progress=None):
    """Parse every session (deduplicated by sessionId) with its subagents and compaction calls."""
    logs = find_logs(paths or [PROJECTS])
    parsed = []
    for i, p in enumerate(logs):
        if progress:
            progress(i, len(logs), p)
        try:
            parsed.append((p, cached(p, parse_log, use_cache)))
        except OSError:
            continue
    if not paths and include_exports:
        # default sources: also <project>/.ai/sessions/*.jsonl, which keeps sessions Claude Code has cleaned up
        seen = {os.path.realpath(p) for p, _ in parsed}
        for cwd in sorted({d["cwd"] for _, d in parsed if d["cwd"]}):
            for p in sorted(glob.glob(os.path.join(cwd, ".ai", "sessions", "*.jsonl"))):
                if os.path.realpath(p) not in seen:
                    seen.add(os.path.realpath(p))
                    try:
                        parsed.append((p, cached(p, parse_log, use_cache)))
                    except OSError:
                        continue

    best = {}
    for p, d in parsed:
        if not d["sid"] or not d["first"]:
            continue
        rank = (d["last"] or 0, os.path.getsize(p))
        if d["sid"] not in best or rank > best[d["sid"]][0]:
            best[d["sid"]] = (rank, p, d)

    sessions = []
    for sid, (_, p, d) in best.items():
        s = dict(d, path=p, subagents=[], compaction=[], runs={})
        for rel, f in sorted(sidecar_files(p, sid).items()):
            try:
                if rel.startswith("workflows/"):
                    r = read_json(f)
                    s["runs"][os.path.basename(f)[:-5]] = {k: r.get(k) for k in ("workflowName", "status", "agentCount", "durationMs")}
                elif rel.endswith("calls.jsonl.record"):
                    s["compaction"] += cached(f, parse_compactions, use_cache)["resp"]
                else:
                    a = cached(f, parse_log, use_cache)
                    meta = read_json(f[:-6] + ".meta.json")
                    parent = os.path.basename(os.path.dirname(f))
                    a["run"] = parent if parent.startswith("wf_") else ""
                    a["type"] = meta.get("agentType") or ("workflow-subagent" if a["run"] else "subagent")
                    a["description"] = meta.get("description", "")
                    s["subagents"].append(a)
            except OSError:
                continue
        sessions.append(s)
    sessions.sort(key=lambda s: s["first"])
    return sessions
