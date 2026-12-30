"""Test a bank product against INSTAT data and rank the best customer segments.

Usage:
    .venv/bin/python test_product.py products/car_loan.json
    .venv/bin/python test_product.py products/car_loan.json --gender female --top 15

A product profile (JSON) says who may take the product (eligibility), what the
loan looks like (amount, rate, term) and, per dimension, which indicators make
a segment attractive and how much each one counts. See products/README.md.

Every segment of a dimension (each age band, each county, ...) gets a 0-100
score: each indicator is rescaled so the best segment gets 100 and the worst 0
(reversed when "direction" is "lower"), then the weighted average is taken.
Scores compare segments with each other; they are not probabilities.

Results are printed, written to reports/<product>_<date>.md, and stored in the
product_tests / product_test_results tables of db/instat.db.
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import sqlite3
import sys
import threading

ROOT = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("INSTAT_DB") or os.path.join(ROOT, "db", "instat.db")
REPORTS = os.environ.get("INSTAT_REPORTS") or os.path.join(ROOT, "reports")
DEFAULTS = os.path.join(ROOT, "products", "defaults.json")
sys.path.insert(0, os.path.join(ROOT, "pipeline"))
from indicators import BANDS  # noqa: E402

RESULTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS product_tests (
    run_id INTEGER PRIMARY KEY, product_id TEXT, product_name TEXT, run_at TEXT,
    gender TEXT, profile_json TEXT, monthly_payment REAL, eligible_population REAL
);
CREATE TABLE IF NOT EXISTS product_test_results (
    run_id INTEGER REFERENCES product_tests(run_id), dimension TEXT, segment TEXT,
    score REAL, rank INTEGER, coverage REAL, population REAL,
    payment_to_income_pct REAL, details_json TEXT
);
"""


# --------------------------------------------------------------------------- data access
#
# segment_indicators is small (~2,500 rows), so it is read once into memory and
# reread only when the database file changes (after a rebuild). A run then
# touches no disk at all.

_lock = threading.Lock()
_cache = {"key": None}


def _file_key(path):
    st = os.stat(path)
    return st.st_mtime_ns, st.st_size


def indicator_rows():
    """{dimension: [(segment, gender, indicator, value, unit, period, note), ...]}, cached."""
    key = _file_key(DB)
    if _cache["key"] != key:
        with _lock:
            if _cache["key"] != key:
                con = sqlite3.connect(pathlib.Path(DB).as_uri() + "?mode=ro", uri=True)
                rows = {}
                for dim, *rest in con.execute(
                        "SELECT dimension, segment, gender, indicator, value, unit, period, note "
                        "FROM segment_indicators ORDER BY rowid"):
                    rows.setdefault(dim, []).append(tuple(rest))
                con.close()
                _cache.update(key=key, rows=rows)
    return _cache["rows"]


def load_defaults():
    """products/defaults.json, cached until the file changes."""
    key = _file_key(DEFAULTS)
    if _cache.get("defaults_key") != key:
        with open(DEFAULTS, encoding="utf-8") as f:
            data = json.load(f)
        data.pop("_about", None)
        _cache.update(defaults_key=key, defaults=data)
    return _cache["defaults"]


def load_indicators(dimension, gender):
    """{segment: {indicator: (value, unit, period, note)}}; falls back to 'total' gender.

    Returns fresh dicts, so callers may change them."""
    out = {}
    for seg, g, ind, val, unit, period, note in indicator_rows().get(dimension, ()):
        if dimension == "gender":  # segments are the genders themselves
            if seg != g:
                continue
        elif g not in (gender, "total"):
            continue
        cur = out.setdefault(seg, {})
        if g == gender or ind not in cur or dimension == "gender":
            cur[ind] = (val, unit, period, note)
    return out


def national(indicator):
    for seg, g, ind, val, unit, period, note in indicator_rows().get("national", ()):
        if ind == indicator:
            return val, period
    return None, None


# --------------------------------------------------------------------------- scoring

def monthly_payment(loan):
    if not loan:
        return None
    principal = loan["amount"] * (1 - loan.get("down_payment_pct", 0) / 100)
    n = loan["term_months"]
    r = loan["annual_rate_pct"] / 100 / 12
    return principal / n if r == 0 else principal * r / (1 - (1 + r) ** -n)


