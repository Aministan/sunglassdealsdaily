#!/usr/bin/env python3
"""Check the built site. Does not request any URL."""
import html
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import links

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "site")
DATA = json.load(open(os.path.join(ROOT, "data", "links.json"), encoding="utf-8"))
errors = []


def fail(msg):
    errors.append(msg)


known = set()
for product in DATA["products"]:
    for offer in product["offers"]:
        values = []
        for key in ("price", "compare_at", "was", "msrp"):
            price = offer.get(key)
            if isinstance(price, (int, float)) and not isinstance(price, bool) and price > 0:
                known.add(f"{float(price):.2f}")
                values.append(float(price))
        sale = offer.get("price")
        regular = offer.get("compare_at")
        if (
            isinstance(sale, (int, float)) and not isinstance(sale, bool)
            and isinstance(regular, (int, float)) and not isinstance(regular, bool)
            and regular > sale > 0
        ):
            known.add(f"{float(regular) - float(sale):.2f}")

AWIN_HREF = re.compile(
    r"^https://www\.awin1\.com/cread\.php\?awinmid=(\d+)&awinaffid=3177541&clickref=([a-z0-9_-]+)&ued=(https%3A%2F%2F\S+)$"
)

html_files = []
for dirpath, _, names in os.walk(OUT):
    for name in names:
        if name.endswith(".html"):
            html_files.append(os.path.join(dirpath, name))

awin_hrefs = []

if not html_files:
    fail("no html")

money_re = re.compile(r"\$(\d{1,4}\.\d{2})")
href_re = re.compile(r'href="([^"]+)"')
img_re = re.compile(r'<img\b[^>]*\bsrc="([^"]+)"')
ld_re = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
sid_re = re.compile(r'data-sid="([^"]*)"')
h3_re = re.compile(r"<h3>(.*?)</h3>", re.S)

for path in html_files:
    text = open(path, encoding="utf-8").read()
    rel = os.path.relpath(path, OUT)
    page_awin = []
    for href in href_re.findall(text):
        raw = html.unescape(href)
        if "awin1.com" in raw.lower():
            page_awin.append(raw)
            awin_hrefs.append(raw)
            if links.safe_request_url(raw) is not None:
                fail(f"{rel}: validator was willing to request an awin url")
            continue
        if links.is_tracking_url(raw) or links.is_blocked_url(raw):
            fail(f"{rel}: bad href {raw}")
        if raw.startswith("http") and "sid=" in raw:
            fail(f"{rel}: sid on a live URL before CJ approval {raw}")
    scrubbed = text
    for raw in page_awin:
        scrubbed = scrubbed.replace(raw, "")
        scrubbed = scrubbed.replace(html.escape(raw, quote=True), "")
    for host in links.TRACKING_DOMAINS + links.BLOCKED_DOMAINS:
        if host in scrubbed.lower():
            fail(f"{rel}: contains {host}")
    for match in money_re.finditer(text):
        if match.group(1) not in known:
            fail(f"{rel}: dollar {match.group(1)} is not a stored price")
    for src in img_re.findall(text):
        if links.is_tracking_url(src) or links.is_blocked_url(src) or "awin1.com" in src.lower():
            fail(f"{rel}: bad image {src}")
        if src.startswith("/media/products/"):
            if not os.path.isfile(os.path.join(OUT, src.lstrip("/"))):
                fail(f"{rel}: missing hosted image {src}")
    for sid in sid_re.findall(text):
        if not re.fullmatch(r"[a-z0-9_-]{1,64}", sid):
            fail(f"{rel}: bad sid {sid}")
    for raw in ld_re.findall(text):
        try:
            node = json.loads(raw)
        except json.JSONDecodeError as exc:
            fail(f"{rel}: json-ld {exc}")
            continue
        blob = json.dumps(node)
        if "aggregateRating" in blob or "ratingValue" in blob or "reviewCount" in blob:
            fail(f"{rel}: rating schema")
        def walk(obj):
            if isinstance(obj, dict):
                if obj.get("@type") == "Offer" or (isinstance(obj.get("@type"), list) and "Offer" in obj["@type"]):
                    price = obj.get("price")
                    if price not in known:
                        fail(f"{rel}: offer price {price}")
                    if "availability" in obj and obj["availability"] not in (
                        "https://schema.org/OutOfStock",
                        "https://schema.org/InStock",
                    ):
                        fail(f"{rel}: bad availability")
                    if obj.get("availability") == "https://schema.org/InStock":
                        fail(f"{rel}: InStock was not verified")
                if obj.get("@type") == "FAQPage":
                    questions = [q.get("name") for q in obj.get("mainEntity") or []]
                    visible = [html.unescape(re.sub("<.*?>", "", h)) for h in h3_re.findall(text)]
                    if questions != visible:
                        fail(f"{rel}: FAQPage does not match visible questions {questions!r} vs {visible!r}")
                for value in obj.values():
                    walk(value)
            elif isinstance(obj, list):
                for value in obj:
                    walk(value)
        walk(node)

