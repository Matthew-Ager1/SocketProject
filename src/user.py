#!/usr/bin/env python3
import argparse, json, socket, sys
from peer import send_json, recv_json

def _get_local_ip(remote_ip: str) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((remote_ip, 9))
        return s.getsockname()[0]
    finally:
        s.close()

def main():
    ap = argparse.ArgumentParser(description="DSS User (milestone)")
    ap.add_argument("user_name")
    ap.add_argument("manager_ip")
    ap.add_argument("manager_port", type=int)
    ap.add_argument("m_port", type=int)  # manager↔user
    ap.add_argument("c_port", type=int)  # peer↔peer (unused now)
    args = ap.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", args.m_port))
    print(f"[user:{args.user_name}] bound m_port={args.m_port}, c_port={args.c_port}", flush=True)

    # register
    local_ip = _get_local_ip(args.manager_ip)
    reg = {"type":"register-user","user_name":args.user_name,"ip":local_ip,"m_port":args.m_port,"c_port":args.c_port}
    send_json(sock, (args.manager_ip, args.manager_port), reg)
    print(f"[user->{args.manager_ip}:{args.manager_port}] {reg}", flush=True)
    resp, addr = recv_json(sock)
    print(f"[user<-{addr}] {resp}", flush=True)

    # commands
    print("[user] configure <name> <n> <su> | deregister", flush=True)
    try:
        for line in sys.stdin:
            parts = line.strip().split()
            if not parts:
                continue
            cmd = parts[0].lower()

            if cmd == "configure" and len(parts) == 4:
                _, name, n, su = parts
                try:
                    n = int(n); su = int(su)
                except ValueError:
                    print("[user] n and su must be ints", flush=True)
                    continue
                msg = {"type":"configure-dss","dss_name":name,"n":n,"striping_unit":su}
                send_json(sock, (args.manager_ip, args.manager_port), msg)
                print(f"[user->{args.manager_ip}:{args.manager_port}] {msg}", flush=True)
                resp, addr = recv_json(sock)
                print(f"[user<-{addr}] {json.dumps(resp, indent=2)}", flush=True)

            elif cmd == "deregister":
                msg = {"type":"deregister-user","user_name":args.user_name}
                send_json(sock, (args.manager_ip, args.manager_port), msg)
                print(f"[user->{args.manager_ip}:{args.manager_port}] {msg}", flush=True)
                resp, addr = recv_json(sock)
                print(f"[user<-{addr}] {resp}", flush=True)

            else:
                print("[user] unknown; try: configure <name> <n> <su> | deregister", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()

if __name__ == "__main__":
    main()
