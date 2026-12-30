"""Further segment dimensions: housing, household equipment, vehicles, spending,
travel, education, employers, trade and farms (called from indicators.build).

New dimensions
    area_type           urban / rural (Census 2011, pensions)
    nuts2_region        statistical regions North / Centre / South (business register, counties)
    dwelling_type       detached / semi-detached / terraced house, apartment building (Census 2023)
    dwelling_size       useful floor space classes (Census 2023)
    dwelling_age        period of construction (Census 2023)
    heating_type        main heating of the household (Census 2011)
    household_equipment durable goods and services owned by households (Census 2023)
    vehicle_type        road vehicles by type
    vehicle_fuel        passenger cars by fuel
    engine_size         passenger cars by engine volume
    vehicle_age         passenger cars by age
    building_type       new building permits by type of building
    spending_category   12 COICOP groups: budget share and inflation
    travel_purpose      trips of residents by purpose and destination
    travel_month        trips of residents by month of departure
    visitor_origin      arrivals of foreign citizens by world region
    visitor_purpose     arrivals of foreign citizens by purpose
    school_level        enrolment by level of education, public and private
    field_of_study      university students and graduates by field
    university          students by public university
    employer_sector     employees paying social insurance, public / private sector
    business_ownership  domestic, EU-owned and non-EU-owned enterprises
    trade_partner       exports and imports by partner country
    trade_product       exports and imports by product group
    farm_size           farms by utilised agricultural area (Agriculture Census 2012)
    farm_manager_age    farm managers by age (Agriculture Census 2012)
    citizenship         residents by type of citizenship (Census 2023; market sizing only)
    residence_duration  residence permits by length
    internet_device     devices used to go online

Also adds household equipment, returned migrants and dwelling indicators to qark.
"""
import re

from indicators import QARQE, _fold, latest, qark_of, year_of

CENSUS = "censet/censet-e-popullsise-dhe-banesave/"


def _en(label):
    """English half of bilingual labels like 'Shtëpi individuale Detached house' or 'Naftë/Diesel'."""
    part = label.split(" | ")[-1].strip()
    if "/" in part:
        return part.split("/")[-1].strip().strip("*").strip()
    return part


def _bilingual(label, known):
    """Pick the English name from `known` {albanian_fragment: english} for a bilingual label."""
    low = _fold(label)
    for frag, name in known:
        if _fold(frag) in low:
            return name
    return None


def _first_col(rows):
    """{row label: value in the left-most column}."""
    out = {}
    for r in sorted(rows, key=lambda r: r["col_num"]):
        out.setdefault(r["row"], r["value"])
    return out


def _growth(new, old):
    return (new / old - 1) * 100 if new is not None and old else None


def _qark_sheet(sheet):
    return qark_of(sheet.replace("Diber", "Dibër").replace("Durres", "Durrës").replace("Korce", "Korçë")
                   .replace("Kukes", "Kukës").replace("Lezhe", "Lezhë").replace("Shkoder", "Shkodër")
                   .replace("Tirane", "Tiranë").replace("Vlore", "Vlorë").replace("Gjirokaster", "Gjirokastër"))


# --------------------------------------------------------------------------- place

NUTS2 = {
    "North (AL01)": ["Dibër", "Durrës", "Kukës", "Lezhë", "Shkodër"],
    "Centre (AL02)": ["Elbasan", "Tiranë"],
    "South (AL03)": ["Berat", "Fier", "Gjirokastër", "Korçë", "Vlorë"],
}


def nuts2_region(c):
    src = "industria-tregtia-dhe-sherbimet/regjistrat-e-biznesit/04"
    rows, y = latest(c.obs(src + "%"))
    names = {"1": "North (AL01)", "2": "Centre (AL02)", "3": "South (AL03)"}
    for r in rows:
        m = re.search(r"Rajoni (\d)", r["row"])
        if not m or m.group(1) not in names:
            continue
        seg, col = names[m.group(1)], r["col"]
        if col.startswith("Njësitë ligjore Legal"):
            c.add("nuts2_region", seg, "total", "active_units", r["value"], "legal units", y, src)
            units = r["value"]
            new = next((x["value"] for x in rows if x["row"] == r["row"] and x["col"].startswith("Regjistruar")), None)
            women = next((x["value"] for x in rows if x["row"] == r["row"] and "gra" in x["col"]), None)
            if new is not None:
                c.add("nuts2_region", seg, "total", "new_units_share", new / units * 100, "%", y, src)
            if women is not None:
                c.add("nuts2_region", seg, "total", "women_owned_share", women / units * 100, "%", y, src)

    # sums and population-weighted means of county indicators
    qrows = {}
    for dim, seg, g, ind, val, unit, period, source, note in c.rows:
        if dim == "qark" and g == "total":
            qrows.setdefault(ind, {})[seg] = (val, unit, period, source)
    pop = {q: v[0] for q, v in qrows.get("population", {}).items()}
    for region, qs in NUTS2.items():
        p = sum(pop.get(q, 0) for q in qs)
        if not p:
            continue
        for ind, how in (("population", "sum"), ("cars_registered", "sum"), ("active_enterprises", "sum"),
                         ("household_consumption", "mean"), ("gdp_per_capita", "mean"),
                         ("population_growth_proj_pct", "mean"), ("born_elsewhere_share", "mean")):
            vals = qrows.get(ind, {})
            if not all(q in vals for q in qs):
                continue
            unit, period, source = vals[qs[0]][1:]
            v = (sum(vals[q][0] for q in qs) if how == "sum"
                 else sum(vals[q][0] * pop[q] for q in qs) / p)
            c.add("nuts2_region", region, "total", ind, v, unit, period, source,
                  "sum of its counties" if how == "sum" else "population-weighted mean of its counties")
        cars = qrows.get("cars_registered", {})
        if all(q in cars for q in qs):
            c.add("nuts2_region", region, "total", "cars_per_1000", sum(cars[q][0] for q in qs) / p * 1000,
                  "cars per 1,000 residents", cars[qs[0]][2], cars[qs[0]][3], "from its counties")


