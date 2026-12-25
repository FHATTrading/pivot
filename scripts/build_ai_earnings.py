#!/usr/bin/env python3
"""Build ai_earnings.json: earnings dates of major AI companies for the next 13 weeks.

Sources
  - Confirmed dates: Nasdaq earnings calendar (api.nasdaq.com/api/calendar/earnings), one request per weekday
  - Not yet announced: estimated from the same quarter last year
    (Nasdaq earnings-surprise history, report date + 364 days, same weekday), marked est = true
A confirmed date always replaces an estimate once Nasdaq lists it.

Weights are rule-based (company tier), not statistics:
  5 = can set the week's direction for chips, 4 = can move a single day sharply,
  3 = shapes the open or the intraday rhythm, 2 = minor.

After a change, the next full fetch waits at least 11 hours; the workflow can call it every 6 hours.
Usage: python3 scripts/build_ai_earnings.py [--force] [--seed-file F] [--out ai_earnings.json]
Standard library only.
"""
import argparse, json, sys, urllib.request
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
CAL_URL = 'https://api.nasdaq.com/api/calendar/earnings?date={}'
SUR_URL = 'https://api.nasdaq.com/api/company/{}/earnings-surprise'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36',
      'Accept': 'application/json, text/plain, */*', 'Accept-Language': 'en-US,en;q=0.9',
      'Origin': 'https://www.nasdaq.com', 'Referer': 'https://www.nasdaq.com/'}
DEAD = {'n': 0}   # consecutive failed requests; after 4 the source is treated as unreachable
WEEKS = 13

# symbol -> (name, weight, group)
AI = {
    'NVDA': ('NVIDIA', 5, 'chip'),
    'MSFT': ('Microsoft', 5, 'cloud'), 'GOOGL': ('Alphabet', 5, 'cloud'),
    'AMZN': ('Amazon', 5, 'cloud'), 'META': ('Meta', 5, 'cloud'),
    'AVGO': ('Broadcom', 4, 'chip'), 'AMD': ('AMD', 4, 'chip'), 'TSM': ('TSMC', 4, 'chip'),
    'MU': ('Micron', 4, 'chip'), 'ASML': ('ASML', 4, 'chip'), 'MRVL': ('Marvell', 4, 'chip'),
    'ORCL': ('Oracle', 3, 'cloud'), 'AAPL': ('Apple', 3, 'mega'), 'TSLA': ('Tesla', 3, 'mega'),
    'ARM': ('Arm', 3, 'chip'), 'ANET': ('Arista Networks', 3, 'infra'), 'VRT': ('Vertiv', 3, 'infra'),
    'DELL': ('Dell', 3, 'infra'), 'SMCI': ('Super Micro', 3, 'infra'), 'CRWV': ('CoreWeave', 3, 'infra'),
    'CSCO': ('Cisco', 3, 'infra'), 'PLTR': ('Palantir', 3, 'soft'), 'CRM': ('Salesforce', 3, 'soft'),
    'NOW': ('ServiceNow', 3, 'soft'), 'SNOW': ('Snowflake', 2, 'soft'), 'ADBE': ('Adobe', 2, 'soft'),
    'IBM': ('IBM', 2, 'soft'),
}
WHY = {
    'cloud': 'AI capex guidance sets the demand outlook for GPUs, custom chips and memory; can move the whole chip sector',
    'chip': 'Direct read on AI chip demand; can move the whole chip sector',
    'infra': 'AI data-center build-out (networking, servers, power); read-through to chip orders',
    'soft': 'AI adoption and monetization; moves AI sentiment more than chip fundamentals',
    'mega': 'Mega-cap index weight; AI plans and spending shape Nasdaq risk appetite',
}
ETIME = {'time-after-hours': ('After close', 'after-hours move carries into the next open.', '16:05'),
         'time-pre-market': ('Before open', 'pre-market move sets the open.', '07:00')}
TBA = ('TBA', 'time not confirmed.', '23:00')

def get_json(url, tries=2):
    if DEAD['n'] >= 4: raise RuntimeError('Nasdaq unreachable from this runner; skipped')
    last = None
    for _ in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=12) as r:
                d = json.loads(r.read().decode('utf-8')); DEAD['n'] = 0; return d
        except Exception as e:
            last = e
    DEAD['n'] += 1
    raise last

def window(today):
    start = today - timedelta(days=today.weekday())
    days = [start + timedelta(days=i) for i in range(WEEKS * 7) if (start + timedelta(days=i)).weekday() < 5]
    return start, days[-1], days

