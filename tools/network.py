"""Network checks against servers on this Mac, plus real package managers. Independent checks run in parallel."""
import subprocess,os,socket,threading,hashlib,time,sys,urllib.request
from concurrent.futures import ThreadPoolExecutor
F=os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),'bin/flick'); A,P,N='alpine:3','python:3.14-slim-trixie','node:22-alpine'
def flick(*a,t=60,**k): return subprocess.run([F,'run',*a],capture_output=True,text=True,timeout=t,stdin=subprocess.DEVNULL,**k)
def py(code,*o,**k): return flick(*o,P,'python3','-c','import socket,hashlib,threading,time,os\nH="host.docker.internal"\n'+code,**k)
def serve(fn):
    s=socket.create_server(('127.0.0.1',0),backlog=512)
    def loop():
        while True:
            c,_=s.accept(); threading.Thread(target=lambda c=c:(fn(c),c.close()),daemon=True).start()
    threading.Thread(target=loop,daemon=True).start(); return s.getsockname()[1]
BIG=os.urandom(1<<20)*200; SUM=hashlib.md5(BIG).hexdigest()
def drain(c):
    h=hashlib.md5()
    while b:=c.recv(1<<18): h.update(b)
    return h.hexdigest()
def echo(c):
    while b:=c.recv(65536): c.sendall(b)
def t_download():
    p=serve(lambda c:c.sendall(BIG)); r=py(f't=time.time();c=socket.create_connection((H,{p}));h=hashlib.md5();n=0\nwhile b:=c.recv(1<<18): h.update(b);n+=len(b)\nprint(h.hexdigest(),n,int(n/1e6/(time.time()-t)))'); assert r.stdout.split()[:2]==[SUM,str(len(BIG))],r; return r.stdout.split()[2]+' MB/s'
def t_upload():
    got=[]; p=serve(lambda c:(got.append(drain(c)),c.sendall(got[-1].encode()))); r=py(f'b=os.urandom(1<<20)*200;t=time.time();c=socket.create_connection((H,{p}));c.sendall(b);c.shutdown(1);g=c.recv(99).decode();print(g==hashlib.md5(b).hexdigest(),int(len(b)/1e6/(time.time()-t)))'); assert r.stdout.startswith('True'),r; return r.stdout.split()[1]+' MB/s'
def t_upload_then_exit():
    got=[]; p=serve(lambda c:got.append(drain(c))); r=flick(A,'sh','-c',f'head -c 30000000 /dev/zero | nc {"host.docker.internal"} {p} & sleep 0.5; exit 0'); time.sleep(.5)
    r=py(f'c=socket.create_connection((H,{p}));c.sendall(b"x"*3000000);c.close();os._exit(0)'); time.sleep(.5); assert got[-1]==hashlib.md5(b'x'*3000000).hexdigest(),(r,got)
def t_many():
    p=serve(echo); r=py(f'''ok=[]
def one(i):
    c=socket.create_connection((H,{p}));d=os.urandom(1+i*37%200000);threading.Thread(target=lambda:(c.sendall(d),c.shutdown(1))).start();g=b""
    while b:=c.recv(65536): g+=b
    ok.append(g==d)
ts=[threading.Thread(target=one,args=(i,)) for i in range(400)];[t.start() for t in ts];[t.join() for t in ts];print(len(ok),all(ok))'''); assert r.stdout=='400 True\n',r
def t_slow_reader():
    p=serve(lambda c:c.sendall(BIG[:40000000])); r=py(f'c=socket.create_connection((H,{p}));o=socket.create_connection((H,{serve(echo)}));time.sleep(1);t=time.time();o.sendall(b"hi");assert o.recv(9)==b"hi";print(time.time()-t<.2);n=0\nwhile b:=c.recv(1<<20): n+=len(b)\nprint(n)'); assert r.stdout=='True\n40000000\n',r
