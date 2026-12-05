#!/usr/bin/env python3
"""Mirror reviewed public Helm OCI bytes without rebuilding released charts."""
import argparse
import base64
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

POLICIES = {
    'among': ('pillars-infra/among-clusters', {
        'among-clusters': '3bc3bbb4-917a-42ff-ba83-6f83d9bfc013',
        'among-clusters-agent': '0216560a-a252-4598-8958-85ba8bf87f45',
        'among-clusters-hub': '2af8d637-344e-469d-a269-69a8927c4020',
        'among-clusters-headlamp': '58cbe857-c115-412a-a523-724ed213f90e'}),
    'advfab': ('pillars-infra/advanced-fabrics-core', {
        'advanced-fabric': '0d5740c9-fae5-48d1-863d-69f7da0820fd'})}
ALLOWED_REPOSITORIES = {
    'ghcr.io/' + owner + '/charts/' + name
    for product, (_, names) in POLICIES.items() for name in names
    for owner in (('advanced-fabrics', 'pillars-infra') if product == 'advfab' else ('re8ch', 'among-clusters', 'pillars-infra'))
}
HELM_CONFIG = 'application/vnd.cncf.helm.config.v1+json'
HELM_LAYER = 'application/vnd.cncf.helm.chart.content.v1.tar+gzip'
METADATA_LAYER = 'application/vnd.cncf.artifacthub.repository-metadata.layer.v1.yaml'
ACCEPT = 'application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json'
VERSION = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-[0-9A-Za-z.-]+)?')
SHA = re.compile(r'sha256:[0-9a-f]{64}')


def sha(data):
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def validate(plan, product, root):
    repository, charts = POLICIES[product]
    if plan.get('version') != 1 or plan.get('product') != product or plan.get('repository') != repository:
        raise ValueError('plan product/repository identity mismatch')
    if {c['name'] for c in plan['charts']} != set(charts) or len(plan['charts']) != len(charts):
        raise ValueError('plan must contain exactly the reviewed product charts')
    for c in plan['charts']:
        name = c['name']
        if c['destination'] != 'ghcr.io/pillars-infra/charts/' + name or c['repositoryID'] != charts[name]:
            raise ValueError('destination or Artifact Hub repository ID is not allowed')
        metadata = root / c['metadata']
        if metadata.is_symlink() or not metadata.is_file() or not metadata.resolve().is_relative_to(root.resolve()):
            raise ValueError('metadata must be a regular file inside the checkout')
        if re.findall(r'^repositoryID:\s*(\S+)\s*$', metadata.read_text(), re.M) != [c['repositoryID']]:
            raise ValueError('metadata repository ID mismatch')
        if c.get('metadataDigest') != sha(metadata.read_bytes()):
            raise ValueError('reviewed metadata bytes changed')
        seen = set()
        for v in c['versions']:
            allowed = ['ghcr.io/advanced-fabrics/charts/' + name] if product == 'advfab' else [
                'ghcr.io/re8ch/charts/' + name, 'ghcr.io/among-clusters/charts/' + name]
            if v['source'] not in allowed or not VERSION.fullmatch(v['tag']) or not SHA.fullmatch(v['digest']):
                raise ValueError('source, version or digest is not allowed')
            if v['tag'] in seen:
                raise ValueError('duplicate reviewed version')
            seen.add(v['tag'])
        if not seen:
            raise ValueError('reviewed chart has no released versions')
    return plan


class RegistryRedirect(urllib.request.HTTPRedirectHandler):
    """Allow HTTPS blob storage redirects without forwarding owner credentials."""
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        old = urllib.parse.urlsplit(request.full_url)
        new = urllib.parse.urlsplit(urllib.parse.urljoin(request.full_url, newurl))
        if new.scheme != 'https' or new.username is not None or new.password is not None:
            raise ValueError('registry redirects must use HTTPS without URL credentials')
        same_origin = (old.scheme, old.hostname, old.port or 443) == (new.scheme, new.hostname, new.port or 443)
        if not same_origin and not (old.hostname == 'ghcr.io' and '/blobs/' in old.path and request.get_method() in ('GET', 'HEAD')):
            raise ValueError('cross-origin redirects are allowed only for registry blob downloads')
        redirected = super().redirect_request(request, fp, code, msg, headers, newurl)
        if redirected is not None and not same_origin:
            for name in list(redirected.headers) + list(redirected.unredirected_hdrs):
                if name.lower() in ('authorization', 'proxy-authorization'):
                    redirected.remove_header(name)
        return redirected


