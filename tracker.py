#!/usr/bin/env python3
"""24/7 Samsung Galaxy S26 Ultra 5G (12GB/256GB) deal tracker (India).
Runs every 15 min on GitHub Actions; sends iPhone push (ntfy.sh) + optional personal Gmail SMTP.
Alert rules:
  - Alert threshold: strictly effective < Rs. 1,10,000 (immediate alert; repeats every ~1 hour if same deal persists).
"""
import concurrent.futures
import datetime
import json
import os
import re
import smtplib
import ssl
import subprocess
import time
import urllib.parse
import urllib.request
from email.message import EmailMessage

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

ITEMS = [
    {"site": "Flipkart", "pos": 2, "color": "Black", "pid": "MOBHKGAPRHSYRRH4", "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g/p/itm?pid=MOBHKGAPRHSYRRH4"},
    {"site": "Flipkart", "pos": 2, "color": "Cobalt Violet", "pid": "MOBHKGAPUXRHVXHZ", "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g/p/itm?pid=MOBHKGAPUXRHVXHZ"},
    {"site": "Flipkart", "pos": 2, "color": "White", "pid": "MOBHKGAPAUFFEHR5", "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g/p/itm?pid=MOBHKGAPAUFFEHR5"},
    {"site": "Flipkart", "pos": 2, "color": "Sky Blue", "pid": "MOBHKGAPUGH5KGWK", "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g/p/itm?pid=MOBHKGAPUGH5KGWK"},
    {"site": "Flipkart", "pos": 2, "color": "Silver Shadow", "pid": "MOBHZ7T3MPKXGDXJ", "url": "https://www.flipkart.com/samsung-galaxy-s26-ultra-5g/p/itm?pid=MOBHZ7T3MPKXGDXJ"},
    {"site": "Amazon.in", "pos": 63, "color": "Black", "pid": "B0GL8FNY5G", "url": "https://www.amazon.in/dp/B0GL8FNY5G"},
    {"site": "Amazon.in", "pos": 63, "color": "Cobalt Violet", "pid": "B0GL8G49LV", "url": "https://www.amazon.in/dp/B0GL8G49LV"},
    {"site": "Amazon.in", "pos": 63, "color": "Sky Blue", "pid": "B0GL85WGTZ", "url": "https://www.amazon.in/dp/B0GL85WGTZ"},
    {"site": "Amazon.in", "pos": 63, "color": "White", "pid": "B0GL8H5TY1", "url": "https://www.amazon.in/dp/B0GL8H5TY1"},
    {"site": "Croma", "pos": 71, "color": "Black", "pid": "321494", "url": "https://www.croma.com/samsung-galaxy-s26-ultra-5g-12gb-ram-256gb-black-/p/321494"},
    {"site": "Croma", "pos": 71, "color": "Cobalt Violet", "pid": "321497", "url": "https://www.croma.com/samsung-galaxy-s26-ultra-5g-12gb-ram-256gb-cobalt-violet-/p/321497"},
    {"site": "Reliance Digital", "pos": 6607, "color": "Black", "pid": "samsung-galaxy-s26-ultra-5g-256-gb-12-gb-ram-with-built-in-privacy-display-ai-phone-photo-assist-creative-studio-5000-mah-battery-black-mobile-phone-mm3con-9959781", "url": "https://www.reliancedigital.in/product/samsung-galaxy-s26-ultra-5g-256-gb-12-gb-ram-with-built-in-privacy-display-ai-phone-photo-assist-creative-studio-5000-mah-battery-black-mobile-phone-mm3con-9959781"},
    {"site": "Reliance Digital", "pos": 6607, "color": "Sky Blue", "pid": "samsung-galaxy-s26-ultra-5g-256-gb-12-gb-ram-with-built-in-privacy-display-ai-phone-photo-assist-creative-studio-5000-mah-battery-sky-blue-mobile-phone-mm3con-9959784", "url": "https://www.reliancedigital.in/product/samsung-galaxy-s26-ultra-5g-256-gb-12-gb-ram-with-built-in-privacy-display-ai-phone-photo-assist-creative-studio-5000-mah-battery-sky-blue-mobile-phone-mm3con-9959784"},
    {"site": "Samsung.com", "pos": 4544, "color": "Black", "pid": "/in/smartphones/galaxy-s26-ultra/?SM-S948BZKBINS", "url": "https://www.samsung.com/in/smartphones/galaxy-s26-ultra/buy/?modelCode=SM-S948BZKBINS"},
    {"site": "Samsung.com", "pos": 4544, "color": "White", "pid": "/in/smartphones/galaxy-s26-ultra/?SM-S948BZWBINS", "url": "https://www.samsung.com/in/smartphones/galaxy-s26-ultra/buy/?modelCode=SM-S948BZWBINS"},
]

