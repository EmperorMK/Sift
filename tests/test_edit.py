import io
import unittest
from unittest import mock
import zipfile

from sift import edit, ooxml

DOCX = """<?xml version="1.0"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
 <w:body><w:p>
  <w:r><w:rPr><w:b/></w:rPr><w:t>Payment terms are Net-30 and the cap is </w:t></w:r>
  <w:r><w:t>USD 100,000.</w:t></w:r>
 </w:p></w:body>
</w:document>"""

SHEET = """<?xml version="1.0"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>
 <row r="1"><c r="A1"><v>10</v></c><c r="B1"><v>5</v></c></row>
 <row r="2"><c r="C1"><f>A1+B1</f><v>15</v></c></row>
 <row r="3"><c r="D1"><f>C1*2</f><v>30</v></c></row>
</sheetData></worksheet>"""

WORKBOOK = """<?xml version="1.0"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
 <sheets><sheet name="Invoice" sheetId="1"/></sheets></workbook>"""


def zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


class EditDocxTest(unittest.TestCase):
    def test_change_becomes_a_tracked_change(self):
        data = zip_bytes({"word/document.xml": DOCX})
        out, report = edit.edit_docx(data, [{"find": "Net-30", "replace": "Net-60"}],
                                     author="Ceraa", when="2026-01-01T00:00:00Z")
        self.assertEqual(report[0]["hits"], 1)
        with zipfile.ZipFile(io.BytesIO(out)) as z:
            xml = z.read("word/document.xml").decode()
        self.assertRegex(xml, r"<(w:)?del ")
        self.assertRegex(xml, r"<(w:)?ins ")
        self.assertIn("Net-30", xml)   # the old text survives inside the deletion
        self.assertIn("Net-60", xml)   # the new text is an insertion
        self.assertIn("Payment terms are ", xml)  # untouched prefix kept
        self.assertIn("USD 100,000.", xml)        # other runs untouched

    def test_missing_text_reports_zero_hits(self):
        data = zip_bytes({"word/document.xml": DOCX})
        out, report = edit.edit_docx(data, [{"find": "Net-90", "replace": "Net-60"}])
        self.assertEqual(report[0]["hits"], 0)
        with zipfile.ZipFile(io.BytesIO(out)) as z:
            self.assertNotRegex(z.read("word/document.xml").decode(), r"<(w:)?ins ")


class EditXlsxTest(unittest.TestCase):
    def xlsx(self):
        return zip_bytes({"xl/workbook.xml": WORKBOOK, "xl/worksheets/sheet1.xml": SHEET})

    def test_input_cell_updates_and_formulas_are_preserved(self):
        out, diff = edit.edit_xlsx(self.xlsx(), {"Invoice!A1": 20})
        self.assertEqual(diff[0]["before"], 10.0)
        self.assertEqual({d["cell"]: d["after"] for d in diff[0]["dependents"]},
                         {"Invoice!C1": 25.0, "Invoice!D1": 50.0})
        with zipfile.ZipFile(io.BytesIO(out)) as z:
            xml = z.read("xl/worksheets/sheet1.xml").decode()
        self.assertIn("<f>A1+B1</f>", xml)  # the formula is still there, not hardcoded
        self.assertIn("<f>C1*2</f>", xml)

    def test_formula_cells_are_refused(self):
        with self.assertRaises(ValueError):
            edit.edit_xlsx(self.xlsx(), {"Invoice!C1": 99})

    def test_apply_suite_across_docx_and_xlsx(self):
        files = {"msa.docx": zip_bytes({"word/document.xml": DOCX}),
                 "model.xlsx": zip_bytes({"xl/workbook.xml": WORKBOOK,
                                          "xl/worksheets/sheet1.xml": SHEET}),
                 "notes.txt": b"plain text"}
        edits = [{"file": "msa.docx", "find": "Net-30", "replace": "Net-60"},
                 {"file": "model.xlsx", "set": {"Invoice!A1": 20}},
                 {"file": "notes.txt", "find": "a", "replace": "b"}]
        out, report = edit.apply_suite(files, edits)
        self.assertEqual(report[0]["hits"], 1)
        self.assertEqual(report[1]["diff"][0]["dependents"][1]["after"], 50.0)
        self.assertIn("only docx/xlsx", report[2]["error"])
        self.assertIn("tracked change", edit.render_suite(report))
        other = edit.document_text("model.xlsx", out["model.xlsx"])
        self.assertIn("C1: =A1+B1", other)

    def test_plan_suite_parses_edits(self):
        data = {"choices": [{"message": {"content": '```json\n{"edits": [{"file": "msa.docx", "find": "Net-30", "replace": "Net-60"}]}\n```'}}]}
        files = {"msa.docx": zip_bytes({"word/document.xml": DOCX})}
        with mock.patch("sift.ask.ask", return_value=data) as ask:
            edits = edit.plan_suite(files, "change payment terms to Net-60", "k")
        self.assertEqual(edits[0]["replace"], "Net-60")
        self.assertIn("Net-30", ask.call_args[0][0])  # the planner saw the document text

    def test_render_diff(self):
        _, diff = edit.edit_xlsx(self.xlsx(), {"Invoice!A1": 20})
        out = edit.render_diff(diff)
        self.assertIn("Invoice!A1: 10.0 -> 20.0", out)
        self.assertIn("Invoice!C1 =A1+B1: 15.0 -> 25.0", out)


if __name__ == "__main__":
    unittest.main()
