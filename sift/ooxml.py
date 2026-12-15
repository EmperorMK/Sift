"""OOXML structure: read the XML tree, not the flattened page.

Word documents carry tracked changes as w:ins / w:del elements with an author
and a date; spreadsheets carry formulas with cell references. Both are parsed
here with the standard library, so redlines and formula dependencies are
reported exactly as recorded in the file, not as re-guessed by a model.
"""
import io
import re
import zipfile
import xml.etree.ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

CELL = re.compile(r"\$?([A-Z]{1,3})\$?(\d+)")


def tracked_changes(data):
    """Word: every w:ins / w:del with author, date and the text it touches."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    out = []
    for el in root.iter():
        if el.tag not in (W + "ins", W + "del"):
            continue
        text = "".join(t.text or "" for t in el.iter() if t.tag in (W + "t", W + "delText"))
        out.append({"kind": "insert" if el.tag == W + "ins" else "delete",
                    "author": el.get(W + "author"), "date": el.get(W + "date"), "text": text})
    return out


def formulas(data):
    """XLSX: 'sheet!cell' -> {formula, refs} for every cell that holds a formula."""
    out = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        sheet_names = {}
        if "xl/workbook.xml" in z.namelist():
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            for i, sh in enumerate(wb.iter(S + "sheet"), 1):
                sheet_names[f"sheet{i}"] = sh.get("name") or f"sheet{i}"
        for name in sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
            root = ET.fromstring(z.read(name))
            sheet = sheet_names.get(name.rsplit("/", 1)[-1].replace(".xml", ""), name)
            for c in root.iter(S + "c"):
                f = c.find(S + "f")
                if f is None or not (f.text or "").strip():
                    continue
                refs = sorted({f"{col}{row}" for col, row in CELL.findall(f.text)})
                out[f"{sheet}!{c.get('r')}"] = {"formula": f.text, "refs": refs}
    return out


def dependents(formula_map, cell):
    """Cells that (transitively) depend on `cell`, e.g. what a changed input moves."""
    hit, frontier = set(), {cell}
    while frontier:
        nxt = set()
        for c, info in formula_map.items():
            bare = c.split("!")[-1]
            if bare in hit or bare in frontier:
                continue
            if frontier & set(info["refs"]):
                hit.add(bare)
                nxt.add(bare)
        frontier = nxt
    return sorted(hit)


def render(changes=None, formula_map=None):
    lines = []
    if changes is not None:
        if not changes:
            lines.append("No tracked changes.")
        for c in changes:
            lines.append(f"{'＋' if c['kind'] == 'insert' else '－'} [{c['author']} {c['date'] or ''}] "
                         f"{c['text'][:150]}")
    if formula_map is not None:
        if not formula_map:
            lines.append("No formulas.")
        for cell, info in formula_map.items():
            lines.append(f"{cell}: ={info['formula']}  (reads {', '.join(info['refs']) or '-'})")
        for cell in formula_map:
            deps = dependents(formula_map, cell.split("!")[-1])
            if deps:
                lines.append(f"{cell} feeds {', '.join(deps)}")
    return "\n".join(lines)
