#!/usr/bin/python3
"""Export Claude Code session logs as raw JSONL plus a readable Markdown file.

Hook mode (Stop / StopFailure / Interrupt / SessionStart / SessionEnd, hook JSON on stdin): writes
<project>/.ai/sessions/<date>_<session>.jsonl (raw transcript, complete), <date>_<session>/ (raw subagent
and workflow logs: subagents/, workflows/) and .md (readable).
Files are overwritten on every call, so they always hold the latest state of the session.
Skipped when the project folder is $HOME or /.

Manual mode:  export-session.py [options] <log.jsonl> [out.md]   (default: next to the .jsonl)

Options (also usable in hook mode, e.g. in the hook command in settings.json):
  --full       work log with each tool call's input and output (default: one line per tool call)
  --commands   also list the executed shell commands below the file table (default: off)
  --usd-per-eur RATE   exchange rate for the cost estimate (default: USD_PER_EUR below)
  --mask       replace private path prefixes in the Markdown with <masked> (for publishing): $HOME and
               the project's parent folder, e.g. /home/me/work/proj/x.py -> <masked>/proj/x.py
  --mask-path PATH     also mask this prefix (repeatable; implies --mask), e.g. ~/work
  --mask-as TEXT       replacement text (default: <masked>)

Costs are estimates at Anthropic's list API prices (USD, converted to EUR) for the raw tokens in the
log: what the same requests would cost on the API, not what a subscription is billed.

Markdown layout per turn: the prompt, the final answer, then collapsible sections with the
work log and the files touched (R = read, W = written/edited/deleted, X = executed).
Subagents (Agent tool, workflow agents) get their own section after the turns, since they often outlast
the turn that started them. Token and tool statistics close the document.

File access comes from two sources: Claude's file tools (Read, Write, Edit, ...) are exact (✓);
access inside shell commands (cat, sed -i, >, cp, python script.py, ...) is inferred
heuristically from the command text (≈) and can miss or over-count.
"""
import argparse, glob, html, json, os, re, shlex, shutil, sys, time
from collections import Counter, OrderedDict
from datetime import datetime

OUT_LIMIT = 1500       # chars of tool output shown per call
IN_LIMIT = 1500        # chars of tool input shown per call
READ_TOOLS = {"Read": "file_path", "NotebookRead": "notebook_path", "Grep": "path", "Glob": "path"}
WRITE_TOOLS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
EXEC_TOOLS = {"Bash", "PowerShell"}
OPTS = {"full": False, "commands": False}
MASK = {"on": False, "paths": [], "as": "<masked>"}   # --mask, --mask-path, --mask-as

# ---- pricing (USD per million tokens): input, output, cache read. Longest matching prefix wins.
# Cache writes: 1.25x input (5-minute TTL), 2x input (1-hour TTL). Fast mode: 2x everything.
# Source: Anthropic list prices as of 2026-11; check https://claude.com/pricing when they change.
USD_PER_EUR = 1.0855   # ECB reference rate 2026-12-10
PRICES = {
    "claude-fable-5-2": (8.00, 40.00, 0.20), "claude-mythos-5-2": (8.00, 40.00, 0.20),
    "claude-fable-5-1": (10.00, 50.00, 0.25), "claude-mythos-5-1": (10.00, 50.00, 0.25),
    "claude-fable-5": (10.00, 50.00, 1.00), "claude-mythos-5": (10.00, 50.00, 1.00),
    "claude-opus-5-5": (4.00, 20.00, 0.20), "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-opus-4-8": (5.00, 25.00, 0.50), "claude-opus-4-7": (5.00, 25.00, 0.50), "claude-opus-4-6": (5.00, 25.00, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10), "claude-sonnet-5": (2.00, 10.00, 0.20), "claude-sonnet-4-6": (3.00, 15.00, 0.30),
    "claude-haiku-5-5": (0.10, 0.50, 0.01), "claude-haiku-4-5": (1.00, 5.00, 0.10),
}
LONG_PROMPT = {"claude-haiku-5-5": (100_000, (0.50, 2.50, 0.05))}   # higher rate above this prompt size


def price_for(model, prompt_tokens):
    key = max((k for k in PRICES if model.startswith(k)), key=len, default=None)
    if key is None:
        return None
    if key in LONG_PROMPT and prompt_tokens > LONG_PROMPT[key][0]:
        return LONG_PROMPT[key][1]
    return PRICES[key]


def response_cost(model, u):
    """USD cost parts of one API response, or None if the model has no known price."""
    cw = u.get("cache_creation_input_tokens", 0)
    det = u.get("cache_creation") or {}
    cw1h = det.get("ephemeral_1h_input_tokens", 0)
    cw5 = det.get("ephemeral_5m_input_tokens", cw - cw1h if det else cw)
    inp, cr, out = u.get("input_tokens", 0), u.get("cache_read_input_tokens", 0), u.get("output_tokens", 0)
    p = price_for(model, inp + cw + cr)
    if p is None:
        return None
    f = (2.0 if u.get("speed") == "fast" else 1.0) / 1e6
    think = (u.get("output_tokens_details") or {}).get("thinking_tokens", 0)
    return {"input": inp * p[0] * f, "cache_write": (cw5 * 1.25 + cw1h * 2.0) * p[0] * f,
            "cache_read": cr * p[2] * f, "output": out * p[1] * f, "thinking": think * p[1] * f}


def fmt_eur(usd):
    eur = usd / USD_PER_EUR
    return (f"{eur:.2f}" if eur >= 10 else f"{eur:.4f}").replace(".", ",") + "€"


def fmt_rate(usd, tokens):
    """Effective price per million tokens in EUR, or "" when there are no priced tokens."""
    if not tokens:
        return ""
    eur = usd / tokens * 1e6 / USD_PER_EUR
    return (f"{eur:.2f}" if eur >= 0.1 else f"{eur:.4f}").replace(".", ",") + "€"

# shell command heuristics: command name -> how its arguments are used
SH_READ = {"cat", "head", "tail", "less", "more", "wc", "diff", "cmp", "sort", "uniq", "cut", "file", "stat",
           "md5sum", "sha1sum", "sha256sum", "xxd", "od", "strings", "nl", "tac", "column", "iconv", "ffprobe",
           "readlink", "realpath", "source", "."}
SH_PATTERN_FIRST = {"grep", "egrep", "fgrep", "rg", "sed", "awk", "jq", "yq"}   # first positional is a pattern/script
SH_WRITE = {"touch", "rm", "truncate", "shred", "unlink"}
SH_INTERP = {"python", "python3", "bash", "sh", "zsh", "node", "perl", "ruby", "Rscript", "deno", "bun"}
SH_PREFIX = {"sudo", "time", "nohup", "env", "exec", "nice", "timeout", "xargs", "command", "builtin"}
SH_SEP = {";", "&&", "||", "|", "&", "(", ")", "|&"}
SH_REDIR_W = {">", ">>", "&>", ">|", "&>>"}


# ---------------------------------------------------------------- helpers
def fence(text, lang=""):
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    f = "`" * max(3, longest + 1)
    return f"{f}{lang}\n{text}\n{f}"


def clip(text, limit):
    text = text.rstrip()
    return text if len(text) <= limit else text[:limit] + f"\n… [{len(text) - limit} more chars]"


