#!/usr/bin/env python3
import argparse, socket, sys
from peer import send_json, recv_json

def _get_local_ip(remote_ip: str) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((remote_ip, 9))
        return s.getsockname()[0]
    finally:
        s.close()

def main():
    ap = argparse.ArgumentParser(description="DSS Disk (milestone)")
    ap.add_argument("disk_name")
    ap.add_argument("manager_ip")
    ap.add_argument("manager_port", type=int)
    ap.add_argument("m_port", type=int)  # manager↔disk
    ap.add_argument("c_port", type=int)  # peer↔peer (unused now)
    args = ap.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", args.m_port))
    print(f"[disk:{args.disk_name}] bound m_port={args.m_port}, c_port={args.c_port}", flush=True)

    # register
    local_ip = _get_local_ip(args.manager_ip)
    reg = {"type":"register-disk","disk_name":args.disk_name,"ip":local_ip,"m_port":args.m_port,"c_port":args.c_port}
    send_json(sock, (args.manager_ip, args.manager_port), reg)
    print(f"[disk->{args.manager_ip}:{args.manager_port}] {reg}", flush=True)
    resp, addr = recv_json(sock)
    print(f"[disk<-{addr}] {resp}", flush=True)

    # basic control
    print("[disk] 'deregister' or Ctrl+C", flush=True)
    try:
        for line in sys.stdin:
            if line.strip().lower() == "deregister":
                msg = {"type":"deregister-disk","disk_name":args.disk_name}
                send_json(sock, (args.manager_ip, args.manager_port), msg)
                print(f"[disk->{args.manager_ip}:{args.manager_port}] {msg}", flush=True)
                resp, addr = recv_json(sock)
                print(f"[disk<-{addr}] {resp}", flush=True)
            else:
                print("[disk] unknown; try 'deregister'", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()

if __name__ == "__main__":
    main()
