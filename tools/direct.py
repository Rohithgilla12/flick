"""Times one command through the socket with no client process: what an already running program would wait. usage: direct.py N IMAGE CMD..."""
import socket,array,sys,os,time,struct,statistics as st
root=os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SIZE=os.environ.get('SIZE','1x1024')+'.snap' # CPUs x megabytes
def key(p):
    x=0xcbf29ce484222325
    for b in p.encode(): x=(x^b)*0x100000001b3 & (1<<64)-1
    return f'{x:016x}'
def run(image,args):
    r,w=os.pipe(); req=b''.join(b'A'+a.encode()+b'\0' for a in args)
    t=time.perf_counter()
    s=socket.socket(socket.AF_UNIX); s.settimeout(3); s.connect(f'/tmp/flick-{os.getuid()}/{key(root+"/store/"+image.replace("/","+")+"/"+SIZE)}')
    s.sendmsg([struct.pack('<QQ',len(req),0)+req],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',[0,w,2]))])
    code=s.recv(1); d=(time.perf_counter()-t)*1e3
    os.close(w); out=os.read(r,65536); os.close(r); s.close()
    return d,code[0] if code else None,out
if __name__=='__main__':
    n,image,args=int(sys.argv[1]),sys.argv[2],sys.argv[3:]; v=[]; outs=set(); codes=set()
    for i in range(n+3):
        d,c,o=run(image,args); time.sleep(0.02)
        if i>=3: v.append(d); outs.add(o); codes.add(c)
    v.sort(); print(f'direct {" ".join(args)[:30]:30s} n={n} codes={codes} outputs={len(outs)} {list(outs)[0][:20]} median {st.median(v):.2f} min {v[0]:.2f} p95 {v[int(n*.95)]:.2f} ms')
