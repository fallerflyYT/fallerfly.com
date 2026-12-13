#!/usr/bin/env python3
"""Collect private site stats and publish them encrypted for fallerfly.com/stats.

Pulls visitors from GoatCounter and downloads from the resources.json that
update_resources.py just wrote, then encrypts everything with the
STATS_PASSWORD secret (PBKDF2-SHA256 -> AES-256-GCM). The /stats page asks for
that password and decrypts in the browser, so the published file is unreadable
to anyone without it.

Secrets / variables (repo Settings > Secrets and variables > Actions):
  STATS_PASSWORD      required; without it nothing is published
  GOATCOUNTER_TOKEN   optional; GoatCounter API key (visitor numbers)
  GOATCOUNTER_CODE    optional variable; defaults to "fallerfly"

usage: update_stats.py <resources.json> <out stats.enc.json>
"""
import base64
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ITERATIONS = 310_000


def log(*a):
    print(*a, file=sys.stderr)


def stamp(t):
    return t.strftime('%Y-%m-%dT%H:00:00Z')


def goatcounter(code, token):
    base = f'https://{code}.goatcounter.com/api/v0'
    headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
               'User-Agent': 'fallerfly.com stats sync'}

    def get(path, **q):
        url = base + path + ('?' + urllib.parse.urlencode(q, doseq=True) if q else '')
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
            return json.load(r)

    now = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    month = stamp(now - dt.timedelta(days=31))
    end = stamp(now)
    total = get('/stats/total', start=month, end=end)
    daily = [{'day': s['day'], 'n': s.get('daily', 0)} for s in total.get('stats', [])]
    alltime = get('/stats/total', start='2024-01-01T00:00:00Z', end=end)

    def top(page, limit=10):
        try:
            return [{'name': s.get('name') or '(unknown)', 'n': s.get('count', 0)}
                    for s in get('/stats/' + page, start=month, end=end, limit=limit).get('stats', [])]
        except Exception as e:
            log(f'goatcounter {page}: {e}')
            return []

    hits = get('/stats/hits', start=month, end=end, limit=50).get('hits', [])
    pages = [{'name': h.get('path'), 'title': h.get('title'), 'n': h.get('count', 0)}
             for h in hits if not h.get('event')]
    events = [{'name': h.get('path'), 'n': h.get('count', 0)} for h in hits if h.get('event')]
    return {
        'month_total': total.get('total', 0) - total.get('total_events', 0),
        'all_time': alltime.get('total', 0) - alltime.get('total_events', 0),
        'daily': daily,
        'pages': pages,
        'events': events,
        'referrers': top('toprefs'),
        'countries': top('locations'),
        'browsers': top('browsers', 6),
        'systems': top('systems', 6),
    }


def encrypt(obj, password):
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(hashes.SHA256(), 32, salt, ITERATIONS).derive(password.encode())
    ct = AESGCM(key).encrypt(iv, json.dumps(obj, separators=(',', ':')).encode(), None)
    b64 = lambda b: base64.b64encode(b).decode()
    return {'v': 1, 'kdf': 'PBKDF2-SHA256', 'iter': ITERATIONS, 'salt': b64(salt), 'iv': b64(iv), 'data': b64(ct)}


def main(res_path, out_path):
    password = os.environ.get('STATS_PASSWORD')
    if not password:
        log('STATS_PASSWORD secret not set; skipping private stats')
        return
    stats = {'updated': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}

    token = os.environ.get('GOATCOUNTER_TOKEN')
    if token:
        try:
            stats['visitors'] = goatcounter(os.environ.get('GOATCOUNTER_CODE') or 'fallerfly', token)
        except Exception as e:
            log(f'goatcounter: {e}')
            stats['visitors_error'] = str(e)[:200]
    else:
        stats['visitors_error'] = 'GOATCOUNTER_TOKEN secret not set yet'

    try:
        with open(res_path) as f:
            res = json.load(f)
        stats['downloads'] = [{
            'id': r['id'], 'name': r['name'], 'kind': r['kind'], 'total': r['downloads'],
            'versions': [{'version': v['version'], 'date': v['date'], 'n': v['downloads'],
                          'files': [{'name': f['name'], 'n': f['downloads']} for f in v['files']]}
                         for v in r['releases']],
        } for r in res.get('resources', [])]
    except (OSError, ValueError) as e:
        log(f'resources: {e}')
        stats['downloads'] = []

    with open(out_path, 'w') as f:
        json.dump(encrypt(stats, password), f)
    log('wrote encrypted stats')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
