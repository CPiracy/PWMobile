#!/usr/bin/env python3
"""Serve saved Android client resources from explicit local mounts."""

import argparse
import ssl
from pathlib import Path

from pwm.cdn.server import ResourceServer
from pwm.events import record


def main():
    """Start the standalone resource service on loopback."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="host name used by the local client")
    parser.add_argument("--port", type=int, default=8080, help="loopback HTTP or HTTPS port")
    parser.add_argument(
        "--mount",
        nargs=2,
        action="append",
        default=[],
        metavar=("PREFIX", "DIRECTORY"),
        help="map a URL prefix to a snapshot directory",
    )
    parser.add_argument(
        "--file",
        nargs=2,
        action="append",
        default=[],
        metavar=("URL", "FILE"),
        help="map one URL to a local file ahead of directory mounts",
    )
    parser.add_argument("--tls-cert", type=Path, help="certificate chain for the local host")
    parser.add_argument("--tls-key", type=Path, help="private key for the local HTTPS listener")
    parser.add_argument("--notice-config", type=Path, help="TOML file containing server.notice")
    args = parser.parse_args()
    if not (args.mount or args.file):
        parser.error("Provide at least one --mount or --file")
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert and --tls-key are required together")
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    try:
        notice = None
        if args.notice_config:
            from pwm.config.documents import ConfigFiles

            notice = ConfigFiles.load([args.notice_config]).model.server.notice
            if notice is None:
                parser.error("--notice-config requires [server.notice]")
        with ResourceServer(("127.0.0.1", args.port), args.host, args.mount, args.file, notice=notice) as server:
            if args.tls_cert:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(args.tls_cert, args.tls_key)
                server.socket = context.wrap_socket(
                    server.socket,
                    server_side=True,
                    do_handshake_on_connect=False,
                )
            record("ready", host=args.host, port=server.server_port, tls=bool(args.tls_cert))
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as error:
        parser.exit(1, f"Resource server failed: {error}\n")


if __name__ == "__main__":
    main()
