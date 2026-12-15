"""Read-write native editing: mutate OOXML in place, preserving structure.

Word: a text change is written as a real tracked change (w:del of the old text,
w:ins of the new), keeping paragraph numbering and run styles.
Excel: an input cell is updated while every formula is left intact, and the
pre-flight diff re-evaluates the dependent formulas before and after, so the
user sees exactly what moves.
"""
import copy
import datetime
import io
import re
import zipfile
import xml.etree.ElementTree as ET

from .ooxml import CELL, S, W, formulas

XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"

ET.register_namespace("w", W)


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _restore_prefixes(serialized, original):
    """ElementTree renames namespaces to ns0, ns1...; map them back to the source's prefixes."""
    text = serialized.decode()
    orig = {uri: prefix for prefix, uri in re.findall(r'xmlns:?(\w*)="([^"]+)"', original.decode())}
    for prefix, uri in re.findall(r'xmlns:(\w+)="([^"]+)"', text):
        want = orig.get(uri)
        if want is None or want == prefix:
            continue
        if want == "":
            text = (text.replace(f'xmlns:{prefix}="', 'xmlns="').replace(f"<{prefix}:", "<")
                    .replace(f"</{prefix}:", "</").replace(f" {prefix}:", " "))
        else:
            text = (text.replace(f'xmlns:{prefix}="', f'xmlns:{want}="').replace(f"<{prefix}:", f"<{want}:")
                    .replace(f"</{prefix}:", f"</{want}:").replace(f" {prefix}:", f" {want}:"))
    return text.encode()


def _rewrite_zip(data, replace):
    """Copy every entry, swapping the ones named in `replace` ({name: bytes})."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            zout.writestr(item, replace.get(item.filename, zin.read(item.filename)))
    return out.getvalue()


def _runs_with_parents(root):
    """(parent, run, text_element) for every run that carries a w:t, in document order."""
    out = []
    for parent in root.iter():
        for child in list(parent):
            if child.tag == W + "r":
                t = child.find(W + "t")
                if t is not None:
                    out.append((parent, child, t))
    return out


def _tracked_change(parent, anchor, kind, text, author, when, change_id, rpr=None):
    el = ET.Element(W + kind, {W + "id": str(change_id), W + "author": author, W + "date": when})
    run = ET.SubElement(el, W + "r")
    if rpr is not None:
        run.append(copy.deepcopy(rpr))
    t = ET.SubElement(run, W + "t" if kind == "ins" else W + "delText")
    t.set(XML_SPACE, "preserve")
    t.text = text
    parent.insert(list(parent).index(anchor) + 1, el)
    return el


def edit_docx(data, changes, author="Ceraa", when=None):
    """Apply [{'find': ..., 'replace': ...}] as tracked changes. Returns (bytes, report)."""
    when = when or _now()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        original = z.read("word/document.xml")
    root = ET.fromstring(original)
    report = []
    next_id = 1000
    for change in changes:
        find, replace = change["find"], change["replace"]
        hits = 0
        for parent, run, t in list(_runs_with_parents(root)):
            if t.text is None or find not in t.text:
                continue
            before, after = t.text.split(find, 1)
            rpr = run.find(W + "rPr")
            t.text = before or ""
            if before:
                t.set(XML_SPACE, "preserve")
            del_el = _tracked_change(parent, run, "del", find, author, when, next_id, rpr)
            ins_el = _tracked_change(parent, del_el, "ins", replace, author, when, next_id + 1, rpr)
            next_id += 2
            if after:
                tail = copy.deepcopy(run)
                tt = tail.find(W + "t")
                tt.text = after
                tt.set(XML_SPACE, "preserve")
                parent.insert(list(parent).index(ins_el) + 1, tail)
            if not before:
                parent.remove(run)
            hits += 1
        report.append({"find": find, "replace": replace, "hits": hits})
    xml = _restore_prefixes(ET.tostring(root, encoding="utf-8", xml_declaration=True), original)
    return _rewrite_zip(data, {"word/document.xml": xml}), report


def _cells(sheet_root):
    return {c.get("r"): c for c in sheet_root.iter(S + "c")}


def _numbers(sheet_root):
    out = {}
    for ref, c in _cells(sheet_root).items():
        v = c.find(S + "v")
        if v is not None and c.find(S + "f") is None and v.text and re.fullmatch(r"-?\d+(\.\d+)?", v.text):
            out[ref] = float(v.text)
    return out


def evaluate(formula, values):
    """Evaluate a cell formula over numeric values. Refuses anything but arithmetic."""
    refs = CELL.findall(formula)
    missing = [f"{a}{b}" for a, b in refs if f"{a}{b}" not in values]
    if missing:
        raise ValueError("no value for " + ", ".join(missing))
    expr = CELL.sub(lambda m: f"({values[m.group(1) + m.group(2)]})", formula)
    if not re.fullmatch(r"[\d\.\(\)\+\-\*/\s]+", expr):
        raise ValueError("only arithmetic over cells is evaluated")
    return eval(expr, {"__builtins__": {}})  # noqa: S307 - digits and operators only


def _evaluate_all(cells, values):
    """Fixed point: formulas can depend on other formulas."""
    vals = dict(values)
    for _ in range(10):
        changed = False
        for ref, c in cells.items():
            f = c.find(S + "f")
            if f is None or not (f.text or "").strip():
                continue
            try:
                v = evaluate(f.text, vals)
            except (ValueError, KeyError, ZeroDivisionError):
                continue
            if vals.get(ref) != v:
                vals[ref] = v
                changed = True
        if not changed:
            break
    return vals


def edit_xlsx(data, updates):
    """Set input cells (never formula cells). Returns (bytes, diff)."""
    files = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)]
        sheet_names = {}
        if "xl/workbook.xml" in z.namelist():
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            for i, sh in enumerate(wb.iter(S + "sheet"), 1):
                sheet_names[f"sheet{i}"] = sh.get("name") or f"sheet{i}"
        roots = {n: ET.fromstring(z.read(n)) for n in names}
        raw = {n: z.read(n) for n in z.namelist()}
    diff = []
    for target, new_value in updates.items():
        sheet, ref = target.split("!", 1)
        name = next((n for n in names if sheet_names.get(n.rsplit("/", 1)[-1][:-4], "") == sheet), None)
        if name is None:
            raise ValueError(f"no sheet named {sheet}")
        root = roots[name]
        cells = _cells(root)
        cell = cells.get(ref)
        if cell is None:
            raise ValueError(f"{target} does not exist")
        if cell.find(S + "f") is not None:
            raise ValueError(f"{target} is computed by a formula - change its inputs instead")
        before = _numbers(root)
        after = dict(before, **{ref: float(new_value)})
        old_vals = _evaluate_all(cells, before)
        new_vals = _evaluate_all(cells, after)
        v = cell.find(S + "v")
        if v is None:
            v = ET.SubElement(cell, S + "v")
        v.text = str(new_value)
        dependents = []
        for other_ref, other in cells.items():
            f = other.find(S + "f")
            if f is None or not (f.text or "").strip():
                continue
            old, new = old_vals.get(other_ref), new_vals.get(other_ref)
            if old is not None and new is not None and old != new:
                dependents.append({"cell": f"{sheet}!{other_ref}", "formula": f.text,
                                   "before": old, "after": new})
        diff.append({"cell": target, "before": before.get(ref), "after": float(new_value),
                     "dependents": dependents})
        files[name] = _restore_prefixes(ET.tostring(root, encoding="utf-8", xml_declaration=True), raw[name])
    return _rewrite_zip(data, files), diff


PLAN = """You are editing a suite of enterprise documents as one linked codebase.
Instruction: {instruction}

