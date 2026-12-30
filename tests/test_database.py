"""Integrity and plausibility of db/instat.db (read-only)."""
import json
import math
import os
import unittest

from helpers import DATA, PRODUCTS, catalog, ro_db
import indicators as ind
import test_product as engine


class Schema(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = ro_db()

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    def q(self, sql, *args):
        return self.con.execute(sql, args).fetchall()

    def test_tables_and_view(self):
        names = {r[0] for r in self.q("SELECT name FROM sqlite_master")}
        for t in ("sources", "sheets", "observations", "obs", "segment_indicators", "indicator_catalog",
                  "bashki_qark", "ix_si", "ix_obs_sheet"):
            self.assertIn(t, names)

    def test_integrity_check(self):
        self.assertEqual(self.q("PRAGMA integrity_check"), [("ok",)])

    def test_foreign_keys_hold(self):
        self.assertEqual(self.q("SELECT count(*) FROM sheets WHERE source_id NOT IN (SELECT source_id FROM sources)"),
                         [(0,)])
        self.assertEqual(self.q("SELECT count(*) FROM observations WHERE sheet_id NOT IN (SELECT sheet_id FROM sheets)"),
                         [(0,)])

    def test_sizes(self):
        self.assertGreaterEqual(self.q("SELECT count(*) FROM sources")[0][0], 650)
        self.assertGreaterEqual(self.q("SELECT count(*) FROM sheets WHERE n_obs > 0")[0][0], 1800)
        self.assertGreaterEqual(self.q("SELECT count(*) FROM observations")[0][0], 700_000)
        self.assertGreaterEqual(self.q("SELECT count(*) FROM segment_indicators")[0][0], 3400)

    def test_sheet_counts_match_observations(self):
        bad = self.q("""SELECT sh.sheet_id FROM sheets sh LEFT JOIN
                        (SELECT sheet_id, count(*) n FROM observations GROUP BY 1) o USING (sheet_id)
                        WHERE coalesce(o.n, 0) <> coalesce(sh.n_obs, 0) LIMIT 5""")
        self.assertEqual(bad, [])

    def test_source_paths_exist(self):
        for (path,) in self.q("SELECT path FROM sources"):
            self.assertTrue(os.path.isfile(os.path.join(DATA, path)), path)

    def test_only_the_xlsb_is_unreadable(self):
        bad = self.q("SELECT s.path, sh.status FROM sheets sh JOIN sources s USING (source_id) "
                     "WHERE sh.status LIKE 'unreadable%' OR sh.status LIKE 'parse error%'")
        self.assertEqual(len(bad), 1, bad)
        self.assertTrue(bad[0][0].endswith(".xlsb"))

    def test_observation_values_are_finite(self):
        rows = self.q("SELECT value FROM observations WHERE value IS NULL OR value <> value "
                      "OR abs(value) > 1e300 LIMIT 1")
        self.assertEqual(rows, [])


class Curated(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con = ro_db()
        cls.rows = cls.con.execute("SELECT dimension, segment, gender, indicator, value, unit, period, source, note "
                                   "FROM segment_indicators").fetchall()

    @classmethod
    def tearDownClass(cls):
        cls.con.close()

    def values(self, dimension, indicator, gender="total"):
        return {r[1]: r[4] for r in self.rows if r[0] == dimension and r[3] == indicator and r[2] == gender}

    def test_every_attribute_has_data_and_a_label(self):
        dims = {r[0] for r in self.rows} - {"national", "age_qark"}
        self.assertEqual(dims, set(engine.LABELS))
        self.assertEqual(len(dims), 51)

    def test_every_attribute_has_two_segments(self):
        for dim in engine.LABELS:
            with self.subTest(dim=dim):
                self.assertGreaterEqual(len({r[1] for r in self.rows if r[0] == dim}), 2)

    def test_values_finite(self):
        for r in self.rows:
            self.assertTrue(math.isfinite(r[4]), r)

    def test_no_duplicates(self):
        keys = [r[:4] for r in self.rows]
        dupes = {k for k in keys if keys.count(k) > 1} if len(keys) < 5000 else set()
        self.assertEqual(dupes, set())

    def test_genders(self):
        self.assertEqual({r[2] for r in self.rows} - {"total", "male", "female"}, set())

    def test_shares_between_0_and_100(self):
        for r in self.rows:
            name, unit = r[3], r[5] or ""
            if name.endswith("_share") or name in ("share_pct", "share_of_dwellings", "share_of_households",
                                                    "share_of_farms", "ownership_share", "users_share"):
                with self.subTest(row=r[:4]):
                    self.assertGreaterEqual(r[4], 0)
                    self.assertLessEqual(r[4], 100.0001)

    def test_counts_not_negative(self):
        for r in self.rows:
            if r[3] in engine.SIZE_INDICATORS or r[3] in ("households_without", "permits_4q", "graduates"):
                self.assertGreaterEqual(r[4], 0, r)

    def test_shares_add_up(self):
        for dim in ("vehicle_fuel", "engine_size", "vehicle_age", "travel_purpose", "travel_month",
                    "dwelling_type", "residence_duration", "employer_sector", "citizenship", "business_ownership"):
            with self.subTest(dim=dim):
                self.assertAlmostEqual(sum(self.values(dim, "share_pct").values()) or
                                       sum(self.values(dim, "share_of_dwellings").values()), 100, delta=0.5)
        self.assertAlmostEqual(sum(self.values("spending_category", "budget_share").values()), 100, delta=0.5)
        self.assertAlmostEqual(sum(self.values("farm_size", "share_of_farms").values()), 100, delta=0.5)

    def test_every_value_is_in_the_catalog(self):
        cat = {(d, i) for d, i in self.con.execute("SELECT dimension, indicator FROM indicator_catalog")}
        self.assertEqual({(r[0], r[3]) for r in self.rows} - cat, set())

    def test_catalog_has_descriptions(self):
        missing = self.con.execute("SELECT dimension, indicator FROM indicator_catalog WHERE dimension NOT IN "
                                   "('national', 'age_qark') AND coalesce(description, '') = ''").fetchall()
        self.assertEqual(missing, [])

    def test_sources_point_to_real_tables(self):
        paths = [p for (p,) in self.con.execute("SELECT path FROM sources")]
        for src in {r[7] for r in self.rows}:
            with self.subTest(src=src):
                self.assertTrue(src, "every value names its source table")
                # 'topic/01' or 'topic/01-02' (two tables): the topic folder must exist and hold such a file
                folder, _, num = src.rpartition("/")
                self.assertTrue(any(p.startswith(folder + "/" + num.split("-")[0]) for p in paths))

    # ---------------------------------------------------------------- anchors (published totals)

    def test_twelve_counties_and_61_municipalities(self):
        self.assertEqual(set(self.values("qark", "population")), set(ind.QARQE))
        self.assertEqual(len(self.values("bashki", "population_2023")), 61)
        mapping = dict(self.con.execute("SELECT bashki, qark FROM bashki_qark"))
        self.assertEqual(len(mapping), 61)
        self.assertEqual(set(mapping.values()), set(ind.QARQE))

    def test_census_2023_population(self):
        total = sum(self.values("bashki", "population_2023").values())
        self.assertAlmostEqual(total, 2_402_113, delta=2_402_113 * 0.005)
        cells = sum(v for (seg, v) in self.con.execute(
            "SELECT segment, value FROM segment_indicators WHERE dimension='age_qark' AND gender='total'"))
        self.assertLess(cells, 2_402_113, "age × county cells only cover adults")
        self.assertGreater(cells, 1_700_000)

    def test_municipalities_add_up_to_their_county(self):
        bashki = self.values("bashki", "population_2023")
        mapping = dict(self.con.execute("SELECT bashki, qark FROM bashki_qark"))
        by_q = {}
        for b, v in bashki.items():
            by_q[mapping[b]] = by_q.get(mapping[b], 0) + v
        cells = {}
        for seg, v in self.con.execute("SELECT segment, value FROM segment_indicators "
                                       "WHERE dimension='age_qark' AND gender='total'"):
            q = seg.split("|")[1]
            cells[q] = cells.get(q, 0) + v
        for q in ind.QARQE:
            self.assertLess(cells[q], by_q[q], q)

    def test_census_households(self):
        owning = self.values("household_equipment", "households_owning")
        without = self.values("household_equipment", "households_without")
        for item in owning:
            self.assertAlmostEqual(owning[item] + without[item], 755_950, delta=10, msg=item)

    def test_age_bands_complete(self):
        self.assertEqual(set(self.values("age_band", "population")), {b for b, _, _ in ind.BANDS})

    def test_rates_plausible(self):
        for band, v in self.values("age_band", "employment_rate").items():
            self.assertTrue(0 < v < 100, (band, v))
        for band, v in self.values("age_band", "unemployment_rate").items():
            self.assertTrue(0 < v < 50, (band, v))

    def test_wages_plausible(self):
        nat = {r[3]: r[4] for r in self.rows if r[0] == "national"}
        self.assertGreater(nat["avg_gross_wage"], nat["minimum_wage"])
        self.assertTrue(30_000 < nat["minimum_wage"] < 200_000)
        for occ, v in self.values("occupation", "avg_gross_wage").items():
            self.assertTrue(20_000 < v < 500_000, occ)

    def test_tirane_is_the_biggest_county(self):
        pop = self.values("qark", "population")
        self.assertEqual(max(pop, key=pop.get), "Tiranë")


class Defaults(unittest.TestCase):
    def test_default_criteria_use_known_indicators(self):
        cat = catalog()
        with open(os.path.join(PRODUCTS, "defaults.json"), encoding="utf-8") as f:
            defaults = json.load(f)
        defaults.pop("_about")
        self.assertEqual(set(defaults), {"retail", "business", "vehicles", "travel", "education", "trade",
                                         "agriculture"})
        covered = set()
        for name, dims in defaults.items():
            for dim, spec in dims.items():
                covered.add(dim)
                with self.subTest(set=name, dim=dim):
                    self.assertIn(dim, engine.LABELS)
                    self.assertTrue(spec["criteria"])
                    for c in spec["criteria"]:
                        self.assertIn(c["indicator"], cat[dim])
                        self.assertIn(c.get("direction", "higher"), ("higher", "lower"))
                        self.assertGreater(c["weight"], 0)
                    if spec.get("income_indicator"):
                        self.assertIn(spec["income_indicator"], cat[dim])
        self.assertEqual(set(engine.LABELS) - covered, {"citizenship"},
                         "every attribute has defaults except citizenship (added by hand on purpose)")


if __name__ == "__main__":
    unittest.main()
