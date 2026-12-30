"""Build db/instat.db from the downloaded INSTAT files.

Layer 1 (everything): every numeric cell of every sheet, in long format.
    sources(source_id, theme, topic, title, path, url)
    sheets(sheet_id, source_id, sheet, title, label_header, n_obs, status)
    observations(sheet_id, row_label, col_label, value, period)

Layer 2 (curated, for product testing) is added by indicators.py.

Usage: .venv/bin/python pipeline/build_db.py
"""
import csv
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from readers import read_any  # noqa: E402
from tidy import tidy_grid  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
DB = os.environ.get("INSTAT_DB") or os.path.join(ROOT, "db", "instat.db")

SCHEMA = """
CREATE TABLE sources (
    source_id INTEGER PRIMARY KEY,
    theme TEXT, topic TEXT, title TEXT, path TEXT UNIQUE, url TEXT, topic_page TEXT
);
CREATE TABLE sheets (
    sheet_id INTEGER PRIMARY KEY,
    source_id INTEGER REFERENCES sources(source_id),
    sheet TEXT, title TEXT, label_header TEXT, n_obs INTEGER, status TEXT
);
CREATE TABLE observations (
    sheet_id INTEGER REFERENCES sheets(sheet_id),
    row_num INTEGER, col_num INTEGER,
    row_label TEXT, col_label TEXT, value REAL, period TEXT
);
CREATE VIEW obs AS
    SELECT s.theme, s.topic, s.title AS table_title, s.path, sh.sheet,
           o.row_label, o.col_label, o.value, o.period, o.row_num, o.col_num
    FROM observations o JOIN sheets sh USING (sheet_id) JOIN sources s USING (source_id);
"""


def keep_test_history(con):
    """Copy product test runs from the previous database so a rebuild doesn't lose them."""
    if not os.path.exists(DB):
        return
    con.execute("ATTACH DATABASE ? AS old", (DB,))
    tables = {r[0] for r in con.execute("SELECT name FROM old.sqlite_master WHERE type='table'")}
    for t in ("product_tests", "product_test_results"):
        if t in tables:
            sql = con.execute("SELECT sql FROM old.sqlite_master WHERE name=?", (t,)).fetchone()[0]
            con.execute(sql)
            con.execute(f"INSERT INTO main.{t} SELECT * FROM old.{t}")
    con.commit()
    con.execute("DETACH DATABASE old")


def main():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    tmp = DB + ".new"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    con.executescript(SCHEMA)

    with open(os.path.join(DATA, "manifest.csv"), encoding="utf-8") as f:
        manifest = [r for r in csv.DictReader(f) if r["status"] in ("ok", "cached")]

    t0 = time.time()
    totals = {"files": 0, "sheets": 0, "obs": 0, "failed": []}
    for n, r in enumerate(manifest, 1):
        path = r["local_path"]
        cur = con.execute(
            "INSERT INTO sources(theme, topic, title, path, url, topic_page) VALUES (?,?,?,?,?,?)",
            (r["theme"], r["topic"], r["title"], path, r["source_url"], r["topic_page"]))
        source_id = cur.lastrowid
        try:
            sheets = read_any(os.path.join(DATA, path))
        except Exception as e:  # noqa: BLE001
            con.execute("INSERT INTO sheets(source_id, sheet, status) VALUES (?,?,?)",
                        (source_id, None, f"unreadable: {e}"[:200]))
            totals["failed"].append(f"{path}: {e}")
            continue
        totals["files"] += 1
        for name, grid in sheets:
            try:
                meta, obs = tidy_grid(grid)
                status = "ok" if obs else "no numeric table"
            except Exception as e:  # noqa: BLE001
                meta, obs, status = {}, [], f"parse error: {e}"[:200]
            cur = con.execute(
                "INSERT INTO sheets(source_id, sheet, title, label_header, n_obs, status) VALUES (?,?,?,?,?,?)",
                (source_id, name, meta.get("title"), meta.get("label_header"), len(obs), status))
            sheet_id = cur.lastrowid
            con.executemany(
                "INSERT INTO observations VALUES (?,?,?,?,?,?,?)",
                [(sheet_id, o["row"], o["col"], o["row_label"], o["col_label"], o["value"], o["period"])
                 for o in obs])
            totals["sheets"] += 1
            totals["obs"] += len(obs)
        if n % 100 == 0:
            print(f"  {n}/{len(manifest)} files, {totals['obs']:,} observations", flush=True)

    con.execute("CREATE INDEX ix_obs_sheet ON observations(sheet_id)")
    con.execute("CREATE INDEX ix_sources_path ON sources(path)")
    con.commit()

    # curated product-testing layer
    import indicators
    n_ind = indicators.build(con)
    con.commit()
    keep_test_history(con)
    con.execute("VACUUM")
    con.close()
    os.replace(tmp, DB)

    print(f"files read: {totals['files']}/{len(manifest)}, sheets: {totals['sheets']}, "
          f"observations: {totals['obs']:,}, segment indicators: {n_ind}, "
          f"{time.time() - t0:.0f}s")
    for msg in totals["failed"]:
        print("  unreadable:", msg)


if __name__ == "__main__":
    main()
