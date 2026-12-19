"""Token prices and cost estimates (API list prices, USD, shown in EUR).

Copied from session-export/export-session.py so this tool keeps working when the hook changes.
`check_sync()` compares the copy with the hook's tables (read as text, never imported) and returns a
warning when they differ.
"""
import ast
import os

# ---- keep in sync with session-export/export-session.py (PRICES, LONG_PROMPT, USD_PER_EUR) ----
# USD per million tokens: input, output, cache read. Longest matching model-ID prefix wins.
# Cache writes: 1.25x input (5-minute TTL), 2x input (1-hour TTL). Fast mode: 2x everything.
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
# ---- end of copied tables ----

RATE = {"usd_per_eur": USD_PER_EUR}   # set from --usd-per-eur


def price_for(model, prompt_tokens):
    """keep in sync with session-export/export-session.py price_for()"""
    key = max((k for k in PRICES if model.startswith(k)), key=len, default=None)
    if key is None:
        return None
    if key in LONG_PROMPT and prompt_tokens > LONG_PROMPT[key][0]:
        return LONG_PROMPT[key][1]
    return PRICES[key]


def cost_usd(model, inp, cw5, cw1h, cr, out, fast):
    """USD cost of one API response from its token counts, or None for a model without a known price.
    Same formula as response_cost() in session-export/export-session.py (thinking is part of output)."""
    p = price_for(model, inp + cw5 + cw1h + cr)
    if p is None:
        return None
    f = (2.0 if fast else 1.0) / 1e6
    return (inp * p[0] + (cw5 * 1.25 + cw1h * 2.0) * p[0] + cr * p[2] + out * p[1]) * f


def cost_parts(model, inp, cw5, cw1h, cr, out, think, fast):
    """USD cost per token category (thinking is a part of output), or None for an unknown model."""
    p = price_for(model, inp + cw5 + cw1h + cr)
    if p is None:
        return None
    f = (2.0 if fast else 1.0) / 1e6
    return {"input": inp * p[0] * f, "cache_write": (cw5 * 1.25 + cw1h * 2.0) * p[0] * f,
            "cache_read": cr * p[2] * f, "output": out * p[1] * f, "thinking": think * p[1] * f}


def eur(usd):
    return usd / RATE["usd_per_eur"]


def fmt_eur(usd, digits=None):
    """USD amount -> EUR text, e.g. "12,34 €"."""
    return fmt_e(eur(usd), digits)


def fmt_e(e, digits=None):
    """EUR amount -> text, e.g. "12,34 €"."""
    if digits is None:
        digits = 0 if e >= 1000 else 1 if e >= 100 else 2
    s = f"{e:,.{digits}f}".replace(",", " ").replace(".", ",")
    return s + " €"


def check_sync(here=None):
    """Warning text if the hook's price tables differ from ours, else "" (also when the hook isn't there)."""
    here = here or os.path.dirname(os.path.realpath(__file__))
    path = os.path.join(here, "..", "session-export", "export-session.py")
    try:
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        theirs = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                if name in ("PRICES", "LONG_PROMPT", "USD_PER_EUR"):
                    theirs[name] = ast.literal_eval(node.value)
    except (OSError, SyntaxError, ValueError):
        return ""
    diff = []
    for name, ours in (("PRICES", PRICES), ("LONG_PROMPT", LONG_PROMPT), ("USD_PER_EUR", USD_PER_EUR)):
        if name not in theirs:
            continue
        if isinstance(ours, dict):
            keys = sorted(k for k in set(ours) | set(theirs[name]) if ours.get(k) != theirs[name].get(k))
            diff += keys
        elif ours != theirs[name]:
            diff.append(name)
    if not diff:
        return ""
    shown = ", ".join(diff[:4]) + (" …" if len(diff) > 4 else "")
    return f"prices differ from session-export/export-session.py ({shown}) — update activity/pricing.py"
