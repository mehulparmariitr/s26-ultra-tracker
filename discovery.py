#!/usr/bin/env python3
"""Public retailer variant discovery for Flipkart, Amazon.in, and Vijay Sales.

Discovers all storage sizes (256 GB, 512 GB, 1 TB, etc.) and colours for new
Indian Samsung Galaxy S26 Ultra and standard Galaxy Z Fold8 listings via public
retailer product pages and search endpoints.

Interface:
    discover(items) -> list[dict]
Returns known items (preserved through failures) plus newly discovered items
deduplicated by (site, pid) in the exact shape of tracker.DIRECT_ITEMS:
    {"model", "site", "color", "pid", "url"}
"""
import concurrent.futures
import html as html_lib
import json
import re
import threading
import time
import urllib.parse
import urllib.request

try:
    from curl_cffi import requests as cffi_requests
except Exception:
    cffi_requests = None

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

TARGET_SITES = ("Flipkart", "Amazon.in", "Vijay Sales")
TARGET_MODELS = ("S26 Ultra", "Z Fold8")
TRANSIENT_HTTP_CODES = (0, 429, 500, 502, 503, 504)
DEFAULT_BUDGET_SEC = 45.0

FLIPKART_QUERIES = {
    "S26 Ultra": "Samsung Galaxy S26 Ultra 5G",
    "Z Fold8": "Samsung Galaxy Z Fold8 5G",
}

AMAZON_QUERIES = {
    "S26 Ultra": "Samsung Galaxy S26 Ultra 5G",
    "Z Fold8": "Samsung Galaxy Z Fold8",
}

_BAD_CONDITION_RE = re.compile(
    r"\b(used|renewed|refurbished|pre-owned|open\s*box|store\s+display|display\s+unit|demo\s+unit|second\s+hand)\b",
    re.I,
)
_ACCESSORY_RE = re.compile(
    r"\b(case|cover|tempered|glass|protector|screen\s*guard|charger|adapter|cable|"
    r"pouch|holster|bumper|skin|film|lens|stylus|s-?pen|holder|stand|mount|wallet|"
    r"folio|silicone|armor|magfit|ringke|spigen|power\s*bank|earbuds|watch)\b",
    re.I,
)
_STORAGE_RE = re.compile(
    r"\b(?:(128|256|512|1024)\s*[-\s]?GB|(1|2)\s*[-\s]?TB)\b",
    re.I,
)


def extract_storage(text: str) -> str:
    """Normalize storage capacity found in a title or slug to e.g. '256GB', '512GB', '1TB'."""
    if not text:
        return ""
    m = _STORAGE_RE.search(text)
    if not m:
        return ""
    if m.group(1):
        gb = int(m.group(1))
        return "1TB" if gb == 1024 else f"{gb}GB"
    tb = int(m.group(2))
    return f"{tb}TB"


def _has_disallowed_bundle(text: str) -> bool:
    if not text:
        return False
    cleaned = re.sub(r"\bwithout\s+samsung\s*care\+?\b", " ", text, flags=re.I)
    return bool(re.search(r"samsung\s*care", cleaned, re.I))


def matches_model_name(model: str, text: str) -> bool:
    """Check model identity, new condition, non-bundle, and non-accessory (ignoring capacity)."""
    if not text:
        return False
    t = re.sub(r"\s+", " ", html_lib.unescape(text)).strip()
    if _BAD_CONDITION_RE.search(t):
        return False
    if _has_disallowed_bundle(t):
        return False
    if _ACCESSORY_RE.search(t):
        return False
    if model == "S26 Ultra":
        return bool(re.search(r"\bS26\s+Ultra\b", t, re.I))
    if model == "Z Fold8":
        return bool(re.search(r"\bZ\s*Fold\s*8\b", t, re.I)) and not re.search(r"\bUltra\b", t, re.I)
    return False


def matches_model_any_storage(model: str, title: str) -> bool:
    """Verify new standard model in any valid storage size (256 GB, 512 GB, 1 TB, etc.)."""
    if not matches_model_name(model, title):
        return False
    return bool(extract_storage(title))


def _make_item(model: str, site: str, color: str, pid: str, url: str) -> dict:
    return {
        "model": model,
        "site": site,
        "color": re.sub(r"\s+", " ", (color or "")).strip() or pid,
        "pid": str(pid).strip(),
        "url": str(url).strip(),
    }


def _dedupe_key(site: str, pid: str) -> tuple:
    return (str(site).strip(), str(pid).strip().upper())


