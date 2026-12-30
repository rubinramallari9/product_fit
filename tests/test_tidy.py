"""pipeline/tidy.py: turning formatted tables into labelled observations."""
import unittest

import helpers  # noqa: F401  (sets sys.path)
from tidy import as_number, find_period, is_year, text, tidy_grid


def by_label(obs):
    return {(o["row_label"], o["col_label"]): o["value"] for o in obs}


class Numbers(unittest.TestCase):
    def test_floats_and_text(self):
        self.assertEqual(as_number(3.5), 3.5)
        self.assertEqual(as_number("12"), 12.0)
        self.assertEqual(as_number("-4.25"), -4.25)
        self.assertEqual(as_number("1,5"), 1.5)
        self.assertEqual(as_number("1 234 567"), 1234567.0)
        self.assertEqual(as_number("1 234,5"), 1234.5)
        self.assertIsNone(as_number("Berat"))
        self.assertIsNone(as_number("12a"))
        self.assertIsNone(as_number(None))

    def test_missing_tokens(self):
        for tok in ("..", "...", "-", "–", ":", "x", "n/a", "c", "*", " .. "):
            with self.subTest(tok=tok):
                self.assertEqual(as_number(tok), "MISSING")

    def test_is_year(self):
        self.assertTrue(is_year(2025.0))
        self.assertFalse(is_year(2025.5))
        self.assertFalse(is_year(1800.0))
        self.assertFalse(is_year("2025"))

    def test_text(self):
        self.assertEqual(text(None), "")
        self.assertEqual(text(2025.0), "2025")
        self.assertEqual(text(2.5), "2.5")
        self.assertEqual(text("  a \n b "), "a b")


class Periods(unittest.TestCase):
    def test_find_period(self):
        cases = {
            "2025": "2025", "Viti / Year | 2024**": "2024", "T3 2025": "2025-Q3", "Tr.2 2024": "2024-Q2",
            "Q4 2023": "2023-Q4", "Mars 2025": "2025-03", "Nëntor 2024": "2024-11", "December 2022": "2022-12",
            "Janar - Qershor 2025": "2025-YTD06", "2019 - 2025": "2025", "pa vit": None, "": None, None: None,
        }
        for label, want in cases.items():
            with self.subTest(label=label):
                self.assertEqual(find_period(label), want)


class Tables(unittest.TestCase):
    def test_empty_and_textonly(self):
        self.assertEqual(tidy_grid([]), ({}, []))
        self.assertEqual(tidy_grid([["a", "b"], ["c", "d"]])[1], [])

    def test_simple_table_with_title_and_footnote(self):
        grid = [
            ["Tab. 1 Popullsia sipas qarqeve", None, None],
            [None, None, None],
            ["Qarku", 2024.0, 2025.0],
            ["Berat", 100.0, 110.0],
            ["Dibër", "..", 90.0],
            ["Burimi: INSTAT", None, None],
        ]
        meta, obs = tidy_grid(grid)
        self.assertEqual(meta["title"], "Tab. 1 Popullsia sipas qarqeve")
        self.assertEqual(meta["label_columns"], 1)
        self.assertEqual(by_label(obs), {("Berat", "2024"): 100.0, ("Berat", "2025"): 110.0, ("Dibër", "2025"): 90.0})
        self.assertEqual({o["period"] for o in obs}, {"2024", "2025"})
        self.assertTrue(all(o["row"] >= 4 and o["col"] >= 2 for o in obs), "row/col are 1-based sheet positions")

    def test_spanning_header_is_forward_filled(self):
        grid = [
            ["Qarku", "Meshkuj", None, "Femra", None],
            [None, 2024.0, 2025.0, 2024.0, 2025.0],
            ["Berat", 1.0, 2.0, 3.0, 4.0],
        ]
        _, obs = tidy_grid(grid)
        self.assertEqual(by_label(obs), {("Berat", "Meshkuj | 2024"): 1.0, ("Berat", "Meshkuj | 2025"): 2.0,
                                         ("Berat", "Femra | 2024"): 3.0, ("Berat", "Femra | 2025"): 4.0})

    def test_section_rows_prefix_labels(self):
        grid = [
            ["Grupmosha", "Numër", "%"],
            ["Meshkuj", None, None],
            ["15-24", 10.0, 50.0],
            ["Femra", None, None],
            ["15-24", 12.0, 60.0],
        ]
        _, obs = tidy_grid(grid)
        labels = {o["row_label"] for o in obs}
        self.assertEqual(labels, {"Meshkuj | 15-24", "Femra | 15-24"})

    def test_hierarchical_label_columns(self):
        grid = [
            ["Qarku", "Bashkia", "2025", "2024"],
            ["Berat", "Berat", 1.0, 2.0],
            [None, "Kuçovë", 3.0, 4.0],
            ["Dibër", "Mat", 5.0, 6.0],
        ]
        meta, obs = tidy_grid(grid)
        self.assertEqual(meta["label_columns"], 2)
        self.assertIn(("Berat | Kuçovë", "2025"), by_label(obs), "the parent label is carried down")
        self.assertIn(("Dibër | Mat", "2024"), by_label(obs))

    def test_merged_title_row_is_not_a_header(self):
        grid = [
            ["Tabela e madhe", "Tabela e madhe", "Tabela e madhe"],
            ["Qarku", 2024.0, 2025.0],
            ["Berat", 1.0, 2.0],
        ]
        meta, obs = tidy_grid(grid)
        self.assertEqual(meta["title"], "Tabela e madhe")
        self.assertEqual({o["col_label"] for o in obs}, {"2024", "2025"})

    def test_stacked_blocks_keep_their_year(self):
        grid = [
            ["Njësi ligjore"],
            ["Gjendje në fund të vitit 2021"],
            ["Sektori", "Numër", "Gra"],
            ["Tregti", 10.0, 3.0],
            ["Gjendje në fund të vitit 2022"],
            ["Sektori", "Numër", "Gra"],
            ["Tregti", 12.0, 4.0],
        ]
        _, obs = tidy_grid(grid)
        periods = {(o["row_label"], o["col_label"]): o["period"] for o in obs}
        self.assertEqual(periods[("Gjendje në fund të vitit 2021 | Tregti", "Numër")], "2021")
        self.assertEqual(periods[("Gjendje në fund të vitit 2022 | Tregti", "Numër")], "2022")

    def test_two_column_table(self):
        _, obs = tidy_grid([["Viti", "Vlera"], ["2024", 5.0], ["2025", 6.0]])
        self.assertEqual(len(obs), 2)

    def test_values_are_floats(self):
        _, obs = tidy_grid([["Q", "A", "B"], ["x", "1 200", "3,5"]])
        self.assertEqual(sorted(o["value"] for o in obs), [3.5, 1200.0])


if __name__ == "__main__":
    unittest.main()