def parse_ts(ts):
    try:
        return datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")
    except (TypeError, ValueError):
        return None


def fmt_dur(sec):
    sec = int(sec)
    return f"{sec // 3600}h {sec % 3600 // 60:02d}m" if sec >= 3600 else f"{sec // 60}m {sec % 60:02d}s"


def fmt_n(n):
    return f"{n:,}".replace(",", " ")


def result_text(content):
    if isinstance(content, str):
        return content
    out = []
    for c in content or []:
        if c.get("type") == "text":
            out.append(c.get("text", ""))
        elif c.get("type") == "image":
            out.append("[image]")
    return "\n".join(out)


def clean_prompt(text):
    text = re.sub(r"<ide_opened_file>The user opened the file (.*?) in the IDE\..*?</ide_opened_file>",
                  lambda m: f"_📄 Opened in IDE: `{m.group(1)}`_\n", text, flags=re.S)
    text = re.sub(r"<ide_selection>(.*?)</ide_selection>",
                  lambda m: "<details><summary>📄 IDE selection</summary>\n\n" + fence(m.group(1).strip()) + "\n\n</details>\n\n",
                  text, flags=re.S)
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S)
    text = re.sub(r"<task-notification>(.*?)</task-notification>", task_note, text, flags=re.S)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def task_note(m):
    body = m.group(1)
    get = lambda tag: (re.search(rf"<{tag}>(.*?)</{tag}>", body, re.S) or [None, ""])[1].strip()
    parts = [get("summary"), get("event"), get("status")]
    return "🔔 _Task notification:_ " + " · ".join(html.escape(p, quote=False) for p in parts if p)


def tool_label(name, inp, label=""):
    arg = (label or inp.get("description") or inp.get("file_path") or inp.get("notebook_path") or inp.get("pattern")
           or inp.get("skill") or inp.get("query") or inp.get("url") or inp.get("command") or inp.get("prompt") or "")
    arg = str(arg).strip().splitlines()[0][:150] if str(arg).strip() else ""
    return f"<code>{html.escape(name)}</code> {html.escape(arg)}".strip()


def tool_input_block(name, inp):
    if name in EXEC_TOOLS and "command" in inp:
        return fence(clip(inp["command"], IN_LIMIT), "bash")
    if name == "Edit":
        return fence(clip(f"--- old\n{inp.get('old_string', '')}\n+++ new\n{inp.get('new_string', '')}", IN_LIMIT), "diff")
    if name == "Write":
        return f"`{inp.get('file_path', '')}`\n\n" + fence(clip(inp.get("content", ""), IN_LIMIT))
    return fence(clip(json.dumps(inp, ensure_ascii=False, indent=1), IN_LIMIT), "json")


# ---------------------------------------------------------------- parsing
def is_prompt(e):
    if e.get("type") != "user" or e.get("isSidechain") or e.get("isMeta"):
        return False
    c = e.get("message", {}).get("content")
    if isinstance(c, list):
        if any(x.get("type") == "tool_result" for x in c):
            return False
        c = "\n".join(x.get("text", "") for x in c if x.get("type") == "text")
    c = (c or "").strip()
    return bool(c) and not c.startswith("<system-reminder>") and not c.startswith("<local-command")


def prompt_text(e):
    c = e["message"]["content"]
    if isinstance(c, list):
        c = "\n".join(x.get("text", "") for x in c if x.get("type") == "text")
    return clean_prompt(c)


def new_turn(e):
    prompt = prompt_text(e)
    # Who started the turn: the user, task notifications only (background jobs, monitors), or a compaction.
    kind = "user"
    if re.sub(r"^🔔 _Task notification:_.*$", "", prompt, flags=re.M).strip() == "" and prompt:
        kind = "notification"
    if e.get("isCompactSummary"):
        kind = "compact"
        prompt = ("_🗜 Context was compacted; Claude continues from a summary._\n\n"
                  "<details><summary>Compaction summary</summary>\n\n" + prompt + "\n\n</details>")
    # Plan mode is recorded on the prompt record; it applies to any kind of turn.
    plan = e.get("permissionMode") == "plan"
    return {"ts": e.get("timestamp", ""), "end": e.get("timestamp", ""), "prompt": prompt, "kind": kind, "plan": plan, "items": [],
            "tools": OrderedDict(), "usage": {}, "thinking": 0, "files": OrderedDict(), "errors": [], "failed": "", "failed_code": "",
            "launches": []}


ROOT = {"path": ""}   # project root for display; set in parse()


def note_file(turn, path, flag, cwd, inferred=False):
    """flag: R/W/X; inferred flags (from shell commands) are stored lowercase."""
    if not path:
        return
    path = os.path.normpath(os.path.join(cwd or "", os.path.expanduser(path)))
    if os.path.isdir(path):
        return
    root, home = ROOT["path"].rstrip("/"), os.path.expanduser("~")
    if root and path.startswith(root + "/"):
        path = path[len(root) + 1:]
    elif path.startswith(home + "/"):
        path = "~" + path[len(home):]
    turn["files"].setdefault(path, set()).add(flag.lower() if inferred else flag)


