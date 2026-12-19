#!/usr/bin/env python3
"""Public page offer extraction and conservative pricing for 7 Indian retailers.

Retailers:
  Flipkart, Amazon.in, Samsung.com, Croma, Reliance Digital, Vijay Sales, JioMart.

Interface:
  enrich(row, html) -> dict
    Starts strictly from row["listed"] (ignoring any pre-computed eff/totalDisc/offerDesc)
    and returns a new dict containing:
      eff, totalDisc, offerDesc, payable, cashback, offers, offerStatus
    plus structured breakdown fields:
      fees, unknownFees, accountCredits, paymentOptions.
"""
from __future__ import annotations

import html as html_lib
import datetime
import json
import re
from typing import Any

THRESHOLDS = {
    "S26 Ultra": 120000,
    "Z Fold8": 145000,
}

# Ordered carefully so co-branded issuers match before base bank names.
ISSUER_PATTERNS = [
    ("Flipkart Axis", r"\bflipkart\s+axis(?:\s+bank)?\b|FLIPKARTAXISBANK"),
    ("Flipkart SBI", r"\bflipkart\s+sbi\b|FLIPKARTSBI"),
    ("Amazon Pay ICICI", r"\bamazon\s+pay\s+icici(?:\s+bank)?\b"),
    ("Tata Neu HDFC", r"\btata\s+neu\s+hdfc(?:\s+bank)?\b"),
    ("HDFC Bank", r"\bhdfc(?:\s+bank)?\b"),
    ("ICICI Bank", r"\bicici(?:\s+bank)?\b"),
    ("SBI", r"\b(?:sbi|state\s+bank\s+of\s+india)(?:\s+card)?\b"),
    ("Axis Bank", r"\baxis(?:\s+bank)?\b"),
    ("Kotak Bank", r"\bkotak(?:\s+mahindra)?(?:\s+bank)?\b"),
    ("HSBC", r"\bhsbc(?:\s+bank)?\b"),
    ("IndusInd Bank", r"\bindusind(?:\s+bank)?\b"),
    ("YES Bank", r"\byes\s+bank\b"),
    ("RBL Bank", r"\brbl(?:\s+bank)?\b"),
    ("IDFC FIRST Bank", r"\bidfc(?:\s+first)?(?:\s+bank)?\b"),
    ("Federal Bank", r"\bfederal\s+bank\b"),
    ("Bank of Baroda", r"\b(?:bank\s+of\s+baroda|bob\s*card)\b"),
    ("OneCard", r"\bone\s*card\b"),
    ("American Express", r"\b(?:american\s+express|amex)\b"),
    ("Standard Chartered", r"\bstandard\s+chartered\b"),
    ("Canara Bank", r"\bcanara\s+bank\b"),
    ("AU Bank", r"\bau\s+(?:small\s+finance\s+)?bank\b"),
    ("DBS Bank", r"\bdbs(?:\s+bank)?\b"),
    ("Punjab National Bank", r"\b(?:punjab\s+national\s+bank|pnb)\b"),
    ("Citi", r"\bciti(?:\s*bank)?\b"),
]

BLOCKED_PATTERNS = [
    r"<title[^>]*>[^<]*(?:robot\s+check|access\s+denied|attention\s+required|just\s+a\s+moment|403\s+forbidden|captcha)[^<]*</title>",
    r"enter\s+the\s+characters\s+you\s+see\s+below",
    r"sorry,\s+we\s+just\s+need\s+to\s+make\s+sure\s+you'?re\s+not\s+a\s+robot",
    r"cf-browser-verification|cloudflare\s+ray\s+id",
]


def blocked_page(html: str) -> bool:
    return any(re.search(pat, html, re.I | re.S) for pat in BLOCKED_PATTERNS)


NON_EMI_PAT = re.compile(
    r"\b(?:non[\s-]*emi|not\s+(?:valid|applicable)\s+on\s+emi|exclud(?:ing|es)\s+emi|full\s+swipe)\b",
    re.I,
)
EMI_PAT = re.compile(
    r"\b(?:no\s*cost\s*emi|low\s*cost\s*emi|emi|instal?lment|galaxy\s+forever)\b|₹\s*[0-9,]+\s*/\s*mo?\b|\bper\s+month\b",
    re.I,
)
EXCHANGE_PAT = re.compile(r"\b(?:exchange|trade[\s-]*in)\b", re.I)
FIRST_PURCHASE_PAT = re.compile(
    r"\b(?:first\s+purchase|1st\s+purchase|first\s+order|1st\s+order|new\s+(?:user|customer)|welcome\s+offer|sign[\s-]*up\s+(?:bonus|offer))\b",
    re.I,
)
CORPORATE_PAT = re.compile(
    r"\b(?:corporate\+?|work\s+email|business\s+purchase|gst\s+invoice|student\+?|employee\s+(?:store|discount|offer))\b",
    re.I,
)
FUTURE_PURCHASE_PAT = re.compile(
    r"\b(?:for\s+your\s+next\s+purchase|on\s+your\s+next\s+(?:order|purchase)|future\s+purchase|when\s+you\s+pair\s+with|earn\s+(?:up\s+to\s+)?(?:reward\s+points|₹\s*[0-9,]+\s*worth\s+reward\s+points))\b",
    re.I,
)
UNVERIFIED_ELIGIBILITY_PAT = re.compile(
    r"\b(?:select(?:ed)?\s+(?:users?|customers?|accounts?|members?)|eligible\s+(?:users?|customers?)|"
    r"app[\s-]*only|only\s+on\s+(?:the\s+)?app|on\s+app\s+only|loyalty\s+members?|targeted\s+(?:users?|offers?))\b",
    re.I,
)
INCOMPATIBLE_PAT = re.compile(
    r"\b(?:cannot\s+be\s+combined|can'?t\s+be\s+combined|not\s+combinable|cannot\s+be\s+clubbed|not\s+valid\s+with|either\s*/\s*or)\b",
    re.I,
)
COMPATIBLE_PAT = re.compile(
    r"\b(?:combinable\s+with|can\s+be\s+combined\s+with|stackable\s+with|applicable\s+with\s+bank|valid\s+with\s+bank|over\s+and\s+above|on\s+top\s+of|plus\s+.*cashback)\b",
    re.I,
)

RUPEE_NUM = r"(?:₹|Rs\.?|INR)\s*([0-9][0-9,]*(?:\.[0-9]+)?)"


def fmt_inr(n: int) -> str:
    sign = "-" if n < 0 else ""
    s = str(abs(int(round(n))))
    if len(s) <= 3:
        return sign + s
    last3 = s[-3:]
    rest = s[:-3]
    parts = []
    while len(rest) > 2:
        parts.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        parts.append(rest)
    return sign + ",".join(reversed(parts)) + "," + last3


def meets_threshold(model: str, eff_price: int) -> bool:
    limit = THRESHOLDS.get(model)
    return limit is not None and eff_price > 0 and eff_price < limit


def _parse_int(raw: str | int | float | None) -> int:
    if raw is None:
        return 0
    if isinstance(raw, (int, float)):
        return int(raw)
    cleaned = re.sub(r"[^0-9.]", "", str(raw))
    if not cleaned:
        return 0
    try:
        return int(float(cleaned))
    except ValueError:
        return 0


def _strip_html_comments(raw: str) -> str:
    return re.sub(r"<!--.*?-->", " ", raw, flags=re.S)


def _strip_tags(raw: str) -> str:
    txt = html_lib.unescape(raw)
    txt = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", txt, flags=re.S | re.I)
    txt = re.sub(r"<br\s*/?>", "\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"[ \t]+", " ", txt).strip()


def _clean_evidence(text: str, limit: int = 180) -> str:
    s = re.sub(r"\s+", " ", html_lib.unescape(text)).strip()
    return s[:limit]


def _extract_json_object(s: str, start_idx: int) -> str | None:
    if start_idx < 0 or start_idx >= len(s) or s[start_idx] != "{":
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start_idx, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return s[start_idx : i + 1]
    return None


def _detect_issuer(text: str) -> str:
    for name, pat in ISSUER_PATTERNS:
        if re.search(pat, text, re.I):
            return name
    return ""


def _detect_card_type(text: str) -> str:
    if re.search(r"\bcredit\s+cards?\b|CREDIT_CARD", text, re.I):
        return "Credit Card"
    if re.search(r"\bdebit\s+cards?\b|DEBIT_CARD", text, re.I):
        return "Debit Card"
    if re.search(r"\bupi\b", text, re.I):
        return "UPI"
    if re.search(r"\bnet\s*banking\b", text, re.I):
        return "Net Banking"
    if re.search(r"\bwallet\b", text, re.I):
        return "Wallet"
    if re.search(r"\bcards?\b", text, re.I):
        return "Card"
    return ""


def _detect_exclusion(text: str) -> str:
    if EXCHANGE_PAT.search(text):
        return "exchange"
    # Check EMI carefully: phrases like "Non-EMI" or "Not applicable on EMI" are NOT EMI-only.
    emi_scrubbed = NON_EMI_PAT.sub(" ", text)
    if EMI_PAT.search(emi_scrubbed):
        return "emi"
    if FIRST_PURCHASE_PAT.search(text):
        return "first_purchase"
    if CORPORATE_PAT.search(text):
        return "corporate"
    if FUTURE_PURCHASE_PAT.search(text):
        return "future_purchase"
    return ""


def _extract_min_spend(text: str) -> int | None:
    m = re.search(
        r"(?:min(?:imum)?\.?\s*(?:txn|transaction|order|cart|purchase|spend)\s*(?:value|amount)?(?:\s*of)?|"
        r"cart\s+value\s+above|orders?\s+(?:above|over))\s*[:\-]?\s*" + RUPEE_NUM,
        text,
        re.I,
    )
    if not m:
        return None
    val = _parse_int(m.group(1))
    return val if val > 0 else None


def _today():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30))).date()