def _extract_flipkart_color_from_title(title: str) -> str:
    m = re.search(r"\(([^()]+)\)", title)
    if m:
        parts = [p.strip() for p in m.group(1).split(",") if p.strip()]
        if parts:
            cand = parts[0]
            if not _STORAGE_RE.search(cand) and not re.search(r"\b\d+\s*GB\s*RAM\b", cand, re.I):
                return cand
    return ""


def _extract_flipkart_color_from_slug(slug_path: str, model: str) -> str:
    slug = slug_path.split("/p/", 1)[0].strip("/").lower()
    if model == "S26 Ultra":
        m = re.search(r"s26-ultra(?:-\d+g)?(?:-[a-z0-9]+)?-(.+?)-(?:(?:128|256|512|1024)-gb|(?:1|2)-tb)\b", slug)
        # Prefer direct strip after s26-ultra(-5g)?(-snapdragon)?-
        m2 = re.search(r"s26-ultra(?:-5g)?(?:-snapdragon)?-(.+?)-(?:(?:128|256|512|1024)-gb|(?:1|2)-tb)\b", slug)
        m = m2 or m
    else:
        m = re.search(r"z-fold-?8(?:-5g)?(?:-snapdragon)?-(.+?)-(?:(?:128|256|512|1024)-gb|(?:1|2)-tb)\b", slug)
    if not m:
        return ""
    raw = m.group(1).strip("-")
    if not raw:
        return ""
    return " ".join(w.capitalize() for w in raw.split("-") if w)


def _canonical_flipkart_url(path: str, pid: str) -> str:
    unescaped = html_lib.unescape(path or "").strip()
    if not unescaped:
        return f"https://www.flipkart.com/samsung/p/itm?pid={pid}"
    if unescaped.startswith("http://") or unescaped.startswith("https://"):
        parsed = urllib.parse.urlparse(unescaped)
        clean_path = parsed.path
    else:
        clean_path = unescaped.split("?", 1)[0]
    if not clean_path.startswith("/"):
        clean_path = "/" + clean_path
    return f"https://www.flipkart.com{clean_path}?pid={pid}"


def _slug_to_text(path: str) -> str:
    slug = path.split("/p/", 1)[0].strip("/")
    return re.sub(r"[-_]+", " ", slug)


def parse_flipkart_search_html(html: str, model: str) -> list:
    """Parse Flipkart search HTML (__INITIAL_STATE__ + anchor links) for matching variants."""
    if not html:
        return []
    out = []
    seen = set()

    m_state = re.search(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\});\s*</script>", html, re.S)
    if m_state:
        try:
            state = json.loads(m_state.group(1))
        except Exception:
            state = {}
        page_data = ((state.get("pageDataV4") or {}).get("page") or {}).get("data") or {}
        for slots in page_data.values():
            if not isinstance(slots, list):
                continue
            for slot in slots:
                if not isinstance(slot, dict):
                    continue
                prods = ((slot.get("widget") or {}).get("data") or {}).get("products") or []
                for p in prods:
                    val = ((p.get("productInfo") or {}).get("value") or {}) if isinstance(p, dict) else {}
                    pid = str(val.get("id") or "").strip()
                    title = str((val.get("titles") or {}).get("title") or "").strip()
                    base_url = str(val.get("baseUrl") or "").strip()
                    if not pid or pid in seen or not matches_model_any_storage(model, title):
                        continue
                    color = _extract_flipkart_color_from_title(title) or _extract_flipkart_color_from_slug(base_url, model) or pid
                    seen.add(pid)
                    out.append(_make_item(model, "Flipkart", color, pid, _canonical_flipkart_url(base_url, pid)))

    # Supplement / fallback with anchor links in search HTML
    for item in parse_flipkart_pdp_variants(html, model):
        if item["pid"] not in seen:
            seen.add(item["pid"])
            out.append(item)

    return out


def parse_flipkart_pdp_variants(html: str, model: str) -> list:
    """Extract sibling storage/colour variant links from a Flipkart PDP or search HTML."""
    if not html:
        return []
    out = []
    seen = set()
    for m in re.finditer(r'href="(/[^"]*/p/itm[^"]*?pid=(MOB[A-Z0-9]{13})[^"]*)"', html):
        raw_href = html_lib.unescape(m.group(1))
        pid = m.group(2).strip()
        if pid in seen:
            continue
        slug_text = _slug_to_text(raw_href)
        if not matches_model_any_storage(model, slug_text):
            continue
        color = _extract_flipkart_color_from_slug(raw_href, model) or pid
        seen.add(pid)
        out.append(_make_item(model, "Flipkart", color, pid, _canonical_flipkart_url(raw_href, pid)))
    return out