The files and their content (truncated):
{files}

Decide the concrete edits needed so the instruction holds across every affected file.
Rules:
- Word files get text edits: {{"file": "msa.docx", "find": "Net-30", "replace": "Net-60"}} - find must be text that really appears in that file.
- Excel files get input-cell updates: {{"file": "model.xlsx", "set": {{"Invoice!A1": 500}}}} - never target a formula cell.
- Only edit files that need the change; skip the rest.
Reply with ONLY JSON: {{"edits": [...]}}
"""


def document_text(name, data):
    """A readable summary of a suite file for the planner."""
    low = name.lower()
    try:
        if low.endswith(".docx"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                root = ET.fromstring(z.read("word/document.xml"))
            return " ".join(t.text or "" for t in root.iter(W + "t"))[:6000]
        if low.endswith(".xlsx"):
            lines = [f"{cell}: ={info['formula']}" for cell, info in formulas(data).items()]
            return "\n".join(lines)[:4000] or "(no formulas)"
    except Exception as e:  # noqa: BLE001 - a broken file still gets a name in the plan
        return f"(unreadable: {e})"
    return data.decode("utf-8", errors="replace")[:6000]


def plan_suite(files, instruction, api_key, cache=None, model=None):
    """One model call: which edits does each file need for the instruction?"""
    from . import ask as ask_mod
    listing = "\n\n".join(f"===== FILE: {n} =====\n{document_text(n, d)}" for n, d in files.items())
    kwargs = {"model": model} if model else {}
    data = ask_mod.ask(PLAN.format(instruction=instruction, files=listing), api_key, cache=cache, **kwargs)
    content = data["choices"][0]["message"].get("content") or ""
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end < start:
        raise ValueError("the model did not return JSON: " + content[:200])
    import json
    return json.loads(content[start:end + 1]).get("edits") or []


def apply_suite(files, edits):
    """Apply planned edits across the suite. Returns (new_files, report)."""
    out = dict(files)
    report = []
    for e in edits:
        name = e.get("file")
        data = out.get(name)
        if data is None:
            report.append({"file": name, "error": "not in the suite"})
            continue
        try:
            if name.lower().endswith(".docx"):
                out[name], rep = edit_docx(data, [{"find": e["find"], "replace": e.get("replace", "")}])
                report.append({"file": name, "hits": sum(r["hits"] for r in rep)})
            elif name.lower().endswith(".xlsx"):
                out[name], diff = edit_xlsx(data, e["set"])
                report.append({"file": name, "diff": diff})
            else:
                report.append({"file": name, "error": "only docx/xlsx can be edited natively"})
        except Exception as ex:  # noqa: BLE001 - keep going across the suite
            report.append({"file": name, "error": str(ex)})
    return out, report


def suite_from_zip(data):
    """A packet zip as {name: bytes}, which is what a document suite looks like."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}


def render_suite(report):
    lines = []
    for r in report:
        if r.get("error"):
            lines.append(f"✗ {r['file']}: {r['error']}")
        elif "hits" in r:
            lines.append(f"✓ {r['file']}: {r['hits']} tracked change(s)")
        else:
            lines.append(f"✓ {r['file']}: " + "; ".join(
                f"{d['cell']} {d['before']}->{d['after']}" for d in r.get("diff") or []))
    return "\n".join(lines) or "nothing to do"


def render_diff(diff):
    lines = []
    for d in diff:
        lines.append(f"{d['cell']}: {d['before']} -> {d['after']}")
        for dep in d["dependents"]:
            lines.append(f"  {dep['cell']} ={dep['formula']}: {dep['before']} -> {dep['after']}")
    return "\n".join(lines) or "nothing changed"
