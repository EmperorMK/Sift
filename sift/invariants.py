"""Neuro-symbolic verification: prove extracted data with executable invariants.

The model proposes deterministic checks (plain Python expressions over the
extracted values, optionally Z3 if it is installed); the checks are executed,
not judged by another model. A failing check drives a repair loop: the failure
goes back to the model, which either fixes the expression or declares the data
itself inconsistent - and every outcome is reported with the exact expression
that was run.
"""
import json
from datetime import date

PROPOSE = """You are proving that extracted data is internally consistent.
Extracted values (JSON): {data}
Source snippets:
{snippets}

Write deterministic invariant checks as Python boolean expressions over the
value names. Available besides the values: abs, round, min, max, sum, len,
date (date("YYYY-MM-DD")), Decimal.
Rules:
- Each expr must evaluate to True when the data is consistent, e.g. abs(subtotal + tax - total) < 0.01
- Check cross-document consistency (totals reconcile, dates are ordered, quantities match).
- Do not write statements, imports, or assignments - a single expression only.
Reply with ONLY JSON: {{"invariants": [{{"name": "...", "expr": "...", "why": "..."}}]}}
"""

REPAIR = """The invariant below failed on this data.
Data: {data}
Invariant {name}: {expr}
Result: {error}

Either the expression is wrong (fix it) or the data is inconsistent (say so).
Reply with ONLY JSON: {{"expr": "<fixed expression>", "data_wrong": false, "note": "..."}}
or {{"data_wrong": true, "note": "what is inconsistent and where"}}
"""

SAFE = {"abs": abs, "round": round, "min": min, "max": max, "sum": sum, "len": len,
        "date": date.fromisoformat, "Decimal": __import__("decimal").Decimal, "float": float,
        "int": int, "str": str}


def run_expr(expr, values):
    """Execute one invariant. Raises on anything but a single expression."""
    compiled = compile(expr, "<invariant>", "eval")
    return bool(eval(compiled, {"__builtins__": {}}, dict(SAFE, **values)))  # noqa: S307 - restricted


def _json_from(content):
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end < start:
        raise ValueError("the model did not return JSON: " + content[:200])
    return json.loads(content[start:end + 1])


def propose(values, snippets, api_key, cache=None, model=None):
    from . import ask as ask_mod
    prompt = PROPOSE.format(data=json.dumps(values, default=str),
                            snippets="\n".join(snippets)[:20000])
    kwargs = {"model": model} if model else {}
    data = ask_mod.ask(prompt, api_key, cache=cache, **kwargs)
    return _json_from(data["choices"][0]["message"].get("content") or "").get("invariants") or []


def repair(name, expr, error, values, api_key, cache=None, model=None):
    from . import ask as ask_mod
    prompt = REPAIR.format(data=json.dumps(values, default=str), name=name, expr=expr, error=error)
    kwargs = {"model": model} if model else {}
    data = ask_mod.ask(prompt, api_key, cache=cache, **kwargs)
    return _json_from(data["choices"][0]["message"].get("content") or "")


def prove(values, snippets, api_key, cache=None, model=None, max_repairs=2):
    """Propose, execute, and repair invariants. Returns a list of outcomes."""
    outcomes = []
    for inv in propose(values, snippets, api_key, cache=cache, model=model):
        name, expr = inv.get("name") or "invariant", inv.get("expr") or ""
        history = []
        proved, data_wrong, note = False, False, None
        for attempt in range(max_repairs + 1):
            try:
                ok, error = run_expr(expr, values), None
            except Exception as e:  # noqa: BLE001 - a bad expression is a failed check
                ok, error = False, f"{type(e).__name__}: {e}"
            history.append({"expr": expr, "ok": ok, "error": error})
            if ok:
                proved = True
                break
            try:
                fix = repair(name, expr, error or "False", values, api_key, cache=cache, model=model)
            except Exception as e:  # noqa: BLE001 - keep the original failure
                history.append({"expr": None, "ok": False, "error": f"repair failed: {e}"})
                break
            if fix.get("data_wrong"):
                data_wrong, note = True, fix.get("note")
                break
            expr = fix.get("expr") or expr
        outcomes.append({"name": name, "proved": proved, "data_wrong": data_wrong,
                         "note": note, "history": history})
    return outcomes


def render(outcomes):
    lines = []
    for o in outcomes:
        mark = "✓ proved" if o["proved"] else ("✗ data inconsistent" if o["data_wrong"] else "✗ unproved")
        lines.append(f"{mark}: {o['name']}")
        if o.get("note"):
            lines.append(f"  note: {o['note']}")
        for h in o["history"]:
            if h["expr"]:
                lines.append(f"  [{('ok' if h['ok'] else h['error'] or 'False')}] {h['expr']}")
    return "\n".join(lines)
