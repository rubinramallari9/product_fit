"""Curated segment indicators for product testing (layer 2 of db/instat.db).

Reads the generic `obs` view and writes:
    segment_indicators(dimension, segment, gender, indicator, value, unit, period, source, note)
    indicator_catalog(dimension, indicator, unit, description, source)

Dimensions
    age_band            18-24, 25-34, 35-44, 45-54, 55-64, 65-74, 75+
    qark                the 12 counties
    age_qark            "<age band>|<qark>" (population only, Census 2023)
    gender              male / female
    origin              county of birth (Census 2023), plus "Born abroad"
    occupation          ISCO-08 major groups (wages)
    economic_activity   NACE sections (wages)
    household_size / household_type / education_head   (household spending)
    national            single values used for affordability checks

INSTAT publishes most indicators with their own age groups (15-29, 30-64,
0-24, 45-59 ...). They are mapped onto the common bands by weighting each
source group by how many years it shares with the band; the `note` column
says when a value was mapped or derived this way.
"""
import re
import unicodedata

QARQE = ["Berat", "Dibër", "Durrës", "Elbasan", "Fier", "Gjirokastër", "Korçë", "Kukës",
         "Lezhë", "Shkodër", "Tiranë", "Vlorë"]
BANDS = [("18-24", 18, 24), ("25-34", 25, 34), ("35-44", 35, 44), ("45-54", 45, 54),
         ("55-64", 55, 64), ("65-74", 65, 74), ("75+", 75, 99)]
OPEN_END = 99

SCHEMA = """
DROP TABLE IF EXISTS segment_indicators;
DROP TABLE IF EXISTS indicator_catalog;
CREATE TABLE segment_indicators (
    dimension TEXT, segment TEXT, gender TEXT, indicator TEXT,
    value REAL, unit TEXT, period TEXT, source TEXT, note TEXT
);
CREATE INDEX ix_si ON segment_indicators(dimension, indicator, gender);
CREATE TABLE indicator_catalog (
    dimension TEXT, indicator TEXT, unit TEXT, period TEXT, description TEXT, source TEXT,
    PRIMARY KEY (dimension, indicator)
);
"""

