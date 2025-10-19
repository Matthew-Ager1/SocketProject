
#!/usr/bin/env python3
import argparse, socket, sys, threading
from typing import Dict, Any
from peer import send_json, recv_json, is_power_of_two

# State:
# users: { user: {ip,m_port,c_port} }
# disks: { disk: {ip,m_port,c_port,state,dss,striping_unit} }
# dsss : { dss: {n,striping_unit,disks:[disk...], files:{file:{size,owner}} } }
# in_progress: { "copy": {user: dss}, "read": {user: dss}, "failure": {user: dss}, "decom": {user: dss} }

class ManagerState:
    def __init__(self) -> None:
        self.users: Dict[str, Dict[str, Any]] = {}
        self.disks: Dict[str, Dict[str, Any]] = {}
        self.dsss: Dict[str, Dict[str, Any]] = {}
        self.in_progress = {"copy":{}, "read":{}, "failure":{}, "decom":{}}
        self.lock = threading.RLock()

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "users": self.users.copy(),
                "disks": self.disks.copy(),
                "dsss": self.dsss.copy(),
                "in_progress": {k:v.copy() for k,v in self.in_progress.items()}
            }

def _alpha_leq_15(s:str)->bool:
    return isinstance(s,str) and len(s)<=15 and s.isalpha()

def _ports_unique_on_host(st:ManagerState, ip:str, m_port:int, c_port:int)->bool:
    for d in st.disks.values():
        if d["ip"]==ip and {d["m_port"],d["c_port"]} & {m_port,c_port}:
            return False
    for u in st.users.values():
        if u["ip"]==ip and {u["m_port"],u["c_port"]} & {m_port,c_port}:
            return False
    return True

def handle_register_user(st:ManagerState, msg):
    u=msg.get("user_name"); ip=msg.get("ip"); mp=msg.get("m_port"); cp=msg.get("c_port")
    if not (_alpha_leq_15(u) and isinstance(ip,str) and isinstance(mp,int) and isinstance(cp,int)):
        return {"type":"register-user-resp","rc":"FAILURE","reason":"bad_fields"}
    with st.lock:
        if not _ports_unique_on_host(st,ip,mp,cp):
            return {"type":"register-user-resp","rc":"FAILURE","reason":"port_in_use"}
        if u in st.users: return {"type":"register-user-resp","rc":"FAILURE","reason":"duplicate_user"}
        st.users[u] = {"ip":ip,"m_port":mp,"c_port":cp}
    return {"type":"register-user-resp","rc":"SUCCESS"}

def handle_register_disk(st:ManagerState, msg):
    d=msg.get("disk_name"); ip=msg.get("ip"); mp=msg.get("m_port"); cp=msg.get("c_port")
    if not (_alpha_leq_15(d) and isinstance(ip,str) and isinstance(mp,int) and isinstance(cp,int)):
        return {"type":"register-disk-resp","rc":"FAILURE","reason":"bad_fields"}
    with st.lock:
        if not _ports_unique_on_host(st,ip,mp,cp):
            return {"type":"register-disk-resp","rc":"FAILURE","reason":"port_in_use"}
        if d in st.disks: return {"type":"register-disk-resp","rc":"FAILURE","reason":"duplicate_disk"}
        st.disks[d]={"ip":ip,"m_port":mp,"c_port":cp,"state":"Free","dss":None,"striping_unit":None}
    return {"type":"register-disk-resp","rc":"SUCCESS"}

def handle_configure_dss(st:ManagerState, msg):
    name=msg.get("dss_name"); n=msg.get("n"); su=msg.get("striping_unit")
    if not (_alpha_leq_15(name) and isinstance(n,int) and isinstance(su,int)):
        return {"type":"configure-dss-resp","rc":"FAILURE","reason":"bad_fields"}
    if n<3: return {"type":"configure-dss-resp","rc":"FAILURE","reason":"n_lt_3"}
    if not (128<=su<=1024*1024 and is_power_of_two(su)):
        return {"type":"configure-dss-resp","rc":"FAILURE","reason":"striping_unit_invalid"}
    with st.lock:
        if name in st.dsss: return {"type":"configure-dss-resp","rc":"FAILURE","reason":"dss_exists"}
        free=[dn for dn,dv in st.disks.items() if dv["state"]=="Free"]
        if len(free)<n: return {"type":"configure-dss-resp","rc":"FAILURE","reason":"insufficient_disks"}
        selected=sorted(free)[:n]
        st.dsss[name]={"n":n,"striping_unit":su,"disks":selected,"files":{}}
        for dn in selected:
            st.disks[dn]["state"]="InDSS"; st.disks[dn]["dss"]=name; st.disks[dn]["striping_unit"]=su
    return {"type":"configure-dss-resp","rc":"SUCCESS","dss":{"dss_name":name,"n":n,"striping_unit":su,"disks":selected}}