def eligible_fraction(band_lo, band_hi, age_min, age_max):
    hi = min(band_hi, 84)
    ov = max(0, min(hi, age_max) - max(band_lo, age_min) + 1)
    return ov / (hi - band_lo + 1)


def score_dimension(data, criteria, segments):
    """Return {segment: (score, coverage, {indicator: (value, subscore)})}."""
    scores = {}
    ranges = {}
    for c in criteria:
        vals = [data[s][c["indicator"]][0] for s in segments if c["indicator"] in data.get(s, {})]
        if vals:
            ranges[c["indicator"]] = (min(vals), max(vals))
    total_w = sum(abs(c["weight"]) for c in criteria)
    for s in segments:
        num = den = 0.0
        parts = {}
        for c in criteria:
            ind = c["indicator"]
            if ind not in data.get(s, {}) or ind not in ranges:
                continue
            v = data[s][ind][0]
            lo, hi = ranges[ind]
            sub = 50.0 if hi == lo else (v - lo) / (hi - lo) * 100
            if c.get("direction", "higher") == "lower":
                sub = 100 - sub
            num += c["weight"] * sub
            den += c["weight"]
            parts[ind] = (v, sub)
        if den:
            scores[s] = (num / den, min(1.0, den / total_w), parts)  # min(): float sums can land on 1.0000000000000002
    return scores


SIZE_INDICATORS = ["population", "population_2023", "population_15_plus", "people_15_plus", "households",
                   "families", "pensioners", "residence_permits", "active_units", "enterprises", "born_here_total",
                   "households_2011", "population_2011", "dwellings", "occupied_dwellings", "households_owning",
                   "vehicles", "cars", "permits_4q", "trips", "arrivals", "enrolled", "students",
                   "insured_employees", "exports_mln_all", "farms", "farm_managers", "residents"]


def resolve_dimensions(profile):
    """Profile dimensions first, then any dimension from the listed default sets it doesn't define."""
    dims = dict(profile.get("dimensions", {}))
    sets = profile.get("defaults", [])
    if sets:
        defaults = load_defaults()
        for name in sets:
            for dim, spec in defaults[name].items():
                dims.setdefault(dim, dict(spec, from_defaults=name))
    for dim in profile.get("skip_dimensions", []):
        dims.pop(dim, None)
    return dims