DESCRIPTIONS = {
    "population": "Resident population",
    "population_2023": "Resident population, Census 2023",
    "employment_rate": "Employment rate (LFS)",
    "unemployment_rate": "Unemployment rate (LFS)",
    "poverty_risk": "At-risk-of-poverty rate (SILC)",
    "road_accidents_per_10k": "Drivers involved in road accidents per 10,000 residents (driving exposure and risk mixed together)",
    "headship_rate": "Share of people who head a household (Census 2023); the household's main decision maker",
    "tertiary_share": "Share with completed tertiary education (Census 2023)",
    "married_share": "Share married (Census 2023)",
    "internet_users_share": "Used the internet in the last 3 months (ICT survey)",
    "cars_registered": "Registered passenger cars",
    "cars_per_1000": "Registered passenger cars per 1,000 residents",
    "cars_growth_5y_pct": "Growth of registered passenger cars over 5 years",
    "household_consumption": "Average monthly household consumption spending (HBS)",
    "gdp_per_capita": "Regional GDP per capita",
    "active_enterprises": "Active legal units (business register)",
    "enterprises_per_1000": "Active legal units per 1,000 residents",
    "new_enterprises": "Legal units registered during the year",
    "building_permits": "Building permits approved for new buildings",
    "building_permits_per_10k": "Building permits for new buildings per 10,000 residents",
    "population_growth_proj_pct": "Projected population change 2026-2031 (medium scenario)",
    "born_elsewhere_share": "Share of residents born in another county or abroad (Census 2023)",
    "borrowers": "Individual borrowers at banks (Bank of Albania via INSTAT)",
    "borrowers_per_100_adults": "Individual borrowers per 100 residents aged 18+",
    "depositors_per_100_adults": "Individual depositors per 100 residents aged 18+",
    "avg_gross_wage": "Average gross monthly wage per employee",
    "born_here_total": "People born in this county living anywhere in Albania (Census 2023)",
    "moved_out_share": "Share of people born in this county who now live in another county",
    "living_in_tirane_share": "Share of people born in this county who now live in Tiranë",
    "minimum_wage": "Approved minimum monthly wage",
    "disposable_income_per_capita": "Mean equivalised monthly disposable income per person (SILC)",
    "cars_total": "Registered passenger cars, whole country",
    "cars_over_20y_share": "Share of passenger cars older than 20 years",
    "cars_10_20y_share": "Share of passenger cars 10 to 20 years old",
    "est_monthly_wage": "Estimated average gross monthly wage: latest average wage scaled by the SES 2022 age profile",
    "hourly_earnings": "Average gross hourly earnings per employee (Structure of Earnings Survey 2022)",
    "jobseekers_per_1000": "Registered unemployed jobseekers per 1,000 people in the group",
    "registered_jobseekers": "Registered unemployed jobseekers",
    "returned_migrants_share": "Share who returned from abroad since 2011 (Census 2023)",
    "births_per_1000": "Live births per 1,000 residents",
    "natural_increase_per_1000": "Births minus deaths per 1,000 residents",
    "building_permits_4q": "Building permits for new buildings, last four quarters",
    "permit_area_4q": "Floor area of permitted new buildings, last four quarters",
    "service_enterprises_share": "Share of active enterprises that produce services",
    "share_0_14": "Share of residents aged 0-14 (Census 2023)",
    "share_15_64": "Share of residents aged 15-64 (Census 2023)",
    "share_65_plus": "Share of residents aged 65+ (Census 2023)",
    "women_owned_share": "Share of active enterprises with a woman owner or administrator",
    "foreign_owned_share": "Share of active legal units in foreign or joint ownership",
    "new_units_share": "Legal units registered this year, as a share of active units",
    "active_units": "Active legal units (business register)",
    "employed": "People employed",
    "employees_per_enterprise": "Average people employed per enterprise",
    "enterprises": "Number of enterprises (structural business statistics)",
    "firms_10plus_share": "Share of active enterprises with 10 or more employees",
    "no_employee_share": "Share of active enterprises with no paid employees",
    "value_added_per_employee": "Value added per person employed",
    "turnover_per_enterprise": "Turnover per enterprise",
    "labour_cost_monthly": "Average monthly labour cost per full-time employee",
    "families": "Family nuclei (Census 2023)",
    "share_of_families": "Share of all family nuclei",
    "population_15_plus": "Residents aged 15+ (Census 2023)",
    "share_of_adults": "Share of residents aged 15+",
    "prime_age_share": "Share of the group aged 25-54",
    "households": "Private households (Census 2023)",
    "avg_household_size": "Average people per household",
    "consumption_per_person": "Monthly household consumption divided by household size",
    "people_15_plus": "People in this status (LFS, latest quarter; retirees from pension records)",
    "share_of_inactive_15_64": "Share of the economically inactive population aged 15-64",
    "typical_monthly_income": "Typical monthly income: wage, pension or unemployment benefit",
    "pensioners": "Number of pensioners",
    "avg_pension": "Average monthly pension",
    "avg_old_age_pension": "Average monthly old-age pension, urban and rural weighted",
    "female_share": "Share of women",
    "residence_permits": "Foreigners with a valid residence permit",
    "permits_growth_pct": "Growth of residence permits since the first year published",
    "farms": "Farms (Agriculture Census 2012)",
    "farms_per_1000": "Farms per 1,000 residents",
    "farm_land_ha": "Utilised agricultural area, hectares (Agriculture Census 2012)",
    "business_owner_share": "Share of active legal units owned or run by this gender",
    # indicators_extra
    "population_2011": "Resident population, Census 2011",
    "households_2011": "Private households, Census 2011",
    "computer_share": "Share of households with a computer",
    "internet_share": "Share of households with an internet connection",
    "internet_line_share": "Share of households with a fixed internet line (Census 2023)",
    "washing_machine_share": "Share of households with a washing machine",
    "air_conditioner_share": "Share of households with an air conditioner",
    "water_heater_share": "Share of households with an electric water heater",
    "car_ownership_share": "Share of households that own a car (Census 2023)",
    "solar_panel_share": "Share of households with a solar panel (Census 2023)",
    "dishwasher_share": "Share of households with a dishwasher (Census 2023)",
    "returned_migrants_per_1000": "Albanians who returned from abroad since 2011, per 1,000 residents (Census 2023)",
    "dwellings": "Conventional dwellings (Census 2023)",
    "occupied_dwellings": "Occupied conventional dwellings (Census 2023)",
    "share_of_dwellings": "Share of all dwellings in this group",
    "vacant_share": "Share of dwellings with nobody usually living there",
    "avg_occupants": "Average people living in one dwelling",
    "share_of_households": "Share of all households",
    "urban_share": "Share living in urban areas",
    "households_owning": "Households that own the item (Census 2023)",
    "ownership_share": "Share of households that own the item (Census 2023)",
    "households_without": "Households that do not own the item yet: the market still open",
    "large_household_share": "Share of owners in households of 5 or more people",
    "vehicles": "Registered road vehicles",
    "cars": "Registered passenger cars",
    "share_pct": "Share of the total across segments",
    "growth_pct": "Growth since the first year INSTAT publishes in this table",
    "permits_4q": "Building permits for new buildings, last four quarters",
    "permit_value_4q": "Approximate value of permitted new buildings, last four quarters",
    "permits_growth_pct": "Change in permits: last four quarters against the four before",
    "private_client_share": "Share of the permitted value ordered by private clients",
    "budget_share": "Share of household consumption spending (HBS)",
    "monthly_spend": "Average monthly household spending on this category",
    "inflation_pct": "Consumer price change, latest year (CPI)",
    "inflation_5y_pct": "Consumer price change over the last five years (CPI)",
    "trips": "Trips by residents (tourism survey)",
    "arrivals": "Arrivals of foreign citizens",
    "enrolled": "Pupils or students enrolled",
    "private_share": "Share enrolled in private schools or universities",
    "students": "Students enrolled",
    "graduates": "Graduates in the latest year",
    "insured_employees": "Employees paying social insurance contributions",
    "exports_mln_all": "Exports of goods",
    "exports_growth_pct": "Growth of exports since the first year published",
    "imports_growth_pct": "Growth of imports since the first year published",
    "imports_mln_all": "Imports of goods",
    "export_coverage_pct": "Exports as a share of imports",
    "farm_managers": "Farm managers (Agriculture Census 2012)",
    "share_of_farms": "Share of all farms",
    "avg_farm_ha": "Average utilised agricultural area per farm",
    "residents": "Residents (Census 2023)",
    "users_share": "Share of internet users who go online with this device",
    "change_pts": "Change in percentage points since the first year published",
}


