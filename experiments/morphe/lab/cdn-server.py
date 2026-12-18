"""Serve the lab CDN mirror over HTTP or HTTPS for the patched client."""

import argparse
import http.server
import os
import ssl
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--root", required=True, type=Path, help="mirror root with 1799/ inside")
parser.add_argument("--port", type=int, default=19544)
parser.add_argument("--cert", type=Path, help="server PEM chain; enables HTTPS")
parser.add_argument("--key", type=Path, help="server key for --cert")
args = parser.parse_args()

os.chdir(args.root)
httpd = http.server.HTTPServer(("0.0.0.0", args.port), http.server.SimpleHTTPRequestHandler)
if args.cert:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(args.cert, args.key)
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
print(f"CDN on 0.0.0.0:{args.port} tls={bool(args.cert)}", flush=True)
httpd.serve_forever()
