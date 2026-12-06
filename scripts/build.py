#!/usr/bin/env python3
"""Render data/links.json into site/.

Does not request any URL. Outbound hrefs come only from data/links.json.
A merchant CJ click_base, when one is filled in later, is wrapped in text.
An approved Awin merchant (network "awin", tracked true) is wrapped in text
as an awin1.com deeplink. That string is never requested.
A stored price is shown only when price_checked is within the last 72 hours.
"""
import datetime
import html
import json
import os
import re
import struct
import sys
import urllib.parse
import zlib
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import links

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "site")
DATA = json.load(open(os.path.join(ROOT, "data", "links.json"), encoding="utf-8"))
BASE = os.environ.get("SITE_URL", "https://sunglassdealsdaily.com").rstrip("/")
_parts = urllib.parse.urlsplit(BASE)
BASE = urllib.parse.urlunsplit((_parts.scheme, _parts.netloc.lower(), _parts.path.rstrip("/"), "", ""))
PREFIX = os.environ.get("PATH_PREFIX", "").rstrip("/")
NAME = DATA["site_name"]
OWNER = DATA["owner"]
UPDATED = datetime.date.fromisoformat(DATA["updated"])
e = html.escape
PRODUCTS = DATA["products"]
BY_ID = {p["id"]: p for p in PRODUCTS}
MERCHANTS = DATA["merchants"]
GUIDES = DATA["guides"]


def die(msg):
    raise SystemExit(msg)


def money(value):
    return f"${float(value):,.2f}"


PRICE_MAX_AGE = datetime.timedelta(hours=72)
EASTERN = ZoneInfo("America/New_York")
CONTENT_UPDATED = str(DATA.get("content_updated") or DATA["updated"])
if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", CONTENT_UPDATED):
    die(f"content_updated is not a date: {CONTENT_UPDATED}")
FEATURED_BRANDS = ("Costa Del Mar", "Persol", "Maui Jim", "Prada", "Gucci", "Otra Eyewear")
SEASONAL_HEAD = re.compile(r"black\s*friday|cyber\s*monday", re.I)


def stored_price(offer):
    price = offer.get("price")
    return isinstance(price, (int, float)) and not isinstance(price, bool) and price > 0


