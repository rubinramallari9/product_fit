"""Scrape data tables ("Shifrat" tab) from every INSTAT topic page.

Usage: python3 -I scrape_instat.py <out_dir> [--survey]
"""
import csv
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "https://www.instat.gov.al"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh) instat-data-mirror"}
DATA_EXT = {"xlsx", "xls", "csv", "xlsm", "zip", "px", "ods", "json", "txt"}


def get(url, binary=False, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read()
                return body if binary else body.decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def slug(text, maxlen=90):
    text = html.unescape(text)
    text = text.replace("ë", "e").replace("Ë", "E").replace("ç", "c").replace("Ç", "C")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return text[:maxlen].rstrip("_") or "untitled"


def clean(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def topic_urls():
    home = get(BASE + "/sq/")
    found = re.findall(r'href="(/sq/temat/[a-z0-9-]+/[a-z0-9-]+/)"', home)
    return sorted(set(found))


def section(page, tab_id):
    """Return the HTML of a tab pane, from its id to the next tab pane."""
    m = re.search(r'id="%s"' % tab_id, page)
    if not m:
        return ""
    nxt = re.search(r'role="tabpanel"', page[m.end():])
    return page[m.end(): m.end() + nxt.start()] if nxt else page[m.end():]


def tab_names(page):
    return {tid: clean(name) for tid, name in
            re.findall(r'href="#(tab\d+)"[^>]*role="tab"[^>]*>(.*?)</a>', page, re.S)}


GENERIC_TITLES = {"kontakt", "contact", "kerko", "kërko", "search", "menu", "instat"}


def page_title(page, fallback):
    """The topic's own heading: the last <h1> that is not site chrome ("Kontakt"), else <title>, else the slug."""
    for m in reversed(list(re.finditer(r"<h1[^>]*>(.*?)</h1>", page, re.S))):
        t = clean(m.group(1))
        if t and t.lower() not in GENERIC_TITLES:
            return t
    m = re.search(r"<title[^>]*>(.*?)</title>", page, re.S)
    if m:
        t = re.split(r"\s+[|–-]\s+", clean(m.group(1)))[0].strip()
        if t and t.lower() not in GENERIC_TITLES:
            return t
    return fallback.replace("-", " ").capitalize()


def parse_topic(path):
    page = get(BASE + path)
    _, _, cat, topic = path.strip("/").split("/")[:4]
    topic_title = page_title(page, topic)
    tabs = tab_names(page)
    figures_tab = next((t for t, n in tabs.items() if n.lower().startswith("shifr")), None)
    items, seen = [], set()

    if figures_tab:
        sec = section(page, figures_tab)
        # current accordion group heading (some topics group tables)
        for m in re.finditer(r'<a [^>]*href="(/media/[^"]+)"[^>]*download>(.*?)</a>', sec, re.S):
            href, label = html.unescape(m.group(1)), clean(m.group(2))
            if href in seen:
                continue
            seen.add(href)
            items.append({"group": "shifrat", "title": label, "href": href})

    # any other data files (non-PDF) anywhere else on the page
    for href in re.findall(r'href="(/media/[^"]+)"', page):
        href = html.unescape(href)
        ext = href.rsplit(".", 1)[-1].lower()
        if ext in DATA_EXT and href not in seen:
            seen.add(href)
            items.append({"group": "te_tjera", "title": os.path.basename(href).rsplit(".", 1)[0], "href": href})

    return {"path": path, "category": cat, "topic": topic, "topic_title": topic_title,
            "tabs": list(tabs.values()), "items": items}


def download(job):
    url, dest = job
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return dest, os.path.getsize(dest), "cached"
    try:
        body = get(url, binary=True)
    except Exception as e:  # noqa: BLE001
        return dest, 0, f"error: {e}"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(body)
    return dest, len(body), "ok"


def main():
    out = os.path.abspath(sys.argv[1])
    survey = "--survey" in sys.argv
    paths = topic_urls()
    print(f"{len(paths)} topics", flush=True)
    with ThreadPoolExecutor(6) as ex:
        topics = list(ex.map(parse_topic, paths))

    if survey:
        for t in topics:
            groups = {}
            for it in t["items"]:
                groups[it["group"]] = groups.get(it["group"], 0) + 1
            print(f'{t["category"]}/{t["topic"]}: {groups} tabs={t["tabs"]}')
        print("total items:", sum(len(t["items"]) for t in topics))
        return

    jobs, rows = [], []
    for t in topics:
        used = set()
        for i, it in enumerate(t["items"], 1):
            ext = it["href"].rsplit(".", 1)[-1].lower()
            sub = "" if it["group"] == "shifrat" else "te_tjera"
            name = f"{i:02d}_{slug(it['title'])}.{ext}"
            while name in used:
                name = name.replace(f".{ext}", f"_x.{ext}")
            used.add(name)
            dest = os.path.join(out, t["category"], t["topic"], sub, name)
            url = BASE + urllib.parse.quote(it["href"], safe="/%")
            jobs.append((url, dest))
            rows.append({"theme": t["category"], "topic": t["topic"], "topic_title": t["topic_title"],
                         "group": it["group"], "title": it["title"], "source_url": url,
                         "topic_page": BASE + t["path"],
                         "local_path": os.path.relpath(dest, out)})

    print(f"downloading {len(jobs)} files", flush=True)
    results = {}
    with ThreadPoolExecutor(8) as ex:
        for n, (dest, size, status) in enumerate(ex.map(download, jobs), 1):
            results[dest] = (size, status)
            if status.startswith("error"):
                print("  ", status, dest, flush=True)
            if n % 50 == 0:
                print(f"  {n}/{len(jobs)}", flush=True)

    for r in rows:
        size, status = results[os.path.join(out, r["local_path"])]
        r["bytes"], r["status"] = size, status
    with open(os.path.join(out, "manifest.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(out, "topics.json"), "w", encoding="utf-8") as f:
        json.dump([{k: v for k, v in t.items() if k != "items"} | {"files": len(t["items"])}
                   for t in topics], f, ensure_ascii=False, indent=2)
    ok = sum(1 for r in rows if r["status"] in ("ok", "cached"))
    print(f"done: {ok}/{len(rows)} files, {sum(r['bytes'] for r in rows)/1e6:.1f} MB")


if __name__ == "__main__":
    main()
