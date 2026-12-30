"""Runs in the guest. Does the same random file operations on two folders and stops at the first difference in result, errno, or final tree."""
import os,random,sys,stat
a,b,seed,steps=sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4]); R=random.Random(seed)
names=['a','b','c','d1','d2','long'+'x'*200,'sp ace','ünï']
def path(): return '/'.join(R.choice(names) for _ in range(R.choice([1,1,2,3])))
def read(p):
    with open(p,'rb') as f: return f.read()
def write(p,mode,data,at):
    with open(p,mode) as f:
        if at is not None: f.seek(at)
        n=f.write(data); f.flush(); return n,os.fstat(f.fileno()).st_size
def info(p):
    s=os.lstat(p); return stat.S_IFMT(s.st_mode),stat.S_IMODE(s.st_mode) if not stat.S_ISLNK(s.st_mode) else 0,s.st_size if stat.S_ISREG(s.st_mode) or stat.S_ISLNK(s.st_mode) else 0,s.st_nlink if stat.S_ISREG(s.st_mode) else 0
def held(p,q):
    f=open(p,'r+b'); os.rename(p,q); f.write(b'moved'); f.flush(); os.unlink(q); f.write(b'gone'); f.seek(0); d=f.read(); f.close(); return d
def times(p): os.utime(p,(1e9,1.5e9)); s=os.stat(p); return s.st_atime==1e9 or s.st_atime>1.7e9,s.st_mtime # the walker may have read it since
ops={'write':lambda r,p,q,x:write(r+p,'wb',x,None),'append':lambda r,p,q,x:write(r+p,'ab',x,None),'patch':lambda r,p,q,x:write(r+p,'r+b',x,len(x)*2),'excl':lambda r,p,q,x:write(r+p,'xb',x,None),
 'read':lambda r,p,q,x:read(r+p),'mkdir':lambda r,p,q,x:os.mkdir(r+p,0o750),'rmdir':lambda r,p,q,x:os.rmdir(r+p),'unlink':lambda r,p,q,x:os.unlink(r+p),'rename':lambda r,p,q,x:os.rename(r+p,r+q),
 'symlink':lambda r,p,q,x:os.symlink(os.path.basename(q),r+p),'readlink':lambda r,p,q,x:os.readlink(r+p),'link':lambda r,p,q,x:os.link(r+p,r+q,follow_symlinks=False),'list':lambda r,p,q,x:sorted(os.listdir(r+os.path.dirname(p))),
 'stat':lambda r,p,q,x:info(r+p),'chmod':lambda r,p,q,x:os.chmod(r+p,0o700+len(x)%64),'truncate':lambda r,p,q,x:os.truncate(r+p,len(x)*3),'times':lambda r,p,q,x:times(r+p),'walk':lambda r,p,q,x:tree(r),'held':lambda r,p,q,x:held(r+p,r+q),'access':lambda r,p,q,x:os.access(r+p,os.X_OK)}
def run(f,r,*k):
    try: return ('ok',f(r+'/',*k))
    except OSError as e: return ('err',e.errno)
def tree(r):
    out=[]
    for d,ds,fs in os.walk(r):
        for n in ds+fs:
            p=os.path.join(d,n); i=info(p); out.append((p[len(r):],i,read(p) if stat.S_ISREG(i[0]) else os.readlink(p) if stat.S_ISLNK(i[0]) else None))
    return sorted(out,key=lambda t:t[0])
# Another program that walks through the shared folder all the time must not disturb the results.
walker=os.fork()
while walker==0:
    try: tree(a)
    except OSError: pass
good=0
for i in range(steps):
    n=R.choice(list(ops)); p,q=path(),path(); x=R.randbytes(R.choice([0,1,100,5000,300000] if i%20==0 else [0,1,100,5000]))
    ra,rb=run(ops[n],a,p,q,x),run(ops[n],b,p,q,x); good+=ra[0]=='ok'
    if ra!=rb: print(f'seed {seed} step {i}: {n} {p!r} {q!r} len {len(x)}: shared {str(ra)[:200]} tmpfs {str(rb)[:200]}'); sys.exit(1)
os.kill(walker,9); os.waitpid(walker,0); ta,tb=tree(a),tree(b)
if ta!=tb: print('trees differ',[x[:2] for x in ta if x not in tb][:3],[x[:2] for x in tb if x not in ta][:3]); sys.exit(1)
print(f'seed {seed}: {steps} operations ({good} succeeded), {len(ta)} entries, the same')