class Registry:
    def __init__(self):
        self.tokens = {}
        self.lock = threading.Lock()
        self.opener = urllib.request.build_opener(RegistryRedirect())

    def get(self, repository, path, *, destination=False):
        if repository not in ALLOWED_REPOSITORIES:
            raise ValueError('only exact reviewed GHCR repositories are supported')
        repo = repository.partition('/')[2]
        cache_key = (repo, destination)
        with self.lock:
            token = self.tokens.get(cache_key)
            if token is None:
                query = urllib.parse.urlencode({'service': 'ghcr.io', 'scope': 'repository:' + repo + (':pull,push' if destination else ':pull')})
                headers = {}
                if destination:
                    actor, credential = os.environ.get('GITHUB_ACTOR'), os.environ.get('GHCR_TOKEN')
                    if not actor or not credential:
                        raise ValueError('destination readback requires the owner workflow credential')
                    headers['Authorization'] = 'Basic ' + base64.b64encode((actor + ':' + credential).encode()).decode()
                with self.opener.open(urllib.request.Request('https://ghcr.io/token?' + query, headers=headers), timeout=30) as r:
                    token = json.load(r)['token']
                self.tokens[cache_key] = token
        request = urllib.request.Request('https://ghcr.io/v2/' + repo + path, headers={'Authorization': 'Bearer ' + token, 'Accept': ACCEPT})
        try:
            with self.opener.open(request, timeout=45) as r:
                data = r.read()
                digest = r.headers.get('Docker-Content-Digest')
                if digest is not None and sha(data) != digest:
                    raise ValueError('registry manifest body does not match its digest')
                return data
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise ValueError('registry access failed with HTTP ' + str(exc.code)) from None


def source_manifest(registry, chart, version):
    data = registry.get(version['source'], '/manifests/' + version['digest'])
    if data is None or sha(data) != version['digest']:
        raise ValueError('reviewed source manifest is missing or changed')
    manifest = json.loads(data)
    config = manifest.get('config', {})
    if manifest.get('schemaVersion') != 2 or not SHA.fullmatch(config.get('digest', '')) or config.get('mediaType') != HELM_CONFIG or sum(l.get('mediaType') == HELM_LAYER for l in manifest.get('layers', [])) != 1:
        raise ValueError('source is not a released Helm chart manifest')
    payload = registry.get(version['source'], '/blobs/' + config['digest'])
    if payload is None or sha(payload) != config['digest']:
        raise ValueError('source Helm configuration digest mismatch')
    metadata = json.loads(payload)
    if metadata.get('name') != chart['name'] or metadata.get('version') != version['tag']:
        raise ValueError('source chart name/version differs from the reviewed tag')
    # Check that the original public semver tag still binds these exact bytes.
    tagged = registry.get(version['source'], '/manifests/' + version['tag'])
    if tagged is None or sha(tagged) != version['digest']:
        raise ValueError('source tag no longer binds the reviewed manifest')


def preflight(plan, registry):
    def inspect(pair):
        chart, version = pair
        source_manifest(registry, chart, version)
        current = registry.get(chart['destination'], '/manifests/' + version['tag'], destination=True)
        if current is not None and sha(current) != version['digest']:
            raise ValueError('destination version already exists with different bytes')
        return {'chart': chart['name'], 'source': version['source'], 'destination': chart['destination'],
                'tag': version['tag'], 'digest': version['digest'], 'action': 'identical' if current is not None else 'copy'}
    pairs = [(c, v) for c in plan['charts'] for v in c['versions']]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(inspect, pairs))