# --------------------------------------------------------------------------- helpers

def _fold(s):
    s = unicodedata.normalize("NFKD", s.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s).strip()


_QFOLD = {_fold(q): q for q in QARQE}


def qark_of(label):
    """Canonical county for a label like 'Berat', 'AL034 | Korçe', 'Qarku ... | Tiranë'."""
    for part in reversed(label.split("|")):
        q = _QFOLD.get(_fold(part))
        if q:
            return q
    return None


def gender_of(label):
    low = _fold(label)
    if re.search(r"\b(femra|female|gra|grave|f)\b", low):
        return "female"
    if re.search(r"\b(meshkuj|male|burra|burrave|m)\b", low):
        return "male"
    return "total"


def age_of(label):
    """(lo, hi) for labels such as '15-19', '0 - 24 vjeç', '60+', 'Nën 19', '15 vjeç e lart'."""
    s = _fold(re.sub(r"[–—]", "-", label))  # folding to ASCII would drop the en dash in "65–74"
    m = re.search(r"(\d+)\s*-\s*(\d+)", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+)\s*\+", s)
    if m:
        return int(m.group(1)), OPEN_END
    m = re.search(r"(nen|under)\s*(\d+)", s)
    if m:
        return 0, int(m.group(2))
    m = re.search(r"(\d+)\s*vjec e lart", s)
    if m:
        return int(m.group(1)), OPEN_END
    return None


def overlap(a, b):
    return max(0, min(a[1], b[1]) - max(a[0], b[0]) + 1)


def counts_to_bands(groups):
    """groups: {(lo,hi): count} for non-overlapping groups -> {band: count} (pro-rated by years)."""
    out = {}
    for name, lo, hi in BANDS:
        total, covered = 0.0, 0
        for g, v in groups.items():
            ov = overlap(g, (lo, hi))
            if ov:
                total += v * ov / (g[1] - g[0] + 1)
                covered += ov
        if covered >= (hi - lo + 1) * 0.6 or (hi == OPEN_END and covered):
            out[name] = total
    return out


def rates_to_bands(groups):
    """groups: {(lo,hi): rate} -> {band: (rate, mapped?)}, averaging by years of overlap."""
    out = {}
    for name, lo, hi in BANDS:
        num, den, sources = 0.0, 0, []
        for g, v in groups.items():
            ov = overlap(g, (lo, min(hi, 84)))
            if ov:
                num += v * ov
                den += ov
                sources.append(g)
        if den:
            exact = len(sources) == 1 and sources[0] == (lo, hi)
            out[name] = (num / den, not exact)
    return out


