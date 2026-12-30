"""More segment dimensions for product testing (called from indicators.build).

New dimensions
    bashki              61 municipalities (Census 2023, business register, permits, births)
    education_level     highest completed education
    marital_status      never married / married / divorced / widowed
    family_type         household composition (Census 2023)
    children_count      families by number of children (Census 2023)
    housing_tenure      owner / tenant / other (Census 2023)
    employment_status   employed / unemployed / student / retired / ...
    pension_type        old-age, disability, family pensions, urban and rural
    business_sector     NACE sections (labour cost, earnings, firm size, SBS)
    business_group      broad activity groups (business register, ownership)
    enterprise_size     micro / small / medium / large
    legal_form          farmers, natural persons, SHPK, SHA, ...
    foreign_residents   residence permits by continent of origin
    residence_reason    residence permits by reason

Also adds indicators to age_band, gender, household_size and qark.

Ethnicity, religion, language and disability are in the census tables but are
deliberately not turned into segments: using them to target or price credit
would be discriminatory.
"""
import re

from indicators import (QARQE, _fold, age_of, counts_to_bands, gender_of, latest, qark_of,
                        rates_to_bands, year_of)

BASHKI = {
    "Berat": ["Berat", "Kuçovë", "Poliçan", "Skrapar", "Dimal"],
    "Dibër": ["Bulqizë", "Dibër", "Klos", "Mat"],
    "Durrës": ["Durrës", "Krujë", "Shijak"],
    "Elbasan": ["Belsh", "Cërrik", "Elbasan", "Gramsh", "Librazhd", "Peqin", "Prrenjas"],
    "Fier": ["Divjakë", "Fier", "Lushnjë", "Mallakastër", "Patos", "Roskovec"],
    "Gjirokastër": ["Dropull", "Gjirokastër", "Këlcyrë", "Libohovë", "Memaliaj", "Përmet", "Tepelenë"],
    "Korçë": ["Devoll", "Kolonjë", "Korçë", "Maliq", "Pogradec", "Pustec"],
    "Kukës": ["Has", "Kukës", "Tropojë"],
    "Lezhë": ["Kurbin", "Lezhë", "Mirditë"],
    "Shkodër": ["Fushë-Arrëz", "Malësi e Madhe", "Pukë", "Shkodër", "Vau i Dejës"],
    "Tiranë": ["Kamëz", "Kavajë", "Rrogozhinë", "Tiranë", "Vorë"],
    "Vlorë": ["Delvinë", "Finiq", "Himarë", "Konispol", "Sarandë", "Selenicë", "Vlorë"],
}
BASHKI_QARK = {b: q for q, bs in BASHKI.items() for b in bs}


def _key(s):
    return re.sub(r"[^a-z]", "", _fold(s))


_BFOLD = {_key(b): b for b in BASHKI_QARK}
_BFOLD.update({_key("Fushë Arrës"): "Fushë-Arrëz", _key("Vau Dejës"): "Vau i Dejës"})  # spellings used by INSTAT


def bashki_of(label):
    """Municipality for labels like 'Berat', 'KUÇOVË', '12 | Elbasan', 'Fushë - Arrëz'."""
    return _BFOLD.get(_key(label.split("|")[-1]))


def last_part(label):
    return label.split(" | ")[-1]


# --------------------------------------------------------------------------- municipalities