def area_type(c):
    """Urban / rural: Census 2011 population, households, tenure, durables; current pensions."""
    def split(src, want_row=None):
        """{row: {"Urban"|"Rural": value}} from columns like '... | Urbane Urban | Gjithsej Total'."""
        out = {}
        for r in c.obs(CENSUS + src + "%"):
            if want_row and not want_row(r["row"]):
                continue
            parts = r["col"].split(" | ")
            for i, part in enumerate(parts):
                area = "Urban" if part.startswith("Urbane") else "Rural" if part.startswith("Rurale") else None
                if area and (i == len(parts) - 1 or parts[-1].startswith("Gjithsej")):
                    out.setdefault(r["row"], {}).setdefault(area, r["value"])
        return out

    pop = split("69_1_1_1", lambda row: row.startswith("Gjithsej"))
    for row, areas in pop.items():
        for area, v in areas.items():
            c.add("area_type", area, "total", "population_2011", v, "persons", 2011, CENSUS + "69_1_1_1")
    heat = split("109_1_4_9")
    total_hh = heat.get("Gjithsej Total", {})
    for area, v in total_hh.items():
        c.add("area_type", area, "total", "households_2011", v, "households", 2011, CENSUS + "109_1_4_9")
        if area in pop.get("Gjithsej Total", {}):
            c.add("area_type", area, "total", "avg_household_size", pop["Gjithsej Total"][area] / v, "persons", 2011,
                  CENSUS + "69_1_1_1")
    # durables: rows are '<area> | <item>' with the household count in the first column
    src = CENSUS + "111_1_4_11"
    items = {"Kompjuter": "computer_share", "Lidhje interneti": "internet_share", "Lavatriçe": "washing_machine_share",
             "Kondicioner": "air_conditioner_share", "Boiler": "water_heater_share"}
    first = _first_col(c.obs(src + "%"))
    for row, v in first.items():
        parts = row.split(" | ")
        if len(parts) != 2:
            continue
        area = "Urban" if _fold(parts[0]).startswith("urban") else "Rural" if _fold(parts[0]).startswith("rural") else None
        ind = next((i for k, i in items.items() if parts[1].startswith(k)), None)
        if area and ind and total_hh.get(area):
            c.add("area_type", area, "total", ind, v / total_hh[area] * 100, "% of households", 2011, src)
    # pensions are published now, so this is the current picture
    src = "kushtet-sociale/mbrojtja-sociale/04"
    rows, y = latest(c.obs(src + "%"))
    for r in rows:
        if "pleqërie" in r["row"]:
            area = "Rural" if r["row"].startswith("Fshat") else "Urban"
            c.add("area_type", area, "total", "avg_old_age_pension", r["value"], "ALL per month", y, src)


# --------------------------------------------------------------------------- housing

DWELLING_TYPES = [("Shtëpi individuale", "Detached house"), ("pjesërisht e vecuar", "Semi-detached house"),
                  ("rend tarracor", "Row or terraced house"), ("Pallat", "Apartment building")]


def dwelling_type(c):
    src = CENSUS + "33_tab_32"
    first = _first_col(c.obs(src + "%"))
    data = {}
    for row, v in first.items():
        parts = row.split(" | ")
        if len(parts) != 2:
            continue
        name = _bilingual(parts[1], DWELLING_TYPES)
        status = ("all" if parts[0].startswith("Gjithsej") else "occupied" if "të banuara" in parts[0]
                  else "vacant" if "pabanuara" in parts[0] else None)
        if name and status:
            data.setdefault(name, {})[status] = v
    total = sum(d.get("all", 0) for d in data.values())
    for name, d in data.items():
        if not d.get("all"):
            continue
        c.add("dwelling_type", name, "total", "dwellings", d["all"], "dwellings", 2023, src)
        c.add("dwelling_type", name, "total", "share_of_dwellings", d["all"] / total * 100, "%", 2023, src)
        if "occupied" in d:
            c.add("dwelling_type", name, "total", "occupied_dwellings", d["occupied"], "dwellings", 2023, src)
            c.add("dwelling_type", name, "total", "vacant_share", (d["all"] - d["occupied"]) / d["all"] * 100,
                  "%", 2023, src, "dwellings with nobody usually living there (holiday homes, emigrants, empty)")


def _occupant_table(c, src):
    """Tab.34: rows by floor space and by year of construction, columns = number of occupants."""
    rows = c.obs(src + "%")
    head_row = "Sipërfaqja e përdorshme në metër"
    header = {r["col_num"]: r["value"] for r in rows if r["row"].startswith(head_row)}
    total_col = min((r["col_num"] for r in rows if not r["row"].startswith(head_row)), default=None)
    header.pop(total_col, None)
    out = {}
    for r in rows:
        if r["row"] not in out:
            out[r["row"]] = {}
        out[r["row"]][r["col_num"]] = r["value"]
    return header, total_col, out


SIZE_CLASSES = [("Nën 40", "Under 40 m²"), ("40 - 69", "40–69 m²"), ("70 - 99", "70–99 m²"),
                ("100 -129", "100–129 m²"), ("130 dhe", "130 m² and over")]
AGE_CLASSES = [("Para 1919", "Before 1919"), ("1919 - 1945", "1919–1945"), ("1946 - 1960", "1946–1960"),
               ("1961 - 1980", "1961–1980"), ("1981 - 2000", "1981–2000"), ("2001 - 2010", "2001–2010"),
               ("2011 - 2015", "2011–2015"), ("2016", "2016 and later")]