def handle_deregister_user(st:ManagerState, msg):
    u=msg.get("user_name")
    if not _alpha_leq_15(u): return {"type":"deregister-user-resp","rc":"FAILURE","reason":"bad_fields"}
    with st.lock:
        if u not in st.users: return {"type":"deregister-user-resp","rc":"FAILURE","reason":"no_such_user"}
        del st.users[u]
    return {"type":"deregister-user-resp","rc":"SUCCESS"}

def handle_deregister_disk(st:ManagerState, msg):
    d=msg.get("disk_name")
    if not _alpha_leq_15(d): return {"type":"deregister-disk-resp","rc":"FAILURE","reason":"bad_fields"}
    with st.lock:
        if d not in st.disks: return {"type":"deregister-disk-resp","rc":"FAILURE","reason":"no_such_disk"}
        if st.disks[d]["state"]=="InDSS": return {"type":"deregister-disk-resp","rc":"FAILURE","reason":"disk_in_dss"}
        del st.disks[d]
    return {"type":"deregister-disk-resp","rc":"SUCCESS"}

def handle_ls(st:ManagerState, msg):
    with st.lock:
        if not st.dsss: return {"type":"ls-resp","rc":"FAILURE","reason":"no_dss"}
        out=[]
        for dss,info in st.dsss.items():
            out.append({"dss_name":dss,"n":info["n"],"striping_unit":info["striping_unit"],"disks":info["disks"],"files":info["files"]})
        return {"type":"ls-resp","rc":"SUCCESS","summary":out}

def _dss_triples(st:ManagerState, dss_name:str):
    info = st.dsss[dss_name]
    triples=[]
    for dn in info["disks"]:
        dv = st.disks[dn]
        triples.append([dn, dv["ip"], dv["c_port"]])
    return triples

def handle_copy(st:ManagerState, msg):
    user = msg.get("user_name")
    if user not in st.users: return {"type":"copy-resp","rc":"FAILURE","reason":"no_such_user"}
    with st.lock:
        if not st.dsss: return {"type":"copy-resp","rc":"FAILURE","reason":"no_dss"}
        dss_name = sorted(st.dsss.keys())[0]
        info = st.dsss[dss_name]
        st.in_progress["copy"][user]=dss_name
        return {"type":"copy-resp","rc":"SUCCESS","dss":{"dss_name":dss_name,"n":info["n"],"striping_unit":info["striping_unit"],"triples":_dss_triples(st,dss_name)}}

def handle_copy_complete(st:ManagerState, msg):
    user=msg.get("user_name"); dss=msg.get("dss_name")
    file_name=msg.get("file_name"); size=msg.get("file_size"); owner=msg.get("owner")
    if not (user and dss and file_name and isinstance(size,int) and owner):
        return {"type":"copy-complete-resp","rc":"FAILURE","reason":"bad_fields"}
    with st.lock:
        if st.in_progress["copy"].get(user)!=dss:
            return {"type":"copy-complete-resp","rc":"FAILURE","reason":"no_copy_in_progress"}
        st.dsss[dss]["files"][file_name] = {"size":size,"owner":owner}
        del st.in_progress["copy"][user]
        return {"type":"copy-complete-resp","rc":"SUCCESS"}

def handle_read(st:ManagerState, msg):
    user=msg.get("user_name"); dss=msg.get("dss_name"); file_name=msg.get("file_name")
    if user not in st.users: return {"type":"read-resp","rc":"FAILURE","reason":"no_such_user"}
    with st.lock:
        if dss not in st.dsss: return {"type":"read-resp","rc":"FAILURE","reason":"no_such_dss"}
        files = st.dsss[dss]["files"]
        if file_name not in files: return {"type":"read-resp","rc":"FAILURE","reason":"no_such_file"}
        owner = files[file_name]["owner"]
        if owner != user: return {"type":"read-resp","rc":"FAILURE","reason":"not_owner"}
        st.in_progress["read"][user]=dss
        info = st.dsss[dss]
        return {"type":"read-resp","rc":"SUCCESS","file_size":files[file_name]["size"],"dss":{"dss_name": dss, "n":info["n"], "striping_unit":info["striping_unit"], "triples": _dss_triples(st,dss)}}

def handle_read_complete(st:ManagerState, msg):
    user=msg.get("user_name"); dss=msg.get("dss_name")
    with st.lock:
        if st.in_progress["read"].get(user)!=dss:
            return {"type":"read-complete-resp","rc":"FAILURE","reason":"no_read_in_progress"}
        del st.in_progress["read"][user]
        return {"type":"read-complete-resp","rc":"SUCCESS"}

