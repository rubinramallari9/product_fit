"""End to end: rebuild the whole database from data/ into a temporary file and compare it with db/instat.db.

Slow (about 25 seconds); skipped with QUICK=1.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from helpers import DB, ROOT, slow


@slow
class FullBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.dir.name, "rebuilt.db")
        cls.result = subprocess.run([sys.executable, os.path.join(ROOT, "pipeline", "build_db.py")], cwd=ROOT,
                                    env=dict(os.environ, INSTAT_DB=cls.path), capture_output=True, text=True,
                                    timeout=600)

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def test_build_succeeds(self):
        self.assertEqual(self.result.returncode, 0, self.result.stderr[-2000:])
        self.assertIn("segment indicators:", self.result.stdout)
        self.assertNotIn("indicator step failed", self.result.stdout, "every extractor ran")
        self.assertFalse(os.path.exists(self.path + ".new"), "the temporary build file was moved into place")

    def test_rebuild_is_deterministic(self):
        con = sqlite3.connect(self.path)
        con.execute("ATTACH DATABASE ? AS cur", (DB,))
        for table, cols in (("segment_indicators", "dimension, segment, gender, indicator, round(value, 6), period"),
                            ("indicator_catalog", "dimension, indicator, unit, description"),
                            ("sheets", "sheet, title, n_obs, status")):
            with self.subTest(table=table):
                new = set(con.execute(f"SELECT {cols} FROM main.{table}"))
                old = set(con.execute(f"SELECT {cols} FROM cur.{table}"))
                self.assertEqual(new ^ old, set())
        n = [con.execute(f"SELECT count(*) FROM {db}.observations").fetchone()[0] for db in ("main", "cur")]
        self.assertEqual(n[0], n[1])
        con.close()


if __name__ == "__main__":
    unittest.main()