def parse_checked(value):
    """UTC datetime for a price_checked stamp.

    A calendar date uses midnight UTC, which is how the 72-hour check treats a
    day with no clock time. A full timestamp uses that instant.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            day = datetime.date.fromisoformat(text)
        except ValueError:
            return None
        return datetime.datetime.combine(day, datetime.time.min, tzinfo=datetime.timezone.utc)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def checked_day(value):
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
        try:
            return datetime.date.fromisoformat(value.strip())
        except ValueError:
            return None
    dt = parse_checked(value)
    if dt is None:
        return None
    return dt.astimezone(EASTERN).date()


def checked_phrase(value):
    day = checked_day(value)
    if day is None:
        return ""
    return f"{day.strftime('%B')} {day.day}, {day.year}"


def date_of(value):
    day = checked_day(value)
    return day.isoformat() if day else None


def hub_lastmod(products=None):
    dates = [CONTENT_UPDATED]
    for product in products or []:
        for offer in product.get("offers") or []:
            found = date_of(offer.get("price_checked"))
            if found:
                dates.append(found)
    return max(dates)


def price_is_current(offer, now=None):
    """True when price_checked is at most 72 hours before now."""
    stamp = parse_checked(offer.get("price_checked"))
    if stamp is None:
        return False
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=datetime.timezone.utc)
    age = now - stamp
    return datetime.timedelta(0) <= age <= PRICE_MAX_AGE


def priced(offer):
    return stored_price(offer) and price_is_current(offer)


def reference_price(offer):
    """A higher stored price on the same offer. Never guessed."""
    for key in ("compare_at", "was", "msrp"):
        ref = offer.get(key)
        if isinstance(ref, (int, float)) and not isinstance(ref, bool) and ref > 0:
            return float(ref)
    return None


def prices_of(product):
    return [o for o in product["offers"] if priced(o)]


def lead(product):
    rows = prices_of(product)
    if not rows:
        return product["offers"][0]
    return min(rows, key=lambda o: float(o["price"]))


def in_stock_prices(product):
    return [
        offer for offer in prices_of(product)
        if "unavailable" not in (offer.get("availability_note") or "").lower()
    ]


def offer_rank(product):
    """In-stock prices first, then any stored price, then frames with no price."""
    live = in_stock_prices(product)
    if live:
        return (0, min(float(offer["price"]) for offer in live), product["name"].lower())
    rows = prices_of(product)
    if rows:
        return (1, min(float(offer["price"]) for offer in rows), product["name"].lower())
    return (2, 0, product["name"].lower())


def last_price_check():
    dates = []
    for product in PRODUCTS:
        for offer in product["offers"]:
            day = checked_day(offer.get("price_checked"))
            if day:
                dates.append(day)
    return max(dates) if dates else UPDATED


def pretty_date(day):
    return f"{day.strftime('%B')} {day.day}, {day.year}"


def merchant(product):
    mid = product["merchant"]
    if mid not in MERCHANTS:
        die(f"{product['id']}: unknown merchant {mid}")
    return MERCHANTS[mid]


def brand_slug(brand):
    return re.sub(r"[^a-z0-9]+", "-", brand.lower()).strip("-")


def display(product):
    return f"{product['brand']} {product['name']}"


def public_copy(product, text):
    """Hide dollar amounts on a product whose stored price is older than 72 hours."""
    if prices_of(product):
        return text or ""
    return re.sub(r"\$\d{1,4}(?:,\d{3})*\.\d{2}", "earlier-priced", text or "")


def href_out(product, offer, page_type, page_slug, placement):
    url, sid = links.outbound(
        offer["url"], merchant(product), page_type, page_slug, placement, product["id"]
    )
    return url, sid


def ext_a(product, offer, inner, page_type, page_slug, placement, cls=""):
    url, sid = href_out(product, offer, page_type, page_slug, placement)
    klass = f' class="{cls}"' if cls else ""
    rel = "sponsored nofollow noopener"
    return (
        f'<a{klass} rel="{rel}" target="_blank" data-sid="{e(sid)}" href="{e(url)}">{inner}</a>'
    )


def buy_label(product, offer):
    name = merchant(product)["name"]
    note = (offer.get("availability_note") or "").lower()
    if "unavailable" in note:
        return f"See {e(name)} (unavailable online)"
    if priced(offer):
        return f"Buy at {e(name)}"
    return f"Check today's price at {e(name)}"


def btn(product, offer, page_type, page_slug, placement):
    return ext_a(
        product, offer, buy_label(product, offer), page_type, page_slug, placement, cls="btn"
    )


CSS = """
*{box-sizing:border-box}
body{margin:0;font:16px/1.5 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;color:#1c1915;background:#f4f1ea}
a{color:#0f4c5c}
header{background:#14181f;color:#f4f1ea;padding:14px 16px}
header a{color:#f4f1ea;text-decoration:none}
.logo{font-weight:800;font-size:20px;letter-spacing:-.4px}
.logo span{color:#e8a317}
nav{display:flex;gap:14px;flex-wrap:wrap;margin-top:6px;font-family:system-ui,sans-serif;font-size:14px}
main{max-width:1080px;margin:0 auto;padding:16px}
h1{font-size:28px;line-height:1.15;margin:8px 0}
.sub{color:#5c564c;margin:0 0 14px}
.lead-offer{background:#fff;border:1px solid #e4dccb;border-radius:14px;padding:14px;margin:0 0 12px;position:sticky;top:0;z-index:5;box-shadow:0 8px 24px rgba(20,24,31,.08)}
.lead-offer .btn{margin-top:8px}
.price{font-size:28px;font-weight:800;font-family:system-ui,sans-serif}
.price-missing{font-size:14px;font-weight:600;color:#6d675c}
.meta{color:#6d675c;font-size:13px;font-family:system-ui,sans-serif}
.btn{display:inline-block;background:#14181f;color:#fff;text-decoration:none;font-family:system-ui,sans-serif;font-weight:700;border-radius:10px;padding:12px 16px}
.btn:hover{background:#0f4c5c}
.shot{margin:8px 0 16px;background:#fff;border:1px solid #e4dccb;border-radius:14px;padding:12px}
.shot img{display:block;width:min(420px,100%);height:auto;aspect-ratio:2/1;object-fit:contain;background:#fff;border-radius:10px;margin:0 auto}
.shot svg{display:block;width:min(420px,100%);height:auto;margin:0 auto}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px}
.card{background:#fff;border:1px solid #e4dccb;border-radius:14px;padding:12px;display:flex;flex-direction:column;font-family:system-ui,sans-serif;min-width:0}
.card .nm{font-weight:700;margin:6px 0 2px}
.card .btn{margin-top:auto;text-align:center}
.card img{display:block;width:100%;max-width:100%;height:auto;aspect-ratio:2/1;object-fit:contain;object-position:center;background:#fff;border-radius:10px;margin:0 0 8px}
.card svg{width:100%;height:auto;aspect-ratio:2/1;object-fit:contain}
td.thumb{width:1%;padding:6px 8px;vertical-align:middle}
.row-thumb{width:80px;height:auto;aspect-ratio:2/1;object-fit:contain;background:#fff;border-radius:6px;display:block}
.table-scroll{overflow-x:auto}
.scroll-hint{display:none;margin:0 0 8px;color:#6d675c;font-size:13px}
.specs td::before{content:none}
.box{background:#fff;border:1px solid #e4dccb;border-radius:14px;padding:14px 16px;margin:16px 0}
table{width:100%;border-collapse:collapse;background:#fff}
th,td{text-align:left;padding:8px;border-bottom:1px solid #eee;vertical-align:top;font-family:system-ui,sans-serif;font-size:14px}
.chips a{display:inline-block;margin:4px;padding:6px 10px;border-radius:999px;background:#fff;border:1px solid #e4dccb;text-decoration:none;font-family:system-ui,sans-serif;font-size:14px}
.crumbs{font-size:13px;color:#6d675c;font-family:system-ui,sans-serif}
.crumbs a{text-decoration:none}
.also{font-family:system-ui,sans-serif;font-size:14px;margin:8px 0}
footer{max-width:1080px;margin:0 auto;padding:8px 16px 28px;color:#5c564c;font-size:13px;font-family:system-ui,sans-serif}
.note{background:#fff8e8;border:1px solid #ead7a1;border-radius:12px;padding:10px 12px}
header nav a.nav-bf{color:#e8a317;font-weight:800}
.bf-banner{display:block;background:#14181f;color:#f4f1ea;border-radius:14px;padding:14px 16px;margin:0 0 16px;text-decoration:none;font-family:system-ui,sans-serif}
.bf-banner strong{color:#e8a317;font-size:18px}
.bf-banner span{display:block;margin-top:4px;color:#f4f1ea}
@media(max-width:640px){
  h1{font-size:22px}
  nav{flex-wrap:nowrap;overflow-x:auto}
  .btn{display:block;text-align:center}
  .card{padding:10px}
  .scroll-hint{display:block}
  .specs thead{display:none}
  .specs,.specs tbody,.specs tr,.specs td{display:block;width:100%}
  .specs tr{border-bottom:1px solid #eee;padding:10px 0}
  .specs td{border:0;padding:3px 0}
  .specs td::before{content:attr(data-label);display:block;margin-bottom:1px;color:#6d675c;font-size:11px;font-weight:700;letter-spacing:.04em;text-transform:uppercase}
}
"""


def write_png(path):
    width, height = 1200, 630
    amber = bytes((232, 163, 23))
    ink = bytes((20, 24, 31))

    def row(y):
        color = amber if 250 <= y < 270 else ink
        return b"\x00" + color * width

    raw = b"".join(row(y) for y in range(height))
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    open(path, "wb").write(png)


def shape_svg(shape):
    common = 'viewBox="0 0 320 140" role="img" aria-label="Frame shape"'
    if shape == "teardrop":
        body = '<path d="M70 70c0-36 28-52 48-52 8 22 18 52 18 52s10-30 18-52c20 0 48 16 48 52 0 28-28 48-66 48S70 98 70 70z" fill="none" stroke="#14181f" stroke-width="6"/>'
    elif shape == "round":
        body = '<circle cx="110" cy="70" r="42" fill="none" stroke="#14181f" stroke-width="6"/><circle cx="210" cy="70" r="42" fill="none" stroke="#14181f" stroke-width="6"/><path d="M152 70h16" stroke="#14181f" stroke-width="6"/>'
    elif shape == "hex":
        body = '<polygon points="78,70 100,38 150,38 172,70 150,102 100,102" fill="none" stroke="#14181f" stroke-width="6"/><polygon points="148,70 170,38 220,38 242,70 220,102 170,102" fill="none" stroke="#14181f" stroke-width="6"/>'
    elif shape == "shield":
        body = '<path d="M40 48h240c-8 48-40 72-120 72S48 96 40 48z" fill="none" stroke="#14181f" stroke-width="6"/>'
    elif shape == "browline":
        body = '<path d="M60 48h90v8H78l-8 36h70V48" fill="none" stroke="#14181f" stroke-width="6"/><path d="M170 48h90v8h-64l-8 36h70" fill="none" stroke="#14181f" stroke-width="6"/>'
    else:
        body = '<rect x="58" y="40" width="90" height="58" rx="8" fill="none" stroke="#14181f" stroke-width="6"/><rect x="172" y="40" width="90" height="58" rx="8" fill="none" stroke="#14181f" stroke-width="6"/><path d="M148 68h24" stroke="#14181f" stroke-width="6"/>'
    return f'<svg {common} xmlns="http://www.w3.org/2000/svg">{body}</svg>'


def jpeg_size(path):
    """Width and height from a JPEG SOF marker. The site build does not import Pillow."""
    with open(path, "rb") as handle:
        data = handle.read()
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        die(f"{path} is not a jpeg")
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            if marker == 0xD9:
                break
            i += 2
            continue
        if i + 4 > len(data):
            break
        if marker in (0xC0, 0xC1, 0xC2):
            height = int.from_bytes(data[i + 5:i + 7], "big")
            width = int.from_bytes(data[i + 7:i + 9], "big")
            if width > 0 and height > 0:
                return width, height
            break
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if length < 2:
            break
        i += 2 + length
    die(f"{path}: no jpeg size")


def local_photo(offer):
    """Hosted file saved from the merchant product page. A remote URL is never emitted."""
    image = (offer or {}).get("image") or ""
    if not isinstance(image, str) or not image.startswith("/media/products/") or not image.endswith(".jpg"):
        return None
    filename = os.path.basename(image)
    if filename != image.rsplit("/", 1)[-1] or ".." in filename:
        return None
    disk = os.path.join(ROOT, "media", "products", filename)
    if not os.path.isfile(disk):
        return None
    width, height = jpeg_size(disk)
    href = f"{PREFIX}/media/products/{filename}" if PREFIX else f"/media/products/{filename}"
    return href, width, height


def img_tag(product, offer, kind="card"):
    hosted = local_photo(offer)
    if not hosted:
        return ""
    src, width, height = hosted
    alt = display(product)
    if kind == "thumb":
        return (
            f'<img class="row-thumb" loading="lazy" decoding="async" src="{e(src)}" '
            f'alt="{e(alt)}" width="{width}" height="{height}">'
        )
    return (
        f'<img loading="lazy" decoding="async" src="{e(src)}" alt="{e(alt)}" '
        f'width="{width}" height="{height}">'
    )


def absolute_photo(offer):
    hosted = local_photo(offer)
    if not hosted:
        return None
    src = hosted[0]
    if src.startswith("http://") or src.startswith("https://"):
        return src
    return f"{BASE}{src}"


PAGES = []
PAGE_LASTMOD = {}
TITLES = set()


def abs_url(path):
    path = (path or "").strip().strip("/")
    if path in ("", "."):
        return f"{BASE}{PREFIX}/"
    return f"{BASE}{PREFIX}/{path}/"


def page(path, title, desc, body, jsonld=None, index=True, image=None, lastmod=None, canonical=None):
    if SEASONAL_HEAD.search(title):
        die(f"title mentions a finished season: {title}")
    h1_match = re.search(r"<h1>(.*?)</h1>", body or "", re.S)
    if h1_match and SEASONAL_HEAD.search(html.unescape(re.sub(r"<[^>]+>", "", h1_match.group(1)))):
        die(f"h1 mentions a finished season: {h1_match.group(1)}")
    if title in TITLES:
        die(f"duplicate title: {title}")
    if len(title) > 70:
        die(f"title too long ({len(title)}): {title}")
    TITLES.add(title)
    if len(desc) > 170:
        desc = desc[:167].rsplit(" ", 1)[0] + "."
    raw = (path or "").strip()
    if raw in ("", ".", "index.html"):
        rel = ""
        dest_kind = "home"
    elif raw.endswith(".html"):
        rel = raw
        dest_kind = "file"
    else:
        rel = raw.strip("/")
        dest_kind = "dir"
    canon = f"{BASE}{PREFIX}/{rel}" if dest_kind == "file" else abs_url(rel)
    canon_href = canonical or canon
    robots = "" if index else '<meta name="robots" content="noindex">'
    img = image or f"{BASE}{PREFIX}/media/og.png"
    blocks = ""
    for node in jsonld or []:
        blocks += '<script type="application/ld+json">' + json.dumps(node, ensure_ascii=False) + "</script>"
    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="fo-verify" content="fdea0e55-7973-4a60-a1cb-c6f89e0981bc" />
<title>{e(title)}</title>
<meta name="description" content="{e(desc)}">
<link rel="canonical" href="{e(canon_href)}">
{robots}
<meta property="og:type" content="website">
<meta property="og:site_name" content="{e(NAME)}">
<meta property="og:title" content="{e(title)}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:url" content="{e(canon)}">
<meta property="og:image" content="{e(img)}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{e(title)}">
<meta name="twitter:description" content="{e(desc)}">
<meta name="twitter:image" content="{e(img)}">
<link rel="icon" href="{PREFIX}/media/favicon.svg">
<style>{CSS}</style>
{blocks}
</head>
<body>
<header>
<a class="logo" href="{PREFIX}/">Sunglass<span>Deals</span>Daily</a>
<nav>
<a href="{PREFIX}/">Deals</a>
<a href="{PREFIX}/gifts/christmas-sunglasses/">Christmas gifts</a>
<a href="{PREFIX}/brands/">Brands</a>
<a href="{PREFIX}/polarized/">Polarized</a>
<a href="{PREFIX}/fishing/">Fishing</a>
<a href="{PREFIX}/best/polarized-sunglasses-under-200/">Under $200</a>
<a href="{PREFIX}/men/">Men</a>
<a href="{PREFIX}/women/">Women</a>
<a href="{PREFIX}/gifts/">Gifts</a>
</nav>
</header>
<main>
{body}
</main>
<footer>
<p>We may earn a commission if you buy through our links, at no extra cost to you. Otra Eyewear buttons are Awin links. Other buttons open the merchant's own product page. <a href="{PREFIX}/disclosure/">Affiliate disclosure</a>.</p>
<p><a href="{PREFIX}/about/">About</a> · <a href="{PREFIX}/privacy/">Privacy</a> · <a href="{PREFIX}/llms.txt">llms.txt</a> · <a href="{PREFIX}/sitemap.xml">Sitemap</a></p>
<p>© {UPDATED.year} {e(NAME)}. Written by {e(OWNER)}. Not affiliated with Ray-Ban, Oakley, Costa, Maui Jim, Persol, Prada, Gucci, Sunglass Hut, or Otra Eyewear.</p>
</footer>
</body>
</html>
"""
    if dest_kind == "home":
        dest = os.path.join(OUT, "index.html")
    elif dest_kind == "file":
        dest = os.path.join(OUT, rel)
    else:
        dest = os.path.join(OUT, rel, "index.html")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    open(dest, "w", encoding="utf-8").write(doc)
    if index:
        PAGES.append(canon)
        PAGE_LASTMOD[canon] = lastmod or CONTENT_UPDATED


def crumbs(items):
    bits = []
    ld = []
    for i, (href, label) in enumerate(items, start=1):
        if href:
            bits.append(f'<a href="{href}">{e(label)}</a>')
            ld.append({"@type": "ListItem", "position": i, "name": label, "item": href if href.startswith("http") else f"{BASE}{href}"})
        else:
            bits.append(f'<span aria-current="page">{e(label)}</span>')
            ld.append({"@type": "ListItem", "position": i, "name": label})
    html_bits = " <span aria-hidden='true'>/</span> ".join(bits)
    visible = f'<p class="crumbs">{html_bits}</p>'
    data = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": ld}
    return visible, data


def card(product, page_type, page_slug, offer=None):
    offer = offer or lead(product)
    if priced(offer):
        price = (
            f'<p class="price">{money(offer["price"])}</p>'
            f'<p class="meta">Checked {e(checked_phrase(offer.get("price_checked")))}</p>'
        )
    else:
        price = '<p class="price price-missing">Check today\'s price</p>'
    extra = ""
    if offer.get("availability_note"):
        extra = f'<p class="meta">{e(offer["availability_note"])}</p>'
    meta = e(offer["label"])
    photo = img_tag(product, offer)
    return (
        f'<article class="card">{photo}'
        f'<p class="meta">{e(product["brand"])}</p>'
        f'<p class="nm"><a href="{PREFIX}/sunglasses/{product["id"]}/">{e(display(product))}</a></p>'
        f'<p class="meta">{e(product["code"])}</p>{price}<p class="meta">{meta}</p>{extra}'
        f'{btn(product, offer, page_type, page_slug, "grid")}</article>'
    )


def also_line(product, page_type, page_slug):
    same = [p for p in PRODUCTS if p["brand"] == product["brand"] and p["id"] != product["id"]]
    same.sort(key=offer_rank)
    same = same[:5]
    if not same:
        return ""
    bits = []
    for other in same:
        price = ""
        rows = prices_of(other)
        if rows:
            price = " · " + money(min(float(o["price"]) for o in rows))
        bits.append(f'<a href="{PREFIX}/sunglasses/{other["id"]}/">{e(display(other))}</a>{price}')
    return '<p class="also">Also popular: ' + " · ".join(bits) + "</p>"


def similar(product):
    tags = set(product.get("tags") or [])
    rows = []
    for other in PRODUCTS:
        if other["id"] == product["id"]:
            continue
        if tags.intersection(other.get("tags") or []):
            rows.append(other)
    rows.sort(key=offer_rank)
    return rows[:4]


def faq_block(pairs):
    body = "".join(f"<h3>{e(q)}</h3><p>{e(a)}</p>" for q, a in pairs)
    data = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
            for q, a in pairs
        ],
    }
    return f'<section class="box"><h2>FAQ</h2>{body}</section>', data


def price_answer(product):
    rows = prices_of(product)
    if not rows:
        if any(stored_price(offer) for offer in product["offers"]):
            return (
                "The last price we stored was checked more than 72 hours ago, so this page does not show it. "
                "The button says check today's price."
            )
        when = UPDATED.isoformat()
        return (
            f"No price is stored. On {when} the merchant page did not show a number we could verify. "
            "The button opens that page so you can see today's price."
        )
    bits = []
    for offer in product["offers"]:
        if priced(offer):
            bits.append(
                f"{offer['label']} was {money(offer['price'])} at {merchant(product)['name']} "
                f"on {checked_phrase(offer.get('price_checked'))}"
            )
        elif stored_price(offer):
            bits.append(f"{offer['label']} has a stored price older than 72 hours, so it is not shown")
        else:
            bits.append(f"{offer['label']} has no stored price")
    return ". ".join(bits) + "."


def tracking_answer(product):
    row = merchant(product)
    if (row.get("network") or "").lower() == "awin" and row.get("tracked"):
        mid = row.get("awin_advertiser_id") or ""
        return (
            f"Yes. {row['name']} is an approved Awin program (advertiser {mid}, publisher {links.AWIN_PUBLISHER_ID}). "
            "The button is an Awin tracking link, and the product page address is carried inside that link."
        )
    return (
        "No. The button opens the merchant's own product page. "
        "The CJ application for this store is still pending, so the URL has no tracking parameters."
    )


def deal_faqs(product):
    return [
        (f"What size is the {display(product)} on this page?", public_copy(product, product["size_line"])),
        (f"Is this {product['name']} polarized?", public_copy(product, product["polarized_line"])),
        (f"What does {product['name']} cost?", price_answer(product)),
        ("Does the button use an affiliate tracking link?", tracking_answer(product)),
    ]


def offer_nodes(product):
    nodes = []
    for offer in product["offers"]:
        if not priced(offer):
            continue
        node = {
            "@type": "Offer",
            "url": offer["url"],
            "priceCurrency": offer.get("currency") or "USD",
            "price": f"{float(offer['price']):.2f}",
            "seller": {"@type": "Organization", "name": merchant(product)["name"]},
            "itemCondition": "https://schema.org/NewCondition",
        }
        note = (offer.get("availability_note") or "").lower()
        if "unavailable" in note:
            node["availability"] = "https://schema.org/OutOfStock"
        nodes.append(node)
    if not nodes:
        return None
    if len(nodes) == 1:
        return nodes[0]
    values = [float(o["price"]) for o in product["offers"] if priced(o)]
    return {
        "@type": "AggregateOffer",
        "lowPrice": f"{min(values):.2f}",
        "highPrice": f"{max(values):.2f}",
        "priceCurrency": "USD",
        "offerCount": len(nodes),
        "offers": nodes,
    }


def product_node(product, page_url):
    node = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": f"{display(product)} {product['code']}",
        "sku": product["code"],
        "brand": {"@type": "Brand", "name": product["brand"]},
        "description": public_copy(product, product["summary"]),
        "url": page_url,
    }
    image = absolute_photo(lead(product))
    if image:
        node["image"] = image
    offers = offer_nodes(product)
    if offers:
        node["offers"] = offers
    return node


def offer_table(product, page_type, page_slug):
    rows = []
    for offer in product["offers"]:
        pol = "Yes" if offer.get("polarized") is True else "No" if offer.get("polarized") is False else "Not stated"
        if priced(offer):
            price = f"<b>{money(offer['price'])}</b>"
        else:
            price = '<span class="price-missing">Check today\'s price</span>'
        if stored_price(offer) and not price_is_current(offer):
            note = "Last price check is more than 72 hours old."
            if offer.get("availability_note"):
                note = note + " " + offer["availability_note"]
        else:
            note = offer.get("availability_note") or offer.get("note") or ""
        link = ext_a(product, offer, e(merchant(product)["name"]), page_type, page_slug, "table")
        cells = (
            ("Store", link),
            ("Colorway", e(offer["label"])),
            ("Polarized", pol),
            ("Price", price),
            ("Checked", e(checked_phrase(offer.get("price_checked")))),
            ("Note", e(note)),
        )
        rows.append(
            "<tr>"
            + "".join(f'<td data-label="{label}">{inner}</td>' for label, inner in cells)
            + "</tr>"
        )
    return (
        '<table class="specs"><thead><tr><th>Store</th><th>Colorway</th><th>Polarized</th><th>Price</th><th>Checked</th><th>Note</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def render_deal(product):
    offer = lead(product)
    slug = product["id"]
    name = display(product)
    code = product["code"]
    if priced(offer):
        title = f"{name}: {money(offer['price'])}"
        if len(title) > 60:
            title = f"{product['name']} {code}: {money(offer['price'])}"
        h1 = f"{name}: {money(offer['price'])}"
        desc = (
            f"{name} {code}, {offer['label']}, is {money(offer['price'])} at {merchant(product)['name']} "
            f"as of {checked_phrase(offer.get('price_checked'))}. Other colorways can differ. No review score is shown."
        )
    else:
        title = f"{name} {code} price"
        if len(title) > 60:
            title = f"{product['name']} {code} price"
        h1 = f"{name} {code}"
        when = checked_phrase(offer.get("price_checked")) or pretty_date(UPDATED)
        if stored_price(offer):
            desc = (
                f"{name} {code}. {offer['label']}. The price read on {when} "
                f"is more than 72 hours old, so it is not shown. The button opens {merchant(product)['name']}."
            )
        else:
            desc = (
                f"{name} {code}. {offer['label']}. We did not verify a price on {when}, "
                f"so the button opens {merchant(product)['name']} for today's price."
            )
    crumb_html, crumb_ld = crumbs([
        (f"{PREFIX}/", "Home"),
        (f"{PREFIX}/brands/{brand_slug(product['brand'])}/", product["brand"]),
        (None, name),
    ])
    checked = checked_phrase(offer.get("price_checked")) or pretty_date(UPDATED)
    if priced(offer):
        price_html = f'<p class="lead-price"><span class="price">{money(offer["price"])}</span></p>'
        status = f"Checked {checked}. This number is only the colorway below."
        ref = reference_price(offer)
        if ref is not None and ref > float(offer["price"]):
            status += f" The same page showed {money(ref)} as the regular price."
    elif stored_price(offer):
        price_html = '<p class="lead-price"><span class="price price-missing">Check today\'s price</span></p>'
        status = f"The price read on {checked} is more than 72 hours old, so it is not shown. The button opens the merchant page."
    else:
        price_html = '<p class="lead-price"><span class="price price-missing">Check today\'s price</span></p>'
        status = "No verified price for this colorway. The button opens the merchant page."
    hosted = local_photo(offer)
    if hosted:
        src, width, height = hosted
        figure = (
            f'<figure class="shot"><img src="{e(src)}" alt="{e(name)}" width="{width}" height="{height}">'
            f'<figcaption class="meta">Photo from {e(merchant(product)["name"])} for {e(offer["label"])}.</figcaption></figure>'
        )
    else:
        figure = '<p class="meta">No photo from the merchant product page is stored for this colorway.</p>'
    faq_html, faq_ld = faq_block(deal_faqs(product))
    sims = similar(product)
    sim_html = ""
    if sims:
        sim_html = '<h2>Related frames</h2><div class="grid">' + "".join(card(p, "deal", slug) for p in sims) + "</div>"
    body = (
        crumb_html
        + f"<h1>{e(h1)}</h1>"
        + f'<p class="sub">{e(public_copy(product, product["summary"]))}</p>'
        + '<div class="lead-offer">'
        + f'<p class="meta">{e(status)}</p>'
        + f'<p class="lead-name"><b>{e(name)}</b> · {e(code)}</p>'
        + price_html
        + f'<p class="meta">{e(offer["label"])} · {e(merchant(product)["name"])}</p>'
        + btn(product, offer, "deal", slug, "cta")
        + "</div>"
        + also_line(product, "deal", slug)
        + figure
        + '<section class="box"><h2>Colorways</h2>'
        + offer_table(product, "deal", slug)
        + f'<p>{e(public_copy(product, product["lens_line"]))}</p></section>'
        + faq_html
        + sim_html
    )
    page(
        f"sunglasses/{slug}",
        title,
        desc,
        body,
        [crumb_ld, product_node(product, abs_url(f"sunglasses/{slug}")), faq_ld],
        image=absolute_photo(offer),
        lastmod=hub_lastmod([product]),
    )


def guide_products(guide):
    if guide.get("ids"):
        rows = []
        for pid in guide["ids"]:
            if pid not in BY_ID:
                die(f"{guide['slug']}: missing product {pid}")
            rows.append(BY_ID[pid])
        return rows
    if guide.get("filter"):
        return [p for p in PRODUCTS if guide["filter"] in (p.get("tags") or [])]
    if guide.get("audience") == "men":
        men = [p for p in PRODUCTS if p.get("audience") == "men"]
        rest = [p for p in PRODUCTS if p.get("audience") == "unisex"]
        return men + rest
    if guide.get("audience") == "women":
        women = [p for p in PRODUCTS if p.get("audience") == "women"]
        rest = [p for p in PRODUCTS if p.get("audience") == "unisex"]
        return women + rest
    return []


def listing_ld(rows, name, page_url):
    items = []
    for i, product in enumerate(rows, start=1):
        item = {"@type": "ListItem", "position": i, "name": f"{display(product)} {product['code']}", "url": abs_url(f"sunglasses/{product['id']}")}
        items.append(item)
    return {"@context": "https://schema.org", "@type": "ItemList", "name": name, "url": page_url, "itemListElement": items}


def render_listing(path, title, h1, desc, intro, rows, crumb, page_type):
    rows = sorted(rows, key=offer_rank)
    slug = path.strip("/").split("/")[-1]
    crumb_html, crumb_ld = crumbs(crumb)
    grid = "".join(card(p, page_type, slug) for p in rows) or "<p>No frames in this list.</p>"
    body = crumb_html + f"<h1>{e(h1)}</h1><p class='sub'>{e(intro)}</p><div class='grid'>{grid}</div>"
    if any(product["brand"] == "Otra Eyewear" for product in rows):
        body += (
            f"<p><a href='{PREFIX}/brands/otra-eyewear/'>Otra Eyewear brand page</a></p>"
        )
    faqs = [
        ("Where do the prices come from?", "A price is printed only when that colorway's public product page showed the number on the date in the table. Otherwise the button says check today's price."),
        ("Are these ranked by reviews?", "No. This site does not publish star ratings or review counts."),
    ]
    faq_html, faq_ld = faq_block(faqs)
    body += faq_html
    page(path, title, desc, body, [crumb_ld, listing_ld(rows, h1, abs_url(path)), faq_ld], lastmod=hub_lastmod(rows))


def render_under_200():
    path = "best/polarized-sunglasses-under-200"
    title = "Polarized sunglasses under $200"
    h1 = "Polarized sunglasses under $200"
    intro = next(g["intro"] for g in GUIDES if g["slug"] == "polarized-sunglasses-under-200")
    crumb_html, crumb_ld = crumbs([
        (f"{PREFIX}/", "Home"),
        (f"{PREFIX}/best/polarized-sunglasses-under-200/", None) if False else (f"{PREFIX}/", "Home"),
        (None, "Under $200"),
    ])
    # rebuild crumbs cleanly
    crumb_html, crumb_ld = crumbs([
        (f"{PREFIX}/", "Home"),
        (None, "Polarized under $200"),
    ])
    polarized_priced = []
    polarized_blank = []
    under_not_pol = []
    for product in PRODUCTS:
        for offer in product["offers"]:
            if offer.get("polarized") is True and priced(offer):
                polarized_priced.append((product, offer))
            elif offer.get("polarized") is True and not priced(offer):
                polarized_blank.append((product, offer))
            elif offer.get("polarized") is False and priced(offer) and float(offer["price"]) < 200:
                under_not_pol.append((product, offer))
    polarized_priced.sort(key=lambda row: float(row[1]["price"]))
    under_not_pol.sort(key=lambda row: float(row[1]["price"]))

    def line(product, offer):
        price = money(offer["price"]) if priced(offer) else "Check today's price"
        return (
            "<li><a href='{p}/sunglasses/{id}/'>{name}</a> — {label}: <b>{price}</b>. {btn}</li>".format(
                p=PREFIX,
                id=product["id"],
                name=e(display(product) + " " + product["code"]),
                label=e(offer["label"]),
                price=price,
                btn=btn(product, offer, "best", "polarized-sunglasses-under-200", "cta"),
            )
        )

    body = (
        crumb_html
        + f"<h1>{e(h1)}</h1>"
        + f"<p class='sub'>{e(intro)}</p>"
        + "<section class='box'><h2>Polarized colorways with a price we read</h2><ul>"
        + ("".join(line(p, o) for p, o in polarized_priced) or "<li>None. A polarized price older than 72 hours is not shown.</li>")
        + "</ul><p class='note'>"
        + (
            "These polarized prices were checked within 72 hours and are under $200."
            if any(float(offer["price"]) < 200 for _product, offer in polarized_priced)
            else (
                "These polarized prices were checked within 72 hours. None of them is under $200."
                if polarized_priced
                else "A polarized price is listed here only when it was checked within 72 hours. No such price is under $200 right now."
            )
        )
        + "</p></section>"
        + "<section class='box'><h2>Polarized, check today's price</h2><ul>"
        + "".join(line(p, o) for p, o in polarized_blank)
        + "</ul><p>" + (
            "A Costa price is included above only when that product page showed one within 72 hours."
            if any(priced(offer) for product in PRODUCTS if product["brand"] == "Costa Del Mar" for offer in product["offers"])
            else "Costa did not show a price on the pages we opened. A polarized price last checked more than 72 hours ago is not shown, so those frames are not called under $200 here."
        ) + "</p></section>"
        + "<section class='box'><h2>Under $200, and not labeled polarized</h2><ul>"
        + "".join(line(p, o) for p, o in under_not_pol)
        + "</ul><p>These colorways priced under $200 within the last 72 hours. The merchant page did not call the lens polarized. A polarized colorway of the same model can be a different price.</p></section>"
    )
    faqs = [
        ("Which polarized sunglasses were under $200?", (
            "The polarized colorways priced under $200 are in the first list. Each number was read on the merchant page within 72 hours."
            if any(float(offer["price"]) < 200 for _product, offer in polarized_priced)
            else "None with a price checked in the last 72 hours. Older stored prices are not shown on this page, so they are not called under $200."
        )),
        ("Why can one model have two prices?", "A model can have more than one colorway. Only a colorway whose price was read within 72 hours shows a number. A polarized lens and a non-polarized lens are different rows."),
        ("Why doesn't Costa show a price?" if not any(priced(offer) for product in PRODUCTS if product["brand"] == "Costa Del Mar" for offer in product["offers"]) else "Where is the Costa price?", (
            "The Costa product pages we opened did not include a price in the text. The button opens Costa so you can see today's price."
            if not any(priced(offer) for product in PRODUCTS if product["brand"] == "Costa Del Mar" for offer in product["offers"])
            else "A Costa price is shown only when that product page included one within the last 72 hours."
        )),
    ]
    faq_html, faq_ld = faq_block(faqs)
    body += faq_html
    desc = "Polarized sunglasses under $200. A price is shown only when it was read on the merchant page within the last 72 hours. No current polarized price under $200 is listed."
    page(path, title, desc, body, [crumb_ld, faq_ld], lastmod=hub_lastmod(PRODUCTS))


def render_vs(guide):
    a = BY_ID[guide["a"]]
    b = BY_ID[guide["b"]]
    path = guide["path"]
    crumb_html, crumb_ld = crumbs([
        (f"{PREFIX}/", "Home"),
        (None, guide["h1"]),
    ])
    def cell(product):
        offer = lead(product)
        price = money(offer["price"]) if priced(offer) else "Check today's price"
        return (
            f"<td><a href='{PREFIX}/sunglasses/{product['id']}/'>{e(display(product))} {e(product['code'])}</a>"
            f"<p>{e(offer['label'])}</p><p><b>{price}</b></p>{btn(product, offer, 'vs', guide['slug'], 'table')}</td>"
        )
    points = "".join(f"<li>{e(p)}</li>" for p in guide["points"])
    body = (
        crumb_html
        + f"<h1>{e(guide['h1'])}</h1>"
        + f"<p class='sub'>{e(guide['intro'])}</p>"
        + "<div class='lead-offer'><p class='meta'>Open either model. The price sits with the buy button.</p>"
        + f"<p>{btn(a, lead(a), 'vs', guide['slug'], 'cta')} {btn(b, lead(b), 'vs', guide['slug'], 'cta')}</p></div>"
        + f"<table><thead><tr><th>{e(display(a))}</th><th>{e(display(b))}</th></tr></thead><tbody><tr>{cell(a)}{cell(b)}</tr></tbody></table>"
        + f"<section class='box'><h2>What is different</h2><ul>{points}</ul></section>"
    )
    faqs = [
        (f"How is {a['name']} different from {b['name']}?", " ".join(guide["points"])),
        ("Which one is cheaper?", price_answer(a) + " " + price_answer(b)),
    ]
    faq_html, faq_ld = faq_block(faqs)
    body += faq_html
    desc = guide["intro"]
    if len(desc) < 70:
        desc = desc + " Prices are shown only when the merchant page showed them."
    page(path, guide["title"], desc, body, [
        crumb_ld,
        product_node(a, abs_url(f"sunglasses/{a['id']}")),
        product_node(b, abs_url(f"sunglasses/{b['id']}")),
        faq_ld,
    ], lastmod=hub_lastmod([a, b]))


def render_home():
    priced_products = [p for p in PRODUCTS if prices_of(p)]
    priced_products.sort(key=lambda p: float(lead(p)["price"]))
    blanks = [p for p in PRODUCTS if not prices_of(p)]
    brands = []
    seen = set()
    for p in PRODUCTS:
        if p["brand"] not in seen:
            seen.add(p["brand"])
            brands.append(p["brand"])
    chips = "".join(f'<a href="{PREFIX}/brands/{brand_slug(b)}/">{e(b)}</a>' for b in brands)
    guides = "".join(
        f'<a href="{PREFIX}/{g["path"]}/">{e(g["title"])}</a>' for g in GUIDES
    )
    first = priced_products[0]
    body = (
        f"<h1>Prices checked {pretty_date(last_price_check())}</h1>"
        "<p class='sub'>Each model has its own page. The price and the buy button sit above the photo. "
        "A price is printed only when that colorway's merchant page showed it. Otherwise the button says check today's price.</p>"
        '<div class="lead-offer">'
        f'<p class="meta">Lowest price we read</p>'
        f'<p class="lead-name"><b>{e(display(first))}</b> · {e(first["code"])}</p>'
        f'<p class="lead-price"><span class="price">{money(lead(first)["price"])}</span></p>'
        f'<p class="meta">{e(lead(first)["label"])}</p>'
        f'{btn(first, lead(first), "home", "index", "cta")}'
        f' <a class="btn" href="{PREFIX}/sunglasses/{first["id"]}/" style="background:#0f4c5c">See the {e(first["name"])} page</a>'
        "</div>"
        + also_line(first, "home", "index")
        + "<h2>Prices we could read</h2><div class='grid'>"
        + "".join(card(p, "home", "index") for p in priced_products)
        + "</div><h2>Check today's price</h2><p class='sub'>These model pages are up. The merchant page did not show a price we could store.</p><div class='grid'>"
        + "".join(card(p, "home", "index") for p in blanks)
        + f"</div><section class='box'><h2>Brands</h2><div class='chips'>{chips}</div></section>"
        + f"<section class='box'><h2>Guides</h2><div class='chips'>{guides}</div></section>"
    )
    desc = (
        f"Sunglass deals for Wayfarer, Aviator, Holbrook, Frogskins, Costa, Persol 714, and more. "
        f"Prices checked {UPDATED.isoformat()} only when the merchant page showed one."
    )
    website = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": NAME,
        "url": abs_url(""),
        "description": desc,
        "publisher": {"@type": "Organization", "name": NAME, "founder": {"@type": "Person", "name": OWNER}},
    }
    page("index.html", f"{NAME}: sunglass prices", desc, body, [website])
    # page() treats index.html as a path and would nest it. Handle homepage separately.
    # The call above uses path index.html which abs_url and dest logic mishandles.
    # Fix by rewriting homepage after. See main().


def write_homepage_fix():
    """page('index.html') would write site/index.html/index.html. Write the homepage in main instead."""
    return None


def render_static():
    about = f"""
<p class="crumbs"><a href="{PREFIX}/">Home</a> / About</p>
<h1>About {e(NAME)}</h1>
<p>{e(NAME)} is a static guide to famous sunglasses, written by {e(OWNER)}. It lists one page per model: Ray-Ban Wayfarer, Aviator, Clubmaster, Oakley Holbrook, Frogskins, Costa fishing frames, Maui Jim, Persol, Prada, Gucci styles sold at Sunglass Hut, and Otra Eyewear.</p>
<p>The price and the buy button sit above the photo, which is the layout that works on our fragrance sister site. A dollar amount is stored only after we read it on the merchant's public product page, and it is shown only when that check is within 72 hours. This site does not invent prices, star ratings, or reviews.</p>
<p>Otra Eyewear is an approved Awin program (advertiser 96299, publisher {links.AWIN_PUBLISHER_ID}). Those buttons are Awin tracking links. Commission Junction applications are still pending for Ray-Ban US (advertiser 3175074), Oakley US (1463156), Sunglass Hut US (4025749), and Costa Del Mar (5626771). Until one of those is approved, its button is a plain link to the merchant. The sid on a tracked link is pagetype-slug-placement.</p>
<p>The public site is https://sunglassdealsdaily.com. Canonical URLs, the sitemap, and internal links use that host with no path prefix. The github.io address redirects here. The custom domain is set in GitHub Pages; this repo does not include a CNAME file.</p>
"""
    privacy = f"""
<p class="crumbs"><a href="{PREFIX}/">Home</a> / Privacy</p>
<h1>Privacy</h1>
<p>{e(NAME)} is a static site. It has no accounts, no newsletter, and no form. The pages themselves do not set cookies and do not embed a third-party tracker.</p>
<p>GitHub Pages, which hosts the site, receives the usual request data (IP address, user agent, and the page you asked for) in its own logs. Read GitHub's privacy statement for how that host handles logs.</p>
<p>Outbound buttons go to Ray-Ban, Oakley, Costa Del Mar, Sunglass Hut, or Otra Eyewear. Otra Eyewear buttons pass through Awin, which can set that network's cookie. The other buttons do not add tracking parameters while those Commission Junction applications are pending. Those sites have their own privacy policies and may set their own cookies after you leave this site. We do not receive your payment details.</p>
<p>We do not sell personal information. There is no advertising cookie on these pages.</p>
<p>Questions: this site is published by {e(OWNER)}.</p>
"""
    disclosure = f"""
<p class="crumbs"><a href="{PREFIX}/">Home</a> / Disclosure</p>
<h1>Affiliate disclosure</h1>
<p>{e(NAME)} earns a commission if you buy Otra Eyewear through our links. You do not pay extra for that. As of {UPDATED.isoformat()}, that commission is through Awin. Otra Eyewear buttons are Awin tracking links for advertiser 96299 and publisher {links.AWIN_PUBLISHER_ID}.</p>
<p>The Commission Junction applications below are still pending. Those buttons stay the store's own product page, with no tracking parameters. This site does not earn a commission through any other network.</p>
<ul>
<li>Otra Eyewear, Awin advertiser 96299, publisher {links.AWIN_PUBLISHER_ID}, approved.</li>
<li>Ray-Ban US, CJ advertiser 3175074, application pending.</li>
<li>Oakley US, CJ advertiser 1463156, application pending.</li>
<li>Sunglass Hut US, CJ advertiser 4025749, application pending.</li>
<li>Costa Del Mar, CJ advertiser 5626771, application pending.</li>
</ul>
<p>Every product URL lives in one file, <code>data/links.json</code>, on that product's key. Otra uses <code>network</code> <code>awin</code> and <code>tracked</code> true. <code>tracked</code> is the per-merchant switch. When it is true, the build writes an Awin deeplink and does not request it. The clickref is the same sid as the other pages: <code>{{pagetype}}-{{slug}}-{{placement}}</code>. For a CJ merchant, set <code>cj.click_base</code> after that program is approved. Placements used on the pages are cta, table, grid, and also. The sid is at most 64 characters and uses only letters, numbers, hyphens, and underscores.</p>
<p>A price is shown only when <code>price_checked</code> is within 72 hours. A CJ product feed can fill <code>offers[].price</code> later. Match <code>advertiser_id</code> plus <code>sku</code>. The build will not invent a price if the feed row has none. <code>scripts/apply_feed.py</code> does that merge from a local file and does not call the network.</p>
<p>This site does not link to Amazon, eBay, Walmart, Nordstrom Rack, or Sephora. It does not publish star ratings or customer reviews. Prices change. The date on a price is the day we read it on the merchant page.</p>
<p>{e(NAME)} is not Ray-Ban, Oakley, Costa, Maui Jim, Persol, Prada, Gucci, Sunglass Hut, or Otra Eyewear.</p>
"""
    page("about", f"About {NAME}", f"{NAME} is {OWNER}'s static sunglass deal guide. Otra Eyewear links earn a commission through Awin. Other CJ applications are still pending.", about, index=True)
    page("privacy", f"Privacy · {NAME}", f"Privacy policy for {NAME}. Static pages, no accounts. Otra Eyewear buttons go through Awin.", privacy, index=True)
    page("disclosure", f"Affiliate disclosure · {NAME}", "This site earns a commission through Awin on Otra Eyewear. CJ applications for Ray-Ban, Oakley, Sunglass Hut, and Costa are still pending.", disclosure, index=True)
    missing = f"""
<p class="crumbs"><a href="{PREFIX}/">Home</a></p>
<h1>Page not found</h1>
<p>That URL is not on {e(NAME)}. Try a model page or the <a href="{PREFIX}/">deal list</a>.</p>
"""
    page("404.html", "Page not found", "That page is not on SunglassDealsDaily.", missing, index=False)


def render_brands():
    brands = []
    seen = set()
    for p in PRODUCTS:
        if p["brand"] not in seen:
            seen.add(p["brand"])
            brands.append(p["brand"])

    def brand_rank(brand):
        rows = [p for p in PRODUCTS if p["brand"] == brand]
        if any(in_stock_prices(p) for p in rows):
            return (0, brand.lower())
        if any(prices_of(p) for p in rows):
            return (1, brand.lower())
        return (2, brand.lower())

    brands.sort(key=brand_rank)
    cards = []
    for brand in brands:
        rows = [p for p in PRODUCTS if p["brand"] == brand]
        priced_rows = [p for p in rows if prices_of(p)]
        if priced_rows:
            low = min(float(lead(p)["price"]) for p in priced_rows)
            extra = f'<span class="price" style="font-size:18px">From {money(low)}</span>'
        else:
            extra = '<span class="price-missing">Check today\'s price</span>'
        cards.append(
            f'<a class="card" href="{PREFIX}/brands/{brand_slug(brand)}/"><span class="nm">{e(brand)}</span>'
            f'<span class="meta">{len(rows)} models</span>{extra}</a>'
        )
    body = (
        f'<p class="crumbs"><a href="{PREFIX}/">Home</a> / Brands</p>'
        "<h1>Sunglass brands</h1>"
        "<p class='sub'>Otra Eyewear buttons are Awin links. Ray-Ban and Oakley link to their own US stores. Costa links to Costa. Maui Jim, Persol, Prada, and Gucci link to the Sunglass Hut product page.</p>"
        f"<div class='grid'>{''.join(cards)}</div>"
    )
    desc = "Brand pages for Otra Eyewear, Ray-Ban, Oakley, Costa Del Mar, Maui Jim, Persol, Prada, and Gucci sunglasses."
    crumb = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "Home", "item": abs_url("")},
        {"@type": "ListItem", "position": 2, "name": "Brands"},
    ]}
    page("brands", "Sunglass brands", desc, body, [crumb], lastmod=hub_lastmod(PRODUCTS))
    for brand in brands:
        rows = [p for p in PRODUCTS if p["brand"] == brand]
        rows.sort(key=offer_rank)
        if brand == "Otra Eyewear":
            brand_desc = (
                f"Otra Eyewear sunglasses on {NAME}. Prices were read on otraeyewear.com and show only within 72 hours. Buy buttons are Awin links."
            )
            brand_intro = (
                f"{len(rows)} Otra Eyewear sunglasses from otraeyewear.com. "
                "Buy buttons are Awin links (advertiser 96299). A price is shown only when that product page was checked within 72 hours."
            )
        else:
            brand_desc = f"{brand} models on {NAME}. A price is shown only for a colorway whose product page showed one within the last 72 hours."
            brand_intro = f"{len(rows)} {brand} models. The buy button uses the store named on each page."
        render_listing(
            f"brands/{brand_slug(brand)}",
            f"{brand} sunglasses",
            f"{brand} sunglasses",
            brand_desc,
            brand_intro,
            rows,
            [(f"{PREFIX}/", "Home"), (f"{PREFIX}/brands/", "Brands"), (None, brand)],
            "brand",
        )


def write_robots_and_sitemap():
    robots = (
        "User-agent: *\nAllow: /\n"
        "Disallow: /go/\nDisallow: /out/\nDisallow: /redirect/\nDisallow: /r/\n\n"
        f"Sitemap: {BASE}{PREFIX}/sitemap.xml\n"
    )
    open(os.path.join(OUT, "robots.txt"), "w", encoding="utf-8").write(robots)
    urls = "".join(
        f"<url><loc>{e(u)}</loc><lastmod>{e(PAGE_LASTMOD.get(u) or CONTENT_UPDATED)}</lastmod></url>" for u in PAGES
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + urls + "</urlset>\n"
    )
    open(os.path.join(OUT, "sitemap.xml"), "w", encoding="utf-8").write(xml)
    lines = [
        f"# {NAME}",
        f"> Famous sunglasses with a price only when the merchant page showed one. Updated {UPDATED.isoformat()}.",
        "",
        "## Models",
    ]
    for p in PRODUCTS:
        offer = lead(p)
        if priced(offer):
            price = money(offer["price"])
        elif stored_price(offer):
            price = "check today's price"
        else:
            price = "price not stored"
        lines.append(
            f"- {display(p)} {p['code']}: {price} at {merchant(p)['name']}: {offer['url']}"
        )
    lines += ["", "## Pages", f"- Home: {abs_url('')}"]
    for u in PAGES:
        lines.append(f"- {u}")
    open(os.path.join(OUT, "llms.txt"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    open(os.path.join(OUT, ".nojekyll"), "w", encoding="utf-8").write("")
    json.dump(DATA, open(os.path.join(OUT, "links.json"), "w", encoding="utf-8"), indent=2)
    os.makedirs(os.path.join(OUT, "media"), exist_ok=True)
    write_png(os.path.join(OUT, "media", "og.png"))
    src_dir = os.path.join(ROOT, "media", "products")
    dest_dir = os.path.join(OUT, "media", "products")
    if os.path.isdir(src_dir):
        import shutil
        os.makedirs(dest_dir, exist_ok=True)
        for name in os.listdir(src_dir):
            if name.endswith(".jpg"):
                shutil.copyfile(os.path.join(src_dir, name), os.path.join(dest_dir, name))
    fav = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="6" fill="#14181f"/><rect x="4" y="14" width="10" height="8" rx="2" fill="none" stroke="#e8a317" stroke-width="2"/><rect x="18" y="14" width="10" height="8" rx="2" fill="none" stroke="#e8a317" stroke-width="2"/></svg>'
    open(os.path.join(OUT, "media", "favicon.svg"), "w", encoding="utf-8").write(fav)


def assert_catalog():
    ids = [p["id"] for p in PRODUCTS]
    if len(ids) != len(set(ids)):
        die("duplicate product id")
    if not (30 <= len(PRODUCTS) <= 50):
        die(f"expected 30-50 products, found {len(PRODUCTS)}")
    for p in PRODUCTS:
        if not p["offers"]:
            die(f"{p['id']}: no offers")
        for offer in p["offers"]:
            if links.is_tracking_url(offer["url"]) or links.is_blocked_url(offer["url"]):
                die(f"{p['id']}: bad url {offer['url']}")
            if stored_price(offer):
                if not offer.get("price_checked"):
                    die(f"{p['id']}: priced offer missing price_checked")
                if offer.get("currency") != "USD":
                    die(f"{p['id']}: currency must be USD")
                if not price_is_current(offer) and priced(offer):
                    die(f"{p['id']}: stale price was treated as current")
            elif offer.get("price") not in (None,):
                die(f"{p['id']}: price must be a number or null")
        row = merchant(p)
        if (row.get("network") or "").lower() == "awin" and row.get("tracked"):
            href, sid = links.outbound(
                p["offers"][0]["url"], row, "deal", p["id"], "cta", p["id"]
            )
            if links.safe_request_url(href) is not None:
                die(f"{p['id']}: awin url was treated as requestable")
            mid = str(row.get("awin_advertiser_id") or "")
            if "awin1.com" not in href or f"awinmid={mid}" not in href or "awinaffid=3177541" not in href:
                die(f"{p['id']}: awin deeplink was not built")
            if sid not in href:
                die(f"{p['id']}: clickref missing")
        click = (row.get("cj") or {}).get("click_base")
        if click:
            links.wrap_cj(click, p["offers"][0]["url"], "deal-test-cta")


def savings_amount(offer):
    if not priced(offer):
        return None
    ref = reference_price(offer)
    if ref is None or ref <= float(offer["price"]):
        return None
    return ref - float(offer["price"])


def render_black_friday():
    """Keep the November URL. Title and H1 do not name that weekend. Canonical points at the Christmas gift hub."""
    path = "black-friday-sunglass-deals"
    slug = "sunglass-deals"
    rows = list(PRODUCTS)

    def rank(product):
        featured = FEATURED_BRANDS.index(product["brand"]) if product["brand"] in FEATURED_BRANDS else len(FEATURED_BRANDS)
        return (featured, offer_rank(product))

    rows.sort(key=rank)
    crumb_html, crumb_ld = crumbs([
        (f"{PREFIX}/", "Home"),
        (None, "November 2026 archive"),
    ])
    christmas = f"{PREFIX}/gifts/christmas-sunglasses/"
    intro = (
        "Black Friday 2026 sunglass deals (archive). This address stays up so older links still open. "
        "Black Friday 2026 was November 27. Cyber Monday was November 30. This page is not a current sale."
    )
    faqs = [
        (
            "Why is this address still here?",
            "It is the November 2026 roundup. The URL stays so older links still open. December lists are on the Christmas sunglasses gifts page.",
        ),
        (
            "Are the numbers on this page a sale?",
            "A number is shown only when that colorway's merchant page was checked within the last 72 hours. A higher regular price is mentioned only when that same page showed one. This page does not predict a discount.",
        ),
        (
            "Do these buttons use affiliate tracking?",
            "Otra Eyewear buttons are Awin tracking links. Ray-Ban, Oakley, Sunglass Hut, and Costa buttons open the merchant's own product page while those CJ applications are pending.",
        ),
    ]
    faq_html, faq_ld = faq_block(faqs)
    when = checked_phrase(DATA.get("price_checked")) or pretty_date(last_price_check())
    body = (
        crumb_html
        + "<h1>November 2026 sunglass deals (archive)</h1>"
        + f"<p class='sub'>{e(intro)}</p>"
        + f"<p>December lists are on <a href='{christmas}'>Christmas sunglasses gifts</a>.</p>"
        + f"<p class='meta'>Prices checked {e(when)}.</p>"
        + "<div class='grid'>"
        + "".join(card(product, "black-friday", slug) for product in rows)
        + "</div>"
        + faq_html
    )
    title = "November 2026 sunglass deals (archive)"
    desc = (
        "Archive of the November 2026 sunglass roundup. December prices are on the Christmas sunglasses gifts page. "
        "A price is shown only when the merchant page was checked within 72 hours."
    )
    items = []
    for i, product in enumerate(rows, start=1):
        offer = lead(product)
        if priced(offer):
            label = f"{display(product)} {offer['label']} {money(offer['price'])}"
        else:
            label = f"{display(product)} {offer['label']}"
        items.append({
            "@type": "ListItem",
            "position": i,
            "name": label,
            "url": abs_url(f"sunglasses/{product['id']}"),
        })
    item_list = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": "November 2026 sunglass roundup",
        "url": abs_url(path),
        "itemListElement": items,
    }
    page(
        path,
        title,
        desc,
        body,
        [crumb_ld, item_list, faq_ld],
        lastmod=hub_lastmod(rows),
        canonical=abs_url("gifts/christmas-sunglasses"),
    )
    print(f"archive black-friday-sunglass-deals items={len(rows)}")


def _check_price_age_rule():
    now = datetime.datetime(2026, 11, 30, 19, 1, tzinfo=datetime.timezone.utc)
    if not price_is_current({"price_checked": "2026-11-30"}, now):
        die("a price checked today should show")
    if not price_is_current({"price_checked": "2026-11-28"}, now):
        die("a price checked 67 hours ago should show")
    if price_is_current({"price_checked": "2026-11-27"}, now):
        die("a price checked 91 hours ago should be hidden")
    if price_is_current({"price_checked": "2026-11-15"}, now):
        die("November 15 prices should be hidden")
    if not price_is_current({"price_checked": "2026-11-30T18:00:00Z"}, now):
        die("a timestamp from an hour ago should show")
    if not price_is_current({"price_checked": "2026-11-27T19:01:00Z"}, now):
        die("a timestamp 72 hours old should show")
    if price_is_current({"price_checked": "2026-11-27T18:00:00Z"}, now):
        die("a timestamp 73 hours old should be hidden")


def main():
    _check_price_age_rule()
    hidden = sum(
        1 for product in PRODUCTS for offer in product["offers"]
        if stored_price(offer) and not price_is_current(offer)
    )
    fresh_n = sum(1 for product in PRODUCTS for offer in product["offers"] if priced(offer))
    print(f"stale prices hidden: {hidden}; fresh prices shown: {fresh_n}")
    if os.path.isdir(OUT):
        import shutil
        shutil.rmtree(OUT)
    os.makedirs(OUT, exist_ok=True)
    assert_catalog()
    # Homepage is written with path "" by a dedicated call after helpers exist.
    def hero_offer(product):
        rows = [o for o in prices_of(product) if "unavailable" not in (o.get("availability_note") or "").lower()]
        if not rows:
            return None
        return min(rows, key=lambda o: float(o["price"]))
    featured = []
    for product in PRODUCTS:
        if product["brand"] not in FEATURED_BRANDS:
            continue
        offer = hero_offer(product)
        if offer:
            featured.append((FEATURED_BRANDS.index(product["brand"]), float(offer["price"]), product, offer))
    featured.sort(key=lambda row: (row[0], row[1], row[2]["name"].lower()))
    priced_products = sorted((p for p in PRODUCTS if prices_of(p)), key=offer_rank)
    other_priced = [p for p in priced_products if p["brand"] not in FEATURED_BRANDS]
    blanks = [p for p in PRODUCTS if not prices_of(p)]
    blanks.sort(key=lambda product: (
        FEATURED_BRANDS.index(product["brand"]) if product["brand"] in FEATURED_BRANDS else len(FEATURED_BRANDS),
        product["brand"].lower(),
        product["name"].lower(),
    ))
    brands = []
    seen = set()
    for p in PRODUCTS:
        if p["brand"] not in seen:
            seen.add(p["brand"])
            brands.append(p["brand"])

    def brand_rank(brand):
        rows = [p for p in PRODUCTS if p["brand"] == brand]
        if any(in_stock_prices(p) for p in rows):
            return (0, brand.lower())
        if any(prices_of(p) for p in rows):
            return (1, brand.lower())
        return (2, brand.lower())

    brands.sort(key=brand_rank)
    chips = "".join(f'<a href="{PREFIX}/brands/{brand_slug(b)}/">{e(b)}</a>' for b in brands)
    guides = "".join(f'<a href="{PREFIX}/{g["path"]}/">{e(g["title"])}</a>' for g in GUIDES)
    checked_line = checked_phrase(DATA.get("price_checked")) or pretty_date(last_price_check())
    lead_html = ""
    if featured:
        lead_row = min(featured, key=lambda row: (row[1], row[2]["name"].lower()))
        _, _, first, first_offer = lead_row
        lead_html = (
            '<div class="lead-offer">'
            '<p class="meta">Lowest current price we read on a featured frame</p>'
            f'<p class="lead-name"><b>{e(display(first))}</b> · {e(first["code"])}</p>'
            f'<p class="lead-price"><span class="price">{money(first_offer["price"])}</span></p>'
            f'<p class="meta">Checked {e(checked_phrase(first_offer.get("price_checked")))}</p>'
            f'<p class="meta">{e(first_offer["label"])} · {e(merchant(first)["name"])}</p>'
            f'{btn(first, first_offer, "home", "index", "cta")}'
            "</div>"
            + also_line(first, "home", "index")
        )
    featured_products = [row[2] for row in featured]
    home = (
        "<h1>Sunglass gifts for December</h1>"
        "<p class='sub'>December prices for frames already on this site. The price and the buy button sit above the photo. "
        "A price is printed only when that colorway's merchant page showed it within the last 72 hours. Otherwise the button says check today's price.</p>"
        f"<p class='meta'>Prices checked {e(checked_line)}.</p>"
        + "<section class='box' id='christmas-gifts'><h2 style='margin-top:0'>Christmas sunglasses gifts</h2>"
        + "<p>A December list of frames already on this site. Open the gift page, then the model page.</p>"
        + f"<p><a href='{PREFIX}/gifts/christmas-sunglasses/'>Christmas sunglasses gifts</a></p></section>"
        + lead_html
        + (
            "<h2>Featured picks</h2>"
            "<p class='sub'>Costa, Persol, Maui Jim, Prada, Gucci, and Otra Eyewear, when that product page showed a price. "
            f"<a href='{PREFIX}/brands/otra-eyewear/'>Otra Eyewear</a> buttons are Awin links.</p>"
            "<div class='grid'>"
            + "".join(card(p, "home", "featured") for p in featured_products)
            + "</div>"
            if featured_products
            else ""
        )
        + (
            "<h2>Other prices we could read</h2><div class='grid'>"
            + "".join(card(p, "home", "index") for p in other_priced)
            + "</div>"
            if other_priced
            else ""
        )
        + "<h2>Check today's price</h2><p class='sub'>These pages are up. Either the merchant page did not show a price, or the last check is more than 72 hours old.</p><div class='grid'>"
        + "".join(card(p, "home", "index") for p in blanks)
        + f"</div><section class='box'><h2>Brands</h2><div class='chips'>{chips}</div></section>"
        + f"<section class='box'><h2>Guides</h2><div class='chips'>{guides}</div></section>"
    )
    desc = (
        "Sunglass gifts and deals for December 2026. A price is shown only when the merchant page was checked within the last 72 hours. "
        "Otra Eyewear buttons are Awin links."
    )
    website = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": NAME,
        "url": abs_url(""),
        "description": desc,
        "publisher": {"@type": "Organization", "name": NAME, "founder": {"@type": "Person", "name": OWNER}},
    }
    # Write homepage at site/index.html by passing a sentinel path.
    page(".", "Sunglass gifts and deals, December 2026", desc, home, [website], lastmod=hub_lastmod(PRODUCTS))
    for product in PRODUCTS:
        render_deal(product)
    render_brands()
    for guide in GUIDES:
        if guide["slug"] == "polarized-sunglasses-under-200":
            render_under_200()
            continue
        if guide["type"] == "vs":
            render_vs(guide)
            continue
        rows = guide_products(guide)
        kind = "gifts" if guide["type"] == "gift" else guide["type"]
        parent = None
        if guide["type"] == "gift":
            parent = (f"{PREFIX}/gifts/", "Gifts")
        render_listing(
            guide["path"],
            guide["title"],
            guide["h1"],
            guide["intro"],
            guide["intro"],
            rows,
            [(f"{PREFIX}/", "Home")] + ([parent] if parent else []) + [(None, guide["h1"])],
            kind,
        )
    gift_rows = [g for g in GUIDES if g["type"] == "gift"]
    gift_links = "".join(
        f'<p><a href="{PREFIX}/{g["path"]}/">{e(g["title"])}</a></p>' for g in gift_rows
    )
    gift_picks = [
        product for product in PRODUCTS
        if "gift" in (product.get("tags") or []) and in_stock_prices(product)
    ]
    gift_picks.sort(key=offer_rank)
    gift_grid = "".join(card(product, "gifts", "index") for product in gift_picks)
    page(
        "gifts",
        "Sunglasses gifts",
        "Father's Day and Christmas sunglass gift pages, including Otra Eyewear. A price shows only when it was checked within 72 hours.",
        f'<p class="crumbs"><a href="{PREFIX}/">Home</a> / Gifts</p><h1>Sunglasses gifts</h1>'
        f"<p class='sub'>These picks have a price read within the last 72 hours. "
        f"Prices checked {pretty_date(last_price_check())}. "
        f"<a href='{PREFIX}/brands/otra-eyewear/'>Otra Eyewear brand page</a>.</p>"
        f"<div class='grid'>{gift_grid}</div>"
        f"<section class='box'><h2>Gift guides</h2>{gift_links}</section>",
        [{"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": abs_url("")},
            {"@type": "ListItem", "position": 2, "name": "Gifts"},
        ]}],
        lastmod=hub_lastmod(PRODUCTS),
    )
    render_black_friday()
    render_static()
    write_robots_and_sitemap()
    audit_photos()
    # The "." path becomes site/index.html via the logic below? Check page().
    print(f"{len(PRODUCTS)} models, {len(PAGES)} indexable URLs -> {OUT}")


def audit_photos():
    """Cards lead with the photo. The November archive keeps its URL and points at the Christmas hub."""
    img_re = re.compile(r"<img\b[^>]*>", re.I)
    title_re = re.compile(r"<title>(.*?)</title>", re.S)
    h1_re = re.compile(r"<h1>(.*?)</h1>", re.S)
    bf_path = os.path.join(OUT, "black-friday-sunglass-deals", "index.html")
    bf = open(bf_path, encoding="utf-8").read()
    for label, match in (("title", title_re.search(bf)), ("h1", h1_re.search(bf))):
        visible = html.unescape(re.sub(r"<[^>]+>", "", match.group(1) if match else ""))
        if SEASONAL_HEAD.search(visible):
            die(f"archive {label} names a finished season: {visible}")
    if "Black Friday 2026 sunglass deals (archive)" not in bf:
        die("archive page is missing its dated label")
    if f'rel="canonical" href="{abs_url("gifts/christmas-sunglasses")}"' not in bf:
        die("archive canonical is not the Christmas gift hub")
    cards = re.findall(r'<article class="card">(.*?)</article>', bf, re.S)
    if len(cards) != len(PRODUCTS):
        die(f"archive cards {len(cards)} != products {len(PRODUCTS)}")
    pictured = 0
    for chunk in cards:
        imgs = img_re.findall(chunk)
        brand_at = chunk.find('class="meta"')
        if imgs:
            pictured += 1
            tag = imgs[0]
            if brand_at >= 0 and chunk.find(tag) > brand_at:
                die("archive card image is not at the top")
            for needle in ('loading="lazy"', " width=", " height=", " alt="):
                if needle not in tag:
                    die(f"archive card image missing {needle}: {tag}")
    for src in re.findall(r'<img\b[^>]*\bsrc="([^"]+)"', bf):
        if links.is_tracking_url(src) or links.is_blocked_url(src):
            die(f"archive image is a bad URL: {src}")
        rel = src[len(PREFIX):] if PREFIX and src.startswith(PREFIX + "/") else src
        rel = rel.lstrip("/")
        if not rel.startswith("media/products/") or not os.path.isfile(os.path.join(OUT, rel)):
            die(f"archive image is not a hosted file: {src}")
    home = open(os.path.join(OUT, "index.html"), encoding="utf-8").read()
    home_title = html.unescape(title_re.search(home).group(1))
    home_h1 = html.unescape(re.sub(r"<[^>]+>", "", h1_re.search(home).group(1)))
    if SEASONAL_HEAD.search(home_title) or SEASONAL_HEAD.search(home_h1):
        die(f"home heading names a finished season: {home_title} / {home_h1}")
    if "Sunglass gifts and deals, December 2026" not in home_title:
        die(f"home title is {home_title}")
    if f'href="{PREFIX}/gifts/christmas-sunglasses/"' not in home:
        die("home does not link the Christmas gift hub")
    for chunk in re.findall(r'<article class="card">(.*?)</article>', home, re.S):
        imgs = img_re.findall(chunk)
        if not imgs:
            continue
        if chunk.find(imgs[0]) > chunk.find('class="meta"'):
            die("home card image is not at the top")
    print(f"photos ok: archive cards {len(cards)}, with a photo {pictured}")



if __name__ == "__main__":
    main()
