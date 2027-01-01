#!/usr/bin/env python3
"""Exercise the Global game protocol end to end without a native client.

Register an account over the lab API, redeem a one-use game ticket, then drive
the native wire protocol: GC_SESSION -> CG_LOGIN -> GC_LOGIN_RET, create or
select a role, and read the server's GC_ENTER_SCENE. This removes the
dependency on an interactive Windows client click for protocol-level
verification.

Args:
    --api-host: API host as reachable from this machine (default 127.0.0.1).
    --api-port: API port (default 8061).
    --game-host: Game TCP host (default 127.0.0.1).
    --game-port: Game TCP port (default 3341).
    --account: Account id to register and log in (default simclient1).
    --password: Password, 12-128 printable characters (default simclientpass1).
    --role-name: Character name for creation (default SimHero).
    --profession: Profession varint for creation (default 1).

Returns:
    Exit code 0 once GC_ENTER_SCENE is received, 1 otherwise.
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


def varint(value):
    """Encode a non-negative integer as a protobuf varint."""
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def skip_field(data, index):
    """Skip one protobuf field, returning the index after it."""
    tag = data[index]
    index += 1
    wire = tag & 0x07
    if wire == 0:
        while data[index] & 0x80:
            index += 1
        return index + 1
    if wire == 1:
        return index + 8
    if wire == 2:
        length = 0
        shift = 0
        while True:
            byte = data[index]
            index += 1
            length |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80:
                break
        return index + length
    if wire == 5:
        return index + 4
    raise ValueError(f"Unsupported wire type {wire}")


def parse_varint_fields(body):
    """Return {field_number: varint_value} for all varint fields in a message."""
    fields = {}
    index = 0
    while index < len(body):
        tag = body[index]
        number = tag >> 3
        wire = tag & 0x07
        if wire != 0:
            index = skip_field(body, index)
            continue
        index += 1
        value = 0
        shift = 0
        while True:
            byte = body[index]
            index += 1
            value |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80:
                break
        fields[number] = value
    return fields


def is_crypto(message):
    """Mirror the client's IsCryptoPacket for an opcode (see global_wire)."""
    mid = message & 0xFFFF
    if mid <= 1005:
        return not (1000 <= mid <= 1005 or mid in (1, 2))
    if mid in (10001, 10002, 10003):
        return False
    total = ((mid - 1009) & 0xFFFFFFFF) + 3
    return not (total > 0xFFFFFFFF and total & 0xFFFFFFFF != 0)


def decrypt_body(message, body, mask):
    """Undo the stand's XOR send mask on a masked opcode's body."""
    if mask is None or not is_crypto(message):
        return body
    return bytes(byte ^ mask[index % len(mask)] for index, byte in enumerate(body))


def xor_nonce(body, nonce):
    """XOR a crypto opcode's body with the ASCII session nonce (outgoing)."""
    key = str(nonce).encode("ascii")
    return bytes(byte ^ key[index % len(key)] for index, byte in enumerate(body))


def load_mask(path):
    """Read the stand's send mask file, or None when the path is omitted."""
    if not path:
        return None
    mask = open(path, "rb").read()
    if not 1 <= len(mask) <= 256:
        raise ValueError(f"Invalid mask length {len(mask)}")
    return mask


