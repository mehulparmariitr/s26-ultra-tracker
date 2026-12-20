#!/usr/bin/env python3
"""24/7 direct retailer price tracker (India) for:
  - Samsung Galaxy S26 Ultra 5G: strictly effective < Rs. 1,20,000
  - Separate cloud alert: S26 Ultra 256GB selling price <= Rs. 1,20,999
  - Samsung Galaxy Z Fold8 5G (standard): strictly effective < Rs. 1,45,000

Checks 7 official retailer websites directly:
  Flipkart, Amazon.in, Samsung.com India, Vijay Sales, Croma, Reliance Digital, JioMart.
No third-party price aggregators. Sends iPhone push (ntfy.sh) + personal Gmail SMTP on deal hits.
Health checks are silent (stdout logs only).
"""
import concurrent.futures
import contextlib
import collections
import datetime
import json
import os
import re
import smtplib
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.error
import urllib.request
from email.message import EmailMessage
import observations

try:
    from curl_cffi import requests as cffi_requests
except Exception:
    cffi_requests = None

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

THRESHOLDS = {
    "S26 Ultra": 120000,
    "Z Fold8": 145000,
}

SELLING_LIMIT = 120999

PRICE_BOUNDS = {
    "S26 Ultra": (80000, 210000),
    "Z Fold8": (100000, 260000),
}

DIRECT_ITEMS = [
    # Flipkart — S26 Ultra 256GB
    {"model": "S26 Ultra", "site": "Flipkart", "color": "Black", "pid": "MOBHKGAPRHSYRRH4", "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g-black-256-gb/p/itmf4799d3841c43?pid=MOBHKGAPRHSYRRH4"},
    {"model": "S26 Ultra", "site": "Flipkart", "color": "Cobalt Violet", "pid": "MOBHKGAPUXRHVXHZ", "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g-cobalt-violet-256-gb/p/itmf4799d3841c43?pid=MOBHKGAPUXRHVXHZ"},
    {"model": "S26 Ultra", "site": "Flipkart", "color": "White", "pid": "MOBHKGAPAUFFEHR5", "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g-white-256-gb/p/itmf4799d3841c43?pid=MOBHKGAPAUFFEHR5"},
    {"model": "S26 Ultra", "site": "Flipkart", "color": "Sky Blue", "pid": "MOBHKGAPUGH5KGWK", "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g-sky-blue-256-gb/p/itmf4799d3841c43?pid=MOBHKGAPUGH5KGWK"},
    {"model": "S26 Ultra", "site": "Flipkart", "color": "Silver Shadow", "pid": "MOBHZ7T3MPKXGDXJ", "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g/p/itm?pid=MOBHZ7T3MPKXGDXJ"},
    # Flipkart — Z Fold8 256GB (standard)
    {"model": "Z Fold8", "site": "Flipkart", "color": "Graphite", "pid": "MOBHZUFNY5F7NZZY", "url": "https://www.flipkart.com/samsung-galaxy-z-fold8-5g-graphite-256-gb/p/itm604077a20c602?pid=MOBHZUFNY5F7NZZY"},
    {"model": "Z Fold8", "site": "Flipkart", "color": "Cream", "pid": "MOBHZUFNKRSAH3YA", "url": "https://www.flipkart.com/samsung-galaxy-z-fold8-5g-cream-256-gb/p/itm604077a20c602?pid=MOBHZUFNKRSAH3YA"},
    {"model": "Z Fold8", "site": "Flipkart", "color": "Lavender", "pid": "MOBHZUFNWRGWPBGU", "url": "https://www.flipkart.com/samsung-galaxy-z-fold8-5g-lavender-256-gb/p/itm604077a20c602?pid=MOBHZUFNWRGWPBGU"},
    # Amazon.in — S26 Ultra 256GB
    {"model": "S26 Ultra", "site": "Amazon.in", "color": "Black", "pid": "B0GL8FNY5G", "url": "https://www.amazon.in/dp/B0GL8FNY5G"},
    {"model": "S26 Ultra", "site": "Amazon.in", "color": "Cobalt Violet", "pid": "B0GL8G49LV", "url": "https://www.amazon.in/dp/B0GL8G49LV"},
    {"model": "S26 Ultra", "site": "Amazon.in", "color": "Sky Blue", "pid": "B0GL85WGTZ", "url": "https://www.amazon.in/dp/B0GL85WGTZ"},
    {"model": "S26 Ultra", "site": "Amazon.in", "color": "White", "pid": "B0GL8H5TY1", "url": "https://www.amazon.in/dp/B0GL8H5TY1"},
    # Amazon.in — Z Fold8 256GB (standard)
    {"model": "Z Fold8", "site": "Amazon.in", "color": "Cream", "pid": "B0H6WGB9CK", "url": "https://www.amazon.in/dp/B0H6WGB9CK"},
    {"model": "Z Fold8", "site": "Amazon.in", "color": "Graphite", "pid": "B0H6WG2Y85", "url": "https://www.amazon.in/dp/B0H6WG2Y85"},
    {"model": "Z Fold8", "site": "Amazon.in", "color": "Lavender", "pid": "B0H6WRBKRC", "url": "https://www.amazon.in/dp/B0H6WRBKRC"},
    # Amazon can omit these sizes from the product selector while unavailable.
    {"model": "S26 Ultra", "site": "Amazon.in", "color": "Black", "storage": "512GB", "pid": "B0GL8GCDDP", "url": "https://www.amazon.in/dp/B0GL8GCDDP"},
    {"model": "Z Fold8", "site": "Amazon.in", "color": "Graphite", "storage": "512GB", "pid": "B0H6WR62SV", "url": "https://www.amazon.in/dp/B0H6WR62SV"},
    {"model": "Z Fold8", "site": "Amazon.in", "color": "Lavender", "storage": "1TB", "pid": "B0H6WLQJNS", "url": "https://www.amazon.in/dp/B0H6WLQJNS"},
    # Vijay Sales — S26 Ultra 256GB
    {"model": "S26 Ultra", "site": "Vijay Sales", "color": "Black", "pid": "252441", "url": "https://www.vijaysales.com/p/P252441/252441/samsung-galaxy-s26-ultra-5g-12gb-ram-256gb-storage-snapdragon-8-elite-gen-5-5000mah-battery-built-in-privacy-display-black"},
    {"model": "S26 Ultra", "site": "Vijay Sales", "color": "Cobalt Violet", "pid": "252442", "url": "https://www.vijaysales.com/p/P252441/252442/samsung-galaxy-s26-ultra-5g-12gb-ram-256gb-storage-snapdragon-8-elite-gen-5-5000mah-battery-built-in-privacy-display-cobalt-violet"},
    {"model": "S26 Ultra", "site": "Vijay Sales", "color": "Sky Blue", "pid": "252440", "url": "https://www.vijaysales.com/p/P252441/252440/samsung-galaxy-s26-ultra-5g-12gb-ram-256gb-storage-snapdragon-8-elite-gen-5-5000mah-battery-built-in-privacy-display-sky-blue"},
    {"model": "S26 Ultra", "site": "Vijay Sales", "color": "White", "pid": "252443", "url": "https://www.vijaysales.com/p/P252441/252443/samsung-galaxy-s26-ultra-5g-12gb-ram-256gb-storage-snapdragon-8-elite-gen-5-5000mah-battery-built-in-privacy-display-white"},
    # Vijay Sales — Z Fold8 256GB (standard)
    {"model": "Z Fold8", "site": "Vijay Sales", "color": "Graphite", "pid": "259589", "url": "https://www.vijaysales.com/p/P259585/259589/samsung-galaxy-z-fold8-12gb-ram-256gb-storage-snapdragon-8-elite-gen-5-4800-mah-battery-flex-titanium-graphite"},
    {"model": "Z Fold8", "site": "Vijay Sales", "color": "Lavender", "pid": "259585", "url": "https://www.vijaysales.com/p/P259585/259585/samsung-galaxy-z-fold8-12gb-ram-256gb-storage-snapdragon-8-elite-gen-5-4800-mah-battery-flex-titanium-lavender"},
    {"model": "Z Fold8", "site": "Vijay Sales", "color": "Cream", "pid": "259590", "url": "https://www.vijaysales.com/p/P259585/259590/samsung-galaxy-z-fold8-12gb-ram-256gb-storage-snapdragon-8-elite-gen-5-4800-mah-battery-flex-titanium-cream"},
]

SAMSUNG_PAGES = [
    {"model": "S26 Ultra", "skuPrefix": "SM-S948", "url": "https://www.samsung.com/in/smartphones/galaxy-s26-ultra/buy/"},
    {"model": "Z Fold8", "skuPrefix": "SM-F971", "url": "https://www.samsung.com/in/smartphones/galaxy-z-fold8/buy/"},
]

