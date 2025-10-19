
# Shared helpers (UDP + JSON) for DSS full project

import json, socket, base64
from typing import Tuple, Dict, Any

ENCODING = "utf-8"
MAX_UDP = 8192  # keep messages small and portable

def send_json(sock: socket.socket, addr: Tuple[str, int], obj: Dict[str, Any]) -> None:
    sock.sendto((json.dumps(obj) + "\n").encode(ENCODING), addr)

def recv_json(sock: socket.socket, timeout: float | None = None) -> tuple[Dict[str, Any], Tuple[str, int]]:
    sock.settimeout(timeout)
    data, addr = sock.recvfrom(MAX_UDP)
    s = data.decode(ENCODING, errors="replace").strip()
    try:
        return json.loads(s), addr
    except json.JSONDecodeError:
        return {"type":"malformed","raw":s}, addr

def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode('ascii')

def b64d(s: str) -> bytes:
    return base64.b64decode(s.encode('ascii'))

def is_power_of_two(x: int) -> bool:
    return x > 0 and (x & (x - 1)) == 0
