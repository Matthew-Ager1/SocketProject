
#!/usr/bin/env python3
import argparse, socket, sys, threading, os, random, base64, json, math
from typing import List
from peer import send_json, recv_json, b64e, b64d

def _infer_local_ip(remote_ip: str) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((remote_ip, 9)); return s.getsockname()[0]
    finally:
        s.close()

def _parity_index(n:int, stripe:int)->int:
    return (n - 1) - (stripe % n)

def _xor_blocks(blocks: List[bytes]) -> bytes:
    if not blocks: return b""
    out = bytearray(blocks[0])
    for b in blocks[1:]:
        for i, val in enumerate(b):
            out[i] ^= val
    return bytes(out)

def main():
    ap=argparse.ArgumentParser(description="DSS User (full)")
    ap.add_argument("user_name")
    ap.add_argument("manager_ip")
    ap.add_argument("manager_port", type=int)
    ap.add_argument("m_port", type=int)
    ap.add_argument("c_port", type=int)
    ap.add_argument("--p_error", type=int, default=0, help="bit error probability 0..100 per stripe")
    args=ap.parse_args()

    m_sock=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); m_sock.bind(("0.0.0.0", args.m_port))

    # Register
    local_ip=_infer_local_ip(args.manager_ip)
    reg={"type":"register-user","user_name":args.user_name,"ip":local_ip,"m_port":args.m_port,"c_port":args.c_port}
    send_json(m_sock,(args.manager_ip,args.manager_port),reg)
    print(f"[user:{args.user_name}] reg -> {args.manager_ip}:{args.manager_port}", flush=True)
    resp,_=recv_json(m_sock); print(f"[user] {resp}", flush=True)

    print("[user] cmds: configure <name> <n> <su> | ls | copy <path> | read <dss> <file> | fail <dss> | decom <dss> | deregister", flush=True)

    while True:
        try:
            line=input().strip()
        except EOFError:
            break
        if not line: continue
        parts=line.split()
        cmd=parts[0].lower()

        if cmd=="configure" and len(parts)==4:
            _, name, n, su = parts
            msg={"type":"configure-dss","dss_name":name,"n":int(n),"striping_unit":int(su)}
            send_json(m_sock,(args.manager_ip,args.manager_port),msg)
            print(recv_json(m_sock)[0], flush=True)

        elif cmd=="ls":
            send_json(m_sock,(args.manager_ip,args.manager_port),{"type":"ls"})
            print(json.dumps(recv_json(m_sock)[0], indent=2), flush=True)

        elif cmd=="copy" and len(parts)==2:
            file_path=parts[1]
            data=open(file_path,'rb').read()
            file_name=os.path.basename(file_path)
            file_size=len(data)

            # Phase 1
            send_json(m_sock,(args.manager_ip,args.manager_port),{"type":"copy","user_name":args.user_name})
            resp,_=recv_json(m_sock)
            if resp.get("rc")!="SUCCESS": print(resp); continue
            info=resp["dss"]; n=info["n"]; b=info["striping_unit"]; triples=info["triples"]

            stripes = math.ceil(file_size / ((n-1)*b)) if ((n-1)*b)>0 else 0
            total_data = data + b"\x00" * (stripes*(n-1)*b - file_size)

            def write_stripe(i:int):
                start=i*(n-1)*b
                data_blocks=[ total_data[start + k*b : start + (k+1)*b] for k in range(n-1) ]
                parity=_xor_blocks(data_blocks)
                pidx=_parity_index(n,i)
                blocks=[]; di=0
                for disk_idx in range(n):
                    if disk_idx==pidx: blocks.append(("parity", parity))
                    else: blocks.append(("data", data_blocks[di])); di+=1
                threads=[]
                for disk_idx,(btype,blob) in enumerate(blocks):
                    _, dip, cport = triples[disk_idx]
                    def sender(dip=dip, cport=cport, i=i, btype=btype, blob=blob):
                        s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                        send_json(s,(dip,cport),{"type":"write-block","dss":info["dss_name"],"file":file_name,"stripe":i,"block_type":btype,"bytes":b64e(blob)})
                        recv_json(s); s.close()
                    t=threading.Thread(target=sender, daemon=True); t.start(); threads.append(t)
                for t in threads: t.join()

            for i in range(stripes):
                write_stripe(i)

            # Phase 2 notify manager
            send_json(m_sock,(args.manager_ip,args.manager_port),{"type":"copy-complete","user_name":args.user_name,"dss_name":info["dss_name"],"file_name":file_name,"file_size":file_size,"owner":args.user_name})
            print(recv_json(m_sock)[0], flush=True)

        elif cmd=="read" and len(parts)==3:
            _, dss, fname = parts
            send_json(m_sock,(args.manager_ip,args.manager_port),{"type":"read","user_name":args.user_name,"dss_name":dss,"file_name":fname})
            resp,_=recv_json(m_sock)
            if resp.get("rc")!="SUCCESS": print(resp); continue
            info=resp["dss"]; n=info["n"]; b=info["striping_unit"]; triples=info["triples"]; fsize=resp["file_size"]
            stripes = math.ceil(fsize / ((n-1)*b))

            out = bytearray()

            def read_stripe(i:int)->bytes:
                results=[None]*n
                threads=[]
                def reader(idx:int, dip:str, cport:int):
                    s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    send_json(s,(dip,cport),{"type":"read-block","dss":info["dss_name"],"file":fname,"stripe":i})
                    r,_=recv_json(s); s.close()
                    if r.get("rc")=="SUCCESS":
                        results[idx]=(r["block_type"], b64d(r["bytes"]))
                    else:
                        results[idx]=("missing", b"")
                for idx,(_,dip,cport) in enumerate(triples):
                    t=threading.Thread(target=reader, args=(idx,dip,cport), daemon=True); t.start(); threads.append(t)
                for t in threads: t.join()

                # inject error w.p. p_error
                import random
                if random.randint(0,99) < max(0, min(100, args.p_error)):
                    for j in range(n):
                        if results[j] is None: continue
                        bt, blob = results[j]
                        if len(blob)==0: continue
                        flip = bytearray(blob); flip[0] ^= 0x01
                        results[j]=(bt, bytes(flip))
                        break

                # verify parity; simple retry once
                pidx=_parity_index(n,i)
                data_blocks=[]; parity=b""
                for j,(bt,blob) in enumerate(results):
                    if bt=="parity": parity=blob
                    else: data_blocks.append(blob)
                if _xor_blocks(data_blocks)!=parity:
                    results2=[None]*n; threads=[]
                    for idx,(_,dip,cport) in enumerate(triples):
                        def reader2(idx=idx,dip=dip,cport=cport):
                            s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                            send_json(s,(dip,cport),{"type":"read-block","dss":info["dss_name"],"file":fname,"stripe":i})
                            r,_=recv_json(s); s.close()
                            if r.get("rc")=="SUCCESS":
                                results2[idx]=(r["block_type"], b64d(r["bytes"]))
                    for idx in range(n):
                        t=threading.Thread(target=reader2, daemon=True); t.start(); threads.append(t)
                    for t in threads: t.join()
                    results=results2
                # concat data (skip parity)
                parts=[]
                for disk_idx in range(n):
                    if disk_idx==pidx: continue
                    parts.append(results[disk_idx][1])
                return b"".join(parts)

            for i in range(stripes):
                out.extend(read_stripe(i))
            out=out[:fsize]
            out_path=f"{fname}.out.{args.user_name}"
            open(out_path,"wb").write(out)
            print(f"[user] read done -> {out_path} ({len(out)} bytes)", flush=True)

            send_json(m_sock,(args.manager_ip,args.manager_port),{"type":"read-complete","user_name":args.user_name,"dss_name":info["dss_name"]})
            print(recv_json(m_sock)[0], flush=True)

        elif cmd=="fail" and len(parts)==2:
            _, dss = parts
            send_json(m_sock,(args.manager_ip,args.manager_port),{"type":"disk-failure","user_name":args.user_name,"dss_name":dss})
            resp,_=recv_json(m_sock)
            print(resp, flush=True)
            if resp.get("rc")!="SUCCESS": continue
            info=resp["dss"]; n=info["n"]; b=info["striping_unit"]; triples=info["triples"]

            fail_idx=random.randint(0,n-1)
            _, dip, cport = triples[fail_idx]
            s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            send_json(s,(dip,cport),{"type":"fail","dss":info["dss_name"]}); recv_json(s); s.close()

            # Rebuild using XOR from remaining blocks for each file known to manager
            send_json(m_sock,(args.manager_ip,args.manager_port),{"type":"ls"}); ls=recv_json(m_sock)[0]
            files = []
            for d in ls.get("summary",[]):
                if d["dss_name"]==info["dss_name"]:
                    files = [{"name":fn,"size":meta["size"]} for fn,meta in d.get("files",{}).items()]
                    break
            for f in files:
                stripes= math.ceil(f["size"] / ((n-1)*b)) if ((n-1)*b)>0 else 0
                for i in range(stripes):
                    results=[None]*n; threads=[]
                    for idx,(_,dip,cport) in enumerate(triples):
                        if idx==fail_idx: continue
                        def reader(idx=idx,dip=dip,cport=cport, i=i, fname=f["name"]):
                            s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                            send_json(s,(dip,cport),{"type":"read-block","dss":info["dss_name"],"file":fname,"stripe":i})
                            r,_=recv_json(s); s.close()
                            if r.get("rc")=="SUCCESS":
                                results[idx]=b64d(r["bytes"])
                        t=threading.Thread(target=reader, daemon=True); t.start(); threads.append(t)
                    for t in threads: t.join()
                    surv=[results[j] for j in range(n) if j!=fail_idx and results[j] is not None]
                    if len(surv)!=n-1: continue
                    rebuilt = surv[0]
                    for bb in surv[1:]:
                        rebuilt = bytes(a^b for a,b in zip(rebuilt,bb))
                    dip, cport = triples[fail_idx][1], triples[fail_idx][2]
                    s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    send_json(s,(dip,cport),{"type":"write-block","dss":info["dss_name"],"file":f["name"],"stripe":i,"block_type":"recovered","bytes":b64e(rebuilt)})
                    recv_json(s); s.close()

            send_json(m_sock,(args.manager_ip,args.manager_port),{"type":"recovery-complete","user_name":args.user_name,"dss_name":info["dss_name"]})
            print(recv_json(m_sock)[0], flush=True)

        elif cmd=="decom" and len(parts)==2:
            _, dss = parts
            send_json(m_sock,(args.manager_ip,args.manager_port),{"type":"decommission-dss","user_name":args.user_name,"dss_name":dss})
            resp,_=recv_json(m_sock)
            print(resp, flush=True)
            if resp.get("rc")!="SUCCESS": continue
            info=resp["dss"]; triples=info["triples"]
            for _,dip,cport in triples:
                s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                send_json(s,(dip,cport),{"type":"nuke","dss":dss}); recv_json(s); s.close()
            send_json(m_sock,(args.manager_ip,args.manager_port),{"type":"decommission-complete","user_name":args.user_name,"dss_name":dss})
            print(recv_json(m_sock)[0], flush=True)

        elif cmd=="deregister":
            send_json(m_sock,(args.manager_ip,args.manager_port),{"type":"deregister-user","user_name":args.user_name})
            print(recv_json(m_sock)[0], flush=True)
            break

        else:
            print("[user] unknown command", flush=True)

if __name__=="__main__":
    main()