def year_of(period):
    m = re.match(r"(\d{4})", period or "")
    return int(m.group(1)) if m else None


class Ctx:
    def __init__(self, con):
        self.con = con
        self.rows = []
        self.catalog = {}
        self.errors = []

    def obs(self, path_like, sheet=None):
        sql = ("SELECT row_label, col_label, value, period, row_num, col_num, path, sheet "
               "FROM obs WHERE path LIKE ?")
        args = [path_like]
        if sheet:
            sql += " AND sheet = ?"
            args.append(sheet)
        cols = ["row", "col", "value", "period", "row_num", "col_num", "path", "sheet"]
        return [dict(zip(cols, r)) for r in self.con.execute(sql, args)]

    def add(self, dimension, segment, gender, indicator, value, unit, period, source, note=""):
        if value is None:
            return
        self.rows.append((dimension, segment, gender, indicator, float(value), unit,
                          str(period) if period is not None else None, source, note))
        desc = DESCRIPTIONS.get(indicator, "")
        if indicator.startswith("county_"):
            desc = "County value: " + DESCRIPTIONS.get(indicator[7:], indicator[7:])
        self.catalog.setdefault((dimension, indicator), (unit, str(period), desc, source))


def latest(rows, key=lambda r: r["period"]):
    years = [year_of(key(r)) for r in rows if year_of(key(r))]
    if not years:
        return [], None
    y = max(years)
    return [r for r in rows if year_of(key(r)) == y], y


# --------------------------------------------------------------------------- extractors

def population_by_age(c):
    """Population on 1 January by 5-year group and sex -> age bands. Returns 5-year groups."""
    src = "treguesit-demografike-dhe-sociale/popullsia/01"
    rows, y = latest(c.obs(f"{src}%"))
    groups = {"total": {}, "male": {}, "female": {}}
    for r in rows:
        a = age_of(r["row"])
        if a:
            groups[gender_of(r["col"])][a] = r["value"]
    for g, gr in groups.items():
        for band, v in counts_to_bands(gr).items():
            c.add("age_band", band, g, "population", v, "persons", y, src,
                  "18-24 includes 2/5 of the 15-19 group" if band == "18-24" else "")
    return groups, y


def lfs_rate(c, src, indicator, pop5):
    rows, y = latest(c.obs(f"{src}%"))
    by_g = {"total": {}, "male": {}, "female": {}}
    for r in rows:
        parts = r["row"].split(" | ")
        a = age_of(parts[-1])
        if a:
            by_g[gender_of(parts[0]) if len(parts) > 1 else "total"][a] = r["value"]
    for g, groups in by_g.items():
        base = {a: v for a, v in groups.items() if a in ((15, 29), (30, 64))}
        for band, (v, mapped) in rates_to_bands(base).items():
            c.add("age_band", band, g, indicator, v, "%", y, src,
                  "mapped from LFS groups 15-29 / 30-64" if mapped else "")
        if indicator == "employment_rate" and (15, OPEN_END) in groups and (15, 64) in groups:
            # derive 65+ : employed(15+) - employed(15-64), over population 65+
            p = pop5.get(g, {})
            p15p = sum(v for a, v in p.items() if a[0] >= 15)
            p1564 = sum(v for a, v in p.items() if 15 <= a[0] and a[1] <= 64)
            p65 = sum(v for a, v in p.items() if a[0] >= 65)
            if p65:
                r65 = (groups[(15, OPEN_END)] * p15p - groups[(15, 64)] * p1564) / p65
                for band in ("65-74", "75+"):
                    c.add("age_band", band, g, indicator, max(r65, 0), "%", y, src,
                          "derived for all 65+ from the 15+ and 15-64 rates")
        if (15, 64) in groups:
            c.add("gender", g, g, indicator, groups[(15, 64)], "%", y, src, "ages 15-64")


def poverty(c):
    src = "kushtet-sociale/anketa-e-te-ardhurave-dhe-nivelit-te-jeteses-aanj/02"
    rows, y = latest(c.obs(f"{src}%"))
    by_g = {}
    for r in rows:
        a = age_of(r["row"])
        if a:
            by_g.setdefault(gender_of(r["col"]), {})[a] = r["value"]
    for g, groups in by_g.items():
        adult = {a: v for a, v in groups.items() if a[0] >= 18}
        for band, (v, mapped) in rates_to_bands(adult).items():
            c.add("age_band", band, g, "poverty_risk", v, "%", y, src,
                  "mapped from SILC groups 18-64 / 65+" if mapped else "")
        if (18, 64) in groups:
            c.add("gender", g, g, "poverty_risk", groups[(18, 64)], "%", y, src, "ages 18-64")


