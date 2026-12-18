"""Local CONNECT relay adding upstream proxy authentication for the guest.

The emulator's built-in -http-proxy made the stock client self-kill during
SDK init; a plain local relay plus the guest global http_proxy setting works.
Google/integrity hosts must stay direct via the global exclusion list,
otherwise the client also self-kills.

Usage: python3 proxy-relay.py <proxy-env-file> [listen-port]
The env file holds ADDR, US_PORT, AUTH_USER, AUTH_PASS (never commit it).
"""
import base64
import os
import socket
import socketserver
import sys
import threading

env = {}
with open(sys.argv[1]) as f:
    for line in f:
        if "=" in line:
            k, v = line.strip().split("=", 1)
            env[k] = v
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8899
UPSTREAM = (env["ADDR"], int(env.get("US_PORT", "4000")))
AUTH = "Basic " + base64.b64encode(
    f'{env["AUTH_USER"]}:{env["AUTH_PASS"]}'.encode()).decode()


def pipe(a, b):
    """Forward bytes until either side closes, then half-close both."""
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class Relay(socketserver.BaseRequestHandler):
    """CONNECT tunnels and plain requests with upstream authentication."""

    def handle(self):
        client = self.request
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = client.recv(65536)
            if not chunk:
                return
            head += chunk
        line, rest = head.split(b"\r\n", 1)
        parts = line.decode().split()
        if parts[0] == "CONNECT":
            target = parts[1]
            up = socket.create_connection(UPSTREAM, timeout=15)
            up.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n"
                       f"Proxy-Authorization: {AUTH}\r\n\r\n".encode())
            reply = b""
            while b"\r\n\r\n" not in reply:
                chunk = up.recv(65536)
                if not chunk:
                    return
                reply += chunk
            status = reply.split(b"\r\n", 1)[0]
            client.sendall(status + b"\r\n\r\n")
            if b" 200 " not in status:
                return
            leftover = reply.split(b"\r\n\r\n", 1)[1]
            if leftover:
                client.sendall(leftover)
        else:
            up = socket.create_connection(UPSTREAM, timeout=15)
            up.sendall(line + b"\r\nProxy-Authorization: " + AUTH.encode()
                       + b"\r\n" + rest)
        threading.Thread(target=pipe, args=(client, up), daemon=True).start()
        pipe(up, client)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":
    print(f"relay on 127.0.0.1:{PORT}", flush=True)
    Server(("127.0.0.1", PORT), Relay).serve_forever()