def write_receipt(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with os.fdopen(fd, 'w') as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump(value, f, indent=2)


def run(plan, root, registry, actions, auth_config, receipt, receipt_path):
    with tempfile.TemporaryDirectory(prefix='chart-mirror-anonymous-') as temporary:
        anonymous = Path(temporary) / 'registry.json'
        anonymous.write_text('{"auths":{}}')
        anonymous.chmod(0o600)
        for action in actions:
            # Recheck immediately before any write. The dedicated owner workflow
            # concurrency group serializes this job; unrelated publishers must be
            # paused during a maintenance run. OCI tags have no portable CAS.
            current = registry.get(action['destination'], '/manifests/' + action['tag'], destination=True)
            if current is not None and sha(current) != action['digest']:
                raise ValueError('destination changed after preflight; refusing overwrite')
            if current is None:
                subprocess.run(['oras', 'copy', '--from-registry-config', str(anonymous), '--to-registry-config', str(auth_config),
                                action['source'] + '@' + action['digest'], action['destination'] + ':' + action['tag']],
                               check=True, capture_output=True, text=True, timeout=180)
            copied = registry.get(action['destination'], '/manifests/' + action['tag'], destination=True)
            if copied is None or sha(copied) != action['digest']:
                raise ValueError('destination readback does not match the reviewed source digest')
            receipt['versions'].append({**action, 'verified': True})
            write_receipt(receipt_path, receipt)


def publish_metadata(plan, root, registry, auth_config, receipt, receipt_path):
    for chart in plan['charts']:
        # This sole mutable tag is publisher metadata, never a chart version.
        subprocess.run(['oras', 'push', '--registry-config', str(auth_config), chart['destination'] + ':artifacthub.io',
                        '--annotation', 'org.opencontainers.image.source=https://github.com/' + plan['repository'],
                        '--config', '/dev/null:application/vnd.cncf.artifacthub.config.v1+yaml',
                        chart['metadata'] + ':' + METADATA_LAYER], check=True, capture_output=True, text=True, timeout=120, cwd=root)
        manifest = registry.get(chart['destination'], '/manifests/artifacthub.io', destination=True)
        layers = [l for l in json.loads(manifest)['layers'] if l['mediaType'] == METADATA_LAYER]
        if len(layers) != 1:
            raise ValueError('repository metadata layer is missing or ambiguous')
        payload = registry.get(chart['destination'], '/blobs/' + layers[0]['digest'], destination=True)
        if payload is None or sha(payload) != chart['metadataDigest']:
            raise ValueError('published repository metadata differs from reviewed bytes')
        receipt['metadata'].append({'chart': chart['name'], 'repositoryID': chart['repositoryID'], 'digest': sha(manifest), 'verified': True})
        write_receipt(receipt_path, receipt)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--product', choices=POLICIES, required=True)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--expected-plan-digest', required=True)
    parser.add_argument('--registry-config', type=Path, required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--metadata-only', action='store_true', help='bootstrap only reviewed publisher metadata; creates no Helm versions')
    args = parser.parse_args()
    if args.metadata_only and not args.apply:
        parser.error('--metadata-only requires explicit --apply')
    root = Path(__file__).resolve().parents[2]
    raw = args.plan.read_bytes()
    if sha(raw) != args.expected_plan_digest:
        raise ValueError('plan differs from the accepted digest')
    plan = validate(json.loads(raw), args.product, root)
    if os.environ.get('GITHUB_REPOSITORY', '').lower() != plan['repository']:
        raise ValueError('mirror must run in the product-owned repository workflow')
    receipt = {'version': 1, 'product': args.product, 'planDigest': sha(raw), 'mode': 'apply' if args.apply else 'preview',
               'versions': [], 'metadata': [], 'completed': False, 'runtimeReleaseCreated': False}
    registry = Registry()
    try:
        actions = []
        if args.metadata_only:
            receipt['mode'] = 'metadata-only'
            publish_metadata(plan, root, registry, args.registry_config, receipt, args.receipt)
        else:
            actions = preflight(plan, registry)
            if args.apply:
                run(plan, root, registry, actions, args.registry_config, receipt, args.receipt)
                publish_metadata(plan, root, registry, args.registry_config, receipt, args.receipt)
            else:
                receipt['preview'] = actions
        receipt['completed'] = True
    except Exception as exc:
        receipt['errorType'] = type(exc).__name__
        raise
    finally:
        write_receipt(args.receipt, receipt)
    print(json.dumps({'product': args.product, 'mode': receipt['mode'], 'versions': len(actions), 'completed': True}))


if __name__ == '__main__':
    os.umask(0o077)
    main()