def accidents(c, pop5):
    src = "industria-tregtia-dhe-sherbimet/transporti-aksidentet-dhe-karakteristikat-e-mjetet-rrugore/07"
    rows = [r for r in c.obs(f"{src}%") if _fold(r["row"]).startswith("janar")]
    rows, y = latest(rows)
    p = pop5["total"]
    rates = {}
    for r in rows:
        a = age_of(r["col"])
        if not a:
            continue
        lo = max(a[0], 18)  # only adults drive
        pop = sum(v * overlap(g, (lo, a[1])) / (g[1] - g[0] + 1) for g, v in p.items())
        if pop:
            rates[(lo, a[1])] = r["value"] / pop * 10000
    for band, (v, mapped) in rates_to_bands(rates).items():
        c.add("age_band", band, "total", "road_accidents_per_10k", v, "per 10k residents",
              f"{y} Jan-Oct", src, "mapped from driver-age groups 0-24/25-34/35-44/45-59/60+")


def census_by_age(c):
    """Census 2023: headship, tertiary education, married share by age band and sex."""
    base = "censet/censet-e-popullsise-dhe-banesave/"
    # population by 5-year group and sex from Tab.6 (national column)
    pop = {"total": {}, "male": {}, "female": {}}
    for r in c.obs(base + "06_tab_6%"):
        if r["col"].endswith("Gjithsej Total"):
            parts = r["row"].split(" | ")
            a = age_of(parts[-1])
            if a:
                pop[gender_of(parts[0])][a] = r["value"]

    # headship: households by age of reference person (Tab.30)
    src = base + "31_tab_30"
    heads = {"total": {}, "male": {}, "female": {}}
    for r in c.obs(src + "%"):
        a = age_of(r["row"])
        if a:
            heads[gender_of(r["col"])][(15 if a[0] == 0 else a[0], a[1])] = r["value"]
    for g in heads:
        rates = {}
        for a, h in heads[g].items():
            p = sum(v * overlap(k, a) / (k[1] - k[0] + 1) for k, v in pop[g].items())
            if p:
                rates[a] = h / p * 100
        for band, (v, mapped) in rates_to_bands(rates).items():
            c.add("age_band", band, g, "headship_rate", v, "%", 2023, src,
                  "mapped from 10-year groups" if mapped else "")

    # tertiary education (Tab.17) and married share (Tab.3): count-weighted per band
    def share(src, num_match, indicator):
        num = {"total": {}, "male": {}, "female": {}}
        den = {"total": {}, "male": {}, "female": {}}
        for r in c.obs(src + "%"):
            parts = r["row"].split(" | ")
            a = age_of(parts[-1])
            if not a or len(parts) < 2:
                continue
            g = gender_of(parts[0])
            last = r["col"].split(" | ")[-1]
            if r["col"].split(" | ")[-1].startswith("Gjithsej Total") and r["col_num"] == min_col[src]:
                den[g][a] = r["value"]
            elif num_match(last):
                num[g][a] = num[g].get(a, 0) + r["value"]
        for g in num:
            nb, db = counts_to_bands(num[g]), counts_to_bands(den[g])
            for band in nb:
                if db.get(band):
                    c.add("age_band", band, g, indicator, nb[band] / db[band] * 100, "%", 2023, src)

    min_col = {}
    for src in (base + "17_tab_17", base + "03_tab_3_"):
        cols = [r["col_num"] for r in c.obs(src + "%")]
        min_col[src] = min(cols) if cols else None
    share(base + "17_tab_17",
          lambda s: any(k in s for k in ("Short cycle", "Bachelor", "Master", "Doctorate")),
          "tertiary_share")
    share(base + "03_tab_3_", lambda s: s.startswith("I/e martuar"), "married_share")


def internet(c):
    src = "kushtet-sociale/perdorimi-i-teknologjise-se-informacionit-dhe-komunikimit-tik-ne-familje-dhe-nga-individet/03"
    rows, y = latest([r for r in c.obs(f"{src}%") if r["col"].split(" | ")[-1].startswith("Gjatë")])
    groups = {age_of(r["row"]): r["value"] for r in rows if age_of(r["row"])}
    for band, (v, mapped) in rates_to_bands(groups).items():
        if band == "75+":
            continue
        c.add("age_band", band, "total", "internet_users_share", v, "%", y, src,
              "18-24 taken from the 16-24 group" if band == "18-24" else "")