def bashki(c):
    c.con.executescript("""
        DROP TABLE IF EXISTS bashki_qark;
        CREATE TABLE bashki_qark (bashki TEXT PRIMARY KEY, qark TEXT);
    """)
    c.con.executemany("INSERT INTO bashki_qark VALUES (?,?)", sorted(BASHKI_QARK.items()))

    # Census 2023 population by municipality, sex and broad age group
    src = "censet/censet-e-popullsise-dhe-banesave/07_tab_7"
    pop, ages = {}, {}
    for r in c.obs(src + "%"):
        b = bashki_of(r["row"]) if not r["row"].startswith("Gjithsej") else None
        if not b:
            continue
        rest = r["col"].split(" | ")[1:]
        g = "total" if len(rest) <= 1 else gender_of(rest[0])
        age = "Gjithsej" if len(rest) <= 1 else rest[-1]
        if age.startswith("Gjithsej"):
            c.add("bashki", b, g, "population_2023", r["value"], "persons", 2023, src)
            if g == "total":
                pop[b] = r["value"]
        elif g == "total":
            ages.setdefault(b, {})[age] = r["value"]
    for b, a in ages.items():
        if pop.get(b):
            for key, ind in (("0-14", "share_0_14"), ("15-64", "share_15_64"), ("65+", "share_65_plus")):
                if key in a:
                    c.add("bashki", b, "total", ind, a[key] / pop[b] * 100, "%", 2023, src)

    # active enterprises (latest year), service share, women owners
    src = "statistikat-e-pergjithshme-dhe-rajonale/tregues-sipas-bashkive/01"
    rows, y = latest(c.obs(src + "%"))
    tot, serv = {}, {}
    for r in rows:
        b = None if _fold(r["row"]).startswith(("qarku", "gjithsej")) else bashki_of(r["row"])
        if not b:
            continue
        if "Gjithsej" in last_part(r["col"]):
            tot[b] = r["value"]
        elif "shërbimeve" in r["col"]:
            serv[b] = r["value"]
    for b, v in tot.items():
        c.add("bashki", b, "total", "active_enterprises", v, "enterprises", y, src)
        if pop.get(b):
            c.add("bashki", b, "total", "enterprises_per_1000", v / pop[b] * 1000, "per 1,000 residents", y, src,
                  "population from Census 2023")
        if b in serv and v:
            c.add("bashki", b, "total", "service_enterprises_share", serv[b] / v * 100, "%", y, src)
    src = "statistikat-e-pergjithshme-dhe-rajonale/tregues-sipas-bashkive/03"
    rows, y = latest(c.obs(src + "%"))
    t3, f3 = {}, {}
    for r in rows:
        b = None if _fold(r["row"]).startswith(("qarku", "gjithsej")) else bashki_of(r["row"])
        if b:
            (f3 if gender_of(last_part(r["col"])) == "female" else t3 if "Gjithsej" in r["col"] else {})[b] = r["value"]
    for b in t3:
        if t3[b] and b in f3:
            c.add("bashki", b, "total", "women_owned_share", f3[b] / t3[b] * 100, "%", y, src)

    # building permits: sum of the last four quarters (title-case rows are municipalities)
    for num, ind, unit in (("06", "building_permits_4q", "permits"), ("07", "permit_area_4q", "m²")):
        src = f"statistikat-e-pergjithshme-dhe-rajonale/tregues-sipas-bashkive/{num}"
        rows = c.obs(src + "%")
        cols = sorted({r["col_num"] for r in rows})[-4:]
        last_col = next((r["col"] for r in rows if r["col_num"] == cols[-1]), "") if cols else ""
        sums = {}
        for r in rows:
            label = last_part(r["row"])
            if r["col_num"] in cols and label != label.upper():
                b = bashki_of(label)
                if b:
                    sums[b] = sums.get(b, 0) + r["value"]
        for b, v in sums.items():
            c.add("bashki", b, "total", ind, v, unit, f"4 quarters to {last_col}", src)
            if ind == "building_permits_4q" and pop.get(b):
                c.add("bashki", b, "total", "building_permits_per_10k", v / pop[b] * 10000,
                      "per 10,000 residents", f"4 quarters to {last_col}", src)

    # births and deaths
    src = "treguesit-demografike-dhe-sociale/lindjet-vdekjet-dhe-martesat/02"
    rows, y = latest(c.obs(src + "%"))
    bd = {}
    for r in rows:
        b = bashki_of(r["row"])
        if b:
            bd.setdefault(b, {})["births" if "Lindje" in r["col"] else "deaths"] = r["value"]
    for b, v in bd.items():
        if pop.get(b) and "births" in v and "deaths" in v:
            c.add("bashki", b, "total", "births_per_1000", v["births"] / pop[b] * 1000, "per 1,000", y, src)
            c.add("bashki", b, "total", "natural_increase_per_1000", (v["births"] - v["deaths"]) / pop[b] * 1000,
                  "per 1,000", y, src)

    # county-level indicators repeated for each municipality in the county
    for ind in ("household_consumption", "gdp_per_capita", "cars_per_1000", "cars_growth_5y_pct",
                "population_growth_proj_pct", "born_elsewhere_share"):
        for q, v, unit, period, src in [(r[1], r[4], r[5], r[6], r[7]) for r in c.rows
                                        if r[0] == "qark" and r[3] == ind and r[2] == "total"]:
            for b in BASHKI.get(q, []):
                c.add("bashki", b, "total", f"county_{ind}", v, unit, period, src,
                      "value of the county the municipality is in")


# --------------------------------------------------------------------------- people

EDU = ["No school or primary", "Lower secondary (8/9-year)", "Upper secondary", "Tertiary"]


def education_level(c):
    src = "censet/censet-e-popullsise-dhe-banesave/17_tab_17"
    mapping = [("Nuk kanë ndjekur", 0), ("Asnjë nivel", 0), ("Arsimi Fillor", 0), ("7/8/9", 1),
               ("e ulët teknike", 1), ("Shkollë e mesme", 2), ("Short cycle", 3), ("Bachelor", 3),
               ("Master", 3), ("Doctorate", 3)]
    counts, prime = {}, {}
    for r in c.obs(src + "%"):
        parts = r["row"].split(" | ")
        g = gender_of(parts[0])
        lvl = next((i for k, i in mapping if k in last_part(r["col"])), None)
        if lvl is None:
            continue
        if parts[-1].startswith("Gjithsej"):
            counts.setdefault(g, [0] * 4)[lvl] += r["value"]
        else:
            a = age_of(parts[-1])
            if a and 25 <= a[0] and a[1] <= 54:
                prime.setdefault(g, [0] * 4)[lvl] += r["value"]
    for g, cs in counts.items():
        total = sum(cs)
        for i, v in enumerate(cs):
            c.add("education_level", EDU[i], g, "population_15_plus", v, "persons", 2023, src)
            c.add("education_level", EDU[i], g, "share_of_adults", v / total * 100, "%", 2023, src)
            if prime.get(g) and v:
                c.add("education_level", EDU[i], g, "prime_age_share", prime[g][i] / v * 100, "% aged 25-54",
                      2023, src)

    src = "kushtet-sociale/anketa-e-buxhetit-te-njesive-ekonomike-familjare/02"
    rows, y = latest(c.obs(src + "%"))
    hbs = [("Asnjë", 0), ("8/9", 1), ("Mesëm", 2), ("lartë", 3)]
    for r in rows:
        lvl = next((i for k, i in hbs if k in r["row"]), None)
        if lvl is not None:
            c.add("education_level", EDU[lvl], "total", "household_consumption", r["value"], "ALL per month", y,
                  src, "by education of the household head")

    src = "tregu-i-punes-dhe-arsimi/te-dhena-administrative-te-tregut-te-punes/01"
    rows, y = latest(c.obs(src + "%"))
    adm = [("8/9", 1), ("mesëm", 2), ("lartë", 3)]
    for r in rows:
        lvl = next((i for k, i in adm if k in r["row"]), None)
        if lvl is not None:
            c.add("education_level", EDU[lvl], "total", "registered_jobseekers", r["value"], "persons", y, src)
            base = counts.get("total", [0] * 4)[lvl]
            if base:
                c.add("education_level", EDU[lvl], "total", "jobseekers_per_1000", r["value"] / base * 1000,
                      "per 1,000 adults with this education", y, src,
                      "8/9-year jobseekers include people with less schooling" if lvl == 1 else "")


