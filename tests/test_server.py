"""web/server.py over real HTTP: routes, security checks, caching, limits and concurrency.

The server runs in-process on a free port against temporary copies of the database,
products/ and reports/ (see helpers.ServerFixture), so nothing real is changed.
"""
import http.client
import json
import os
import socket
import sqlite3
import threading
import time
import unittest

from helpers import ServerFixture, load_product
import test_product as engine


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = ServerFixture().__enter__()
        cls.profile = load_product("car_loan")

    @classmethod
    def tearDownClass(cls):
        cls.fx.__exit__(None, None, None)

    def setUp(self):
        self.fx.server_mod._saves.clear()

    def get(self, path, **headers):
        return self.fx.request("GET", path, headers=headers)

    def post(self, path, body, **headers):
        return self.fx.post(path, body, **headers)


class Pages(Base):
    def test_index(self):
        st, h, body = self.get("/")
        self.assertEqual(st, 200)
        self.assertEqual(h["content-type"], "text/html; charset=utf-8")
        self.assertEqual(h["cache-control"], "no-cache")
        self.assertIn(b'<meta name="csrf-token" content="', body)
        self.assertNotIn(b"{{", body, "template markers are filled in")
        self.assertEqual(self.get("/index.html")[2], body)

    def test_security_headers_everywhere(self):
        for path in ("/", "/api/meta", "/nope", "/static/app.js"):
            with self.subTest(path=path):
                _, h, _ = self.get(path)
                csp = h["content-security-policy"]
                for part in ("default-src 'none'", "script-src 'self'", "frame-ancestors 'none'",
                             "require-trusted-types-for 'script'"):
                    self.assertIn(part, csp)
                self.assertNotIn("unsafe-inline", csp)
                self.assertNotIn("unsafe-eval", csp)
                self.assertEqual(h["x-content-type-options"], "nosniff")
                self.assertEqual(h["x-frame-options"], "DENY")
                self.assertEqual(h["referrer-policy"], "no-referrer")
                self.assertEqual(h["cross-origin-opener-policy"], "same-origin")
                self.assertEqual(h["server"], "product-tester", "no Python version in the Server header")

    def test_static_assets_are_versioned_cached_and_compressed(self):
        _, _, html = self.get("/")
        import re
        assets = re.findall(rb'"(/static/[^"]+\?v=[0-9a-f]{12})"', html)
        self.assertEqual(len(assets), 3)
        for a in assets:
            path = a.decode()
            with self.subTest(path=path):
                st, h, body = self.get(path, **{"Accept-Encoding": "gzip"})
                self.assertEqual(st, 200)
                self.assertIn("immutable", h["cache-control"])
                if not path.startswith("/static/favicon"):
                    self.assertEqual(h.get("content-encoding"), "gzip")
                st2, h2, body2 = self.get(path, **{"If-None-Match": h["etag"]})
                self.assertEqual((st2, body2), (304, b""))
                st3, h3, _ = self.get(path)
                self.assertNotIn("content-encoding", h3, "no gzip unless the client asks")

    def test_static_types(self):
        self.assertEqual(self.get("/static/app.js")[1]["content-type"], "text/javascript; charset=utf-8")
        self.assertEqual(self.get("/static/app.css")[1]["content-type"], "text/css; charset=utf-8")
        self.assertEqual(self.get("/static/favicon.svg")[1]["content-type"], "image/svg+xml")

    def test_not_found_and_traversal(self):
        for path in ("/nope", "/static/missing.js", "/static/../server.py", "/static/%2e%2e/server.py",
                     "/static//etc/passwd", "/../db/instat.db", "/web/server.py", "/api/../index.html"):
            with self.subTest(path=path):
                st, h, body = self.get(path)
                self.assertEqual(st, 404)
                self.assertEqual(json.loads(body), {"error": "not found"})

    def test_head(self):
        c = http.client.HTTPConnection("127.0.0.1", self.fx.port, timeout=5)
        c.request("HEAD", "/", headers={"Host": self.fx.host})
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        self.assertEqual(r.read(), b"")
        c.close()

    def test_other_methods(self):
        for m in ("PUT", "DELETE", "PATCH", "OPTIONS", "TRACE"):
            with self.subTest(method=m):
                st, h, body = self.fx.request(m, "/api/meta")
                self.assertEqual(st, 405)
                self.assertEqual(h["allow"], "GET, HEAD, POST")
                self.assertIn("content-security-policy", h)


