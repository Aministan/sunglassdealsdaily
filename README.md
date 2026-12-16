# SunglassDealsDaily

Static sunglass deal pages for famous models (Ray-Ban Wayfarer, Aviator, Oakley Holbrook, Costa fishing frames, Persol 714, and others). One product page per model: the price and the buy button sit above the photo. Built by Amin Peracha.

A price is stored only when that colorway's public merchant page showed the number. A stored price checked more than 72 hours ago is not displayed. Otherwise the button says **Check today's price**. There are no star ratings and no invented reviews.

## Where links live

Every outbound URL is in `data/links.json`, on the product. Otra Eyewear Awin tracking is currently disabled (`tracked` false), so its buttons are plain product URLs. The other merchants still have CJ applications pending:

| Store | Network | Advertiser |
| --- | --- | --- |
| Otra Eyewear | Awin, tracking disabled | 96299 (publisher 3177541) |
| Ray-Ban US | CJ, pending | 3175074 |
| Oakley US | CJ, pending | 1463156 |
| Sunglass Hut US | CJ, pending | 4025749 |
| Costa Del Mar | CJ, pending | 5626771 |

`tracked` is the per-merchant Awin switch. When it is true, the build writes `https://www.awin1.com/cread.php?awinmid=<advertiser>&awinaffid=3177541&clickref=<sid>&ued=<encoded product URL>` and does not request that URL. `tracked` false keeps the plain product URL. `cj.click_base` stays null until that CJ program is approved. The sid is:

`{pagetype}-{slug}-{placement}`

Placements are `cta`, `table`, `grid`, and `also`. The sid uses only `a-z`, `0-9`, `_`, and `-`, and it is at most 64 characters. Scripts never request a tracking URL.

## Prices from a CJ feed later

`scripts/apply_feed.py` reads a local JSON file. It does not call the network. A row matches `merchants[].cj.advertiser_id` plus `offers[].sku`. A row with no price leaves the stored price alone.

```json
[{"advertiser_id": "1463156", "sku": "OO9102", "price": 174.00, "currency": "USD"}]
```

```bash
python3 scripts/apply_feed.py data/cj-feed.json
```

## Build

The default build is the custom domain, with no path prefix:

```bash
python3 scripts/build.py
python3 scripts/validate.py
```

`SITE_URL` defaults to `https://sunglassdealsdaily.com` and `PATH_PREFIX` defaults to empty. Canonicals, the sitemap, robots, Open Graph URLs, and internal links use that host.

Local preview:

```bash
python3 scripts/build.py
python3 -m http.server -d site 8765
```

Then open `http://127.0.0.1:8765/`.

## Deploy

`.github/workflows/pages.yml` builds `site/` with `SITE_URL=https://sunglassdealsdaily.com` and an empty `PATH_PREFIX`, then deploys with GitHub Actions. The custom domain is set in the repository's Pages settings. The workflow does not write a CNAME file.

## Price check

`scripts/refresh_prices.py` requests each plain product URL and stores a price only when that page shows one. A blocked page, a page with no price, or disagreeing prices clears the stored number. It does not request an affiliate tracking URL.

`.github/workflows/refresh-prices.yml` runs every day at 11:00 UTC (06:00 US Eastern standard time) and on `workflow_dispatch`. It re-reads prices, rebuilds, commits `data/links.json` when a price changed, and deploys with GitHub Pages. Sitemap `lastmod` uses `content_updated` and each offer's price-check date, not the build clock.

```bash
python3 scripts/refresh_prices.py
python3 scripts/build.py
python3 scripts/validate.py
```
