#!/usr/bin/env python3
"""Owner-operated Service export controls; no Hub admin credential required."""
import argparse
import json
import os
import re
import subprocess
import sys

RESOURCES = {'services': 'services', 'peers': 'peers.peering.re8ch.com', 'links': 'authenticatedlinks.peering.re8ch.com', 'exports': 'serviceadvertisements.peering.re8ch.com'}

def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--version', action='version', version='amongctl 0.1.0-dev')
    p.add_argument('--kubeconfig', required=True)
    p.add_argument('--context', required=True)
    p.add_argument('--namespace', required=True)
    p.add_argument('--receipt', help='Private JSON evidence output, created with mode 0600')
    s = p.add_subparsers(dest='command', required=True)
    status = s.add_parser('status')
    status.add_argument('--resource', choices=RESOURCES, default='services')
    edit = s.add_parser('export')
    edit.add_argument('service')
    edit.add_argument('--enabled', choices=('true', 'false'))
    edit.add_argument('--ttl-seconds', type=int)
    edit.add_argument('--apply', action='store_true', help='Otherwise perform actual server dry-run')
    edit.add_argument('--expected-cluster-uid')
    edit.add_argument('--expected-service-uid')
    return p

def dns_label(value, field):
    # DNS1123 allows numeric-leading Services on relaxed-name clusters while
    # remaining safe as a kubectl positional resource name on every cluster.
    if not isinstance(value, str) or len(value) > 63 or not re.fullmatch(r'[a-z0-9](?:[-a-z0-9]*[a-z0-9])?', value):
        raise ValueError(field + ' must be a Kubernetes DNS label (1-63 lowercase letters, digits or hyphens)')


def run(a):
    dns_label(a.namespace, 'namespace')
    if a.command == 'export':
        dns_label(a.service, 'Service name')
    def kube(*args):
        r = subprocess.run(['kubectl', '--kubeconfig=' + a.kubeconfig, '--context=' + a.context, '--request-timeout=20s', *args], capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise ValueError(r.stderr.strip() or 'kubectl failed')
        return json.loads(r.stdout)
    if a.command == 'export':
        if a.enabled is None and a.ttl_seconds is None:
            raise ValueError('At least one export change is required')
        if a.ttl_seconds is not None and not 30 <= a.ttl_seconds <= 86400:
            raise ValueError('ttl-seconds must be between 30 and 86400')
        if a.apply and (not a.expected_cluster_uid or not a.expected_service_uid):
            raise ValueError('--apply requires --expected-cluster-uid and --expected-service-uid from the preview')
    cluster = kube('get', 'service', 'kubernetes', '-n', 'default', '-o', 'json')['metadata']['uid']
    result = {'version': 1, 'context': a.context, 'namespace': a.namespace, 'clusterUID': cluster}
    if a.command == 'status':
        document = kube('get', RESOURCES[a.resource], '-n', a.namespace, '-o', 'json')
        # Output deliberately excludes Secret objects and kubeconfig credentials.
        result.update(resource=a.resource, items=document['items'])
        return result
    service = kube('get', 'service', a.service, '-n', a.namespace, '-o', 'json')
    metadata = service['metadata']
    result.update(service=a.service, serviceUID=metadata['uid'], previousResourceVersion=metadata['resourceVersion'])
    if a.expected_cluster_uid and a.expected_cluster_uid != cluster:
        raise ValueError('Target cluster UID does not match preview')
    if a.expected_service_uid and a.expected_service_uid != metadata['uid']:
        raise ValueError('Target Service UID does not match preview')
    labels = {}; annotations = {}
    if a.enabled is not None:
        labels['peering.re8ch.com/advertise'] = 'true' if a.enabled == 'true' else None
    if a.ttl_seconds is not None:
        annotations['peering.re8ch.com/ttl-seconds'] = str(a.ttl_seconds)
    patch = {'metadata': {'uid': metadata['uid'], 'resourceVersion': metadata['resourceVersion'], 'labels': labels, 'annotations': annotations}}
    args = ['patch', 'service', a.service, '-n', a.namespace, '--type=merge', '-p', json.dumps(patch), '-o', 'json']
    if not a.apply:
        args += ['--dry-run=server']
    changed = kube(*args)
    observed = kube('get', 'service', a.service, '-n', a.namespace, '-o', 'json') if a.apply else changed
    assert observed['metadata']['uid'] == metadata['uid'], 'Service was replaced'
    for key, value in labels.items():
        if observed['metadata'].get('labels', {}).get(key) != value:
            raise ValueError('Export label readback differs from requested value')
    for key, value in annotations.items():
        if observed['metadata'].get('annotations', {}).get(key) != value:
            raise ValueError('Export TTL readback differs from requested value')
    result.update(delivery='applied' if a.apply else 'server-dry-run', requestedPatch=patch, observedMetadata=observed['metadata'], functionalVerification='unverified')
    return result

def main():
    a = parser().parse_args()
    try:
        result = run(a)
        body = json.dumps(result, indent=2) + '\n'
        if a.receipt:
            fd = os.open(a.receipt, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            with os.fdopen(fd, 'w') as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(body)
        print(body, end='')
    except (ValueError, OSError, subprocess.SubprocessError, KeyError, AssertionError) as exc:
        print(json.dumps({'error': str(exc)}), file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(main())
