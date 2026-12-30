"""Local web app for testing bank products against INSTAT data.

Usage:
    .venv/bin/python web/server.py            # then open http://127.0.0.1:8765
    .venv/bin/python web/server.py --port 9000

Runs only on this computer (127.0.0.1) and uses the same database and scoring
engine as test_product.py.

Security model (the app is local, but any web page open in the same browser can
try to reach it):
  * Host header must be 127.0.0.1/localhost on our port (stops DNS rebinding).
  * Every POST needs the per-start CSRF token, a JSON content type and, when the
    browser sends them, a same-origin Origin / Sec-Fetch-Site. Cross-site pages
    can neither read the token nor send these requests without a CORS preflight,
    which this server never grants.
  * Request bodies are capped and every profile is rebuilt from known keys with
    checked types and ranges (validation.py). Output file names come only from
    validated values.
  * Responses carry a strict Content-Security-Policy (no inline script, Trusted
    Types required), nosniff, no framing, no referrer.
  * Socket timeouts, a cap on concurrent requests and a limit on saves per minute.
"""
import argparse
import collections
import datetime as dt
import gzip
import hashlib
import hmac
import json
import os
import pathlib
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import test_product as engine  # noqa: E402
from validation import ID_RE, clean_gender, clean_profile  # noqa: E402

PRODUCTS = os.path.join(ROOT, "products")
REPORTS = engine.REPORTS
STATIC = os.path.join(HERE, "static")

MAX_BODY = 256 * 1024          # bytes; a full profile is ~10 KB
DRAIN_LIMIT = 4 * 1024 * 1024  # larger bodies are not read at all; the connection is just closed
MAX_CONCURRENT = 8             # requests handled at once
SAVES_PER_MINUTE = 20
GZIP_MIN = 1024

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
       "require-trusted-types-for 'script'; trusted-types 'none'")
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()",
}
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}

CSRF_TOKEN = secrets.token_urlsafe(32)


# --------------------------------------------------------------------------- static files (in memory)

class Static:
    """index.html and web/static/*, held in memory with gzip copies and ETags.

    Asset URLs in index.html carry a content hash, so assets can be cached for
    good; index.html itself is always revalidated. Files are reloaded when they
    change on disk."""

    def __init__(self):
        self.lock = threading.Lock()
        self.key = None
        self.files = {}

    def _stamp(self):
        names = [os.path.join(HERE, "index.html")] + [
            os.path.join(STATIC, n) for n in sorted(os.listdir(STATIC))]
        return tuple((n, os.stat(n).st_mtime_ns) for n in names)

    def _entry(self, body, ctype, cache):
        return {"body": body, "gz": gzip.compress(body, 9) if len(body) > GZIP_MIN else None,
                "etag": '"%s"' % hashlib.sha256(body).hexdigest()[:20], "type": ctype, "cache": cache}

    def get(self, path):
        stamp = self._stamp()
        if stamp != self.key:
            with self.lock:
                files, version = {}, hashlib.sha256()
                for name in sorted(os.listdir(STATIC)):
                    ext = os.path.splitext(name)[1]
                    if ext not in TYPES:
                        continue
                    with open(os.path.join(STATIC, name), "rb") as f:
                        body = f.read()
                    version.update(body)
                    files["/static/" + name] = self._entry(body, TYPES[ext], "public, max-age=31536000, immutable")
                with open(os.path.join(HERE, "index.html"), encoding="utf-8") as f:
                    html = f.read()
                html = html.replace("{{v}}", version.hexdigest()[:12]).replace("{{csrf}}", CSRF_TOKEN)
                files["/"] = self._entry(html.encode(), TYPES[".html"], "no-cache")
                self.files, self.key = files, stamp
        return self.files.get(path)


STATIC_FILES = Static()


# --------------------------------------------------------------------------- data

def ro_connect():
    return sqlite3.connect(pathlib.Path(engine.DB).as_uri() + "?mode=ro", uri=True)


_meta_cache = {"key": None}


def meta():
    """Labels, indicator catalog, defaults and national figures; rebuilt when the DB or defaults change."""
    key = (engine._file_key(engine.DB), engine._file_key(engine.DEFAULTS))
    if _meta_cache["key"] != key:
        con = ro_connect()
        catalog = {}
        for dim, ind, unit, period, desc in con.execute(
                "SELECT dimension, indicator, unit, period, description FROM indicator_catalog ORDER BY 1, 2"):
            catalog.setdefault(dim, []).append({"indicator": ind, "unit": unit, "period": period,
                                                "description": desc})
        national = {ind: {"value": v, "unit": u, "period": p} for ind, v, u, p in con.execute(
            "SELECT indicator, value, unit, period FROM segment_indicators WHERE dimension='national'")}
        con.close()
        allowed = {d: {i["indicator"] for i in inds} for d, inds in catalog.items() if d in engine.LABELS}
        _meta_cache.update(key=key, allowed=allowed, data={
            "labels": engine.LABELS, "catalog": catalog, "defaults": engine.load_defaults(), "national": national})
    return _meta_cache