STATE_FILE = "state.json"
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


def curl_get(url: str, accept: str = "text/html,application/xhtml+xml,*/*;q=0.8", timeout: int = 12):
    cmd = [
        "curl", "-sSL", "--compressed", "--max-time", str(timeout),
        "-A", UA,
        "-H", f"Accept: {accept}",
        "-H", "Accept-Language: en-IN,en;q=0.9",
        "-w", "\n__HTTP_CODE__%{http_code}",
        url,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return 0, "", f"curl_rc={res.returncode}"
    body, _, code_s = res.stdout.rpartition("\n__HTTP_CODE__")
    try:
        code = int(code_s.strip())
    except Exception:
        code = 0
    return code, body, ""


def http_json(url: str, timeout: int = 12):
    code, body, err = curl_get(url, accept="application/json,*/*;q=0.8", timeout=timeout)
    if code == 200 and body:
        try:
            return json.loads(body), code, ""
        except Exception as e:
            return {}, code, f"json_err={e}"
    return {}, code, err or f"http={code}"


def parse_iso(s: str):
    if not s:
        return None
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def is_active(offer: dict, now_dt: datetime.datetime) -> bool:
    if offer.get("showOffer") is False:
        return False
    drs = offer.get("date_ranges") or []
    if not drs:
        return offer.get("isActiveCurrently") is True
    for r in drs:
        s = parse_iso(r.get("start"))
        e = parse_iso(r.get("end"))
        if s and e and s <= now_dt < e:
            return True
    return False


def calc_disc(offer: dict, price: float) -> float:
    if not offer or price <= 0:
        return 0.0
    min_th = float(offer.get("min_threshold") or 0)
    if min_th > 0 and price < min_th:
        return 0.0
    disc = float(offer.get("discount") or 0)
    max_lim = float(offer.get("max_discount_limit") or 0)
    title = str(offer.get("title") or "")
    dvt = offer.get("discount_value_type")
    is_pct = (dvt == 1) or (dvt == 0 and 0 < disc <= 100 and max_lim > 0 and "%" in title)
    out = 0.0
    if is_pct:
        out = (price * disc) / 100.0
        if max_lim > 0:
            out = min(out, max_lim)
    elif dvt == 0:
        out = disc
    return out if (0 < out <= 30000) else 0.0


def fetch_flipkart_live(url: str) -> dict:
    last = {"ok": False, "liveListed": 0, "seller": "", "fkBankPrice": 0, "inStock": False, "diag": "unrun"}
    for attempt in range(2):
        if attempt > 0:
            time.sleep(2.5)
        res = _fetch_flipkart_once(url)
        last = res
        if res["ok"]:
            return res
    return last


def _fetch_flipkart_once(url: str) -> dict:
    code, html, err = curl_get(url, timeout=14)
    if code != 200 or not html:
        return {"ok": False, "liveListed": 0, "seller": "", "fkBankPrice": 0, "inStock": False, "diag": f"fk_http={code} {err}"}
    prices = [int(m.replace(",", "")) for m in re.findall(r'"text":"₹([0-9,]+)"', html)]
    prices = [n for n in prices if 80000 <= n <= 200000]

    ld_price = 0
    ld_in_stock = None
    ld_m = re.search(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I)
    if ld_m:
        try:
            ld = json.loads(ld_m.group(1))
            prod = next((x for x in ld if isinstance(x, dict) and x.get("@type") == "Product"), None) if isinstance(ld, list) else ld
            if isinstance(prod, dict):
                offers = prod.get("offers") or {}
                p = int(float(offers.get("price") or 0))
                if 80000 <= p <= 200000:
                    ld_price = p
                avail = str(offers.get("availability") or "")
                if "InStock" in avail:
                    ld_in_stock = True
                elif "OutOfStock" in avail:
                    ld_in_stock = False
        except Exception:
            pass

    cands = [p for p in [prices[0] if prices else 0, ld_price] if 80000 <= p <= 200000]
    live_listed = min(cands) if cands else 0
    seller_m = re.search(r'"text":"Seller:\s*([^"]+)"', html)
    seller = seller_m.group(1) if seller_m else ""

    bank_raw = []
    for pat in [
        r'"text":"with Bank offer(?:\s*\+\s*more)?"[\s\S]{0,400}?"text":"₹([0-9,]+)"',
        r'"text":"Buy at ₹([0-9,]+)"',
        r'"text":"Lowest price for you"[\s\S]{0,300}?"text":"₹([0-9,]+)"',
    ]:
        bm = re.search(pat, html)
        if bm:
            val = int(bm.group(1).replace(",", ""))
            if 80000 <= val < live_listed and (live_listed - val) <= 30000:
                bank_raw.append(val)
    fk_bank_price = min(bank_raw) if bank_raw else 0

    has_buy = bool(re.search(r'"text":"Buy now"|"text":"Buy with EMI"|"text":"Add to cart"', html, re.I))
    has_notify = bool(re.search(r'"text":"Notify Me"|"text":"Currently out of stock"|"text":"Sold Out"', html, re.I))
    in_stock = False if has_notify else (True if has_buy else bool(ld_in_stock))
    diag = f"fk_http={code} len={len(html)} prices={len(prices)} ld={ld_price}" if live_listed < 80000 else "ok"
    return {
        "ok": live_listed >= 80000,
        "liveListed": live_listed,
        "seller": seller,
        "fkBankPrice": fk_bank_price,
        "inStock": in_stock,
        "diag": diag,
    }


def check_item(it: dict, now_dt: datetime.datetime):
    pos = it["pos"]
    pid_enc = urllib.parse.quote(it["pid"], safe="")
    listed = 0
    in_stock = False
    seller = ""
    fk_live = None
    fk_direct_ok = False
    diag = ""

    off_url = f"https://search-new.bitbns.com/buyhatke/offers/getPidOffers?pos={pos}&pid={pid_enc}"
    pd_url = f"https://buyhatke.com/api/productData?pos={pos}&pid={pid_enc}"

    if pos == 2:
        fk_live = fetch_flipkart_live(it["url"])
        off_res, _, _ = http_json(off_url)
        if fk_live["ok"]:
            fk_direct_ok = True
            listed = fk_live["liveListed"]
            seller = fk_live["seller"]
            in_stock = fk_live["inStock"]
        else:
            diag = fk_live.get("diag", "")
            pd_res, pd_code, pd_err = http_json(pd_url)
            pd = pd_res.get("data") or {}
            listed = float(pd.get("cur_price") or 0)
            in_stock = (pd.get("inStock") != 0) and (pd.get("oos") != 1)
            if not listed:
                diag += f" | bh_pd={pd_code} {pd_err}"
    else:
        pd_res, pd_code, pd_err = http_json(pd_url)
        off_res, _, _ = http_json(off_url)
        pd = pd_res.get("data") or {}
        listed = float(pd.get("cur_price") or 0)
        in_stock = (pd.get("inStock") != 0) and (pd.get("oos") != 1)
        if not listed:
            diag = f"bh_pd={pd_code} {pd_err}"

    if not listed or listed < 80000 or (listed % 1 != 0):
        print(f"  [MISS] {it['site']} {it['color']}: {diag}")
        return None
    listed = int(listed)

    offers = [o for o in (off_res.get("offers") or []) if is_active(o, now_dt)]
    best_bank, best_bank_title = 0.0, ""
    best_coupon, best_coupon_title = 0.0, ""
    for o in offers:
        title = str(o.get("title") or "")
        if o.get("is_bank") == 1:
            d = calc_disc(o, listed)
            if d > best_bank:
                best_bank, best_bank_title = d, title
        elif pos == 63 and re.search(r"coupon", title, re.I):
            d = calc_disc(o, listed)
            if d > best_coupon:
                best_coupon, best_coupon_title = d, title

    if pos == 63:
        prime5 = round((listed - best_coupon) * 0.05)
        if prime5 > best_bank:
            best_bank, best_bank_title = float(prime5), "Amazon Pay ICICI 5% Prime"

    if pos == 2 and fk_live and fk_live["ok"] and 80000 <= fk_live["fkBankPrice"] < listed:
        live_fk_disc = listed - fk_live["fkBankPrice"]
        if live_fk_disc <= 30000:
            best_bank, best_bank_title = float(live_fk_disc), "Flipkart live Bank offer"

    total_disc = round(best_bank + best_coupon)
    parts = []
    if best_coupon > 0:
        parts.append(f"-Rs. {fmt_inr(round(best_coupon))} {best_coupon_title}")
    if best_bank > 0:
        parts.append(f"-Rs. {fmt_inr(round(best_bank))} {best_bank_title}")
    eff = listed - total_disc

    return {
        **it,
        "key": f"{pos}:{it['pid']}",
        "fkDirectOk": fk_direct_ok,
        "inStock": in_stock,
        "listed": listed,
        "seller": seller,
        "totalDisc": total_disc,
        "offerDesc": " + ".join(parts),
        "eff": eff,
    }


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


def main() -> None:
    now_ts = int(time.time())
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    ist_str = now_dt.astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")
    test_alert = os.environ.get("TEST_ALERT", "").lower() == "true"
    has_gmail = bool(os.environ.get("GMAIL_APP_PASSWORD", "").strip())

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        raw = list(ex.map(lambda it: check_item(it, now_dt), ITEMS))

    parsed = [r for r in raw if r]
    fk_direct_count = sum(1 for r in parsed if r["fkDirectOk"])
    in_stock_rows = sorted([r for r in parsed if r["inStock"]], key=lambda r: r["eff"])
    lowest = in_stock_rows[0] if in_stock_rows else None

    print(f"[{ist_str}] parsed={len(parsed)}/15 fk_direct={fk_direct_count}/5 in_stock={len(in_stock_rows)}")
    for r in in_stock_rows[:6]:
        seller_tag = f" [{r['seller']}]" if r["seller"] else ""
        print(f"  {r['site']} {r['color']}{seller_tag}: Rs. {fmt_inr(r['eff'])} eff (Listed Rs. {fmt_inr(r['listed'])}, {r['offerDesc']})")

    state = load_state()
    old_state_json = json.dumps(state, sort_keys=True)
    seen = dict(state.get("seen") or {})
    buy_last = dict(state.get("buyZoneLastSent") or {})

    is_blind = len(parsed) < 3
    blind_runs = (int(state.get("blindRuns") or 0) + 1) if is_blind else 0
    health_alerted = bool(state.get("healthAlerted")) if is_blind else False

    if blind_runs >= 2 and not health_alerted and not test_alert:
        w_title = "S26 Ultra Cloud Tracker Health Warning"
        w_body = f"Parsed only {len(parsed)}/15 SKUs (Flipkart direct: {fk_direct_count}/5) at {ist_str}."
        n_ok = send_ntfy(w_title, w_body, priority="default")
        g_ok = send_gmail(w_title, w_body)
        health_alerted = bool(n_ok or g_ok)

    hits = []
    for r in in_stock_rows:
        is_buy_now = r["eff"] < 110000
        if not is_buy_now:
            continue
        sig = f"{r['key']}|{r['listed']}|{r['eff']}"
        if is_buy_now:
            last_ts = int(buy_last.get(sig) or 0)
            if (now_ts - last_ts) >= BUY_ZONE_REPEAT_SEC:
                hits.append({**r, "sig": sig, "isBuyNow": True, "needPush": True, "needEmail": has_gmail})
        else:
            prev = seen.get(sig) or {}
            need_p = not prev.get("pushOk")
            need_e = has_gmail and not prev.get("emailOk")
            if need_p or need_e:
                hits.append({**r, "sig": sig, "isBuyNow": False, "needPush": need_p, "needEmail": need_e})

    if test_alert:
        if lowest:
            hits = [{**lowest, "sig": "TEST", "isBuyNow": True, "needPush": True, "needEmail": has_gmail}]
        else:
            send_ntfy(
                "[TEST] S26 Ultra Tracker Ping",
                f"Test push OK at {ist_str} (parsed={len(parsed)}/15, fk_direct={fk_direct_count}/5).",
                priority="high",
            )

    if hits:
        hits.sort(key=lambda h: h["eff"])
        best = hits[0]
        prefix = "[TEST] " if test_alert else ""
        title = f"{prefix}S26 Ultra: Rs. {fmt_inr(best['eff'])} ({best['site']} {best['color']})"
        lines = []
        for h in hits:
            s_tag = f" [{h['seller']}]" if h["seller"] else ""
            o_tag = f", {h['offerDesc']}" if h["offerDesc"] else ""
            lines.append(
                f"- {h['site']} {h['color']}{s_tag}: Rs. {fmt_inr(h['eff'])} eff "
                f"(Listed Rs. {fmt_inr(h['listed'])}{o_tag}) | {h['url']}"
            )
        body = f"{prefix}S26 Ultra 256GB Deal ({ist_str})\n\n" + "\n".join(lines)
        prio = "urgent" if best["eff"] < 110000 else "high"

        push_ok = send_ntfy(title, body, click_url=best["url"], priority=prio) if any(h["needPush"] for h in hits) else True
        email_ok = send_gmail(title, body) if any(h["needEmail"] for h in hits) else True

        if not test_alert:
            for h in hits:
                if h["isBuyNow"]:
                    if push_ok or email_ok:
                        buy_last[h["sig"]] = now_ts
                else:
                    prev = seen.get(h["sig"]) or {}
                    seen[h["sig"]] = {
                        "at": ist_str,
                        "pushOk": bool(prev.get("pushOk") or push_ok),
                        "emailOk": bool(prev.get("emailOk") or email_ok),
                    }

    buy_last = {k: v for k, v in buy_last.items() if (now_ts - int(v or 0)) < 7 * 86400}

    new_state = {
        "seen": seen,
        "buyZoneLastSent": buy_last,
        "blindRuns": blind_runs,
        "healthAlerted": health_alerted,
    }
    if not test_alert and json.dumps(new_state, sort_keys=True) != old_state_json:
        save_state(new_state)
        print("State updated")
    else:
        print("State unchanged")


if __name__ == "__main__":
    main()
