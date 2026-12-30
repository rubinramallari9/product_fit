# Product profiles

Each JSON file here describes one bank product. `test_product.py` scores every
segment of every attribute (age group, county, municipality, education, job,
home ownership, company size, ...) against INSTAT data.

```
.venv/bin/python test_product.py products/car_loan.json
.venv/bin/python test_product.py products/car_loan.json --gender female
.venv/bin/python test_product.py --list        # every attribute, its segments and indicators
```

The loan terms in the example profiles are placeholders. Put in the bank's
real terms and credit policy before using the results.

| Profile | Product | Uses defaults |
|---|---|---|
| `car_loan.json` | Car loan | retail |
| `mortgage.json` | Mortgage (prefers tenants, excludes owners and people without earned income) | retail |
| `consumer_loan.json` | Consumer loan | retail |
| `sme_loan.json` | Small business loan (excludes large companies, public bodies, NGOs) | business |

## Format

```jsonc
{
  "id": "car_loan",                       // used for report file names
  "name": "Kredi për makinë (car loan)",
  "description": "free text shown at the top of the report",
  "loan": {                               // optional; drives the payment checks
    "amount": 1500000,                    // ALL
    "down_payment_pct": 20,
    "annual_rate_pct": 7.5,
    "term_months": 60,
    "max_payment_to_income_pct": 40       // segments above this get a ⚠
  },
  "eligibility": {
    "age_min": 21,
    "age_max_at_maturity": 70             // max age at signing = this minus the term
  },
  "defaults": ["retail"],                 // score every other attribute with defaults.json
  "dimensions": {                         // your own settings; these win over the defaults
    "housing_tenure": {
      "criteria": [
        {"indicator": "households", "weight": 1, "direction": "higher", "why": "size of the market"}
      ],
      "income_indicator": "avg_gross_wage",  // optional: adds a payment / income column
      "prefer": {"Tenant": 40},              // optional: bonus points for a segment
      "exclude": ["Owner"],                  // optional: drop segments
      "weight_in_joint": 0.5                 // age_band and qark only: mix for the age × county table
    }
  }
}
```

- `defaults`: sets of attributes scored with the criteria in `defaults.json`
  (edit them there to change every product at once):

  | Set | Attributes |
  |---|---|
  | `retail` | people, households, housing and place attributes (29) |
  | `business` | business sector, activity group, size, legal form, ownership, building permits by type, county, municipality, region |
  | `vehicles` | vehicle type, car fuel, engine size, car age |
  | `travel` | trip purpose and month (residents), foreign visitors by origin and purpose |
  | `education` | school level, field of study, public university |
  | `trade` | trade partner country, traded product group |
  | `agriculture` | farm size, farm manager age |

  The car loan uses `retail` + `vehicles`; the SME loan uses `business` + `trade` + `agriculture`.
  `citizenship` is in no set on purpose: add it by hand, and only for market sizing.
- `direction`: `higher` means more is better, `lower` means less is better (risk indicators).
- Weights are relative within an attribute; they don't need to add up to 1.
- A segment missing an indicator is scored on the remaining criteria; the
  report shows a "data coverage" column when that happens.
- `prefer` adds points after scoring (capped at 100). Use it for judgement the
  data can't express, like "tenants are the natural market for a mortgage".
- To leave an attribute out entirely, don't use defaults, or set it with
  `"exclude"` listing all its segments.

## Attributes (dimensions)

Run `test_product.py --list` for the full list with units and periods.