PINCODE = "384001"

CROMA_QUERIES = [
    {"model": "S26 Ultra", "query": "Samsung Galaxy S26 Ultra 256GB"},
    {"model": "Z Fold8", "query": "SM-F971"},
]

RELIANCE_QUERIES = [
    {"model": "S26 Ultra", "query": "Samsung Galaxy S26 Ultra"},
    {"model": "Z Fold8", "query": "Samsung Galaxy Z Fold8 256GB"},
]

JIOMART_QUERIES = [
    {"model": "S26 Ultra", "query": "Samsung Galaxy S26 Ultra 256 GB"},
    {"model": "Z Fold8", "query": "Samsung Galaxy Z Fold8 256 GB"},
]

STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'state.json')
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
BUY_ZONE_REPEAT_SEC = 55 * 60


def fmt_inr(n: int) -> str:
    s = str(int(round(n)))
    if len(s) <= 3:
        return s
    last3 = s[-3:]
    rest = s[:-3]
    parts = []
    while len(rest) > 2:
        parts.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        parts.append(rest)
    return ",".join(reversed(parts)) + "," + last3


def meets_threshold(model: str, eff_price: int) -> bool:
    limit = THRESHOLDS.get(model)
    return limit is not None and eff_price > 0 and eff_price < limit


def storage_of(title):
    sizes = {re.sub(r'\s+', '', s.upper()).replace('1024GB', '1TB') for s in
             re.findall(r'\b(?:(?:256|512|1024)\s*GB|1\s*TB)\b', title or '', re.I)}
    return sizes.pop() if len(sizes) == 1 else ''


def matches_model_256(model, title):
    return matches_variant(model, title) and storage_of(title) == '256GB'


def matches_variant(model: str, title: str, all_sizes=True) -> bool:
    if not title:
        return False
    t = re.sub(r"\s+", " ", title).strip()
    if re.search(r"\b(used|renewed|refurbished|pre[- ]?owned|open[- ]?box|demo|case|cover|protector|imported)\b", t, re.I):
        return False
    if re.search(r"\+\s*samsung\s*care", t, re.I):
        return False
    size = storage_of(t)
    if not size or (not all_sizes and size != '256GB'):
        return False
    if model == "S26 Ultra":
        return bool(re.search(r"\bS26\s+Ultra\b", t, re.I))
    if model == "Z Fold8":
        return bool(re.search(r"\bZ\s*Fold\s*8\b", t, re.I)) and not re.search(r"\b(Ultra|Wide|FE)\b", t, re.I)
    return False


def build_curl_cmd(
    url: str,
    accept: str = "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    timeout: int = 14,
    cookie_jar: str = "",
    write_cookies: bool = False,
    browser_nav: bool = False,
    referer: str = "",
) -> list:
    cmd = [
        "curl", "-sSL", "--compressed", "--max-time", str(timeout),
        "-A", UA,
        "-H", f"Accept: {accept}",
        "-H", "Accept-Language: en-IN,en;q=0.9",
    ]
    if browser_nav:
        cmd.extend([
            "-H", "Sec-Fetch-Dest: document",
            "-H", "Sec-Fetch-Mode: navigate",
            "-H", f"Sec-Fetch-Site: {'same-origin' if referer else 'none'}",
            "-H", "Upgrade-Insecure-Requests: 1",
        ])
    if referer:
        cmd.extend(["-H", f"Referer: {referer}"])
    if cookie_jar:
        cmd.extend(["-c" if write_cookies else "-b", cookie_jar])
    cmd.extend(["-w", "\n__HTTP_CODE__%{http_code}", url])
    return cmd


def curl_get(
    url: str,
    accept: str = "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    timeout: int = 14,
    cookie_jar: str = "",
    write_cookies: bool = False,
    browser_nav: bool = False,
    referer: str = "",
):
    cmd = build_curl_cmd(
        url,
        accept=accept,
        timeout=timeout,
        cookie_jar=cookie_jar,
        write_cookies=write_cookies,
        browser_nav=browser_nav,
        referer=referer,
    )
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return 0, "", f"curl_rc={res.returncode}"
    body, _, code_s = res.stdout.rpartition("\n__HTTP_CODE__")
    try:
        code = int(code_s.strip())
    except Exception:
        code = 0
    return code, body, ""


def warm_amazon_cookies(cookie_jar: str) -> None:
    curl_get(
        "https://www.amazon.in/",
        timeout=12,
        cookie_jar=cookie_jar,
        write_cookies=True,
        browser_nav=True,
    )


def _iter_jsonld_objects(html: str):
    for m in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        raw = m.group(1).strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except Exception:
            continue
        if isinstance(parsed, list):
            for obj in parsed:
                if isinstance(obj, dict):
                    yield obj
        elif isinstance(parsed, dict):
            yield parsed


def parse_flipkart_html(html: str, model: str, all_sizes=False) -> dict:
    lo, hi = PRICE_BOUNDS[model]
    ld_price = 0
    ld_in_stock = None
    ld_name = ""
    ld_sku = ''

    for obj in _iter_jsonld_objects(html):
        if obj.get("@type") == "Product":
            ld_name = str(obj.get("name") or "")
            ld_sku = str(obj.get('sku') or '')
            offers = obj.get("offers") or {}
            if isinstance(offers, list) and offers:
                offers = offers[0]
            if isinstance(offers, dict):
                if offers.get('itemCondition') and 'NewCondition' not in offers['itemCondition']:
                    return {'ok':False,'diag':'condition'}
                try:
                    p = int(float(offers.get("price") or 0))
                except Exception:
                    p = 0
                if lo <= p <= hi:
                    ld_price = p
                avail = str(offers.get("availability") or "")
                if "InStock" in avail:
                    ld_in_stock = True
                elif "OutOfStock" in avail:
                    ld_in_stock = False
            break

    title_m = re.search(r'"(?:newTitle|title|productTitle)":"([^"]+)"', html)
    title_cand = ld_name or (title_m.group(1) if title_m else "")
    if not matches_variant(model, title_cand, all_sizes):
        return {"ok": False, "inStock": False, "listed": 0, "totalDisc": 0, "eff": 0, "seller": "", "offerDesc": "", "diag": f"mismatch:{title_cand[:50]}"}

    listed = ld_price
    if listed < lo:
        return {"ok": False, "inStock": False, "listed": 0, "totalDisc": 0, "eff": 0, "seller": "", "offerDesc": "", "diag": f"no_price ld={ld_price}"}

    seller_m = re.search(r'"text":"Seller:\s*([^"]+)"', html)
    seller = seller_m.group(1) if seller_m else ""

    bank_vals = []
    for pat in [
        r'"text":"with Bank offer(?:\s*\+\s*more)?"[\s\S]{0,400}?"text":"₹([0-9,]+)"',
        r'"text":"Buy at ₹([0-9,]+)"',
        r'"text":"Lowest price for you"[\s\S]{0,300}?"text":"₹([0-9,]+)"',
    ]:
        bm = re.search(pat, html)
        if bm:
            val = int(bm.group(1).replace(",", ""))
            if lo <= val < listed and (listed - val) <= 30000:
                bank_vals.append(val)

    fk_bank_price = min(bank_vals) if bank_vals else 0
    total_disc = (listed - fk_bank_price) if fk_bank_price else 0
    eff = listed - total_disc
    offer_desc = f"-Rs. {fmt_inr(total_disc)} Flipkart live Bank offer" if total_disc > 0 else ""

    has_buy = bool(re.search(r'"text":"Buy now"|"text":"Buy with EMI"|"text":"Add to cart"', html, re.I))
    has_notify = bool(re.search(r'"text":"Notify Me"|"text":"Currently out of stock"|"text":"Sold Out"', html, re.I))
    in_stock = not has_notify and ld_in_stock is not False and (has_buy or bool(ld_in_stock))

    return {
        "ok": True,
        "storage": storage_of(title_cand),
        "selectedSku": ld_sku,
        "inStock": in_stock,
        "listed": listed,
        "totalDisc": total_disc,
        "eff": eff,
        "seller": seller,
        "offerDesc": offer_desc,
        "diag": "ok",
    }


def _extract_amazon_box_amount(html: str, box_id: str) -> int:
    marker = f'id="itembox-{box_id}"'
    idx = html.find(marker)
    if idx < 0:
        return 0
    snip = re.sub(r"<[^>]+>", " ", html[idx:idx + 900])
    m = re.search(r"₹\s*([0-9,]+)(?:\.\d+)?", snip)
    if not m:
        return 0
    val = int(m.group(1).replace(",", ""))
    return val if 0 < val <= 30000 else 0


