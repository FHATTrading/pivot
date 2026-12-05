#!/usr/bin/env python3
"""Build gainers.json: US top gainers for Pre-market, After-hours and 1 Day, filtered to
last price > $1.00 and volume > 1,000,000 shares.

Source
  - Webull public Top Gainers lists (the same lists as webull.com/quote/us/gainers/pre, /after, /1d).
    Tried first: the JSON endpoint behind those pages; fallback: the state embedded in the page HTML.
    Neither is an official API, so the parser looks for list items by field names and logs what it finds.

Each session is refreshed only inside its own time window (ET), so a snapshot keeps its "as of" time:
  Pre-market 04:00-09:45, 1 Day 15:55-20:00, After-hours 16:00-20:05.
A failed or empty fetch keeps the previous snapshot of that session.

Usage: python3 scripts/build_gainers.py [--force] [--in-file F] [--out gainers.json]
  --force    refresh all three sessions now, whatever the time
  --in-file  JSON file {"pre": <raw>, "after": <raw>, "day": <raw>} for offline tests
Standard library only.
"""
import argparse, json, re, sys, urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
MIN_PRICE, MIN_VOL, KEEP = 1.0, 1_000_000, 25
SESSIONS = {  # key: (label, api rankType, page slug, window start, window end)
    'pre':   ('Pre-market',  'preMarket',   'pre',   '04:00', '09:45'),
    'after': ('After-hours', 'afterMarket', 'after', '16:00', '20:05'),
    'day':   ('1 Day',       '1d',          '1d',    '15:55', '20:00'),
}
API = 'https://quotes-gw.webullfintech.com/api/bgw/market/topGainers?regionId=6&pageIndex=1&pageSize=200&rankType={}'
PAGE = 'https://www.webull.com/quote/us/gainers/{}'
HDR = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36',
       'Accept': 'application/json, text/html, */*', 'Accept-Language': 'en-US,en;q=0.9',
       'app': 'global', 'platform': 'web', 'hl': 'en', 'os': 'web', 'device-type': 'Web', 'origin': 'https://www.webull.com',
       'referer': 'https://www.webull.com/'}

def get(url):
    req = urllib.request.Request(url, headers=HDR)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode('utf-8', 'replace')

def num(v):
    if v is None or v == '' or v == '--': return None
    try: return float(str(v).replace(',', ''))
    except ValueError: return None

def first(d, keys):
    for k in keys:
        if isinstance(d, dict) and num(d.get(k)) is not None: return num(d.get(k))
    return None

def items(obj):
    """Yield every dict in obj that looks like one list entry (has a ticker symbol)."""
    if isinstance(obj, dict):
        t = obj.get('ticker') if isinstance(obj.get('ticker'), dict) else obj
        if isinstance(t, dict) and isinstance(t.get('symbol'), str) and (t.get('name') or t.get('disSymbol')):
            yield obj; return
        for v in obj.values(): yield from items(v)
    elif isinstance(obj, list):
        for v in obj: yield from items(v)

def rnd(x): return None if x is None else round(x, 4)

def norm(it, key):
    t = it.get('ticker') if isinstance(it.get('ticker'), dict) else it
    v = it.get('values') if isinstance(it.get('values'), dict) else {}
    ext = key in ('pre', 'after')
    chg = first(v, ['changeRatio']) if v else None
    if chg is None: chg = first(t, ['pChRatio', 'changeRatio'] if ext else ['changeRatio'])
    price = first(v, ['price', 'close']) if v else None
    if price is None: price = first(t, ['pPrice', 'close', 'price'] if ext else ['close', 'price'])
    vol = first(v, ['volume']) if v else None
    if vol is None: vol = first(t, ['pVolume', 'volume'] if ext else ['volume'])
    if None in (chg, price, vol): return None
    chg *= 100  # Webull change fields are ratios (0.2012 = +20.12%)
    return {'symbol': t['symbol'], 'name': t.get('name') or t.get('disSymbol') or '',
            'chg': round(chg, 2), 'price': price, 'vol': int(vol),
            'high': rnd(first(t, ['pHigh', 'high'] if ext else ['high'])), 'low': rnd(first(t, ['pLow', 'low'] if ext else ['low'])),
            'mcap': first(t, ['marketValue', 'marketCap'])}

def parse(text):
    text = text.strip()
    if text[:1] in '[{':
        return json.loads(text)
    for pat in (r'window\.__initState__\s*=\s*(\{.*?\})\s*;?\s*</script>',
                r'<script id="__NEXT_DATA__"[^>]*>(\{.*?\})</script>'):
        m = re.search(pat, text, re.S)
        if m: return json.loads(m.group(1))
    raise ValueError('no JSON state found in page')

def fetch(key, raw=None):
    label, rank, slug, _, _ = SESSIONS[key]
    tries = [('raw', raw)] if raw is not None else [('api', API.format(rank)), ('page', PAGE.format(slug))]
    for how, src in tries:
        try:
            data = src if how == 'raw' else parse(get(src))
            rows, seen = [], set()
            for it in items(data):
                r = norm(it, key)
                if r and r['symbol'] not in seen:
                    seen.add(r['symbol']); rows.append(r)
            print(f'{label}: {how} gave {len(rows)} entries', file=sys.stderr)
            if rows:
                rows.sort(key=lambda r: -r['chg'])
                keep = [r for r in rows if r['price'] > MIN_PRICE and r['vol'] > MIN_VOL and r['chg'] > 0]
                return keep[:KEEP], len(rows)
        except Exception as e:
            print(f'{label}: {how} failed: {e}', file=sys.stderr)
    return None, 0

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--force', action='store_true'); ap.add_argument('--in-file'); ap.add_argument('--out', default='gainers.json')
    a = ap.parse_args()
    now = datetime.now(ET); hm = now.strftime('%H:%M')
    raw = json.load(open(a.in_file)) if a.in_file else {}
    try: old = json.load(open(a.out))
    except Exception: old = {}
    out = {'filter': f'Price > ${MIN_PRICE:.2f}, Volume > {MIN_VOL // 1_000_000}M', 'sessions': dict(old.get('sessions', {}))}
    changed = False
    for key, (label, _, _, t0, t1) in SESSIONS.items():
        if not (a.force or (now.weekday() < 5 and t0 <= hm <= t1)): continue
        rows, total = fetch(key, raw.get(key) if a.in_file else None)
        if rows is None: continue
        out['sessions'][key] = {'label': label, 'as_of': now.strftime('%Y-%m-%d %H:%M ET'), 'scanned': total, 'rows': rows}
        changed = True
    if not changed:
        print('nothing refreshed'); return
    out['updated'] = now.strftime('%Y-%m-%d %H:%M ET')
    json.dump(out, open(a.out, 'w'), indent=1, ensure_ascii=False)
    print('refreshed:', ', '.join(f"{k} {len(v['rows'])}" for k, v in out['sessions'].items()))

if __name__ == '__main__':
    main()