prefix = os.environ.get("PATH_PREFIX", "").rstrip("/")
expected_host = os.environ.get("SITE_URL", "https://sunglassdealsdaily.com").rstrip("/")
missing_links = []
for path in html_files:
    text = open(path, encoding="utf-8").read()
    rel = os.path.relpath(path, OUT)
    if "aministan.github.io" in text or "/sunglassdealsdaily/" in text:
        fail(f"{rel}: still points at the github.io project path")
    for href in href_re.findall(text):
        if href.startswith(("http://", "https://", "mailto:", "#")):
            continue
        if prefix:
            if not href.startswith(prefix + "/") and href.rstrip("/") != prefix:
                continue
            rest = href[len(prefix):]
        else:
            if not href.startswith("/"):
                continue
            rest = href
        if href.endswith((".xml", ".txt", ".png", ".svg", ".json")):
            target = os.path.join(OUT, rest.lstrip("/"))
        else:
            target = os.path.join(OUT, rest.strip("/"), "index.html")
            if rest.strip("/") == "":
                target = os.path.join(OUT, "index.html")
        if not os.path.exists(target):
            missing_links.append(f"{rel} -> {href}")
if missing_links:
    fail("broken internal links:\n" + "\n".join(missing_links[:30]))

if os.path.exists(os.path.join(OUT, "CNAME")):
    fail("CNAME should not be written yet")

robots = open(os.path.join(OUT, "robots.txt"), encoding="utf-8").read()
if f"Sitemap: {expected_host}/sitemap.xml" not in robots:
    fail(f"robots sitemap is not {expected_host}/sitemap.xml")
for rule in ("Disallow: /go/", "Disallow: /out/", "Disallow: /redirect/", "Disallow: /r/"):
    if rule not in robots:
        fail(f"robots missing {rule}")

tracked = {}
for product in DATA["products"]:
    row = DATA["merchants"][product["merchant"]]
    if (row.get("network") or "").lower() == "awin" and row.get("tracked"):
        for offer in product["offers"]:
            tracked[offer["url"]] = str(row.get("awin_advertiser_id"))
seen_awin = set()
for href_value in awin_hrefs:
    match = AWIN_HREF.match(href_value)
    if not match:
        fail(f"awin href does not match the deeplink format: {href_value}")
        continue
    mid, _clickref, ued = match.groups()
    product_url = urllib.parse.unquote(ued)
    if tracked.get(product_url) != mid:
        fail(f"awin href is not a tracked product: {href_value}")
    else:
        seen_awin.add(product_url)
    if links.safe_request_url(href_value) is not None:
        fail("validator was willing to request an awin url")
missing_awin = [url for url in tracked if url not in seen_awin]
if missing_awin:
    fail(f"tracked product missing an awin href: {missing_awin[0]}")

for path in html_files:
    text = open(path, encoding="utf-8").read()
    rel = os.path.relpath(path, OUT)
    for tag in re.findall(r"<a\b[^>]*>", text):
        raw_tag = html.unescape(tag)
        outbound = "awin1.com" in raw_tag.lower() or ('class="btn"' in tag and "http" in raw_tag)
        if outbound and 'rel="sponsored nofollow noopener"' not in tag:
            fail(f"{rel}: outbound link missing rel sponsored nofollow noopener")
home = open(os.path.join(OUT, "index.html"), encoding="utf-8").read()
if f'rel="canonical" href="{expected_host}/"' not in home:
    fail(f"homepage canonical is not {expected_host}/")
sitemap = open(os.path.join(OUT, "sitemap.xml"), encoding="utf-8").read()
if expected_host not in sitemap:
    fail("sitemap is not on the custom domain")
if sitemap.count("<loc>") < 40:
    fail("sitemap looks short")
if "404" in sitemap:
    fail("404 is in the sitemap")
if "<lastmod>" not in sitemap or sitemap.count("<lastmod>") != sitemap.count("<loc>"):
    fail("sitemap lastmod is missing")
for lastmod in re.findall(r"<lastmod>([^<]+)</lastmod>", sitemap):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", lastmod):
        fail(f"sitemap lastmod is not a date: {lastmod}")

title_re = re.compile(r"<title>(.*?)</title>", re.S)
h1_re = re.compile(r"<h1>(.*?)</h1>", re.S)
seasonal = re.compile(r"black\s*friday|cyber\s*monday", re.I)
for path in html_files:
    text = open(path, encoding="utf-8").read()
    rel = os.path.relpath(path, OUT)
    for label, match in (("title", title_re.search(text)), ("h1", h1_re.search(text))):
        visible = html.unescape(re.sub(r"<[^>]+>", "", match.group(1) if match else ""))
        if seasonal.search(visible):
            fail(f"{rel}: {label} names a finished season: {visible}")

archive = os.path.join(OUT, "black-friday-sunglass-deals", "index.html")
if not os.path.isfile(archive):
    fail("black friday archive URL is missing")
else:
    archive_html = open(archive, encoding="utf-8").read()
    if "Black Friday 2026 sunglass deals (archive)" not in archive_html:
        fail("archive page is missing its dated label")
    if 'rel="canonical" href="https://sunglassdealsdaily.com/gifts/christmas-sunglasses/"' not in archive_html:
        fail("archive canonical is not the Christmas gift hub")
home_title = html.unescape(title_re.search(home).group(1))
if "Sunglass gifts and deals, December 2026" not in home_title:
    fail(f"home title is {home_title}")
if 'href="/gifts/christmas-sunglasses/"' not in home:
    fail("home does not link the Christmas gift hub")

if errors:
    print("\n".join(errors))
    raise SystemExit(f"{len(errors)} validation errors")
print(f"validate ok: {len(html_files)} html files, {len(known)} stored prices")
