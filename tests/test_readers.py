"""pipeline/readers.py: every spreadsheet format INSTAT serves."""
import os
import tempfile
import unittest

from helpers import DATA, slow
import readers

XML = """<?xml version="1.0"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"
          xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">
 <Worksheet ss:Name="Tab 1">
  <Table>
   <Row><Cell ss:MergeAcross="2"><Data ss:Type="String">Title</Data></Cell></Row>
   <Row><Cell><Data ss:Type="String">Qarku</Data></Cell><Cell><Data ss:Type="Number">2023</Data></Cell>
        <Cell ss:Index="4"><Data ss:Type="Number">2025</Data></Cell></Row>
   <Row ss:Index="5"><Cell><Data ss:Type="String"> Berat </Data></Cell><Cell><Data ss:Type="Number">1.5</Data></Cell>
        <Cell><Data ss:Type="Number">oops</Data></Cell></Row>
  </Table>
 </Worksheet>
 <Worksheet ss:Name="Empty"><Table></Table></Worksheet>
</Workbook>"""


class Helpers(unittest.TestCase):
    def test_clean(self):
        self.assertIsNone(readers._clean(None))
        self.assertIsNone(readers._clean("   "))
        self.assertEqual(readers._clean(" a "), "a")
        self.assertEqual(readers._clean(3), 3.0)
        self.assertIsInstance(readers._clean(3), float)
        self.assertEqual(readers._clean(True), 1.0)

    def test_trim_pads_and_drops_empty(self):
        g = readers._trim([["a", None, None], [None, 2.0], [None, None, None]])
        self.assertEqual(g, [["a", None], [None, 2.0]])

    def test_trim_limits(self):
        g = readers._trim([[1.0] * (readers.MAX_COLS + 5)] * (readers.MAX_ROWS + 5))
        self.assertEqual(len(g), readers.MAX_ROWS)
        self.assertEqual(len(g[0]), readers.MAX_COLS)

    def test_fill_merged(self):
        g = [["A", None, None], [None, None, "x"]]
        readers._fill_merged(g, [(0, 1, 0, 1), (5, 6, 0, 0)])  # second range is outside the grid
        self.assertEqual(g, [["A", "A", None], ["A", "A", "x"]])

    def test_fill_merged_keeps_existing_values(self):
        g = [["A", "B"]]
        readers._fill_merged(g, [(0, 0, 0, 1)])
        self.assertEqual(g, [["A", "B"]])


class Formats(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.dir.cleanup()

    def path(self, name):
        return os.path.join(self.dir.name, name)

    def test_csv_comma_and_semicolon(self):
        for sep in (",", ";"):
            p = self.path(f"t{sep == ';'}.csv")
            with open(p, "w", encoding="utf-8-sig") as f:
                f.write(f"Qarku{sep}2024{sep}2025\nBerat{sep}10{sep}12\nDurrës{sep}20{sep}\n")
            with self.subTest(sep=sep):
                [(name, grid)] = readers.read_any(p)
                self.assertEqual(name, "csv")
                self.assertEqual(grid[0], ["Qarku", "2024", "2025"])
                self.assertEqual(grid[2], ["Durrës", "20", None])

    def test_xlsx_with_merged_cells_and_numbers(self):
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "S1"
        ws["A1"] = "Title"
        ws.merge_cells("A1:C1")
        ws.append(["Qarku", 2024, 2025])
        ws.append(["Berat", 10, 12.5])
        wb.create_sheet("Blank")
        p = self.path("t.xlsx")
        wb.save(p)
        sheets = dict(readers.read_any(p))
        self.assertEqual(sheets["S1"][0], ["Title", "Title", "Title"])
        self.assertEqual(sheets["S1"][2], ["Berat", 10.0, 12.5])
        self.assertEqual(sheets["Blank"], [])

    def test_xml_spreadsheet_named_xls(self):
        p = self.path("t.xls")
        with open(p, "w", encoding="utf-8") as f:
            f.write(XML)
        sheets = readers.read_any(p)
        self.assertEqual([n for n, _ in sheets], ["Tab 1"], "empty sheets are skipped")
        grid = sheets[0][1]
        self.assertEqual(grid[0], ["Title", "Title", "Title", None])
        self.assertEqual(grid[1], ["Qarku", 2023.0, None, 2025.0], "ss:Index skips a column")
        self.assertEqual(grid[2], [None] * 4, "ss:Index on a row leaves a gap")
        self.assertEqual(grid[4][:3], ["Berat", 1.5, "oops"], "bad numbers are kept as text")

    def test_xlsb_and_unknown_formats_raise(self):
        p = self.path("t.xlsb")
        with open(p, "wb") as f:
            f.write(b"PK\x03\x04rest")
        with self.assertRaisesRegex(ValueError, "xlsb"):
            readers.read_any(p)
        p = self.path("t.bin")
        with open(p, "wb") as f:
            f.write(b"\x00\x01")
        with self.assertRaisesRegex(ValueError, "unknown format"):
            readers.read_any(p)

    def test_real_binary_xls(self):
        p = os.path.join(DATA, "censet/censet-e-popullsise-dhe-banesave/107_1_4_7_njesite_ekonomike_familjare_sipas_"
                               "statusit_te_pronesise_se_baneses_llojit_te_baneses.xls")
        sheets = readers.read_any(p)
        self.assertTrue(sheets)
        grid = sheets[0][1]
        self.assertTrue(any(isinstance(v, float) for row in grid for v in row))
        self.assertTrue(all(len(row) == len(grid[0]) for row in grid), "rows are padded to one width")

    def test_real_xml(self):
        p = os.path.join(DATA, "censet/censet-e-popullsise-dhe-banesave/216_2_5_2_ndertesat_per_qellime_banimi_"
                               "sipas_bashkise_komunes_dhe_numrit_te_kateve.xml")
        sheets = readers.read_any(p)
        self.assertGreater(len(sheets), 5)


class EveryFile(unittest.TestCase):
    @slow
    def test_every_downloaded_file_reads(self):
        import csv
        with open(os.path.join(DATA, "manifest.csv"), encoding="utf-8") as f:
            rows = [r for r in csv.DictReader(f) if r["status"] in ("ok", "cached")]
        failed = []
        for r in rows:
            try:
                sheets = readers.read_any(os.path.join(DATA, r["local_path"]))
                for _, grid in sheets:
                    assert all(len(row) == len(grid[0]) for row in grid)
            except Exception as e:  # noqa: BLE001
                failed.append(f"{r['local_path']}: {e}")
        self.assertEqual([f for f in failed if "xlsb" not in f], [])
        self.assertLessEqual(len(failed), 1)


if __name__ == "__main__":
    unittest.main()
