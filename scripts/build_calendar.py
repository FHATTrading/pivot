#!/usr/bin/env python3
"""Build calendar.json: last week, this week and next week's US events and data that can move SOXL.

Sources
  - US macro releases: Forex Factory weekly feeds (nfs.faireconomy.media/ff_calendar_thisweek.json,
    ff_calendar_nextweek.json when available)
  - Last week: carried over from the previous build when the feed rolls to a new week
  - Semiconductor earnings: Nasdaq earnings calendar (api.nasdaq.com), filtered to the watchlist below
  - Hand-entered items (hearings, company events): calendar_manual.json

Weights are rule-based (event tier), not statistics:
  5 = can set the week's direction, 4 = can move a single day sharply,
  3 = shapes the open or the intraday rhythm, 2 = minor.
  Week context: PPI is 4, raised to 5 in a week with no CPI, FOMC decision or Nonfarm Payrolls
  (it is then the week's main inflation print). Retail Sales is 4.

Usage: python3 scripts/build_calendar.py [--ff-file F] [--ff-next-file F] [--earn-file F] [--out calendar.json]
Standard library only.
"""
import argparse, json, sys, urllib.request
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
FF_URL = 'https://nfs.faireconomy.media/ff_calendar_thisweek.json'
FF_NEXT_URL = 'https://nfs.faireconomy.media/ff_calendar_nextweek.json'
NQ_URL = 'https://api.nasdaq.com/api/calendar/earnings?date={}'
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36',
      'Accept': 'application/json, text/plain, */*'}

# ---- US macro: family -> (display name, weight, why it matters for SOXL) ----
FAMILIES = [
    # (family key, title prefixes that belong to it, display name, weight, why)
    ('NFP', ['Non-Farm Employment Change', 'Unemployment Rate', 'Average Hourly Earnings'],
     'Nonfarm Payrolls, Unemployment Rate, Avg Hourly Earnings', 5,
     'Highest-weight release of the week: resets rate expectations. 08:30 pre-market gap risk.'),
    ('CPI', ['CPI m/m', 'Core CPI m/m', 'CPI y/y', 'Core CPI y/y'], 'CPI inflation', 5,
     'Inflation print drives rate expectations and chip valuations. 08:30 pre-market gap risk.'),
    ('FOMC', ['Federal Funds Rate', 'FOMC Statement', 'FOMC Economic Projections'],
     'FOMC rate decision', 5,
     'Rate decision, statement and projections; the 14:00 release can reverse the day.'),
    ('FOMCPC', ['FOMC Press Conference'], 'FOMC press conference', 5,
     "The Chair's guidance at 14:30 often reverses the first reaction to the decision."),
    ('PCE', ['Core PCE Price Index', 'PCE Price Index'], 'PCE inflation', 4,
     "The Fed's preferred inflation gauge; rate-expectation driver."),
    ('GDP', ['Advance GDP', 'Prelim GDP', 'Final GDP'], 'GDP', 3, 'Growth print; 08:30 pre-market move.'),
    ('CHAIR', ['Fed Chair'], 'Fed Chair speaks', 4, 'Policy signals; intraday headline risk.'),
    ('FEDSPK', ['FOMC Member'], 'Fed speaker', 2, 'Fed speaker; post-FOMC tone check.'),
    ('PPI', ['PPI m/m', 'Core PPI m/m'], 'PPI producer inflation', 4,
     'Producer prices can foreshadow CPI and move rate expectations; 08:30 pre-market gap risk.'),
    ('RETAIL', ['Retail Sales m/m', 'Core Retail Sales m/m'], 'Retail Sales', 4,
     'Consumer demand read that moves rate expectations; 08:30 pre-market gap risk.'),
    ('ISMM', ['ISM Manufacturing PMI', 'ISM Manufacturing Prices'], 'ISM Manufacturing PMI; Prices', 3,
     'Activity and price components move rate expectations; the 10:00 release lands just after the open.'),
    ('ISMS', ['ISM Services PMI', 'ISM Services Prices'], 'ISM Services PMI; Prices', 3,
     'Services activity and prices move rate expectations; the 10:00 release lands just after the open.'),
    ('ADP', ['ADP Non-Farm Employment Change'], 'ADP private payrolls', 3, 'Payrolls preview; pre-market move.'),
    ('MINUTES', ['FOMC Meeting Minutes'], 'FOMC meeting minutes', 3, 'Rate-path headlines at 14:00.'),
    ('JOLTS', ['JOLTS Job Openings'], 'JOLTS job openings', 2, 'Labor-demand data; usually secondary to other 10:00 releases.'),
    ('CLAIMS', ['Unemployment Claims'], 'Initial jobless claims', 2, 'Weekly labor data; usually limited impact.'),
    ('UOM', ['Prelim UoM', 'Revised UoM'], 'UoM consumer sentiment; inflation expectations', 2,
     'Sentiment and inflation expectations; 10:00 release.'),
    ('BEIGE', ['Beige Book'], 'Fed Beige Book', 2, 'Regional economic color from the Fed; 14:00.'),
]
DEFAULT_WHY = {'High': 'High-impact US release.', 'Medium': 'Medium-impact US release.'}
DEFAULT_W = {'High': 3, 'Medium': 2}

