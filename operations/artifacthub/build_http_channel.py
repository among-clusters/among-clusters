#!/usr/bin/env python3
"""Build a complete HTTP Helm channel from exact previously released OCI bytes."""
import argparse
import hashlib
import json
import re
from pathlib import Path
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

import mirror_charts as mirror

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from update_helm_pages import update

BASES = {'advfab': 'https://pillars-infra.github.io/advanced-fabrics-core',
         'among': 'https://pillars-infra.github.io/among-clusters'}


class PagesRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(urllib.parse.urljoin(request.full_url, newurl))
        if parsed.scheme != 'https' or parsed.hostname != 'pillars-infra.github.io' or parsed.username is not None:
            raise ValueError('Pages readback redirected outside its exact HTTPS origin')
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def http_get(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname != 'pillars-infra.github.io' or parsed.username is not None or parsed.port not in (None, 443) or parsed.query or parsed.fragment:
        raise ValueError('HTTP history must use the exact credential-free Pages HTTPS origin')
    if not re.fullmatch(r'/(?:advanced-fabrics-core|among-clusters/among-clusters(?:-agent|-hub|-headlamp)?)/(?:index\.yaml|[a-z0-9.-]+\.tgz)', parsed.path):
        raise ValueError('HTTP history path is outside the product channels')
    try:
        with urllib.request.build_opener(PagesRedirect()).open(url, timeout=60) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise ValueError('Pages readback failed with HTTP ' + str(exc.code)) from None


def previous(pages, name, base, *, initial=False):
    body = http_get(base + '/index.yaml')
    if body is None:
        if initial:
            return
        raise ValueError('append requires the existing complete HTTP index')
    index = json.loads(body)
    if index.get('apiVersion') != 'v1' or set(index.get('entries', {})) != {name}:
        raise ValueError('unexpected prior HTTP repository')
    entries = index['entries'][name]
    if not entries or len(entries) > 1000:
        raise ValueError('prior HTTP repository has an invalid version count')
    seen = set()
    for entry in entries:
        version, digest = entry['version'], entry['digest']
        if not mirror.VERSION.fullmatch(version) or version in seen or not mirror.SHA.fullmatch('sha256:' + digest):
            raise ValueError('invalid prior HTTP version or archive digest')
        seen.add(version)
        filename = name + '-' + version + '.tgz'
        url = base + '/' + filename
        if entry.get('urls') != [url]:
            raise ValueError('prior archive URL is outside the canonical HTTP channel')
        archive = http_get(url)
        if archive is None or hashlib.sha256(archive).hexdigest() != digest:
            raise ValueError('prior HTTP archive is missing or changed')
        (pages / filename).write_bytes(archive)
    (pages / 'index.yaml').write_bytes(body)


def collect(chart, versions, temporary, registry):
    archives = []
    for version in versions:
        mirror.source_manifest(registry, chart, version)
        manifest = json.loads(registry.get(version['source'], '/manifests/' + version['digest']))
        layer = next(x for x in manifest['layers'] if x['mediaType'] == mirror.HELM_LAYER)
        if not mirror.SHA.fullmatch(layer['digest']):
            raise ValueError('invalid released chart layer digest')
        body = registry.get(version['source'], '/blobs/' + layer['digest'])
        if body is None or mirror.sha(body) != layer['digest']:
            raise ValueError('released Helm archive differs from its OCI layer digest')
        archive = temporary / (chart['name'] + '-' + version['tag'] + '.tgz')
        archive.write_bytes(body)
        archives.append(str(archive) + '=' + layer['digest'].removeprefix('sha256:'))
    return archives


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--product', choices=BASES, required=True)
    p.add_argument('--chart', help='single product chart for append-release')
    p.add_argument('--plan', type=Path, required=True)
    p.add_argument('--expected-plan-digest', required=True)
    p.add_argument('--pages', type=Path, required=True)
    p.add_argument('--receipt', type=Path, required=True)
    p.add_argument('--mode', choices=('reviewed-history', 'append-release'), required=True)
    p.add_argument('--version')
    p.add_argument('--expected-manifest-digest')
    args = p.parse_args()
    raw = args.plan.read_bytes()
    if mirror.sha(raw) != args.expected_plan_digest:
        raise ValueError('historical plan differs from the accepted digest')
    plan = mirror.validate(json.loads(raw), args.product, ROOT)
    names = {chart['name'] for chart in plan['charts']}
    if args.mode == 'append-release':
        if args.chart not in names or not args.version or not mirror.VERSION.fullmatch(args.version) or not args.expected_manifest_digest or not mirror.SHA.fullmatch(args.expected_manifest_digest):
            raise ValueError('append requires a product chart, released semantic version and accepted manifest digest')
    if args.pages.exists():
        raise ValueError('HTTP output must be a fresh directory')
    args.pages.mkdir(parents=True)
    results = []
    registry = mirror.Registry()
    for chart in plan['charts']:
        name = chart['name']
        suffix = '/' + name if args.product == 'among' else ''
        base = BASES[args.product] + suffix
        pages = args.pages / name if args.product == 'among' else args.pages
        pages.mkdir(exist_ok=True)
        previous(pages, name, base, initial=args.mode == 'reviewed-history')
        versions = chart['versions'] if args.mode == 'reviewed-history' else []
        if args.mode == 'append-release' and name == args.chart:
            versions = [{'tag': args.version, 'source': 'ghcr.io/pillars-infra/charts/' + name, 'digest': args.expected_manifest_digest}]
        with tempfile.TemporaryDirectory(prefix='released-helm-archives-') as directory:
            accepted = collect(chart, versions, Path(directory), registry)
            entry = update(pages, accepted, name, base, ROOT / chart['metadata'])
        entry.update(sourceVersions=versions, baseURL=base)
        results.append(entry)
    result = {'product': args.product, 'mode': args.mode, 'planDigest': mirror.sha(raw), 'charts': results, 'rebuiltArchives': False}
    mirror.write_receipt(args.receipt, result)
    print(json.dumps({'charts': len(results), 'versions': sum(len(r['versions']) for r in results), 'rebuiltArchives': False}))


if __name__ == '__main__':
    main()