def handle_disk_failure(st:ManagerState, msg):
    user=msg.get("user_name"); dss=msg.get("dss_name")
    if user not in st.users: return {"type":"disk-failure-resp","rc":"FAILURE","reason":"no_such_user"}
    with st.lock:
        if dss not in st.dsss: return {"type":"disk-failure-resp","rc":"FAILURE","reason":"no_such_dss"}
        if dss in st.in_progress["read"].values():
            return {"type":"disk-failure-resp","rc":"FAILURE","reason":"read_in_progress"}
        st.in_progress["failure"][user]=dss
        info = st.dsss[dss]
        return {"type":"disk-failure-resp","rc":"SUCCESS","dss":{"dss_name": dss, "n":info["n"], "striping_unit":info["striping_unit"], "triples": _dss_triples(st,dss)}}

def handle_recovery_complete(st:ManagerState, msg):
    user=msg.get("user_name"); dss=msg.get("dss_name")
    with st.lock:
        if st.in_progress["failure"].get(user)!=dss:
            return {"type":"recovery-complete-resp","rc":"FAILURE","reason":"no_failure_in_progress"}
        del st.in_progress["failure"][user]
        return {"type":"recovery-complete-resp","rc":"SUCCESS"}

def handle_decommission(st:ManagerState, msg):
    user=msg.get("user_name"); dss=msg.get("dss_name")
    if user not in st.users: return {"type":"decommission-dss-resp","rc":"FAILURE","reason":"no_such_user"}
    with st.lock:
        if dss not in st.dsss: return {"type":"decommission-dss-resp","rc":"FAILURE","reason":"no_such_dss"}
        st.in_progress["decom"][user]=dss
        info=st.dsss[dss]
        return {"type":"decommission-dss-resp","rc":"SUCCESS","dss":{"dss_name": dss, "n":info["n"], "striping_unit":info["striping_unit"], "triples": _dss_triples(st,dss)}}

def handle_decommission_complete(st:ManagerState, msg):
    user=msg.get("user_name"); dss=msg.get("dss_name")
    with st.lock:
        if st.in_progress["decom"].get(user)!=dss:
            return {"type":"decommission-complete-resp","rc":"FAILURE","reason":"no_decom_in_progress"}
        disks = st.dsss[dss]["disks"]
        for dn in disks:
            st.disks[dn]["state"]="Free"; st.disks[dn]["dss"]=None; st.disks[dn]["striping_unit"]=None
        del st.dsss[dss]; del st.in_progress["decom"][user]
        return {"type":"decommission-complete-resp","rc":"SUCCESS"}

def main():
    ap=argparse.ArgumentParser(description="DSS Manager (full)")
    ap.add_argument("port", type=int)
    args=ap.parse_args()

    st=ManagerState()
    sock=socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", args.port))
    print(f"[manager] listening on 0.0.0.0:{args.port}", flush=True)

    try:
        while True:
            msg, addr = recv_json(sock)
            t = msg.get("type")
            print(f"[manager<-{addr}] {msg}", flush=True)

            if   t=="register-user": resp=handle_register_user(st,msg)
            elif t=="register-disk": resp=handle_register_disk(st,msg)
            elif t=="configure-dss": resp=handle_configure_dss(st,msg)
            elif t=="deregister-user": resp=handle_deregister_user(st,msg)
            elif t=="deregister-disk": resp=handle_deregister_disk(st,msg)
            elif t=="ls": resp=handle_ls(st,msg)
            elif t=="copy": resp=handle_copy(st,msg)
            elif t=="copy-complete": resp=handle_copy_complete(st,msg)
            elif t=="read": resp=handle_read(st,msg)
            elif t=="read-complete": resp=handle_read_complete(st,msg)
            elif t=="disk-failure": resp=handle_disk_failure(st,msg)
            elif t=="recovery-complete": resp=handle_recovery_complete(st,msg)
            elif t=="decommission-dss": resp=handle_decommission(st,msg)
            elif t=="decommission-complete": resp=handle_decommission_complete(st,msg)
            elif t=="debug-snapshot": resp={"type":"debug-snapshot-resp","rc":"SUCCESS","state":st.snapshot()}
            else: resp={"type":"error","rc":"FAILURE","reason":"unknown_type"}

            send_json(sock, addr, resp)
            print(f"[manager->{addr}] {resp}", flush=True)

    except KeyboardInterrupt:
        print("\n[manager] bye", flush=True)
    finally:
        sock.close(); sys.exit(0)

if __name__=="__main__":
    main()