def marital_status(c):
    src = "censet/censet-e-popullsise-dhe-banesave/03_tab_3_"
    names = [("Beqar", "Never married"), ("martuar", "Married"), ("divorcuar", "Divorced or separated"),
             ("I/e ve", "Widowed")]
    adults, prime = {}, {}
    for r in c.obs(src + "%"):
        parts = r["row"].split(" | ")
        a = age_of(parts[-1])
        name = next((n for k, n in names if k in last_part(r["col"])), None)
        if not a or not name or a[0] < 15:
            continue
        g = gender_of(parts[0])
        adults[(g, name)] = adults.get((g, name), 0) + r["value"]
        if 25 <= a[0] and a[1] <= 54:
            prime[(g, name)] = prime.get((g, name), 0) + r["value"]
    for (g, name), v in adults.items():
        c.add("marital_status", name, g, "population_15_plus", v, "persons", 2023, src)
        if v:
            c.add("marital_status", name, g, "prime_age_share", prime.get((g, name), 0) / v * 100,
                  "% aged 25-54", 2023, src)


def _silc_children(c):
    src = "kushtet-sociale/anketa-e-te-ardhurave-dhe-nivelit-te-jeteses-aanj/07"
    rows, y = latest(c.obs(src + "%"))
    out = {}
    for r in rows:
        out["with" if "me fëmijë" in r["row"] else "without"] = (r["value"], y, src)
    return out


FAMILY = [("Një person", "One person"), ("Disa persona", "Several unrelated people"),
          ("Dy ose më shumë", "Two or more families"), ("Çift i martuar pa", "Married couple, no children"),
          ("Çift i martuar me", "Married couple with children"),
          ("Çift i martuar, pa", "Married couple, no children"), ("Çift i martuar, me", "Married couple with children"),
          ("Çift në bashkëjetesë pa", "Cohabiting couple, no children"),
          ("Çift në bashkëjetesë me", "Cohabiting couple with children"),
          ("Çift në bashkëjetesë, pa", "Cohabiting couple, no children"),
          ("Çift në bashkëjetesë, me", "Cohabiting couple with children"), ("Nënë/", "Single parent")]


def family_name(label):
    name = next((n for k, n in FAMILY if label.startswith(k)), label)
    return name + (", with other relatives" if "jo anëtarë" in label else "")


def family_type(c):
    silc = _silc_children(c)
    src = "censet/censet-e-popullsise-dhe-banesave/28_tab_27"
    hh, members = {}, {}
    rows = c.obs(src + "%")
    sizes = _numeric_header(rows, "Lloji")  # columns 1, 2, 3, 4, 5+ by household size
    total_col = min(sizes) - 1 if sizes else None
    for r in rows:
        if r["row"].startswith(("Gjithsej", "Lloji")):
            continue
        if r["col"].startswith("Numri gjithsej"):
            members[r["row"]] = r["value"]
        elif r["col_num"] == total_col:
            hh[r["row"]] = r["value"]
    for t, n in hh.items():
        name = family_name(t)
        c.add("family_type", name, "total", "households", n, "households", 2023, src)
        if members.get(t) and n:
            c.add("family_type", name, "total", "avg_household_size", members[t] / n, "persons", 2023, src)
        kind = ("with" if re.search(r"me fëmijë|Nënë/baba|Nënë/Baba", t) else
                "without" if re.search(r"pa fëmijë|Një person", t) else None)
        if kind and kind in silc:
            v, y, s = silc[kind]
            c.add("family_type", name, "total", "poverty_risk", v, "%", y, s,
                  f"SILC rate for households {kind} dependent children")


def _numeric_header(rows, label_prefix):
    """Census tables with a numeric header row (1, 2, 3 ... / 0, 1, 2 ...) that was read as data."""
    head = {r["col_num"]: r["value"] for r in rows if r["row"].startswith(label_prefix)}
    if not head:
        return {}
    last = max(head)
    names = {cn: str(int(v)) for cn, v in head.items()}
    names[last + 1] = f"{int(head[last]) + 1}+"
    return names


def children_count(c):
    silc = _silc_children(c)
    src = "censet/censet-e-popullsise-dhe-banesave/30_tab_29"
    rows = c.obs(src + "%")
    names = _numeric_header(rows, "Lloji")
    tot = {names[r["col_num"]]: r["value"] for r in rows if r["row"].startswith("Gjithsej") and r["col_num"] in names}
    allf = sum(tot.values())
    for k, v in tot.items():
        seg = f"{k} children" if k != "1" else "1 child"
        c.add("children_count", seg, "total", "families", v, "family nuclei", 2023, src)
        c.add("children_count", seg, "total", "share_of_families", v / allf * 100, "%", 2023, src)
        kind = "without" if k == "0" else "with"
        if kind in silc:
            vv, y, s = silc[kind]
            c.add("children_count", seg, "total", "poverty_risk", vv, "%", y, s,
                  f"SILC rate for households {kind} dependent children")