def _extract_amazon_selected_asin(html: str) -> str:
    m = (
        re.search(r'<input[^>]*id="ASIN"[^>]*value="([A-Z0-9]{10})"', html)
        or re.search(r'<input[^>]*value="([A-Z0-9]{10})"[^>]*id="ASIN"', html)
        or re.search(r'"currentAsin"\s*:\s*"([A-Z0-9]{10})"', html)
    )
    return m.group(1) if m else ""


def _amazon_color_matches(expected_color: str, asin: str, title: str) -> bool:
    color = (expected_color or "").strip()
    if not color or color.upper() == (asin or "").strip().upper():
        return True
    pat = r"\b" + r"\s+".join(re.escape(w) for w in color.split()) + r"\b"
    return bool(re.search(pat, title, re.I))


def parse_amazon_search_card(
    html: str,
    asin: str,
    model: str,
    expected_color: str = "",
    expected_storage: str = "",
    all_sizes: bool = True,
) -> dict:
    """A redirected product page can only be reconciled as explicitly unavailable."""
    import html as html_lib
    from discovery import amazon_search_cards

    htitle_m = re.search(r"<title[^>]*>([^<]+)</title>", html, re.I)
    htitle = re.sub(r"\s+", " ", html_lib.unescape(htitle_m.group(1))).strip() if htitle_m else ""
    if re.search(r"Robot Check|Captcha|Access Denied|Sorry!\s*Something went wrong", htitle, re.I):
        return {"ok": False, "diag": "search_blocked"}

    match = next(((title, card) for sku, title, card in amazon_search_cards(html) if sku == asin), None)
    if not match:
        return {"ok": False, "diag": "asin_not_in_search"}
    title, card = match

    if not matches_variant(model, title, all_sizes):
        return {"ok": False, "diag": "model_mismatch"}

    storage = storage_of(title)
    exp_storage = storage_of(expected_storage)
    if exp_storage and storage != exp_storage:
        return {"ok": False, "diag": "storage_mismatch"}

    if not _amazon_color_matches(expected_color, asin, title):
        return {"ok": False, "diag": "color_mismatch"}

    card_txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_lib.unescape(card))).strip()
    is_unavail = bool(re.search(r"\b(?:Currently unavailable|Temporarily out of stock)\b", card_txt, re.I))
    has_price = bool(re.search(r'class="[^"]*\ba-price-whole\b[^"]*"[^>]*>[0-9,]+', card, re.I))
    has_cart = bool(re.search(r'name="submit\.addToCart"|aria-label="Add to cart"', card, re.I))
    if is_unavail and not has_price and not has_cart:
        return {
            "ok": True,
            "selectedSku": asin,
            "storage": storage,
            "inStock": False,
            "listed": 0,
            "totalDisc": 0,
            "eff": 0,
            "seller": "",
            "offerDesc": "",
            "diag": "search_unavailable",
        }
    return {"ok": False, "diag": "search_not_unavailable"}


def parse_amazon_html(html: str, model: str, all_sizes=False) -> dict:
    lo, hi = PRICE_BOUNDS[model]
    title_m = re.search(r'id="productTitle"[^>]*>([^<]+)<', html)
    title = re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else ""
    if not matches_variant(model, title, all_sizes):
        htitle_m = re.search(r"<title[^>]*>([^<]+)</title>", html, re.I)
        htitle = re.sub(r"\s+", " ", htitle_m.group(1)).strip() if htitle_m else ""
        shown = title or f"page={htitle}"
        return {"ok": False, "inStock": False, "listed": 0, "totalDisc": 0, "eff": 0, "seller": "", "offerDesc": "", "diag": f"mismatch:{shown[:60]}"}

    sku = _extract_amazon_selected_asin(html)
    has_buybox = bool(re.search(r'id="buy-now-button"|id="add-to-cart-button"', html))
    avail_idx = html.find('id="availability"')
    avail_txt = re.sub(r"<[^>]+>", " ", html[avail_idx:avail_idx + 500]) if avail_idx >= 0 else ""
    is_unavail = bool(re.search(r"Currently unavailable|Temporarily out of stock", avail_txt, re.I))
    if not has_buybox or is_unavail:
        return {"ok": True, "selectedSku": sku, "storage": storage_of(title), "inStock": False, "listed": 0, "totalDisc": 0, "eff": 0, "seller": "", "offerDesc": "", "diag": "no_buybox"}

    core_idx = html.find("corePriceDisplay_desktop_feature_div")
    if core_idx < 0:
        core_idx = html.find("corePrice_desktop")
    if core_idx < 0:
        return {"ok": False, "inStock": False, "listed": 0, "totalDisc": 0, "eff": 0, "seller": "", "offerDesc": "", "diag": "no_core_price"}

    core = html[core_idx:core_idx + 3000]
    pm = (
        re.search(r'priceToPay[\s\S]{0,400}?a-price-whole[^>]*>([0-9,]+)', core)
        or re.search(r'a-price-whole[^>]*>([0-9,]+)', core)
    )
    if not pm:
        return {"ok": False, "inStock": False, "listed": 0, "totalDisc": 0, "eff": 0, "seller": "", "offerDesc": "", "diag": "no_price_whole"}

    listed = int(pm.group(1).replace(",", ""))
    if not (lo <= listed <= hi):
        return {"ok": False, "inStock": False, "listed": 0, "totalDisc": 0, "eff": 0, "seller": "", "offerDesc": "", "diag": f"price_oob:{listed}"}

    bank_disc = _extract_amazon_box_amount(html, "InstantBankDiscount")
    cb_disc = _extract_amazon_box_amount(html, "GCCashback")
    # Never stack bank instant + Amazon Pay ICICI cashback speculatively; take the explicit max.
    if bank_disc >= cb_disc and bank_disc > 0:
        total_disc = bank_disc
        offer_desc = f"-Rs. {fmt_inr(bank_disc)} Amazon Instant Bank Discount"
    elif cb_disc > 0:
        total_disc = cb_disc
        offer_desc = f"-Rs. {fmt_inr(cb_disc)} Amazon Pay ICICI Cashback"
    else:
        total_disc = 0
        offer_desc = ""

    seller_m = re.search(r'id="sellerProfileTriggerId"[^>]*>([^<]+)<', html)
    seller = seller_m.group(1).strip() if seller_m else ""

    return {
        "ok": True,
        "storage": storage_of(title),
        "selectedSku": sku,
        "inStock": True,
        "listed": listed,
        "totalDisc": total_disc,
        "eff": listed - total_disc,
        "seller": seller,
        "offerDesc": offer_desc,
        "diag": "ok",
    }


def parse_samsung_html(html: str, model: str, sku_prefix: str, base_url: str, all_sizes=False) -> list:
    lo, hi = PRICE_BOUNDS[model]
    # Explicit instant bank discount only (excludes First Purchase Benefit, Corporate+, Exchange Bonus, EMI)
    bank_matches = [
        int(m.group(1).replace(",", ""))
        for m in re.finditer(r"₹\s*([0-9,]+)\s*instant\s+bank\s+discount", html, re.I)
    ]
    bank_matches = [v for v in bank_matches if 0 < v <= 30000]
    bank_disc = max(bank_matches) if bank_matches else 0
    offer_desc = f"-Rs. {fmt_inr(bank_disc)} Samsung instant bank discount" if bank_disc > 0 else ""

    rows = []
    seen_skus = set()
    for obj in _iter_jsonld_objects(html):
        if obj.get("@type") != "ProductGroup" or not isinstance(obj.get("hasVariant"), list):
            continue
        for v in obj["hasVariant"]:
            if not isinstance(v, dict):
                continue
            sku = str(v.get("sku") or "").strip()
            name = re.sub(r"\s+", " ", str(v.get("name") or "")).strip()
            if not sku.startswith(sku_prefix) or sku in seen_skus:
                continue
            if not matches_variant(model, name, all_sizes):
                continue
            offers = v.get("offers") or {}
            if not isinstance(offers, dict):
                continue
            try:
                listed = int(float(offers.get("price") or 0))
            except Exception:
                listed = 0
            if not (lo <= listed <= hi):
                if not all_sizes:
                    continue
                listed = 0
            avail = str(offers.get("availability") or "")
            in_stock = listed > 0 and "InStock" in avail
            color = re.sub(r"^.*\b\d+\s*[GT]B\s*", "", name).strip() or sku
            seen_skus.add(sku)
            full_sku = sku if sku.endswith("INS") else f"{sku}INS"
            rows.append({
                "model": model,
                "site": "Samsung.com",
                "storage": storage_of(name),
                "color": color,
                "pid": sku,
                "url": f"{base_url}?modelCode={full_sku}",
                "key": f"Samsung.com:{sku}",
                "inStock": in_stock,
                "listed": listed,
                "seller": "Samsung India",
                "totalDisc": 0 if all_sizes else bank_disc,
                "offerDesc": '' if all_sizes else offer_desc,
                "eff": listed if all_sizes else listed - bank_disc,
            })
    return rows


