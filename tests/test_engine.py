"""test_product.py: payment maths, scoring, profiles, saved runs, reports, caching and the CLI."""
import copy
import json
import math
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from helpers import ROOT, TempDirs, fixture_db, load_product, product_files
import test_product as engine

PY = sys.executable


def annuity(principal, annual_pct, months):
    r = annual_pct / 1200
    return principal / months if r == 0 else principal * r * (1 + r) ** months / ((1 + r) ** months - 1)


class Payment(unittest.TestCase):
    def test_known_value(self):
        loan = {"amount": 1_500_000, "down_payment_pct": 20, "annual_rate_pct": 7.5, "term_months": 60}
        self.assertAlmostEqual(engine.monthly_payment(loan), annuity(1_200_000, 7.5, 60), places=6)
        self.assertAlmostEqual(engine.monthly_payment(loan), 24_045.6, delta=0.5)

    def test_zero_rate_and_no_down_payment(self):
        self.assertAlmostEqual(engine.monthly_payment({"amount": 120_000, "annual_rate_pct": 0, "term_months": 12}),
                               10_000)

    def test_no_loan(self):
        self.assertIsNone(engine.monthly_payment(None))
        self.assertIsNone(engine.monthly_payment({}))

    def test_payment_grows_with_rate_and_falls_with_term(self):
        base = {"amount": 1e6, "annual_rate_pct": 5, "term_months": 60}
        self.assertGreater(engine.monthly_payment(dict(base, annual_rate_pct=9)), engine.monthly_payment(base))
        self.assertLess(engine.monthly_payment(dict(base, term_months=120)), engine.monthly_payment(base))


class Eligibility(unittest.TestCase):
    def test_fraction(self):
        self.assertAlmostEqual(engine.eligible_fraction(18, 24, 21, 65), 4 / 7)
        self.assertEqual(engine.eligible_fraction(25, 34, 21, 65), 1)
        self.assertEqual(engine.eligible_fraction(75, 99, 21, 65), 0)
        self.assertAlmostEqual(engine.eligible_fraction(75, 99, 21, 80), 6 / 10, msg="75+ is counted to 84")


class Scoring(unittest.TestCase):
    data = {"a": {"x": (10, "", "", ""), "y": (1, "", "", "")},
            "b": {"x": (20, "", "", ""), "y": (3, "", "", "")},
            "c": {"x": (30, "", "", "")}}

    def test_min_max_scaling(self):
        out = engine.score_dimension(self.data, [{"indicator": "x", "weight": 1}], ["a", "b", "c"])
        self.assertEqual({s: v[0] for s, v in out.items()}, {"a": 0, "b": 50, "c": 100})

    def test_lower_is_better(self):
        out = engine.score_dimension(self.data, [{"indicator": "x", "weight": 1, "direction": "lower"}], ["a", "c"])
        self.assertEqual((out["a"][0], out["c"][0]), (100, 0))

    def test_weights_and_coverage(self):
        crit = [{"indicator": "x", "weight": 3}, {"indicator": "y", "weight": 1}]
        out = engine.score_dimension(self.data, crit, ["a", "b", "c"])
        self.assertAlmostEqual(out["b"][0], (3 * 50 + 1 * 100) / 4)
        self.assertAlmostEqual(out["c"][1], 0.75, msg="c has data for 3 of the 4 weight units")
        self.assertEqual(out["c"][0], 100, "a missing indicator does not count as zero")

    def test_equal_values_score_50(self):
        data = {"a": {"x": (5, "", "", "")}, "b": {"x": (5, "", "", "")}}
        out = engine.score_dimension(data, [{"indicator": "x", "weight": 1}], ["a", "b"])
        self.assertEqual({v[0] for v in out.values()}, {50})

    def test_no_data_drops_segment(self):
        out = engine.score_dimension(self.data, [{"indicator": "nope", "weight": 1}], ["a"])
        self.assertEqual(out, {})

    def test_scores_stay_in_range(self):
        out = engine.score_dimension(self.data, [{"indicator": "x", "weight": 0.2}, {"indicator": "y", "weight": 5,
                                                                                    "direction": "lower"}], ["a", "b", "c"])
        for score, cov, _ in out.values():
            self.assertTrue(0 <= score <= 100 and 0 < cov <= 1)