def run(profile, gender="total", top=10, save=True):
    """Score a profile. With save=False nothing is written (used by the web app while editing)."""
    elig = profile.get("eligibility", {})
    loan = profile.get("loan")
    pay = monthly_payment(loan)
    term_years = (loan["term_months"] / 12) if loan else 0
    age_min = elig.get("age_min", 18)
    age_max = min(elig.get("age_max", 99),
                  elig.get("age_max_at_maturity", 999) - int(term_years + 0.999))
    max_pti = (loan or {}).get("max_payment_to_income_pct")

    results = {}
    dims = resolve_dimensions(profile)
    for dim, spec in dims.items():
        if dim == "gender" and gender != "total":
            continue  # the run is already limited to one gender
        data = load_indicators(dim, gender)
        if not data:
            print(f"note: no data for dimension '{dim}', skipped", file=sys.stderr)
            continue
        excluded = set(spec.get("exclude", []))
        segments = [s for s in data if s not in excluded]
        frac = {}
        if dim == "age_band":
            for name, lo, hi in BANDS:
                f = eligible_fraction(lo, hi, age_min, age_max)
                if f > 0 and name in data:
                    frac[name] = f
            segments = [s for s in segments if s in frac]
            # only the eligible part of a band counts toward market size
            for s in segments:
                if "population" in data[s]:
                    v, unit, period, note = data[s]["population"]
                    data[s]["population"] = (v * frac[s], unit, period, note)
        elif dim == "gender":
            segments = [s for s in segments if s in ("male", "female")]
        scored = score_dimension(data, spec["criteria"], segments)
        prefer = spec.get("prefer", {})
        size_ind = spec.get("size_indicator") or next(
            (i for i in SIZE_INDICATORS if any(i in data[s] for s in segments)), None)
        rows = []
        for s, (sc, cov, parts) in scored.items():
            bonus = prefer.get(s, 0)
            sc = max(0.0, min(100.0, sc + bonus))
            pop = data[s].get(size_ind, (None,))[0] if size_ind else None
            income_ind = spec.get("income_indicator")
            pti = None
            if pay and income_ind and income_ind in data[s] and data[s][income_ind][0]:
                pti = pay / data[s][income_ind][0] * 100
            rows.append({"segment": s, "score": sc, "coverage": cov, "parts": parts, "bonus": bonus,
                         "population": pop, "pti": pti, "eligible_fraction": frac.get(s)})
        rows.sort(key=lambda r: -r["score"])
        for i, r in enumerate(rows, 1):
            r["rank"] = i
        results[dim] = {"spec": spec, "rows": rows, "data": data, "size_indicator": size_ind}

    # joint age x county cells: weighted mix of the two scores, sized with Census 2023
    joint = []
    if "age_band" in results and "qark" in results:
        wa = dims["age_band"].get("weight_in_joint", 0.5)
        wq = dims["qark"].get("weight_in_joint", 0.5)
        a_sc = {r["segment"]: r["score"] for r in results["age_band"]["rows"]}
        q_sc = {r["segment"]: r["score"] for r in results["qark"]["rows"]}
        cells = load_indicators("age_qark", gender)
        for seg, inds in cells.items():
            band, q = seg.split("|")
            if band in a_sc and q in q_sc:
                lo, hi = next((b[1], b[2]) for b in BANDS if b[0] == band)
                pop = inds["population_2023"][0] * eligible_fraction(lo, hi, age_min, age_max)
                joint.append({"age_band": band, "qark": q, "population": pop,
                              "score": (wa * a_sc[band] + wq * q_sc[q]) / (wa + wq)})
        joint.sort(key=lambda r: -r["score"])

    eligible_pop = sum(r["population"] or 0 for r in results.get("age_band", {}).get("rows", []))

    ctx = {"profile": profile, "gender": gender, "pay": pay, "age_min": age_min, "age_max": age_max,
           "max_pti": max_pti, "results": results, "joint": joint, "eligible_pop": eligible_pop,
           "run_id": None, "top": top,
           "wage": national("avg_gross_wage"), "hh": national("household_consumption")}
    if save:
        con = sqlite3.connect(DB, timeout=10)
        try:
            ctx["run_id"] = save_run(con, ctx)
        finally:
            con.close()
    return ctx


def save_run(con, ctx):
    """Store a scored run in product_tests / product_test_results and return its run_id."""
    con.executescript(RESULTS_SCHEMA)
    profile, gender, pay = ctx["profile"], ctx["gender"], ctx["pay"]
    results, joint, eligible_pop = ctx["results"], ctx["joint"], ctx["eligible_pop"]
    cur = con.execute(
        "INSERT INTO product_tests(product_id, product_name, run_at, gender, profile_json, monthly_payment, "
        "eligible_population) VALUES (?,?,?,?,?,?,?)",
        (profile["id"], profile["name"], dt.datetime.now().isoformat(timespec="seconds"), gender,
         json.dumps(profile, ensure_ascii=False), pay, eligible_pop))
    run_id = cur.lastrowid
    for dim, res in results.items():
        con.executemany(
            "INSERT INTO product_test_results VALUES (?,?,?,?,?,?,?,?,?)",
            [(run_id, dim, r["segment"], round(r["score"], 2), r["rank"], round(r["coverage"], 2),
              r["population"], r["pti"],
              json.dumps({k: {"value": v, "subscore": round(s, 1)} for k, (v, s) in r["parts"].items()},
                         ensure_ascii=False))
             for r in res["rows"]])
    con.executemany(
        "INSERT INTO product_test_results VALUES (?,?,?,?,?,?,?,?,?)",
        [(run_id, "age_qark", f"{r['age_band']}|{r['qark']}", round(r["score"], 2), i, 1.0, r["population"],
          None, None) for i, r in enumerate(joint, 1)])
    con.commit()
    return run_id


def _r(v, nd=2):
    return None if v is None else round(v, nd)


