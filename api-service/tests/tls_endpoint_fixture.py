"""Synthetic HTTPS ingress for custom-CA HTTP-client tests; GET only."""
import http.client
import http.server
import os
import ssl
import sys

if os.environ.get('NETWORK_QA_ISOLATED') != '1':
    raise SystemExit('isolated synthetic profile required')

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        prefix, port = ('/fabric', 17891) if self.path.startswith('/fabric/') else ('/among', 17892)
        if not self.path.startswith(prefix + '/'):
            self.send_error(404)
            return
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        connection.request('GET', self.path[len(prefix):], headers={'Authorization': self.headers.get('Authorization', '')})
        response = connection.getresponse()
        body = response.read()
        self.send_response(response.status)
        self.send_header('Content-Type', response.getheader('Content-Type', 'application/json'))
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        connection.close()

server = http.server.ThreadingHTTPServer(('127.0.0.1', 18443), Handler)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(sys.argv[1], sys.argv[2])
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