def housing_and_household_size(c):
    src = "censet/censet-e-popullsise-dhe-banesave/29_tab_28"
    rows = c.obs(src + "%")
    names = _numeric_header(rows, "Lloji")
    tenure = [("Pronar", "Owner"), ("Qiramarrës", "Tenant"), ("Marrëveshje", "Other arrangement")]
    total_col = min(names) - 1 if names else None
    data = {}
    for r in rows:
        parts = r["row"].split(" | ")
        if len(parts) != 2:
            continue
        dwelling, ten = parts
        name = next((n for k, n in tenure if k in ten), "All" if ten.startswith("Gjithsej") else None)
        if name:
            data.setdefault((dwelling.split(" ")[0], name), {})[r["col_num"]] = r["value"]
    for (dw, name), cols in data.items():
        if dw != "Gjithsej":
            continue
        n = cols.get(total_col)
        if name != "All" and n:
            c.add("housing_tenure", name, "total", "households", n, "households", 2023, src)
            size = sum(int(names[k].rstrip("+")) * v for k, v in cols.items() if k in names)
            c.add("housing_tenure", name, "total", "avg_household_size", size / n, "persons", 2023, src,
                  "the largest size group is counted at its lower bound")
        if name == "All":
            # households by size, to join the HBS household_size segments
            for k, v in cols.items():
                if k in names:
                    size = names[k]
                    seg = "1 person" if size == "1" else f"{size} people"
                    c.add("household_size", seg, "total", "households", v, "households", 2023, src)
    # consumption per person for household sizes
    for row in [r for r in c.rows if r[0] == "household_size" and r[3] == "household_consumption"]:
        m = re.search(r"(\d+)", row[1])
        size = int(m.group(1)) if m else None
        if size:
            c.add("household_size", row[1], "total", "consumption_per_person", row[4] / size, "ALL per month",
                  row[6], row[7], "5+ divided by 5" if "5+" in row[1] else "")


def employment_status(c, pop5):
    lfs = "tregu-i-punes-dhe-arsimi/punesimi-dhe-papunesia/07"
    rows, y = latest(c.obs(lfs + "%"))
    last_col = max((r["col_num"] for r in rows), default=None)
    q = next((r["period"] for r in rows if r["col_num"] == last_col), y)
    vals = {}
    for r in rows:
        if r["col_num"] == last_col:
            lab = _fold(r["row"])
            for key, name in (("te punesuar 15", "Employed"), ("te papune 15", "Unemployed"),
                              ("inaktive 15", "inactive")):
                if key in lab:
                    vals[name] = r["value"]
    unit = "thousand persons" if vals and max(vals.values()) < 10000 else "persons"
    for name in ("Employed", "Unemployed"):
        if name in vals:
            c.add("employment_status", name, "total", "people_15_plus", vals[name], unit, q, lfs)
    # inactive 15-64 = population 15-64 - employed 15-64 - unemployed (almost all unemployed are 15-64)
    emp1564 = next((r["value"] for r in rows if r["col_num"] == last_col and "15-64" in r["row"]), None)
    p1564 = sum(v for a, v in pop5.get("total", {}).items() if a[0] >= 15 and a[1] <= 64)
    inactive_1564 = p1564 - emp1564 - vals.get("Unemployed", 0) if emp1564 and p1564 else None

    src = "tregu-i-punes-dhe-arsimi/punesimi-dhe-papunesia/08"
    rows = [r for r in c.obs(src + "%") if gender_of(last_part(r["row"])) == "total"]
    last_q = max((r["row_num"] for r in rows), default=None)
    scale = 100 if rows and max(r["value"] for r in rows) <= 1 else 1
    inactive = [("dekurajuar", "Discouraged"), ("Studentë", "Student"), ("pension", "Retired"),
                ("shtëpiake", "Homemaker"), ("paaftësi", "Permanently disabled"), ("tjerë", "Other inactive")]
    for r in rows:
        if r["row_num"] != last_q:
            continue
        name = next((n for k, n in inactive if k in r["col"]), None)
        if name:
            c.add("employment_status", name, "total", "share_of_inactive_15_64", r["value"] * scale, "%", r["period"], src)
            if name == "Retired":
                continue  # counted from pensions below: most retirees are over 64
            if inactive_1564:
                c.add("employment_status", name, "total", "people_15_plus", inactive_1564 * r["value"] * scale / 100,
                      unit, q, src, "ages 15-64: inactive population times this group's share")
    pensioners = sum(r[4] for r in c.rows if r[0] == "pension_type" and r[3] == "pensioners"
                     and r[1].startswith("Old-age"))
    if pensioners:
        c.add("employment_status", "Retired", "total", "people_15_plus", pensioners, "persons", None,
              "kushtet-sociale/mbrojtja-sociale/01-02", "old-age pensioners, urban and rural")

    src = "kushtet-sociale/anketa-e-te-ardhurave-dhe-nivelit-te-jeteses-aanj/03"
    rows, y = latest(c.obs(src + "%"))
    for r in rows:
        if "punësuar" in r["row"] and not r["row"].startswith("Jo"):
            c.add("employment_status", "Employed", "total", "poverty_risk", r["value"], "%", y, src)
        else:
            for name in ["Unemployed"] + [n for _, n in inactive]:
                c.add("employment_status", name, "total", "poverty_risk", r["value"], "%", y, src,
                      "SILC rate for everyone not in employment")

    # typical monthly income per status
    wage = next((r for r in c.rows if r[0] == "national" and r[3] == "avg_gross_wage"), None)
    if wage:
        c.add("employment_status", "Employed", "total", "typical_monthly_income", wage[4], "ALL per month", wage[6],
              wage[7], "average gross wage")
    pens = next((r for r in c.rows if r[0] == "national" and r[3] == "avg_old_age_pension"), None)
    if pens:
        c.add("employment_status", "Retired", "total", "typical_monthly_income", pens[4], "ALL per month",
              pens[6], pens[7], "average old-age pension, urban and rural weighted")
    src = "kushtet-sociale/mbrojtja-sociale/05"
    rows, y = latest([r for r in c.obs(src + "%") if "Lekë" in r["row"]])
    for r in rows:
        c.add("employment_status", "Unemployed", "total", "typical_monthly_income", r["value"], "ALL per month", y,
              src, "unemployment benefit (only paid to registered recipients)")