def parse_vijaysales_html(html: str, model: str, all_sizes=False) -> dict:
    lo, hi = PRICE_BOUNDS[model]
    for obj in _iter_jsonld_objects(html):
        if obj.get("@type") != "Product":
            continue
        name = str(obj.get("name") or "")
        if not matches_variant(model, name, all_sizes):
            return {"ok": False, "inStock": False, "listed": 0, "totalDisc": 0, "eff": 0, "seller": "", "offerDesc": "", "diag": f"mismatch:{name[:50]}"}
        offers = obj.get("offers") or {}
        if isinstance(offers, list) and offers:
            offers = offers[0]
        if not isinstance(offers, dict):
            continue
        cond = str(offers.get("itemCondition") or "")
        if cond and "NewCondition" not in cond:
            return {"ok": False, "inStock": False, "listed": 0, "totalDisc": 0, "eff": 0, "seller": "", "offerDesc": "", "diag": f"cond:{cond}"}
        try:
            listed = int(float(offers.get("price") or offers.get("lowPrice") or 0))
        except Exception:
            listed = 0
        if not (lo <= listed <= hi):
            return {"ok": False, "inStock": False, "listed": 0, "totalDisc": 0, "eff": 0, "seller": "", "offerDesc": "", "diag": f"price_oob:{listed}"}
        avail = str(offers.get("availability") or "")
        in_stock = "InStock" in avail
        return {
            "ok": True,
            "storage": storage_of(name),
            "selectedSku": str(obj.get('sku') or ''),
            "inStock": in_stock,
            "listed": listed,
            "totalDisc": 0,
            "eff": listed,
            "seller": "Vijay Sales",
            "offerDesc": "",
            "diag": "ok",
        }
    return {"ok": False, "inStock": False, "listed": 0, "totalDisc": 0, "eff": 0, "seller": "", "offerDesc": "", "diag": "no_product_ld"}


def parse_croma_search(payload: dict, model: str, all_sizes=False) -> list:
    lo, hi = PRICE_BOUNDS[model]
    rows = []
    seen = set()
    for p in (payload.get("products") or []):
        if not isinstance(p, dict) or p.get("demoFlag"):
            continue
        code = str(p.get("code") or "").strip()
        name = re.sub(r"\s+", " ", str(p.get("name") or "")).strip()
        if not code or code in seen or not matches_variant(model, name, all_sizes):
            continue
        pin_p = p.get("pincodePrice") or {}
        base_p = p.get("price") or {}
        raw_val = pin_p.get("value") if isinstance(pin_p, dict) and pin_p.get("value") else (
            base_p.get("value") if isinstance(base_p, dict) else 0
        )
        try:
            listed = int(round(float(raw_val or 0)))
        except Exception:
            listed = 0
        if not (lo <= listed <= hi):
            continue
        stock_flag = p.get("stockFlag")
        in_stock = bool(stock_flag) if isinstance(stock_flag, list) else stock_flag is True
        paren_m = re.search(r"\(([^)]+)\)", name)
        color = paren_m.group(1).split(",")[-1].strip() if paren_m else code
        url_path = str(p.get("url") or "").strip()
        url = f"https://www.croma.com{url_path}" if url_path.startswith("/") else (url_path or f"https://www.croma.com/p/{code}")
        seen.add(code)
        rows.append({
            "model": model,
            "site": "Croma",
            "storage": storage_of(name),
            "color": color,
            "pid": code,
            "url": url,
            "key": f"Croma:{code}",
            "inStock": in_stock,
            "listed": listed,
            "seller": "Croma",
            "totalDisc": 0,
            "offerDesc": "",
            "eff": listed,
        })
    return rows


def parse_fynd_catalog(payload: dict, model: str, site: str, product_base_url: str, all_sizes=False) -> list:
    lo, hi = PRICE_BOUNDS[model]
    items = payload.get("items") or (payload.get("data") or {}).get("items") or []
    rows = []
    seen = set()
    for it in items:
        if not isinstance(it, dict):
            continue
        uid = str(it.get("uid") or "").strip()
        name = re.sub(r"\s+", " ", str(it.get("name") or "")).strip()
        if not uid or uid in seen or not matches_variant(model, name, all_sizes):
            continue
        price_obj = it.get("price") or {}
        eff_obj = price_obj.get("effective") if isinstance(price_obj, dict) else {}
        raw_val = eff_obj.get("min") or eff_obj.get("max") if isinstance(eff_obj, dict) else 0
        try:
            listed = int(round(float(raw_val or 0)))
        except Exception:
            listed = 0
        if not (lo <= listed <= hi):
            continue
        in_stock = it.get('sellable') is True
        parts = [seg.strip() for seg in name.split(",") if seg.strip()]
        if len(parts) >= 2 and re.search(r"mobile\s+phone", parts[-1], re.I):
            color = parts[-2]
        else:
            color = parts[-1] if parts else uid
        slug = str(it.get("slug") or "").strip().lstrip("/")
        url = f"{product_base_url}{slug}" if slug else product_base_url
        seen.add(uid)
        row = {
            "model": model,
            "site": site,
            "storage": storage_of(name),
            "color": color,
            "pid": uid,
            "url": url,
            "key": f"{site}:{uid}",
            "inStock": in_stock,
            "listed": listed,
            "seller": site,
            "totalDisc": 0,
            "offerDesc": "",
            "eff": listed,
        }
        attrs = it.get('attributes')
        if site == 'JioMart' and isinstance(attrs, dict) and attrs.get('teaser-tag'):
            row['catalogueTeaser'] = {'uid': uid, 'teaser-tag': attrs['teaser-tag'],
                                      'teaser-tag-todate': attrs.get('teaser-tag-todate', '')}
        rows.append(row)
    return rows


def retry_get(get, url, **kwargs):
    try:
        response = get(url, **kwargs)
    except Exception:
        delay = 1
    else:
        if response.status_code != 429 and response.status_code < 500:
            return response
        retry = response.headers.get('Retry-After', '2')
        if not retry.isdigit() or int(retry) > 5:
            return response
        delay = int(retry)
    time.sleep(delay)
    return get(url, **kwargs)


def check_croma_queries(queries: list) -> list:
    if not queries or cffi_requests is None:
        if queries and cffi_requests is None:
            print("  [MISS] Croma: curl_cffi not installed")
        return []
    out = []
    sess = cffi_requests.Session(impersonate="chrome")
    hdrs = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-IN,en;q=0.9",
        "Origin": "https://www.croma.com",
        "Referer": "https://www.croma.com/",
    }
    try:
        for cfg in queries:
            q = urllib.parse.quote(cfg["query"])
            url = f"https://api.croma.com/searchservices/v1/search?currentPage=0&query={q}:relevance&fields=FULL&channel=WEB&channelCode={PINCODE}"
            try:
                r = retry_get(sess.get, url, headers=hdrs, timeout=9)
                if r.status_code != 200:
                    print(f"  [MISS] {cfg['model']} | Croma: http={r.status_code}")
                    continue
                rows = parse_croma_search(r.json(), cfg["model"], all_sizes=True)
                if not rows:
                    print(f"  [MISS] {cfg['model']} | Croma: 0 matching items")
                out.extend(rows)
            except Exception as e:
                print(f"  [MISS] {cfg['model']} | Croma: {str(e)[:60]}")
    finally:
        try:
            sess.close()
        except Exception:
            pass
    return out


def check_reliance_queries(queries: list) -> list:
    if not queries or cffi_requests is None:
        if queries and cffi_requests is None:
            print("  [MISS] Reliance Digital: curl_cffi not installed")
        return []
    out = []
    sess = cffi_requests.Session(impersonate="chrome")
    hdrs = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-IN,en;q=0.9",
        "Referer": "https://www.reliancedigital.in/",
    }
    try:
        for cfg in queries:
            q = urllib.parse.quote(cfg["query"])
            url = f"https://www.reliancedigital.in/ext/raven-api/catalog/v1.0/products?q={q}&page_size=20"
            try:
                r = retry_get(sess.get, url, headers=hdrs, timeout=9)
                if r.status_code != 200:
                    print(f"  [MISS] {cfg['model']} | Reliance Digital: http={r.status_code}")
                    continue
                rows = parse_fynd_catalog(r.json(), cfg["model"], "Reliance Digital", "https://www.reliancedigital.in/product/", all_sizes=True)
                if not rows:
                    print(f"  [MISS] {cfg['model']} | Reliance Digital: 0 matching items")
                out.extend(rows)
            except Exception as e:
                print(f"  [MISS] {cfg['model']} | Reliance Digital: {str(e)[:60]}")
    finally:
        try:
            sess.close()
        except Exception:
            pass
    return out