| Dimension | Segments | Main indicators |
|---|---|---|
| `age_band` | 18-24 … 75+ | population, employment/unemployment rate, estimated wage, hourly earnings, headship, married, tertiary, internet use, poverty risk, jobseekers, returned migrants, road accidents |
| `qark` | 12 counties | population, household spending, GDP per person, cars per 1,000 and growth, businesses, new businesses, building permits, projected population, newcomers, farms, births |
| `bashki` | 61 municipalities | population (2023), age structure, businesses per 1,000, service share, women-owned share, building permits, births, natural increase, plus the county's spending, GDP and car figures |
| `gender` | male, female | employment, unemployment, wage, hourly earnings, borrowers and depositors per 100 adults, business owners, tertiary, headship, married, internet use, poverty |
| `education_level` | none/primary, 8/9-year, secondary, tertiary | adults, household spending (by head's education), registered jobseekers per 1,000, share aged 25-54 |
| `occupation` | 10 ISCO groups | average gross wage |
| `economic_activity` | 9 sector groups (where people work) | average gross wage |
| `employment_status` | employed, unemployed, student, retired, homemaker, disabled, discouraged, other | people, typical monthly income (wage / pension / benefit), poverty risk |
| `pension_type` | old-age, disability, family × urban, rural | pensioners, average pension, share of women |
| `marital_status` | never married, married, divorced, widowed | adults, share aged 25-54 |
| `family_type` | one person, couples with/without children, single parent, ... | households, average size, poverty risk |
| `children_count` | 0, 1, 2, 3, 4+ | families, share, poverty risk |
| `household_size` | 1 to 5+ people | households, household spending, spending per person |
| `household_type` | 6 types from the spending survey | household spending |
| `housing_tenure` | owner, tenant, other | households, average size |
| `origin` | county of birth, born abroad | people born there, share who moved away, share now in Tiranë |
| `foreign_residents` | continent of origin | residence permits, growth |
| `residence_reason` | work, family, study, humanitarian, other | residence permits, growth |
| `business_sector` | 17 NACE sections | labour cost, hourly earnings, share of firms with 10+ / no employees, value added per employee (5 sectors) |
| `business_group` | 9 activity groups | active firms, foreign-owned share, new firms share |
| `enterprise_size` | micro, small, medium, large | firms, employment, turnover per firm, value added per employee, labour cost, hourly earnings |
| `legal_form` | farmers, self-employed, SHPK, SHA, public, NGO, other | active units, women-owned share |
| `business_ownership` | domestic, foreign/joint with EU owners, with non-EU owners | active units, share, growth |
| `area_type` | urban, rural | households, average size, computer / internet / appliance shares (Census 2011), average old-age pension |
| `nuts2_region` | North, Centre, South | legal units, new and women-owned shares, plus county figures summed or population-weighted |
| `dwelling_type` | detached, semi-detached, terraced house, apartment building | dwellings, occupied, vacant share (Census 2023) |
| `dwelling_size` | under 40 m² … 130 m² and over | occupied dwellings, share, average occupants |
| `dwelling_age` | before 1919 … 2016 and later | occupied dwellings, share, average occupants |
| `heating_type` | stove, fireplace, electric heater, AC, central heating, ... | households, share, urban share (Census 2011) |
| `household_equipment` | 16 items: car, computer, internet line, AC, solar panel, dishwasher, ... | households owning, ownership share, households without (open market), share in large households |
| `building_type` | houses with 1 or 2 floors, 3+ floor residential, hotels, offices, commercial, industrial, ... | permits, floor area and value over the last four quarters, growth, private-client share |
| `spending_category` | 12 COICOP groups | budget share, monthly spend per household, inflation (1 and 5 years) |
| `employer_sector` | public, private | employees paying social insurance, share, yearly growth |
| `internet_device` | smartphone, laptop, tablet, desktop, other | share of internet users, change since 2018 |
| `citizenship` | Albanian, foreign and stateless | residents, share, age structure (market sizing only) |
| `residence_duration` | up to 12 months, 24 months, 5 years, permanent | residence permits, share, growth |
| `vehicle_type` | 22 types (cars, vans, motorcycles, trucks, buses, ...) | vehicles, share, growth |
| `vehicle_fuel` | diesel, petrol, petrol + gas, hybrids, electric, gas | passenger cars, share, growth |
| `engine_size` | under 1,000 cc … 6,000 cc and over | passenger cars, share, growth |
| `vehicle_age` | under 2 years … over 20 years | passenger cars, share, growth |
| `travel_purpose` | personal or business, in Albania or abroad | trips, share, growth |
| `travel_month` | January … December | trips, share |
| `visitor_origin` | world regions, Europe split by sub-region | arrivals of foreign citizens, share, growth since 2022 |
| `visitor_purpose` | holidays, business, transit, medical, religious | arrivals, share, growth |
| `school_level` | kindergarten … tertiary | enrolled, growth, private share |
| `field_of_study` | 10 fields | students, graduates, female share, growth |
| `university` | 14 public universities | students, female share |
| `trade_partner` | 50+ countries | exports, imports, growth of each |
| `trade_product` | 9 product groups | exports, imports, growth, exports as a share of imports |
| `farm_size` | under 1 ha … 10 ha and over | farms, land, average farm size (Agriculture Census 2012) |
| `farm_manager_age` | under 25 … 65 and over | farm managers, female share (Agriculture Census 2012) |

### Not included on purpose

The census also publishes ethnicity, religion, mother tongue and disability.
They are not turned into attributes: targeting or pricing credit by them is
discrimination. Gender, age and nationality are included for market sizing and
marketing; check with compliance before they influence who gets credit or at
what price.

## Caveats

- Employment and unemployment by age only exist for 15-29 and 30-64, so 35-44,
  45-54 and 55-64 share a value. The real rate at 55-64 is probably lower.
- Earnings by age, company size and sector come from the 2022 Structure of
  Earnings Survey. `est_monthly_wage` scales the latest average wage by that age profile.
- Poverty risk only exists for broad groups (by age 18-64 / 65+, employed vs not,
  households with vs without children), so related segments share a value.
- Municipality spending, GDP and car figures are the county's value
  (`county_` indicators); INSTAT does not publish them per municipality.
- Farm counts are from the 2012 Agriculture Census.
- Urban / rural and heating come from Census 2011 (Census 2023 does not publish them yet);
  everything else on housing and household equipment is Census 2023.
- Growth columns compare the latest year with the first year INSTAT publishes in that table,
  so a small segment that grew from almost nothing (electric cars) gets a very high growth.
  Lower the growth weight or use `exclude` when that dominates a ranking.
- Not turned into attributes: the time-use survey (its tables do not read cleanly), crime,
  health and environment tables, and the protected attributes below.