# ---- semiconductor / AI-hardware earnings watchlist: symbol -> (name, weight) ----
WATCH = {
    'NVDA': ('NVIDIA', 5),
    'AVGO': ('Broadcom', 4), 'AMD': ('AMD', 4), 'MU': ('Micron', 4), 'TSM': ('TSMC', 4), 'ASML': ('ASML', 4),
    'MRVL': ('Marvell', 4), 'QCOM': ('Qualcomm', 4), 'INTC': ('Intel', 4), 'AMAT': ('Applied Materials', 4),
    'LRCX': ('Lam Research', 4), 'KLAC': ('KLA', 4),
    'TXN': ('Texas Instruments', 3), 'ADI': ('Analog Devices', 3), 'NXPI': ('NXP', 3), 'MCHP': ('Microchip', 3),
    'ON': ('onsemi', 3), 'MPWR': ('Monolithic Power', 3), 'ARM': ('Arm', 3), 'SWKS': ('Skyworks', 3),
    'QRVO': ('Qorvo', 3), 'TER': ('Teradyne', 3), 'ENTG': ('Entegris', 3), 'COHR': ('Coherent', 3),
    'MKSI': ('MKS', 3), 'LSCC': ('Lattice', 3), 'CRUS': ('Cirrus Logic', 3), 'GFS': ('GlobalFoundries', 3),
    'ALAB': ('Astera Labs', 3), 'CRDO': ('Credo', 3), 'SMCI': ('Super Micro', 3),
    'DELL': ('Dell', 3), 'ORCL': ('Oracle', 3), 'HPE': ('HPE', 3),
}
ETIME = {'time-after-hours': ('After close', 'after-hours move carries into the next open.'),
         'time-pre-market': ('Before open', 'pre-market move sets the open.'),
         'time-not-supplied': ('TBA', 'time not confirmed.')}

def get_json(url, tries=3):
    last = None
    for _ in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            last = e
    raise last

def family_of(title):
    for key, prefixes, name, w, why in FAMILIES:
        if any(title.startswith(p) for p in prefixes):
            return key, name, w, why
    return None

def fp(item):
    f, p = item.get('forecast') or '', item.get('previous') or ''
    if not f and not p: return ''
    return f'F {f or "—"} / P {p or "—"}'

def macro_rows(ff):
    groups = {}
    for e in ff:
        if e.get('country') != 'USD': continue
        dt = datetime.fromisoformat(e['date']).astimezone(ET)
        fam = family_of(e['title'])
        if fam is None and e.get('impact') not in ('High', 'Medium'): continue
        if fam and fam[0] == 'FEDSPK' and e.get('impact') not in ('High', 'Medium'): continue
        if fam:
            key, name, w, why = fam
        else:
            key, name, w, why = e['title'], e['title'], DEFAULT_W[e['impact']], DEFAULT_WHY[e['impact']]
        g = groups.setdefault((dt.date(), dt.strftime('%H:%M'), key), {'name': name, 'w': w, 'why': why, 'parts': [], 'dt': dt})
        g['parts'].append((e['title'], fp(e)))
    rows = []
    for (d, t, key), g in groups.items():
        g['parts'].sort(key=lambda x: rank(key, x[0]))
        parts = [(ti, v) for ti, v in g['parts'] if v]
        if len(parts) == 1: fps = parts[0][1]
        else: fps = '; '.join(f'{short(ti)} {v}' for ti, v in parts)
        name = g['name'] if len(g['parts']) > 1 or key not in FAM_KEYS else long(g['parts'][0][0])
        if key == 'FEDSPK': name = '; '.join(ti for ti, _ in g['parts'])
        rows.append({'date': d.isoformat(), 'time': t, 'sort': g['dt'].strftime('%H:%M'), 'event': name,
                     'fp': fps, 'w': g['w'], 'why': g['why'], 'src': 'ff', 'fam': key})
    return rows