def to_json(ctx):
    """Plain-JSON view of a scored run, for the web app (rounded to keep the payload small)."""
    out = {k: ctx[k] for k in ("gender", "age_min", "age_max", "max_pti", "run_id")}
    out["pay"] = _r(ctx["pay"])
    out["eligible_pop"] = _r(ctx["eligible_pop"], 0)
    out["wage"] = ctx["wage"][0]
    out["joint"] = [{"age_band": c["age_band"], "qark": c["qark"], "score": _r(c["score"]),
                     "population": _r(c["population"], 0)} for c in ctx["joint"]]
    out["dimensions"] = []
    for dim, res in ctx["results"].items():
        units = {}
        notes = {}
        periods = {}
        for seg in res["data"].values():
            for ind, (_, unit, period, note) in seg.items():
                units.setdefault(ind, unit)
                if period not in (None, "None") and periods.get(ind) in (None, "None"):
                    periods[ind] = period
                if note:
                    notes.setdefault(ind, note)
        used = {c["indicator"] for c in res["spec"]["criteria"]} | {res["size_indicator"]}
        out["dimensions"].append({
            "id": dim, "label": LABELS.get(dim, dim), "spec": res["spec"],
            "size_indicator": res["size_indicator"],
            "units": {k: v for k, v in units.items() if k in used},
            "periods": {k: v for k, v in periods.items() if k in used},
            "notes": {k: v for k, v in notes.items() if k in used},
            "rows": [{"segment": r["segment"], "rank": r["rank"], "score": _r(r["score"]),
                      "coverage": _r(r["coverage"], 3), "bonus": r["bonus"],
                      "population": _r(r["population"], 0), "pti": _r(r["pti"], 1),
                      "parts": {k: {"value": _r(v, 4), "subscore": _r(sc, 1)} for k, (v, sc) in r["parts"].items()}}
                     for r in res["rows"]],
            "excluded": res["spec"].get("exclude", []),
        })
    return out


# --------------------------------------------------------------------------- reporting

LABELS = {
    "age_band": "Age group", "qark": "County (qark)", "bashki": "Municipality (bashki)", "gender": "Gender",
    "education_level": "Education level", "occupation": "Occupation", "economic_activity": "Sector of work",
    "employment_status": "Employment status", "pension_type": "Pension type", "marital_status": "Marital status",
    "family_type": "Family type", "children_count": "Number of children", "household_size": "Household size",
    "household_type": "Household type (spending survey)", "housing_tenure": "Home ownership",
    "origin": "County of birth", "foreign_residents": "Foreign residents (continent)",
    "residence_reason": "Foreign residents (reason for permit)", "business_sector": "Business sector (NACE)",
    "business_group": "Business activity group", "enterprise_size": "Company size", "legal_form": "Legal form",
    "area_type": "Urban or rural", "nuts2_region": "Statistical region (NUTS 2)", "dwelling_type": "Dwelling type",
    "dwelling_size": "Dwelling floor space", "dwelling_age": "Dwelling construction period",
    "heating_type": "Main heating", "household_equipment": "Household equipment",
    "vehicle_type": "Vehicle type", "vehicle_fuel": "Car fuel", "engine_size": "Car engine size",
    "vehicle_age": "Car age", "building_type": "New building type (permits)",
    "spending_category": "Spending category", "travel_purpose": "Trip purpose (residents)",
    "travel_month": "Travel month (residents)", "visitor_origin": "Foreign visitors (origin)",
    "visitor_purpose": "Foreign visitors (purpose)", "school_level": "School level",
    "field_of_study": "Field of study", "university": "Public university", "employer_sector": "Employer sector",
    "business_ownership": "Business ownership", "trade_partner": "Trade partner country",
    "trade_product": "Traded product group", "farm_size": "Farm size", "farm_manager_age": "Farm manager age",
    "citizenship": "Citizenship", "residence_duration": "Residence permit length",
    "internet_device": "Device used online",
}


def fmt(v, unit=""):
    if v is None:
        return "–"
    if abs(v) >= 1000:
        return f"{v:,.0f}"
    return f"{v:.1f}"


