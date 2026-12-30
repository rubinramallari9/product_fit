"""web/index.html and web/static/*: safe DOM code, consistent ids, every attribute reachable."""
import json
import os
import re
import shutil
import subprocess
import unittest

from helpers import PRODUCTS, ROOT
import test_product as engine

WEB = os.path.join(ROOT, "web")


def read(*parts):
    with open(os.path.join(WEB, *parts), encoding="utf-8") as f:
        return f.read()


class Safety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read("static", "app.js")
        cls.html = read("index.html")
        cls.css = read("static", "app.css")

    def test_no_html_string_sinks(self):
        code = re.sub(r"^\s*//.*$", "", self.js, flags=re.M)  # comments may name the sinks they avoid
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                     "setTimeout(\"", "setInterval(\"", "javascript:"):
            with self.subTest(sink=sink):
                self.assertNotIn(sink, code)

    def test_no_inline_script_style_or_handlers(self):
        self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)", self.html), "scripts are external")
        self.assertNotIn("<style", self.html)
        self.assertIsNone(re.search(r"\sstyle=", self.html))
        self.assertIsNone(re.search(r"\son[a-z]+=", self.html, re.I), "no inline event handlers")

    def test_no_external_resources(self):
        for doc in (self.html, self.css, self.js):
            self.assertIsNone(re.search(r"(src|href)=[\"']?https?://", doc))
            self.assertNotIn("@import", doc)
            self.assertIsNone(re.search(r"url\(\s*['\"]?https?:", doc))

    def test_requests_send_the_csrf_token(self):
        self.assertIn('"X-CSRF-Token": CSRF', self.js)
        self.assertIn('"Content-Type": "application/json"', self.js)
        self.assertIn('meta[name="csrf-token"]', self.js)

    def test_dom_builder_refuses_inline_handlers(self):
        self.assertIn('throw new Error("inline handlers are not allowed")', self.js)

    def test_strict_mode(self):
        self.assertIn('"use strict";', self.js)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_javascript_syntax(self):
        r = subprocess.run(["node", "--check", os.path.join(WEB, "static", "app.js")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class Consistency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read("static", "app.js")
        cls.html = read("index.html")
        cls.css = read("static", "app.css")

    def test_every_id_used_in_js_exists(self):
        ids = set(re.findall(r'\sid="([^"]+)"', self.html))
        built = set(re.findall(r'\bid: "([^"]+)"', self.js))  # ids of elements the script creates
        used = set(re.findall(r'\$\("([^"]+)"\)', self.js))
        self.assertEqual(used - ids - built, set())

    def test_svg_icons_exist(self):
        symbols = set(re.findall(r'<symbol id="i-([a-z-]+)"', self.html))
        used = set(re.findall(r'icon\("([a-z-]+)"\)', self.js)) | set(re.findall(r'href="#i-([a-z-]+)"', self.html))
        self.assertEqual(used - symbols, set())

    def test_attribute_groups_cover_every_attribute_once(self):
        block = self.js[self.js.index("const GROUPS"):self.js.index("];", self.js.index("const GROUPS"))]
        dims = re.findall(r'"([a-z0-9_]+)"', block)
        dims = [d for d in dims if d in engine.LABELS or "_" in d or d in ("qark", "bashki", "gender", "university")]
        self.assertEqual(len(dims), len(set(dims)), "no attribute listed twice")
        self.assertEqual(set(dims), set(engine.LABELS))

    def test_every_default_set_has_a_label(self):
        with open(os.path.join(PRODUCTS, "defaults.json"), encoding="utf-8") as f:
            sets = set(json.load(f)) - {"_about"}
        block = self.js[self.js.index("const SET_LABELS"):self.js.index("};", self.js.index("const SET_LABELS"))]
        self.assertEqual(set(re.findall(r"(\w+):", block)), sets)

    def test_assets_are_referenced_with_a_version(self):
        for asset in ("app.css", "app.js", "favicon.svg"):
            self.assertIn(f"/static/{asset}?v={{{{v}}}}", self.html)

    def test_dark_mode_redefines_every_colour_token(self):
        root = re.search(r":root\s*{(.*?)}", self.css, re.S).group(1)
        dark = re.search(r"prefers-color-scheme: dark\)\s*{\s*:root\s*{(.*?)}", self.css, re.S).group(1)
        colours = {m for m in re.findall(r"(--[\w-]+):\s*#", root)}
        self.assertEqual(colours - set(re.findall(r"(--[\w-]+):", dark)), set())

    def test_css_variables_are_defined(self):
        defined = set(re.findall(r"(--[\w-]+):", self.css)) | {"--w", "--c", "--t", "--grad"}
        used = set(re.findall(r"var\((--[\w-]+)", self.css))
        self.assertEqual(used - defined, set())

    def test_step_does_not_reject_typed_values(self):
        # a typed amount like 3,000,000 must not fail because it is not min + n × step
        self.assertNotIn("checkValidity()", self.js)
        self.assertIn("validity.rangeUnderflow", self.js)

    def test_accessibility_basics(self):
        self.assertIn('<html lang="en">', self.html)
        self.assertIn('name="viewport"', self.html)
        self.assertIn('aria-live="polite"', self.html)
        self.assertIn(":focus-visible", self.css)
        self.assertIn("prefers-reduced-motion", self.css)
        for label_for in re.findall(r'<label class="label" for="([^"]+)"', self.html):
            self.assertIn(f'id="{label_for}"', self.html)


if __name__ == "__main__":
    unittest.main()