SHORT = {'Non-Farm Employment Change': 'NFP', 'Unemployment Rate': 'UR', 'Average Hourly Earnings m/m': 'AHE',
         'ISM Manufacturing PMI': 'PMI', 'ISM Manufacturing Prices': 'Prices', 'ISM Services PMI': 'PMI',
         'ISM Services Prices': 'Prices', 'Prelim UoM Consumer Sentiment': 'Sentiment',
         'Prelim UoM Inflation Expectations': 'Infl. exp.', 'CPI m/m': 'CPI m/m', 'Core CPI m/m': 'Core m/m',
         'CPI y/y': 'CPI y/y', 'Core PCE Price Index m/m': 'Core m/m', 'PCE Price Index m/m': 'PCE m/m'}
def short(t): return SHORT.get(t, t)
FAM_KEYS = {f[0]: f[1] for f in FAMILIES}
FAMW = {f[0]: f[3] for f in FAMILIES}
FAMWHY = {f[0]: f[4] for f in FAMILIES}
LONG = {'Non-Farm Employment Change': 'Nonfarm Payrolls', 'ISM Manufacturing PMI': 'ISM Manufacturing PMI',
        'ISM Services PMI': 'ISM Services PMI', 'Unemployment Claims': 'Initial jobless claims',
        'JOLTS Job Openings': 'JOLTS job openings', 'ADP Non-Farm Employment Change': 'ADP private payrolls',
        'Prelim UoM Consumer Sentiment': 'UoM consumer sentiment (prelim)', 'FOMC Meeting Minutes': 'FOMC meeting minutes'}
def long(t): return LONG.get(t, t)
def rank(key, title):
    for i, pfx in enumerate(FAM_KEYS.get(key, [])):
        if title.startswith(pfx): return i
    return 99

def earnings_rows(days, earn_file=None):
    rows, ok = [], True
    pre = json.load(open(earn_file)) if earn_file else None
    for d in days:
        try:
            lst = pre.get(d.isoformat(), []) if pre is not None else (get_json(NQ_URL.format(d.isoformat())).get('data') or {}).get('rows') or []
        except Exception as e:
            print('earnings fetch failed', d, e, file=sys.stderr); ok = False; continue
        for r in lst:
            s = r.get('symbol')
            if s not in WATCH: continue
            name, w = WATCH[s]
            label, tail = ETIME.get(r.get('time'), ('TBA', 'time not confirmed.'))
            eps = (r.get('epsForecast') or '').strip()
            rows.append({'date': d.isoformat(), 'time': label, 'sort': {'Before open': '07:00', 'After close': '16:05'}.get(label, '23:00'),
                         'event': f'{name} ({s}) earnings', 'fp': f'EPS est. {eps}' if eps else '',
                         'w': w, 'why': f'Direct read on chip demand; {tail}', 'src': 'nasdaq'})
    return rows, ok

def manual_rows(days, path='calendar_manual.json'):
    try: items = json.load(open(path))
    except FileNotFoundError: return []
    ds = {d.isoformat() for d in days}; rows = []
    for m in items:
        if m.get('date') in ds:
            rows.append({'date': m['date'], 'time': m.get('time', 'TBA'), 'sort': m.get('sort', m.get('time', '23:00')),
                         'event': m['event'], 'fp': m.get('fp', ''), 'w': int(m.get('w', 3)), 'why': m.get('why', ''), 'src': 'manual'})
    return rows

SORT_T = {'Before open': '07:00', 'After close': '16:05'}

# ---- week-context weights ----
TOP_TIER = {'CPI', 'FOMC', 'FOMCPC', 'NFP'}   # releases that set a week's direction
PPI_TOP_WHY = ('No CPI, FOMC or payrolls this week: PPI is the main inflation print and can set '
               "the week's rate expectations. 08:30 pre-market gap risk.")

def row_family(r):
    """Family key of a macro row; rows carried over from older builds have no 'fam', so match the title."""
    if r.get('fam'): return r['fam']
    if r.get('src') != 'ff': return None
    ev = r.get('event', '')
    for key, pfxs, name, _, _ in FAMILIES:
        if ev == name or any(ev.startswith(p) for p in pfxs): return key
    if ev.startswith('Nonfarm Payrolls'): return 'NFP'
    return None