def pension_type(c):
    kinds = [("pleqërie", "Old-age"), ("invaliditeti", "Disability"), ("familjare", "Family")]
    counts = {}
    for area, num in (("urban", "01"), ("rural", "02")):
        src = f"kushtet-sociale/mbrojtja-sociale/{num}"
        rows, y = latest(c.obs(src + "%"))
        for r in rows:
            kind = next((n for k, n in kinds if k in r["row"]), None)
            if not kind:
                continue
            seg = f"{kind} pension, {area}"
            if last_part(r["row"]).startswith("Gjithsej"):
                counts[seg] = r["value"]
                c.add("pension_type", seg, "total", "pensioners", r["value"], "persons", y, src)
            elif last_part(r["row"]).startswith("Femra"):
                fem = r["value"]
                counts.setdefault(seg + "#f", fem)
    for seg in [s for s in counts if not s.endswith("#f")]:
        if counts.get(seg) and seg + "#f" in counts:
            c.add("pension_type", seg, "total", "female_share", counts[seg + "#f"] / counts[seg] * 100, "%",
                  None, "kushtet-sociale/mbrojtja-sociale/01-02")
    src = "kushtet-sociale/mbrojtja-sociale/04"
    rows, y = latest(c.obs(src + "%"))
    amounts = {}
    for r in rows:
        kind = next((n for k, n in kinds if k in r["row"]), None)
        if kind:
            area = "rural" if r["row"].startswith("Fshat") else "urban"
            seg = f"{kind} pension, {area}"
            amounts[seg] = r["value"]
            c.add("pension_type", seg, "total", "avg_pension", r["value"], "ALL per month", y, src)
    # weighted old-age pension, used as retired income
    ou, orr = "Old-age pension, urban", "Old-age pension, rural"
    if all(k in amounts and counts.get(k) for k in (ou, orr)):
        avg = (amounts[ou] * counts[ou] + amounts[orr] * counts[orr]) / (counts[ou] + counts[orr])
        c.add("national", "Albania", "total", "avg_old_age_pension", avg, "ALL per month", y, src,
              "urban and rural weighted by number of pensioners")


# --------------------------------------------------------------------------- businesses

def _section(label):
    m = re.match(r"\s*([A-S])\s*[.|]", label)
    return m.group(1) if m else None


def business_sector(c):
    names = {}
    src = "tregu-i-punes-dhe-arsimi/kosto-e-punes/01"
    for r in c.obs(src + "%"):
        s = _section(r["row"])
        if s and "mujore" in r["col"]:
            names[s] = f"{s} {last_part(r['row'])}"
            c.add("business_sector", names[s], "total", "labour_cost_monthly", r["value"], "ALL per month", None,
                  src, "Labour Cost Survey")

    def seg(s, label):
        return names.setdefault(s, f"{s} {label}")

    # the sheet holds three blocks, each opened by its own total row: Gjithsej, Meshkuj, Femra
    src = "tregu-i-punes-dhe-arsimi/struktura-e-te-ardhurave-nga-puna/01"
    block = "total"
    for r in sorted(c.obs(src + "%", "Sheet1"), key=lambda r: (r["row_num"], r["col_num"])):
        block = {"Gjithsej": "total", "Meshkuj": "male", "Femra": "female"}.get(r["row"].strip(), block)
        s = _section(r["row"])
        if s and r["col"].startswith("Gjithsej"):
            c.add("business_sector", seg(s, r["row"][3:]), block, "hourly_earnings", r["value"], "ALL per hour",
                  2022, src, "Structure of Earnings Survey 2022")

    src = "industria-tregtia-dhe-sherbimet/statistika-mbi-ngjarjet-demografike-te-ndermarrjeve/04"
    rows, y = latest(c.obs(src + "%"))
    for r in rows:
        s = _section(r["row"])
        if s and ">=10" in r["col"]:
            c.add("business_sector", seg(s, last_part(r["row"])), "total", "firms_10plus_share", r["value"],
                  "% of active enterprises", y, src)
        if s and last_part(r["col"]).startswith("0 "):
            c.add("business_sector", seg(s, last_part(r["row"])), "total", "no_employee_share", r["value"],
                  "% of active enterprises", y, src)

    # Structural business statistics: only groups that match one NACE section
    src = "industria-tregtia-dhe-sherbimet/statistikat-strukturore-te-ndermarrjeve-ekonomike/02"
    rows, y = latest(c.obs(src + "%"))
    codes = {"05-09": "B", "10-32": "C", "41-43": "F", "45; 46; 47": "G", "55; 56": "I"}
    sbs = {}
    for r in rows:
        s = next((v for k, v in codes.items() if r["row"].endswith(k)), None)
        if s:
            key = "enterprises" if "ndërmarrjeve" in r["col"] else "employed" if "punësuarve" in r["col"] else \
                "value_added" if "Vlera e shtuar" in r["col"] else None
            if key:
                sbs.setdefault(s, {})[key] = r["value"]
    for s, v in sbs.items():
        name = seg(s, s)
        if "enterprises" in v:
            c.add("business_sector", name, "total", "enterprises", v["enterprises"], "enterprises", y, src)
        if v.get("employed"):
            c.add("business_sector", name, "total", "employed", v["employed"], "persons", y, src)
            if "value_added" in v:
                c.add("business_sector", name, "total", "value_added_per_employee",
                      v["value_added"] * 1e6 / v["employed"], "ALL per year", y, src)
            if v.get("enterprises"):
                c.add("business_sector", name, "total", "employees_per_enterprise", v["employed"] / v["enterprises"],
                      "persons", y, src)


