#!/usr/bin/env python3
"""Prepare/apply the bounded Helm 4 Agent strategy migration with owner UID fencing."""
import argparse
import json
import os
from pathlib import Path
import subprocess

p = argparse.ArgumentParser(description=__doc__)
for key in ('kubeconfig', 'context', 'namespace', 'release', 'receipt'):
    p.add_argument('--' + key, required=True)
p.add_argument('--apply', action='store_true')
p.add_argument('--expected-uid')
a = p.parse_args()
os.umask(0o077)
k = ['kubectl', '--kubeconfig', a.kubeconfig, '--context', a.context, '--request-timeout=30s']
def run(*args):
    r = subprocess.run(k + list(args), capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise ValueError('Kubernetes rejected the migration request')
    return json.loads(r.stdout)

result = {'applied': False, 'namespace': a.namespace, 'release': a.release}
try:
    d = run('get', 'deployment', 'among-clusters-agent', '-n', a.namespace, '-o', 'json')
    m = d['metadata']; annotations = m.get('annotations', {})
    if annotations.get('meta.helm.sh/release-name') != a.release or annotations.get('meta.helm.sh/release-namespace') != a.namespace:
        raise ValueError('Agent belongs to another Helm installation')
    uid = m['uid']
    if a.apply and (not a.expected_uid or a.expected_uid != uid):
        raise ValueError('apply requires the prepared Deployment UID')
    result.update(deploymentUID=uid, previous=d['spec'].get('strategy'), desired={'type': 'Recreate'})
    patch = {'metadata': {'uid': uid, 'resourceVersion': m['resourceVersion']}, 'spec': {'strategy': {'type': 'Recreate', 'rollingUpdate': None}}}
    args = ['patch', 'deployment', 'among-clusters-agent', '-n', a.namespace, '--type=merge', '-p', json.dumps(patch), '-o', 'json']
    if not a.apply: args += ['--dry-run=server']
    observed = run(*args)
    if observed['metadata']['uid'] != uid or observed['spec']['strategy'] != {'type': 'Recreate'}:
        raise ValueError('strategy readback differs from the reviewed migration')
    result['applied'] = a.apply
except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
    result['error'] = str(error)
finally:
    receipt = Path(a.receipt)
    fd = os.open(receipt, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as stream: json.dump(result, stream, sort_keys=True)
if 'error' in result: p.exit(1, result['error'] + '\n')
print(json.dumps(result, sort_keys=True))
