import io
import unittest
import zipfile

from sift import ooxml

DOCX = """<?xml version="1.0"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
 <w:body><w:p>
  <w:r><w:t>Price cap is </w:t></w:r>
  <w:ins w:author="Emperor M.K" w:date="2026-01-02T10:00:00Z"><w:r><w:t>USD 250,000</w:t></w:r></w:ins>
  <w:del w:author="Legal" w:date="2026-01-03T09:00:00Z"><w:r><w:delText>USD 100,000</w:delText></w:r></w:del>
 </w:p></w:body>
</w:document>"""

XLSX_SHEET = """<?xml version="1.0"?>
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


class OOXMLTest(unittest.TestCase):
    def test_tracked_changes_from_the_xml_tree(self):
        changes = ooxml.tracked_changes(zip_bytes({"word/document.xml": DOCX}))
        self.assertEqual([c["kind"] for c in changes], ["insert", "delete"])
        self.assertEqual(changes[0]["author"], "Emperor M.K")
        self.assertEqual(changes[0]["text"], "USD 250,000")
        self.assertEqual(changes[1]["text"], "USD 100,000")

    def test_formulas_and_dependencies(self):
        data = zip_bytes({"xl/workbook.xml": WORKBOOK, "xl/worksheets/sheet1.xml": XLSX_SHEET})
        fm = ooxml.formulas(data)
        self.assertEqual(fm["Invoice!C1"]["refs"], ["A1", "B1"])
        self.assertEqual(ooxml.dependents(fm, "A1"), ["C1", "D1"])
        self.assertEqual(ooxml.dependents(fm, "C1"), ["D1"])

    def test_render(self):
        changes = ooxml.tracked_changes(zip_bytes({"word/document.xml": DOCX}))
        out = ooxml.render(changes=changes)
        self.assertIn("＋ [Emperor M.K", out)
        self.assertIn("－ [Legal", out)


if __name__ == "__main__":
    unittest.main()
