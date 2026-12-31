"""Read-only: what the live PathBrain has raced, how fast, and which settings its firewall can hold.
Usage: python -I live_facts.py OUT_DIR http://HOST:8000   (GET only, one at a time)"""
import json, os, re, sys, urllib.request
from collections import Counter, defaultdict
from datetime import datetime
from statistics import median
D, B = sys.argv[1], sys.argv[2]
def get(name, path):
    try:
        with urllib.request.urlopen(B + path, timeout=180) as r: raw = r.read()
        open(os.path.join(D, name), 'wb').write(raw); return json.loads(raw)
    except Exception as e: print('FAILED', path, type(e).__name__, e); return None
fields = get('fields.json', '/api/firewall/write-probe/fields')
print('== FIELDS'); print(json.dumps(fields)[:6000])
print('== OFF MATCH'); print(json.dumps(get('off_match.json', '/api/sqm-off-match'))[:1500])
print('== TESTING TIME'); print(json.dumps(get('testing_time.json', '/api/testing-time'))[:800])
print('== ALLDAY'); print(json.dumps(get('allday.json', '/api/allday'))[:2500])
print('== NIGHT'); print(json.dumps(get('night.json', '/api/night'))[:1500])
print('== DEVICES'); print(json.dumps(get('devices.json', '/api/devices'))[:3500])
w = get('writes.json', '/api/firewall/writes?limit=1000') or []
print('== WRITES', len(w), w[-1].get('at') if w else '', w[0].get('at') if w else '')
c, lat = Counter(), defaultdict(list)
for r in w:
    k = (r.get('op'), r.get('field'), r.get('outcome')); c[k] += 1
    if r.get('latency_ms') is not None: lat[k].append(r['latency_ms'])
for k, n in c.most_common(30): print(k, n, 'median ms', round(median(lat[k])) if lat[k] else None, 'max', round(max(lat[k])) if lat[k] else None)
print('gap_ms filled', sum(r.get('gap_ms') is not None for r in w))
g = get('watch.json', '/api/firewall/watch'); print('== WATCH', json.dumps((g or {}).get('status'))[:600])
ps = get('profiles.json', '/api/settings/profiles?complete_only=false')
ps = (ps or {}).get('profiles', []); vals = defaultdict(Counter)
for p in ps:
    for q in p.get('settings') or []:
        side = 'down' if 'down' in str(q.get('label')).lower() else 'up'
        for k in ('download_bandwidth', 'quantum', 'target', 'interval', 'limit', 'flows', 'ecn', 'scheduler', 'queues'): vals[side + ' ' + k][str(q.get(k))] += 1
print('== STORED VALUES over', len(ps)); [print(k, v.most_common(45)) for k, v in vals.items()]
m = get('matchups.json', '/api/lab/matchups?days=0') or {}
loads = get('loads_fcp.json', '/api/lab/loads?metric=first_paint&days=90') or {}
at = {}
for r in loads.get('rows', []):
    for l in r['loads']:
        t = datetime.fromisoformat(l['at'].replace('Z', '+00:00')); i = l['run_id']; at[i] = min(at.get(i, t), t)
pairs = [max(at[r['a_window']], at[r['b_window']]) for h in m.get('matchups', []) for r in h['results'] if r['a_window'] in at and r['b_window'] in at]
print('== PAIRS', len(pairs), 'local day:', sorted(Counter(t.astimezone().strftime('%m-%d') for t in pairs).items()))
print('by local hour', sorted(Counter(t.astimezone().strftime('%H') for t in pairs).items()))
s = sorted(at.values()); d = [(b - a).total_seconds() for a, b in zip(s, s[1:]) if (b - a).total_seconds() < 300]
print('test start to test start, median s', median(d) if d else None, 'of', len(d))