def dwelling_size_and_age(c):
    src = CENSUS + "35_tab_34"
    header, total_col, table = _occupant_table(c, src)
    if total_col is None:
        return
    for dim, prefix, classes in (("dwelling_size", "Sipërfaqja e përdorshme Useful", SIZE_CLASSES),
                                 ("dwelling_age", "Viti i ndërtimit", AGE_CLASSES)):
        total = next((cols.get(total_col) for row, cols in table.items()
                      if row.startswith(prefix) and row.endswith("Gjithsej Total")), None)
        for row, cols in table.items():
            if not row.startswith(prefix):
                continue
            label = row.split(" | ")[-1]
            name = next((n for k, n in classes if label.startswith(k) or k in label), None)
            if not name or not cols.get(total_col):
                continue
            n = cols[total_col]
            c.add(dim, name, "total", "occupied_dwellings", n, "dwellings", 2023, src)
            if total:
                c.add(dim, name, "total", "share_of_dwellings", n / total * 100, "%", 2023, src)
            people = sum(header[k] * v for k, v in cols.items() if k != total_col and k in header)
            counted = sum(v for k, v in cols.items() if k != total_col and k in header)
            if counted:
                c.add(dim, name, "total", "avg_occupants", people / counted, "persons", 2023, src,
                      "the largest occupant group is open-ended, so this is a lower bound")


HEATING = [("qëndrore në ndërtesë", "Central heating (building)"), ("qëndrore individuale", "Central heating (own)"),
           ("Stufë", "Stove"), ("Oxhak", "Fireplace"), ("Ngrohës elektrik", "Electric heater"),
           ("Kondicioner", "Air conditioner"), ("tjetër ngrohje", "Other heating"), ("Pa ngrohje", "No heating")]


def heating_type(c):
    src = CENSUS + "109_1_4_9"
    rows = c.obs(src + "%")
    total = urban = None
    data = {}
    for r in rows:
        col = r["col"]
        key = "total" if col.endswith("Gjithsej Total") else "urban" if "Urbane" in col else None
        if not key:
            continue
        if r["row"].startswith("Gjithsej"):
            if key == "total":
                total = r["value"]
            continue
        name = _bilingual(r["row"], HEATING)
        if name:
            data.setdefault(name, {})[key] = r["value"]
    for name, d in data.items():
        if "total" not in d:
            continue
        c.add("heating_type", name, "total", "households_2011", d["total"], "households", 2011, src)
        if total:
            c.add("heating_type", name, "total", "share_of_households", d["total"] / total * 100, "%", 2011, src)
        if d.get("urban") is not None and d["total"]:
            c.add("heating_type", name, "total", "urban_share", d["urban"] / d["total"] * 100, "%", 2011, src)


EQUIPMENT = [("Televizor", "TV"), ("TV dekoder", "TV decoder"), ("Frigorifer", "Refrigerator"),
             ("Lavatriçe", "Washing machine"), ("Pjatalarëse", "Dishwasher"), ("Boiler", "Water heater (boiler)"),
             ("Telefon fiks", "Fixed telephone"), ("Celular", "Mobile phone"), ("Mikrovalë", "Microwave oven"),
             ("Kondicioner", "Air conditioner"), ("Tharëse", "Clothes dryer"), ("Ngrirëse", "Deep freezer"),
             ("Kompjuter", "Computer"), ("Panel diellor", "Solar panel"), ("Lidhja fizike", "Fixed internet line"),
             ("Makinë", "Car")]
QARK_EQUIPMENT = {"Car": "car_ownership_share", "Computer": "computer_share", "Fixed internet line": "internet_line_share",
                  "Air conditioner": "air_conditioner_share", "Solar panel": "solar_panel_share",
                  "Dishwasher": "dishwasher_share"}


def household_equipment(c):
    src = CENSUS + "68_tab_1_33"
    hh_src = CENSUS + "61_tab_1_26"
    households = {}
    for r in sorted(c.obs(hh_src + "%"), key=lambda r: r["col_num"]):
        q = _qark_sheet(r["sheet"])
        if q and r["row"] == "Gjithsej Total":
            households.setdefault(q, r["value"])
    total_hh = sum(households.values())
    own = {}
    big = {}
    for r in c.obs(src + "%"):
        q = _qark_sheet(r["sheet"])
        name = next((n for k, n in EQUIPMENT if r["row"].startswith(k)), None)
        if not q or not name:
            continue
        if r["col"].endswith("Gjithsej Total"):
            own.setdefault(name, {})[q] = r["value"]
        elif r["col"].endswith("5+"):
            big[name] = big.get(name, 0) + r["value"]
    for name, by_q in own.items():
        n = sum(by_q.values())
        c.add("household_equipment", name, "total", "households_owning", n, "households", 2023, src)
        if total_hh:
            c.add("household_equipment", name, "total", "ownership_share", n / total_hh * 100, "% of households",
                  2023, src)
            c.add("household_equipment", name, "total", "households_without", total_hh - n, "households", 2023, src,
                  "households that do not own it yet")
        if name in big and n:
            c.add("household_equipment", name, "total", "large_household_share", big[name] / n * 100, "%", 2023, src,
                  "share of owners living in households of 5 or more")
        if name in QARK_EQUIPMENT:
            for q, v in by_q.items():
                if households.get(q):
                    c.add("qark", q, "total", QARK_EQUIPMENT[name], v / households[q] * 100, "% of households",
                          2023, src)


