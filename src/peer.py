import json
import socket
from typing import Tuple, Dict, Any

ENCODING = "utf-8"
MAX_UDP = 8192  # small, safe payloads

def send_json(sock: socket.socket, addr: Tuple[str, int], obj: Dict[str, Any]) -> None:
    # one JSON per datagram
    sock.sendto((json.dumps(obj) + "\n").encode(ENCODING), addr)

def recv_json(sock: socket.socket, timeout: float | None = None) -> tuple[Dict[str, Any], Tuple[str, int]]:
    # block (or timeout) for one datagram
    sock.settimeout(timeout)
    data, addr = sock.recvfrom(MAX_UDP)
    s = data.decode(ENCODING, errors="replace").strip()
    try:
        return json.loads(s), addr
    except json.JSONDecodeError:
        return {"type": "malformed", "raw": s}, addr

def is_power_of_two(x: int) -> bool:
    # standard bit trick
    return x > 0 and (x & (x - 1)) == 0