def report(ctx):
    p, out = ctx["profile"], []
    w = out.append
    w(f"# Product test: {p['name']}")
    w("")
    w(f"Run {ctx['run_id'] or '(not saved)'} · {dt.date.today().isoformat()} · gender filter: {ctx['gender']}")
    if p.get("description"):
        w("")
        w(p["description"])
    w("")
    loan = p.get("loan")
    if loan:
        w(f"**Loan tested:** {loan['amount']:,.0f} ALL, {loan.get('down_payment_pct', 0):.0f}% down payment, "
          f"{loan['annual_rate_pct']}% a year over {loan['term_months']} months → "
          f"**{ctx['pay']:,.0f} ALL a month**.")
        wage, wp = ctx["wage"]
        if wage and "age_band" in ctx["results"]:
            w(f"That is {ctx['pay'] / wage * 100:.0f}% of the national average gross wage "
              f"({wage:,.0f} ALL, {wp}).")
    if "age_band" in ctx["results"]:
        w(f"**Eligible ages:** {ctx['age_min']}–{ctx['age_max']} at signing. "
          f"**Eligible residents:** about {ctx['eligible_pop']:,.0f}.")
    w("")

    # headline
    w("## Best target")
    w("")
    for dim, res in ctx["results"].items():
        if res["rows"]:
            best = res["rows"][0]
            why = sorted(best["parts"].items(), key=lambda kv: -kv[1][1] * next(
                c["weight"] for c in res["spec"]["criteria"] if c["indicator"] == kv[0]))[:2]
            reasons = ", ".join(_reason(res, k, v) for k, (v, _) in why)
            w(f"- **{LABELS.get(dim, dim)}: {best['segment']}** (score {best['score']:.0f}) — {reasons}")
    if ctx["joint"]:
        j = ctx["joint"][0]
        w(f"- **Best age × county cell: {j['age_band']} in {j['qark']}** "
          f"(score {j['score']:.0f}, about {j['population']:,.0f} eligible residents)")
    w("")

    if ctx["joint"]:
        w("## Top age × county cells")
        w("")
        w("| # | Age | County | Score | Eligible residents (Census 2023) |")
        w("|---|---|---|---|---|")
        for i, r in enumerate(ctx["joint"][:ctx["top"]], 1):
            w(f"| {i} | {r['age_band']} | {r['qark']} | {r['score']:.0f} | {r['population']:,.0f} |")
        w("")

    for dim, res in ctx["results"].items():
        rows = res["rows"]
        if not rows:
            continue
        crit = res["spec"]["criteria"]
        w(f"## {LABELS.get(dim, dim)}")
        w("")
        if res["spec"].get("from_defaults"):
            w(f"_Default criteria ({res['spec']['from_defaults']})._")
            w("")
        if res["spec"].get("exclude"):
            w("Excluded: " + ", ".join(res["spec"]["exclude"]))
            w("")
        w("Criteria: " + "; ".join(
            f"{c['indicator']} ({'↑' if c.get('direction', 'higher') == 'higher' else '↓'} "
            f"{c['weight']:g})" + (f" — {c['why']}" if c.get("why") else "") for c in crit))
        w("")
        show_pti = any(r["pti"] is not None for r in rows)
        show_cov = any(r["coverage"] < 0.999 for r in rows)
        show_bonus = any(r["bonus"] for r in rows)
        size_ind = res.get("size_indicator")
        head = ["#", "Segment", "Score"] + [c["indicator"] for c in crit]
        extra_size = size_ind and size_ind not in {c["indicator"] for c in crit} and any(r["population"] for r in rows)
        if extra_size:
            head.append(size_ind)
        if show_pti:
            head.append("payment / income")
        if show_bonus:
            head.append("bonus")
        if show_cov:
            head.append("data coverage")
        w("| " + " | ".join(head) + " |")
        w("|" + "---|" * len(head))
        for r in rows[:max(ctx["top"], 12)]:
            cells = [str(r["rank"]), r["segment"][:60], f"{r['score']:.0f}"]
            cells += [fmt(r["parts"].get(c["indicator"], (None,))[0]) for c in crit]
            if extra_size:
                cells.append(fmt(r["population"]))
            if show_pti:
                flag = ""
                if r["pti"] is not None and ctx["max_pti"] and r["pti"] > ctx["max_pti"]:
                    flag = " ⚠"
                cells.append(f"{r['pti']:.0f}%{flag}" if r["pti"] is not None else "–")
            if show_bonus:
                cells.append(f"{r['bonus']:+g}" if r["bonus"] else "")
            if show_cov:
                cells.append(f"{r['coverage'] * 100:.0f}%")
            w("| " + " | ".join(cells) + " |")
        notes = {(k, v[3]) for s in res["data"].values() for k, v in s.items() if v[3]}
        periods = {}
        for seg in res["data"].values():
            for k, v in seg.items():
                if k in {c["indicator"] for c in crit} and v[2] not in (None, "None"):
                    periods.setdefault(k, set()).add(str(v[2]))
        w("")
        w("Data periods: " + "; ".join(f"{c['indicator']}: {' / '.join(sorted(periods.get(c['indicator'], ['–'])))}"
                                        for c in crit))
        for k, n in sorted(notes):
            if k in {c["indicator"] for c in crit}:
                w(f"- {k}: {n}")
        if show_cov:
            w("- data coverage = share of the criteria weight this segment has data for; "
              "below 100% the score rests on fewer indicators.")
        if show_bonus:
            w("- bonus = points added by `prefer` in the profile.")
        if show_pti and ctx["max_pti"]:
            w(f"- payment / income = monthly payment over the segment's {res['spec']['income_indicator']}; "
              f"⚠ marks segments above the {ctx['max_pti']}% limit in the profile.")
        w("")

    w("## How to read this")
    w("")
    w("- Scores rank segments against each other (100 = best on every criterion in this dimension, 0 = worst). "
      "They are not approval or take-up probabilities.")
    w("- INSTAT publishes aggregates, not individuals, so each dimension is scored on its own; "
      "the age × county table combines the two scores and sizes each cell with Census 2023.")
    w("- Some INSTAT age groups are wider than the bands used here (for example employment only exists for "
      "15-29 and 30-64), so neighbouring bands can share a value. The notes under each table say where.")
    return "\n".join(out)