def returned_by_qark(c):
    src = CENSUS + "46_tab_1_11"
    pop = {seg: val for dim, seg, g, ind, val, *_ in c.rows if dim == "qark" and ind == "population" and g == "total"}
    for r in c.obs(src + "%"):
        q = _qark_sheet(r["sheet"])
        if q and r["row"] == "Gjithsej Total | Gjithsej Total" and r["col"].endswith("Gjithsej Total") and pop.get(q):
            c.add("qark", q, "total", "returned_migrants_per_1000", r["value"] / pop[q] * 1000, "per 1,000 residents",
                  "2011-2023", src, "Albanians who lived abroad and came back after 1 January 2011")


# --------------------------------------------------------------------------- vehicles

TRANSPORT = "industria-tregtia-dhe-sherbimet/transporti-aksidentet-dhe-karakteristikat-e-mjetet-rrugore/"


def _series(rows, key, value_col=None):
    """{segment: {year: value}} using the first value per segment and year."""
    out = {}
    for r in rows:
        y = year_of(r["period"])
        if y is None:
            continue
        seg = key(r)
        if seg:
            out.setdefault(seg, {}).setdefault(y, r["value"])
    return out


def _add_series(c, dim, series, indicator, unit, src, share=True, note="", growth="growth_pct", base_year=None):
    """Latest value per segment, its share of the total and growth since `base_year` (default: first year)."""
    years = sorted({y for s in series.values() for y in s})
    if not years:
        return
    top = years[-1]
    total = sum(s.get(top, 0) for s in series.values())
    for seg, s in series.items():
        if not s:
            continue
        y = max(s)
        c.add(dim, seg, "total", indicator, s[y], unit, y, src, note)
        if share and total and y == top:
            c.add(dim, seg, "total", "share_pct", s[y] / total * 100, "%", y, src)
        y0 = base_year if base_year in s else min(s)
        g = _growth(s[y], s.get(y0))
        if g is not None and y0 != y and s[y0] >= 50:
            c.add(dim, seg, "total", growth, g, "%", f"{y0}-{y}", src)


VEHICLE_TYPES = {
    "Autoveturë": "Passenger cars", "Automjet për transport të përzier": "Vans (mixed transport)", "Motor": "Motorcycles",
    "Kamion": "Trucks", "Autobus": "Buses", "Automjet për transport të veçantë": "Special transport vehicles",
    "Ciklomotor": "Mopeds", "Gjysëm rimorkio": "Semi-trailers", "Tërheqës": "Tractor units",
    "Automjet për përdorim të veçantë": "Special purpose vehicles", "Makinë bujqësore": "Agricultural machines",
    "Rimorkio për transport mallrash": "Freight trailers", "Makinë teknologjike": "Construction machines",
    "Motokarro": "Three-wheelers", "Rimorkio për transport të veçantë": "Special transport trailers",
    "Rimorkio kamperi": "Camper trailers", "Motomjet për transport të përzier": "Light mixed-transport motor vehicles",
    "Autokamp": "Motorhomes", "Rimorkio për përdorim të veçantë": "Special use trailers",
    "Rimorkio për transport pasagjerësh": "Passenger trailers", "Autokarro": "Light three-wheel trucks",
    "Motor me kosh": "Motorcycles with sidecar",
}


def vehicles(c):
    src = TRANSPORT + "13"
    rows = [r for r in c.obs(src + "%") if not r["row"].startswith(("Gjithsej", "Burimi", "Të tjera"))]
    _add_series(c, "vehicle_type", _series(rows, lambda r: VEHICLE_TYPES.get(r["row"].strip(), r["row"].strip())),
                "vehicles", "vehicles", src)

    src = TRANSPORT + "12"
    rows = [r for r in c.obs(src + "%") if r["col"].endswith("Autoveturë/Cars")
            and not r["row"].startswith(("Gjithsej", "E papërcaktuar"))]
    _add_series(c, "vehicle_fuel", _series(rows, lambda r: _en(r["row"])), "cars", "passenger cars", src)

    src = TRANSPORT + "15"
    rows = [r for r in c.obs(src + "%") if r["col"].endswith("Autoveturë/Cars") and r["row"] != "E papërcaktuar"]
    names = {"0-999": "Under 1,000 cc", "1000-1999": "1,000–1,999 cc", "2000-2999": "2,000–2,999 cc",
             "3000-3999": "3,000–3,999 cc", "4000-4999": "4,000–4,999 cc", "5000-5999": "5,000–5,999 cc",
             "≥6000": "6,000 cc and over"}
    _add_series(c, "engine_size", _series(rows, lambda r: names.get(r["row"].strip())), "cars", "passenger cars", src)

    src = TRANSPORT + "16"
    rows = [r for r in c.obs(src + "%") if r["row"].startswith("Autovetur") and "Gjithsej" not in r["col"]]
    ages = {"0 < 2": "Under 2 years", "2-5": "2–5 years", "5-10": "5–10 years", "10-20": "10–20 years",
            "> 20": "Over 20 years"}
    _add_series(c, "vehicle_age", _series(rows, lambda r: next(
        (n for k, n in ages.items() if r["col"].split(" | ")[-1].startswith(k)), None)), "cars", "passenger cars", src)


# --------------------------------------------------------------------------- building permits

BUILDINGS = [("Me një kat", "Houses, 1 floor"), ("Me dy kate", "Houses, 2 floors"),
             ("Me tre ose më shumë", "Residential, 3+ floors"), ("Rezidenca për komunitetet", "Community residences"),
             ("Hotele", "Hotels and similar"), ("zyra", "Office buildings"), ("tregtare", "Commercial buildings"),
             ("industriale", "Industrial buildings"), ("Ndërtesa të tjera", "Other non-residential")]


def _quarter_key(label):
    m = re.match(r"\s*(I{1,3}|IV)\s*-\s*(\d{2})", label)
    if not m:
        return None
    return 2000 + int(m.group(2)), ["I", "II", "III", "IV"].index(m.group(1)) + 1


