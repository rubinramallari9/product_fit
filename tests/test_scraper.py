"""Scraper functions (offline, with fake pages) and the integrity of what it downloaded."""
import csv
import json
import os
import tempfile
import unittest
from unittest import mock

from helpers import DATA, ROOT  # noqa: F401  (sets sys.path)
import scrape_instat as sc

PAGE = """
<html><head><title>Popullsia | INSTAT</title></head>
<header><h1 class="logo">Kontakt</h1></header>
<h1 class="t">Popullsia <b>2025</b></h1>
<ul><li><a href="#tab1" class="x" role="tab">Shifrat</a></li><li><a href="#tab2" role="tab">Publikime</a></li></ul>
<div role="tabpanel" class="tab-pane" id="tab1">
  <a class="d" href="/media/abc/tab_1.xlsx" download>Tab 1 &amp; popullsia</a>
  <a class="d" href="/media/abc/tab_1.xlsx" download>duplicate</a>
  <a class="d" href="/media/abc/tab%202.xls" download>Tab 2</a>
</div>
<div role="tabpanel" class="tab-pane" id="tab2">
  <a href="/media/abc/press.pdf">PDF</a>
  <a href="/media/abc/extra.csv">CSV</a>
</div></html>
"""


class SlugAndClean(unittest.TestCase):
    def test_slug_ascii(self):
        self.assertEqual(sc.slug("Popullsia sipas qarqeve, 2025"), "popullsia_sipas_qarqeve_2025")

    def test_slug_albanian_letters(self):
        self.assertEqual(sc.slug("Çmimet e Shtëpisë"), "cmimet_e_shtepise")

    def test_slug_entities_and_length(self):
        s = sc.slug("A &amp; B " + "x" * 200, maxlen=20)
        self.assertTrue(s.startswith("a_b_"))
        self.assertLessEqual(len(s), 20)
        self.assertFalse(s.endswith("_"))

    def test_slug_empty(self):
        self.assertEqual(sc.slug("!!!"), "untitled")

    def test_clean_strips_tags_and_spaces(self):
        self.assertEqual(sc.clean("<b>Tab&nbsp;1</b>\n  x"), "Tab 1 x")


class TopicParsing(unittest.TestCase):
    def test_tab_names(self):
        self.assertEqual(sc.tab_names(PAGE), {"tab1": "Shifrat", "tab2": "Publikime"})

    def test_section_stops_at_next_tab(self):
        sec = sc.section(PAGE, "tab1")
        self.assertIn("tab_1.xlsx", sec)
        self.assertNotIn("press.pdf", sec)
        self.assertEqual(sc.section(PAGE, "nope"), "")

    def test_parse_topic(self):
        with mock.patch.object(sc, "get", return_value=PAGE):
            t = sc.parse_topic("/sq/temat/treguesit-demografike/popullsia/")
        self.assertEqual(t["category"], "treguesit-demografike")
        self.assertEqual(t["topic"], "popullsia")
        self.assertEqual(t["topic_title"], "Popullsia 2025")
        hrefs = [i["href"] for i in t["items"]]
        self.assertEqual(hrefs, ["/media/abc/tab_1.xlsx", "/media/abc/tab%202.xls", "/media/abc/extra.csv"])
        self.assertEqual([i["group"] for i in t["items"]], ["shifrat", "shifrat", "te_tjera"])
        self.assertEqual(t["items"][0]["title"], "Tab 1 & popullsia")
        self.assertNotIn("/media/abc/press.pdf", hrefs, "PDFs are not data files")

    def test_page_title_skips_site_chrome(self):
        self.assertEqual(sc.page_title(PAGE, "x"), "Popullsia 2025")
        self.assertEqual(sc.page_title("<h1>Kontakt</h1><title>Pagat - INSTAT</title>", "x"), "Pagat")
        self.assertEqual(sc.page_title("<h1>Kontakt</h1>", "lindjet-vdekjet"), "Lindjet vdekjet")

    def test_topic_urls(self):
        home = '<a href="/sq/temat/a/b/">x</a><a href="/sq/temat/a/b/">y</a><a href="/sq/temat/c/d/">z</a>'
        with mock.patch.object(sc, "get", return_value=home):
            self.assertEqual(sc.topic_urls(), ["/sq/temat/a/b/", "/sq/temat/c/d/"])


class Download(unittest.TestCase):
    def test_download_writes_and_caches(self):
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "sub", "f.xlsx")
            with mock.patch.object(sc, "get", return_value=b"PK\x03\x04data") as g:
                self.assertEqual(sc.download(("http://x/f.xlsx", dest)), (dest, 8, "ok"))
                self.assertEqual(sc.download(("http://x/f.xlsx", dest)), (dest, 8, "cached"))
                self.assertEqual(g.call_count, 1, "a cached file is not downloaded again")

    def test_download_error(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(sc, "get", side_effect=OSError("boom")):
                dest, n, status = sc.download(("http://x/f", os.path.join(d, "f")))
            self.assertEqual(n, 0)
            self.assertTrue(status.startswith("error"))

    def test_get_retries_then_raises(self):
        with mock.patch.object(sc.urllib.request, "urlopen", side_effect=OSError("down")), \
                mock.patch.object(sc.time, "sleep") as sleep:
            with self.assertRaises(OSError):
                sc.get("http://x", tries=3)
            self.assertEqual(sleep.call_count, 2)


class Manifest(unittest.TestCase):
    """What the scraper left in data/."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(DATA, "manifest.csv"), encoding="utf-8") as f:
            cls.rows = list(csv.DictReader(f))

    def test_columns(self):
        self.assertEqual(list(self.rows[0]), ["theme", "topic", "topic_title", "group", "title", "source_url",
                                              "topic_page", "local_path", "bytes", "status"])

    def test_count(self):
        ok = [r for r in self.rows if r["status"] in ("ok", "cached")]
        self.assertGreaterEqual(len(ok), 650)

    def test_files_exist_with_recorded_size(self):
        for r in self.rows:
            if r["status"] not in ("ok", "cached"):
                continue
            path = os.path.join(DATA, r["local_path"])
            with self.subTest(path=r["local_path"]):
                self.assertTrue(os.path.isfile(path))
                self.assertEqual(os.path.getsize(path), int(r["bytes"]))
                self.assertGreater(int(r["bytes"]), 0)

    def test_paths_unique_and_inside_data(self):
        paths = [r["local_path"] for r in self.rows if r["local_path"]]
        self.assertEqual(len(paths), len(set(paths)))
        for p in paths:
            self.assertFalse(p.startswith("/") or ".." in p.split("/"), p)

    def test_sources_are_instat(self):
        for r in self.rows:
            self.assertTrue(r["source_url"].startswith("https://www.instat.gov.al/"), r["source_url"])

    def test_failures_are_known(self):
        bad = [r for r in self.rows if r["status"] not in ("ok", "cached")]
        self.assertLessEqual(len(bad), 1, [b["source_url"] for b in bad])  # one dead link on INSTAT itself

    def test_topics_json(self):
        with open(os.path.join(DATA, "topics.json"), encoding="utf-8") as f:
            topics = json.load(f)
        self.assertGreater(len(topics), 50)
        self.assertGreater(len({t["topic_title"] for t in topics}), 50, "each topic has its own title")

    def test_topic_titles_are_not_site_chrome(self):
        titles = {r["topic_title"] for r in self.rows}
        self.assertNotIn("Kontakt", titles)


if __name__ == "__main__":
    unittest.main()
