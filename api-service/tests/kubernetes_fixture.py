"""Synthetic HTTPS adapter for protocol QA; never a Kubernetes/business substitute."""
import copy
import http.server
import json
import os
from pathlib import Path
import ssl
import sys
import threading
import urllib.parse

if os.environ.get('NETWORK_QA_ISOLATED') != '1':
    raise SystemExit('Explicit isolated synthetic QA profile required')

LOCK = threading.Lock()
REVISION = 1
OBJECTS = {}
AF = '/apis/networking.advfab.org/v1alpha1/advancedfabrics/advanced-fabric'
OBJECTS[AF] = {'metadata': {'name': 'advanced-fabric', 'uid': 'synthetic-fabric', 'resourceVersion': '1', 'annotations': {}},
               'spec': {'mode': 'observe-only', 'applyEnabled': False, 'componentAPI': {'validitySeconds': 120}}}
for resource, name, spec in [('peers', 'peer-demo', {'suspended': False}), ('peerpolicies', 'policy-demo', {'maxAdvertisements': 2})]:
    path = f'/apis/peering.re8ch.com/v1alpha1/namespaces/peering/{resource}/{name}'
    OBJECTS[path] = {'metadata': {'name': name, 'uid': 'synthetic-' + name, 'resourceVersion': '1', 'annotations': {}}, 'spec': spec, 'status': {'state': 'Ready'}}
OBJECTS['/api/v1/namespaces/apps/services/service-demo'] = {
    'metadata': {'name': 'service-demo', 'uid': 'synthetic-service', 'resourceVersion': '1',
                 'labels': {'peering.re8ch.com/advertise': 'true'}, 'annotations': {'peering.re8ch.com/ttl-seconds': '90'}}}

def merge(target, patch):
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    target = copy.deepcopy(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            target.pop(key, None)
        else:
            target[key] = merge(target.get(key), value)
    return target

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass  # Never record Authorization headers or synthetic token values.

    def respond(self, status, value):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        with LOCK:
            if path in OBJECTS:
                return self.respond(200, OBJECTS[path])
            if '/proxy/' in path:
                return self.respond(200, {'ready': True, 'apiVersion': 'v1', 'subjects': [], 'relationships': [], 'episodes': []})
            if path.endswith(('/services', '/peers', '/peerpolicies', '/authenticatedlinks', '/serviceadvertisements', '/importedservices', '/clusteridentities')):
                return self.respond(200, {'items': [v for k, v in OBJECTS.items() if k.rsplit('/', 1)[0] == path]})
        self.respond(404, {'reason': 'NotFound'})

    def do_PATCH(self):
        global REVISION
        parsed = urllib.parse.urlsplit(self.path)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 1024 * 1024:
                return self.respond(413, {'reason': 'TooLarge'})
            patch = json.loads(self.rfile.read(size))
        except (ValueError, json.JSONDecodeError):
            return self.respond(400, {'reason': 'BadRequest'})
        with LOCK:
            current = OBJECTS.get(parsed.path)
            if current is None:
                return self.respond(404, {'reason': 'NotFound'})
            if any(patch.get('metadata', {}).get(k) != current['metadata'][k] for k in ('uid', 'resourceVersion')):
                return self.respond(409, {'reason': 'Conflict'})
            changed = merge(current, patch)
            dry = urllib.parse.parse_qs(parsed.query).get('dryRun') == ['All']
            if not dry:
                REVISION += 1
                changed['metadata']['resourceVersion'] = str(REVISION)
                OBJECTS[parsed.path] = changed
            self.respond(200, changed)

if __name__ == '__main__':
    # Explicit loopback TLS with a private synthetic test CA; verification stays enabled.
    port = int(os.environ.get('FIXTURE_PORT', '18444'))
    server = http.server.ThreadingHTTPServer(('127.0.0.1', port), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(sys.argv[1], sys.argv[2])
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
