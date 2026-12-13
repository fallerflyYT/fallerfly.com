#!/usr/bin/env python3
"""Build resources.json (texture packs + mods) for the site's Resources tab.

Reads the list of packs/mods from resources.json on main, then looks up each
one's GitHub Releases: every release tagged  <id>-v<version>  is one version,
its description is the patch notes, and its attached files are the downloads
(with GitHub's exact download counts and SHA-256 checksums).

Run by .github/workflows/update-videos.yml on a schedule.

usage: update_resources.py <config resources.json> <out resources.json>
"""
import hashlib
import json
import os
import re
import sys
import urllib.request

API = 'https://api.github.com'
MC_RE = re.compile(r'mc[-_]?(\d+\.\d+(?:\.\d+)?)', re.I)
MC_LINE_RE = re.compile(r'^\s*\**\s*minecraft\s*\**\s*:\s*(.+)$', re.I | re.M)
LOADER_RE = re.compile(r'(?<![a-z])(neoforge|fabric|forge|quilt)(?![a-z])', re.I)
VER_RE = re.compile(r'\d+\.\d+(?:\.\d+)?')


def log(*a):
    print(*a, file=sys.stderr)


def request(url, accept='application/vnd.github+json'):
    headers = {'Accept': accept, 'User-Agent': 'fallerfly.com resources sync'}
    token = os.environ.get('GH_TOKEN')
    if token:
        headers['Authorization'] = 'Bearer ' + token
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)


def releases(repo):
    out, page = [], 1
    while True:
        with request(f'{API}/repos/{repo}/releases?per_page=100&page={page}') as r:
            batch = json.load(r)
        out += batch
        if len(batch) < 100:
            return out
        page += 1


def sha256_of(asset, cache):
    digest = asset.get('digest') or ''
    if digest.startswith('sha256:'):
        return digest[7:]
    key = f"{asset['id']}:{asset.get('updated_at')}"
    if key in cache:
        return cache[key]
    if asset.get('size', 0) > 300 * 1024 * 1024:
        return None
    h = hashlib.sha256()
    with request(asset['url'], accept='application/octet-stream') as r:
        for chunk in iter(lambda: r.read(1 << 20), b''):
            h.update(chunk)
    cache[key] = h.hexdigest()
    return cache[key]


def mc_versions(name, body):
    found = MC_RE.findall(name)
    if found:
        return found
    m = MC_LINE_RE.search(body or '')
    return VER_RE.findall(m.group(1)) if m else []


def build(cfg, prev):
    cache = {}
    for res in prev.get('resources', []):
        for rel in res.get('releases', []):
            for a in rel.get('files', []):
                if a.get('sha256') and a.get('_key'):
                    cache[a['_key']] = a['sha256']

    by_repo = {}
    out = []
    for item in cfg['resources']:
        repo = item.get('repo') or os.environ.get('GITHUB_REPOSITORY', 'fallerflyyt/fallerfly.com')
        if repo not in by_repo:
            try:
                by_repo[repo] = releases(repo)
            except Exception as e:  # keep the last good data for this repo
                log(f'{repo}: {e}')
                by_repo[repo] = None
        rels = by_repo[repo]
        if rels is None:
            old = next((r for r in prev.get('resources', []) if r.get('id') == item['id']), None)
            if old:
                out.append(old)
            continue

        prefix = item['id'].lower() + '-'
        versions = []
        for rel in rels:
            tag = rel.get('tag_name') or ''
            if rel.get('draft') or not tag.lower().startswith(prefix):
                continue
            version = tag[len(prefix):].lstrip('vV') or tag
            files = []
            for a in rel.get('assets', []):
                try:
                    sha = sha256_of(a, cache)
                except Exception as e:
                    log(f"{a['name']}: checksum failed: {e}")
                    sha = None
                loader = LOADER_RE.search(a['name'])
                files.append({
                    'name': a['name'],
                    'url': a['browser_download_url'],
                    'size': a.get('size', 0),
                    'downloads': a.get('download_count', 0),
                    'sha256': sha,
                    'mc': mc_versions(a['name'], rel.get('body')),
                    'loader': loader.group(1).lower() if loader else None,
                    '_key': f"{a['id']}:{a.get('updated_at')}",
                })
            versions.append({
                'version': version,
                'tag': tag,
                'title': rel.get('name') or tag,
                'date': rel.get('published_at') or rel.get('created_at'),
                'prerelease': bool(rel.get('prerelease')),
                'notes': (rel.get('body') or '').strip(),
                'url': rel.get('html_url'),
                'downloads': sum(f['downloads'] for f in files),
                'files': files,
            })
        versions.sort(key=lambda v: v['date'] or '', reverse=True)
        out.append({
            'id': item['id'],
            'kind': item.get('kind', 'mod'),
            'name': item.get('name') or item['id'],
            'description': item.get('description', ''),
            'source': item.get('source') or '',
            'repo': repo,
            'downloads': sum(v['downloads'] for v in versions),
            'releases': versions,
        })
    return out


def main(cfg_path, out_path):
    with open(cfg_path) as f:
        cfg = json.load(f)
    try:
        with open(out_path) as f:
            prev = json.load(f)
    except (OSError, ValueError):
        prev = {}
    import datetime as dt
    data = {
        'updated': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'resources': build(cfg, prev),
    }
    with open(out_path, 'w') as f:
        json.dump(data, f, indent=1)
    for r in data['resources']:
        log(f"{r['id']}: {len(r['releases'])} releases, {r['downloads']} downloads")


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
