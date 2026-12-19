"""Short-lived, product-only observations from the local retailer scan."""
import json
import re

from discovery import extract_storage, matches_model_name
from offers import enrich, evaluate_pricing

MAX_AGE = 15 * 60
MAX_BYTES = 47000  # GitHub Actions configuration variables have a 48 KiB limit.
SITES = ('Amazon.in', 'JioMart')
FIELDS = ('site', 'pid', 'model', 'storage', 'color', 'url', 'listed', 'inStock')


def fresh(checked, now):
    return type(checked) is int and 0 <= now - checked <= MAX_AGE


def _product(row):
    if not isinstance(row, dict) or row.get('site') not in SITES or row.get('unknownFees'):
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
    if item['site'] == 'Amazon.in':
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
        if 'catalogueTeaser' in item:
            # Equal savings could be from a different offer. Require the exact eligible coupon.
            coupons = [o for o in enrich(item, '')['offers'] if o['eligible'] and o['kind']=='coupon']
            if len(coupons) != 1 or coupons[0] not in row.get('offers', []):
                item.pop('catalogueTeaser')
        products.append(item)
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
        if (key in index or item['site']=='Amazon.in') and index.get(key) != variant:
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
            row.update(evaluate_pricing(row['listed'], row['offers']))
        added[key] = row
    return list(added.values())
