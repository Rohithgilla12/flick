"""Runs in the guest for folders.py, which also uses `view` on the Mac."""
import os,sys,stat,hashlib,json,time
def digest(p):
    try:
        with open(p,'rb') as f: b=f.read(); return '%d %s'%(len(b),hashlib.md5(b).hexdigest())
    except PermissionError: return 'refused'
def view(top,one=None):
    if one: return digest(one)
    out={}
    for d,ds,fs in os.walk(top):
        for n in ds+fs:
            p=os.path.join(d,n); s=os.lstat(p); m=s.st_mode; reg=stat.S_ISREG(m); k=p[len(top)+1:]
            out[k]=[m,s.st_size if not stat.S_ISDIR(m) else 0,s.st_nlink if reg else 0,s.st_ino,s.st_mtime_ns,s.st_ctime_ns,s.st_blocks if reg else 0,digest(p) if reg and m&0o444 else os.readlink(p) if stat.S_ISLNK(m) else None]
    return out
if __name__=='__main__':
    if sys.argv[1]=='view': print(json.dumps(view('/w')))
    elif sys.argv[1]=='do':
        read=lambda f:open('/w/'+f).read()
        def sent(f): # as BusyBox's cat does it: the kernel never asks for the size
            a=os.open('/w/'+f,0); r,w=os.pipe(); os.sendfile(w,a,None,60000); return os.read(r,60000).decode()
        for l in sys.stdin:
            try: print(json.dumps(eval(l)),flush=True)
            except OSError as e: print(json.dumps('error %d'%e.errno),flush=True)
    elif sys.argv[1]=='late': # a file changes and is opened while a listing from before that is still being read
        for l in sys.stdin:
            last=[e.name for e in os.scandir('/w/many')][-1]; time.sleep(1.1); rest=os.scandir('/w/many'); next(rest); print('many/'+last,flush=True); sys.stdin.readline()
            with open('/w/many/'+last,'rb') as f: os.fstat(f.fileno()); n=sum(1 for e in rest); print(n,len(f.read()),os.stat('/w/many/'+last).st_size,flush=True)
    elif sys.argv[1]=='beside': # a file is opened while another process lists its folder over and over
        import random
        for i in range(8): # four of them only keep the CPUs busy, so that a listing is often interrupted
            if os.fork()==0:
                while True:
                    if i%2: sum(range(9999))
                    else: list(os.scandir('/w/many'))
        for l in sys.stdin: time.sleep(random.random()*.006); print(digest('/w/many/'+l.rstrip()),flush=True)
    elif sys.argv[1]=='together': # eight processes open a file at the same moment
        pipes=[]
        for i in range(8):
            go,do=os.pipe(); back,tell=os.pipe()
            if os.fork()==0:
                os.close(do)
                while os.read(go,1): os.write(tell,digest('/w/one').encode().ljust(64))
                os._exit(0)
            os.close(go); os.close(tell); pipes.append((do,back))
        for l in sys.stdin:
            for do,_ in pipes: os.write(do,b'x')
            print(*{os.read(back,64).decode().strip() for _,back in pipes},sep=',',flush=True)
    else:
        walks=0
        def walk():
            global walks
            while True:
                for d,ds,fs in os.walk('/w'):
                    for f in fs:
                        try: s=os.lstat(d+'/'+f); stat.S_ISREG(s.st_mode) and s.st_mode&0o444 and digest(d+'/'+f)
                        except OSError: pass
                walks+=1
        import signal
        walker=os.fork()
        if walker==0:
            signal.signal(signal.SIGTERM,lambda *a:(print(walks,flush=True),os._exit(0))); walk()
        print('ready',flush=True)
        for l in sys.stdin:
            try: print(digest('/w/'+l.rstrip('\n')),flush=True)
            except OSError as e: print('error',e.errno,flush=True)
        os.kill(walker,signal.SIGTERM); os.waitpid(walker,0)