def building_type(c):
    base = "industria-tregtia-dhe-sherbimet/ndertimi/"
    for num, ind, unit in (("03", "permits_4q", "permits"), ("04", "permit_area_4q", "m²"),
                           ("05", "permit_value_4q", "million ALL")):
        rows = c.obs(base + num + "%")
        data = {}
        for r in rows:
            q = _quarter_key(r["col"])
            name = _bilingual(r["row"], BUILDINGS) if re.match(r"\s*[a-e]\.", r["row"]) else None
            if q and name:
                data.setdefault(name, {})[q] = r["value"]
        for name, s in data.items():
            qs = sorted(s)
            if len(qs) < 4:
                continue
            last4, prev4 = qs[-4:], qs[-8:-4]
            cur = sum(s[k] for k in last4)
            period = f"{last4[0][0]}Q{last4[0][1]}-{last4[-1][0]}Q{last4[-1][1]}"
            c.add("building_type", name, "total", ind, cur, unit, period, base + num)
            if ind == "permits_4q" and len(prev4) == 4:
                g = _growth(cur, sum(s[k] for k in prev4))
                if g is not None:
                    c.add("building_type", name, "total", "permits_growth_pct", g, "%", period, base + num,
                          "last four quarters against the four before")
    src = base + "02"
    value = {}
    for r in sorted(c.obs(src + "%"), key=lambda r: (r["row_num"], r["col_num"])):
        name = _bilingual(r["row"], BUILDINGS) if re.match(r"\s*[a-e]\.", r["row"]) else None
        if not name:
            continue
        key = "private" if "Private" in r["col"] else "total" if "Milionë" in r["col"] else None
        if key:
            value.setdefault(name, {}).setdefault(key, r["value"])  # first block = latest table
    for name, d in value.items():
        if d.get("total"):
            c.add("building_type", name, "total", "private_client_share", d.get("private", 0) / d["total"] * 100, "%",
                  None, src, "share of the permitted value ordered by private clients")


# --------------------------------------------------------------------------- spending and prices

COICOP = ["Food and non-alcoholic drinks", "Alcohol and tobacco", "Clothing and footwear",
          "Housing, water and energy", "Furnishings and household equipment", "Health", "Transport",
          "Communication", "Recreation and culture", "Education", "Restaurants and hotels",
          "Other goods and services"]


def spending_category(c):
    src = "kushtet-sociale/anketa-e-buxhetit-te-njesive-ekonomike-familjare/01"
    rows, y = latest(c.obs(src + "%"))
    rows = sorted((r for r in rows if not r["row"].startswith("Gjithsej")), key=lambda r: r["row_num"])
    hh = next((val for dim, seg, g, ind, val, *_ in c.rows if dim == "national" and ind == "household_consumption"),
              None)
    if hh is None:
        hh_rows = [r for r in c.rows if r[0] == "qark" and r[3] == "household_consumption"]
        pops = {r[1]: r[4] for r in c.rows if r[0] == "qark" and r[3] == "population" and r[2] == "total"}
        if hh_rows and pops:
            hh = sum(r[4] * pops.get(r[1], 0) for r in hh_rows) / sum(pops.get(r[1], 0) for r in hh_rows)
    for i, r in enumerate(rows[:12]):
        name = COICOP[i]
        c.add("spending_category", name, "total", "budget_share", r["value"], "% of household spending", y, src)
        if hh:
            c.add("spending_category", name, "total", "monthly_spend", r["value"] / 100 * hh, "ALL per household",
                  y, src, "budget share × average monthly household consumption")
    src = "cmimet/indeksi-i-cmimeve-te-konsumit/02"
    rows = c.obs(src + "%")
    groups = {}
    for r in rows:
        m = re.match(r"(\d{2})\. \|", r["row"])
        y = year_of(r["period"])
        if m and y:
            groups.setdefault(int(m.group(1)), {})[y] = r["value"]
    for code, s in groups.items():
        if not 1 <= code <= 12:
            continue
        ys = sorted(s)
        name = COICOP[code - 1]
        c.add("spending_category", name, "total", "inflation_pct", s[ys[-1]], "% a year", ys[-1], src)
        last5 = ys[-5:]
        cum = 1.0
        for yy in last5:
            cum *= 1 + s[yy] / 100
        c.add("spending_category", name, "total", "inflation_5y_pct", (cum - 1) * 100, "%",
              f"{last5[0]}-{last5[-1]}", src, "compounded yearly averages")


# --------------------------------------------------------------------------- travel

MONTHS = ["Janar", "Shkurt", "Mars", "Prill", "Maj", "Qershor", "Korrik", "Gusht", "Shtator", "Tetor", "Nëntor",
          "Dhjetor"]
MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December"]