def qark_indicators(c, pop5):
    # population on 1 January, latest year
    src = "treguesit-demografike-dhe-sociale/popullsia/02"
    rows, y = latest(c.obs(f"{src}%"))
    popq = {}
    for r in rows:
        q, g = qark_of(r["row"]), gender_of(r["col"])
        if q:
            c.add("qark", q, g, "population", r["value"], "persons", y, src)
            if g == "total":
                popq[q] = r["value"]
        elif _fold(r["row"]).startswith("gjithsej") and g != "total":
            c.add("gender", g, g, "population", r["value"], "persons", y, src)

    # age x county, Census 2023
    src6 = "censet/censet-e-popullsise-dhe-banesave/06_tab_6"
    cells = {}
    for r in c.obs(src6 + "%"):
        parts = r["row"].split(" | ")
        q, a = qark_of(r["col"]), age_of(parts[-1])
        if q and a:
            cells.setdefault((gender_of(parts[0]), q), {})[a] = r["value"]
    for (g, q), groups in cells.items():
        for band, v in counts_to_bands(groups).items():
            c.add("age_qark", f"{band}|{q}", g, "population_2023", v, "persons", 2023, src6,
                  "18-24 includes 2/5 of the 15-19 group" if band == "18-24" else "")

    # passenger cars by county
    src = "industria-tregtia-dhe-sherbimet/transporti-aksidentet-dhe-karakteristikat-e-mjetet-rrugore/14"
    cars = [r for r in c.obs(f"{src}%") if "Cars" in r["col"]]
    last, y = latest(cars)
    first_y = min(year_of(r["period"]) for r in cars)
    first = {qark_of(r["row"]): r["value"] for r in cars if year_of(r["period"]) == first_y}
    for r in last:
        q = qark_of(r["row"])
        if not q:
            continue
        c.add("qark", q, "total", "cars_registered", r["value"], "cars", y, src)
        if popq.get(q):
            c.add("qark", q, "total", "cars_per_1000", r["value"] / popq[q] * 1000, "per 1,000 residents", y, src,
                  "cars at end of year over population on 1 January of the following year")
        if first.get(q) and y - first_y >= 1:
            c.add("qark", q, "total", "cars_growth_5y_pct", (r["value"] / first[q] - 1) * 100, "%",
                  f"{first_y}-{y}", src)

    # household consumption by county
    src = "kushtet-sociale/anketa-e-buxhetit-te-njesive-ekonomike-familjare/04"
    rows, y = latest(c.obs(f"{src}%"))
    for r in rows:
        q = qark_of(r["row"])
        if q:
            c.add("qark", q, "total", "household_consumption", r["value"], "ALL per month", y, src)
        elif _fold(r["row"]).startswith("gjithsej"):
            c.add("national", "Albania", "total", "household_consumption", r["value"], "ALL per month", y, src)

    # regional GDP per capita
    src = "ekonomi-dhe-finance/llogarite-rajonale-ne-shqiperi/01"
    for r in c.obs(f"{src}%", sheet="Table A.1."):
        if "PBB për frymë" in r["col"] and "000/Lek" in r["col"]:
            q = qark_of(r["row"])
            yr = re.search(r"vitin (\d{4})", c.con.execute(
                "SELECT sh.title FROM sheets sh JOIN sources s USING(source_id) WHERE s.path LIKE ? AND sh.sheet='Table A.1.'",
                (src + "%",)).fetchone()[0] or "")
            if q:
                c.add("qark", q, "total", "gdp_per_capita", r["value"] * 1000, "ALL per year",
                      yr.group(1) if yr else None, src)

    # business register
    src = "industria-tregtia-dhe-sherbimet/regjistrat-e-biznesit/04"
    rows, y = latest(c.obs(f"{src}%"))
    for r in rows:
        q = qark_of(r["row"])
        if not q:
            continue
        if r["col"].startswith("Njësitë ligjore Legal units"):
            c.add("qark", q, "total", "active_enterprises", r["value"], "legal units", y, src)
            if popq.get(q):
                c.add("qark", q, "total", "enterprises_per_1000", r["value"] / popq[q] * 1000,
                      "per 1,000 residents", y, src)
        elif r["col"].startswith("Regjistruar"):
            c.add("qark", q, "total", "new_enterprises", r["value"], "legal units", y, src)

    # building permits
    src = "statistikat-e-pergjithshme-dhe-rajonale/rajonet/05"
    rows, y = latest(c.obs(f"{src}%"))
    for r in rows:
        q = qark_of(r["row"])
        if q:
            c.add("qark", q, "total", "building_permits", r["value"], "permits", y, src)
            if popq.get(q):
                c.add("qark", q, "total", "building_permits_per_10k", r["value"] / popq[q] * 10000,
                      "per 10,000 residents", y, src)

    # population projections
    src = "treguesit-demografike-dhe-sociale/projeksionet/04"
    tot = {}
    for sheet in ("2026", "2031"):
        # the sheet stacks both sexes / females / males; take the first "Gjithsej" row of both sexes
        for r in sorted(c.obs(f"{src}%", sheet=sheet), key=lambda r: r["row_num"]):
            q = qark_of(r["col"])
            if (q and _fold(r["row"].split(" | ")[-1]).startswith("gjithsej")
                    and gender_of(r["col"]) == "total" and gender_of(r["row"]) == "total"):
                tot.setdefault(q, {}).setdefault(sheet, r["value"])
    for q, v in tot.items():
        if v.get("2026") and v.get("2031"):
            c.add("qark", q, "total", "population_growth_proj_pct", (v["2031"] / v["2026"] - 1) * 100, "%",
                  "2026-2031", src)

    # birthplace vs residence (Census 2023): in-migration by county and origin profile
    src = "censet/censet-e-popullsise-dhe-banesave/12_tab_12"
    m = {}
    for r in c.obs(src + "%"):
        m[(r["row"], qark_of(r["col"]) or ("TOTAL" if "Gjithsej" in r["col"].split(" | ")[-1] else None))] = r["value"]
    for q in QARQE:
        total = m.get(("Gjithsej Total", q))
        same = m.get((next((k[0] for k in m if qark_of(k[0]) == q), None), q))
        if total and same is not None:
            c.add("qark", q, "total", "born_elsewhere_share", (1 - same / total) * 100, "%", 2023, src)
    for (row, col), v in m.items():
        q = qark_of(row)
        if q and col == "TOTAL":
            c.add("origin", q, "total", "born_here_total", v, "persons", 2023, src)
            home, tirane = m.get((row, q)), m.get((row, "Tiranë"))
            if home is not None:
                c.add("origin", q, "total", "moved_out_share", (1 - home / v) * 100, "%", 2023, src)
            if tirane is not None and q != "Tiranë":
                c.add("origin", q, "total", "living_in_tirane_share", tirane / v * 100, "%", 2023, src)
        elif row.startswith("Shtet tjetër") and col == "TOTAL":
            c.add("origin", "Born abroad", "total", "born_here_total", v, "persons", 2023, src)


