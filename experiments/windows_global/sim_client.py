#!/usr/bin/env python3
"""Exercise the Global game protocol end to end without a native client.

Register an account over the lab API, redeem a one-use game ticket, then drive
the native wire protocol (GC_SESSION -> CG_LOGIN -> GC_LOGIN_RET) against the
game TCP port. This removes the dependency on an interactive Windows client
click for protocol-level verification.

Args:
    --api-host: API host as reachable from this machine (default 127.0.0.1).
    --api-port: API port (default 8061).
    --game-host: Game TCP host (default 127.0.0.1).
    --game-port: Game TCP port (default 3341).
    --account: Account id to register and log in (default simclient1).
    --password: Password, 12-128 printable characters (default simclientpass1).

Returns:
    Exit code 0 once GC_LOGIN_RET carries f1=0, 1 otherwise.
"""

import argparse
import json
import socket
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib


def log(message):
    """Print a timestamped step to stdout."""
    print(time.strftime("%H:%M:%S") + " " + message, flush=True)


def http_post(url, data, headers):
    """POST JSON and return the HTTP status and raw body."""
    body = json.dumps(data).encode() if data is not None else b""
    request = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def read_frame(stream_socket):
    """Read one 6-byte-header frame: length(4) messageID(2) body."""
    header = b""
    while len(header) < 6:
        chunk = stream_socket.recv(6 - len(header))
        if not chunk:
            return None
        header += chunk
    length, message = struct.unpack("!IH", header)
    body = b""
    while len(body) < length - 6:
        chunk = stream_socket.recv(length - 6 - len(body))
        if not chunk:
            break
        body += chunk
    return message, body


def send_frame(stream_socket, message, body, sequence=0):
    """Send one 14-byte-header frame: length(4) messageID(2) seq(4) crc(4) body."""
    crc = zlib.crc32(body) & 0xFFFFFFFF
    stream_socket.sendall(
        struct.pack("!IHI", len(body) + 14, message, sequence)
        + struct.pack("!I", crc)
        + body
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-host", default="127.0.0.1")
    parser.add_argument("--api-port", type=int, default=8061)
    parser.add_argument("--game-host", default="127.0.0.1")
    parser.add_argument("--game-port", type=int, default=3341)
    parser.add_argument("--account", default="simclient1")
    parser.add_argument("--password", default="simclientpass1")
    args = parser.parse_args()

    base = f"http://{args.api_host}:{args.api_port}"

    status, resp = http_post(f"{base}/accounts",
                             {"account_id": args.account, "password": args.password}, {})
    log(f"REGISTER status={status} resp={resp.decode()[:120]}")
    if status not in (201, 409):
        log("REGISTER FAILED")
        return 1

    status, resp = http_post(f"{base}/session",
                             {"account_id": args.account, "password": args.password}, {})
    log(f"LOGIN status={status} resp={resp.decode()[:120]}")
    if status not in (200, 201):
        log("LOGIN FAILED")
        return 1
    token = json.loads(resp.decode()).get("token", "")
    if not token:
        log("NO TOKEN in login response")
        return 1
    log(f"TOKEN len={len(token)}")

    status, resp = http_post(f"{base}/game/tickets", {"request": "ticket"},
                             {"Authorization": "Bearer " + token})
    log(f"TICKET status={status} resp={resp.decode()[:120]}")
    if status != 201:
        log("TICKET FAILED")
        return 1
    ticket = json.loads(resp.decode()).get("ticket", "").encode("utf-8")
    if len(ticket) != 32:
        log(f"TICKET INVALID len={len(ticket)}")
        return 1
    log(f"TICKET hex={ticket.hex()}")

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(10)
    sock.connect((args.game_host, args.game_port))
    log(f"CONNECTED {args.game_host}:{args.game_port}")

    frame = read_frame(sock)
    if frame is None or frame[0] != 10001:
        log(f"NO_GC_SESSION frame={frame}")
        sock.close()
        return 1
    log(f"GC_SESSION body hex={frame[1].hex()}")

    cg_login = b"\x32" + bytes([len(ticket)]) + ticket
    send_frame(sock, 10002, cg_login, sequence=1)
    log("CG_LOGIN SENT")

    sock.settimeout(10)
    frame = read_frame(sock)
    if frame is None:
        log("NO_GC_LOGIN_RET")
        sock.close()
        return 1
    message, body = frame
    log(f"GC_LOGIN_RET msgid={message} body hex={body[:200].hex()}")
    sock.close()

    if message != 10003 or not body or body[0] != 8:
        log("UNEXPECTED GC_LOGIN_RET FORMAT")
        return 1
    result = body[1]
    if result == 0:
        log("LOGIN SUCCESS - PROTOCOL VERIFIED AUTOMATICALLY")
        return 0
    log(f"LOGIN REJECTED f1={result}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
