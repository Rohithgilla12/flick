"""Runs many commands through flick and checks every answer. usage: soak.py IMAGE TOTAL WORKERS"""
import subprocess,sys,os,time,tempfile,hashlib,statistics as st
from concurrent.futures import ThreadPoolExecutor
F=os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),'bin/flick')
image,total,workers=sys.argv[1],int(sys.argv[2]),int(sys.argv[3])
big=os.urandom(300000).hex().encode(); tmp=tempfile.NamedTemporaryFile(); tmp.write(big); tmp.flush()
def one(i):
    kind=i%7; inp=None; opts=[]
    if kind==0: cmd,want,rc=['echo',f'job-{i}'],f'job-{i}\n'.encode(),0
    elif kind==1: cmd,want,rc=['seq','1',str(500+i%50)],b''.join(b'%d\n'%k for k in range(1,501+i%50)),0
    elif kind==2: cmd,want,rc=['od','-An','-N16','-tx8','/dev/urandom'],None,0
    elif kind==3: cmd,want,rc=['sleep','0.02'],b'',0
    elif kind==4: cmd,want,rc=['sh','-c',f'exit {i%200}'],b'',i%200
    elif kind==5: opts,inp,cmd,want,rc=['-i'],big,['sha256sum'],hashlib.sha256(big).hexdigest().encode()+b'  -\n',0
    else: opts,cmd,want,rc=['-e',f'V={i}'],['sh','-c','echo $V > /tmp/f; cat /tmp/f; ls /tmp | wc -l'],f'{i}\n1\n'.encode(),0
    t=time.perf_counter()
    try: p=subprocess.run([F,'run',*opts,image,*cmd],stdin=open(tmp.name,'rb') if inp else subprocess.DEVNULL,capture_output=True,timeout=20)
    except subprocess.TimeoutExpired: return kind,None,f'HUNG {cmd}',b''
    d=(time.perf_counter()-t)*1e3
    ok=p.returncode==rc and (want is None or p.stdout==want) and not p.stderr
    return kind,d,'' if ok else f'{cmd} rc={p.returncode} err={p.stderr[:150]!r} out={p.stdout[:60]!r}',p.stdout if kind==2 else b''
t=time.perf_counter()
with ThreadPoolExecutor(workers) as ex: r=list(ex.map(one,range(total)))
wall=time.perf_counter()-t; bad=[x[2] for x in r if x[2]]; rnd=[x[3] for x in r if x[3]]
e=sorted(x[1] for x in r if x[0]==0 and x[1])
print(f'{total} commands, {workers} at once: {len(bad)} wrong, {wall:.1f} s, {total/wall:.0f}/s; echo median {st.median(e):.1f} p99 {e[int(len(e)*.99)]:.1f} ms; random values {len(rnd)}, distinct {len(set(rnd))}')
names=['echo','seq','random','sleep 20ms','exit code','600 KB stdin','env+write']
print('  median ms by kind: '+', '.join(f'{n} {st.median(x[1] for x in r if x[0]==k and x[1]):.1f}' for k,n in enumerate(names)))
for b in bad[:6]: print('  ',b)