def gender_and_finance(c, pop5):
    src = "treguesit-demografike-dhe-sociale/barazia-gjinore/01"
    rows = c.obs(f"{src}%")
    borrow = [r for r in rows if "huamarr" in _fold(r["col"])]
    deposit = [r for r in rows if "huamarr" not in _fold(r["col"])]
    adults = {g: sum(v for a, v in p.items() if a[0] >= 18) + 2 / 5 * p.get((15, 19), 0)
              for g, p in pop5.items()}
    # the borrowers block sits next to the depositors block, row for row:
    # holders total / men / women, then accounts total / men / women
    for block, name in ((borrow, "borrowers"), (deposit, "depositors")):
        rows_y, y = latest(block)
        for r in rows_y:
            label = _fold(r["row"])
            if label.startswith(("llogari", "logari")):
                continue  # accounts, not people
            g = "male" if "burra" in label else "female" if "gra" in label else "total"
            if name == "borrowers":
                c.add("gender", g, g, "borrowers", r["value"], "persons", y, src)
            if adults.get(g):
                c.add("gender", g, g, f"{name}_per_100_adults", r["value"] / adults[g] * 100,
                      "per 100 residents 18+", y, src, "adults = population 18+ on 1 January")


def wages_and_spending(c):
    for dim, src in (("occupation", "tregu-i-punes-dhe-arsimi/pagat/03"),
                     ("economic_activity", "tregu-i-punes-dhe-arsimi/pagat/04")):
        rows, y = latest(c.obs(f"{src}%"))
        for r in rows:
            g = gender_of(r["col"])
            if _fold(r["row"]).startswith("gjithsej"):
                if dim == "occupation":
                    c.add("gender", g, g, "avg_gross_wage", r["value"], "ALL per month", y, src)
                    if g == "total":
                        c.add("national", "Albania", "total", "avg_gross_wage", r["value"], "ALL per month", y, src)
                continue
            c.add(dim, r["row"], g, "avg_gross_wage", r["value"], "ALL per month", y, src)

    # (spending by education of the household head is in the education_level dimension)
    for dim, src in (("household_size", "kushtet-sociale/anketa-e-buxhetit-te-njesive-ekonomike-familjare/03"),
                     ("household_type", "kushtet-sociale/anketa-e-buxhetit-te-njesive-ekonomike-familjare/05")):
        rows, y = latest(c.obs(f"{src}%"))
        for r in rows:
            if _fold(r["row"]).startswith("gjithsej"):
                continue
            seg = r["row"]
            if dim == "household_size":
                m = re.search(r"(\d+\+?)", seg)
                seg = "1 person" if "një" in seg else f"{m.group(1)} people" if m else seg
            c.add(dim, seg, "total", "household_consumption", r["value"], "ALL per month", y, src)