def _active(validity, today):
    if not validity:
        return True
    dates = []
    for part in re.findall(r'\d{4}-\d\d-\d\d|\d{1,2} [a-zA-Z]+ \d{4}|[a-zA-Z]+ \d{1,2},? \d{4}|\d{1,2}/\d{1,2}/\d{4}', validity):
        for fmt in ('%Y-%m-%d','%d %b %Y','%d %B %Y','%b %d %Y','%B %d %Y','%d/%m/%Y'):
            try:
                dates.append(datetime.datetime.strptime(part.replace(',', ''),fmt).date())
                break
            except ValueError:
                continue
    if not dates:
        return False
    if 'from' in validity.lower() or len(dates)>1:
        return dates[0] <= today and (len(dates)==1 or today <= dates[-1])
    return today <= dates[0]


def _extract_validity(text: str) -> str:
    m = re.search(
        r"(?:valid\s+(?:till|until|upto|up\s+to|through|from)\s+[^.;\n<\"]+)",
        text,
        re.I,
    )
    if m:
        return re.sub(r"\s+", " ", m.group(0)).strip()
    return ""


def _strip_compat_clause(text: str) -> str:
    return re.sub(
        r"\b(?:combinable|can\s+be\s+combined|stackable|cannot\s+be\s+combined|not\s+combinable|not\s+valid)\s+with\b[^.;\n]*",
        " ",
        text,
        flags=re.I,
    )


def _extract_compatibility_tags(text: str) -> tuple[list[str], bool]:
    if INCOMPATIBLE_PAT.search(text):
        return [], True
    if not COMPATIBLE_PAT.search(text):
        return [], False
    tags = []
    # Inspect the compatibility clause itself (or full text fallback)
    cm = re.search(
        r"\b(?:combinable|can\s+be\s+combined|stackable|applicable|valid)\s+with\b[^.;\n]*",
        text,
        re.I,
    )
    if not cm:
        return [], False
    lower = cm.group(0).lower()
    if "bank" in lower or "instant bank" in lower or "instant discount" in lower:
        tags.append("instant_bank")
    if "cashback" in lower:
        tags.append("cashback")
    if "instant saving" in lower or "special" in lower or "saving" in lower:
        tags.append("instant_saving")
    if "coupon" in lower:
        tags.append("coupon")
    if "coin" in lower or "supercoin" in lower:
        tags.append("coin")
    return tags, False


def _make_offer(
    *,
    kind: str,
    title: str,
    issuer: str = "",
    card_type: str = "",
    amount: int | None = None,
    percent: float | None = None,
    min_spend: int | None = None,
    cap: int | None = None,
    validity: str = "",
    restrictions: list[str] | None = None,
    evidence: str = "",
    eligible: bool = False,
    excluded_reason: str = "",
    offer_id: str = "",
    compatible_with: list[str] | None = None,
    incompatible: bool = False,
) -> dict[str, Any]:
    return {
        "kind": kind,
        "title": title,
        "issuer": issuer,
        "cardType": card_type,
        "amount": amount,
        "percent": percent,
        "minSpend": min_spend,
        "cap": cap,
        "validity": validity,
        "restrictions": list(restrictions or []),
        "evidence": _clean_evidence(evidence),
        "eligible": eligible,
        "excludedReason": excluded_reason,
        "offerId": offer_id,
        "compatibleWith": list(compatible_with or []),
        "incompatible": incompatible,
    }


