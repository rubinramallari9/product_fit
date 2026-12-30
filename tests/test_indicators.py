"""Helpers used by the curated indicator extractors (pipeline/indicators*.py)."""
import unittest

import helpers  # noqa: F401  (sets sys.path)
import indicators as ind
import indicators_extra as ext
import indicators_more as more


class FakeCtx:
    def __init__(self):
        self.rows = []

    def add(self, *row):
        self.rows.append(row)


class Labels(unittest.TestCase):
    def test_qark_of(self):
        self.assertEqual(ind.qark_of("Berat"), "Berat")
        self.assertEqual(ind.qark_of("AL034 | Korçe"), "Korçë")
        self.assertEqual(ind.qark_of("Qarku | TIRANE"), "Tiranë")
        self.assertEqual(ind.qark_of("Diber"), "Dibër")
        self.assertIsNone(ind.qark_of("Shqipëri"))

    def test_every_county_round_trips(self):
        for q in ind.QARQE:
            self.assertEqual(ind.qark_of(q.upper()), q)

    def test_gender_of(self):
        self.assertEqual(ind.gender_of("Femra | 15-24"), "female")
        self.assertEqual(ind.gender_of("Meshkuj Male"), "male")
        self.assertEqual(ind.gender_of("Gra"), "female")
        self.assertEqual(ind.gender_of("Gjithsej"), "total")
        self.assertEqual(ind.gender_of("Fermerë"), "total", "a word starting with f is not 'female'")

    def test_age_of(self):
        cases = {"15-19": (15, 19), "0 - 24 vjeç": (0, 24), "60+": (60, 99), "Nën 19": (0, 19),
                 "15 vjeç e lart": (15, 99), "65–74": (65, 74), "Gjithsej": None}
        for label, want in cases.items():
            with self.subTest(label=label):
                self.assertEqual(ind.age_of(label), want)

    def test_year_of(self):
        self.assertEqual(ind.year_of("2025-Q3"), 2025)
        self.assertEqual(ind.year_of("2024"), 2024)
        self.assertIsNone(ind.year_of(None))
        self.assertIsNone(ind.year_of("Q3"))

    def test_latest(self):
        rows = [{"period": "2023", "v": 1}, {"period": "2025-Q1", "v": 2}, {"period": "2025-Q2", "v": 3},
                {"period": None, "v": 4}]
        got, y = ind.latest(rows)
        self.assertEqual(y, 2025)
        self.assertEqual([r["v"] for r in got], [2, 3])
        self.assertEqual(ind.latest([{"period": None}]), ([], None))


class Bands(unittest.TestCase):
    def test_bands_cover_adults_without_gaps(self):
        edges = [(lo, hi) for _, lo, hi in ind.BANDS]
        self.assertEqual(edges[0][0], 18)
        for (a_lo, a_hi), (b_lo, b_hi) in zip(edges, edges[1:]):
            self.assertEqual(b_lo, a_hi + 1)

    def test_overlap(self):
        self.assertEqual(ind.overlap((15, 19), (18, 24)), 2)
        self.assertEqual(ind.overlap((0, 4), (18, 24)), 0)
        self.assertEqual(ind.overlap((18, 24), (18, 24)), 7)

    def test_counts_to_bands_prorates_and_conserves(self):
        five = {(15, 19): 100.0, (20, 24): 100.0, (25, 29): 50.0, (30, 34): 50.0}
        out = ind.counts_to_bands(five)
        self.assertAlmostEqual(out["18-24"], 40 + 100)  # 2 of the 5 years of 15-19
        self.assertAlmostEqual(out["25-34"], 100)
        self.assertNotIn("35-44", out, "a band with no data is left out, not zero")

    def test_counts_to_bands_open_end(self):
        out = ind.counts_to_bands({(75, 99): 10.0})
        self.assertAlmostEqual(out["75+"], 10.0)

    def test_rates_to_bands(self):
        out = ind.rates_to_bands({(15, 29): 10.0, (30, 64): 20.0})
        rate, mapped = out["25-34"]
        self.assertAlmostEqual(rate, (10 * 5 + 20 * 5) / 10)
        self.assertTrue(mapped)
        self.assertEqual(ind.rates_to_bands({(18, 24): 5.0})["18-24"], (5.0, False))


