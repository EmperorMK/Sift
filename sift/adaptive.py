"""Adaptive compute: try the cheapest path first, escalate on doubt, learn from overrides.

Routing is deterministic and explainable: an identity question is answered from
a fixed line, an exact section reference is served verbatim from the corpus in
milliseconds, and only what is left goes to the full reasoning pipeline. Every
human override is folded back into a golden set, and a pipeline change ships
only if the golden set proves no regression, with cost and accuracy reported.
"""
import json
import os
import re
import time

EXACT = re.compile(r"(RFC\s*\d{3,5})\s*(?:§|sec(?:tion)?\.?)\s*([\d.]+)", re.I)
HEADING = re.compile(r"^\s*(\d+(?:\.\d+)*)\.?\s{2,}\S")


def sections(text):
    """(number, body) blocks from 'NN.N  Title' style headings."""
    out, cur, buf = [], None, []
    for line in text.splitlines():
        m = HEADING.match(line)
        if m:
            if cur:
                out.append((cur, "\n".join(buf).strip()))
            cur, buf = m.group(1), [line]
        elif cur:
            buf.append(line)
    if cur:
        out.append((cur, "\n".join(buf).strip()))
    return out


def lookup(corpus_dir, section):
    """The section's verbatim text, only when exactly one document has it."""
    want = section.rstrip(".")
    hits = []
    for name in sorted(os.listdir(corpus_dir)):
        if not name.endswith(".txt"):
            continue
        with open(os.path.join(corpus_dir, name), encoding="utf-8", errors="replace") as f:
            for sec, body in sections(f.read()):
                if sec == want:
                    hits.append({"source": name, "section": sec, "text": body[:3000]})
    return hits[0] if len(hits) == 1 else None


def route(question, corpus_dir):
    """The cheapest path that can answer this, and why."""
    from . import pipeline
    if pipeline.is_identity_question(question):
        return {"path": "canned", "why": "identity question"}
    m = EXACT.search(question)
    if m:
        hit = lookup(corpus_dir, m.group(2))
        if hit:
            return {"path": "lookup", "why": f"exact section {m.group(2)} in {hit['source']}",
                    "hit": hit}
        return {"path": "full", "why": f"section {m.group(2)} is not unambiguous; reasoning needed"}
    return {"path": "full", "why": "needs reasoning over the whole corpus"}


def needs_escalation(verified_ratio, threshold=1.0):
    """A first pass whose citations do not all verify gets a second, stricter one."""
    return verified_ratio < threshold


def record(state, path, usage=None, latency_ms=None):
    """Per-route telemetry, persisted in the chat state."""
    stats = state.setdefault("telemetry", {}).setdefault(path, {"count": 0, "prompt_tokens": 0,
                                                               "completion_tokens": 0, "latency_ms": 0})
    stats["count"] += 1
    usage = usage or {}
    stats["prompt_tokens"] += usage.get("prompt_tokens", 0)
    stats["completion_tokens"] += usage.get("completion_tokens", 0)
    stats["latency_ms"] += int(latency_ms or 0)
    return stats


def render_telemetry(state):
    tel = state.get("telemetry") or {}
    if not tel:
        return "no telemetry yet"
    lines = []
    for path, s in sorted(tel.items()):
        avg = s["latency_ms"] // max(1, s["count"])
        lines.append(f"{path}: {s['count']}x, {s['prompt_tokens']:,}+{s['completion_tokens']:,} tokens, "
                     f"{avg} ms avg")
    return "\n".join(lines)


class Golden:
    """Human overrides become regression tests; a change ships only with zero regression."""

    def __init__(self, path):
        self.path = path

    def add(self, question, expected, note=""):
        with open(self.path, "a") as f:
            f.write(json.dumps({"question": question, "expected": expected, "note": note,
                                "at": time.time()}) + "\n")

    def cases(self):
        if not os.path.exists(self.path):
            return []
        with open(self.path) as f:
            return [json.loads(line) for line in f if line.strip()]

    def run(self, answer_fn):
        """answer_fn(question) -> (answer text, usage dict)."""
        results = []
        for c in self.cases():
            try:
                answer, usage = answer_fn(c["question"])
            except Exception as e:  # noqa: BLE001 - a crashing case is a failed case
                answer, usage = f"error: {e}", {}
            results.append({**c, "answer": (answer or "")[:300],
                            "passed": c["expected"].lower() in (answer or "").lower(),
                            "usage": usage or {}})
        passed = sum(r["passed"] for r in results)
        tokens = sum(r["usage"].get("prompt_tokens", 0) + r["usage"].get("completion_tokens", 0)
                     for r in results)
        return {"cases": results, "passed": passed, "failed": len(results) - passed, "tokens": tokens}

    def gate(self, baseline, candidate):
        """Zero regression: every case the baseline passed must pass in the candidate."""
        base = {r["question"]: r["passed"] for r in baseline["cases"]}
        regressions = [r["question"] for r in candidate["cases"]
                       if base.get(r["question"]) and not r["passed"]]
        n = max(1, len(baseline["cases"]))
        m = max(1, len(candidate["cases"]))
        return {"ok": not regressions, "regressions": regressions,
                "accuracy_before": baseline["passed"] / n,
                "accuracy_after": candidate["passed"] / m,
                "tokens_before": baseline["tokens"], "tokens_after": candidate["tokens"]}


def render_golden(report):
    lines = [f"{report['passed']} passed, {report['failed']} failed, {report['tokens']:,} tokens"]
    for c in report["cases"]:
        lines.append(f"{'✓' if c['passed'] else '✗'} {c['question'][:70]} (expected {c['expected']!r})")
    return "\n".join(lines)