class Profiles(unittest.TestCase):
    def test_resolve_dimensions(self):
        dims = engine.resolve_dimensions({"defaults": ["vehicles"], "dimensions": {"vehicle_fuel": {"criteria": []}},
                                          "skip_dimensions": ["vehicle_age"]})
        self.assertEqual(set(dims), {"vehicle_type", "vehicle_fuel", "engine_size"})
        self.assertEqual(dims["vehicle_fuel"], {"criteria": []}, "the profile wins over defaults")
        self.assertEqual(dims["vehicle_type"]["from_defaults"], "vehicles")

    def test_no_defaults(self):
        self.assertEqual(engine.resolve_dimensions({"dimensions": {}}), {})


class Runs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = {f: engine.run(load_product(f), save=False) for f in product_files()}

    def test_every_product_scores(self):
        for f, ctx in self.ctx.items():
            with self.subTest(product=f):
                self.assertTrue(ctx["results"])
                self.assertIsNone(ctx["run_id"])
                for dim, res in ctx["results"].items():
                    self.assertTrue(res["rows"], dim)
                    self.assertEqual([r["rank"] for r in res["rows"]], list(range(1, len(res["rows"]) + 1)))
                    scores = [r["score"] for r in res["rows"]]
                    self.assertEqual(scores, sorted(scores, reverse=True))
                    for r in res["rows"]:
                        self.assertTrue(0 <= r["score"] <= 100 and 0 < r["coverage"] <= 1, (dim, r))

    def test_expected_attribute_counts(self):
        counts = {f: len(c["results"]) for f, c in self.ctx.items()}
        self.assertEqual(counts["car_loan.json"], 33)
        self.assertEqual(counts["sme_loan.json"], 13)

    def test_car_loan_numbers(self):
        c = self.ctx["car_loan.json"]
        self.assertAlmostEqual(c["pay"], annuity(1_200_000, 7.5, 60), places=4)
        self.assertEqual((c["age_min"], c["age_max"]), (21, 65), "70 at maturity minus a 5-year term")
        self.assertNotIn("75+", {r["segment"] for r in c["results"]["age_band"]["rows"]})
        self.assertTrue(c["joint"])

    def test_mortgage_excludes_owners(self):
        c = self.ctx["mortgage.json"]
        tenure = {r["segment"]: r for r in c["results"]["housing_tenure"]["rows"]}
        self.assertNotIn("Owner", tenure)
        self.assertEqual(tenure["Tenant"]["rank"], 1, "tenants get a bonus and should come first")

    def test_eligible_population_matches_bands(self):
        c = self.ctx["car_loan.json"]
        self.assertAlmostEqual(c["eligible_pop"], sum(r["population"] for r in c["results"]["age_band"]["rows"]))
        self.assertGreater(c["eligible_pop"], 1_000_000)

    def test_joint_cells(self):
        c = self.ctx["car_loan.json"]
        ages = {r["segment"] for r in c["results"]["age_band"]["rows"]}
        self.assertEqual({j["age_band"] for j in c["joint"]}, ages)
        self.assertEqual(len({j["qark"] for j in c["joint"]}), 12)
        a = {r["segment"]: r["score"] for r in c["results"]["age_band"]["rows"]}
        q = {r["segment"]: r["score"] for r in c["results"]["qark"]["rows"]}
        for j in c["joint"]:
            self.assertAlmostEqual(j["score"], (a[j["age_band"]] + q[j["qark"]]) / 2)
        self.assertAlmostEqual(sum(j["population"] for j in c["joint"]), c["eligible_pop"],
                               delta=c["eligible_pop"] * 0.1)

    def test_affordability_flags(self):
        c = self.ctx["car_loan.json"]
        rows = c["results"]["age_band"]["rows"]
        self.assertTrue(all(r["pti"] is not None for r in rows))
        for r in rows:
            wage = c["results"]["age_band"]["data"][r["segment"]]["est_monthly_wage"][0]
            self.assertAlmostEqual(r["pti"], c["pay"] / wage * 100)

    def test_bonus_is_capped_and_exclude_works(self):
        p = load_product("car_loan")
        p = copy.deepcopy(p)
        spec = p["dimensions"]["qark"]
        last = min(self.ctx["car_loan.json"]["results"]["qark"]["rows"], key=lambda r: r["score"])["segment"]
        spec["prefer"] = {last: 500}
        spec["exclude"] = ["Tiranë"]
        ctx = engine.run(p, save=False)
        rows = {r["segment"]: r for r in ctx["results"]["qark"]["rows"]}
        self.assertNotIn("Tiranë", rows)
        self.assertEqual(rows[last]["score"], 100)
        self.assertNotIn("Tiranë", {j["qark"] for j in ctx["joint"]})

    def test_gender_filter(self):
        p = load_product("car_loan")
        f = engine.run(p, "female", save=False)
        self.assertNotIn("gender", f["results"], "a one-gender run does not rank genders")
        t = self.ctx["car_loan.json"]
        tw = {r["segment"]: r["parts"].get("employment_rate", (None,))[0] for r in t["results"]["age_band"]["rows"]}
        fw = {r["segment"]: r["parts"].get("employment_rate", (None,))[0] for r in f["results"]["age_band"]["rows"]}
        self.assertNotEqual(tw, fw, "women's employment rates differ from the total")

    def test_skip_and_eligibility_edges(self):
        p = copy.deepcopy(load_product("consumer_loan"))
        p["skip_dimensions"] = ["qark"]
        p["eligibility"] = {"age_min": 80}
        ctx = engine.run(p, save=False)
        self.assertNotIn("qark", ctx["results"])
        self.assertEqual(ctx["joint"], [], "no county scores, no joint table")
        self.assertEqual({r["segment"] for r in ctx["results"]["age_band"]["rows"]}, {"75+"})

    def test_not_a_loan(self):
        p = copy.deepcopy(load_product("consumer_loan"))
        del p["loan"]
        ctx = engine.run(p, save=False)
        self.assertIsNone(ctx["pay"])
        self.assertTrue(all(r["pti"] is None for res in ctx["results"].values() for r in res["rows"]))
        self.assertIn("# Product test", engine.report(ctx))

    def test_to_json(self):
        for f, ctx in self.ctx.items():
            with self.subTest(product=f):
                out = engine.to_json(ctx)
                text = json.dumps(out, allow_nan=False)
                self.assertLess(len(text), 300_000)
                d = out["dimensions"][0]
                self.assertEqual(set(d), {"id", "label", "spec", "size_indicator", "units", "periods", "notes",
                                          "rows", "excluded"})
                for dim in out["dimensions"]:
                    for r in dim["rows"]:
                        self.assertEqual(r["score"], round(r["score"], 2))

    def test_report(self):
        md = engine.report(self.ctx["car_loan.json"])
        for part in ("# Product test: Kredi për makinë", "## Best target", "## Top age × county cells",
                     "## Age group", "## Car fuel", "## How to read this", "24,046 ALL a month"):
            self.assertIn(part, md)
        import re
        self.assertIsNone(re.search(r"\b(nan|inf|None)\b", md), "no missing values leak into the report")