def check_jiomart_queries(queries: list) -> list:
    if not queries:
        return []
    out = []
    loc_hdr = json.dumps({"pincode": PINCODE, "country_iso_code": "IN", "city": "Mehsana", "state": "Gujarat"}, separators=(",", ":"))
    hdrs = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-IN,en;q=0.9",
        "Origin": "https://www.jiomart.com",
        "Referer": "https://www.jiomart.com/",
        "x-location-detail": loc_hdr,
    }
    sess = cffi_requests.Session(impersonate="chrome") if cffi_requests is not None else None
    try:
        if sess is not None:
            try:
                sess.get("https://www.jiomart.com/", headers={"Accept-Language": "en-IN,en;q=0.9"}, timeout=15)
            except Exception:
                pass
        for cfg in queries:
            q = urllib.parse.quote(cfg["query"])
            url = f"https://www.jiomart.com/service/application/catalog/v1.0/products/?q={q}&page_size=20"
            try:
                if sess is not None:
                    cffi_hdrs = {
                        **{k: v for k, v in hdrs.items() if k != "User-Agent"},
                        "Sec-Fetch-Dest": "empty",
                        "Sec-Fetch-Mode": "cors",
                        "Sec-Fetch-Site": "same-origin",
                    }
                    r = retry_get(sess.get, url, headers=cffi_hdrs, timeout=9)
                    code, payload = r.status_code, (r.json() if r.status_code == 200 else None)
                else:
                    req = urllib.request.Request(url, headers=hdrs)
                    with urllib.request.urlopen(req, timeout=16) as resp:
                        code = resp.status
                        payload = json.loads(resp.read().decode("utf-8")) if code == 200 else None
                if code != 200 or not isinstance(payload, dict):
                    print(f"  [MISS] {cfg['model']} | JioMart: http={code}")
                    if code == 403:
                        break
                    continue
                rows = parse_fynd_catalog(payload, cfg["model"], "JioMart", "https://www.jiomart.com/product/", all_sizes=True)
                if not rows:
                    print(f"  [MISS] {cfg['model']} | JioMart: 0 matching items")
                out.extend(rows)
            except urllib.error.HTTPError as exc:
                print(f"  [MISS] {cfg['model']} | JioMart: http={exc.code}")
                if exc.code == 403:
                    break
            except Exception as e:
                print(f"  [MISS] {cfg['model']} | JioMart: {str(e)[:60]}")
    finally:
        if sess is not None:
            try:
                sess.close()
            except Exception:
                pass
    return out


def check_direct_item(it: dict, amz_cookie_jar: str = ""):
    site = it["site"]
    attempts = 2
    last_diag = "unrun"
    for attempt in range(attempts):
        if attempt > 0:
            time.sleep(2.5)
        if site == "Amazon.in":
            code, html, err = curl_get(
                it["url"],
                timeout=16,
                cookie_jar=amz_cookie_jar,
                browser_nav=True,
                referer="https://www.amazon.in/",
            )
        else:
            code, html, err = curl_get(it["url"], timeout=14)
        if code != 200 or not html:
            last_diag = f"http={code} {err}".strip()
            continue
        if site == "Flipkart":
            parsed = parse_flipkart_html(html, it["model"], True)
        elif site == "Amazon.in":
            parsed = parse_amazon_html(html, it["model"], True)
        elif site == "Vijay Sales":
            parsed = parse_vijaysales_html(html, it["model"], True)
        else:
            return None
        if parsed["ok"]:
            return direct_result(it, parsed, html)
        last_diag = parsed.get("diag", "parse_fail")
    print(f"  [MISS] {it['model']} | {site} {it['color']} {it['pid']}: {last_diag}")
    return None


def direct_result(item, parsed, html):
    if item['site'] in ('Flipkart', 'Amazon.in') and not parsed.get('selectedSku'):
        return None
    if parsed.get('selectedSku') and parsed['selectedSku'] != item['pid']:
        print('[MISS] redirected SKU', item['pid'], parsed['selectedSku'])
        return None
    expected = storage_of(item.get('storage') or '')
    if expected and expected != parsed['storage']:
        print('[MISS] redirected capacity', item['pid'], expected, parsed['storage'])
        return None
    row = {**item, **parsed, 'key': f"{item['site']}:{item['pid']}"}
    return apply_offers(row, html)


def apply_offers(row, html, *, catalogue_only=False):
    from offers import enrich
    base = dict(row, eff=row['listed'], totalDisc=0, payable=row['listed'], cashback=0,
                offerDesc='', offers=[], offerStatus='unavailable' if not row['inStock'] else 'incomplete')
    if (html or catalogue_only) and row['inStock']:
        try:
            return enrich(dict(base), html)
        except Exception as exc:
            print('[MISS] offers', row['key'], type(exc).__name__)
    return base


def check_amazon_items(items: list) -> list:
    from discovery import amazon_search_url
    if not items:
        return []
    out = []
    sess = None
    amz_cookie_jar = ""
    try:
        if cffi_requests is not None:
            sess = cffi_requests.Session(impersonate="chrome")
            try:
                sess.get("https://www.amazon.in/", headers={"Accept-Language": "en-IN,en;q=0.9"}, timeout=15)
            except Exception:
                pass
        else:
            fd, amz_cookie_jar = tempfile.mkstemp(prefix="amz_ck_", suffix=".txt")
            os.close(fd)
            warm_amazon_cookies(amz_cookie_jar)

        def _fetch_amazon(url: str):
            if sess is not None:
                try:
                    r = sess.get(
                        url,
                        headers={"Accept-Language": "en-IN,en;q=0.9", "Referer": "https://www.amazon.in/"},
                        timeout=16,
                    )
                    return r.status_code, r.text, ""
                except Exception as e:
                    return 0, "", str(e)[:60]
            return curl_get(
                url,
                timeout=16,
                cookie_jar=amz_cookie_jar,
                browser_nav=True,
                referer="https://www.amazon.in/",
            )

        for idx, it in enumerate(items):
            if idx > 0:
                time.sleep(1.0)
            last_diag = "unrun"
            row = None
            for attempt in range(2):
                if attempt > 0:
                    time.sleep(2.5)
                code, html, err = _fetch_amazon(it["url"])
                if code != 200 or not html:
                    last_diag = f"http={code} {err}".strip()
                    continue
                parsed = parse_amazon_html(html, it["model"], True)
                selected_asin = parsed.get("selectedSku") or _extract_amazon_selected_asin(html)
                if selected_asin and selected_asin != it["pid"]:
                    s_code, s_html, s_err = _fetch_amazon(amazon_search_url(it["pid"]))
                    if s_code != 200 or not s_html:
                        last_diag = f"redirected:{selected_asin} search_http={s_code} {s_err}".strip()
                        continue
                    card = parse_amazon_search_card(
                        s_html,
                        it["pid"],
                        it["model"],
                        expected_color=it.get("color", ""),
                        expected_storage=it.get("storage", ""),
                        all_sizes=True,
                    )
                    if card["ok"]:
                        row = direct_result(it, card, "")
                        if row:
                            break
                        last_diag = "redirected variant"
                        break
                    last_diag = f"redirected:{selected_asin} {card.get('diag', 'search_fail')}"
                    if card.get("diag") == "search_blocked":
                        continue
                    break
                if parsed["ok"]:
                    row = direct_result(it, parsed, html)
                    if not row:
                        last_diag = 'redirected variant'
                        continue
                    break
                last_diag = parsed.get("diag", "parse_fail")
            if row:
                out.append(row)
            else:
                print(f"  [MISS] {it['model']} | Amazon.in {it['color']} {it['pid']}: {last_diag}")
    finally:
        if sess is not None:
            try:
                sess.close()
            except Exception:
                pass
        if amz_cookie_jar and os.path.exists(amz_cookie_jar):
            try:
                os.unlink(amz_cookie_jar)
            except Exception:
                pass
    return out