def _strip_heredocs(cmd):
    out, lines, i = [], cmd.split("\n"), 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        for delim in re.findall(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", line):
            i += 1
            while i < len(lines) and lines[i].strip() != delim:
                i += 1
        i += 1
    return "\n".join(out)


def _looks_like_path(tok):
    if not tok or tok.startswith("-") or "://" in tok or tok in (".", "..", "~", "/") or tok.startswith("/dev/"):
        return False
    if any(ch in tok for ch in "$`*?{}[]<>=|;&()'\"\\") or "\n" in tok:
        return False
    return ("/" in tok or re.search(r"\.[A-Za-z0-9]{1,8}$", tok)) and re.search(r"[A-Za-z]", tok)


def shell_files(cmd, cwd):
    """Heuristic: yield (path, flag) for files a shell command reads (R), writes (W) or executes (X)."""
    try:
        lex = shlex.shlex(_strip_heredocs(cmd).replace("\n", " ; "), posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        toks = list(lex)
    except ValueError:
        return []
    found, vars_, segs, seg = [], {}, [], []
    for t in toks + [";"]:
        if t in SH_SEP or t == "$" or t == "`":
            if seg:
                segs.append(seg)
            seg = []
        else:
            seg.append(t)
    here = cwd
    home = os.path.expanduser("~")

    def resolve(tok):
        tok = re.sub(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", lambda m: vars_.get(m.group(1), m.group(0)), tok)
        if tok.startswith("~/"):
            tok = home + tok[1:]
        if not _looks_like_path(tok):
            return None
        return os.path.normpath(tok if tok.startswith("/") else os.path.join(here or "", tok))

    def add(tok, flag):
        r = resolve(tok)
        if r:
            found.append((r, flag))

    for seg in segs:
        # redirections
        rest = []
        k = 0
        while k < len(seg):
            if seg[k] in SH_REDIR_W and k + 1 < len(seg):
                add(seg[k + 1], "W"); k += 2; continue
            if seg[k] == "<" and k + 1 < len(seg):
                add(seg[k + 1], "R"); k += 2; continue
            if seg[k] in (">&", "<<", "<<<", "<<-") and k + 1 < len(seg):
                k += 2; continue
            if re.fullmatch(r"\d+", seg[k]) and k + 1 < len(seg) and seg[k + 1] in SH_REDIR_W | {">&"}:
                k += 1; continue
            rest.append(seg[k]); k += 1
        # variable assignments and command prefixes
        while rest and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", rest[0], re.S):
            name, val = rest.pop(0).split("=", 1)
            vars_[name] = val
        while rest and (rest[0] in SH_PREFIX or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", rest[0], re.S)):
            rest.pop(0)
            while rest and rest[0].startswith("-"):
                rest.pop(0)
        if not rest:
            continue
        name, args = os.path.basename(rest[0]), rest[1:]
        pos = [a for a in args if not a.startswith("-")]
        if name == "cd":
            d = os.path.expanduser(pos[0]) if pos else home
            if "$" not in d and d != "-":
                here = os.path.normpath(d if d.startswith("/") else os.path.join(here or "", d))
        elif name in SH_READ:
            for a in pos:
                add(a, "R")
        elif name in SH_PATTERN_FIRST:
            inplace = name == "sed" and any(a.startswith("-i") or a == "--in-place" for a in args)
            has_e = any(a in ("-e", "-f", "--expression") for a in args)
            for a in (pos if has_e else pos[1:]):
                add(a, "W" if inplace else "R")
        elif name == "tee":
            for a in pos:
                add(a, "W")
        elif name in SH_WRITE:
            for a in pos:
                add(a, "W")
        elif name in ("cp", "rsync", "install", "ln"):
            for a in pos[:-1]:
                add(a, "R")
            if pos:
                add(pos[-1], "W")
        elif name == "mv":
            for a in pos:
                add(a, "W")
        elif name in SH_INTERP or re.fullmatch(r"python3?(\.\d+)?", name):
            if not any(a in ("-c", "-m", "-e") for a in args) and pos and pos[0] != "-":
                add(pos[0], "X")
                for a in pos[1:]:
                    add(a, "R")
        elif "/" in rest[0] and not rest[0].startswith(("/usr/", "/bin/", "/sbin/")):
            add(rest[0], "X")
    return found


def fatal_reason(e):
    """(code, message) of an API error that ended a turn or subagent, e.g. ("usage_limit_reached", "You've hit …")."""
    text = result_text((e.get("message") or {}).get("content")).strip()
    return str(e.get("apiError") or e.get("error") or "error"), text


def retry_reason(e):
    """Short reason of a retried API error (system/api_error record), e.g. "Connection error (ECONNREFUSED)"."""
    er = e.get("error")
    if not isinstance(er, dict):
        return str(er or "error")[:80]
    code = (er.get("connection") or {}).get("code") or (f"HTTP {er['status']}" if er.get("status") else "")
    return (er.get("message") or "error").rstrip(".") + (f" ({code})" if code else "")


def note_launch(turn, call, tur):
    """Remember which workflow run or subagent a Workflow/Agent/Task call started."""
    if call["name"] not in ("Workflow", "Agent", "Task"):
        return
    tur = tur if isinstance(tur, dict) else {}
    out = call["output"] or ""
    run = tur.get("runId") or (re.search(r"subagents/workflows/(wf_[\w-]+)", out) or [None, None])[1]
    agent = tur.get("agentId") or (re.search(r"agentId\W+([a-z0-9]{8,})", out) or [None, None])[1]
    if run:
        turn["launches"].append(("wf", run))
        call["label"] = tur.get("workflowName") or ""
        turn.setdefault("run_names", {})[run] = call["label"]
    elif agent:
        turn["launches"].append(("agent", agent))


def parse(src):
    head, turns, cur, cwd = None, [], None, ""
    for line in open(src, encoding="utf-8"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if head is None and e.get("sessionId") and e.get("type") in ("user", "assistant"):
            head = e
        cwd = e.get("cwd") or cwd
        if not ROOT["path"] and cwd:
            ROOT["path"] = cwd
        if is_prompt(e):
            cur = new_turn(e)
            turns.append(cur)
            continue
        if cur is None:
            continue
        t = e.get("type")
        # Turn end: last record of the turn's own work. Skipped: queue-operation records (written when the
        # next prompt is sent) and stop_hook_summary (written after the Stop hook, i.e. after this export ran).
        if e.get("timestamp") and t in ("user", "assistant", "system", "attachment") and e.get("subtype") != "stop_hook_summary":
            cur["end"] = e["timestamp"]
        if t == "assistant" and e.get("isApiErrorMessage") and not e.get("isSidechain"):
            code, text = fatal_reason(e)
            cur["failed"], cur["failed_code"] = f"{code}: {text}".strip(), code
            continue
        if t == "assistant":
            msg = e.get("message", {})
            u = msg.get("usage")
            if u and msg.get("id") and msg.get("model") != "<synthetic>":
                cur["usage"][(e.get("isSidechain", False), msg["id"])] = (msg.get("model", "?"), u)
            if e.get("isSidechain"):
                continue
            for c in msg.get("content") or []:
                ct = c.get("type")
                if ct == "text" and c.get("text", "").strip():
                    cur["items"].append(("text", c["text"].strip()))
                elif ct in ("thinking", "redacted_thinking"):
                    cur["thinking"] += 1
                    if c.get("thinking", "").strip():
                        cur["items"].append(("thinking", c["thinking"].strip()))
                elif ct == "tool_use":
                    name, inp = c.get("name", "?"), c.get("input") or {}
                    call = {"name": name, "input": inp, "output": None, "error": False, "label": ""}
                    cur["tools"][c.get("id")] = call
                    cur["items"].append(("tool", call))
                    if name in READ_TOOLS:
                        note_file(cur, inp.get(READ_TOOLS[name]), "R", cwd)
                    elif name in WRITE_TOOLS:
                        note_file(cur, inp.get(WRITE_TOOLS[name]), "W", cwd)
                    elif name in EXEC_TOOLS and inp.get("command"):
                        for path, flag in shell_files(inp["command"], cwd):
                            note_file(cur, path, flag, cwd, inferred=True)
        elif t == "user" and not e.get("isSidechain"):
            c = e.get("message", {}).get("content")
            for x in c if isinstance(c, list) else []:
                if x.get("type") == "tool_result" and x.get("tool_use_id") in cur["tools"]:
                    call = cur["tools"][x["tool_use_id"]]
                    call["output"] = result_text(x.get("content"))
                    call["error"] = bool(x.get("is_error"))
                    note_launch(cur, call, e.get("toolUseResult"))
        elif t == "system" and e.get("subtype") == "api_error":
            cur["errors"].append(retry_reason(e))
    return head, turns, cwd


# ---------------------------------------------------------------- subagents
# Subagents (Agent/Task tool, workflow agents) have their own transcripts next to the main log:
#   <session>/subagents/[workflows/<runId>/]agent-<id>.jsonl  (+ agent-<id>.meta.json)
#   <session>/workflows/<runId>.json                         (run status, duration, per-agent state)
SIDECAR_DIRS = ("subagents", "workflows")


def find_sidecar(src, sid):
    """Directory holding subagents/ and workflows/ for a session: next to the .jsonl, else in ~/.claude/projects."""
    cands = [os.path.splitext(src)[0]] + glob.glob(os.path.expanduser(f"~/.claude/projects/*/{sid}"))
    return next((c for c in cands if any(os.path.isdir(os.path.join(c, d)) for d in SIDECAR_DIRS)), None)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def parse_agent(path):
    a = {"id": os.path.basename(path)[6:-6], "usage": {}, "tools": Counter(), "tool_errors": 0, "files": OrderedDict(),
         "start": "", "end": "", "failed": "", "failed_msg": "", "retries": [], "finished": False, "meta": read_json(path[:-6] + ".meta.json")}
    cwd = ""
    for line in open(path, encoding="utf-8"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("timestamp") and e.get("type") in ("user", "assistant"):
            a["start"] = a["start"] or e["timestamp"]
            a["end"] = e["timestamp"]
        msg = e.get("message") or {}
        cwd = e.get("cwd") or cwd
        if e.get("type") == "assistant":
            if e.get("isApiErrorMessage") or e.get("apiError"):
                a["failed"], a["failed_msg"] = fatal_reason(e)
                continue
            a["failed"] = a["failed_msg"] = ""   # a later successful response means the agent recovered
            a["finished"] = msg.get("stop_reason") == "end_turn"
            if msg.get("usage") and msg.get("id") and msg.get("model") != "<synthetic>":
                a["usage"][(True, msg["id"])] = (msg.get("model", "?"), msg["usage"])
            for c in msg.get("content") or []:
                if c.get("type") == "tool_use":
                    name, inp = c.get("name", "?"), c.get("input") or {}
                    a["tools"][name] += 1
                    if name in READ_TOOLS:
                        note_file(a, inp.get(READ_TOOLS[name]), "R", cwd)
                    elif name in WRITE_TOOLS:
                        note_file(a, inp.get(WRITE_TOOLS[name]), "W", cwd)
                    elif name in EXEC_TOOLS and inp.get("command"):
                        for fpath, flag in shell_files(inp["command"], cwd):
                            note_file(a, fpath, flag, cwd, inferred=True)
        elif e.get("type") == "system" and e.get("subtype") == "api_error":
            a["retries"].append(retry_reason(e))
        elif e.get("type") == "user" and isinstance(msg.get("content"), list):
            a["tool_errors"] += sum(1 for x in msg["content"] if x.get("type") == "tool_result" and x.get("is_error"))
    return a


def parse_subagents(sidecar, turns):
    """Subagent records, each linked to the turn that launched it (turn["subagents"])."""
    for t in turns:
        t["subagents"] = []
    if not sidecar:
        return []
    launched = {key: i for i, t in enumerate(turns) for key in t["launches"]}
    runs = {os.path.basename(f)[:-5]: read_json(f) for f in glob.glob(os.path.join(sidecar, "workflows", "wf_*.json"))}
    first, last = turns[0]["ts"], max(t["end"] for t in turns)
    agents = []
    for path in sorted(glob.glob(os.path.join(sidecar, "subagents", "**", "agent-*.jsonl"), recursive=True)):
        a = parse_agent(path)
        parent = os.path.basename(os.path.dirname(path))
        a["run"] = parent if parent.startswith("wf_") else None
        run = runs.get(a["run"]) or {}
        prog = next((p for p in run.get("workflowProgress") or [] if p.get("agentId") == a["id"]), {})
        a["label"] = prog.get("label") or a["meta"].get("description") or a["id"]
        a["phase"] = prog.get("phaseTitle") or a["meta"].get("workflowPhase") or ""
        a["type"] = a["meta"].get("agentType", "")
        busy = prog.get("state") in ("progress", "queued") or (not prog and not a["finished"])
        a["state"] = ("error" if a["failed"] or prog.get("error") else
                      "done" if not busy else
                      "stopped" if run.get("status") in ("killed", "failed", "cancelled") else "running")
        if a["failed"] == "" and prog.get("error"):
            a["failed"], a["failed_msg"] = "workflow error", prog["error"]
        key = ("wf", a["run"]) if a["run"] else ("agent", a["id"])
        turn = launched.get(key)
        if turn is None:
            # not linked from the transcript: keep it only if it ran during this log, attribute it by time
            if not a["start"] or not first <= a["start"] <= last:
                continue
            turn = max(i for i, t in enumerate(turns) if t["ts"] <= a["start"])
        a["turn"] = turn
        turns[turn]["subagents"].append(a)
        agents.append(a)
    names = {r: n for t in turns for r, n in t.get("run_names", {}).items()}
    for a in agents:
        a["run_info"] = dict(runs.get(a["run"]) or {})
        a["run_info"].setdefault("workflowName", names.get(a["run"]) or "")
    agents.sort(key=lambda a: (a["turn"], a["run"] or "~", a["start"]))
    return agents


# ---------------------------------------------------------------- rendering
def split_answer(items):
    """Final answer = text after the last tool call; everything before goes into the work log."""
    last_tool = max((i for i, it in enumerate(items) if it[0] == "tool"), default=-1)
    answer = [it[1] for it in items[last_tool + 1:] if it[0] == "text"]
    log = items[:last_tool + 1] + [it for it in items[last_tool + 1:] if it[0] == "thinking"]
    return answer, log


def usage_sum(usages):
    """Token counts plus USD cost per category ("$input", ...; "$total"); "unpriced" counts unknown models."""
    s = Counter()
    for model, u in usages:
        s["input"] += u.get("input_tokens", 0)
        s["cache_write"] += u.get("cache_creation_input_tokens", 0)
        s["cache_read"] += u.get("cache_read_input_tokens", 0)
        s["output"] += u.get("output_tokens", 0)
        s["thinking"] += (u.get("output_tokens_details") or {}).get("thinking_tokens", 0)
        s["calls"] += 1
        c = response_cost(model, u)
        if c is None:
            s["unpriced"] += 1
            continue
        for k, v in c.items():
            s["$" + k] += v
        s["#input"] += u.get("input_tokens", 0)          # priced token counts, for the effective rate per 1M tokens
        s["#cache_write"] += u.get("cache_creation_input_tokens", 0)
        s["#cache_read"] += u.get("cache_read_input_tokens", 0)
        s["#output"] += u.get("output_tokens", 0)
        s["#thinking"] += (u.get("output_tokens_details") or {}).get("thinking_tokens", 0)
        s["$total"] += c["input"] + c["cache_write"] + c["cache_read"] + c["output"]
    return s


FILE_GROUPS = ("Project", "Other", "Claude (~/.claude)", "Temporary (/tmp)")


def file_group(path):
    """Index into FILE_GROUPS; project files are stored relative to the project root (see note_file)."""
    if path.startswith("~/.claude/") or path.startswith(os.path.expanduser("~/.claude/")):
        return 2
    if path.startswith("/tmp/"):
        return 3
    return 1 if path.startswith(("/", "~")) else 0


def render_files(files, by_agents=()):
    """by_agents: paths also touched by subagents, marked 🤖 (their flags are merged into the row).
    Rows are grouped by FILE_GROUPS, with a header row per group if there is more than one."""
    mark = lambda fl, f: "✓" if f in fl else ("≈" if f.lower() in fl else "")
    rows = ["| File | R | W | X |", "|---|:-:|:-:|:-:|"]
    ordered = sorted(files.items(), key=lambda kv: (file_group(kv[0]), kv[0]))
    groups = Counter(file_group(p) for p in files)
    for i, (path, flags) in enumerate(ordered):
        g = file_group(path)
        if len(groups) > 1 and (i == 0 or file_group(ordered[i - 1][0]) != g):
            rows.append(f"| **{FILE_GROUPS[g]}** ({groups[g]}) | | | |")
        rows.append(f"| `{path}`{' 🤖' if path in by_agents else ''} | " + " | ".join(mark(flags, f) for f in "RWX") + " |")
    legend = ["✓ via Claude's file tools · ≈ inferred from a shell command"] * any(f.islower() for fl in files.values() for f in fl)
    legend += ["🤖 also touched by a subagent"] * any(p in by_agents for p in files)
    if legend:
        rows += ["", "<sub>" + " · ".join(legend) + "</sub>"]
    return "\n".join(rows)


def group_anchor(a):
    return f"run-{a['run']}" if a["run"] else f"agents-turn-{a['turn'] + 1}"


def subagent_note(agents):
    if not agents:
        return ""
    s = usage_sum(v for a in agents for v in a["usage"].values())
    runs = len({a["run"] for a in agents if a["run"]})
    failed = sum(a["state"] == "error" for a in agents)
    return (f"🤖 {len(agents)} subagent{'s' if len(agents) != 1 else ''}" + (f" in {runs} workflow run{'s' if runs != 1 else ''}" if runs else "")
            + f" (≈ {fmt_eur(s['$total'])}" + (f", {failed} ended by API error" if failed else "")
            + f", see [Subagents](#{group_anchor(agents[0])}))")


TURN_ICON = {"user": "🧑", "notification": "🔔", "compact": "🗜"}
PLAN_ICON = "📋"


def render_turn(n, turn):
    answer, log = split_answer(turn["items"])
    calls = [it[1] for it in turn["items"] if it[0] == "tool"]
    s = usage_sum(turn["usage"].values())
    start, end = parse_ts(turn["ts"]), parse_ts(turn["end"])
    ts = turn["ts"][:16].replace("T", " ")
    md = [f'<a id="turn-{n}"></a>', "", f"## {TURN_ICON[turn['kind']]} Turn {n} · {ts} UTC" + (f" · {PLAN_ICON} plan mode" if turn.get("plan") else ""), "", turn["prompt"], ""]

    meta = [f"⏱ {fmt_dur((end - start).total_seconds())}" if start and end else "",
            f"🔧 {len(calls)} tool calls" if calls else "", f"💭 {turn['thinking']} thinking" if turn["thinking"] else "",
            f"🪙 {fmt_n(s['output'])} output tokens (≈ {fmt_eur(s['$output'])})" if s["calls"] else "",
            f"💶 ≈ {fmt_eur(s['$total'])} total" if s["calls"] else "",
            subagent_note(turn.get("subagents")),
            f"[⚠️ {len(turn['errors'])} API retries](#api-errors)" if turn["errors"] else "",
            "[⛔ ended by API error](#api-errors)" if turn["failed"] else ""]
    if turn["failed"]:
        answer = answer + [f"> ⛔ **The turn ended with an API error** ({html.escape(turn['failed'], quote=False)})"]
    md += ["### 🤖 Answer", "", "\n\n".join(answer) if answer else "_(no final text answer)_", "",
           "<sub>" + " · ".join(m for m in meta if m) + "</sub>", ""]

    if log and not OPTS["full"]:
        md += [f"<details><summary>🔧 Work log ({len(calls)} tool calls)</summary>", ""]
        for kind, val in log:
            if kind == "text":
                md += [val, ""]
            elif kind == "tool":
                md += [f"> 🔧 {tool_label(val['name'], val['input'], val.get('label'))}" + (" ❌" if val["error"] else ""), ""]
        md += ["</details>", ""]
    elif log:
        md += [f"<details><summary>🔧 Work log ({len(calls)} tool calls, {turn['thinking']} thinking blocks)</summary>", ""]
        for kind, val in log:
            if kind == "text":
                md += [val, ""]
            elif kind == "thinking":
                md += ["> 💭 " + val.replace("\n", "\n> "), ""]
            else:
                status = " ❌" if val["error"] else ""
                md += [f"<details><summary>{tool_label(val['name'], val['input'], val.get('label'))}{status}</summary>", "",
                       tool_input_block(val["name"], val["input"]), ""]
                if val["output"] is not None and val["output"].strip():
                    md += ["Output:", "", fence(clip(val["output"], OUT_LIMIT)), ""]
                md += ["</details>", ""]
        md += ["</details>", ""]

    execs = [c for c in calls if c["name"] in EXEC_TOOLS] if OPTS["commands"] else []
    if turn["files"] or execs:
        title = f"📁 Files ({len(turn['files'])})" + (f" and commands ({len(execs)})" if execs else "")
        md += [f"<details><summary>{title}</summary>", ""]
        if turn["files"]:
            md += [render_files(turn["files"]), ""]
        if execs:
            md += ["Executed (X):", ""]
            for c in execs:
                d = c["input"].get("description", "")
                cmd = c["input"].get("command", "").strip().splitlines()
                first = cmd[0][:160] + (" …" if len(cmd) > 1 or len(cmd[0]) > 160 else "") if cmd else ""
                md += [f"- {d + ': ' if d else ''}`{first.replace('`', chr(39))}`" + (" ❌" if c["error"] else "")]
            md += [""]
        md += ["</details>", ""]
    md += ["---", ""]
    return md


AGENT_STATE = {"done": "✓", "error": "⛔", "stopped": "⏹ stopped", "running": "▶ running"}


def render_subagents(agents):
    tot = usage_sum(v for a in agents for v in a["usage"].values())
    runs = OrderedDict()
    for a in agents:
        runs.setdefault((a["turn"], a["run"]), []).append(a)
    n_runs = sum(1 for _, r in runs if r)
    md = ['<a id="subagents"></a>', "", "## 🤖 Subagents", "",
          f"{len(agents)} subagent{'s' if len(agents) != 1 else ''}" + (f" in {n_runs} workflow run{'s' if n_runs != 1 else ''}" if n_runs else "")
          + f": {fmt_n(tot['calls'])} API responses, {fmt_n(sum(sum(a['tools'].values()) for a in agents))} tool calls, "
          f"{fmt_n(tot['output'])} output tokens, ≈ {fmt_eur(tot['$total'])}. "
          "Subagents run in the background and can outlast the turn that started them; their usage is counted here and in "
          "the Subagents column below, not in the turns.", ""]
    for (turn, run), group in runs.items():
        info = group[0]["run_info"]
        start = min(a["start"] for a in group if a["start"]) if any(a["start"] for a in group) else ""
        if run:
            title = f"### Workflow `{info.get('workflowName') or run}` · [Turn {turn + 1}](#turn-{turn + 1})"
            dur = info.get("durationMs")
            info = dict(info, status=info.get("status") or "running")
            facts = [f"run `{run}`", f"started {start[:16].replace('T', ' ')} UTC" if start else "",
                     fmt_dur(dur / 1000) if dur else "", info.get("status", ""),
                     f"{info['agentCount']} agents" if info.get("agentCount") else ""]
            md += [f'<a id="{group_anchor(group[0])}"></a>', "", title, "", " · ".join(f for f in facts if f), ""]
            if info.get("summary"):
                md += [f"_{html.escape(info['summary'], quote=False)}_", ""]
        else:
            md += [f'<a id="{group_anchor(group[0])}"></a>', "", f"### Agents · [Turn {turn + 1}](#turn-{turn + 1})", ""]
        g = usage_sum(v for a in group for v in a["usage"].values())
        states = OrderedDict()
        for a in group:
            sym = AGENT_STATE[a["state"]].split()[0]
            states[sym] = states.get(sym, 0) + 1
        n_tools = sum(sum(a["tools"].values()) for a in group)
        md += [f"<details><summary>{len(group)} agent{'s' if len(group) != 1 else ''} · {fmt_n(g['calls'])} responses · "
               f"{fmt_n(n_tools)} tool calls · {fmt_n(g['output'])} output tokens · ≈ {fmt_eur(g['$total'])} · "
               + " ".join(f"{n} {sym}" for sym, n in states.items()) + "</summary>", ""]
        md += ["| Agent | Phase | Start | Duration | Responses | Tools | Output | Context | Cost (≈) | Status |",
               "|---|---|---|--:|--:|--:|--:|--:|--:|---|"]
        for a in group:
            s = usage_sum(a["usage"].values())
            st, en = parse_ts(a["start"]), parse_ts(a["end"])
            status = AGENT_STATE[a["state"]] + (f" {html.escape(a['failed'][:60], quote=False)}" if a["failed"] else "")
            tools = str(sum(a["tools"].values())) + (f" ({a['tool_errors']} ❌)" if a["tool_errors"] else "")
            md.append(f"| {html.escape(a['label'], quote=False).replace('|', '/')} | {a['phase'] or a['type']} | {a['start'][11:16]} | "
                      f"{fmt_dur((en - st).total_seconds()) if st and en else ''} | {s['calls']} | "
                      f"{tools} | {fmt_n(s['output'])} | "
                      f"{fmt_n(s['input'] + s['cache_write'] + s['cache_read'])} | {fmt_eur(s['$total'])} | {status} |")
        if len(group) > 1:
            md.append(f"| **Total** | | | | **{g['calls']}** | **{n_tools}** | "
                      f"**{fmt_n(g['output'])}** | **{fmt_n(g['input'] + g['cache_write'] + g['cache_read'])}** | **{fmt_eur(g['$total'])}** | |")
        md += ["", "</details>", ""]
    md += ["<sub>Context = input + cache write + cache read, summed over all responses.</sub>", "", "---", ""]
    return md


def render_errors(turns, agents):
    """Table of API errors by reason: how often they ended a turn or subagent or were retried, and where."""
    rows = OrderedDict()   # (kind, reason) -> {"turns", "agents", "retries", "where": OrderedDict(link -> count)}

    def add(kind, reason, msg, col, link):
        r = rows.setdefault((kind, reason), {"msg": msg, "turns": 0, "agents": 0, "retries": 0, "where": OrderedDict()})
        r[col] += 1
        r["where"][link] = r["where"].get(link, 0) + 1

    for i, t in enumerate(turns, 1):
        if t["failed"]:
            add("⛔", t["failed_code"], t["failed"].split(": ", 1)[-1], "turns", f"[Turn {i}](#turn-{i})")
        for reason in t["errors"]:
            add("⚠️", reason, "", "retries", f"[Turn {i}](#turn-{i})")
    for a in agents:
        where = (f"[run `{a['run']}`](#{group_anchor(a)})" if a["run"] else f"[{html.escape(a['label'], quote=False)}](#{group_anchor(a)})")
        if a["state"] == "error":
            add("⛔", a["failed"], a["failed_msg"], "agents", where)
        for reason in a["retries"]:
            add("⚠️", reason, "", "retries", where)
    if not rows:
        return []
    md = ['<a id="api-errors"></a>', "", "### API errors", "",
          "| Reason | Ended a turn | Ended a subagent | Retried | Where |", "|---|--:|--:|--:|---|"]
    for (kind, reason), r in rows.items():
        msg = html.escape(r["msg"].split(" · ")[0][:80], quote=False).replace("|", "\\|")
        where = ", ".join(link + (f" ({n}×)" if n > 1 else "") for link, n in r["where"].items())
        md.append(f"| {kind} `{reason}`" + (f" {msg}" if msg else "") + f" | {r['turns'] or ''} | {r['agents'] or ''} | {r['retries'] or ''} | {where} |")
    md += ["", "<sub>⛔ ended the turn or subagent · ⚠️ retried automatically; a turn can show both if the retries ran out.</sub>", ""]
    return md


def render_stats(turns, agents=()):
    allu = {}
    for t in turns:
        allu.update(t["usage"])
    for a in agents:
        allu.update(a["usage"])
    side_tools = Counter()
    for a in agents:
        side_tools.update(a["tools"])
    main = usage_sum(v for k, v in allu.items() if not k[0])
    side = usage_sum(v for k, v in allu.items() if k[0])
    models = Counter(m for m, _ in allu.values())
    tools, errors = Counter(), Counter()
    files = OrderedDict()
    for t in turns:
        for c in t["tools"].values():
            tools[c["name"]] += 1
            errors[c["name"]] += c["error"]
        for p, fl in t["files"].items():
            files.setdefault(p, set()).update(fl)
    side_files = OrderedDict()   # files touched by subagents; merged into `files` where the main agent touched them too
    for a in agents:
        for p, fl in a["files"].items():
            side_files.setdefault(p, set()).update(fl)
    for p, fl in side_files.items():
        if p in files:
            files[p] |= fl
    side_only = OrderedDict((p, fl) for p, fl in side_files.items() if p not in files)
    start, end = parse_ts(turns[0]["ts"]), parse_ts(turns[-1]["end"])

    md = ['<a id="statistics"></a>', "", "## 📊 Statistics", ""]
    n_note = sum(t["kind"] == "notification" for t in turns)
    md += [f"- Turns: {len(turns)}" + (f" ({n_note} started by task notifications)" if n_note else "") + (f", from {turns[0]['ts'][:16].replace('T', ' ')} to {turns[-1]['end'][:16].replace('T', ' ')} UTC ({fmt_dur((end - start).total_seconds())})" if start and end else ""),
           f"- Models: " + ", ".join(f"{m} ({c} API responses)" for m, c in models.most_common()),
           f"- Tool calls: {sum(tools.values())}" + (f" ({sum(errors.values())} failed)" if sum(errors.values()) else ""),
           f"- Thinking blocks: {sum(t['thinking'] for t in turns)}", ""]
    n_compact = sum(t["kind"] == "compact" for t in turns)
    if n_compact:
        md.insert(-2, f"- Context compactions: {n_compact}")
    n_plan = sum(bool(t.get("plan")) for t in turns)
    if n_plan:
        md.insert(-2, f"- Turns in plan mode: {n_plan}")
    # Only the non-zero API error counts; no line at all without errors.
    api = [f"{n} {what}" for n, what in [(sum(len(t["errors"]) for t in turns), "retried"),
                                         (sum(bool(t["failed"]) for t in turns), "ended a turn"),
                                         (sum(len(a["retries"]) for a in agents), "retried in subagents"),
                                         (sum(a["state"] == "error" for a in agents), "ended a subagent")] if n]
    if api:
        md.insert(-1, "- [API errors](#api-errors): " + ", ".join(api))
    if agents:
        n_runs = len({a["run"] for a in agents if a["run"]})
        md.insert(-1, f"- Subagents: {len(agents)}" + (f" in {n_runs} workflow run{'s' if n_runs != 1 else ''}" if n_runs else "")
                  + f", {sum(side_tools.values())} tool calls")

    md += render_errors(turns, agents)

    md += ["### Token usage", "", "| | Main agent | Subagents | Cost (≈) | Rate per 1M tokens (≈) |", "|---|--:|--:|--:|--:|"]
    for key, label in [("calls", "API responses"), ("input", "Input (uncached)"), ("cache_write", "Cache write"),
                       ("cache_read", "Cache read"), ("output", "Output"), ("thinking", "… of which thinking")]:
        cost = fmt_eur(main["$" + key] + side["$" + key]) if key != "calls" else ""
        rate = fmt_rate(main["$" + key] + side["$" + key], main["#" + key] + side["#" + key]) if key != "calls" else ""
        md.append(f"| {label} | {fmt_n(main[key])} | {fmt_n(side[key]) if side['calls'] else '–'} | {cost} | {rate} |")
    md.append(f"| **Total** | | | **{fmt_eur(main['$total'] + side['$total'])}** | |")
    md += ["", "_Input, cache write and cache read together are the context sent to the model on each call, summed over all calls. "
           f"Costs: list API prices for these raw tokens, converted at 1 € = {USD_PER_EUR} $; not what a subscription is billed. "
           "Rate: cost ÷ tokens of the row, so with several models, cache lifetimes (5 min: 1.25× input, 1 h: 2× input) "
           "or fast mode (2×) it is the weighted average._"]
    if main["unpriced"] + side["unpriced"]:
        n_up = main["unpriced"] + side["unpriced"]
        md.append(f"_{n_up} response{'s' if n_up != 1 else ''} from models without a known price {'are' if n_up != 1 else 'is'} not included in the cost._")
    md.append("")

    if len(models) > 1:
        md += ["### Per model", "", "| Model | Responses | Input | Cache write | Cache read | Output | Cost (≈) |",
               "|---|--:|--:|--:|--:|--:|--:|"]
        for m, _n in models.most_common():
            ms = usage_sum(v for v in allu.values() if v[0] == m)
            cost = fmt_eur(ms["$total"]) if not ms["unpriced"] else "?"
            md.append(f"| {m} | {ms['calls']} | {fmt_n(ms['input'])} | {fmt_n(ms['cache_write'])} | "
                      f"{fmt_n(ms['cache_read'])} | {fmt_n(ms['output'])} | {cost} |")
        md.append("")

    if tools and not side_tools:
        md += ["### Tool usage", "", "| Tool | Calls | Failed |", "|---|--:|--:|"]
        md += [f"| {name} | {c} | {errors[name] or ''} |" for name, c in tools.most_common()]
        md += [""]
    elif tools or side_tools:
        md += ["### Tool usage", "", "| Tool | Main agent | Failed | Subagents |", "|---|--:|--:|--:|"]
        md += [f"| {name} | {tools[name] or ''} | {errors[name] or ''} | {side_tools[name] or ''} |"
               for name, _ in (tools + side_tools).most_common()]
        md += [""]

    if len(turns) > 1:
        cols = "| # | Start (UTC) | Prompt | Tools | Thinking | Output tokens | Cost (≈) |"
        md += ["### Per turn", "", cols + (" Subagents started | Subagent cost (≈) |" if agents else ""),
               "|--:|---|---|--:|--:|--:|--:|" + ("--:|--:|" if agents else "")]
        for i, t in enumerate(turns, 1):
            p = re.sub(r"_📄 Opened in IDE: `.*?`_|<details>.*?</details>|<[^>]+>", "", t["prompt"], flags=re.S)
            p = re.sub(r"\s+", " ", p.replace("_Task notification:_", "Task notification:").replace("_🗜", "🗜").replace("summary._", "summary.")).strip()
            p = html.escape(p[:70] + ("…" if len(p) > 70 else ""), quote=False).replace("|", "\\|")
            ts_ = usage_sum(t["usage"].values())
            md.append(f"| [{i}](#turn-{i}){' ' + PLAN_ICON if t.get('plan') else ''}{' ⛔' if t['failed'] else ''} | {t['ts'][11:16]} | {p} | {len(t['tools'])} | {t['thinking']} | {fmt_n(ts_['output'])} | {fmt_eur(ts_['$total'])} |"
                      + (f" {len(t['subagents']) or ''} | {fmt_eur(usage_sum(v for a in t['subagents'] for v in a['usage'].values())['$total']) if t['subagents'] else ''} |" if agents else ""))
        md += [""]

    if files:
        title = "Files touched by the main agent" if side_files else "All files touched"
        md += [f"<details><summary>📁 {title} ({len(files)})</summary>", "", render_files(files, side_files), "", "</details>", ""]
    if side_only:
        md += [f"<details><summary>🤖 Files touched only by subagents ({len(side_only)})</summary>", "",
               render_files(side_only), "", "</details>", ""]
    return md


def path_masker(project):
    """Text -> text with private path prefixes replaced by MASK["as"]; identity if masking is off.

    Masked prefixes: $HOME, the project's parent folder and every --mask-path, longest first. Each is
    masked in three spellings: absolute (/home/me/work), from home (~/work; a bare ~ stays) and dashed
    as in Claude's folder names (/tmp/claude-1000/-home-me-work-proj)."""
    if not MASK["on"]:
        return lambda text: text
    home = os.path.normpath(os.path.expanduser("~"))
    prefixes = {home} | {os.path.normpath(os.path.abspath(os.path.expanduser(p))) for p in MASK["paths"]}
    if project and os.path.dirname(os.path.normpath(project)) != "/":
        prefixes.add(os.path.dirname(os.path.normpath(project)))
    rules = []
    for p in sorted(prefixes - {"/"}, key=len, reverse=True):
        end = r"(?![\w.-])"
        rules.append(re.compile(re.escape(p) + end))
        if p.startswith(home + "/"):
            rules.append(re.compile(r"(?<![\w.-])~" + re.escape(p[len(home):]) + end))
        rules.append(re.compile(r"(?<=-)" + re.escape(re.sub(r"[^A-Za-z0-9]", "-", p).lstrip("-")) + r"(?=-|$)"))
    def mask(text):
        for r in rules:
            text = r.sub(lambda _m: MASK["as"], text)
        return text
    return mask


def project_of(src):
    """<project>/.ai/sessions/x.jsonl -> <project>, if the session ran there (and wasn't just copied there)."""
    d = os.path.dirname(os.path.abspath(src))
    if os.path.basename(d) != "sessions" or os.path.basename(os.path.dirname(d)) != ".ai":
        return None
    root = os.path.dirname(os.path.dirname(d))
    for line in open(src, encoding="utf-8"):
        m = re.search(r'"cwd":"([^"]*)"', line)
        if m:
            return root if (m.group(1) + "/").startswith(root + "/") else None
    return None


def heading_slug(title):
    """The id GitHub (github-slugger) and GitLab (comrak) give a heading: lowercase, punctuation and emoji dropped, spaces to '-'."""
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)   # [text](url) -> text
    t = re.sub(r"<[^>]+>", "", t).strip().lower()
    return "".join(ch for ch in t if ch.isalnum() or ch in "-_ ").replace(" ", "-")


def resolve_anchors(text):
    """Turn the `<a id="x"></a>` markers placed before headings into links to the heading's own id.
    GitLab strips ids from raw HTML anchors, so `#x` links only work if they target the generated heading ids."""
    out, ids, seen, pending, fence_ = [], {}, {}, None, None
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if fence_:
            if m and m.group(1)[0] == fence_[0] and len(m.group(1)) >= len(fence_) and not line.strip(fence_[0] + " "):
                fence_ = None
        elif m:
            fence_ = m.group(1)
        elif (a := re.fullmatch(r'<a id="([^"]+)"></a>', line)):
            pending = a.group(1)
            i += 2 if i + 1 < len(lines) and not lines[i + 1].strip() else 1
            continue
        elif (h := re.match(r" {0,3}#{1,6}(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$", line)):
            base = slug = heading_slug(h.group(1) or "")
            while slug in seen:   # github-slugger's de-duplication: x, x-1, x-2, ...
                seen[base] += 1
                slug = f"{base}-{seen[base]}"
            seen[slug] = 0
            if pending:
                ids[pending], pending = slug, None
        out.append(line)
        i += 1
    return re.sub(r"\]\(#([^)\s]+)\)", lambda m: f"](#{ids.get(m.group(1), m.group(1))})", "\n".join(out))


def render(src, out, project=None, sidecar=None):
    project = project or project_of(src)
    ROOT["path"] = project or ""
    head, turns, cwd = parse(src)
    sid = (head or {}).get("sessionId", "unknown")
    project = project or cwd
    md = [f"# Claude Code session {sid}", "",
          f"Project: `{project}` · raw log: `{os.path.basename(src)}`", ""]
    agents = parse_subagents(sidecar or find_sidecar(src, sid), turns) if turns else []
    if turns:
        jump = [f"[{i}](#turn-{i})" + (f" {TURN_ICON[t['kind']]}" if t["kind"] != "user" else "") + (f" {PLAN_ICON}" if t.get("plan") else "") + (" ⛔" if t["failed"] else "") for i, t in enumerate(turns, 1)]
        sections = ["[🤖 Subagents](#subagents)"] * bool(agents) + ["[📊 Statistics](#statistics)"]
        if any(t["failed"] or t["errors"] for t in turns) or any(a["state"] == "error" or a["retries"] for a in agents):
            sections.append("[API errors](#api-errors)")
        md += ["Turns: " + " · ".join(jump) + "  ", "Jump to: " + " · ".join(sections), ""]
    for i, t in enumerate(turns, 1):
        md += render_turn(i, t)
    if agents:
        md += render_subagents(agents)
    if turns:
        md += render_stats(turns, agents)
    with open(out, "w", encoding="utf-8") as f:
        f.write(resolve_anchors(path_masker(project)("\n".join(md))))


# ---------------------------------------------------------------- entry points
def copy_sidecar(src_dir, dst_dir):
    """Mirror the session's subagent transcripts and workflow records; unchanged files are skipped."""
    for sub in SIDECAR_DIRS:
        for dp, _, names in os.walk(os.path.join(src_dir, sub)):
            for name in names:
                s = os.path.join(dp, name)
                d = os.path.join(dst_dir, os.path.relpath(s, src_dir))
                try:
                    ss = os.stat(s)
                    ds = os.stat(d) if os.path.exists(d) else None
                    if ds and ds.st_size == ss.st_size and ds.st_mtime >= ss.st_mtime:
                        continue
                    os.makedirs(os.path.dirname(d), exist_ok=True)
                    shutil.copy2(s, d)
                except OSError:
                    continue


def hook():
    data = json.load(sys.stdin)
    src = data.get("transcript_path") or ""
    sid = data.get("session_id") or "unknown"
    project = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or ""
    if not src or not os.path.isfile(src) or not os.path.isdir(project):
        return
    if data.get("hook_event_name") == "StopFailure":
        time.sleep(1)   # the transcript is written asynchronously; let the error record land
    if os.path.realpath(project) in (os.path.realpath(os.path.expanduser("~")), "/"):
        return
    out_dir = os.path.join(project, ".ai", "sessions")
    os.makedirs(out_dir, exist_ok=True)
    existing = glob.glob(os.path.join(out_dir, f"*_{sid[:8]}.jsonl"))
    base = existing[0][:-6] if existing else os.path.join(out_dir, f"{datetime.now():%Y-%m-%d_%H%M}_{sid[:8]}")
    shutil.copyfile(src, base + ".jsonl")
    copy_sidecar(os.path.splitext(src)[0], base)
    render(base + ".jsonl", base + ".md", project)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Export a Claude Code session log as Markdown (hook mode without arguments).")
    ap.add_argument("src", nargs="?", help="session .jsonl, or a folder (e.g. .ai/sessions) to re-export every .jsonl in it; omit to run as hook (JSON on stdin)")
    ap.add_argument("out", nargs="?", help="output .md (default: next to the .jsonl)")
    ap.add_argument("--full", action="store_true", help="work log with tool input/output and thinking")
    ap.add_argument("--commands", action="store_true", help="list executed shell commands below the file table")
    ap.add_argument("--usd-per-eur", type=float, default=USD_PER_EUR, help=f"exchange rate (default {USD_PER_EUR})")
    ap.add_argument("--mask", action="store_true", help="mask private path prefixes ($HOME, project parent) in the Markdown")
    ap.add_argument("--mask-path", action="append", default=[], metavar="PATH", help="another prefix to mask (repeatable; implies --mask)")
    ap.add_argument("--mask-as", default=MASK["as"], metavar="TEXT", help=f"replacement text (default {MASK['as']})")
    a = ap.parse_args()
    OPTS.update(full=a.full, commands=a.commands)
    MASK.update(on=a.mask or bool(a.mask_path), paths=a.mask_path, **{"as": a.mask_as})
    USD_PER_EUR = a.usd_per_eur
    if a.src and os.path.isdir(a.src):
        # re-export every session log in a folder such as <project>/.ai/sessions/
        if a.out:
            ap.error("out cannot be given when src is a folder")
        logs = sorted(glob.glob(os.path.join(a.src, "*.jsonl")))
        failed = 0
        for log in logs:
            try:
                render(log, os.path.splitext(log)[0] + ".md")
                print(f"ok      {os.path.basename(log)}")
            except Exception as e:   # keep going; one broken log shouldn't stop the rest
                failed += 1
                print(f"FAILED  {os.path.basename(log)}: {type(e).__name__}: {e}", file=sys.stderr)
        print(f"{len(logs) - failed} of {len(logs)} sessions re-exported")
        sys.exit(1 if failed else 0)
    elif a.src:
        render(a.src, a.out or os.path.splitext(a.src)[0] + ".md")
    else:
        hook()
