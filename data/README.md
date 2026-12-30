# INSTAT data mirror

Data tables ("Shifrat" tab) from every topic page on https://www.instat.gov.al/sq/temat/,
downloaded 2026-12-14.

Layout: `data/<theme>/<topic>/<NN>_<table_title>.<ext>`. `NN` is the table's order on the topic page.

- `manifest.csv`: one row per file, with its Albanian title, source URL, topic page, local path, size and status
- `topics.json`: list of the topics that were scraped

Not included:
- `ekonomi-dhe-finance/statistikat-bankare` and `statistikat-financiare`: these pages list no tables (the data comes from the Bank of Albania)
- `rajonet` table 04 ("Ndërmarrjet aktive sipas qarqeve dhe formës ligjore"): its link on the INSTAT site returns 404
- Press-release PDFs (Publikimet / Të Rejat tabs) and the PxWeb database (databaza.instat.gov.al), which has no public API

To refresh: delete `data/` and run `SSL_CERT_FILE=/etc/ssl/cert.pem python3 -I scrape_instat.py data` from the `instat` folder. The script skips any file that is already on disk, so it will not pick up a revised table unless the old one is removed first.