def _extract_balanced_json(text: str, start_idx: int):
    """Extract a balanced JSON object or array starting at start_idx."""
    if start_idx < 0 or start_idx >= len(text):
        return None
    open_ch = text[start_idx]
    close_ch = "}" if open_ch == "{" else ("]" if open_ch == "[" else "")
    if not close_ch:
        return None
    depth = 0
    in_str = False
    escape = False
    for i in range(start_idx, len(text)):
        ch = text[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start_idx : i + 1])
                except Exception:
                    return None
    return None


def _find_json_field(html: str, key: str):
    for m in re.finditer(rf'"{re.escape(key)}"\s*:\s*([\{{\[])', html):
        parsed = _extract_balanced_json(html, m.start(1))
        if parsed is not None:
            return parsed
    return None


def _extract_amazon_color_from_title(title: str) -> str:
    for m in re.finditer(r"\(([^()]+)\)", title):
        parts = [p.strip() for p in m.group(1).split(",") if p.strip()]
        if not parts:
            continue
        first = parts[0]
        if not _STORAGE_RE.search(first) and not re.search(r"\b\d+\s*GB\s*RAM\b", first, re.I):
            return first
    return ""


def parse_amazon_pdp_variants(html: str, model: str) -> list:
    """Parse Amazon.in PDP twister dimensionValuesDisplayData for matching variants."""
    if not html:
        return []
    title_m = re.search(r'id="productTitle"[^>]*>([^<]+)<', html)
    title = re.sub(r"\s+", " ", html_lib.unescape(title_m.group(1))).strip() if title_m else ""
    if not matches_model_name(model, title):
        return []

    dims = _find_json_field(html, "dimensions")
    dvdd = _find_json_field(html, "dimensionValuesDisplayData")
    if not isinstance(dims, list) or not isinstance(dvdd, dict):
        return []

    dim_names = [str(d).strip().lower() for d in dims]
    out = []
    seen = set()
    for asin, vals in dvdd.items():
        asin_s = str(asin or "").strip()
        if not re.fullmatch(r"B0[A-Z0-9]{8}", asin_s) or asin_s in seen:
            continue
        if not isinstance(vals, list):
            continue
        val_strs = [html_lib.unescape(str(v or "")).strip() for v in vals]
        joined = " ".join(val_strs)
        if _BAD_CONDITION_RE.search(joined) or _has_disallowed_bundle(joined) or _ACCESSORY_RE.search(joined):
            continue
        dim_map = dict(zip(dim_names, val_strs))
        size_val = dim_map.get("size_name", "") or joined
        if not extract_storage(size_val):
            continue
        color = dim_map.get("color_name", "").strip()
        if not color:
            for k, v in dim_map.items():
                if "color" in k and v:
                    color = v
                    break
        seen.add(asin_s)
        out.append(_make_item(model, "Amazon.in", color or asin_s, asin_s, f"https://www.amazon.in/dp/{asin_s}"))
    return out


def _extract_amazon_balanced_div(html: str, start: int) -> str:
    depth = 0
    for tm in re.finditer(r"<(/?)div\b", html[start:], re.I):
        depth += -1 if tm.group(1) == "/" else 1
        if depth == 0:
            end_gt = html.find(">", start + tm.end())
            return html[start : (end_gt + 1 if end_gt >= 0 else start + tm.end())]
    return ""


def amazon_search_url(query):
    return f"https://www.amazon.in/s?k={urllib.parse.quote_plus(query)}&rh=p_n_availability%3A1318485031"


def amazon_search_cards(html):
    """Keep the title and availability within the same complete Amazon result."""
    card_pat = re.compile(
        r'<div\b(?=[^>]*\bdata-asin="(B0[A-Z0-9]{8})")(?=[^>]*\bdata-component-type="s-search-result")[^>]*>',
        re.I,
    )
    for m in card_pat.finditer(html or ''):
        asin = m.group(1).upper()
        part = _extract_amazon_balanced_div(html, m.start())
        if not part or card_pat.search(part, 1):
            continue
        aria_matches = re.findall(r'<h2[^>]*aria-label="([^"]+)"', part, re.I)
        if aria_matches:
            title = html_lib.unescape(aria_matches[0])
        else:
            h2s = [
                re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_lib.unescape(x))).strip()
                for x in re.findall(r"<h2[^>]*>([\s\S]*?)</h2>", part, re.I)
            ]
            title = max(h2s, key=len) if h2s else ""
        yield asin, re.sub(r"\s+", " ", title).strip(), part


