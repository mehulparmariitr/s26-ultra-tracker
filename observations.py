"""Short-lived, product-only observations from the local retailer scan."""
import datetime
import json
import re

from discovery import extract_storage, matches_model_name
from offers import ISSUER_PATTERNS, enrich, evaluate_pricing

MAX_AGE = 15 * 60
MAX_BYTES = 47000  # GitHub Actions configuration variables have a 48 KiB limit.
SITES = ('Amazon.in', 'JioMart', 'Flipkart')
FIELDS = ('site', 'pid', 'model', 'storage', 'color', 'url', 'listed', 'inStock')
FLIPKART_TITLES = {'instant_bank':'Bank discount', 'cashback':'Cashback',
                   'instant_saving':'Instant saving', 'coupon':'Coupon (check terms)'}
INSTRUMENTS = ('', 'Credit Card', 'Debit Card', 'Card', 'UPI', 'Net Banking', 'Wallet')
ISSUERS = {name for name, _ in ISSUER_PATTERNS}


def fresh(checked, now):
    return type(checked) is int and 0 <= now - checked <= MAX_AGE


def _flipkart_offers(offers, listed):
    """Keep eligible public discounts and payment terms, never page text or calculated totals."""
    if not isinstance(offers, list):
        return []
    result = []
    for offer in offers:
        if not isinstance(offer, dict) or offer.get('eligible') is not True:
            continue
        kind, issuer, instrument = (offer.get(k) for k in ('kind', 'issuer', 'cardType'))
        amount, minimum = offer.get('amount'), offer.get('minSpend')
        public = kind in ('instant_saving', 'coupon') and issuer == instrument == ''
        if (not isinstance(kind, str) or kind not in FLIPKART_TITLES or instrument not in INSTRUMENTS
                or not isinstance(issuer, str) or (not public and issuer not in ISSUERS)
                or type(amount) is not int or not 0 < amount <= 30000 or amount >= listed
                or (minimum is not None and (type(minimum) is not int or not 0 < minimum <= listed))):
            continue
        tags = offer.get('compatibleWith')
        compatible = [tag for tag in FLIPKART_TITLES if isinstance(tags, list) and tag in tags]
        result.append(dict(kind=kind, issuer=issuer, cardType=instrument, amount=amount, minSpend=minimum,
                           eligible=True, incompatible=offer.get('incompatible') is not False, compatibleWith=compatible))
        if len(result) == 12:
            break
    return result