def _parse_offer_clause(
    text: str,
    listed: int,
    *,
    default_kind: str = "instant_bank",
    default_min_spend: int | None = None,
    default_issuer: str = "",
    default_card_type: str = "",
    default_validity: str = "",
    offer_id: str = "",
) -> dict[str, Any] | None:
    clean = re.sub(r"\s+", " ", html_lib.unescape(text)).strip()
    if not clean:
        return None
    if re.search(r'\bMRP\b|\b(?:buy|get) at\s*₹',clean,re.I) or ('%' not in clean and re.search(r'\bmax(?:imum)?\b',clean,re.I)):
        return _make_offer(kind='excluded',title='Unverified saving',evidence=clean,excluded_reason='unverified_terms')

    # Coin redemption clause (account-dependent balance)
    coin_m = re.search(
        r"(?:save|redeem|use|get)?\s*(?:₹|Rs\.?|INR)?\s*([0-9,]+)?\s*(?:off\s+)?(?:using\s+|with\s+)?([0-9,]+)\s*(?:super\s*coins?|neu\s*coins?|coins?)\b",
        clean,
        re.I,
    )
    if coin_m and not FUTURE_PURCHASE_PAT.search(clean):
        amt_s = coin_m.group(1) or coin_m.group(2)
        amt = _parse_int(amt_s)
        if amt <= 0:
            rm = re.search(RUPEE_NUM, clean, re.I)
            amt = _parse_int(rm.group(1)) if rm else 0
        if amt > 0:
            compat_tags, incompat = _extract_compatibility_tags(clean)
            return _make_offer(
                kind="coin",
                title="Coin Redemption",
                amount=amt,
                cap=amt,
                validity=_extract_validity(clean) or default_validity,
                restrictions=["account-dependent balance"],
                evidence=clean,
                eligible=False,
                excluded_reason="account_dependent",
                offer_id=offer_id,
                compatible_with=compat_tags,
                incompatible=incompat,
            )

    issuer = _detect_issuer(clean) or default_issuer
    card_type = _detect_card_type(clean) or default_card_type
    min_spend = _extract_min_spend(clean)
    if min_spend is None:
        min_spend = default_min_spend
    validity = _extract_validity(clean) or default_validity
    compat_tags, incompat = _extract_compatibility_tags(clean)
    restrictions: list[str] = []
    if NON_EMI_PAT.search(clean):
        restrictions.append("non-EMI / full swipe")

    # Exclusions first (exchange, EMI, first purchase, corporate, future purchase)
    excl = _detect_exclusion(clean)
    if excl:
        rm = re.search(RUPEE_NUM, clean, re.I)
        raw_amt = _parse_int(rm.group(1)) if rm else None
        return _make_offer(
            kind="excluded",
            title=clean[:72],
            issuer=issuer,
            card_type=card_type,
            amount=raw_amt,
            min_spend=min_spend,
            validity=validity,
            restrictions=restrictions,
            evidence=clean,
            eligible=False,
            excluded_reason=excl,
            offer_id=offer_id,
        )

    if UNVERIFIED_ELIGIBILITY_PAT.search(clean):
        restrictions.append("unverified eligibility restriction")
        return _make_offer(
            kind=default_kind,
            title=f"{issuer or 'Unverified offer'} (unverified)".strip(),
            issuer=issuer,
            card_type=card_type,
            amount=None,
            min_spend=min_spend,
            validity=validity,
            restrictions=restrictions,
            evidence=clean,
            eligible=False,
            excluded_reason="unverified_terms",
            offer_id=offer_id,
        )

    # Determine kind: cashback vs coupon vs instant_saving vs instant_bank
    # Strip compatibility references ("combinable with ... cashback") so they never misclassify the offer itself.
    core_text = _strip_compat_clause(clean)
    lower = core_text.lower()
    is_instant_discount = bool(re.search(r"\binstant\s+(?:bank\s+)?discount\b", lower))
    is_cashback = bool(
        re.search(r"\b(?:cash\s*back|amazon\s+pay\s+balance|statement\s+credit|credited\s+.*after)\b", lower)
    ) or bool(re.search(r"\b\d+(?:\.\d+)?%\s+back\b", lower))
    if is_instant_discount:
        kind = "instant_bank"
    elif is_cashback:
        kind = "cashback"
    elif re.search(r"\bcoupon\b|\bapply\s+[A-Z0-9]{3,}\b", core_text, re.I):
        kind = "coupon"
    elif re.search(r"\binstant\s+saving\b|\bspecial\s+(?:price|instant)\b", lower) and not issuer:
        kind = "instant_saving"
    else:
        kind = default_kind

    # Special multi-tier Amazon Pay ICICI cashback text: "5% back ... for Prime ... 3% back for others"
    prime_other = re.search(
        r"(\d+(?:\.\d+)?)%\s+back\b.*?\bprime\b.*?(\d+(?:\.\d+)?)%\s+back\s+for\s+others",
        clean,
        re.I,
    )
    if prime_other:
        non_prime_pct = float(prime_other.group(2))
        computed = int(listed * non_prime_pct / 100.0)
        restrictions.append(f"conservative {non_prime_pct:g}% non-Prime rate used")
        return _make_offer(
            kind="cashback",
            title=f"{issuer or 'Card'} {non_prime_pct:g}% Cashback",
            issuer=issuer,
            card_type=card_type or "Credit Card",
            amount=computed if computed > 0 else None,
            percent=non_prime_pct,
            min_spend=min_spend,
            validity=validity,
            restrictions=restrictions,
            evidence=clean,
            eligible=computed > 0 and (min_spend is None or listed >= min_spend),
            excluded_reason="below_min_spend" if (min_spend is not None and listed < min_spend) else "",
            offer_id=offer_id,
            compatible_with=compat_tags,
            incompatible=incompat,
        )

    # Percentage with cap: "10% [instant discount|cashback|off] up to ₹2,000"
    pct_cap = re.search(
        r"(\d+(?:\.\d+)?)%\s*(?:instant\s+)?(?:bank\s+)?(?:discount|off|cash\s*back|back)?\s*(?:up\s*to|upto|max(?:imum)?)\s*" + RUPEE_NUM,
        clean,
        re.I,
    )
    if pct_cap:
        pct = float(pct_cap.group(1))
        cap = _parse_int(pct_cap.group(2))
        if pct <= 0 or pct > 50 or cap <= 0 or cap >= listed:
            return None
        if min_spend is not None and listed < min_spend:
            return _make_offer(
                kind=kind,
                title=f"{issuer or kind} {pct:g}% up to Rs. {fmt_inr(cap)}".strip(),
                issuer=issuer,
                card_type=card_type,
                amount=0,
                percent=pct,
                min_spend=min_spend,
                cap=cap,
                validity=validity,
                restrictions=restrictions,
                evidence=clean,
                eligible=False,
                excluded_reason="below_min_spend",
                offer_id=offer_id,
                compatible_with=compat_tags,
                incompatible=incompat,
            )
        computed = min(int(listed * pct / 100.0), cap)
        return _make_offer(
            kind=kind,
            title=f"{issuer + ' ' if issuer else ''}{card_type + ' ' if card_type else ''}{pct:g}% (cap Rs. {fmt_inr(cap)})".strip(),
            issuer=issuer,
            card_type=card_type,
            amount=computed,
            percent=pct,
            min_spend=min_spend,
            cap=cap,
            validity=validity,
            restrictions=restrictions,
            evidence=clean,
            eligible=computed > 0,
            offer_id=offer_id,
            compatible_with=compat_tags,
            incompatible=incompat,
        )

    # Unverified ceiling: "Up to ₹7,000 ..." WITHOUT a percentage formula
    upto_m = re.search(r"\b(?:up\s*to|upto)\s*" + RUPEE_NUM, clean, re.I)
    if upto_m:
        cap = _parse_int(upto_m.group(1))
        if cap <= 0:
            return None
        restrictions.append("unverified upper-bound (Up to) without flat/percent terms")
        return _make_offer(
            kind=kind,
            title=f"{issuer or 'Select Card'} up to Rs. {fmt_inr(cap)} (unverified)",
            issuer=issuer,
            card_type=card_type,
            amount=None,
            min_spend=min_spend,
            cap=cap,
            validity=validity,
            restrictions=restrictions,
            evidence=clean,
            eligible=False,
            excluded_reason="unverified_terms",
            offer_id=offer_id,
            compatible_with=compat_tags,
            incompatible=incompat,
        )

    # Flat explicit amount: "Flat ₹5,000 Instant Discount", "Extra ₹ 7000 instant bank discount", "Apply ₹2,000 coupon", "₹4,000 off"
    flat_m = (
        re.search(
            r"\b(?:flat|extra|additional|apply|save|get|incl\.?)\s*" + RUPEE_NUM + r"\s*(?:off|instant|discount|cash\s*back|back|coupon)?",
            clean,
            re.I,
        )
        or re.search(
            RUPEE_NUM + r"\s*(?:off|instant\s+(?:bank\s+)?discount|cash\s*back|discount|coupon)",
            clean,
            re.I,
        )
    )
    if flat_m:
        amt = _parse_int(flat_m.group(1))
        if amt <= 0 or amt >= listed:
            return None
        if min_spend is not None and listed < min_spend:
            return _make_offer(
                kind=kind,
                title=f"{issuer or kind} Rs. {fmt_inr(amt)}".strip(),
                issuer=issuer,
                card_type=card_type,
                amount=0,
                min_spend=min_spend,
                cap=amt,
                validity=validity,
                restrictions=restrictions,
                evidence=clean,
                eligible=False,
                excluded_reason="below_min_spend",
                offer_id=offer_id,
                compatible_with=compat_tags,
                incompatible=incompat,
            )
        label_prefix = " ".join(x for x in (issuer, card_type) if x)
        if not label_prefix:
            label_prefix = "Coupon" if kind == "coupon" else ("Instant Saving" if kind == "instant_saving" else "Bank Offer")
        return _make_offer(
            kind=kind,
            title=f"{label_prefix} Rs. {fmt_inr(amt)}",
            issuer=issuer,
            card_type=card_type,
            amount=amt,
            min_spend=min_spend,
            cap=amt,
            validity=validity,
            restrictions=restrictions,
            evidence=clean,
            eligible=True,
            offer_id=offer_id,
            compatible_with=compat_tags,
            incompatible=incompat,
        )

    return None


def _extract_fees(text: str) -> list[dict[str, Any]]:
    """Extract known and unknown mandatory fees, deduplicated by normalized fee name."""
    cleaned = _strip_html_comments(text)
    known: dict[str, tuple[str, int, str]] = {}
    unknown: dict[str, tuple[str, str]] = {}

    # Known fee: "+₹299 Protect Promise Fee", "+₹566 Secured Packaging Fee", "+₹99 Handling Fee", "+₹100 Platform Fee"
    known_pat = re.compile(
        r"\+\s*(?:₹|Rs\.?|INR)\s*([0-9][0-9,]*)\s+([A-Za-z][A-Za-z0-9\s-]{1,40}?\bFee)\b",
        re.I,
    )
    for m in known_pat.finditer(cleaned):
        amt = _parse_int(m.group(1))
        name = re.sub(r"\s+", " ", m.group(2)).strip()
        if 0 < amt <= 25000:
            key = name.lower()
            if key not in known:
                known[key] = (name, amt, m.group(0))

    # Unknown fee: "+₹ Secured Packaging Fee" (no digits between currency symbol and fee name)
    unknown_pat = re.compile(
        r"\+\s*(?:₹|Rs\.?|INR)\s+([A-Za-z][A-Za-z0-9\s-]{1,40}?\bFee)\b",
        re.I,
    )
    for m in unknown_pat.finditer(cleaned):
        name = re.sub(r"\s+", " ", m.group(1)).strip()
        key = name.lower()
        if key not in known and key not in unknown:
            unknown[key] = (name, m.group(0))

    out: list[dict[str, Any]] = []
    for key, (name, amt, ev) in known.items():
        out.append(
            _make_offer(
                kind="fee",
                title=name,
                amount=amt,
                evidence=ev,
                eligible=True,
                restrictions=["mandatory checkout fee"],
            )
        )
    for key, (name, ev) in unknown.items():
        out.append(
            _make_offer(
                kind="fee",
                title=name,
                amount=None,
                evidence=ev,
                eligible=False,
                excluded_reason="unknown_fee",
                restrictions=["mandatory fee with unknown amount"],
            )
        )
    return out


# ---------------------------------------------------------------------------
# Retailer-specific extractors
# ---------------------------------------------------------------------------