def travel(c):
    base = "kushtet-sociale/anketa-e-turizmit-pushime-dhe-udhetime/"
    src = base + "02"
    names = {"personale në Shqipëri": "Personal, in Albania", "personale jashtë": "Personal, abroad",
             "biznesi në Shqipëri": "Business, in Albania", "biznesi jashtë": "Business, abroad"}
    rows = [r for r in c.obs(src + "%") if "Nr.udh" in r["col"]]
    series = _series(rows, lambda r: next((n for k, n in names.items() if k in r["row"]), None))
    series = {k: {y: v * 1e6 for y, v in s.items()} for k, s in series.items()}
    _add_series(c, "travel_purpose", series, "trips", "trips a year", src)

    src = base + "01"
    rows = [r for r in c.obs(src + "%") if "Numri" in r["col"] and " | " in r["row"]]
    by_year = {}
    for r in rows:
        year, month = r["row"].split(" | ", 1)
        if month in MONTHS:
            by_year.setdefault(year, {})[month] = r["value"]
    full = [y for y, m in by_year.items() if len(m) == 12]
    if full:
        y = max(full)
        total = sum(by_year[y].values())
        for i, m in enumerate(MONTHS):
            v = by_year[y][m]
            c.add("travel_month", f"{i + 1:02d} {MONTHS_EN[i]}", "total", "trips", v, "trips", y, src)
            c.add("travel_month", f"{i + 1:02d} {MONTHS_EN[i]}", "total", "share_pct", v / total * 100, "%", y, src)

    tour = "industria-tregtia-dhe-sherbimet/statistikat-e-turizmit/"
    src = tour + "01"
    regions = {"Afrika": "Africa", "Amerika": "Americas", "Azia Lindore": "East Asia and Pacific",
               "Lindja e Mesme": "Middle East", "Azia e Jugut": "South Asia", "Qëndrore": "Europe, Central/Eastern",
               "Veriore": "Europe, Northern", "Jugore": "Europe, Southern", "Perëndimore": "Europe, Western",
               "Mesdhetare": "Europe, Southern Mediterranean", "BE": "Europe, EU"}
    rows = [r for r in c.obs(src + "%") if not r["row"].startswith(("Gjiithsej", "Gjithsej", "VI."))]
    _add_series(c, "visitor_origin", _series(rows, lambda r: next(
        (n for k, n in regions.items() if k in r["row"]), r["row"].strip("- ").strip())), "arrivals",
        "arrivals a year", src, base_year=2022, note="growth measured from 2022, after the pandemic years")

    src = tour + "02"
    purposes = {"Pushime": "Holidays and visiting relatives", "shëndetësor": "Medical treatment",
                "fetare": "Religious", "tranzit": "Transit", "Biznes": "Business and professional"}
    rows = [r for r in c.obs(src + "%") if re.match(r"\s*(\d\.|II\.)", r["row"])]
    _add_series(c, "visitor_purpose", _series(rows, lambda r: next(
        (n for k, n in purposes.items() if k in r["row"]), None)), "arrivals", "arrivals a year", src)


# --------------------------------------------------------------------------- education

EDU = "tregu-i-punes-dhe-arsimi/arsimi/"
FIELDS = [("arsimi", "Education"), ("Arte", "Arts and humanities"), ("sociale", "Social sciences and journalism"),
          ("Biznes", "Business, administration and law"), ("natyrore", "Natural sciences and mathematics"),
          ("Teknologji", "ICT"), ("Inxhinieri", "Engineering and construction"),
          ("Bujqësi", "Agriculture and veterinary"), ("Shëndet", "Health and welfare"), ("Shërbime", "Services")]


def education_extra(c):
    src = EDU + "01"
    levels = [("Kopshte", "Kindergarten"), ("fillore", "Primary"), ("ciklin e lartë", "Lower secondary"),
              ("Gjimnaz", "Upper secondary, general"), ("Profesional", "Upper secondary, vocational"),
              ("pas të mesmes", "Post-secondary non-tertiary"), ("arsimin e lartë", "Tertiary")]
    rows = c.obs(src + "%")
    _add_series(c, "school_level", _series(rows, lambda r: next(
        (n for k, n in levels if _fold(k) in _fold(r["row"])), None)), "enrolled", "pupils and students", src,
        share=False)
    src = EDU + "02"
    priv = {}
    tot = {}
    levels2 = [("kopshte", ["Kindergarten"]), ("fillore", ["Primary"]), ("mesëm i ulët", ["Lower secondary"]),
               ("mesëm të lartë", ["Upper secondary, general", "Upper secondary, vocational"]),
               ("pas të mesëm", ["Post-secondary non-tertiary"]), ("arsimin e lartë", ["Tertiary"])]
    for r in c.obs(src + "%"):
        names = next((n for k, n in levels2 if _fold(k) in _fold(r["row"])), None)
        if not names:
            continue
        if r["col"] == "Gjithsej - Total":
            tot[tuple(names)] = r["value"]
        elif r["col"].startswith("Në arsim privat") and r["col"].endswith("Gjithsej - Total"):
            priv[tuple(names)] = r["value"]
    for names, t in tot.items():
        if t and names in priv:
            for n in names:
                c.add("school_level", n, "total", "private_share", priv[names] / t * 100, "%", None, src,
                      "latest school year; general and vocational upper secondary share one value")

    src = EDU + "03"
    rows = [r for r in c.obs(src + "%") if not r["row"].startswith("Gjithsej")]
    _add_series(c, "field_of_study", _series(rows, lambda r: next(
        (n for k, n in FIELDS if _fold(k) in _fold(r["row"])), None)), "students", "students", src)
    src = EDU + "06"
    rows, y = latest(c.obs(src + "%"))
    grads = {}
    for r in rows:
        name = next((n for k, n in FIELDS if _fold(k) in _fold(r["row"])), None)
        if name:
            grads.setdefault(name, {})["total" if r["col"].endswith("Gjithsej") else
                                       "female" if r["col"].endswith("Femra") else "male"] = r["value"]
    for name, d in grads.items():
        if d.get("total"):
            c.add("field_of_study", name, "total", "graduates", d["total"], "graduates a year", y, src)
            if "female" in d:
                c.add("field_of_study", name, "total", "female_share", d["female"] / d["total"] * 100, "%", y, src)

    src = EDU + "04"
    data = {}
    for r in c.obs(src + "%"):
        m = re.match(r"\s*(\d+)\.\s*(.+)", r["row"])
        if not m:
            continue
        name = m.group(2).strip().replace('"', "")
        data.setdefault(name, {})["female" if "Femra" in r["col"] else "total"] = r["value"]
    for name, d in data.items():
        if d.get("total"):
            c.add("university", name, "total", "students", d["total"], "students", None, src,
                  "public universities, latest academic year")
            if "female" in d:
                c.add("university", name, "total", "female_share", d["female"] / d["total"] * 100, "%", None, src)