class Api(Base):
    def test_meta(self):
        st, h, body = self.get("/api/meta", **{"Accept-Encoding": "gzip"})
        self.assertEqual(st, 200)
        self.assertEqual(h["cache-control"], "no-store")
        m = json.loads(body)
        self.assertEqual(len(m["labels"]), 51)
        self.assertEqual(set(m["labels"]) - set(m["catalog"]), set())
        self.assertEqual(len(m["defaults"]), 7)
        self.assertNotIn("_about", m["defaults"])
        self.assertIn("avg_gross_wage", m["national"])
        self.assertEqual({p["id"] for p in m["products"]}, {"car_loan", "consumer_loan", "mortgage", "sme_loan"})

    def test_product(self):
        st, _, body = self.get("/api/product?id=car_loan")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body), self.profile)
        for bad in ("", "defaults", "../db/instat", "CAR_LOAN", "car_loan.json", "nope", "car_loan%00"):
            with self.subTest(id=bad):
                self.assertEqual(self.get("/api/product?id=" + bad)[0], 404)
        self.assertEqual(self.get("/api/product")[0], 404)

    def test_run_matches_the_engine(self):
        st, h, out = self.post("/api/run", {"profile": self.profile, "gender": "total"})
        self.assertEqual(st, 200)
        self.assertRegex(h["server-timing"], r"^engine;dur=\d+(\.\d)?$")
        direct = json.loads(json.dumps(engine.to_json(engine.run(self.profile, save=False)), default=str))
        self.assertEqual(out, direct)
        self.assertEqual(len(out["dimensions"]), 33)

    def test_run_each_gender_and_product(self):
        for pid in ("car_loan", "mortgage", "consumer_loan", "sme_loan"):
            for g in ("total", "male", "female"):
                with self.subTest(product=pid, gender=g):
                    st, _, out = self.post("/api/run", {"profile": load_product(pid), "gender": g})
                    self.assertEqual(st, 200, out)
                    self.assertEqual(out["gender"], g)

    def test_run_does_not_save(self):
        self.post("/api/run", {"profile": self.profile})
        self.assertEqual(json.loads(self.get("/api/runs")[2]), [])

    def test_validation_errors_are_400_with_a_message(self):
        p = dict(self.profile, name="")
        st, _, out = self.post("/api/run", {"profile": p})
        self.assertEqual((st, out), (400, {"error": "Name is required"}))
        st, _, out = self.post("/api/run", {})
        self.assertEqual(st, 400)

    def test_save_profile(self):
        p = dict(self.profile, id="zz_saved", name="Saved <b>copy</b>", evil="x")
        st, _, out = self.post("/api/save_profile", {"profile": p})
        self.assertEqual(st, 200, out)
        self.assertIn("zz_saved", {x["id"] for x in out["products"]})
        path = os.path.join(self.fx.products, "zz_saved.json")
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertNotIn("evil", saved, "only validated fields are written")
        self.assertEqual(saved["name"], "Saved <b>copy</b>", "text is stored as text, not interpreted")
        self.assertEqual(json.loads(self.get("/api/product?id=zz_saved")[2]), saved)
        self.assertFalse([f for f in os.listdir(self.fx.products) if f.startswith(".tmp-")], "no temp files left")

    def test_save_run_and_history(self):
        st, _, out = self.post("/api/save_run", {"profile": self.profile, "gender": "female"})
        self.assertEqual(st, 200, out)
        self.assertTrue(out["report"].startswith("reports/car_loan_female_"))
        self.assertIn("# Product test", out["markdown"])
        self.assertTrue(os.path.isfile(os.path.join(self.fx.reports, os.path.basename(out["report"]))))
        runs = json.loads(self.get("/api/runs")[2])
        self.assertEqual(runs[0]["run_id"], out["run_id"])
        self.assertEqual(runs[0]["gender"], "female")
        with sqlite3.connect(self.fx.db) as con:
            n = con.execute("SELECT count(*) FROM product_test_results WHERE run_id=?", (out["run_id"],)).fetchone()[0]
        self.assertGreater(n, 100)

    def test_meta_refreshes_after_database_change(self):
        before = json.loads(self.get("/api/meta")[2])
        with sqlite3.connect(self.fx.db) as con:
            con.execute("UPDATE indicator_catalog SET description='changed' WHERE dimension='qark' AND "
                        "indicator='population'")
        os.utime(self.fx.db, ns=(time.time_ns(), time.time_ns() + 2 * 10**9))
        after = json.loads(self.get("/api/meta")[2])
        desc = lambda m: next(i["description"] for i in m["catalog"]["qark"] if i["indicator"] == "population")  # noqa: E731
        self.assertNotEqual(desc(before), "changed")
        self.assertEqual(desc(after), "changed")