def find_enter_scene(sock, timeout=15.0, mask=None):
    """Read frames until GC_ENTER_SCENE (10954) arrives, summarizing the rest.

    Masked opcodes are decrypted with the stand's send mask before logging.

    Returns:
        The GC_ENTER_SCENE body, or None on timeout or disconnect.
    """
    deadline = time.time() + timeout
    sock.settimeout(1.0)
    count = 0
    while time.time() < deadline:
        try:
            frame = read_frame(sock)
        except socket.timeout:
            continue
        except OSError:
            return None
        if frame is None:
            return None
        message, body = frame
        count += 1
        if message == 10954:
            plain = decrypt_body(message, body, mask) if mask else body
            log(f"GC_ENTER_SCENE body_len={len(plain)} hex={plain[:120].hex()}")
            return plain
        plain = decrypt_body(message, body, mask) if mask else body
        log(f"  frame#{count} msgid={message} len={len(plain)} hex={plain[:40].hex()}")
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-host", default="127.0.0.1")
    parser.add_argument("--api-port", type=int, default=8061)
    parser.add_argument("--game-host", default="127.0.0.1")
    parser.add_argument("--game-port", type=int, default=3341)
    parser.add_argument("--account", default="simclient1")
    parser.add_argument("--password", default="simclientpass1")
    parser.add_argument("--role-name", default="SimHero")
    parser.add_argument("--profession", type=int, default=1)
    parser.add_argument("--sex", type=int, default=0,
                        help="Character sex varint (0 in the lab scenarios)")
    parser.add_argument("--mask-file", default=None,
                        help="Stand send-mask file for decrypting masked opcodes")
    parser.add_argument("--lab-login", action="store_true",
                        help="Send the account name in CG_LOGIN field 5 (debug client route) instead of a 32-byte ticket")
    args = parser.parse_args()
    mask = load_mask(args.mask_file)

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

    ticket = None
    if not args.lab_login:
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
    else:
        log("LAB LOGIN MODE: using account name in CG_LOGIN field 5")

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
    # f1 of GC_SESSION is the session nonce used to XOR crypto opcodes (CG_CREATE_ROLE, ...).
    nonce = parse_varint_fields(frame[1]).get(1, 0)
    log(f"NONCE (f1) = {nonce}")

    if args.lab_login:
        # Debug client route: account name in field 5 (accountname), empty token in field 6.
        account_bytes = args.account.encode("utf-8")
        cg_login = b"\x2a" + bytes([len(account_bytes)]) + account_bytes + b"\x32\x00"
        log(f"CG_LOGIN (lab) accountname={args.account!r}")
    else:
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
    if message != 10003 or not body or body[0] != 8:
        log("UNEXPECTED GC_LOGIN_RET FORMAT")
        sock.close()
        return 1
    if body[1] != 0:
        log(f"LOGIN REJECTED f1={body[1]}")
        sock.close()
        return 1
    log("LOGIN ACCEPTED")

    # Count existing roles from GC_LOGIN_RET: f6 (tag 0x30) is the repeated role id list.
    f6_count = 0
    index = 0
    while index < len(body):
        tag = body[index]
        if tag == 0x30:
            f6_count += 1
            index = skip_field(body, index)
        else:
            index = skip_field(body, index)

    if f6_count > 0:
        log(f"SELECT ROLE: {f6_count} role(s) in login ret")
        # Re-read role ids (f6 varints) to select the first one
        role_id = None
        index = 0
        while index < len(body):
            tag = body[index]
            if tag == 0x30:
                index += 1
                value = 0
                shift = 0
                while True:
                    byte = body[index]
                    index += 1
                    value |= (byte & 0x7F) << shift
                    shift += 7
                    if not byte & 0x80:
                        break
                role_id = value
                break
            index = skip_field(body, index)
        log(f"SEND CG_SELECT_ROLE (11271) role_id={role_id}")
        send_frame(sock, 11271, xor_nonce(b"\x08" + varint(role_id), nonce), sequence=2)
    else:
        name = args.role_name.encode("utf-8")
        # CG_CREATE_ROLE: f1 name, f2 sex, f3 profession, f4 hair, f5 face, f6 body.
        # The client always sends the default visual markers (1,1,1) which the
        # stand maps to its default hair/face/body per profession.
        create = (b"\x0a" + bytes([len(name)]) + name
                  + b"\x10" + varint(args.sex)
                  + b"\x18" + varint(args.profession)
                  + b"\x20\x01"
                  + b"\x28\x01"
                  + b"\x30\x01")
        log(f"CREATE ROLE: name={args.role_name!r} profession={args.profession}")
        wire = xor_nonce(create, nonce)
        log(f"CG_CREATE_ROLE (10004) wire hex={wire.hex()}")
        send_frame(sock, 10004, wire, sequence=2)

    # Peek at the first reply (CREATE_ROLE_RESULT 10005 or SELECT_ROLE_RESULT 12354)
    # to surface a creation/selection error before waiting for the scene.
    # Both opcodes are XOR-masked on the wire (is_crypto_packet), so decrypt
    # with the stand's send mask before interpreting the result code.
    sock.settimeout(5.0)
    try:
        ack = read_frame(sock)
        if ack is not None:
            ack_msg, ack_body = ack
            plain = decrypt_body(ack_msg, ack_body, mask)
            log(f"ACK msgid={ack_msg} len={len(plain)} hex={plain[:60].hex()}")
            if ack_msg == 10005 and plain and plain[0] == 8:
                code = plain[1]
                if code != 0:
                    log(f"CREATE_ROLE REJECTED create_result={code} (1=invalid request, 2=name in use)")
                    sock.close()
                    return 1
    except socket.timeout:
        pass

    log("WAITING FOR GC_ENTER_SCENE (10954)...")
    scene = find_enter_scene(sock, timeout=20.0, mask=mask)
    sock.close()
    if scene is None:
        log("NO GC_ENTER_SCENE - WORLD ENTRY FAILED")
        return 1
    log("WORLD ENTERED - FULL PROTOCOL VERIFIED AUTOMATICALLY")
    return 0


if __name__ == "__main__":
    sys.exit(main())
