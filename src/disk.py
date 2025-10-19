
#!/usr/bin/env python3
import argparse, socket, sys, threading, base64
from typing import Dict, Any
from peer import send_json, recv_json, b64d, b64e

class DiskStore:
    def __init__(self, name:str):
        self.name=name
        self.storage: Dict[str, Dict[str, Any]] = {}
        self.lock = threading.RLock()

    def nuke_dss(self, dss:str):
        with self.lock:
            if dss in self.storage: del self.storage[dss]

store = None

def m_loop(sock:socket.socket):
    while True:
        msg, addr = recv_json(sock)
        print(f"[disk m<-{addr}] {msg}", flush=True)
        send_json(sock, addr, {"type":"noop","rc":"SUCCESS"})

def c_loop(sock:socket.socket):
    global store
    while True:
        msg, addr = recv_json(sock)
        t=msg.get("type")
        if t=="write-block":
            dss=msg["dss"]; file=msg["file"]; stripe=int(msg["stripe"]); btype=msg["block_type"]; data=b64d(msg["bytes"])
            with store.lock:
                if dss not in store.storage: store.storage[dss]={}
                f=store.storage[dss].setdefault(file, {"meta":{}, "blocks":{}})
                f["blocks"][stripe]={"type":btype,"bytes":data}
            send_json(sock, addr, {"type":"write-block-resp","rc":"SUCCESS"})
        elif t=="read-block":
            dss=msg["dss"]; file=msg["file"]; stripe=int(msg["stripe"])
            with store.lock:
                ok=False
                try:
                    blk = store.storage[dss][file]["blocks"][stripe]
                    data_b64 = b64e(blk["bytes"])
                    bt = blk["type"]; ok=True
                except Exception:
                    ok=False
                if ok:
                    send_json(sock, addr, {"type":"read-block-resp","rc":"SUCCESS","block_type":bt,"bytes":data_b64})
                else:
                    send_json(sock, addr, {"type":"read-block-resp","rc":"FAILURE","reason":"no_block"})
        elif t=="fail":
            dss=msg["dss"]
            with store.lock:
                if dss in store.storage:
                    for file in list(store.storage[dss].keys()):
                        store.storage[dss][file]["blocks"].clear()
            send_json(sock, addr, {"type":"fail-resp","rc":"SUCCESS"})
        elif t=="nuke":
            dss=msg["dss"]
            store.nuke_dss(dss)
            send_json(sock, addr, {"type":"nuke-resp","rc":"SUCCESS"})
        else:
            send_json(sock, addr, {"type":"error","rc":"FAILURE","reason":"unknown_type"})

def main():
    ap=argparse.ArgumentParser(description="DSS Disk (full)")
    ap.add_argument("disk_name")
    ap.add_argument("manager_ip")
    ap.add_argument("manager_port", type=int)
    ap.add_argument("m_port", type=int)
    ap.add_argument("c_port", type=int)
    args=ap.parse_args()

    global store
    store=DiskStore(args.disk_name)

    m_sock=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); m_sock.bind(("0.0.0.0", args.m_port))
    c_sock=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); c_sock.bind(("0.0.0.0", args.c_port))

    # Register with manager
    reg={"type":"register-disk","disk_name":args.disk_name,"ip":socket.gethostbyname(socket.gethostname()),"m_port":args.m_port,"c_port":args.c_port}
    send_json(m_sock,(args.manager_ip,args.manager_port),reg)
    print(f"[disk:{args.disk_name}] m={args.m_port} c={args.c_port} -> register {args.manager_ip}:{args.manager_port}", flush=True)
    resp,_=recv_json(m_sock); print(f"[disk] {resp}", flush=True)

    threading.Thread(target=m_loop, args=(m_sock,), daemon=True).start()
    threading.Thread(target=c_loop, args=(c_sock,), daemon=True).start()

    print("[disk] ready (Ctrl+C to exit)", flush=True)
    try:
        while True:
            sys.stdin.readline()
    except KeyboardInterrupt:
        pass

if __name__=="__main__":
    main()