def t_refused(): r=py('try:\n c=socket.create_connection((H,1),3);print(c.recv(1))\nexcept OSError as e: print(type(e).__name__)'); assert r.stdout=='ConnectionResetError\n',r
def t_local_refused(): r=py('try: socket.create_connection(("127.0.0.1",9),3)\nexcept OSError as e: print(type(e).__name__)\ntry: socket.create_connection((socket.gethostname(),9),3)\nexcept OSError as e: print(type(e).__name__)'); assert r.stdout=='ConnectionRefusedError\n'*2,r
def t_none():
    p=serve(echo); r=py(f'for h in ("192.168.65.254","1.1.1.1","example.com"):\n try: socket.create_connection((h,{p}),3);print("REACHED",h)\n except OSError as e: print("no")','--network','none'); assert r.stdout=='no\nno\nno\n',r
def t_publish():
    s=socket.create_server(('127.0.0.1',0)); p=s.getsockname()[1]; s.close(); v=subprocess.Popen([F,'run','-p',f'{p}:80','nginx:alpine'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); t=time.time()
    try:
        while True:
            try: b=urllib.request.urlopen(f'http://127.0.0.1:{p}/').read(); break
            except OSError: assert time.time()-t<5; time.sleep(.002)
        up=time.time()-t; assert b'Welcome to nginx' in b
        def get(i): return urllib.request.urlopen(f'http://127.0.0.1:{p}/').read()==b
        a=time.time()
        with ThreadPoolExecutor(32) as ex: assert all(ex.map(get,range(2000)))
        rate=2000/(time.time()-a); r=flick('-p',f'{p}:80',A,'true'); assert r.returncode==125 and 'already in use' in r.stderr,r
        v.terminate(); assert v.wait(5) in (0,143); return f'first page after {up*1000:.0f} ms, {rate:.0f} requests/s'
    finally: v.kill()
def t_server_sees():
    s=socket.create_server(('127.0.0.1',0)); p=s.getsockname()[1]; s.close(); v=subprocess.Popen([F,'run','-p',f'{p}:7',P,'python3','-u','-c','import socket;s=socket.create_server(("",7));print("up");c,a=s.accept();print(a[0]);c.sendall(c.recv(9)*2)'],stdout=subprocess.PIPE,text=True); v.stdout.readline(); c=socket.create_connection(('127.0.0.1',p)); c.sendall(b'yo'); assert c.recv(9)==b'yoyo'; assert v.stdout.read()=='172.17.0.1\n' and v.wait(5)==0
def t_pip(): r=flick(P,'sh','-c','pip install -q --root-user-action=ignore --disable-pip-version-check requests numpy && python3 -c "import requests,numpy;print(requests.get(\'https://example.com\').status_code,numpy.arange(5).sum())"',t=90); assert r.stdout=='200 10\n',r
def t_npm(): r=flick('-w','/app',N,'sh','-c','npm init -y >/dev/null && npm install --no-fund --no-audit express typescript 2>&1 | tail -1 && node -e "console.log(typeof require(\'express\'))" && npx tsc --version',t=90); assert 'function' in r.stdout and 'Version' in r.stdout,r
def t_apk(): r=flick(A,'sh','-c','apk add -q git && git clone -q --depth 1 https://github.com/octocat/Hello-World /h && cat /h/README',t=90); assert 'Hello World' in r.stdout,r
def t_apt(): r=flick('ubuntu:24.04','sh','-c','apt-get update -qq && apt-get install -y -qq jq >/dev/null 2>&1; echo {\\"a\\":7} | jq .a',t=120); assert r.stdout.endswith('7\n'),(r.stdout[-300:],r.stderr[-300:])
tests=[(k[2:],f) for k,f in list(globals().items()) if k.startswith('t_') and (len(sys.argv)<2 or sys.argv[1] in k)]
def go(t):
    a=time.time()
    try: x=t[1](); return f'ok   {t[0]} {time.time()-a:.1f}s {x or ""}'
    except Exception as e: return f'FAIL {t[0]} {type(e).__name__}: {str(e)[:600]}'
with ThreadPoolExecutor(5) as ex:
    for l in ex.map(go,tests): print(l,flush=True)
os._exit(0)