def business_group(c):
    src = "industria-tregtia-dhe-sherbimet/regjistrat-e-biznesit/02"
    rows, y = latest(c.obs(src + "%"))
    data = {}
    for r in sorted(rows, key=lambda r: r["col_num"]):
        name = last_part(r["row"])
        if name in ("Gjithsej", "Prodhuesit e të mirave", "Prodhuesit e shërbimeve"):
            continue
        col = last_part(r["col"])
        key = ("total" if col.startswith("Gjithsej") else "foreign" if col.startswith("Të huaja") else
               "new" if "regjistruar" in col else None)
        d = data.setdefault(name, {})
        if key == "foreign":  # "foreign and joint" + "foreign" are separate ownership groups
            d["foreign"] = d.get("foreign", 0) + r["value"]
        elif key and key not in d:  # the first column of a block is its total
            d[key] = r["value"]
    for name, v in data.items():
        if v.get("total"):
            c.add("business_group", name, "total", "active_units", v["total"], "legal units", y, src)
            if "foreign" in v:
                c.add("business_group", name, "total", "foreign_owned_share", v["foreign"] / v["total"] * 100, "%", y,
                      src, "foreign and joint ownership")
            if "new" in v:
                c.add("business_group", name, "total", "new_units_share", v["new"] / v["total"] * 100,
                      "% registered this year", y, src)


SIZES = [("Mikro", "Micro (1-9)"), ("Vogla", "Small (10-49)"), ("Mesme", "Medium (50-249)"),
         ("Mëdha", "Large (250+)")]


def enterprise_size(c):
    src = "industria-tregtia-dhe-sherbimet/statistikat-strukturore-te-ndermarrjeve-ekonomike/03"
    rows, y = latest(c.obs(src + "%"))
    data = {}
    for r in rows:
        name = next((n for k, n in SIZES if k in r["row"]), None)
        if not name:
            continue
        key = ("enterprises" if "ndërmarrjeve" in r["col"] else "employed" if "punësuarve" in r["col"] else
               "turnover" if "Shitjet" in r["col"] else "value_added" if "Vlera e shtuar" in r["col"] else None)
        if key:
            data.setdefault(name, {})[key] = r["value"]
    for name, v in data.items():
        if v.get("enterprises"):
            c.add("enterprise_size", name, "total", "enterprises", v["enterprises"], "enterprises", y, src)
            if "turnover" in v:
                c.add("enterprise_size", name, "total", "turnover_per_enterprise", v["turnover"] * 1e6 / v["enterprises"],
                      "ALL per year", y, src)
        if v.get("employed"):
            c.add("enterprise_size", name, "total", "employed", v["employed"], "persons", y, src)
            if "value_added" in v:
                c.add("enterprise_size", name, "total", "value_added_per_employee",
                      v["value_added"] * 1e6 / v["employed"], "ALL per year", y, src)

    def by_size(label):
        m = re.match(r"\s*(\d[\d ]*)", label.replace("mbi ", ""))
        n = int(m.group(1).replace(" ", "")) if m else None
        if n is None:
            return None
        return "Small (10-49)" if n < 50 else "Medium (50-249)" if n < 250 else "Large (250+)"

    for src, ind, unit, col_test, note in (
            ("tregu-i-punes-dhe-arsimi/kosto-e-punes/02", "labour_cost_monthly", "ALL per month",
             lambda c_: "mujore" in c_, "Labour Cost Survey"),
            ("tregu-i-punes-dhe-arsimi/struktura-e-te-ardhurave-nga-puna/03", "hourly_earnings", "ALL per hour",
             lambda c_: c_.startswith("Gjithsej"), "Structure of Earnings Survey 2022")):
        vals = {}
        for r in c.obs(src + "%"):
            if col_test(r["col"]) and not r["row"].startswith("10 të punësuar e më shumë"):
                s = by_size(r["row"])
                if s:
                    vals.setdefault(s, []).append(r["value"])
        for s, vs in vals.items():
            c.add("enterprise_size", s, "total", ind, sum(vs) / len(vs), unit, 2022 if "hourly" in ind else None, src,
                  note + ("; simple mean of the 250+ size classes" if len(vs) > 1 else ""))