def check_samsung_page(cfg: dict) -> list:
    code, html, err = curl_get(cfg["url"], timeout=16)
    if code in (0, 429) or code >= 500:
        time.sleep(2)
        code, html, err = curl_get(cfg['url'], timeout=12)
    if code != 200 or not html:
        print(f"  [MISS] {cfg['model']} | Samsung.com: http={code} {err}".strip())
        return []
    rows = parse_samsung_html(html, cfg["model"], cfg["skuPrefix"], cfg["url"], True)
    if not rows:
        print(f"  [MISS] {cfg['model']} | Samsung.com: no variants parsed")
    return rows


def packaging_estimate(row):
    return row.get('site') == 'Flipkart' and row.get('unknownFees') == ['Secured Packaging Fee']


def select_hits(rows: list, buy_last: dict, now_ts: int, has_gmail: bool) -> list:
    hits = []
    for r in rows:
        if 'observedAt' in r and not observations.fresh(r['observedAt'], now_ts):
            continue
        if not r.get("inStock") or (r.get('unknownFees') and not packaging_estimate(r)):
            continue
        if not meets_threshold(r["model"], r["eff"]):
            continue
        sig = f"{r['key']}|{r['listed']}|{r['eff']}"
        if packaging_estimate(r):
            sig += '|check-fees'
        def due(channel):
            return now_ts - int(buy_last.get(sig + '|' + channel, buy_last.get(sig, 0))) >= BUY_ZONE_REPEAT_SEC
        push, email = due('push'), has_gmail and due('email')
        if push or email:
            hits.append({**r, "sig": sig, "needPush": push, "needEmail": email})
    hits.sort(key=lambda h: (h["model"], h["eff"]))
    return hits


TEST_REQUIRED_SITES = ("Flipkart", "Samsung.com", "Vijay Sales", "Amazon.in", "Croma", "Reliance Digital")


def selling_prices(rows, now_ts):
    low, high = PRICE_BOUNDS['S26 Ultra']
    priced = [r for r in rows if r['model'] == 'S26 Ultra' and r['storage'] == '256GB'
              and r['inStock'] and low <= r['listed'] <= high
              and ('observedAt' not in r or observations.fresh(r['observedAt'], now_ts))]
    priced.sort(key=lambda r: (r['listed'], r['key']))
    for site in TEST_REQUIRED_SITES + ('JioMart',):
        prices = [r['listed'] for r in priced if r['site'] == site]
        print(f"[selling] {site}: priced={len(prices)} lowest={min(prices, default='none')} "
              f"matches={sum(p <= SELLING_LIMIT for p in prices)}")
    return priced


def select_selling_hits(priced, last_prices, has_gmail):
    hits = []
    for row in priced:
        key, price = row['key'], row['listed']
        # Only a confirmed higher price resets an unchanged alert across scan gaps.
        if price > SELLING_LIMIT:
            for channel in ('push', 'email'):
                last_prices.pop(key + '|' + channel, None)
            continue
        push = last_prices.get(key + '|push') != price
        email = has_gmail and last_prices.get(key + '|email') != price
        if push or email:
            hits.append(dict(row, sig=key, sentPrice=price, needPush=push, needEmail=email))
    return hits


def format_selling_alert(hits, ist_str):
    best = hits[0]
    title = f"Selling price: S26 Ultra 256GB Rs. {fmt_inr(best['listed'])} ({best['site']} {best['color']})"
    lines = [f'S26 Ultra 256GB selling prices before bank offers, cashback, exchange and fees ({ist_str}):']
    for row in hits:
        source = ''
        if 'observedAt' in row:
            source = ', local scan ' + datetime.datetime.fromtimestamp(row['observedAt'], IST).strftime('%H:%M IST')
        lines.append(f"- {row['site']} {row['color']}: Rs. {fmt_inr(row['listed'])}{source} | {row['url']}")
    return title, '\n'.join(lines)


def report_coverage(rows):
    for site in TEST_REQUIRED_SITES + ('JioMart',):
        listings = [r for r in rows if r['site'] == site]
        if not listings:
            print(f'::warning::{site}: no listings returned; price coverage unavailable')
            continue
        stock = [r for r in listings if r['inStock']]
        verified = sum(r['offerStatus'] == 'verified' for r in stock)
        print(f'[offers] {site}: in stock={len(stock)}, offers verified={verified}, '
              f'packaging estimates={sum(map(packaging_estimate, stock))}')


def missing_test_sites(rows: list) -> list:
    present = {r["site"] for r in rows if r.get("inStock")}
    return [s for s in TEST_REQUIRED_SITES if s not in present]


def pick_test_rows(rows: list) -> list:
    best = {}
    for r in rows:
        if not r.get("inStock"):
            continue
        cur = best.get(r["site"])
        if cur is None or r["eff"] < cur["eff"]:
            best[r["site"]] = r
    return [best[s] for s in sorted(best)]


def format_alert(hits: list, ist_str: str, prefix: str = ""):
    best = hits[0]
    models = sorted({h["model"] for h in hits})
    header_model = " & ".join(models)
    label = 'Check fees - estimate: ' if packaging_estimate(best) else ''
    title = f"{prefix}{label}{best['model']} {best.get('storage','')}: Rs. {fmt_inr(best['eff'])} ({best['site']} {best['color']})"
    lines = []
    for h in hits:
        s_tag = f" [{h['seller']}]" if h.get("seller") else ""
        o_tag = f", {h['offerDesc']}" if h.get("offerDesc") else ""
        if packaging_estimate(h):
            room = THRESHOLDS[h['model']] - h['eff'] - 1
            limit = f'max extra fees to stay below target: Rs. {fmt_inr(room)}' if room >= 0 else 'already over target'
            option = (h.get('paymentOptions') or [{}])[0]
            terms = [f"listed Rs. {fmt_inr(h['listed'])}"]
            for field, name in [('instantDisc', 'instant'), ('coinDisc', 'verified coins'), ('fees', 'known fees')]:
                if option.get(field):
                    terms.append(f'{name} Rs. {fmt_inr(option[field])}')
            if option.get('label'):
                terms.append(option['label'])
            if 'observedAt' in h:
                terms.append('local scan ' + datetime.datetime.fromtimestamp(h['observedAt'], IST).strftime('%H:%M IST'))
            lines.append(
                f"- {h['model']} {h.get('storage','')} | {h['site']} {h['color']}{s_tag}: estimate before Secured Packaging Fee: "
                f"Rs. {fmt_inr(h['eff'])} net (pay Rs. {fmt_inr(h['payable'])}, later cashback Rs. {fmt_inr(h['cashback'])}); "
                f"{limit} ({', '.join(terms)}) | {h['url']}"
            )
            continue
        if h.get('offerStatus') and h['offerStatus'] != 'verified':
            o_tag += f", estimate: offers {h['offerStatus']}"
        if 'observedAt' in h:
            o_tag += ', local scan ' + datetime.datetime.fromtimestamp(h['observedAt'], IST).strftime('%d %b %H:%M IST')
        lines.append(
            f"- {h['model']} {h.get('storage','')} | {h['site']} {h['color']}{s_tag}: Rs. {fmt_inr(h['eff'])} eff "
            f"(pay Rs. {fmt_inr(h.get('payable', h['eff']))}, cashback Rs. {fmt_inr(h.get('cashback', 0))}) "
            f"(Listed Rs. {fmt_inr(h['listed'])}{o_tag}) | {h['url']}"
        )
    kind = 'Price Watch' if any(map(packaging_estimate, hits)) else 'Direct Deal'
    body = f"{prefix}{header_model} {kind} ({ist_str}) — verify eligibility and checkout-only fees.\n\n" + "\n".join(lines)
    return title, body


def send_ntfy(title: str, body: str, click_url: str = "", priority: str = "high") -> bool:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        print("NTFY_TOPIC not configured; skipping push")
        return False
    headers = {
        "Title": title,
        "Priority": priority,
        "Tags": "iphone,moneybag",
    }
    if click_url:
        headers["Click"] = click_url
    try:
        req = urllib.request.Request(
            f"https://ntfy.sh/{urllib.parse.quote(topic, safe='')}",
            data=body.encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            ok = 200 <= resp.status < 300
            print(f"ntfy push status={resp.status}")
            return ok
    except Exception as e:
        print(f"ntfy push failed: {e}")
        return False


def send_gmail(subject: str, body: str) -> bool:
    gmail_user = os.environ.get("GMAIL_USER", "").strip()
    gmail_pass = os.environ.get("GMAIL_APP_PASSWORD", "").strip()
    if not gmail_user or not gmail_pass:
        print("Gmail SMTP secret not configured; skipping email")
        return False
    try:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = gmail_user
        msg["To"] = gmail_user
        msg["X-Priority"] = "1"
        msg.set_content(body)
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ctx, timeout=20) as srv:
            srv.login(gmail_user, gmail_pass)
            srv.send_message(msg)
        print("Gmail sent OK")
        return True
    except Exception as e:
        print(f"Gmail send failed: {e}")
        return False


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"seen": {}, "buyZoneLastSent": {}, "blindRuns": 0, "healthAlerted": False}