class Persistence(unittest.TestCase):
    def test_save_run(self):
        ctx = engine.run(load_product("car_loan"), save=False)
        con = sqlite3.connect(":memory:")
        run_id = engine.save_run(con, ctx)
        self.assertEqual(run_id, 1)
        (pid, gender, profile_json), = con.execute("SELECT product_id, gender, profile_json FROM product_tests")
        self.assertEqual((pid, gender), ("car_loan", "total"))
        self.assertEqual(json.loads(profile_json)["id"], "car_loan")
        n = con.execute("SELECT count(*) FROM product_test_results WHERE run_id=1").fetchone()[0]
        expected = sum(len(r["rows"]) for r in ctx["results"].values()) + len(ctx["joint"])
        self.assertEqual(n, expected)
        self.assertEqual(engine.save_run(con, ctx), 2)

    def test_run_with_save_uses_engine_db(self):
        with TempDirs() as t:
            ctx = engine.run(load_product("car_loan"), save=True)
            self.assertEqual(ctx["run_id"], 1)
            with sqlite3.connect(t.db) as con:
                self.assertEqual(con.execute("SELECT count(*) FROM product_tests").fetchone()[0], 1)


class Cache(unittest.TestCase):
    def test_reloads_when_database_changes(self):
        with TempDirs() as t:
            before = engine.load_indicators("qark", "total")["Berat"]["population"][0]
            self.assertIs(engine.indicator_rows(), engine.indicator_rows(), "cached between runs")
            with sqlite3.connect(t.db) as con:
                con.execute("UPDATE segment_indicators SET value = 1 WHERE dimension='qark' AND segment='Berat' "
                            "AND indicator='population'")
            os.utime(t.db, ns=(time.time_ns(), time.time_ns() + 10**9))
            self.assertEqual(engine.load_indicators("qark", "total")["Berat"]["population"][0], 1)
            self.assertNotEqual(before, 1)

    def test_load_indicators_returns_fresh_dicts(self):
        a = engine.load_indicators("age_band", "total")
        a["18-24"]["population"] = None
        self.assertIsNotNone(engine.load_indicators("age_band", "total")["18-24"]["population"])

    def test_gender_fallback(self):
        f = engine.load_indicators("qark", "female")
        self.assertIn("population", f["Berat"], "indicators without a gender split fall back to the total")

    def test_cached_run_is_fast(self):
        p = load_product("car_loan")
        engine.run(p, save=False)
        t = time.perf_counter()
        for _ in range(20):
            engine.to_json(engine.run(p, save=False))
        self.assertLess((time.perf_counter() - t) / 20, 0.05, "a full rescore should take well under 50 ms")