def _reason(res, ind, value):
    data_unit = next((s[ind][1] for s in res["data"].values() if ind in s), "")
    return f"{ind.replace('_', ' ')} {fmt(value)}{'' if data_unit in ('persons', '') else ' ' + data_unit}"


def list_catalog():
    con = sqlite3.connect(pathlib.Path(DB).as_uri() + "?mode=ro", uri=True)
    for dim, n in con.execute("SELECT dimension, count(DISTINCT segment) FROM segment_indicators "
                              "WHERE dimension NOT IN ('national', 'age_qark') GROUP BY 1 ORDER BY 1"):
        print(f"\n{dim}  —  {LABELS.get(dim, dim)}, {n} segments")
        segs = [r[0] for r in con.execute("SELECT DISTINCT segment FROM segment_indicators WHERE dimension=? "
                                          "ORDER BY segment", (dim,))]
        print("  segments: " + ", ".join(segs[:12]) + (f", ... (+{len(segs) - 12})" if len(segs) > 12 else ""))
        for ind, unit, period, desc in con.execute(
                "SELECT indicator, unit, period, description FROM indicator_catalog WHERE dimension=? ORDER BY 1",
                (dim,)):
            print(f"  {ind:32} {unit or '':24} {period or '':12} {desc or ''}")
    con.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("profile", nargs="?", help="path to a product profile JSON")
    ap.add_argument("--gender", choices=["total", "male", "female"], default="total",
                    help="use gender-specific values where INSTAT has them")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--list", action="store_true", help="list every dimension, its segments and indicators")
    args = ap.parse_args()
    if args.list:
        list_catalog()
        return

    with open(args.profile, encoding="utf-8") as f:
        profile = json.load(f)
    ctx = run(profile, args.gender, args.top)
    md = report(ctx)
    os.makedirs(REPORTS, exist_ok=True)
    suffix = "" if args.gender == "total" else f"_{args.gender}"
    path = os.path.join(REPORTS, f"{profile['id']}{suffix}_{dt.date.today().isoformat()}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(md + "\n")
    print(md)
    print(f"\nSaved: {path}  (run_id {ctx['run_id']} in {DB})")


if __name__ == "__main__":
    main()