def save_state(st: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2, sort_keys=True)
        f.write("\n")


def size_queries(config):
    for cfg in config:
        yield cfg
        for size in ('256GB', '512GB', '1TB'):
            query = 'Samsung Galaxy ' + cfg['model'] + ' ' + size
            if query != cfg['query']:
                yield dict(cfg, query=query)


def retailer_url(row):
    hosts = {'Croma':'www.croma.com', 'Reliance Digital':'www.reliancedigital.in',
             'JioMart':'www.jiomart.com', 'Samsung.com':'www.samsung.com',
             'Flipkart':'www.flipkart.com', 'Amazon.in':'www.amazon.in', 'Vijay Sales':'www.vijaysales.com'}
    u = urllib.parse.urlsplit(row['url'])
    return u.scheme == 'https' and u.netloc == hosts.get(row['site']) and bool(u.path.strip('/'))


def catalogue_offers(row):
    from offers import blocked_page
    if not row['inStock']:
        return dict(apply_offers(row, ''), offerStatus='unpriced' if not row['listed'] else 'unavailable')
    host = urllib.parse.urlsplit(row['url']).hostname
    has_teaser = row['site'] == 'JioMart' and bool(row.get('catalogueTeaser'))
    if cffi_requests is None:
        return apply_offers(row, '', catalogue_only=has_teaser)
    status = 'unparsed'
    try:
        resp = retry_get(cffi_requests.get, row['url'], impersonate='chrome', timeout=9)
        html = resp.text
        if resp.status_code in (401, 403, 429) or blocked_page(html):
            status = 'blocked'
        elif resp.status_code == 200 and urllib.parse.urlsplit(resp.url).hostname == host and same_product(row, html):
            return apply_offers(row, html)
    except Exception as exc:
        print('[MISS]',row['key'],type(exc).__name__)
        status = 'incomplete'
    if status != 'blocked' and has_teaser:
        return apply_offers(row, '', catalogue_only=True)
    return dict(apply_offers(row, ''), offerStatus=status)


def same_product(row, html):
    if row['site'] == 'Samsung.com':
        preset = re.search(r'"presetModel"\s*:\s*"([^"]+)"', html)
        return bool(preset and preset[1].removesuffix('INS') == row['pid'].removesuffix('INS'))
    title = re.search(r'<title[^>]*>([^<]+)</title>', html, re.I)
    return bool(title and row['pid'] in html and matches_variant(row['model'], title[1])
                and storage_of(title[1]) == row['storage'])


def remember_listings(previous, rows):
    # Only retain catalogue references. Availability and prices must be fetched anew.
    hosts = {i['site']: urllib.parse.urlsplit(i['url']).netloc for i in DIRECT_ITEMS}
    saved = {}
    for r in [*previous, *rows]:
        if r['site'] not in hosts or r['model'] not in THRESHOLDS:
            continue
        u = urllib.parse.urlsplit(r['url'])
        if u.scheme != 'https' or u.netloc != hosts[r['site']] or not re.fullmatch('[A-Za-z0-9]+', r['pid']):
            continue
        query = 'pid=' + r['pid'] if r['site'] == 'Flipkart' else ''
        ref = {k:r[k] for k in ('site','model','color','pid','storage')}
        ref['url'] = u._replace(fragment='', query=query).geturl()
        saved[(r['site'], r['pid'])] = ref
    return [saved[k] for k in sorted(saved)]


def coverage_index(previous, rows):
    current = {r['key']: [r['model'],r['storage'],r['color']] for r in rows}
    return {**previous, **current}, sorted(previous.keys() - current.keys())


def local_cache():
    path = os.environ.get('LOCAL_LISTINGS')
    if path:
        try:
            with open(path, encoding='utf-8') as stream:
                data = json.load(stream)
                return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError, KeyError):
            pass
    return {}


def local_listings():
    return remember_listings([], local_cache().get('listings', []))


def collect_all_rows(*, supplement_only=False) -> list:
    from discovery import discover
    rows = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        discovery = None if supplement_only else pool.submit(discover, DIRECT_ITEMS)
        jobs = []
        catalogues = [(check_jiomart_queries, JIOMART_QUERIES)]
        if not supplement_only:
            jobs.extend(pool.submit(check_samsung_page, cfg) for cfg in SAMSUNG_PAGES)
            catalogues.extend([(check_croma_queries, CROMA_QUERIES), (check_reliance_queries, RELIANCE_QUERIES)])
        for fn, config in catalogues:
            for cfg in config:
                jobs.append(pool.submit(fn, list(size_queries([cfg]))))
        try:
            items = discovery.result() if discovery else []
        except Exception as exc:
            print('[MISS] discovery', type(exc).__name__)
            items = DIRECT_ITEMS
        retained = remember_listings(load_state().get('listings', []), local_listings())
        known = {(i['site'], i['pid']): i for i in [*items, *retained] if retailer_url(i)}
        for seed in DIRECT_ITEMS:
            known[seed['site'],seed['pid']] = dict(seed, storage=seed.get('storage', '256GB'))
        if supplement_only:
            known = {k:v for k,v in known.items() if k[0] in ('Amazon.in', 'Flipkart')}
        amazon = [i for i in known.values() if i['site'] == 'Amazon.in']
        direct = [pool.submit(check_amazon_items, amazon[n::3]) for n in range(3)]
        direct.extend(pool.submit(check_direct_item, it) for it in known.values() if it['site'] != 'Amazon.in')
        for job in concurrent.futures.as_completed(jobs):
            try:
                for row in job.result():
                    if retailer_url(row) and row['key'] not in rows:
                        rows[row['key']] = None
                        direct.append(pool.submit(catalogue_offers, row))
            except Exception as exc:
                print('[MISS] catalogue', type(exc).__name__)
        for job in concurrent.futures.as_completed(direct):
            try:
                result = job.result()
                for row in result if isinstance(result, list) else [result]:
                    if row:
                        rows[row['key']] = row
            except Exception as exc:
                print('[MISS] product', type(exc).__name__)
    for site, pid in known:
        if f'{site}:{pid}' not in rows:
            print('[MISS] expected listing', site, pid)
    return [row for row in rows.values() if row]