def fetch_calendar(days, seed):
    found, failed = {}, []
    for d in days:
        ds = d.isoformat()
        try:
            lst = seed['cal'].get(ds, []) if seed else (get_json(CAL_URL.format(ds)).get('data') or {}).get('rows') or []
        except Exception as e:
            print('calendar fetch failed', ds, e, file=sys.stderr); failed.append(ds); continue
        for r in lst:
            s = r.get('symbol')
            if s in AI and s not in found:
                found[s] = (ds, r.get('time'), (r.get('epsForecast') or '').strip())
    return found, failed

def past_reports(sym, seed):
    if seed: lst = seed['sur'].get(sym) or []
    else:
        rows = (((get_json(SUR_URL.format(sym)).get('data') or {}).get('earningsSurpriseTable') or {}).get('rows')) or []
        lst = [r.get('dateReported') for r in rows]
    out = []
    for v in lst:
        try: out.append(datetime.strptime(v, '%m/%d/%Y').date())
        except Exception: pass
    return sorted(out)

def estimate(reps, start, end):
    """Same quarter last year + 364 days (keeps the weekday)."""
    if not reps: return None
    floor = max(start, reps[-1] + timedelta(days=60))
    cands = [d + timedelta(days=364) for d in reps if d + timedelta(days=364) >= floor]
    if not cands: return None
    e = min(cands)
    return e if e <= end else None

def row(sym, ds, time_key, eps, est, last=None):
    name, w, g = AI[sym]
    if est:
        return {'date': ds, 'time': 'Est.', 'sort': '23:30', 'event': f'{name} ({sym}) earnings', 'sym': sym,
                'fp': f'Not yet announced; last year {last.strftime("%m-%d")}', 'w': w,
                'why': f'{WHY[g]}. Date estimated from last year.', 'est': True}
    label, tail, srt = ETIME.get(time_key, TBA)
    return {'date': ds, 'time': label, 'sort': srt, 'event': f'{name} ({sym}) earnings', 'sym': sym,
            'fp': f'EPS est. {eps}' if eps else '', 'w': w, 'why': f'{WHY[g]}; {tail}', 'est': False}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--force', action='store_true'); ap.add_argument('--seed-file'); ap.add_argument('--today')
    ap.add_argument('--out', default='ai_earnings.json')
    a = ap.parse_args()
    now = datetime.now(ET)
    try: old = json.load(open(a.out))
    except Exception: old = None
    if old and not a.force and not a.seed_file:
        try:
            age = now - datetime.fromisoformat(old['updated_iso'])
            if age < timedelta(hours=11): print('fresh, skip'); return
        except Exception: pass
    seed = json.load(open(a.seed_file)) if a.seed_file else None
    today = date.fromisoformat(a.today) if a.today else now.date()
    start, end, days = window(today)
    found, failed = fetch_calendar(days, seed)
    if len(failed) > len(days) // 2:
        print('Nasdaq calendar unavailable; keeping the old ai_earnings.json')
        return
    rows = []
    for s, (ds, t, eps) in found.items(): rows.append(row(s, ds, t, eps, False))
    # keep confirmed rows from the last build for days that failed this time
    if old and failed:
        for r in old.get('rows', []):
            if not r.get('est') and r['date'] in failed and r['sym'] not in found:
                rows.append(dict(r, sort={'Before open': '07:00', 'After close': '16:05'}.get(r['time'], '23:00'))); found[r['sym']] = None
    sur_ok = True
    for s in AI:
        if s in found: continue
        try: reps = past_reports(s, seed)
        except Exception as e:
            print('history fetch failed', s, e, file=sys.stderr); sur_ok = False; continue
        e = estimate(reps, start, end)
        if e:
            last = e - timedelta(days=364)
            rows.append(row(s, e.isoformat(), None, '', True, last))
    rows.sort(key=lambda r: (r['date'], r['sort'], -r['w']))
    for r in rows: r.pop('sort')
    out = {'start': start.isoformat(), 'end': end.isoformat(), 'updated': now.strftime('%Y-%m-%d %H:%M ET'),
           'updated_iso': now.isoformat(timespec='minutes'), 'ok': not failed and sur_ok, 'rows': rows}
    if old and old.get('rows') == rows and old.get('start') == out['start']:
        print('no change'); return
    json.dump(out, open(a.out, 'w'), indent=1, ensure_ascii=False)
    print(f'{len(rows)} rows, {start} to {end}')

if __name__ == '__main__':
    main()
