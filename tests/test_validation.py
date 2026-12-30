"""web/validation.py: every field of a profile is checked; anything unknown is dropped or refused."""
import copy
import unittest

from helpers import catalog, load_product, product_files
from validation import clean_gender, clean_profile

SETS = ("retail", "business", "vehicles", "travel", "education", "trade", "agriculture")


class Validation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat = catalog()
        cls.base = load_product("car_loan")

    def clean(self, p):
        return clean_profile(p, self.cat, SETS)

    def bad(self, change, message=None):
        p = copy.deepcopy(self.base)
        change(p)
        with self.assertRaises(ValueError) as cm:
            self.clean(p)
        if message:
            self.assertIn(message, str(cm.exception))
        return str(cm.exception)

    # ---------------------------------------------------------------- accepted
    def test_every_product_file_is_valid(self):
        for f in product_files():
            with self.subTest(product=f):
                p = load_product(f)
                out = self.clean(p)
                self.assertEqual(out["id"] + ".json", f, "the id matches the file name")

    def test_clean_is_idempotent_and_a_copy(self):
        out = self.clean(self.base)
        self.assertEqual(self.clean(out), out)
        out["dimensions"]["qark"]["criteria"][0]["weight"] = 99
        self.assertNotEqual(self.base["dimensions"]["qark"]["criteria"][0]["weight"], 99)

    def test_unknown_keys_are_dropped(self):
        p = copy.deepcopy(self.base)
        p["evil"] = "<script>"
        p["loan"]["extra"] = 1
        p["dimensions"]["qark"]["from_defaults"] = "retail"
        p["dimensions"]["qark"]["criteria"][0]["onclick"] = "x"
        out = self.clean(p)
        self.assertNotIn("evil", out)
        self.assertNotIn("extra", out["loan"])
        self.assertNotIn("from_defaults", out["dimensions"]["qark"])
        self.assertNotIn("onclick", out["dimensions"]["qark"]["criteria"][0])

    def test_minimal_profile(self):
        out = clean_profile({"id": "ab", "name": "x"}, self.cat, SETS)
        self.assertEqual(out, {"id": "ab", "name": "x", "description": "", "eligibility": {"age_min": 18},
                               "defaults": [], "dimensions": {}})

    def test_ints_and_whitespace(self):
        p = copy.deepcopy(self.base)
        p["name"] = "  Kredi  "
        p["loan"]["term_months"] = 60.0
        out = self.clean(p)
        self.assertEqual(out["name"], "Kredi")
        self.assertIsInstance(out["loan"]["term_months"], int)

    def test_duplicates_removed(self):
        p = copy.deepcopy(self.base)
        p["defaults"] = ["retail", "retail"]
        p["dimensions"]["qark"]["exclude"] = ["Berat", "Berat"]
        out = self.clean(p)
        self.assertEqual(out["defaults"], ["retail"])
        self.assertEqual(out["dimensions"]["qark"]["exclude"], ["Berat"])

    def test_every_attribute_and_indicator_is_accepted(self):
        p = {"id": "all", "name": "All", "dimensions": {
            d: {"criteria": [{"indicator": i, "weight": 1} for i in sorted(inds)][:40]} for d, inds in self.cat.items()}}
        self.assertEqual(len(clean_profile(p, self.cat, SETS)["dimensions"]), 51)

    # ---------------------------------------------------------------- refused
    def test_ids(self):
        for bad_id in ("", "a", "A_B", "../x", "x y", "x" * 41, "defaults", None, 5, "ç"):
            with self.subTest(id=bad_id):
                self.bad(lambda p: p.update(id=bad_id))

    def test_names_and_text(self):
        self.bad(lambda p: p.update(name=""), "Name is required")
        self.bad(lambda p: p.update(name="   "), "Name is required")
        self.bad(lambda p: p.update(name="x" * 121), "longer than 120")
        self.bad(lambda p: p.update(name="a\nb"), "single line")
        self.bad(lambda p: p.update(name="a\x00b"), "control characters")
        self.bad(lambda p: p.update(name=["x"]), "must be text")
        self.bad(lambda p: p.update(description="x" * 2001), "longer than 2000")

    def test_numbers(self):
        cases = [("amount", 0), ("amount", -5), ("amount", 1e13), ("amount", True), ("amount", "1000"),
                 ("amount", float("nan")), ("amount", float("inf")), ("amount", None),
                 ("term_months", 0), ("term_months", 601), ("term_months", 12.5),
                 ("down_payment_pct", 100), ("down_payment_pct", -1), ("annual_rate_pct", 101),
                 ("max_payment_to_income_pct", 0), ("max_payment_to_income_pct", 150)]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                self.bad(lambda p: p["loan"].update({key: value}))

    def test_eligibility(self):
        self.bad(lambda p: p["eligibility"].update(age_min=5))
        self.bad(lambda p: p["eligibility"].update(age_min="21"))
        self.bad(lambda p: p["eligibility"].update(age_max_at_maturity=200))
        self.bad(lambda p: p.update(eligibility=[1]), "must be an object")

    def test_structure(self):
        self.bad(lambda p: p.update(loan="big"), "must be an object")
        self.bad(lambda p: p.update(dimensions=[]), "must be an object")
        self.bad(lambda p: p.update(defaults="retail"), "must be a list")
        self.bad(lambda p: p.update(defaults=["evil"]), "defaults may only contain")
        self.bad(lambda p: p.update(skip_dimensions=["nope"]), "unknown attribute")
        with self.assertRaises(ValueError):
            clean_profile("not a dict", self.cat, SETS)
        with self.assertRaises(ValueError):
            clean_profile(None, self.cat, SETS)

    def test_dimensions(self):
        self.bad(lambda p: p["dimensions"].update({"'; DROP TABLE x;--": {"criteria": []}}), "unknown attribute")
        self.bad(lambda p: p["dimensions"].update(national={"criteria": []}), "unknown attribute")
        crit = lambda **kw: {"criteria": [dict({"indicator": "population", "weight": 1}, **kw)]}  # noqa: E731
        self.bad(lambda p: p["dimensions"].update(qark=crit(indicator="nope")), "unknown indicator")
        self.bad(lambda p: p["dimensions"].update(qark=crit(indicator="employment_rate")), "unknown indicator")
        self.bad(lambda p: p["dimensions"].update(qark=crit(weight=11)))
        self.bad(lambda p: p["dimensions"].update(qark=crit(weight=-1)))
        self.bad(lambda p: p["dimensions"].update(qark=crit(direction="up")), "higher or lower")
        self.bad(lambda p: p["dimensions"].update(qark=crit(why="x" * 301)))
        self.bad(lambda p: p["dimensions"].update(qark={"criteria": [{"indicator": "population", "weight": 1}] * 41}),
                 "more than 40")
        self.bad(lambda p: p["dimensions"].update(qark=dict(crit(), income_indicator="nope")))
        self.bad(lambda p: p["dimensions"].update(qark=dict(crit(), weight_in_joint='0.5"><script>')),
                 "must be a number")
        self.bad(lambda p: p["dimensions"].update(qark=dict(crit(), prefer={"Berat": 101})))
        self.bad(lambda p: p["dimensions"].update(qark=dict(crit(), prefer={"": 5})))
        self.bad(lambda p: p["dimensions"].update(qark=dict(crit(), prefer=["Berat"])), "must be an object")
        self.bad(lambda p: p["dimensions"].update(qark=dict(crit(), exclude=[1])), "must be text")
        self.bad(lambda p: p["dimensions"].update(qark=dict(crit(), exclude=["x"] * 301)))

    def test_gender(self):
        for g in ("total", "male", "female"):
            self.assertEqual(clean_gender(g), g)
        for g in ("Female", "", None, "../x", 1):
            with self.subTest(g=g), self.assertRaises(ValueError):
                clean_gender(g)


if __name__ == "__main__":
    unittest.main()