def _product(row):
    if not isinstance(row, dict) or row.get('site') not in SITES:
        return None
    if row['site'] != 'Flipkart' and row.get('unknownFees'):
        return None
    item = {field:row.get(field) for field in FIELDS}
    if any(type(item[k]) is not str for k in FIELDS[:-2]):
        return None
    pid, url = item['pid'], item['url']
    if not re.fullmatch(r'[A-Za-z][A-Za-z -]{0,39}', item['color']):
        return None
    if item['storage'] not in ('256GB', '512GB', '1TB') or item['model'] not in ('S26 Ultra','Z Fold8'):
        return None
    if type(item['listed']) is not int or type(item['inStock']) is not bool:
        return None
    item['fees'] = row.get('fees', 0)
    if type(item['fees']) is not int or not 0 <= item['fees'] <= 10000:
        return None
    if item['site'] == 'Flipkart':
        if not re.fullmatch(r'MOB[A-Z0-9]{13}', pid) or row.get('selectedSku') != pid:
            return None
        model = {'S26 Ultra':'s26-ultra', 'Z Fold8':'z-fold8'}[item['model']]
        color = item['color'].lower().replace(' ', '-')
        size = {'256GB':'256-gb', '512GB':'512-gb', '1TB':'(?:1024-gb|1-tb)'}[item['storage']]
        base = r'https://www\.flipkart\.com/samsung-galaxy-' + model + '-5g'
        if not re.fullmatch(base + r'(?:(?:-snapdragon)?-' + color + '-' + size +
                            r'/p/itm[a-z0-9]{13}|/p/itm)\?pid=' + pid, url):
            return None
        item['selectedSku'] = pid
        unknown = row.get('unknownFees', ['Other Fee'] if item['inStock'] else [])
        if not isinstance(unknown, list):
            return None
        item['unknownFees'] = unknown if unknown in ([], ['Secured Packaging Fee']) else ['Other Fee']
    elif item['site'] == 'Amazon.in':
        if not re.fullmatch(r'B0[A-Z0-9]{8}', pid) or row.get('selectedSku') != pid:
            return None
        if url != 'https://www.amazon.in/dp/' + pid:
            return None
        item['selectedSku'] = pid
    else:
        if not re.fullmatch(r'[0-9]{5,14}', pid):
            return None
        model = {'S26 Ultra':'s26-ultra', 'Z Fold8':'z-fold-?8'}[item['model']]
        color = item['color'].lower().replace(' ', '-')
        if not re.fullmatch(r'https://www\.jiomart\.com/product/samsung-galaxy-' + model +
                            r'-[a-z0-9-]{1,240}-' + color + r'(?:-mobile-phone)?(?:-[a-z0-9]+)?-' + pid, url):
            return None
        title = url.rsplit('/', 1)[-1].replace('-', ' ')
        sizes = re.findall(r'\b(?:(?:128|256|512|1024) ?gb|[12] ?tb)\b', title)
        if len(sizes) != 1 or extract_storage(title) != item['storage'] or not matches_model_name(item['model'], title):
            return None
        if re.search(r'\b(?:imported|wide|fe|demo|pre owned)\b', title):
            return None
        # Carry only a public coupon with explicit terms, never a computed discount or page text.
        tag = row.get('catalogueTeaser')
        if isinstance(tag, dict) and tag.get('uid') == pid and row.get('offerStatus') != 'blocked':
            text, end = tag.get('teaser-tag'), tag.get('teaser-tag-todate')
            if (isinstance(text,str) and re.fullmatch(r'Apply [A-Z0-9]{3,12}\|Get \d{1,2}% Upto Rs\.\d{1,5} off', text)
                    and isinstance(end,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', end)):
                item['catalogueTeaser'] = {'uid':pid,'teaser-tag':text,'teaser-tag-todate':end}
    return item


def encode(rows, checked):
    products = []
    for row in rows:
        item = _product(row)
        if item is None or 'observedAt' in row:
            continue
        if item['site'] == 'Flipkart' and item['inStock']:
            # Keep the v1 wire key so existing snapshots remain readable during deployment.
            item['cards'] = _flipkart_offers(row.get('offers'), item['listed'])
        if 'catalogueTeaser' in item:
            # Equal savings could be from a different offer. Require the exact eligible coupon.
            coupons = [o for o in enrich(item, '')['offers'] if o['eligible'] and o['kind']=='coupon']
            if len(coupons) != 1 or coupons[0] not in row.get('offers', []):
                item.pop('catalogueTeaser')
        products.append(item)
    raw = json.dumps(dict(version=1, checked=checked, rows=products), separators=(',',':'))
    if len(raw) > MAX_BYTES:
        # Keep selling prices and the other two feeds when a sale has many card offers.
        for item in products:
            item.pop('cards', None)
        raw = json.dumps(dict(version=1, checked=checked, rows=products), separators=(',',':'))
    if len(raw) > MAX_BYTES:
        raise ValueError('Observation size exceeds limit')
    return raw


def supplement(raw, direct, now, index, bounds):
    """Only fill missing keys. Direct stock, price and offer decisions stay together."""
    if not raw or len(raw) > MAX_BYTES:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return []
    if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1 or not fresh(data.get('checked'), now):
        return []
    checked = data['checked']
    ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    same_day = datetime.datetime.fromtimestamp(checked, ist).date() == datetime.datetime.fromtimestamp(now, ist).date()
    if not isinstance(data.get('rows'),list):
        return []
    seen = {r['key'] for r in direct}
    added = {}
    for raw_row in data['rows']:
        if not isinstance(raw_row, dict) or raw_row.get('site') not in SITES or not isinstance(raw_row.get('pid'),str):
            continue
        key = raw_row['site'] + ':' + raw_row['pid']
        if key in seen:
            added.pop(key, None)
            continue
        seen.add(key)
        item = _product(raw_row)
        if item is None:
            continue
        variant = [item['model'], item['storage'], item['color']]
        if (key in index or item['site'] != 'JioMart') and index.get(key) != variant:
            continue
        lo, hi = bounds[item['model']]
        if not lo <= item['listed'] <= hi and (item['listed'] != 0 or item['inStock']):
            continue
        fees = item['fees']
        row = enrich(item, '')
        row.update(key=key, observedAt=checked, seller='',
                   offerStatus='incomplete' if item['inStock'] else 'unavailable')
        if fees and item['inStock']:
            row['offers'].append(dict(kind='fee', title='Mandatory fees', eligible=True, amount=fees))
        if item['site'] == 'Flipkart' and item['inStock']:
            for name in item['unknownFees']:
                row['offers'].append(dict(kind='fee', title=name, eligible=False, amount=None))
            # Terms were checked on the Mac; don't carry yesterday's discounts past midnight.
            if same_day:
                for offer in _flipkart_offers(raw_row.get('cards'), item['listed']):
                    row['offers'].append(dict(offer, title=FLIPKART_TITLES[offer['kind']]))
        if item['inStock'] and row['offers']:
            row.update(evaluate_pricing(row['listed'], row['offers']))
        added[key] = row
    return list(added.values())