class Security(Base):
    """Requests a hostile web page, a confused client or a misbehaving script could send."""

    def test_csrf_token_required(self):
        body = {"profile": self.profile}
        for headers in ({"Content-Type": "application/json"},
                        {"Content-Type": "application/json", "X-CSRF-Token": "guess"},
                        {"Content-Type": "application/json", "X-CSRF-Token": ""}):
            with self.subTest(headers=headers):
                st, _, b = self.fx.request("POST", "/api/save_profile", body, headers)
                self.assertEqual(st, 403)
                self.assertIn(b"CSRF", b)

    def test_form_posts_refused(self):
        for ctype in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data", ""):
            with self.subTest(ctype=ctype):
                st = self.fx.request("POST", "/api/save_run", {"profile": self.profile},
                                     {"Content-Type": ctype, "X-CSRF-Token": self.fx.token})[0]
                self.assertEqual(st, 415)

    def test_cross_origin_refused(self):
        for origin in ("https://evil.example", "http://127.0.0.1:1", "null", f"http://127.0.0.1.evil:{self.fx.port}"):
            with self.subTest(origin=origin):
                self.assertEqual(self.post("/api/run", {"profile": self.profile}, Origin=origin)[0], 403)
        self.assertEqual(self.post("/api/run", {"profile": self.profile},
                                   Origin=f"http://127.0.0.1:{self.fx.port}")[0], 200)
        for site in ("cross-site", "same-site"):
            with self.subTest(site=site):
                self.assertEqual(self.post("/api/run", {"profile": self.profile}, **{"Sec-Fetch-Site": site})[0], 403)

    def test_dns_rebinding_refused(self):
        for host in ("evil.example", f"evil.example:{self.fx.port}", "127.0.0.1", "0.0.0.0:%d" % self.fx.port, ""):
            with self.subTest(host=host):
                self.assertEqual(self.fx.request("GET", "/api/meta", headers={"Host": host})[0], 421)
        self.assertEqual(self.fx.request("GET", "/api/meta", headers={"Host": f"localhost:{self.fx.port}"})[0], 200)

    def test_no_cors_headers(self):
        _, h, _ = self.get("/api/meta", Origin="https://evil.example")
        self.assertNotIn("access-control-allow-origin", h)

    def test_bodies(self):
        J = {"Content-Type": "application/json", "X-CSRF-Token": self.fx.token}
        cases = [(b"x" * (300 * 1024), 413), (b"[1,2]", 400), (b"not json", 400), (b"\xff\xfe", 400),
                 (b'{"profile": {"id": "x1", "name": "a", "loan": {"amount": NaN}}}', 400),
                 (b'{"profile": {"id": "x1", "name": "a", "loan": {"amount": Infinity}}}', 400), (b"", 400)]
        for raw, want in cases:
            with self.subTest(raw=raw[:30]):
                self.assertEqual(self.fx.request("POST", "/api/run", raw=raw, headers=J)[0], want)

    def test_missing_or_negative_length(self):
        for length in ("", "-1", "abc"):
            with self.subTest(length=length):
                s = socket.create_connection(("127.0.0.1", self.fx.port), timeout=5)
                head = (f"POST /api/run HTTP/1.1\r\nHost: {self.fx.host}\r\nContent-Type: application/json\r\n"
                        f"X-CSRF-Token: {self.fx.token}\r\n" + (f"Content-Length: {length}\r\n" if length else "") +
                        "\r\n")
                s.sendall(head.encode())
                status = s.recv(200).split(b"\r\n")[0]
                s.close()
                self.assertIn(status.split()[1], (b"411", b"413"))

    def test_gender_cannot_reach_the_file_system(self):
        for g in ("../../../tmp/x", "female/../../x", "x" * 300):
            with self.subTest(g=g):
                st, _, out = self.post("/api/save_run", {"profile": self.profile, "gender": g})
                self.assertEqual(st, 400)
        self.assertEqual(os.listdir(self.fx.reports) if os.path.isdir(self.fx.reports) else [], [])

    def test_ids_cannot_reach_the_file_system(self):
        for pid in ("../evil", "defaults", "x/y", "..", "con"):
            with self.subTest(pid=pid):
                st = self.post("/api/save_profile", {"profile": dict(self.profile, id=pid)})[0]
                self.assertEqual(st, 400 if pid != "con" else 200)
        self.assertTrue(os.path.isfile(os.path.join(self.fx.products, "defaults.json")))

    def test_injection_payloads_are_rejected(self):
        p = json.loads(json.dumps(self.profile))
        p["dimensions"]["qark"]["weight_in_joint"] = '0.5" onmouseover="alert(1)'
        self.assertEqual(self.post("/api/run", {"profile": p})[0], 400)
        p = json.loads(json.dumps(self.profile))
        p["dimensions"]["x' OR 1=1; --"] = {"criteria": []}
        self.assertEqual(self.post("/api/run", {"profile": p})[0], 400)

    def test_internal_errors_hide_details(self):
        with unittest.mock.patch.object(engine, "run", side_effect=RuntimeError("secret path /Users/x")), \
                unittest.mock.patch("traceback.print_exc"):
            st, _, out = self.post("/api/run", {"profile": self.profile})
        self.assertEqual(st, 500)
        self.assertNotIn("secret", json.dumps(out))

    def test_save_rate_limit(self):
        codes = [self.post("/api/save_profile", {"profile": dict(self.profile, id=f"rl_{i}")})[0] for i in range(22)]
        self.assertEqual(codes[:20], [200] * 20)
        self.assertEqual(codes[20:], [429, 429])
        self.assertEqual(self.post("/api/run", {"profile": self.profile})[0], 200, "scoring is not rate limited")