def apply_week_context(rows):
    fams = {row_family(r) for r in rows}
    ppi_top = not (fams & TOP_TIER)
    for r in rows:
        f = row_family(r)
        if f == 'PPI':
            r['w'], r['why'] = (5, PPI_TOP_WHY) if ppi_top else (FAMW['PPI'], FAMWHY['PPI'])
        elif f == 'RETAIL':
            r['w'], r['why'] = FAMW['RETAIL'], FAMWHY['RETAIL']
        r.pop('fam', None)
    return rows

def build_week(days, ff, macro_ok, earn_file, old_week):
    """Rows for one Mon-Fri week. ff may be None (no macro feed for that week)."""
    rows = [r for r in macro_rows(ff) if date.fromisoformat(r['date']) in days] if ff else []
    er, ok = earnings_rows(days, earn_file)
    if old_week and old_week.get('week_start') == days[0].isoformat():
        if not ok:  # keep earnings rows from the previous build of the same week
            have = {(r['date'], r['event']) for r in er}
            er += [dict(r, sort=SORT_T.get(r['time'], '23:00'))
                   for r in old_week['rows'] if r.get('src') == 'nasdaq' and (r['date'], r['event']) not in have]
        if not macro_ok:  # keep macro rows from the previous build of the same week
            rows += [dict(r, sort=r['time'] if r['time'][:1].isdigit() else '23:00')
                     for r in old_week['rows'] if r.get('src') == 'ff']
            macro_ok = old_week.get('macro_ok', False)
    rows += er + manual_rows(days)
    apply_week_context(rows)
    rows.sort(key=lambda r: (r['date'], r['sort'], -r['w']))
    for r in rows: r.pop('sort')
    return {'week_start': days[0].isoformat(), 'week_end': days[-1].isoformat(),
            'macro_ok': macro_ok, 'earnings_ok': ok, 'rows': rows}

def week_of(d):
    return d.get('prev'), {k: d[k] for k in ('week_start', 'week_end', 'macro_ok', 'earnings_ok', 'rows') if k in d}, d.get('next')

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ff-file'); ap.add_argument('--ff-next-file'); ap.add_argument('--earn-file'); ap.add_argument('--out', default='calendar.json')
    a = ap.parse_args()
    ff = json.load(open(a.ff_file)) if a.ff_file else get_json(FF_URL)
    usd = [e for e in ff if e.get('country') == 'USD']
    if not usd: sys.exit('no USD events in feed; keeping the old calendar.json')
    dts = [datetime.fromisoformat(e['date']).astimezone(ET).date() for e in ff]
    mid = min(dts) + (max(dts) - min(dts)) / 2
    monday = mid - timedelta(days=mid.weekday())
    days = [monday + timedelta(days=i) for i in range(5)]
    ndays = [d + timedelta(days=7) for d in days]
    try:
        old = json.load(open(a.out)); o_prev, o_this, o_next = week_of(old)
        o_this.setdefault('macro_ok', True)
    except Exception:
        old, o_prev, o_this, o_next = None, None, None, None
    # next week's macro feed is optional: Forex Factory may not publish it yet
    try:
        ffn = json.load(open(a.ff_next_file)) if a.ff_next_file else (None if a.ff_file else get_json(FF_NEXT_URL))
    except Exception as e:
        print('next-week feed unavailable:', e, file=sys.stderr); ffn = None
    nmacro = bool(ffn) and any(e.get('country') == 'USD' and datetime.fromisoformat(e['date']).astimezone(ET).date() in ndays for e in ffn)
    this = build_week(days, ff, True, a.earn_file, o_this if o_this and o_this.get('week_start') == days[0].isoformat()
                      else (o_next if o_next and o_next.get('week_start') == days[0].isoformat() else None))
    nxt = build_week(ndays, ffn if nmacro else None, nmacro, a.earn_file, o_next)
    # last week: the old "this week" once the feed has rolled over, otherwise the old "last week"
    pmon = (days[0] - timedelta(days=7)).isoformat()
    prev = next((w for w in (o_this, o_prev) if w and w.get('week_start') == pmon), None)
    out = dict(this, prev=prev, next=nxt)
    if old:
        same = all(json.dumps(x, sort_keys=True) == json.dumps(y, sort_keys=True) for x, y in
                   ((this, o_this), (prev, o_prev), (nxt, o_next)))
        if same: print('no change'); return
    out['updated'] = datetime.now(ET).strftime('%Y-%m-%d %H:%M ET')
    json.dump(out, open(a.out, 'w'), indent=1, ensure_ascii=False)
    print(f"{len(this['rows'])} rows this week ({days[0]}), {len(nxt['rows'])} next week, last week {'kept' if prev else 'none'}")

if __name__ == '__main__':
    main()