# --------------------------------------------------------------------------- employers and firms

def employer_sector(c):
    src = "tregu-i-punes-dhe-arsimi/te-dhena-administrative-te-tregut-te-punes/03"
    data = {}
    for r in c.obs(src + "%"):
        q = _quarter_key(r["col"])
        seg = "Public sector" if "shtetëror" in r["row"] else "Private sector" if "privat" in r["row"] else None
        if q and seg:
            data.setdefault(seg, {})[q] = r["value"]
    total = 0
    latest_q = None
    for seg, s in data.items():
        qs = sorted(s)
        latest_q = qs[-1]
        total += s[qs[-1]]
    for seg, s in data.items():
        qs = sorted(s)
        period = f"{qs[-1][0]}Q{qs[-1][1]}"
        c.add("employer_sector", seg, "total", "insured_employees", s[qs[-1]], "employees", period, src)
        if total:
            c.add("employer_sector", seg, "total", "share_pct", s[qs[-1]] / total * 100, "%", period, src)
        prev = (qs[-1][0] - 1, qs[-1][1])
        if prev in s:
            c.add("employer_sector", seg, "total", "growth_pct", _growth(s[qs[-1]], s[prev]), "%",
                  f"{prev[0]}Q{prev[1]}-{period}", src, "same quarter a year earlier")


def business_ownership(c):
    src = "industria-tregtia-dhe-sherbimet/regjistrat-e-biznesit/05"
    rows = [r for r in c.obs(src + "%") if r["row"].endswith("| Gjithsej")]
    series = _series(rows, lambda r: "Foreign or joint, EU owners" if r["col"].startswith("Shtetet e BE")
                     else "Foreign or joint, non-EU owners" if r["col"].startswith("Shtetet e jashtë") else None)
    reg = "industria-tregtia-dhe-sherbimet/regjistrat-e-biznesit/04"
    units = _series([r for r in c.obs(reg + "%") if r["row"].endswith("| Gjithsej") and r["col"].startswith("Njësitë ligjore Legal")],
                    lambda r: "all")
    if "all" in units:
        foreign = {}
        for s in series.values():
            for y, v in s.items():
                foreign[y] = foreign.get(y, 0) + v
        series["Domestic"] = {y: v - foreign[y] for y, v in units["all"].items() if y in foreign}
    _add_series(c, "business_ownership", series, "active_units", "enterprises", src,
                note="domestic = active legal units minus foreign and joint enterprises")


TRADE_PRODUCTS = {
    "Ushqime, pije, duhan": "Food, drinks and tobacco", "Minerale, lëndë djegëse, energji elektrike": "Minerals, fuels and electricity",
    "Produkte kimike dhe plastike": "Chemicals and plastics", "Lëkurë dhe artikuj prej lëkure": "Leather and leather goods",
    "Prodhime druri dhe letre": "Wood and paper", "Tekstile dhe këpucë": "Textiles and footwear",
    "Materiale ndërtimi dhe metale": "Construction materials and metals",
    "Makineri, pajisje dhe pjesë këmbimi": "Machinery, equipment and spare parts", "Të tjera": "Other goods",
}


def trade(c):
    base = "tregtia-e-jashtme/tregtia-e-jashtme-e-mallrave/"
    for flow, num in (("exports", "03"), ("imports", "04")):
        rows = [r for r in c.obs(base + num + "%") if not r["row"].startswith(("Gjithsej", "Të tjera"))]
        series = _series(rows, lambda r: r["row"].strip())
        _add_series(c, "trade_partner", series, flow + "_mln_all", "million ALL", base + num, share=False,
                    growth=flow + "_growth_pct")
    # products: one sheet with an import block then an export block, both by product group
    rows = c.obs(base + "02%")
    flow = None
    data = {"imports": {}, "exports": {}}
    for r in sorted(rows, key=lambda r: (r["row_num"], r["col_num"])):
        low = _fold(r["row"])
        if low.startswith("importi"):
            flow = "imports"
            continue
        if low.startswith("eksporti"):
            flow = "exports"
            continue
        if low.startswith("bilanci"):  # the trade balance row, not a product group
            continue
        if flow and year_of(r["period"]):
            data[flow].setdefault(r["row"].strip(), {}).setdefault(year_of(r["period"]), r["value"])
    for flow, series in data.items():
        _add_series(c, "trade_product", {TRADE_PRODUCTS.get(k, k): v for k, v in series.items()},
                    flow + "_mln_all", "million ALL", base + "02", share=False, growth=flow + "_growth_pct")
    # export share of the two-way trade per product, from the latest year
    exp, imp = data["exports"], data["imports"]
    for prod in set(exp) & set(imp):
        y = max(set(exp[prod]) & set(imp[prod]), default=None)
        if y and exp[prod][y] + imp[prod][y]:
            c.add("trade_product", TRADE_PRODUCTS.get(prod, prod), "total", "export_coverage_pct", exp[prod][y] / imp[prod][y] * 100, "%", y,
                  base + "02", "exports as a share of imports")


# --------------------------------------------------------------------------- farms

AGRI = "censet/censusi-i-bujqesise/"