def legal_form(c):
    src = "industria-tregtia-dhe-sherbimet/regjistrat-e-biznesit/01"
    rows, y = latest(c.obs(src + "%"))
    forms = [("Fermerë", "Farmers"), ("Persona Fizikë", "Natural persons (self-employed)"),
             ("Përgjegjësi të Kufizuar", "Limited liability company (SHPK)"), ("Aksionare", "Joint-stock company (SHA)"),
             ("publike", "Public enterprises and administration"), ("OJF", "NGOs and international organisations"),
             ("të tjera", "Other companies")]
    data = {}
    for r in rows:
        name = next((n for k, n in forms if k in last_part(r["row"])), None)
        if not name:
            continue
        col = r["col"]
        key = ("total" if col.startswith("Numër") else
               "women" if "gra" in col.lower() and "Numër" in col else
               "new" if "regjistruar" in col and not col.endswith("%") else None)
        if key:
            data.setdefault(name, {})[key] = r["value"]
    for name, v in data.items():
        if v.get("total"):
            c.add("legal_form", name, "total", "active_units", v["total"], "legal units", y, src)
            if "women" in v:
                c.add("legal_form", name, "total", "women_owned_share", v["women"] / v["total"] * 100, "%", y, src)


def foreign_residents(c):
    for dim, num in (("residence_reason", "03"), ("foreign_residents", "04")):
        src = f"treguesit-demografike-dhe-sociale/migrimi-dhe-integrimi-i-migranteve/{num}"
        rows = c.obs(src + "%")
        first_row = {}
        for r in rows:
            first_row[r["row"]] = min(first_row.get(r["row"], 10 ** 9), r["row_num"])
        rows = [r for r in rows if r["row_num"] == first_row[r["row"]]]  # counts, not the % block
        rows_l, y = latest(rows)
        first_y = min((year_of(r["period"]) for r in rows if year_of(r["period"])), default=None)
        first = {r["row"]: r["value"] for r in rows if year_of(r["period"]) == first_y}
        for r in rows_l:
            if r["row"].startswith("Gjithsej"):
                continue
            c.add(dim, r["row"], "total", "residence_permits", r["value"], "persons", y, src)
            if first.get(r["row"]) and y != first_y:
                c.add(dim, r["row"], "total", "permits_growth_pct", (r["value"] / first[r["row"]] - 1) * 100, "%",
                      f"{first_y}-{y}", src)


# --------------------------------------------------------------------------- more on existing dimensions

def age_extras(c, pop5):
    # earnings by age (SES 2022), turned into a monthly estimate with the latest average wage
    src = "tregu-i-punes-dhe-arsimi/struktura-e-te-ardhurave-nga-puna/03"
    rows = [r for r in c.obs(src + "%")]
    for g, label in (("total", "Gjithsej"), ("male", "Meshkuj"), ("female", "Femra")):
        base = {last_part(r["col"]): r["value"] for r in rows if r["row"] == label}
        total = next((v for k, v in base.items() if k.startswith("Total") or k.startswith("Gjithsej")), None)
        groups = {}
        for r in rows:
            if r["row"] == label and not r["col"].startswith("Gjithsej"):
                head = r["col"].split(" | ")[0].replace("Më pak se 30", "18-29").replace("mbi 60", "60+")
                a = age_of(head)
                if a:
                    groups[a] = r["value"]
        wage = next((r[4] for r in c.rows if r[0] == "gender" and r[3] == "avg_gross_wage" and r[2] == g), None)
        tot_h = next((r["value"] for r in rows if r["row"] == label and r["col"].startswith("Gjithsej")), None)
        for band, (v, mapped) in rates_to_bands(groups).items():
            c.add("age_band", band, g, "hourly_earnings", v, "ALL per hour", 2022, src,
                  "SES 2022 age groups <30/30-39/40-49/50-59/60+")
            if wage and tot_h:
                c.add("age_band", band, g, "est_monthly_wage", wage * v / tot_h, "ALL per month", 2025, src,
                      "latest average gross wage scaled by the SES 2022 age profile of hourly earnings")

    # returned migrants since 2011, share of the age group (Census 2023)
    src = "censet/censet-e-popullsise-dhe-banesave/13_tab_13"
    ret = {"total": {}, "male": {}, "female": {}}
    for r in c.obs(src + "%"):
        parts = r["row"].split(" | ")
        a = age_of(parts[-1])
        if a and last_part(r["col"]).startswith("Gjith"):
            ret[gender_of(parts[0])][a] = r["value"]
    cens = {"total": {}, "male": {}, "female": {}}
    for r in c.obs("censet/censet-e-popullsise-dhe-banesave/06_tab_6%"):
        if r["col"].endswith("Gjithsej Total"):
            parts = r["row"].split(" | ")
            a = age_of(parts[-1])
            if a:
                cens[gender_of(parts[0])][a] = r["value"]
    for g in ret:
        rb, pb = counts_to_bands(ret[g]), counts_to_bands(cens[g])
        for band, v in rb.items():
            if pb.get(band):
                c.add("age_band", band, g, "returned_migrants_share", v / pb[band] * 100, "%", 2023, src,
                      "people who came back from abroad since 2011")

    # registered unemployed jobseekers per 1,000
    src = "tregu-i-punes-dhe-arsimi/te-dhena-administrative-te-tregut-te-punes/01"
    rows, y = latest(c.obs(src + "%"))
    rates = {}
    for r in rows:
        a = age_of(r["row"])
        if a:
            p = sum(v * max(0, min(a[1], k[1]) - max(a[0], k[0]) + 1) / (k[1] - k[0] + 1)
                    for k, v in pop5.get("total", {}).items())
            if p:
                rates[a] = r["value"] / p * 1000
    for band, (v, mapped) in rates_to_bands(rates).items():
        c.add("age_band", band, "total", "jobseekers_per_1000", v, "per 1,000 residents", y, src,
              "mapped from groups 16-19 / 20-34 / 35+")