class Connections(Base):
    def test_keep_alive(self):
        c = http.client.HTTPConnection("127.0.0.1", self.fx.port, timeout=5)
        for _ in range(5):
            st, h, _ = self.fx.request("GET", "/api/meta", conn=c)
            self.assertEqual(st, 200)
        c.close()

    def test_oversized_body_closes_the_connection(self):
        c = http.client.HTTPConnection("127.0.0.1", self.fx.port, timeout=5)
        st, h, _ = self.fx.request("POST", "/api/run", raw=b"x" * (300 * 1024), conn=c,
                                   headers={"Content-Type": "application/json", "X-CSRF-Token": self.fx.token})
        self.assertEqual((st, h.get("connection")), (413, "close"))
        c.close()

    def test_slow_client_is_dropped(self):
        s = socket.create_connection(("127.0.0.1", self.fx.port))
        s.sendall(f"GET / HTTP/1.1\r\nHost: {self.fx.host}\r\n".encode())
        s.settimeout(15)
        t = time.time()
        try:
            data = s.recv(100)
        except OSError:
            data = b""
        s.close()
        self.assertLess(time.time() - t, 10)
        self.assertNotIn(b"200 OK", data)

    def test_parallel_requests(self):
        results = []

        def worker():
            for _ in range(10):
                results.append(self.post("/api/run", {"profile": self.profile})[0])

        threads = [threading.Thread(target=worker) for _ in range(12)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(results), 120)
        self.assertTrue(set(results) <= {200, 503}, set(results))
        self.assertGreater(results.count(200), 100)

    def test_bad_request_line(self):
        s = socket.create_connection(("127.0.0.1", self.fx.port), timeout=5)
        s.sendall(b"GET / HTTP/1.x\r\n\r\n")
        data = s.recv(2000)
        s.close()
        self.assertIn(b"400", data.split(b"\r\n")[0])
        self.assertIn(b"content-security-policy", data.lower())

    def test_speed(self):
        self.post("/api/run", {"profile": self.profile})
        t = time.perf_counter()
        for _ in range(20):
            self.post("/api/run", {"profile": self.profile})
        self.assertLess((time.perf_counter() - t) / 20, 0.1, "a rescore over HTTP should take well under 100 ms")


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()
