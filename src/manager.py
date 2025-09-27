#!/usr/bin/env python3
import argparse
import socket
import sys
import threading
from typing import Dict, Any
from peer import send_json, recv_json, is_power_of_two

# State:
# users: { user_name: {ip, m_port, c_port} }
# disks: { disk_name: {ip, m_port, c_port, state, dss, striping_unit} }
# dsss : { dss_name: {n, striping_unit, disks[]} }

class ManagerState:
    def __init__(self):
        self.users: Dict[str, Dict[str, Any]] = {}
        self.disks: Dict[str, Dict[str, Any]] = {}
        self.dsss: Dict[str, Dict[str, Any]] = {}
        self.lock = threading.RLock()

    def snapshot(self):
        # shallow copy for debug
        with self.lock:
            return {
                "users": self.users.copy(),
                "disks": self.disks.copy(),
                "dsss": self.dsss.copy()
            }

# small validators
def _alpha_leq_15(s: str) -> bool:
    return isinstance(s, str) and len(s) <= 15 and s.isalpha()

def _ports_unique_on_host(st: ManagerState, ip: str, m_port: int, c_port: int) -> bool:
    for d in st.disks.values():
        if d["ip"] == ip and {d["m_port"], d["c_port"]} & {m_port, c_port}:
            return False
    for u in st.users.values():
        if u["ip"] == ip and {u["m_port"], u["c_port"]} & {m_port, c_port}:
            return False
    return True

def handle_register_user(st: ManagerState, msg):
    # required fields
    u = msg.get("user_name"); ip = msg.get("ip"); mp = msg.get("m_port"); cp = msg.get("c_port")
    if not (_alpha_leq_15(u) and isinstance(ip, str) and isinstance(mp, int) and isinstance(cp, int)):
        return {"type":"register-user-resp","rc":"FAILURE","reason":"bad_fields"}
    with st.lock:
        # ports unique
        if not _ports_unique_on_host(st, ip, mp, cp):
            return {"type":"register-user-resp","rc":"FAILURE","reason":"port_in_use"}
        # no dup
        if u in st.users:
            return {"type":"register-user-resp","rc":"FAILURE","reason":"duplicate_user"}
        st.users[u] = {"ip":ip,"m_port":mp,"c_port":cp}
    return {"type":"register-user-resp","rc":"SUCCESS"}

def handle_register_disk(st: ManagerState, msg):
    d = msg.get("disk_name"); ip = msg.get("ip"); mp = msg.get("m_port"); cp = msg.get("c_port")
    # fields + name
    if not (_alpha_leq_15(d) and isinstance(ip, str) and isinstance(mp, int) and isinstance(cp, int)):
        return {"type":"register-disk-resp","rc":"FAILURE","reason":"bad_fields"}
    with st.lock:
        # ports unique
        if not _ports_unique_on_host(st, ip, mp, cp):
            return {"type":"register-disk-resp","rc":"FAILURE","reason":"port_in_use"}
        # no dup
        if d in st.disks:
            return {"type":"register-disk-resp","rc":"FAILURE","reason":"duplicate_disk"}
        st.disks[d] = {"ip":ip,"m_port":mp,"c_port":cp,"state":"Free","dss":None,"striping_unit":None}
    return {"type":"register-disk-resp","rc":"SUCCESS"}

def handle_configure_dss(st: ManagerState, msg):
    name = msg.get("dss_name"); n = msg.get("n"); su = msg.get("striping_unit")
    # fields + name
    if not (_alpha_leq_15(name) and isinstance(n,int) and isinstance(su,int)):
        return {"type":"configure-dss-resp","rc":"FAILURE","reason":"bad_fields"}
    if n < 3:
        return {"type":"configure-dss-resp","rc":"FAILURE","reason":"n_lt_3"}
    if not (128 <= su <= 1024*1024 and is_power_of_two(su)):
        return {"type":"configure-dss-resp","rc":"FAILURE","reason":"striping_unit_invalid"}
    with st.lock:
        if name in st.dsss:
            return {"type":"configure-dss-resp","rc":"FAILURE","reason":"dss_exists"}
        free_disks = [dn for dn, dv in st.disks.items() if dv["state"]=="Free"]
        if len(free_disks) < n:
            return {"type":"configure-dss-resp","rc":"FAILURE","reason":"insufficient_disks"}
        # deterministic pick
        selected = sorted(free_disks)[:n]
        st.dsss[name] = {"n":n,"striping_unit":su,"disks":selected}
        for dn in selected:
            st.disks[dn]["state"]="InDSS"
            st.disks[dn]["dss"]=name
            st.disks[dn]["striping_unit"]=su
    return {"type":"configure-dss-resp","rc":"SUCCESS","dss":{"dss_name":name,"n":n,"striping_unit":su,"disks":st.dsss[name]["disks"]}}

def handle_deregister_user(st: ManagerState, msg):
    u = msg.get("user_name")
    if not _alpha_leq_15(u):
        return {"type":"deregister-user-resp","rc":"FAILURE","reason":"bad_fields"}
    with st.lock:
        if u not in st.users:
            return {"type":"deregister-user-resp","rc":"FAILURE","reason":"no_such_user"}
        del st.users[u]
    return {"type":"deregister-user-resp","rc":"SUCCESS"}

def handle_deregister_disk(st: ManagerState, msg):
    d = msg.get("disk_name")
    if not _alpha_leq_15(d):
        return {"type":"deregister-disk-resp","rc":"FAILURE","reason":"bad_fields"}
    with st.lock:
        if d not in st.disks:
            return {"type":"deregister-disk-resp","rc":"FAILURE","reason":"no_such_disk"}
        if st.disks[d]["state"]=="InDSS":
            return {"type":"deregister-disk-resp","rc":"FAILURE","reason":"disk_in_dss"}
        del st.disks[d]
    return {"type":"deregister-disk-resp","rc":"SUCCESS"}

def main():
    ap = argparse.ArgumentParser(description="DSS Manager (milestone)")
    ap.add_argument("port", type=int, help="UDP port to listen on (manager m-port)")
    args = ap.parse_args()

    st = ManagerState()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", args.port))
    print(f"[manager] listening on 0.0.0.0:{args.port}", flush=True)

    try:
        while True:
            msg, addr = recv_json(sock)
            mtype = msg.get("type")
            print(f"[manager<-{addr}] {msg}", flush=True)

            if mtype == "register-user":
                resp = handle_register_user(st, msg)
            elif mtype == "register-disk":
                resp = handle_register_disk(st, msg)
            elif mtype == "configure-dss":
                resp = handle_configure_dss(st, msg)
            elif mtype == "deregister-user":
                resp = handle_deregister_user(st, msg)
            elif mtype == "deregister-disk":
                resp = handle_deregister_disk(st, msg)
            elif mtype == "debug-snapshot":
                resp = {"type":"debug-snapshot-resp","rc":"SUCCESS","state":st.snapshot()}
            else:
                resp = {"type":"error","rc":"FAILURE","reason":"unknown_type"}

            send_json(sock, addr, resp)
            print(f"[manager->{addr}] {resp}", flush=True)
    except KeyboardInterrupt:
        print("\n[manager] Shutting down...", flush=True)
    finally:
        sock.close()
        sys.exit(0)

if __name__ == "__main__":
    main()