def gender_extras(c, pop5):
    src = "kushtet-sociale/perdorimi-i-teknologjise-se-informacionit-dhe-komunikimit-tik-ne-familje-dhe-nga-individet/05"
    rows, y = latest([r for r in c.obs(src + "%") if last_part(r["col"]).startswith("Gjatë")])
    for r in rows:
        g = gender_of(r["row"])
        if g != "total":
            c.add("gender", g, g, "internet_users_share", r["value"], "%", y, src)

    src = "tregu-i-punes-dhe-arsimi/struktura-e-te-ardhurave-nga-puna/03"
    for r in c.obs(src + "%"):
        g = gender_of(r["row"])
        if g != "total" and r["col"].startswith("Gjithsej"):
            c.add("gender", g, g, "hourly_earnings", r["value"], "ALL per hour", 2022, src)

    for ind in ("tertiary_share", "headship_rate", "married_share"):
        # population-weighted average over adult bands
        vals = [(r[1], r[2], r[4]) for r in c.rows if r[0] == "age_band" and r[3] == ind and r[2] != "total"]
        pops = {(r[1], r[2]): r[4] for r in c.rows if r[0] == "age_band" and r[3] == "population"}
        for g in ("male", "female"):
            num = sum(v * pops.get((b, g), 0) for b, gg, v in vals if gg == g)
            den = sum(pops.get((b, g), 0) for b, gg, v in vals if gg == g)
            if den:
                c.add("gender", g, g, ind, num / den, "%", 2023, "censet/censet-e-popullsise-dhe-banesave/",
                      "adults 18+, averaged over age bands")

    src = "industria-tregtia-dhe-sherbimet/regjistrat-e-biznesit/04"
    rows, y = latest(c.obs(src + "%"))
    tot = next((r["value"] for r in rows if r["row"].endswith("Gjithsej") and r["col"].startswith("Njësitë ligjore Legal")), None)
    women = next((r["value"] for r in rows if r["row"].endswith("Gjithsej") and "gra" in r["col"]), None)
    if tot and women:
        c.add("gender", "female", "female", "business_owner_share", women / tot * 100, "% of active legal units", y,
              src, "owner or administrator")
        c.add("gender", "male", "male", "business_owner_share", (tot - women) / tot * 100, "% of active legal units",
              y, src, "units without a woman owner/administrator")


def qark_extras(c):
    src = "censet/censusi-i-bujqesise/01_tab_1_1"
    popq = {r[1]: r[4] for r in c.rows if r[0] == "qark" and r[3] == "population" and r[2] == "total"}
    for r in c.obs(src + "%"):
        q = qark_of(r["row"])
        if not q:
            continue
        if r["col"].startswith("Numri"):
            c.add("qark", q, "total", "farms", r["value"], "farms", 2012, src, "Agriculture Census 2012")
            if popq.get(q):
                c.add("qark", q, "total", "farms_per_1000", r["value"] / popq[q] * 1000, "per 1,000 residents", 2012,
                      src, "farms 2012 over population 2026")
        elif "Bujqësore" in r["col"]:
            c.add("qark", q, "total", "farm_land_ha", r["value"], "ha", 2012, src, "Agriculture Census 2012")

    src = "treguesit-demografike-dhe-sociale/lindjet-vdekjet-dhe-martesat/05"
    rows = [r for r in c.obs(src + "%") if "GJITHSEJ" in r["col"]]
    rows, y = latest(rows, key=lambda r: re.search(r"\d{4}", r["col"]).group(0) if re.search(r"\d{4}", r["col"]) else "")
    for r in rows:
        q = qark_of(r["row"])
        if q and popq.get(q):
            c.add("qark", q, "total", "births_per_1000", r["value"] / popq[q] * 1000, "per 1,000", y, src)


def build_more(c, pop5):
    return [
        ("pensions", lambda: pension_type(c)),
        ("age extras", lambda: age_extras(c, pop5)),
        ("gender extras", lambda: gender_extras(c, pop5)),
        ("county extras", lambda: qark_extras(c)),
        ("municipalities", lambda: bashki(c)),
        ("education", lambda: education_level(c)),
        ("marital status", lambda: marital_status(c)),
        ("family type", lambda: family_type(c)),
        ("children", lambda: children_count(c)),
        ("housing & household size", lambda: housing_and_household_size(c)),
        ("employment status", lambda: employment_status(c, pop5)),
        ("business sector", lambda: business_sector(c)),
        ("business group", lambda: business_group(c)),
        ("enterprise size", lambda: enterprise_size(c)),
        ("legal form", lambda: legal_form(c)),
        ("foreign residents", lambda: foreign_residents(c)),
    ]
