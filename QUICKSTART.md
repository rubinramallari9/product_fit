# Product Fit: quick start

Tests a bank product (car loan, mortgage, ...) against Albania's public statistics (INSTAT)
and shows which customers fit it best: age group, county, job, household, and more.

## Set up (once)

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python pipeline/build_db.py
```

## Use it

Open the web app:

```
.venv/bin/python web/server.py
```

Then go to http://127.0.0.1:8765, pick a product, change the terms and see the results update.

Or use the command line:

```
.venv/bin/python test_product.py products/car_loan.json
```

## Add a product

Copy a file in `products/`, change the name and the loan terms, and run it.

## Check that everything works

```
.venv/bin/python -m unittest discover -s tests
```

## Good to know

- Scores compare groups with each other. They are not approval chances.
- The loan terms in the example products are placeholders.
- More detail is in `README.md`.