def parse_amazon_search_html(html: str, model: str) -> list:
    """Parse Amazon.in search result cards for matching ASINs across all storage sizes."""
    out = []
    seen = set()
    for asin, title, _ in amazon_search_cards(html):
        if asin in seen or not matches_model_any_storage(model, title):
            continue
        color = _extract_amazon_color_from_title(title) or asin
        seen.add(asin)
        out.append(_make_item(model, "Amazon.in", color, asin, f"https://www.amazon.in/dp/{asin}"))
    return out


def _slugify_vijaysales(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _extract_vijaysales_color(name: str) -> str:
    if "|" in name:
        tail = name.rsplit("|", 1)[-1].strip()
        if tail and not _STORAGE_RE.search(tail):
            return tail
    return ""


def parse_vijaysales_pdp_variants(html: str, model: str, fallback_parent_sku: str = "") -> list:
    """Parse Vijay Sales PDP data-variants JSON for all storage sizes and colours."""
    if not html:
        return []
    m_parent = re.search(r'data-parent-sku="([^"]+)"', html)
    parent_sku = (m_parent.group(1).strip() if m_parent else "") or fallback_parent_sku.strip()
    m_vars = re.search(r'data-variants="([^"]+)"', html)
    if not m_vars:
        return []
    try:
        variants = json.loads(html_lib.unescape(m_vars.group(1)))
    except Exception:
        return []
    if not isinstance(variants, list):
        return []

    out = []
    seen = set()
    for v in variants:
        if not isinstance(v, dict):
            continue
        sku = str(v.get("sku") or "").strip()
        name = re.sub(r"\s+", " ", html_lib.unescape(str(v.get("name") or ""))).strip()
        if not sku or sku in seen or not matches_model_any_storage(model, name):
            continue
        color = _extract_vijaysales_color(name) or sku
        slug = _slugify_vijaysales(name)
        if parent_sku:
            url = f"https://www.vijaysales.com/p/{parent_sku}/{sku}/{slug}"
        else:
            url = f"https://www.vijaysales.com/p/{sku}/{slug}"
        seen.add(sku)
        out.append(_make_item(model, "Vijay Sales", color, sku, url))
    return out


def _make_session_fetcher(sess):
    def _fetch(url: str, headers: dict = None, timeout: int = 16):
        hdrs = {"Accept-Language": "en-IN,en;q=0.9"}
        if headers:
            hdrs.update(headers)
        if sess is not None:
            try:
                r = sess.get(url, headers=hdrs, timeout=timeout)
                return r.status_code, r.text, ""
            except Exception as e:
                return 0, "", str(e)[:80]
        hdrs.setdefault("User-Agent", UA)
        req = urllib.request.Request(url, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace"), ""
        except urllib.error.HTTPError as e:
            return e.code, "", str(e)[:80]
        except Exception as e:
            return 0, "", str(e)[:80]

    return _fetch


class _DiscoveryBudget:
    def __init__(self, deadline: float, clock=time.monotonic):
        self.deadline = deadline
        self.clock = clock
        self._lock = threading.Lock()
        self.skipped = []

    def remaining(self) -> float:
        return self.deadline - self.clock()

    def expired(self) -> bool:
        return self.remaining() <= 0

    def record_skip(self, site: str, url: str) -> None:
        with self._lock:
            self.skipped.append((site, url))


def _fetch_with_retry(
    fetch_fn,
    url: str,
    headers: dict = None,
    timeout: int = 16,
    attempts: int = 2,
    sleep_fn=time.sleep,
    budget: _DiscoveryBudget = None,
    site: str = "",
):
    last_code, last_body, last_err = 0, "", "unrun"
    for attempt in range(max(1, attempts)):
        if budget is not None and budget.expired():
            budget.record_skip(site, url)
            return 0, "", "budget_exhausted"
        if attempt > 0:
            wait = 1.2 * attempt
            if budget is not None and budget.remaining() <= wait:
                budget.record_skip(site, url)
                return 0, "", "budget_exhausted"
            sleep_fn(wait)
            if budget is not None and budget.expired():
                budget.record_skip(site, url)
                return 0, "", "budget_exhausted"
        req_timeout = timeout
        if budget is not None:
            rem = budget.remaining()
            if rem <= 0:
                budget.record_skip(site, url)
                return 0, "", "budget_exhausted"
            req_timeout = min(timeout, max(1, int(rem)))
        try:
            code, body, err = fetch_fn(url, headers=headers, timeout=req_timeout)
        except Exception as e:
            code, body, err = 0, "", str(e)[:80]
        last_code, last_body, last_err = code, body, err
        if code == 200 and body:
            return code, body, err
        if code not in TRANSIENT_HTTP_CODES:
            break
    return last_code, last_body, last_err


def _discover_flipkart(known_items: list, fetch_fn, sleep_fn, budget: _DiscoveryBudget) -> list:
    discovered = []
    seen_pids = set()

    def _add(rows):
        for r in rows:
            k = r["pid"].upper()
            if k not in seen_pids:
                seen_pids.add(k)
                discovered.append(r)

    # 1. Public search pages per model
    for model, query in FLIPKART_QUERIES.items():
        url = f"https://www.flipkart.com/search?q={urllib.parse.quote_plus(query)}"
        code, body, _ = _fetch_with_retry(
            fetch_fn, url, timeout=16, sleep_fn=sleep_fn, budget=budget, site="Flipkart"
        )
        if code == 200 and body:
            _add(parse_flipkart_search_html(body, model))

    # 2. PDP variant swatches for known Flipkart seeds + one seed per newly found itm group
    seeds = []
    seen_seed_urls = set()
    seen_itm_groups = set()
    for it in known_items:
        if it.get("site") == "Flipkart" and it.get("url"):
            u = it["url"]
            if u not in seen_seed_urls:
                seen_seed_urls.add(u)
                seeds.append((it["model"], u))
                m_itm = re.search(r"/p/(itm[a-z0-9]+)", u, re.I)
                if m_itm:
                    seen_itm_groups.add((it["model"], m_itm.group(1).lower()))

    for r in list(discovered):
        m_itm = re.search(r"/p/(itm[a-z0-9]+)", r["url"], re.I)
        grp = (r["model"], m_itm.group(1).lower()) if m_itm else None
        if grp and grp not in seen_itm_groups and r["url"] not in seen_seed_urls:
            seen_itm_groups.add(grp)
            seen_seed_urls.add(r["url"])
            seeds.append((r["model"], r["url"]))

    def _fetch_seed(pair):
        model, url = pair
        code, body, _ = _fetch_with_retry(
            fetch_fn, url, timeout=16, sleep_fn=sleep_fn, budget=budget, site="Flipkart"
        )
        if code == 200 and body:
            return parse_flipkart_pdp_variants(body, model)
        return []

    if seeds:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            for rows in ex.map(_fetch_seed, seeds[:12]):
                _add(rows)

    return discovered


def _discover_amazon(known_items: list, fetch_fn, sleep_fn, budget: _DiscoveryBudget) -> list:
    discovered = []
    seen_asins = set()
    amz_hdrs = {"Referer": "https://www.amazon.in/"}

    def _add(rows):
        for r in rows:
            k = r["pid"].upper()
            if k not in seen_asins:
                seen_asins.add(k)
                discovered.append(r)

    def _pace():
        if budget is not None and budget.remaining() <= 0.8:
            return
        sleep_fn(0.8)

    # Warm cookies once
    _fetch_with_retry(
        fetch_fn,
        "https://www.amazon.in/",
        timeout=14,
        attempts=1,
        sleep_fn=sleep_fn,
        budget=budget,
        site="Amazon.in",
    )

    first_req = True
    for model in TARGET_MODELS:
        # 1. PDP twister variants from up to 2 representative known Amazon items
        model_known = [
            it for it in known_items
            if it.get("site") == "Amazon.in" and it.get("model") == model and it.get("url")
        ]
        pdp_checked = 0
        twister_seen = set()
        for it in model_known:
            if pdp_checked >= 2:
                break
            if pdp_checked > 0 and str(it.get("pid") or "").upper() in twister_seen:
                continue
            if not first_req:
                _pace()
            first_req = False
            code, body, _ = _fetch_with_retry(
                fetch_fn,
                it["url"],
                headers=amz_hdrs,
                timeout=16,
                sleep_fn=sleep_fn,
                budget=budget,
                site="Amazon.in",
            )
            pdp_checked += 1
            if code == 200 and body:
                rows = parse_amazon_pdp_variants(body, model)
                _add(rows)
                twister_seen.update(r["pid"].upper() for r in rows)

        # 2. Direct public Amazon.in search page for standalone or additional ASINs
        query = AMAZON_QUERIES.get(model)
        if query:
            if not first_req:
                _pace()
            first_req = False
            s_url = amazon_search_url(query)
            code, body, _ = _fetch_with_retry(
                fetch_fn,
                s_url,
                headers=amz_hdrs,
                timeout=16,
                sleep_fn=sleep_fn,
                budget=budget,
                site="Amazon.in",
            )
            if code == 200 and body:
                search_rows = parse_amazon_search_html(body, model)
                _add(search_rows)
                extra = [r for r in search_rows if r["pid"].upper() not in twister_seen]
                if extra and pdp_checked < 2:
                    _pace()
                    code2, body2, _ = _fetch_with_retry(
                        fetch_fn,
                        extra[0]["url"],
                        headers=amz_hdrs,
                        timeout=16,
                        sleep_fn=sleep_fn,
                        budget=budget,
                        site="Amazon.in",
                    )
                    if code2 == 200 and body2:
                        _add(parse_amazon_pdp_variants(body2, model))

    return discovered


def _discover_vijaysales(known_items: list, fetch_fn, sleep_fn, budget: _DiscoveryBudget) -> list:
    discovered = []
    seen_skus = set()

    def _add(rows):
        for r in rows:
            k = r["pid"].upper()
            if k not in seen_skus:
                seen_skus.add(k)
                discovered.append(r)

    # Direct retailer PDP discovery only: one seed per unique (model, parent_sku)
    seen_parents = set()
    for it in known_items:
        if it.get("site") != "Vijay Sales" or not it.get("url"):
            continue
        m_par = re.search(r"/p/(P\d+)/", it["url"])
        parent_sku = m_par.group(1) if m_par else it.get("pid", "")
        key = (it.get("model"), parent_sku)
        if key in seen_parents:
            continue
        seen_parents.add(key)
        code, body, _ = _fetch_with_retry(
            fetch_fn, it["url"], timeout=16, sleep_fn=sleep_fn, budget=budget, site="Vijay Sales"
        )
        if code == 200 and body:
            _add(
                parse_vijaysales_pdp_variants(
                    body,
                    it["model"],
                    fallback_parent_sku=parent_sku if parent_sku.startswith("P") else "",
                )
            )

    return discovered


def discover(
    items: list,
    fetcher=None,
    sleep_fn=time.sleep,
    budget_sec: float = DEFAULT_BUDGET_SEC,
    clock=time.monotonic,
) -> list:
    """Discover all storage sizes and colours for Flipkart, Amazon.in, and Vijay Sales.

    Returns a new list containing all known items (verbatim copies) followed by
    newly discovered items deduplicated by (site, pid) with the same dict shape
    as tracker.DIRECT_ITEMS. Known items are always preserved through failures
    and wall-time budget exhaustion (default 45s monotonic deadline).
    """
    known_copy = [dict(it) for it in (items or [])]
    seen_keys = {_dedupe_key(it.get("site", ""), it.get("pid", "")) for it in known_copy}
    budget = _DiscoveryBudget(deadline=clock() + float(budget_sec), clock=clock)

    def _run_site(site_fn):
        sess = None
        try:
            if fetcher is not None:
                fn = fetcher
            else:
                sess = cffi_requests.Session(impersonate="chrome") if cffi_requests is not None else None
                fn = _make_session_fetcher(sess)
            return site_fn(known_copy, fn, sleep_fn, budget)
        except Exception:
            return []
        finally:
            if sess is not None:
                try:
                    sess.close()
                except Exception:
                    pass

    site_fns = (_discover_flipkart, _discover_amazon, _discover_vijaysales)
    all_found = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(_run_site, fn) for fn in site_fns]
        for fut in futs:
            try:
                all_found.extend(fut.result() or [])
            except Exception:
                pass

    if budget.skipped:
        by_site = {}
        for s, _ in budget.skipped:
            label = s or "unknown"
            by_site[label] = by_site.get(label, 0) + 1
        summary = ", ".join(f"{k}={v}" for k, v in sorted(by_site.items()))
        print(
            f"  [DISCOVERY] budget exhausted ({budget_sec:.0f}s): "
            f"skipped {len(budget.skipped)} request(s) ({summary})"
        )

    result = list(known_copy)
    for item in all_found:
        k = _dedupe_key(item.get("site", ""), item.get("pid", ""))
        if not k[0] or not k[1] or k in seen_keys:
            continue
        seen_keys.add(k)
        result.append(item)

    return result