def main() -> None:
    now_ts = int(time.time())
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    ist_str = now_dt.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
    test_alert = os.environ.get("TEST_ALERT", "").lower() == "true"
    dry_run = os.environ.get("DRY_RUN", "").lower() == "true"
    json_mode = ("--json" in sys.argv) or (os.environ.get("JSON_OUTPUT", "").lower() == "true")
    has_gmail = bool(os.environ.get("GMAIL_APP_PASSWORD", "").strip())

    local = '--local' in sys.argv
    with contextlib.redirect_stdout(sys.stderr if local or json_mode else sys.stdout):
        parsed = collect_all_rows()
    if local:
        hits = select_hits(parsed, {}, now_ts, False)
        title, body = format_alert(hits, ist_str) if hits else ('', '')
        lowest = {}
        for r in sorted(parsed, key=lambda item: item['eff']):
            if r['inStock'] and r['eff'] > 0:
                lowest.setdefault(r['model'], [r['site'],r['color'],r['storage'],r['eff']])
        index, missing = coverage_index(local_cache().get('index', {}), parsed)
        missing = sorted(set(missing) | {i['site']+':'+i['pid'] for i in DIRECT_ITEMS} - index.keys())
        path = os.environ.get('LOCAL_LISTINGS')
        if path and not dry_run:
            try:
                with open(path + '.new', 'w', encoding='utf-8') as stream:
                    json.dump({'listings': remember_listings(local_listings(), parsed), 'index':index}, stream)
                os.replace(path + '.new', path)
            except OSError as exc:
                print('Listing cache unavailable:', type(exc).__name__, file=sys.stderr)
        print(json.dumps({'checked': now_ts, 'parsed': len(parsed), 'stock': sum(r['inStock'] for r in parsed),
                          'missingVariants': missing, 'lowest': lowest,
                          'missingSites': sorted(set(TEST_REQUIRED_SITES + ('JioMart',)) - {r['site'] for r in parsed}),
                          'coverage': collections.Counter(':'.join((r['site'],r['model'],r['storage'])) for r in parsed),
                          'offers': collections.Counter(r['offerStatus'] for r in parsed),
                          'signatures': [h['sig'] for h in hits],
                          'title': title, 'body': body}, ensure_ascii=False))
        return
    if test_alert:
        for _ in range(3):
            if not missing_test_sites(parsed):
                break
            print(f"  [TEST] retrying, missing sites: {', '.join(missing_test_sites(parsed))}")
            time.sleep(20)
            parsed = collect_all_rows()

    direct = parsed
    now_ts = int(time.time())
    raw = os.environ.get('TRACKER_OBSERVATIONS')
    if raw and not test_alert:
        known = dict(load_state().get('index', {}))
        for seed in DIRECT_ITEMS:
            if seed['site'] in ('Amazon.in', 'Flipkart'):
                known[seed['site'] + ':' + seed['pid']] = [seed['model'], seed.get('storage','256GB'), seed['color']]
        extra = observations.supplement(raw, direct, now_ts, known, PRICE_BOUNDS)
        parsed = direct + extra
        if not json_mode:
            for site in observations.SITES:
                count = sum(r['site']==site for r in direct)
                local_rows = [r for r in extra if r['site']==site]
                age = f", age={now_ts-local_rows[0]['observedAt']}s" if local_rows else ''
                print(f'[source] {site}: direct={count}, local={len(local_rows)}{age}')
            if dry_run:
                # Simulate a full outage without mixing the replay into actual results.
                replay = observations.supplement(raw, [], now_ts, known, PRICE_BOUNDS)
                for site in observations.SITES:
                    recovered = [r for r in replay if r['site'] == site]
                    print(f"[fallback check] {site}: recoverable={len(recovered)} "
                          f"in_stock={sum(r['inStock'] for r in recovered)}")

    in_stock_rows = sorted([r for r in parsed if r["inStock"]], key=lambda r: (r["model"], r["eff"]))
    fk_ok = sum(1 for r in parsed if r["site"] == "Flipkart")
    sam_ok = sum(1 for r in parsed if r["site"] == "Samsung.com")
    vs_ok = sum(1 for r in parsed if r["site"] == "Vijay Sales")
    amz_parsed = sum(1 for r in parsed if r["site"] == "Amazon.in")
    amz_ok = sum(1 for r in parsed if r["site"] == "Amazon.in" and r["inStock"])
    croma_ok = sum(1 for r in parsed if r["site"] == "Croma")
    rd_ok = sum(1 for r in parsed if r["site"] == "Reliance Digital")
    jm_ok = sum(1 for r in parsed if r["site"] == "JioMart")

    if json_mode:
        hits_now = [r for r in in_stock_rows if not r.get('unknownFees') and meets_threshold(r["model"], r["eff"])]
        lowest_s26 = next((r for r in in_stock_rows if r["model"] == "S26 Ultra"), None)
        lowest_fold = next((r for r in in_stock_rows if r["model"] == "Z Fold8"), None)
        print(json.dumps({
            "ist": ist_str,
            "parsedCount": len(parsed),
            "inStockCount": len(in_stock_rows),
            "counts": {
                "Flipkart": fk_ok,
                "Samsung.com": sam_ok,
                "Vijay Sales": vs_ok,
                "Amazon.in": amz_parsed,
                "AmazonInStock": amz_ok,
                "Croma": croma_ok,
                "Reliance Digital": rd_ok,
                "JioMart": jm_ok,
            },
            "lowestS26": lowest_s26,
            "lowestFold8": lowest_fold,
            "hits": hits_now,
            "estimates": [r for r in in_stock_rows if packaging_estimate(r) and meets_threshold(r['model'], r['eff'])],
        }))
        return

    print(
        f"[{ist_str}] direct_parsed={len(direct)} combined={len(parsed)} in_stock={len(in_stock_rows)} "
        f"(Flipkart={fk_ok} Samsung={sam_ok} VijaySales={vs_ok} Amazon={amz_parsed}[in_stock={amz_ok}] "
        f"Croma={croma_ok} Reliance={rd_ok} JioMart={jm_ok})"
    )

    report_coverage(parsed)
    priced = selling_prices(parsed, now_ts)
    for row in parsed:
        print('[coverage]', row['key'], row['model'], row['storage'], row['color'], row['offerStatus'], len(row['offers']),
              'local' if 'observedAt' in row else 'direct')
    for model in ("S26 Ultra", "Z Fold8"):
        m_rows = [r for r in in_stock_rows if r["model"] == model]
        print(f"  [{model} < Rs. {fmt_inr(THRESHOLDS[model])}] in_stock={len(m_rows)}")
        for r in m_rows[:6]:
            s_tag = f" [{r['seller']}]" if r.get("seller") else ""
            o_tag = f", {r['offerDesc']}" if r.get("offerDesc") else ""
            if 'observedAt' in r:
                o_tag += ', local scan ' + datetime.datetime.fromtimestamp(r['observedAt'], IST).strftime('%H:%M IST')
            print(f"    {r['site']} {r['color']}{s_tag}: Rs. {fmt_inr(r['eff'])} eff (Listed Rs. {fmt_inr(r['listed'])}{o_tag})")

    if dry_run:
        candidates = select_hits(in_stock_rows, {}, now_ts, False)
        estimates = sum(map(packaging_estimate, candidates))
        print(f'below target before dedup: known fees={len(candidates) - estimates}, check fees={estimates}')
        print("DRY_RUN=true: skipping state write and notifications")
        return

    state = load_state()
    index, missing = coverage_index(state.get('index', {}), parsed)
    for key in missing:
        print('[MISS] previous variant', key, *index[key])
    old_state_json = json.dumps(state, sort_keys=True)
    buy_last = dict(state.get("buyZoneLastSent") or {})

    is_blind = len(in_stock_rows) < 3
    blind_runs = (int(state.get("blindRuns") or 0) + 1) if is_blind else 0
    if blind_runs >= 2 and not test_alert:
        print(f"Health note (silent): in_stock={len(in_stock_rows)} parsed={len(parsed)} blind_runs={blind_runs}")

    hits = select_hits(in_stock_rows, buy_last=buy_last, now_ts=now_ts, has_gmail=has_gmail)

    if test_alert:
        test_rows = pick_test_rows(in_stock_rows)
        if test_rows:
            print(f"  [TEST] alert covers sites: {', '.join(r['site'] for r in test_rows)}")
            hits = [{**r, "sig": "TEST", "needPush": True, "needEmail": has_gmail} for r in test_rows]
        else:
            send_ntfy(
                "[TEST] Direct Phone Tracker Ping",
                f"Test push OK at {ist_str} (parsed={len(parsed)}, in_stock=0).",
                priority="high",
            )

    last_prices = dict(state.get('sellingPricesSent') or {})
    selling_hits = [] if test_alert else select_selling_hits(priced, last_prices, has_gmail)
    for group, formatter, receipts in ((hits, format_alert, buy_last),
                                       (selling_hits, format_selling_alert, last_prices)):
        for channel, flag in [('push', 'needPush'), ('email', 'needEmail')]:
            pending = [h for h in group if h[flag]]
            while pending:
                # A prior delivery can finish after the local observation expires.
                send_time = int(time.time())
                pending = [h for h in pending if 'observedAt' not in h or observations.fresh(h['observedAt'], send_time)]
                if not pending:
                    break
                batch = pending[:]
                title, body = formatter(batch, ist_str)
                while channel == 'push' and len(batch) > 1 and len(body.encode()) > 3900:
                    batch.pop()
                    title, body = formatter(batch, ist_str)
                if test_alert:
                    title = f"[TEST] Alert check: {len(batch)} retailers"
                    body = '[TEST] ' + body
                sent = (send_ntfy(title, body, click_url=batch[0]['url'], priority='urgent')
                        if channel == 'push' else send_gmail(title, body))
                if sent and not test_alert:
                    for h in batch:
                        receipts[h['sig'] + '|' + channel] = h.get('sentPrice', now_ts)
                pending = pending[len(batch):]

    buy_last = {k: v for k, v in buy_last.items() if (now_ts - int(v or 0)) < 7 * 86400}

    new_state = {
        'index': index,
        'listings': remember_listings(state.get('listings', []), parsed),
        "seen": {},
        "buyZoneLastSent": buy_last,
        "blindRuns": blind_runs,
        "healthAlerted": False,
    }
    if last_prices:
        new_state['sellingPricesSent'] = last_prices
    if not test_alert and json.dumps(new_state, sort_keys=True) != old_state_json:
        save_state(new_state)
        print("State updated")
    else:
        print("State unchanged")


if __name__ == "__main__":
    main()
