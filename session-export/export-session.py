#!/usr/bin/python3
"""Export Claude Code session logs as raw JSONL plus a readable Markdown file.

Hook mode (Stop / StopFailure / Interrupt / SessionStart / SessionEnd, hook JSON on stdin): writes
<project>/.ai/sessions/<date>_<session>.jsonl (raw transcript, complete) and .md (readable).
Files are overwritten on every call, so they always hold the latest state of the session.
Skipped when the project folder is $HOME or /.

Manual mode:  export-session.py [options] <log.jsonl> [out.md]   (default: next to the .jsonl)

Options (also usable in hook mode, e.g. in the hook command in settings.json):
  --full       work log with each tool call's input and output (default: one line per tool call)
  --commands   also list the executed shell commands below the file table (default: off)
  --usd-per-eur RATE   exchange rate for the cost estimate (default: USD_PER_EUR below)

Costs are estimates at Anthropic's list API prices (USD, converted to EUR) for the raw tokens in the
log: what the same requests would cost on the API, not what a subscription is billed.

Markdown layout per turn: the prompt, the final answer, then collapsible sections with the
work log and the files touched (R = read, W = written/edited/deleted, X = executed).
Token and tool statistics close the document.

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


def tool_label(name, inp):
    arg = (inp.get("description") or inp.get("file_path") or inp.get("notebook_path") or inp.get("pattern")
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
    if e.get("isCompactSummary"):
        prompt = ("_🗜 Context was compacted; Claude continues from a summary._\n\n"
                  "<details><summary>Compaction summary</summary>\n\n" + prompt + "\n\n</details>")
    return {"ts": e.get("timestamp", ""), "end": e.get("timestamp", ""), "prompt": prompt, "items": [],
            "tools": OrderedDict(), "usage": {}, "thinking": 0, "files": OrderedDict(), "errors": [], "failed": ""}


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
        if e.get("timestamp") and t in ("user", "assistant", "system", "attachment"):
            cur["end"] = e["timestamp"]
        if t == "assistant" and e.get("isApiErrorMessage") and not e.get("isSidechain"):
            text = result_text((e.get("message") or {}).get("content")).strip()
            cur["failed"] = f"{e.get('apiError') or e.get('error') or 'error'}: {text}".strip()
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
                    call = {"name": name, "input": inp, "output": None, "error": False}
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
        elif t == "system" and e.get("subtype") == "api_error":
            cur["errors"].append(e.get("timestamp", ""))
    return head, turns, cwd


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
        s["$total"] += c["input"] + c["cache_write"] + c["cache_read"] + c["output"]
    return s


def render_files(files):
    mark = lambda fl, f: "✓" if f in fl else ("≈" if f.lower() in fl else "")
    rows = ["| File | R | W | X |", "|---|:-:|:-:|:-:|"]
    for path, flags in sorted(files.items()):
        rows.append(f"| `{path}` | " + " | ".join(mark(flags, f) for f in "RWX") + " |")
    if any(f.islower() for fl in files.values() for f in fl):
        rows += ["", "<sub>✓ via Claude's file tools · ≈ inferred from a shell command</sub>"]
    return "\n".join(rows)


def render_turn(n, turn):
    answer, log = split_answer(turn["items"])
    calls = [it[1] for it in turn["items"] if it[0] == "tool"]
    s = usage_sum(turn["usage"].values())
    start, end = parse_ts(turn["ts"]), parse_ts(turn["end"])
    ts = turn["ts"][:16].replace("T", " ")
    md = [f"## 🧑 Turn {n} · {ts} UTC", "", turn["prompt"], ""]

    meta = [f"⏱ {fmt_dur((end - start).total_seconds())}" if start and end else "",
            f"🔧 {len(calls)} tool calls" if calls else "", f"💭 {turn['thinking']} thinking" if turn["thinking"] else "",
            f"🪙 {fmt_n(s['output'])} output tokens (≈ {fmt_eur(s['$output'])})" if s["calls"] else "",
            f"💶 ≈ {fmt_eur(s['$total'])} total" if s["calls"] else "",
            f"⚠️ {len(turn['errors'])} API retries" if turn["errors"] else "",
            "⛔ ended by API error" if turn["failed"] else ""]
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
                md += [f"> 🔧 {tool_label(val['name'], val['input'])}" + (" ❌" if val["error"] else ""), ""]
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
                md += [f"<details><summary>{tool_label(val['name'], val['input'])}{status}</summary>", "",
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


def render_stats(turns):
    allu = {}
    for t in turns:
        allu.update(t["usage"])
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
    start, end = parse_ts(turns[0]["ts"]), parse_ts(turns[-1]["end"])

    md = ["## 📊 Statistics", ""]
    md += [f"- Turns: {len(turns)}" + (f", from {turns[0]['ts'][:16].replace('T', ' ')} to {turns[-1]['end'][:16].replace('T', ' ')} UTC ({fmt_dur((end - start).total_seconds())})" if start and end else ""),
           f"- Models: " + ", ".join(f"{m} ({c} API responses)" for m, c in models.most_common()),
           f"- Tool calls: {sum(tools.values())} ({sum(errors.values())} failed)",
           f"- Thinking blocks: {sum(t['thinking'] for t in turns)}",
           f"- API errors: {sum(len(t['errors']) for t in turns)} retried, {sum(bool(t['failed']) for t in turns)} ended a turn", ""]

    md += ["### Token usage", "", "| | Main agent | Subagents | Cost (≈) |", "|---|--:|--:|--:|"]
    for key, label in [("calls", "API responses"), ("input", "Input (uncached)"), ("cache_write", "Cache write"),
                       ("cache_read", "Cache read"), ("output", "Output"), ("thinking", "… of which thinking")]:
        cost = fmt_eur(main["$" + key] + side["$" + key]) if key != "calls" else ""
        md.append(f"| {label} | {fmt_n(main[key])} | {fmt_n(side[key]) if side['calls'] else '–'} | {cost} |")
    md.append(f"| **Total** | | | **{fmt_eur(main['$total'] + side['$total'])}** |")
    md += ["", "_Input, cache write and cache read together are the context sent to the model on each call, summed over all calls. "
           f"Costs: list API prices for these raw tokens, converted at 1 € = {USD_PER_EUR} $; not what a subscription is billed._"]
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

    if tools:
        md += ["### Tool usage", "", "| Tool | Calls | Failed |", "|---|--:|--:|"]
        md += [f"| {name} | {c} | {errors[name] or ''} |" for name, c in tools.most_common()]
        md += [""]

    if len(turns) > 1:
        md += ["### Per turn", "", "| # | Start (UTC) | Prompt | Tools | Thinking | Output tokens | Cost (≈) |", "|--:|---|---|--:|--:|--:|--:|"]
        for i, t in enumerate(turns, 1):
            p = re.sub(r"_📄 Opened in IDE: `.*?`_|<details>.*?</details>|<[^>]+>", "", t["prompt"], flags=re.S)
            p = re.sub(r"\s+", " ", p.replace("_Task notification:_", "Task notification:").replace("_🗜", "🗜").replace("summary._", "summary.")).strip()
            p = html.escape(p[:70] + ("…" if len(p) > 70 else ""), quote=False).replace("|", "\\|")
            ts_ = usage_sum(t["usage"].values())
            md.append(f"| {i} | {t['ts'][11:16]} | {p} | {len(t['tools'])} | {t['thinking']} | {fmt_n(ts_['output'])} | {fmt_eur(ts_['$total'])} |")
        md += [""]

    if files:
        md += [f"<details><summary>📁 All files touched ({len(files)})</summary>", "", render_files(files), "", "</details>", ""]
    return md


def render(src, out, project=None):
    ROOT["path"] = project or ""
    head, turns, cwd = parse(src)
    sid = (head or {}).get("sessionId", "unknown")
    project = project or cwd
    md = [f"# Claude Code session {sid}", "",
          f"Project: `{project}` · raw log: `{os.path.basename(src)}`", ""]
    for i, t in enumerate(turns, 1):
        md += render_turn(i, t)
    if turns:
        md += render_stats(turns)
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(md))


# ---------------------------------------------------------------- entry points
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
    render(base + ".jsonl", base + ".md", project)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Export a Claude Code session log as Markdown (hook mode without arguments).")
    ap.add_argument("src", nargs="?", help="session .jsonl; omit to run as hook (JSON on stdin)")
    ap.add_argument("out", nargs="?", help="output .md (default: next to the .jsonl)")
    ap.add_argument("--full", action="store_true", help="work log with tool input/output and thinking")
    ap.add_argument("--commands", action="store_true", help="list executed shell commands below the file table")
    ap.add_argument("--usd-per-eur", type=float, default=USD_PER_EUR, help=f"exchange rate (default {USD_PER_EUR})")
    a = ap.parse_args()
    OPTS.update(full=a.full, commands=a.commands)
    USD_PER_EUR = a.usd_per_eur
    if a.src:
        render(a.src, a.out or os.path.splitext(a.src)[0] + ".md")
    else:
        hook()