def _parse_flipkart_nep_pill(pill: dict[str, Any], listed: int) -> dict[str, Any] | None:
    card_type_flag = str(pill.get("bankCardType") or "")
    title = str(pill.get("offerTitle") or "").strip()
    disc_text = str(pill.get("discountedPriceText") or "").strip()

    if card_type_flag == "EMI_OFFER_PILL" or "/m" in disc_text.lower():
        return _make_offer(
            kind="excluded",
            title=f"{title} EMI" if title else "EMI offer",
            issuer=_detect_issuer(title) or title,
            card_type="Credit Card",
            evidence=f"{title} {disc_text}".strip(),
            eligible=False,
            excluded_reason="emi",
        )

    rc = ((pill.get("offerSubTitleRC") or {}).get("value") or {}).get("contentList") or []
    sub_texts = [str(c.get("contentValue") or "") for c in rc if isinstance(c, dict) and c.get("contentValue")]
    sub_joined = " ".join(sub_texts)

    bs = (
        (((pill.get("offerSubTitleRC") or {}).get("action") or {}).get("params") or {})
        .get("offerBottomsheetDetails")
    )
    bs_val = bs.get("value") if isinstance(bs, dict) and isinstance(bs.get("value"), dict) else {}
    static_items = bs_val.get("staticData") or pill.get("staticData") or []
    static_texts = [
        str(c.get("contentValue") or "")
        for c in static_items
        if isinstance(c, dict) and c.get("contentValue")
    ]
    static_joined = " ".join(static_texts)

    # Parse userSelectionContext from actionCta
    offer_id = ""
    tx_type = ""
    instruments: list[str] = []
    either_or = False
    bank_providers: list[str] = []
    cta = bs_val.get("actionCta") or pill.get("actionCta") or {}
    usc_raw = (((cta.get("action") or {}).get("params") or {}).get("userSelectionContext"))
    if isinstance(usc_raw, str) and usc_raw.strip().startswith("{"):
        try:
            usc = json.loads(usc_raw)
            oc = usc.get("offerContext") if isinstance(usc, dict) else {}
            if isinstance(oc, dict):
                oids = oc.get("offerIds") or []
                if isinstance(oids, list) and oids:
                    offer_id = str(oids[0])
                tx_type = str(oc.get("transactionType") or "")
                instruments = [str(x) for x in (oc.get("instruments") or [])]
                bank_providers = [str(x) for x in (oc.get("bankProviders") or [])]
                either_or = oc.get("eitherOrContext") is not None
        except Exception:
            pass

    if tx_type.upper() == "EMI":
        return _make_offer(
            kind="excluded",
            title=f"{title} EMI",
            issuer=_detect_issuer(title) or title,
            card_type="Credit Card",
            evidence=f"{title} {sub_joined} {disc_text}".strip(),
            eligible=False,
            excluded_reason="emi",
            offer_id=offer_id,
        )

    full_text = " ".join(x for x in (title, sub_joined, disc_text, static_joined) if x)
    reason = _detect_exclusion(full_text)
    if not reason and UNVERIFIED_ELIGIBILITY_PAT.search(full_text):
        reason = 'unverified_terms'
    if reason:
        return _make_offer(kind='excluded',title=title,evidence=full_text,excluded_reason=reason)
    issuer = _detect_issuer(title) or _detect_issuer(" ".join(bank_providers)) or _detect_issuer(full_text) or title
    card_type = _detect_card_type(" ".join(instruments)) or _detect_card_type(sub_joined) or _detect_card_type(full_text)
    validity = _extract_validity(static_joined)
    min_spend = _extract_min_spend(static_joined)
    compat_tags, incompat = _extract_compatibility_tags(static_joined)
    if either_or:
        incompat = True
        compat_tags = []

    restrictions: list[str] = []
    if tx_type:
        restrictions.append(tx_type)
    if "after the return period" in static_joined.lower() or "after return period" in static_joined.lower():
        restrictions.append("credited after return period")

    core_pill_text = _strip_compat_clause(f"{sub_joined} {static_joined}")
    is_cashback = bool(re.search(r"\bcash\s*back\b", core_pill_text, re.I)) and not bool(
        re.search(r"\binstant\s+(?:bank\s+)?discount\b", core_pill_text, re.I)
    )
    kind = "cashback" if is_cashback else "instant_bank"

    # Extract amount (reject "Up to" without percentage!)
    pct_cap = re.search(
        r"(\d+(?:\.\d+)?)%\s*(?:up\s*to|upto)\s*" + RUPEE_NUM,
        f"{disc_text} {static_joined}",
        re.I,
    )
    if pct_cap:
        pct = float(pct_cap.group(1))
        cap = _parse_int(pct_cap.group(2))
        amt = min(int(listed * pct / 100.0), cap)
        eligible = amt > 0 and (min_spend is None or listed >= min_spend)
        excl_reason = "below_min_spend" if (min_spend is not None and listed < min_spend) else ""
        return _make_offer(
            kind=kind,
            title=f"{issuer} {card_type} {'Cashback' if kind == 'cashback' else 'Instant Discount'}".strip(),
            issuer=issuer,
            card_type=card_type,
            amount=amt if eligible else 0,
            percent=pct,
            min_spend=min_spend,
            cap=cap,
            validity=validity,
            restrictions=restrictions,
            evidence=full_text,
            eligible=eligible,
            excluded_reason=excl_reason,
            offer_id=offer_id,
            compatible_with=compat_tags,
            incompatible=incompat,
        )

    if re.search(r"\b(?:up\s*to|upto)\b", disc_text, re.I):
        rm = re.search(RUPEE_NUM, disc_text, re.I)
        cap = _parse_int(rm.group(1)) if rm else None
        restrictions.append("unverified upper-bound (Up to)")
        return _make_offer(
            kind=kind,
            title=f"{issuer} {card_type} (unverified)".strip(),
            issuer=issuer,
            card_type=card_type,
            amount=None,
            min_spend=min_spend,
            cap=cap,
            validity=validity,
            restrictions=restrictions,
            evidence=full_text,
            eligible=False,
            excluded_reason="unverified_terms",
            offer_id=offer_id,
        )

    rm = re.fullmatch(RUPEE_NUM + r'\s*(?:off|cashback|discount)', disc_text, re.I)
    amt = _parse_int(rm.group(1)) if rm else 0
    if amt <= 0 or amt >= listed:
        return None
    if min_spend is not None and listed < min_spend:
        return _make_offer(
            kind=kind,
            title=f"{issuer} {card_type} {'Cashback' if kind == 'cashback' else 'Instant Discount'}".strip(),
            issuer=issuer,
            card_type=card_type,
            amount=0,
            min_spend=min_spend,
            cap=amt,
            validity=validity,
            restrictions=restrictions,
            evidence=full_text,
            eligible=False,
            excluded_reason="below_min_spend",
            offer_id=offer_id,
            compatible_with=compat_tags,
            incompatible=incompat,
        )
    return _make_offer(
        kind=kind,
        title=f"{issuer} {card_type} {'Cashback' if kind == 'cashback' else 'Instant Discount'}".strip(),
        issuer=issuer,
        card_type=card_type,
        amount=amt,
        min_spend=min_spend,
        cap=amt,
        validity=validity,
        restrictions=restrictions,
        evidence=full_text,
        eligible=True,
        offer_id=offer_id,
        compatible_with=compat_tags,
        incompatible=incompat,
    )