def farms(c):
    src = AGRI + "16_tab_1_15"
    rows = c.obs(src + "%")
    total_col = min((r["col_num"] for r in rows if "Gjithsej SBP" in r["col"]), default=None)
    names = {"Më pak se 1": "Under 1 ha", "1 -- 2": "1–2 ha", "2 -- 3": "2–3 ha", "3 -- 5": "3–5 ha",
             "5 -- 10": "5–10 ha", "10 e më": "10 ha and over"}
    data = {}
    for r in rows:
        name = next((n for k, n in names.items() if r["row"].startswith(k)), None)
        if name and r["col_num"] == total_col:
            data.setdefault(name, {})["area" if r["col"].startswith("SIPËRFAQJA") else "farms"] = r["value"]
    total = sum(d.get("farms", 0) for d in data.values())
    for name, d in data.items():
        if d.get("farms"):
            c.add("farm_size", name, "total", "farms", d["farms"], "farms", 2012, src)
            c.add("farm_size", name, "total", "share_of_farms", d["farms"] / total * 100, "%", 2012, src)
            if d.get("area"):
                c.add("farm_size", name, "total", "farm_land_ha", d["area"], "ha", 2012, src)
                c.add("farm_size", name, "total", "avg_farm_ha", d["area"] / d["farms"], "ha", 2012, src)

    src = AGRI + "58_tab_3_16"
    names = {"Deri në 24": "Under 25", "25 -- 34": "25–34", "35 -- 44": "35–44", "45 -- 54": "45–54",
             "55 -- 64": "55–64", "Mbi 65": "65 and over"}
    data = {}
    rows58 = c.obs(src + "%")
    for r in rows58:
        name = next((n for k, n in names.items() if r["row"].startswith(k)), None)
        if not name:
            continue
        key = ("total" if r["col"].startswith("Gjithsej Total") else "female" if r["col"].startswith("FEMRA") else None)
        if key and r["col_num"] == min(x["col_num"] for x in rows58):
            data.setdefault(name, {})[key] = r["value"]
    for name, d in data.items():
        if d.get("total"):
            c.add("farm_manager_age", name, "total", "farm_managers", d["total"], "managers", 2012, src)
            if "female" in d:
                c.add("farm_manager_age", name, "total", "female_share", d["female"] / d["total"] * 100, "%", 2012,
                      src)


# --------------------------------------------------------------------------- people

def citizenship(c):
    src = CENSUS + "04_tab_4"
    note = "for market sizing only; do not use to decide who gets credit or at what price"
    groups = {}
    for r in c.obs(src + "%"):
        parts = r["col"].split(" | ")
        if len(parts) != 3 or not parts[2].startswith("Gjithsej"):
            continue
        name = ("Albanian citizens" if parts[1].startswith("Shqiptare") else
                "Foreign and stateless" if parts[1].startswith("E huaj") else None)
        if name:
            groups.setdefault(name, {})[r["row"]] = r["value"]
    total = sum(g.get("Gjithsej Total", 0) for g in groups.values())
    for name, g in groups.items():
        n = g.get("Gjithsej Total")
        if not n:
            continue
        c.add("citizenship", name, "total", "residents", n, "persons", 2023, src, note)
        c.add("citizenship", name, "total", "share_pct", n / total * 100, "%", 2023, src, note)
        prime = sum(v for k, v in g.items() if re.match(r"(2[5-9]|3\d|4\d|5[0-4])-", k))
        old = sum(v for k, v in g.items() if re.match(r"(6[5-9]|[7-9]\d)", k))
        c.add("citizenship", name, "total", "prime_age_share", prime / n * 100, "%", 2023, src, note)
        c.add("citizenship", name, "total", "share_65_plus", old / n * 100, "%", 2023, src, note)


def residence_duration(c):
    src = "treguesit-demografike-dhe-sociale/migrimi-dhe-integrimi-i-migranteve/07"
    names = {"Deri në 12": "Up to 12 months", "24 muaj": "24 months", "5 vjet": "5 years",
             "E përhershme": "Permanent"}
    rows = c.obs(src + "%")
    _add_series(c, "residence_duration", _series(rows, lambda r: next(
        (n for k, n in names.items() if r["row"].startswith(k)), None)), "residence_permits", "persons", src)


def internet_device(c):
    src = ("kushtet-sociale/perdorimi-i-teknologjise-se-informacionit-dhe-komunikimit-tik-ne-familje-dhe-nga-"
           "individet/01")
    names = {"celular": "Mobile phone / smartphone", "Laptop": "Laptop", "Tablet": "Tablet",
             "Kompjuter": "Desktop computer", "tjera": "Other devices"}
    rows = [r for r in c.obs(src + "%") if "Po / Yes" in r["col"]]
    series = _series(rows, lambda r: next((n for k, n in names.items() if k.lower() in r["row"].lower()), None))
    for seg, s in series.items():
        ys = sorted(s)
        c.add("internet_device", seg, "total", "users_share", s[ys[-1]], "% of internet users", ys[-1], src)
        if len(ys) > 1:
            c.add("internet_device", seg, "total", "change_pts", s[ys[-1]] - s[ys[0]], "percentage points",
                  f"{ys[0]}-{ys[-1]}", src)


# --------------------------------------------------------------------------- entry point

def build_extra(c):
    return [
        ("statistical regions", lambda: nuts2_region(c)),
        ("urban / rural", lambda: area_type(c)),
        ("dwelling type", lambda: dwelling_type(c)),
        ("dwelling size and age", lambda: dwelling_size_and_age(c)),
        ("heating", lambda: heating_type(c)),
        ("household equipment", lambda: household_equipment(c)),
        ("returned migrants by county", lambda: returned_by_qark(c)),
        ("vehicles", lambda: vehicles(c)),
        ("building permits by type", lambda: building_type(c)),
        ("spending categories", lambda: spending_category(c)),
        ("travel", lambda: travel(c)),
        ("education extra", lambda: education_extra(c)),
        ("employer sector", lambda: employer_sector(c)),
        ("business ownership", lambda: business_ownership(c)),
        ("trade", lambda: trade(c)),
        ("farms", lambda: farms(c)),
        ("citizenship", lambda: citizenship(c)),
        ("residence duration", lambda: residence_duration(c)),
        ("internet devices", lambda: internet_device(c)),
    ]