def national(c):
    src = "tregu-i-punes-dhe-arsimi/pagat/05"
    mins = sorted((r for r in c.obs(f"{src}%") if "minimale" in _fold(r["row"])), key=lambda r: r["col_num"])
    if mins:
        c.add("national", "Albania", "total", "minimum_wage", mins[-1]["value"], "ALL per month",
              mins[-1]["col"], src)
    src = "kushtet-sociale/anketa-e-te-ardhurave-dhe-nivelit-te-jeteses-aanj/06"
    rows, y = latest(c.obs(f"{src}%"))
    for r in rows:
        c.add("national", "Albania", "total", "disposable_income_per_capita", r["value"] * 1000,
              "ALL per month", y, src, "published in thousand ALL")
    src = "industria-tregtia-dhe-sherbimet/transporti-aksidentet-dhe-karakteristikat-e-mjetet-rrugore/16"
    rows, y = latest([r for r in c.obs(f"{src}%") if r["row"].startswith("Autovetur")])
    by = {r["col"].split(" | ")[-1]: r["value"] for r in rows}
    total = next((v for k, v in by.items() if k.startswith("Gjithsej")), None)
    if total:
        c.add("national", "Albania", "total", "cars_total", total, "cars", y, src)
        for key, ind in (("> 20", "cars_over_20y_share"), ("10-20", "cars_10_20y_share")):
            v = next((v for k, v in by.items() if k.startswith(key)), None)
            if v is not None:
                c.add("national", "Albania", "total", ind, v / total * 100, "%", y, src)


# --------------------------------------------------------------------------- entry point

def build(con):
    con.executescript(SCHEMA)
    c = Ctx(con)
    pop5 = {}
    steps = [
        ("population by age", lambda: pop5.update(population_by_age(c)[0])),
        ("employment", lambda: lfs_rate(c, "tregu-i-punes-dhe-arsimi/punesimi-dhe-papunesia/05",
                                         "employment_rate", pop5)),
        ("unemployment", lambda: lfs_rate(c, "tregu-i-punes-dhe-arsimi/punesimi-dhe-papunesia/04",
                                           "unemployment_rate", pop5)),
        ("poverty", lambda: poverty(c)),
        ("accidents", lambda: accidents(c, pop5)),
        ("census by age", lambda: census_by_age(c)),
        ("internet use", lambda: internet(c)),
        ("counties", lambda: qark_indicators(c, pop5)),
        ("gender & banking", lambda: gender_and_finance(c, pop5)),
        ("wages & spending", lambda: wages_and_spending(c)),
        ("national", lambda: national(c)),
    ]
    import indicators_extra
    import indicators_more
    steps += indicators_more.build_more(c, pop5)
    steps += indicators_extra.build_extra(c)
    for name, fn in steps:
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - one broken table must not stop the build
            c.errors.append(f"{name}: {type(e).__name__}: {e}")
    con.executemany("INSERT INTO segment_indicators VALUES (?,?,?,?,?,?,?,?,?)", c.rows)
    con.executemany("INSERT INTO indicator_catalog VALUES (?,?,?,?,?,?)",
                    [(d, i, *v) for (d, i), v in sorted(c.catalog.items())])
    for e in c.errors:
        print("  indicator step failed:", e)
    return len(c.rows)
