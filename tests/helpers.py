"""Shared test helpers: paths, a small copy of the database, and an in-process web server.

Tests never write to db/instat.db, products/ or reports/: anything that saves uses a
temporary copy (see fixture_db, ServerFixture).

Set QUICK=1 to skip the slow tests (reading all 651 files, the full rebuild).
"""
import http.client
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "db", "instat.db")
DATA = os.path.join(ROOT, "data")
PRODUCTS = os.path.join(ROOT, "products")
for p in (ROOT, os.path.join(ROOT, "pipeline"), os.path.join(ROOT, "web")):
    if p not in sys.path:
        sys.path.insert(0, p)

QUICK = os.environ.get("QUICK") == "1"
slow = unittest.skipIf(QUICK, "slow test (QUICK=1)")


def ro_db():
    from pathlib import Path
    return sqlite3.connect(Path(DB).as_uri() + "?mode=ro", uri=True)


def product_files():
    return sorted(f for f in os.listdir(PRODUCTS) if f.endswith(".json") and f != "defaults.json")


def load_product(name):
    with open(os.path.join(PRODUCTS, name if name.endswith(".json") else name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def catalog():
    """{dimension: set(indicators)} for the scored dimensions."""
    import test_product as engine
    out = {}
    with ro_db() as con:
        for d, i in con.execute("SELECT dimension, indicator FROM indicator_catalog"):
            if d in engine.LABELS:
                out.setdefault(d, set()).add(i)
    return out


def fixture_db(path):
    """A small database with the tables the engine and server need (no observations)."""
    con = sqlite3.connect(path)
    con.execute("ATTACH DATABASE ? AS src", (DB,))
    for t in ("segment_indicators", "indicator_catalog", "bashki_qark"):
        sql = con.execute("SELECT sql FROM src.sqlite_master WHERE name=?", (t,)).fetchone()[0]
        con.execute(sql)
        con.execute(f"INSERT INTO main.{t} SELECT * FROM src.{t}")
    con.commit()
    con.execute("DETACH DATABASE src")
    con.close()
    return path


class TempDirs:
    """Temporary DB copy, products copy and reports folder; patches the engine and server modules."""

    def __enter__(self):
        import test_product as engine
        self.dir = tempfile.mkdtemp(prefix="instat-test-")
        self.db = fixture_db(os.path.join(self.dir, "test.db"))
        self.products = os.path.join(self.dir, "products")
        self.reports = os.path.join(self.dir, "reports")
        shutil.copytree(PRODUCTS, self.products)
        self.saved = (engine.DB, engine.REPORTS)
        engine.DB, engine.REPORTS = self.db, self.reports
        engine._cache["key"] = None
        return self

    def __exit__(self, *exc):
        import test_product as engine
        engine.DB, engine.REPORTS = self.saved
        engine._cache["key"] = None
        shutil.rmtree(self.dir, ignore_errors=True)


class ServerFixture(TempDirs):
    """Starts web/server.py in a thread on a free port, against temporary copies."""

    def __enter__(self):
        super().__enter__()
        import server
        self.server_mod = server
        self.saved_srv = (server.PRODUCTS, server.REPORTS, server.Handler.timeout)
        server.PRODUCTS, server.REPORTS = self.products, self.reports
        server.Handler.timeout = 3
        server._meta_cache["key"] = None
        server._saves.clear()
        self.httpd = server.Server(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        st, _, body = self.request("GET", "/")
        import re
        self.token = re.search(rb'name="csrf-token" content="([^"]+)"', body).group(1).decode()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        s = self.server_mod
        s.PRODUCTS, s.REPORTS, s.Handler.timeout = self.saved_srv
        s._meta_cache["key"] = None
        s._saves.clear()
        super().__exit__(*exc)

    @property
    def host(self):
        return f"127.0.0.1:{self.port}"

    def request(self, method, path, body=None, headers=None, raw=None, conn=None):
        import gzip
        c = conn or http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hd = {"Host": self.host}
        hd.update(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        c.request(method, path, body=data, headers=hd)
        r = c.getresponse()
        b = r.read()
        if conn is None:
            c.close()
        if r.getheader("Content-Encoding") == "gzip":
            b = gzip.decompress(b)
        return r.status, {k.lower(): v for k, v in r.getheaders()}, b

    def post(self, path, body, **headers):
        hd = {"Content-Type": "application/json", "X-CSRF-Token": self.token}
        hd.update(headers)
        st, h, b = self.request("POST", path, body, hd)
        return st, h, json.loads(b) if b else None