def _extract_flipkart(html: str, listed: int, row: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    offers: list[dict[str, Any]] = []
    meta = {"incomplete": False, "recognized": False}

    # 1. Extract fees (known + unknown)
    fees = _extract_fees(html)
    offers.extend(fees)
    if any(f["amount"] is None for f in fees):
        meta["incomplete"] = True

    # 2. Extract ATLAS_NEP_V2 structured widget
    nep_parsed = False
    for m in re.finditer(r'\{\s*"type"\s*:\s*"ATLAS_NEP_V2"', html):
        raw = _extract_json_object(html, m.start())
        if not raw:
            continue
        try:
            widget = json.loads(raw)
        except Exception:
            continue
        meta["recognized"] = True
        nep_parsed = True
        tabs = (widget.get("data") or {}).get("offers") or []
        for tab in tabs:
            tv = tab.get("value") if isinstance(tab, dict) else None
            if not isinstance(tv, dict):
                continue
            tab_type = str(tv.get("type") or "")
            summaries = tv.get("offerSummariesRC") or []
            for s in summaries:
                sv = s.get("value") if isinstance(s, dict) else None
                if not isinstance(sv, dict):
                    continue
                otype = str(sv.get("offerType") or "").upper()
                otitle = str(sv.get("offerTitle") or "")
                odisc = str(sv.get("discountedPriceText") or "")
                sdata = sv.get("staticData") or []
                stxt = " ".join(
                    str(c.get("contentValue") or "")
                    for c in sdata
                    if isinstance(c, dict) and c.get("contentValue")
                )

                if otype == "EXCHANGE":
                    offers.append(
                        _make_offer(
                            kind="excluded",
                            title=otitle or "Exchange offer",
                            evidence=f"{otitle} {odisc}".strip(),
                            eligible=False,
                            excluded_reason="exchange",
                        )
                    )
                    continue
                if tab_type == "EMI_TAB" or otype == "PBO_EMI":
                    grid = sv.get("bankOfferGrid") or []
                    if grid:
                        for g in grid:
                            gv = g.get("value") if isinstance(g, dict) else None
                            if isinstance(gv, dict):
                                parsed_emi = _parse_flipkart_nep_pill(gv, listed)
                                if parsed_emi:
                                    parsed_emi.update(eligible=False, excludedReason='emi',kind='excluded')
                                    offers.append(parsed_emi)
                    else:
                        offers.append(
                            _make_offer(
                                kind="excluded",
                                title=otitle or "EMI offers",
                                evidence=f"{otitle} {odisc}".strip(),
                                eligible=False,
                                excluded_reason="emi",
                            )
                        )
                    continue
                if otype == "PBO":
                    grid = sv.get("bankOfferGrid") or []
                    if grid:
                        for g in grid:
                            gv = g.get("value") if isinstance(g, dict) else None
                            if isinstance(gv, dict):
                                parsed_pill = _parse_flipkart_nep_pill(gv, listed)
                                if parsed_pill:
                                    offers.append(parsed_pill)
                    elif odisc:
                        # Summary PBO with no individual pills -> unverified
                        meta["incomplete"] = True
                        offers.append(
                            _make_offer(
                                kind="instant_bank",
                                title=f"{otitle} {odisc} (unverified)",
                                evidence=f"{otitle} {odisc}".strip(),
                                eligible=False,
                                excluded_reason="unverified_terms",
                            )
                        )
                    continue
                if otype in ("SUPERCOIN", "COIN", "SUPERCOINS"):
                    clause = _parse_offer_clause(f"{otitle} {odisc} {stxt}", listed, default_kind="coin")
                    if clause:
                        offers.append(clause)
                    continue
                if otype in ("COUPON", "INSTANT_SAVING", "SPECIAL_OFFER", "PROMO"):
                    dk = "coupon" if otype == "COUPON" else "instant_saving"
                    clause = _parse_offer_clause(f"{otitle} {odisc} {stxt}", listed, default_kind=dk)
                    if clause:
                        offers.append(clause)
                    continue

    # 3. Fallback: summary banner ("with Bank offer" / "Buy at ₹...") WITHOUT NepOffers details -> incomplete, NO deduction
    if not nep_parsed:
        has_banner = bool(
            re.search(r'"text"\s*:\s*"with Bank offer|"text"\s*:\s*"Buy at ₹|"text"\s*:\s*"Lowest price for you"', html, re.I)
        )
        if has_banner:
            meta["recognized"] = True
            meta["incomplete"] = True
            offers.append(
                _make_offer(
                    kind="instant_bank",
                    title="Flipkart summary bank offer (terms missing)",
                    evidence="with Bank offer / Buy at banner without NepOffers terms",
                    eligible=False,
                    excluded_reason="unverified_terms",
                    restrictions=["no card/issuer/cashback terms in static HTML"],
                )
            )
        elif re.search(r"flipkart|Buy now|Add to cart|application/ld\+json|₹[0-9,]+", html, re.I):
            meta["recognized"] = True

    return offers, meta


def _divs(html, classes):
    pattern = rf'''<div\b[^>]*class=["'][^"']*(?:{classes})[^"']*["'][^>]*>'''
    for match in re.finditer(pattern,html,re.I):
        depth = 1
        for tag in re.compile(r'<(/?)div\b[^>]*>',re.I).finditer(html,match.end()):
            depth += -1 if tag[1] else 1
            if not depth:
                yield html[match.end():tag.start()]
                break


def _extract_div_by_id(html: str, elem_id: str, max_len: int = 12000) -> str:
    m = re.search(rf'<div\b[^>]*\bid=["\']{re.escape(elem_id)}["\'][^>]*>', html, re.I)
    if not m:
        return ""
    start = m.start()
    chunk = html[start : start + max_len]
    # Balance <div> ... </div>
    depth = 0
    for tm in re.finditer(r"<(/?)div\b", chunk, re.I):
        if tm.group(1) == "/":
            depth -= 1
            if depth == 0:
                end_gt = chunk.find(">", tm.end())
                return chunk[: end_gt + 1] if end_gt >= 0 else chunk[: tm.end()]
        else:
            depth += 1
    return ''


def _extract_amazon(html: str, listed: int, row: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cleaned = _strip_html_comments(html)
    offers: list[dict[str, Any]] = []
    meta = {"incomplete": False, "recognized": False}

    if re.search(r'id=["\'](?:productTitle|corePriceDisplay_desktop_feature_div|corePrice_desktop|itembox-|InstantBankDiscount|GCCashback|promoPriceBlockMessage_feature_div)["\']', cleaned, re.I):
        meta["recognized"] = True

    # 1. Populated side-sheet containers first (prefer full details over teaser boxes)
    bank_sheet = _extract_div_by_id(cleaned, "InstantBankDiscount")
    cb_sheet = _extract_div_by_id(cleaned, "GCCashback-single-offer") or _extract_div_by_id(cleaned, "GCCashback")

    bank_detailed = False
    if bank_sheet:
        items = list(_divs(bank_sheet,'vsx-offer-item'))
        if not items:
            items = re.findall(r"<li[^>]*>(.*?)</li>", bank_sheet, re.S | re.I)
        for raw_it in items:
            txt = _strip_tags(raw_it)
            if not txt:
                continue
            parsed = _parse_offer_clause(txt, listed, default_kind="instant_bank")
            if parsed:
                offers.append(parsed)
                bank_detailed = True

    cb_detailed = False
    if cb_sheet:
        items = list(_divs(cb_sheet,'vsx-offer-item'))
        if not items:
            items = re.findall(r"<li[^>]*>(.*?)</li>", cb_sheet, re.S | re.I)
        for raw_it in items:
            txt = _strip_tags(raw_it)
            if not txt:
                continue
            parsed = _parse_offer_clause(txt, listed, default_kind="cashback")
            if parsed:
                offers.append(parsed)
                cb_detailed = True

    # 2. Itembox summary boxes
    if not bank_detailed:
        box_bank = _extract_div_by_id(cleaned, "itembox-InstantBankDiscount", max_len=2000)
        if box_bank:
            txt = _strip_tags(box_bank)
            parsed = _parse_offer_clause(txt, listed, default_kind="instant_bank")
            if parsed:
                # Generic "select Credit Cards" / multiple hidden offers -> never verify without issuer
                if not parsed["issuer"] or re.search(r"\b\d+\s+offers?\b", txt, re.I) and parsed["excludedReason"] == "unverified_terms":
                    parsed["eligible"] = False
                    parsed["amount"] = None
                    parsed["excludedReason"] = "unverified_terms"
                    meta["incomplete"] = True
                offers.append(parsed)

    if not cb_detailed:
        box_cb = _extract_div_by_id(cleaned, "itembox-GCCashback", max_len=2000)
        if box_cb:
            txt = _strip_tags(box_cb)
            parsed = _parse_offer_clause(txt, listed, default_kind="cashback")
            if parsed:
                if parsed["excludedReason"] == "unverified_terms":
                    meta["incomplete"] = True
                offers.append(parsed)

    box_emi = _extract_div_by_id(cleaned, "itembox-NoCostEmi", max_len=1500)
    if box_emi:
        txt = _strip_tags(box_emi)
        offers.append(
            _make_offer(
                kind="excluded",
                title="No Cost EMI",
                evidence=txt,
                eligible=False,
                excluded_reason="emi",
            )
        )

    box_partner = _extract_div_by_id(cleaned, "itembox-Partner", max_len=1500)
    if box_partner:
        txt = _strip_tags(box_partner)
        offers.append(
            _make_offer(
                kind="excluded",
                title="Partner / GST Business Offer",
                evidence=txt,
                eligible=False,
                excluded_reason="corporate",
            )
        )

    # 3. Main-product coupon ONLY (inside promoPriceBlockMessage_feature_div; never sponsored sp_detail*)
    promo_div = _extract_div_by_id(cleaned, "promoPriceBlockMessage_feature_div", max_len=3000)
    if promo_div:
        txt = _strip_tags(promo_div)
        if re.search(r"\bcoupon\b", txt, re.I):
            parsed = _parse_offer_clause(txt, listed, default_kind="coupon")
            if parsed:
                offers.append(parsed)

    # 4. Mandatory fees (if any explicit +₹... Fee)
    fees = _extract_fees(cleaned)
    offers.extend(fees)
    if any(f["amount"] is None for f in fees):
        meta["incomplete"] = True

    return offers, meta


def _extract_samsung(html: str, listed: int, row: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cleaned = _strip_html_comments(html)
    offers: list[dict[str, Any]] = []
    meta = {"incomplete": False, "recognized": False}

    pid = str(row.get("pid") or "").strip()
    clauses: list[str] = []

    # 1. Variant-specific specialMessage if pid is present in HTML
    if pid:
        for m in re.finditer(rf'"(?:modelCode|pimModelCode)"\s*:\s*"{re.escape(pid)}[^"]*"', cleaned):
            meta["recognized"] = True
            window = cleaned[m.start() : m.start() + 1200].split('}',1)[0]
            sm = re.search(r'"specialMessage"\s*:\s*"([^"]+)"', window)
            if sm:
                clauses.append(sm.group(1))

    # 2. Fallback to page-level specialMessage if no pid-matched specialMessage found
    if not clauses and not (pid and '"modelCode"' in cleaned):
        for m in re.finditer(r'"specialMessage"\s*:\s*"([^"]+)"', cleaned):
            meta["recognized"] = True
            clauses.append(m.group(1))

    # 3. Page-level unfoldTitle & unfoldDescription (skip advertised effective price banners "Get at ₹...")
    codes = set(re.findall(r'"modelCode"\s*:\s*"([^"]+)"',cleaned))
    for key in (() if pid and codes - {pid, pid+'INS'} else ("unfoldTitle", "unfoldDescription")):
        for m in re.finditer(rf'"{key}"\s*:\s*"([^"]+)"', cleaned):
            meta["recognized"] = True
            clauses.append(m.group(1))

    if re.search(r"samsung\.com|ProductGroup|SM-[A-Z]\d{3}", cleaned, re.I):
        meta["recognized"] = True

    seen_clauses: set[str] = set()
    for raw_block in clauses:
        # Unescape JSON unicode sequences like \u003cbr /\u003e and \u0026
        try:
            decoded = json.loads(f'"{raw_block}"')
        except Exception:
            decoded = raw_block
        decoded = html_lib.unescape(decoded)
        decoded = re.sub(r"<br\s*/?>", "\n", decoded, flags=re.I)
        decoded = re.sub(r"<[^>]+>", " ", decoded)
        # Split into atomic clauses on bullet, newline, &, or " or "
        parts = re.split(r"[\n•]+|(?:&|\bor\b)\s*(?=₹)", decoded)
        for part in parts:
            part = re.sub(r"\s+", " ", part).strip()
            if not part or len(part) < 5:
                continue
            # Never treat advertised effective-price headline ("Get at ₹ 170999*", "Starting ₹ 131129") as an offer!
            if re.search(r"\b(?:get\s+at|starting)\s*(?:₹|Rs\.?)", part, re.I):
                continue
            norm = part.lower()
            if norm in seen_clauses:
                continue
            seen_clauses.add(norm)
            parsed = _parse_offer_clause(part, listed, default_kind="instant_bank")
            if not parsed:
                continue
            if parsed["eligible"] and parsed["kind"] == "instant_bank" and not parsed["issuer"]:
                parsed["issuer"] = "Select Bank"
                parsed["cardType"] = parsed["cardType"] or "Card"
                parsed["restrictions"].append("issuer/card list not shown in static HTML")
                meta["incomplete"] = True
            elif parsed["excludedReason"] == "unverified_terms":
                meta["incomplete"] = True
            offers.append(parsed)

    fees = _extract_fees(cleaned)
    offers.extend(fees)
    if any(f["amount"] is None for f in fees):
        meta["incomplete"] = True

    return offers, meta


def _extract_vijay_sales(html: str, listed: int, row: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    # CRITICAL: strip HTML comments first so AEM placeholder cards in <!-- ... --> are never parsed!
    cleaned = _strip_html_comments(html)
    offers: list[dict[str, Any]] = []
    meta = {"incomplete": False, "recognized": False}

    if re.search(r"vijaysales|product__price--deals|deals__panels--panel-card|bankofferdetails|application/ld\+json", cleaned, re.I):
        meta["recognized"] = True

    # 1. Active deals__panels--panel-card elements
    for block in _divs(cleaned,'deals__panels--panel-card'):
        txt = _strip_tags(block)
        parsed = _parse_offer_clause(txt, listed, default_kind="instant_bank")
        if parsed:
            offers.append(parsed)

    # 2. Active bankofferdetails__content--details blocks (may have sibling min transaction value)
    for m in re.finditer(
        r'<div[^>]*class=["\'][^"\']*bankofferdetails__content--details[^"\']*["\'][^>]*>(.*?)</div>\s*</div>',
        cleaned,
        re.S | re.I,
    ):
        block = m.group(1)
        block_txt = _strip_tags(block)
        block_min = _extract_min_spend(block_txt)
        for li in re.findall(r"<li[^>]*>(.*?)</li>", block, re.S | re.I):
            txt = _strip_tags(li)
            parsed = _parse_offer_clause(txt, listed, default_kind="instant_bank", default_min_spend=block_min)
            if parsed:
                offers.append(parsed)

    # 3. Non-empty coupon cards
    for block in _divs(cleaned,'product__price--deals-coupon'):
        txt = _strip_tags(block)
        if txt:
            parsed = _parse_offer_clause(txt, listed, default_kind="coupon")
            if parsed:
                offers.append(parsed)

    fees = _extract_fees(cleaned)
    offers.extend(fees)
    if any(f["amount"] is None for f in fees):
        meta["incomplete"] = True

    # If Vijay Sales page has only empty dynamic deal shell (or coupon-only) and no bank offers -> incomplete
    if not any(o['eligible'] and o['kind'] in ('instant_bank', 'cashback') for o in offers) and re.search(
        r"product__price--deals|extradealsbtn", cleaned, re.I
    ):
        meta["incomplete"] = True

    return offers, meta


def _load_js_json(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    for candidate in (raw, re.sub(r":\s*undefined\b", ":null", raw)):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


def _extract_teaser_pairs_from_dict(obj: dict[str, Any]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    top_todate = str(obj.get("teaser-tag-todate") or "").strip()
    sources: list[dict[str, Any]] = [obj]
    for sub_key in ("attributes", "_custom_json"):
        sub = obj.get(sub_key)
        if isinstance(sub, dict):
            sources.append(sub)
    for src in sources:
        tval = str(src.get("teaser-tag") or "").strip()
        if tval:
            todate = str(src.get("teaser-tag-todate") or "").strip() or top_todate
            out.append((tval, todate))
    return out


def _extract_rd_pg_offer(cleaned: str, pid: str) -> tuple[dict[str, Any] | None, bool]:
    m = re.search(r'"productDetailsPage"\s*:\s*\{', cleaned)
    if not m:
        return None, False
    pdp = _load_js_json(_extract_json_object(cleaned, m.end() - 1))
    if not pdp:
        return None, False
    prod = pdp.get("product")
    if not isinstance(prod, dict):
        return None, True
    if pid:
        prod_ids = {
            str(prod.get(k) or "").strip()
            for k in ("uid", "sku", "code", "item_code")
            if prod.get(k) is not None and str(prod.get(k)).strip()
        }
        if not prod_ids or pid not in prod_ids:
            return None, True
    cmeta = prod.get("_custom_meta")
    if not isinstance(cmeta, list):
        return None, True
    for entry in cmeta:
        if not isinstance(entry, dict) or entry.get("key") != "pg_offer":
            continue
        raw_val = entry.get("value")
        pg = raw_val if isinstance(raw_val, dict) else _load_js_json(str(raw_val or ""))
        if not isinstance(pg, dict):
            continue
        cap = _parse_int(pg.get("discount"))
        if cap <= 0:
            continue
        bank_raw = str(pg.get("bank") or "").strip()
        issuer = _detect_issuer(bank_raw) if bank_raw else ""
        return (
            _make_offer(
                kind="instant_bank",
                title=f"{issuer or 'Select Bank'} up to Rs. {fmt_inr(cap)} (unverified)",
                issuer=issuer,
                amount=None,
                cap=cap,
                restrictions=["Reliance Digital pg_offer summary without card/EMI/validity terms"],
                evidence=f"pg_offer: {json.dumps(pg, ensure_ascii=False)}",
                eligible=False,
                excluded_reason="unverified_terms",
            ),
            True,
        )
    return None, True


def _extract_generic_pdp_or_json(
    site: str, html: str | dict[str, Any], listed: int, row: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Shared structured + HTML extractor for Croma, Reliance Digital, and JioMart."""
    offers: list[dict[str, Any]] = []
    meta = {"incomplete": False, "recognized": False}
    site_norm = (site or "").strip().lower()
    pid = str(row.get("pid") or "").strip()

    # Handle dict payload (e.g. search/PDP JSON passed directly)
    dict_payload = html if isinstance(html, dict) else None
    if dict_payload is not None:
        meta["recognized"] = True
        raw_str = json.dumps(dict_payload, ensure_ascii=False)
    else:
        raw_str = str(html or "")

    cleaned = _strip_html_comments(raw_str)

    # Check if Fynd dynamic promotion_offers is empty
    has_empty_fynd_promos = bool(re.search(r'"promotion_offers"\s*:\s*\{\s*\}', cleaned))
    if has_empty_fynd_promos:
        meta["recognized"] = True

    # 1. JioMart / Fynd teaser-tag coupons (from SKU-bound catalogueTeaser, product_details, or flat JSON)
    raw_teasers: list[tuple[str, str]] = []

    if "jiomart" in site_norm and isinstance(row.get("catalogueTeaser"), dict):
        ct = row["catalogueTeaser"]
        meta["recognized"] = True
        ct_uid = str(ct.get("uid") or "").strip()
        if not pid or not ct_uid or ct_uid != pid:
            meta["incomplete"] = True
        else:
            ct_tag = str(ct.get("teaser-tag") or "").strip()
            ct_todate = str(ct.get("teaser-tag-todate") or "").strip()
            if ct_tag:
                raw_teasers.append((ct_tag, ct_todate))
            else:
                meta["incomplete"] = True

    covered_spans: list[tuple[int, int]] = []
    if dict_payload is not None:
        if pid:
            d_ids = {
                str(dict_payload.get(k) or "").strip()
                for k in ("uid", "sku", "code")
                if dict_payload.get(k) is not None and str(dict_payload.get(k)).strip()
            }
            if d_ids and pid not in d_ids:
                meta["incomplete"] = True
            elif d_ids:
                raw_teasers.extend(_extract_teaser_pairs_from_dict(dict_payload))
        else:
            raw_teasers.extend(_extract_teaser_pairs_from_dict(dict_payload))
    else:
        for pd_m in re.finditer(r'"product_details"\s*:\s*\{', cleaned):
            start = pd_m.end() - 1
            raw_pd = _extract_json_object(cleaned, start)
            if not raw_pd:
                continue
            covered_spans.append((start, start + len(raw_pd)))
            pd_obj = _load_js_json(raw_pd)
            if not pd_obj:
                continue
            meta["recognized"] = True
            pd_ids = {
                str(pd_obj.get(k) or "").strip()
                for k in ("uid", "sku", "code")
                if pd_obj.get(k) is not None and str(pd_obj.get(k)).strip()
            }
            if pid:
                if not pd_ids or pid not in pd_ids:
                    meta["incomplete"] = True
                    continue
            raw_teasers.extend(_extract_teaser_pairs_from_dict(pd_obj))

        fallback_todate = ""
        tv_m = re.search(r'"teaser-tag-todate"\s*:\s*"([^"]+)"', cleaned)
        if tv_m:
            fallback_todate = tv_m.group(1).strip()

        for tm in re.finditer(r'"teaser-tag"\s*:\s*"([^"]+)"', cleaned):
            if any(s <= tm.start() < e for s, e in covered_spans):
                continue
            meta["recognized"] = True
            teaser_validity = fallback_todate
            if pid:
                lb = cleaned.rfind("{", 0, tm.start())
                parent = _load_js_json(_extract_json_object(cleaned, lb)) if lb >= 0 else None
                if not parent or pid not in {str(parent.get(k) or '') for k in ('uid','sku','code')}:
                    meta["incomplete"] = True
                    continue
                teaser_validity = str(parent.get('teaser-tag-todate') or '').strip()
            tval = tm.group(1).strip()
            if tval:
                raw_teasers.append((tval, teaser_validity))

    # Deduplicate teaser candidates conservatively (never let an undated/active entry override an expired/invalid date)
    merged_teasers: dict[str, tuple[str, str]] = {}
    today = _today()
    for tval, t_val_date in raw_teasers:
        norm_key = re.sub(r"[\s|]+", " ", tval).strip().lower()
        norm_key = re.sub(r"\bupto\b", "up to", norm_key)
        norm_key = re.sub(r"\brs\.?\s*", "rs ", norm_key)
        if norm_key not in merged_teasers:
            merged_teasers[norm_key] = (tval, t_val_date)
        else:
            prev_tval, prev_date = merged_teasers[norm_key]
            if not prev_date and t_val_date:
                merged_teasers[norm_key] = (prev_tval, t_val_date)
            elif prev_date and t_val_date and prev_date != t_val_date:
                if _active(prev_date, today) and not _active(t_val_date, today):
                    merged_teasers[norm_key] = (prev_tval, t_val_date)

    for tval, teaser_validity in merged_teasers.values():
        parts = [p.strip() for p in tval.split("|") if p.strip()]
        code_m = re.search(r"\bApply\s+([A-Z0-9_-]{3,})\b", tval, re.I)
        code = code_m.group(1) if code_m else ""
        parsed = _parse_offer_clause(
            " ".join(parts),
            listed,
            default_kind="coupon",
            default_validity=teaser_validity,
            offer_id=code,
        )
        if parsed:
            if code and parsed["kind"] == "coupon":
                parsed["title"] = f"Coupon {code}"
            if parsed["excludedReason"] in ("unverified_terms", "unknown_issuer"):
                meta["incomplete"] = True
            offers.append(parsed)

    # 1b. Reliance Digital main-product pg_offer summary teaser (never deducted; never from similar_compare_products)
    if "reliance" in site_norm:
        rd_teaser, rd_rec = _extract_rd_pg_offer(cleaned, pid)
        if rd_rec:
            meta["recognized"] = True
        if rd_teaser:
            meta["incomplete"] = True
            offers.append(rd_teaser)

    # 2. Structured HTML offer containers (Croma .pdp-offers/.offer-card, RD .pdp-bank-offers, generic offer lists)
    container_pats = ['offer-card|bank-offer|pdp-offer|promo-card']
    extracted_from_dom = False
    seen_texts: set[str] = set()
    for cpat in container_pats:
        for block in _divs(cleaned,cpat):
            meta["recognized"] = True
            # If block contains <li> or nested offer-card divs, split on them; otherwise parse block itself
            sub_items = re.findall(r"<li[^>]*>(.*?)</li>", block, re.S | re.I)
            if not sub_items:
                sub_items = list(_divs(block,'offer-card'))
            if not sub_items:
                sub_items = [block]
            for raw_item in sub_items:
                txt = _strip_tags(raw_item)
                if not txt or txt.lower() in seen_texts:
                    continue
                seen_texts.add(txt.lower())
                parsed = _parse_offer_clause(txt, listed, default_kind="instant_bank")
                if parsed:
                    offers.append(parsed)
                    extracted_from_dom = True

    # 3. Fees
    fees = _extract_fees(cleaned)
    offers.extend(fees)
    if any(f["amount"] is None for f in fees):
        meta["incomplete"] = True

    # 4. Completeness check for Croma / Reliance Digital / JioMart (coupon-only is never verified)
    has_verified_bank_offer = any(
        o["kind"] in ("instant_bank", "cashback") and o.get("excludedReason") != "unverified_terms"
        for o in offers
    )
    if not has_verified_bank_offer:
        if has_empty_fynd_promos or merged_teasers or extracted_from_dom or meta["recognized"]:
            meta["incomplete"] = True
        elif re.search(
            r'croma|reliancedigital|reliance\s+digital|jiomart|"products"|"items"|"price"|"pdpReducer"|"storeoffer"|"sellingPrice"|"productDetailsPage"',
            cleaned,
            re.I,
        ):
            meta["recognized"] = True
            meta["incomplete"] = True

    return offers, meta


def _dedupe_offers(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    for o in items:
        key = (
            o.get("kind"),
            o.get("issuer"),
            o.get("cardType"),
            o.get("amount"),
            o.get("cap"),
            o.get("minSpend"),
            o.get("excludedReason"),
            o.get("offerId") or (o.get("title") if o.get("kind") in ("fee", "coupon", "instant_saving", "coin") else ""),
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(o)
    return out


def extract_offers(
    site: str, html: str | dict[str, Any] | None, row: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    listed = _parse_int(row.get("listed"))
    site_norm = (site or "").strip().lower()
    has_jm_teaser = "jiomart" in site_norm and isinstance(row.get("catalogueTeaser"), dict)
    if (html is None or (isinstance(html, str) and not html.strip())) and not has_jm_teaser:
        return [], {"status": "incomplete", "incomplete": True, "recognized": False}

    if isinstance(html, str) and blocked_page(html):
        return [], {"status": "blocked", "incomplete": False, "recognized": False}

    if "flipkart" in site_norm:
        extracted, meta = _extract_flipkart(str(html), listed, row)
    elif "amazon" in site_norm:
        extracted, meta = _extract_amazon(str(html), listed, row)
    elif "samsung" in site_norm:
        extracted, meta = _extract_samsung(str(html), listed, row)
    elif "vijay" in site_norm:
        extracted, meta = _extract_vijay_sales(str(html), listed, row)
    else:
        extracted, meta = _extract_generic_pdp_or_json(site, html if html is not None else "", listed, row)

    extracted = _dedupe_offers(extracted)
    today = _today()
    for offer in extracted:
        needs_issuer = offer["kind"] in ("instant_bank", "cashback") or (
            offer["kind"] == "coupon"
            and (
                bool(offer.get("cardType"))
                or bool(re.search(r"\bselect(?:ed)?\s+(?:banks?|cards?)\b|\bbank\s+cards?\b", offer.get("evidence") or "", re.I))
            )
        )
        if offer["eligible"] and needs_issuer and offer.get("issuer") in ("", "Select Bank", None):
            offer.update(eligible=False, excludedReason="unknown_issuer")
            meta["incomplete"] = True
        if offer["eligible"] and not _active(offer.get("validity"), today):
            offer.update(eligible=False, excludedReason="outside_or_unknown_validity")

    if not extracted and not meta.get("recognized"):
        if meta.get("incomplete"):
            return [], {"status": "incomplete", **meta}
        return [], {"status": "unparsed", "incomplete": False, "recognized": False}

    status = "incomplete" if meta.get("incomplete") else "verified"
    return extracted, {"status": status, **meta}


# ---------------------------------------------------------------------------
# Conservative pricing & payment-option comparison engine
# ---------------------------------------------------------------------------


def _pair_explicitly_compatible(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a['kind'] == b['kind']:
        return False
    if a.get("incompatible") or b.get("incompatible"):
        return False
    a_tags = set(a.get("compatibleWith") or [])
    b_tags = set(b.get("compatibleWith") or [])
    if not a_tags and not b_tags:
        return False
    a_allows_b = (
        "all" in a_tags
        or b["kind"] in a_tags
        or (b.get("offerId") and b["offerId"] in a_tags)
    )
    b_allows_a = (
        "all" in b_tags
        or a["kind"] in b_tags
        or (a.get("offerId") and a["offerId"] in b_tags)
    )
    return bool(a_allows_b or b_allows_a)


def _group_compatible_subsets(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Return every single item plus any larger subset where all pairs are explicitly compatible."""
    subsets: list[list[dict[str, Any]]] = [[it] for it in items]
    n = len(items)
    if n < 2:
        return subsets
    # Backtrack cliques (offer counts per card are small, typically <= 5)
    def dfs(start: int, cur: list[dict[str, Any]]) -> None:
        if len(cur) >= 2:
            subsets.append(list(cur))
        for idx in range(start, n):
            cand = items[idx]
            if all(_pair_explicitly_compatible(prev, cand) for prev in cur):
                cur.append(cand)
                dfs(idx + 1, cur)
                cur.pop()

    dfs(0, [])
    return subsets


def evaluate_pricing(
    listed: int, extracted: list[dict[str, Any]], verified_coins: int = 0
) -> dict[str, Any]:
    known_fees = sum(int(o["amount"]) for o in extracted if o["kind"] == "fee" and o["eligible"] and o["amount"])
    unknown_fees = [o["title"] for o in extracted if o["kind"] == "fee" and o["amount"] is None]
    coin_offers = [o for o in extracted if o["kind"] == "coin" and (o.get("amount") or 0) > 0]

    # Account-dependent credits shown separately; only deduct coins if explicitly verified balance > 0
    account_credits = [
        {
            "title": o["title"],
            "amount": int(o["amount"]),
            "verifiedApplied": 0,
            "evidence": o["evidence"],
        }
        for o in coin_offers
    ]
    coin_cap = max((int(o["amount"]) for o in coin_offers), default=0)
    applied_coins = min(max(0, int(verified_coins or 0)), coin_cap) if coin_offers else 0
    if applied_coins > 0 and account_credits:
        account_credits[0]["verifiedApplied"] = applied_coins

    listing_offers, payment_offers = [], []
    for offer in extracted:
        if not offer['eligible'] or (offer.get('amount') or 0) <= 0:
            continue
        if offer['kind'] in ('instant_bank', 'cashback') or (offer['kind'] == 'coupon' and offer.get('issuer')):
            payment_offers.append(offer)
        elif offer['kind'] in ('coupon', 'instant_saving'):
            listing_offers.append(offer)

    # Group payment-instrument offers by (issuer, cardType) so different cards are never stacked.
    by_instrument: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for po in payment_offers:
        key = (po.get("issuer") or "Select Bank", po.get("cardType") or "Card")
        by_instrument.setdefault(key, []).append(po)

    listing_subsets: list[list[dict[str, Any]]] = [[]] + _group_compatible_subsets(listing_offers)

    options: list[dict[str, Any]] = []

    def add_option(
        label: str,
        issuer: str,
        card_type: str,
        chosen: list[dict[str, Any]],
        coin_disc: int,
    ) -> None:
        inst_disc = sum(int(o["amount"]) for o in chosen if o["kind"] in ("instant_bank", "coupon", "instant_saving"))
        cb_disc = sum(int(o["amount"]) for o in chosen if o["kind"] == "cashback")
        payable = max(0, listed - inst_disc - coin_disc + known_fees)
        net = max(0, payable - cb_disc)
        restr: list[str] = []
        for o in chosen:
            for r in o.get("restrictions") or []:
                if r not in restr:
                    restr.append(r)
        options.append(
            {
                "label": label,
                "issuer": issuer,
                "cardType": card_type,
                "instantDisc": inst_disc,
                "coinDisc": coin_disc,
                "fees": known_fees,
                "payable": payable,
                "cashback": cb_disc,
                "net": net,
                "appliedOfferIds": [o["offerId"] for o in chosen if o.get("offerId")],
                "appliedTitles": [o["title"] for o in chosen],
                "restrictions": restr,
            }
        )

    # Baseline options (no card offer, optionally with compatible listing offers & verified coins)
    for lsub in listing_subsets:
        coin_ok = applied_coins if all(not o.get("incompatible") for o in lsub) else 0
        lbl = " + ".join(o["title"] for o in lsub) if lsub else "No card offer"
        add_option(lbl, "", "", lsub, coin_ok)

    # Per-payment-instrument options
    for (issuer, card_type), group in sorted(by_instrument.items()):
        p_subsets = _group_compatible_subsets(group)
        for psub in p_subsets:
            # Payment offers alone
            coin_ok = applied_coins if all(not o.get("incompatible") for o in psub) else 0
            add_option(f"{issuer} {card_type}".strip(), issuer, card_type, psub, coin_ok)
            # Payment offers combined with listing offers ONLY when explicitly compatible
            for lsub in listing_subsets:
                if not lsub:
                    continue
                if all(_pair_explicitly_compatible(lo, po) for lo in lsub for po in psub):
                    combined = lsub + psub
                    coin_ok_c = applied_coins if all(not o.get("incompatible") for o in combined) else 0
                    add_option(f"{issuer} {card_type}".strip(), issuer, card_type, combined, coin_ok_c)

    # Deduplicate options per (issuer, cardType) keeping the best net for each instrument in paymentOptions
    best_per_inst: dict[tuple[str, str], dict[str, Any]] = {}
    for opt in options:
        ikey = (opt["issuer"], opt["cardType"])
        cur = best_per_inst.get(ikey)
        if cur is None or (opt["net"], opt["payable"]) < (cur["net"], cur["payable"]):
            best_per_inst[ikey] = opt

    payment_options = sorted(best_per_inst.values(), key=lambda o: (o["net"], o["payable"], o["label"]))
    best = payment_options[0]

    total_disc = best["instantDisc"] + best["coinDisc"] + best["cashback"]

    # Build concise, truthful offerDesc
    desc_parts: list[str] = []
    if best["instantDisc"] > 0:
        desc_parts.append(f"-Rs. {fmt_inr(best['instantDisc'])} instant")
    if best["coinDisc"] > 0:
        desc_parts.append(f"-Rs. {fmt_inr(best['coinDisc'])} verified coins")
    if known_fees > 0:
        desc_parts.append(f"+Rs. {fmt_inr(known_fees)} fees")
    if best["cashback"] > 0:
        desc_parts.append(f"-Rs. {fmt_inr(best['cashback'])} later cashback")
    if best["issuer"]:
        elig = f"{best['issuer']} {best['cardType']}".strip()
        desc_parts.append(f"[{elig}]")
        desc_parts.extend(f'[{title}]' for title in best['appliedTitles'] if title.startswith('Coupon '))
    elif best["appliedTitles"]:
        desc_parts.append(f"[{', '.join(best['appliedTitles'])}]")
    if unknown_fees:
        desc_parts.append(f"+ unknown {', '.join(unknown_fees)} (estimate; checkout total unverified)")
    unassumed_coins = [c for c in account_credits if c["verifiedApplied"] == 0]
    if unassumed_coins:
        max_un = max(c["amount"] for c in unassumed_coins)
        desc_parts.append(f"coins up to Rs. {fmt_inr(max_un)} not assumed")

    return {
        "payable": best["payable"],
        "cashback": best["cashback"],
        "eff": best["net"],
        "totalDisc": total_disc,
        "fees": known_fees,
        "unknownFees": unknown_fees,
        "accountCredits": account_credits,
        "paymentOptions": payment_options,
        "offerDesc": "; ".join(desc_parts),
    }


def enrich(row: dict[str, Any], html: str | dict[str, Any] | None) -> dict[str, Any]:
    """Enrich a retailer listing row using ONLY row['listed'] and public page html."""
    out = dict(row)
    listed = _parse_int(row.get("listed"))
    in_stock = row.get("inStock", True)

    if not in_stock or listed <= 0:
        out.update(
            {
                "payable": listed,
                "cashback": 0,
                "eff": listed,
                "totalDisc": 0,
                "fees": 0,
                "unknownFees": [],
                "accountCredits": [],
                "paymentOptions": [],
                "offers": [],
                "offerDesc": "",
                "offerStatus": "unavailable",
            }
        )
        return out

    site = str(row.get("site") or "")
    extracted, meta = extract_offers(site, html, row)
    status = meta["status"]

    if status in ("blocked", "unparsed"):
        out.update(
            {
                "payable": listed,
                "cashback": 0,
                "eff": listed,
                "totalDisc": 0,
                "fees": 0,
                "unknownFees": [],
                "accountCredits": [],
                "paymentOptions": [
                    {
                        "label": "No card offer",
                        "issuer": "",
                        "cardType": "",
                        "instantDisc": 0,
                        "coinDisc": 0,
                        "fees": 0,
                        "payable": listed,
                        "cashback": 0,
                        "net": listed,
                        "appliedOfferIds": [],
                        "appliedTitles": [],
                        "restrictions": [],
                    }
                ],
                "offers": [],
                "offerDesc": "",
                "offerStatus": status,
            }
        )
        return out

    verified_coins = _parse_int(row.get("verifiedCoins"))
    pricing = evaluate_pricing(listed, extracted, verified_coins=verified_coins)
    if pricing["unknownFees"]:
        status = "incomplete"

    out.update(
        {
            "payable": pricing["payable"],
            "cashback": pricing["cashback"],
            "eff": pricing["eff"],
            "totalDisc": pricing["totalDisc"],
            "fees": pricing["fees"],
            "unknownFees": pricing["unknownFees"],
            "accountCredits": pricing["accountCredits"],
            "paymentOptions": pricing["paymentOptions"],
            "offers": extracted,
            "offerDesc": pricing["offerDesc"],
            "offerStatus": status,
        }
    )
    return out