def list_products():
    out = []
    for name in sorted(os.listdir(PRODUCTS)):
        pid = name[:-5]
        if not name.endswith(".json") or not ID_RE.fullmatch(pid) or pid == "defaults":
            continue
        try:
            with open(os.path.join(PRODUCTS, name), encoding="utf-8") as f:
                p = json.load(f)
            out.append({"id": pid, "name": str(p.get("name") or pid)})
        except (OSError, ValueError):
            continue
    return out


def read_product(pid):
    if not isinstance(pid, str) or not ID_RE.fullmatch(pid) or pid == "defaults":
        raise LookupError
    path = os.path.join(PRODUCTS, pid + ".json")
    if not os.path.isfile(path):
        raise LookupError
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def runs():
    con = ro_connect()
    try:
        rows = con.execute("SELECT run_id, product_id, product_name, run_at, gender, monthly_payment "
                           "FROM product_tests ORDER BY run_id DESC LIMIT 50").fetchall()
    except sqlite3.OperationalError:  # no run saved yet
        rows = []
    con.close()
    return [dict(zip(["run_id", "product_id", "product_name", "run_at", "gender", "monthly_payment"], r))
            for r in rows]


def write_atomic(path, text):
    """Write via a temp file + rename, so a crash never leaves a half-written file."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def strict_json(raw):
    def reject(c):
        raise ValueError(f"invalid number {c}")
    return json.loads(raw, parse_constant=reject)


# --------------------------------------------------------------------------- limits

_slots = threading.BoundedSemaphore(MAX_CONCURRENT)
_saves = collections.deque()
_saves_lock = threading.Lock()


def allow_save():
    now = time.monotonic()
    with _saves_lock:
        while _saves and now - _saves[0] > 60:
            _saves.popleft()
        if len(_saves) >= SAVES_PER_MINUTE:
            return False
        _saves.append(now)
        return True


class HttpError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"   # keep-alive: no new connection per request
    server_version = "product-tester"
    sys_version = ""
    timeout = 20                    # seconds; drops slow or idle connections

    def log_message(self, fmt, *args):
        if not (args and isinstance(args[0], str) and "/api/run" in args[0]):
            sys.stderr.write("%s - %s\n" % (self.log_date_time_string(), fmt % args))

    # ---- responses
    def send(self, code, body, ctype="application/json; charset=utf-8", cache="no-store", etag=None,
             gz_body=None, extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, separators=(",", ":"), default=str).encode()
        headers = getattr(self, "headers", None)  # missing when the request line itself was malformed
        accepts_gzip = headers is not None and "gzip" in (headers.get("Accept-Encoding") or "")
        if accepts_gzip and gz_body is None and len(body) > GZIP_MIN:
            gz_body = gzip.compress(body, 5)
        use_gz = accepts_gzip and gz_body is not None
        data = gz_body if use_gz else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("Vary", "Accept-Encoding")
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
        if etag:
            self.send_header("ETag", etag)
        for k, v in {**SECURITY_HEADERS, **(extra or {})}.items():
            self.send_header(k, v)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def fail(self, code, message):
        self.send(code, {"error": message})

    def version_string(self):
        return self.server_version

    def send_error(self, code, message=None, explain=None):
        # http.server's own errors (bad request line, unknown method, ...) get the same
        # JSON body and security headers as everything else, and close the connection
        self.close_connection = True
        if self.request_version == "HTTP/0.9":  # unparsable request line: still answer with a status and headers
            self.request_version = "HTTP/1.0"
        try:
            self.fail(code, message or self.responses.get(code, ("error",))[0])
        except OSError:
            pass

    def method_not_allowed(self):
        self.close_connection = True
        self.send(405, {"error": "method not allowed"}, extra={"Allow": "GET, HEAD, POST"})

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = method_not_allowed

    # ---- request checks
    def check_host(self):
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            raise HttpError(421, "unexpected Host header")

    def check_post(self):
        port = self.server.server_address[1]
        origin = self.headers.get("Origin")
        if origin is not None and origin not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            raise HttpError(403, "cross-origin request refused")
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
            raise HttpError(403, "cross-site request refused")
        if not hmac.compare_digest(self.headers.get("X-CSRF-Token") or "", CSRF_TOKEN):
            raise HttpError(403, "missing or invalid CSRF token (reload the page)")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            raise HttpError(415, "expected application/json")

    def read_json(self):
        try:
            n = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise HttpError(411, "Content-Length required") from None
        if n < 0 or n > MAX_BODY:
            self.close_connection = True
            if 0 < n <= DRAIN_LIMIT:  # read and drop it, so the client can see the 413 instead of a reset
                while n > 0:
                    chunk = self.rfile.read(min(n, 65536))
                    if not chunk:
                        break
                    n -= len(chunk)
            raise HttpError(413, "request too large")
        try:
            body = strict_json(self.rfile.read(n).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HttpError(400, "invalid JSON") from None
        if not isinstance(body, dict):
            raise HttpError(400, "expected a JSON object")
        return body

    def handle_safely(self, route):
        if not _slots.acquire(timeout=2):
            self.close_connection = True
            return self.fail(503, "server busy, try again")
        try:
            self.check_host()
            route()
        except HttpError as e:
            self.fail(e.code, str(e))
        except ValueError as e:      # validation messages are written for users
            self.fail(400, str(e))
        except LookupError:
            self.fail(404, "not found")
        except Exception:  # noqa: BLE001 — log the detail, show nothing internal
            traceback.print_exc()
            self.fail(500, "internal error (details in the server log)")
        finally:
            _slots.release()

    # ---- routes
    def do_GET(self):
        self.handle_safely(self.route_get)

    def do_HEAD(self):
        self.handle_safely(self.route_get)

    def do_POST(self):
        self.handle_safely(self.route_post)

    def route_get(self):
        url = urllib.parse.urlsplit(self.path)
        path = "/" if url.path in ("/", "/index.html") else url.path
        if path == "/" or path.startswith("/static/"):
            f = STATIC_FILES.get(path)
            if not f:
                raise LookupError
            if self.headers.get("If-None-Match") == f["etag"]:
                return self.send(304, b"", f["type"], f["cache"], f["etag"])
            return self.send(200, f["body"], f["type"], f["cache"], f["etag"], gz_body=f["gz"])
        if path == "/api/meta":
            return self.send(200, {**meta()["data"], "products": list_products()})
        if path == "/api/product":
            q = urllib.parse.parse_qs(url.query)
            return self.send(200, read_product((q.get("id") or [""])[0]))
        if path == "/api/runs":
            return self.send(200, runs())
        raise LookupError

    def route_post(self):
        path = urllib.parse.urlsplit(self.path).path
        if path not in ("/api/run", "/api/save_run", "/api/save_profile"):
            raise LookupError
        self.check_post()
        req = self.read_json()
        allowed = meta()["allowed"]
        profile = clean_profile(req.get("profile"), allowed, tuple(meta()["data"]["defaults"]))

        if path == "/api/run":
            gender = clean_gender(req.get("gender", "total"))
            t = time.perf_counter()
            out = engine.to_json(engine.run(profile, gender, save=False))
            ms = (time.perf_counter() - t) * 1000
            return self.send(200, out, extra={"Server-Timing": f"engine;dur={ms:.1f}"})

        if not allow_save():
            raise HttpError(429, "too many saves; wait a minute")
        if path == "/api/save_run":
            gender = clean_gender(req.get("gender", "total"))
            ctx = engine.run(profile, gender, save=True)
            md = engine.report(ctx)
            os.makedirs(REPORTS, exist_ok=True)
            suffix = "" if gender == "total" else f"_{gender}"
            name = f"{profile['id']}{suffix}_{dt.date.today().isoformat()}.md"  # built from validated parts only
            write_atomic(os.path.join(REPORTS, name), md + "\n")
            return self.send(200, {"run_id": ctx["run_id"], "report": f"reports/{name}", "markdown": md})

        write_atomic(os.path.join(PRODUCTS, profile["id"] + ".json"),
                     json.dumps(profile, ensure_ascii=False, indent=2) + "\n")
        return self.send(200, {"id": profile["id"], "products": list_products()})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def handle_error(self, request, client_address):
        # a client that hangs up mid-request is normal; anything else is logged
        if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    # warm the caches so the first request is as fast as the rest
    meta()
    engine.indicator_rows()
    STATIC_FILES.get("/")
    srv = Server(("127.0.0.1", args.port), Handler)
    print(f"Product tester running at http://127.0.0.1:{args.port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