class CommandLine(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.env = dict(os.environ, INSTAT_DB=fixture_db(os.path.join(self.dir.name, "t.db")),
                        INSTAT_REPORTS=os.path.join(self.dir.name, "reports"))

    def tearDown(self):
        self.dir.cleanup()

    def cli(self, *args):
        return subprocess.run([PY, os.path.join(ROOT, "test_product.py"), *args], env=self.env, cwd=ROOT,
                              capture_output=True, text=True, timeout=120)

    def test_run_writes_report_and_run(self):
        r = self.cli("products/car_loan.json", "--gender", "female", "--top", "3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("# Product test", r.stdout)
        reports = os.listdir(self.env["INSTAT_REPORTS"])
        self.assertEqual(len(reports), 1)
        self.assertTrue(reports[0].startswith("car_loan_female_"))
        with sqlite3.connect(self.env["INSTAT_DB"]) as con:
            self.assertEqual(con.execute("SELECT gender FROM product_tests").fetchall(), [("female",)])

    def test_list(self):
        r = self.cli("--list")
        self.assertEqual(r.returncode, 0, r.stderr)
        for label in engine.LABELS.values():
            self.assertIn(label, r.stdout)

    def test_bad_arguments(self):
        self.assertNotEqual(self.cli("--gender", "other", "products/car_loan.json").returncode, 0)
        self.assertNotEqual(self.cli("missing.json").returncode, 0)


if __name__ == "__main__":
    unittest.main()