class Municipalities(unittest.TestCase):
    def test_61_municipalities_in_12_counties(self):
        self.assertEqual(len(more.BASHKI_QARK), 61)
        self.assertEqual(set(more.BASHKI), set(ind.QARQE))

    def test_bashki_of_and_spellings(self):
        self.assertEqual(more.bashki_of("KUÇOVË"), "Kuçovë")
        self.assertEqual(more.bashki_of("12 | Elbasan"), "Elbasan")
        self.assertEqual(more.bashki_of("Fushë Arrës"), "Fushë-Arrëz")
        self.assertEqual(more.bashki_of("Vau Dejës"), "Vau i Dejës")
        self.assertIsNone(more.bashki_of("Gjithsej"))

    def test_nuts2_covers_each_county_once(self):
        counties = [q for qs in ext.NUTS2.values() for q in qs]
        self.assertEqual(sorted(counties), sorted(ind.QARQE))


class ExtraHelpers(unittest.TestCase):
    def test_en(self):
        self.assertEqual(ext._en("Naftë/Diesel"), "Diesel")
        self.assertEqual(ext._en("x | *Të tjera hibride/Other hybrid"), "Other hybrid")
        self.assertEqual(ext._en("Berat"), "Berat")

    def test_bilingual(self):
        self.assertEqual(ext._bilingual("Gjithsej Total | Pallat Apartment building", ext.DWELLING_TYPES),
                         "Apartment building")
        self.assertIsNone(ext._bilingual("Nothing here", ext.DWELLING_TYPES))

    def test_quarter_key(self):
        self.assertEqual(ext._quarter_key("IV - 19"), (2019, 4))
        self.assertEqual(ext._quarter_key("I-26"), (2026, 1))
        self.assertEqual(ext._quarter_key("III-23"), (2023, 3))
        self.assertIsNone(ext._quarter_key("2023"))

    def test_growth(self):
        self.assertAlmostEqual(ext._growth(110, 100), 10)
        self.assertIsNone(ext._growth(110, 0))
        self.assertIsNone(ext._growth(None, 100))

    def test_series_takes_first_value_per_year(self):
        rows = [{"period": "2024", "row": "a", "value": 1}, {"period": "2024", "row": "a", "value": 9},
                {"period": None, "row": "a", "value": 5}, {"period": "2025", "row": "b", "value": 2}]
        self.assertEqual(ext._series(rows, lambda r: r["row"]), {"a": {2024: 1}, "b": {2025: 2}})

    def test_add_series(self):
        c = FakeCtx()
        ext._add_series(c, "dim", {"a": {2020: 100, 2025: 150}, "b": {2020: 10, 2025: 50}, "c": {2024: 7}},
                        "count", "units", "src")
        got = {(r[1], r[3]): r[4] for r in c.rows}
        self.assertEqual(got[("a", "count")], 150)
        self.assertAlmostEqual(got[("a", "share_pct")], 75)
        self.assertAlmostEqual(got[("a", "growth_pct")], 50)
        self.assertNotIn(("b", "growth_pct"), got, "growth from a base under 50 is too noisy")
        self.assertEqual(got[("c", "count")], 7, "a segment keeps its own latest year")
        self.assertNotIn(("c", "share_pct"), got, "no share when the year differs from the others")

    def test_add_series_base_year_and_growth_name(self):
        c = FakeCtx()
        ext._add_series(c, "dim", {"a": {2020: 100, 2022: 200, 2025: 300}}, "n", "u", "s", share=False,
                        growth="g", base_year=2022)
        got = {(r[1], r[3]): r[4] for r in c.rows}
        self.assertAlmostEqual(got[("a", "g")], 50)
        self.assertNotIn(("a", "share_pct"), got)

    def test_qark_sheet_names(self):
        for sheet, q in (("Diber", "Dibër"), ("Gjirokaster", "Gjirokastër"), ("Tirane", "Tiranë"), ("Berat", "Berat")):
            self.assertEqual(ext._qark_sheet(sheet), q)

    def test_every_extractor_is_registered(self):
        names = [n for n, _ in ext.build_extra(FakeCtx())]
        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len(names), 19)


if __name__ == "__main__":
    unittest.main()
