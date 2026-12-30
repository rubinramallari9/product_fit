# INSTAT data → product testing database

Public statistics from INSTAT (instat.gov.al), turned into a SQLite database
that bank products can be tested against: which age group, county, gender,
occupation or household type fits a product best.

```
data/                 raw tables downloaded from instat.gov.al (+ manifest.csv)
db/instat.db          the database (built from data/)
pipeline/             readers.py, tidy.py, build_db.py, indicators*.py
products/             product profiles (JSON) — see products/README.md
reports/              one Markdown report per product test
scrape_instat.py      downloads data/
test_product.py       tests a product profile against the database (command line)
web/                  the web app (server.py, validation.py, index.html, static/)
```

## Setup

The database is not in the repository (it is built from `data/` in about 25 seconds):

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python pipeline/build_db.py
```

## Web app

```
.venv/bin/python web/server.py      # then open http://127.0.0.1:8765
```

Pick a product, change the loan terms, age limits, criteria, weights and
directions, exclude or boost segments; the rankings, best-target cards and the
age × county heatmap update as you edit. "Save product" writes
`products/<id>.json`; "Save run + report" stores the run in the database and
downloads the Markdown report (also written to `reports/`). The server only
listens on this computer.

Security: the server rejects requests from other websites (Host and Origin
checks, a CSRF token per server start, JSON-only POSTs), validates every
profile field against the indicator catalog with type and range limits, caps
request size, times out slow connections and limits saves to 20 a minute. The
page runs under a strict Content-Security-Policy with Trusted Types, so it
cannot run injected script, and never builds HTML from strings.

Speed: the curated indicators are held in memory (reloaded when the database
is rebuilt), so a full rescore takes about 1 ms on the server and about 2 ms
per request in total. Responses are gzipped, connections are kept alive, and
the scripts and styles are cached by the browser.

## Command line

```
.venv/bin/python test_product.py products/car_loan.json
.venv/bin/python test_product.py --list      # all attributes, segments and indicators
```

This prints a report and saves it to `reports/`. Edit the profile (loan terms,
age limits, criteria, weights) or copy it to define a new product.

Products are tested on 51 attributes in nine groups:

- **People:** age, gender, education, marital status, employment status, occupation, sector of work,
  employer sector (public / private), pension type, device used online, citizenship
- **Households:** family type, number of children, household size and type, household equipment
  (car, computer, AC, solar panel, ...), spending category
- **Housing:** home ownership, dwelling type, floor space, construction period, main heating,
  new building type (permits)
- **Place & origin:** county, municipality, statistical region, urban / rural, county of birth,
  foreign residents (origin, reason, permit length)
- **Vehicles:** vehicle type, car fuel, engine size, car age
- **Travel & tourism:** trip purpose, travel month, foreign visitors by origin and purpose
- **Education:** school level, field of study, public university
- **Businesses:** sector, activity group, company size, legal form, ownership (domestic / EU / non-EU)
- **Trade & farming:** trade partner country, traded product group, farm size, farm manager age

A profile picks which groups to score through default sets (`retail`, `business`, `vehicles`,
`travel`, `education`, `trade`, `agriculture`); any attribute can also be added by hand.
See `products/README.md` for the full list and the profile format.

## Tests

```
.venv/bin/python -m unittest discover -s tests          # everything, ~45 s
QUICK=1 .venv/bin/python -m unittest discover -s tests  # skip the two slow tests, ~10 s
```

| File | What it checks |
|---|---|
| `test_scraper.py` | slugs, page parsing, downloads and retries (offline), and that every file in `manifest.csv` exists with the recorded size |
| `test_readers.py` | xlsx, binary xls, XML spreadsheets and csv, merged cells, size limits; slow: every downloaded file reads |
| `test_tidy.py` | numbers, missing values, periods, titles, headers, sections, stacked tables |
| `test_indicators.py` | county, municipality, gender and age matching, age-band mapping, growth and share helpers |
| `test_database.py` | schema and integrity, all 51 attributes present, no duplicates, shares 0–100, published totals (Census 2023 population and households), default criteria |
| `test_engine.py` | payment formula, eligibility, scoring, bonuses and exclusions, gender filter, joint table, reports, saved runs, cache reload, the command line |
| `test_validation.py` | every profile field, limits and injection attempts |
| `test_server.py` | every route, CSRF, Origin and Host checks, headers, gzip and caching, size and rate limits, slow and parallel clients |
| `test_frontend.py` | no HTML-string code, no inline script or style, ids and icons exist, every attribute in the page's groups, JavaScript syntax |
| `test_build.py` | slow: a full rebuild into a temporary file gives the same database |
| `e2e_browser.js` | paste into the browser console on the running app: 38 checks of the controls, with no CSP violations or errors |

Tests never touch `db/instat.db`, `products/` or `reports/`: anything that writes uses temporary copies
(`INSTAT_DB` and `INSTAT_REPORTS` point the engine and the build elsewhere).

## Rebuild

```
SSL_CERT_FILE=/etc/ssl/cert.pem python3 -I scrape_instat.py data   # download (delete data/ first for fresh copies)
.venv/bin/python pipeline/build_db.py                                # ~20 s
```

The rebuild keeps earlier product test runs.

## What is in the database

| Table | What it holds |
|---|---|
| `sources` | one row per downloaded file: theme, topic, title, source URL |
| `sheets` | one row per sheet, with its title and how many values were read |
| `observations` | every number in every table (727k rows): row label, column label, value, period |
| `obs` (view) | `observations` joined with the sheet and file details |
| `segment_indicators` | curated indicators by segment, used for product tests (~3,500 rows, 51 attributes) |
| `bashki_qark` | which county each of the 61 municipalities is in |
| `indicator_catalog` | what each curated indicator means, its unit, period and source |
| `product_tests`, `product_test_results` | every test run, with scores per segment |

Examples:

```sql
-- anything INSTAT publishes, by keyword
SELECT table_title, row_label, col_label, value, period
FROM obs WHERE table_title LIKE '%pagave%' LIMIT 20;

-- curated indicators for one county
SELECT indicator, value, unit, period FROM segment_indicators
WHERE dimension = 'qark' AND segment = 'Durrës';

-- best counties in the latest car loan test
SELECT segment, score FROM product_test_results
WHERE run_id = (SELECT max(run_id) FROM product_tests WHERE product_id = 'car_loan')
  AND dimension = 'qark' ORDER BY rank;
```

## Limits

- INSTAT publishes aggregates, not individual people. Each dimension is scored
  on its own; the only combined table is age × county, sized with Census 2023.
- Scores rank segments against each other. They are not approval or take-up
  probabilities, and they are only as good as the criteria and weights in the profile.
- Some indicators only exist for broad age groups (see `products/README.md`).
- The `observations` layer is read automatically from formatted spreadsheets.
  The curated indicators were checked; for other tables, check values against
  the source file (`sources.path`) before relying on them.
- Ethnicity, religion, language and disability are in the census but are not
  used as attributes: targeting or pricing credit by them is discrimination.
- Not covered: the PxWeb database at databaza.instat.gov.al (no public API),
  one `.xlsb` file, and the press-release PDFs.
