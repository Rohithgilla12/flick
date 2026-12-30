"""`flick exec` compared with `docker exec`, and what must never stall, leak, or end a server. Independent checks run in parallel."""
import subprocess,os,sys,time,random,signal,hashlib,pty,fcntl,termios,struct,select,threading,socket
from concurrent.futures import ThreadPoolExecutor
R=os.path.dirname(os.path.dirname(os.path.realpath(__file__))); F=os.path.join(R,'bin/flick'); A,P='alpine:3','python:3.14-slim-trixie'
signal.signal(signal.SIGINT,signal.default_int_handler) # a shell's background jobs ignore it, and so would every command started here
def flick(*a,**k): k.setdefault('stdin',subprocess.DEVNULL) if 'input' not in k else None; return subprocess.run([F,*a],capture_output=True,timeout=40,**k)
def ex(*a,**k): return flick('exec',*a,**k)
def up(name,*a): r=flick('run','-d','--name',name,*a); assert (r.returncode,r.stdout)==(0,name.encode()+b'\n'),(name,r); return name
def gone(*names): r=flick('rm','-f',*names); assert r.returncode==0,r
def until(f,limit=8):
    end=time.time()+limit
    while time.time()<end:
        if f(): return True
        time.sleep(.02)
    return False
def running(n,word): return word.encode() in ex(n,'ps','-o','args').stdout.replace(b'ps -o args',b'')
def free():
    s=socket.create_server(('127.0.0.1',0)); p=s.getsockname()[1]; s.close(); return p
OPT=['-e','A=1','-e','B=from server','-w','/srv']
CASES=[(['echo','a b','c'],[],None),(['sh','-c','echo out; echo err >&2; exit 42'],[],None),(['nosuch'],[],None),(['/etc/passwd'],[],None),(['id'],[],None),(['id'],['-u','nobody'],None),(['id'],['-u','1234:99'],None),(['id'],['-u','nosuchuser'],None),
 (['pwd'],[],None),(['pwd'],['-w','/tmp'],None),(['pwd'],['-w','/not/there'],None),(['sh','-c','echo $A-$B-$C-$HOME-$PATH'],['-e','B=x y','-e','C=3'],None),(['sh','-c','echo $HOME'],['-u','nobody'],None),(['cat'],['-i'],b'line1\nline2\n'),(['wc','-c'],['-i'],b'z'*3000000),(['cat'],[],b'ignored'),(['head','-c1'],['-i'],b'z'*3000000),
 (['sh','-c','kill -9 $$; echo no'],[],None),(['sh','-c','kill -TERM $$; echo no'],[],None),(['sh','-c','ulimit -n; ulimit -c'],[],None),(['sh','-c','cat /proc/1/cmdline | tr "\\0" " "; ls -la /proc/self/fd | wc -l'],[],None),(['seq','1','200000'],[],None),(['sh','-c','yes | head -c 5000000 | md5sum'],[],None),
 (['sh','-c','(sleep 3; echo late) & echo now'],[],None),(['tty'],[],None),(['sh','-c','echo x > /left; cat /left'],[],None),(['true'],['-d'],None),(['sh','-c','exit 3'],['-d'],None),(['sh','-c','grep -E "^(NoNewPrivs|SigBlk|SigCgt):" /proc/self/status'],[],None),(['sh','-c','cat /proc/self/oom_score_adj; stat -c %a%u /dev/null'],[],None)]
def t_like_docker():
    d=subprocess.run(['docker','run','-d','--rm',*OPT,A,'sleep','300'],capture_output=True,text=True).stdout.strip(); u=up('e-doc',*OPT,A,'sleep','300'); k=up('e-user','-u','nobody',A,'sleep','300'); k2=subprocess.run(['docker','run','-d','--rm','-u','nobody',A,'sleep','300'],capture_output=True,text=True).stdout.strip()
    def one(c):
        cmd,o,i=c; f=lambda p,n:subprocess.run([*p,'exec',*o,n,*cmd],capture_output=True,timeout=40,**({'input':i} if i else {'stdin':subprocess.DEVNULL})); a,b=f(['docker'],d),f([F],u)
        own=lambda r:b'OCI runtime' in r.stdout+r.stderr or b'unable to find user' in r.stderr or b'flick: ' in r.stderr
        return (a.returncode==b.returncode or b'nosuchuser' in b.stderr) and (own(a) and own(b) or (a.stdout,a.stderr)==(b.stdout,b.stderr)) or (c[:2],(a.returncode,a.stdout[:300],a.stderr[:300]),(b.returncode,b.stdout[:300],b.stderr[:300]))
    try:
        with ThreadPoolExecutor(4) as x: r=list(x.map(one,CASES))
        r+=[ex(k,'id').stdout==subprocess.run(['docker','exec',k2,'id'],capture_output=True).stdout]
        bad=[x for x in r if x is not True]; assert not bad,'\n'.join(map(str,bad)); return f'{len(r)} the same'
    finally: subprocess.run(['docker','kill',d,k2],capture_output=True); gone(u,k)
def t_paused_reader(): # the point of the design: nobody reading one command must not slow the server or other commands
    p=free(); n=up('e-pause','-p',f'{p}:80','nginx:alpine'); get=lambda:subprocess.run(['curl','-sfm','3','-o','/dev/null','-w','%{time_total}',f'127.0.0.1:{p}'],capture_output=True,text=True)
    assert until(lambda:get().returncode==0); q=[subprocess.Popen([F,'exec',n,'cat','/dev/zero'],stdout=subprocess.PIPE) for _ in range(5)]; time.sleep(1)
    r=[get() for _ in range(30)]; t=sorted(float(x.stdout) for x in r); assert all(x.returncode==0 for x in r) and t[15]<.05,(t,); a=time.time(); assert ex(n,'echo','hi').stdout==b'hi\n' and time.time()-a<.5
    for x in q[:3]: x.kill()
    for x in q[3:]: x.send_signal(15); assert x.poll() is None or x.returncode==143
    a=time.time(); assert flick('stop',n).returncode==0; d=time.time()-a; [x.stdout.close() for x in q]; [x.wait(5) for x in q]; gone(n); return f'page {t[15]*1000:.1f} ms, stop {d:.2f} s'
def t_signal_while_blocked(): # the client waits for its reader, and a signal still ends the command
    n=up('e-sigblk',A,'sleep','300'); p=subprocess.Popen([F,'exec',n,'yes','blocked'],stdout=subprocess.PIPE); time.sleep(.5); p.send_signal(15); assert until(lambda:not running(n,'yes blocked')); p.stdout.read(); assert p.wait(5)==143,p.returncode; gone(n)
def t_signals():
    n=up('e-sig',A,'sleep','300')
    for cmd,s,want,text in (('echo up; sleep 77',15,143,b''),('echo up; sleep 77',2,130,b''),('trap "echo bye; exit 9" TERM; echo up; while :; do sleep .05; done',15,9,b'bye\n')):
        p=subprocess.Popen([F,'exec',n,'sh','-c',cmd],stdout=subprocess.PIPE); assert p.stdout.readline()==b'up\n'; p.send_signal(s); o=p.stdout.read(); assert (p.wait(5),o)==(want,text),(cmd,s,p.returncode,o)
    p=subprocess.Popen([F,'exec','-i',n,'sh','-c','echo up; sleep 60'],stdin=subprocess.PIPE,stdout=subprocess.PIPE); p.stdout.readline(); os.set_blocking(p.stdin.fileno(),False); os.write(p.stdin.fileno(),b'x'*65536); time.sleep(.3); p.send_signal(15); assert p.wait(5)==143,p.returncode # behind input nobody reads
    gone(n)
def t_client_killed(): # nothing stays behind, except what was started with -d
    n=up('e-kill',A,'sleep','300'); q=[subprocess.Popen([F,'exec',n,'sh','-c',f'sleep 9{i} | sleep 9{i}'],stdin=subprocess.DEVNULL) for i in range(8)]; assert until(lambda:running(n,'sleep 97')); [x.kill() for x in q]; [x.wait() for x in q]; assert until(lambda:not running(n,'sleep 9')),ex(n,'ps').stdout
    assert ex('-d',n,'sleep','88').returncode==0; time.sleep(.3); assert running(n,'sleep 88'); gone(n)
def t_cut_anywhere(): # killed at a random moment: the server stays well and nothing piles up
    n=up('e-cut',A,'sleep','300')
    def cut(i):
        p=subprocess.Popen([F,'exec','-i',n,'sleep','66'],stdin=subprocess.PIPE,stderr=subprocess.DEVNULL); time.sleep(random.random()*.012); p.send_signal(random.choice([9,9,2,15])); p.wait(10); p.stdin.close()
    with ThreadPoolExecutor(8) as x: list(x.map(cut,range(400)))
    assert until(lambda:not running(n,'sleep 66')),ex(n,'ps').stdout; assert ex(n,'echo','ok').stdout==b'ok\n'; z=ex(n,'sh','-c','ls /proc | grep -c "^[0-9]"').stdout; assert int(z)<=5,z; gone(n)
def t_exact_bytes():
    n=up('e-bytes',P,'sleep','300'); b=os.urandom(1<<20)*40; r=ex('-i',n,'cat',input=b); assert r.returncode==0 and r.stdout==b,(r.returncode,len(r.stdout))
    code='import os,random\nr=random.Random(5)\nfor i in range(3000): os.write(1+r.randrange(2),r.randbytes(r.choice([1,9,80,5000,60000])))'; r=random.Random(5); w={1:bytearray(),2:bytearray()}
    for i in range(3000): s=1+r.randrange(2); w[s]+=r.randbytes(r.choice([1,9,80,5000,60000]))
    o=ex(n,'python3','-c',code); assert o.stdout==w[1] and o.stderr==w[2] and o.returncode==0; gone(n)
def t_many():
    n=up('e-many',A,'sleep','300')
    def one(i): d=os.urandom(1+i*37%90000); r=ex('-i',n,'sh','-c',f'cat; echo {i} >&2; exit {i%200}',input=d); return (r.returncode,r.stdout,r.stderr)==(i%200,d,b'%d\n'%i) or (i,r.returncode,len(r.stdout),len(d),r.stderr[-200:])
    with ThreadPoolExecutor(12) as x: r=list(x.map(one,range(1500)))
    bad=[x for x in r if x is not True]; assert not bad,bad[:3]
    with ThreadPoolExecutor(150) as x: r=list(x.map(one,range(300))) # more at once than wait in line on the Mac
    bad=[x for x in r if x is not True]; assert not bad,(len(bad),bad[:3]); gone(n); return '1800'
def term(args,steps,size=(33,101)):
    m,s=pty.openpty(); fcntl.ioctl(m,termios.TIOCSWINSZ,struct.pack('4H',*size,0,0)); before=termios.tcgetattr(m); out=b''
    p=subprocess.Popen([F,*args],stdin=s,stdout=s,stderr=s,start_new_session=True,preexec_fn=lambda:fcntl.ioctl(0,termios.TIOCSCTTY,0))
    try:
        for wait,send in steps:
            end=time.time()+8
            while wait not in out and time.time()<end:
                if select.select([m],[],[],.05)[0]: out+=os.read(m,65536)
            assert wait in out,(wait,out[-300:]); send(m) if callable(send) else send and os.write(m,send)
        end=time.time()+8
        while time.time()<end and (select.select([m],[],[],.05)[0] or p.poll() is None):
            got=os.read(m,65536) if select.select([m],[],[],0)[0] else b''; out+=got
            if not got and p.poll() is not None: break
        return p.poll(),out,termios.tcgetattr(m)==before
    finally: p.kill(); os.close(m); os.close(s)
def t_terminal():
    n=up('e-term','-it',A,'sh'); wide=lambda m:fcntl.ioctl(m,termios.TIOCSWINSZ,struct.pack('4H',50,120,0,0))
    def one(i): c,o,same=term(['exec','-it',n,'sh'],[(b'# ',b'stty size; tty; echo T$TERM\r'),(b'Txterm',wide),(b'# ',b'sleep 0.3; stty size; sleep 60\r'),(b'50 120',lambda m:(time.sleep(.3),os.write(m,b'\x03'))),(b'^C',b'echo al""ive; exit 6\r')]); assert c==6 and b'33 101' in o and b'/dev/pts/' in o and b'alive' in o and same,(c,o,same)
    with ThreadPoolExecutor(4) as x: list(x.map(one,range(12)))
    c,o,same=term(['exec','-it','-u','nobody',n,'sh','-c','stty size; echo hi > /dev/tty; id -un; nosuch'],[(b'nobody',None)]); assert c==127 and b'33 101' in o and b'hi' in o and same,(c,o,same)
    c,o,same=term(['exec','-it',n,'nosuch'],[(b'not found',None)]); assert c==127 and same; gone(n)
def t_terminal_closed():
    n=up('e-hup',A,'sleep','300'); m,s=pty.openpty(); p=subprocess.Popen([F,'exec','-it',n,'sh','-c','echo up; sleep 55'],stdin=s,stdout=s,stderr=s,start_new_session=True,preexec_fn=lambda:fcntl.ioctl(0,termios.TIOCSCTTY,0)); os.close(s); assert until(lambda:running(n,'sleep 55')); os.close(m); p.wait(8); assert until(lambda:not running(n,'sleep 55')),ex(n,'ps').stdout; gone(n)
def t_server_ends(): # commands end with their server, their last words arrive, and stopping is not held up
    n=up('e-end',A,'sh','-c','trap "exit 5" TERM; while :; do sleep .05; done'); q=[subprocess.Popen([F,'exec',n,'sh','-c','echo last; sleep 60'],stdout=subprocess.PIPE) for _ in range(6)]; [x.stdout.readline() for x in q]; t=time.time(); flick('stop',n); d=time.time()-t; r=[x.wait(5) for x in q]; assert r==[137]*6 and d<1 and b'Exited (5)' in flick('ps','-a').stdout,(r,d)
    r=ex(n,'true'); assert r.returncode==125 and b'not running' in r.stderr,r; gone(n)
    for i in range(20): n=up('e-end',A,'sh','-c','trap "exit 5" TERM; echo up; while :; do sleep .05; done'); until(lambda:flick('logs',n).stdout); r=ex(n,'sh','-c','seq 5000; kill 1; sleep 9'); assert r.returncode==137 and r.stdout.endswith(b'\n5000\n'),(i,r.returncode,r.stdout[-20:]); gone(n)
def t_no_network():
    n=up('e-none','--network','none','-p',f'{free()}:80',A,'sleep','300'); assert ex('-i',n,'wc','-c',input=b'x'*999999).stdout==b'999999\n'; r=ex(n,'wget','-T','2','-qO-','http://192.168.65.254:1/'); assert r.returncode==1 and b'nreachable' in r.stderr,r; gone(n)
def t_sees_the_server(): # same files, folders, network, and processes
    import tempfile,shutil; d=os.path.realpath(tempfile.mkdtemp(prefix='flick-exec-')); n=up('e-same','-v',d+':/w','-w','/w',P,'python3','-m','http.server','8000'); assert ex(n,'sh','-c','echo hi > a; pwd').stdout==b'/w\n' and open(d+'/a').read()=='hi\n'
    assert until(lambda:ex(n,'python3','-c','import urllib.request as u;print(u.urlopen("http://127.0.0.1:8000/a").read())').stdout==b"b'hi\\n'\n"); gone(n); shutil.rmtree(d)
def t_memory(): # a command that takes all memory is ended, and the server and its later commands are not
    n=up('e-mem',P,'sleep','300'); r=ex(n,'python3','-c','x=bytearray(3<<30)'); assert r.returncode in (1,137),r; r=ex(n,'tail','/dev/zero'); assert r.returncode==137,r; assert ex(n,'echo','ok').stdout==b'ok\n'; t=time.time(); gone(n); assert time.time()-t<2
def t_options():
    n=up('e-opt',A,'sleep','300')
    for a in ([],[n],['e-none-such','ls'],['../store','ls'],['.','ls'],['','ls'],['--rm',n,'ls'],['--privileged',n,'ls'],['-p','1:1',n,'ls'],['-e'],[n+'/','ls']): r=ex(*a); assert r.returncode==125 and r.stderr.startswith(b'flick: ') and not r.stdout,(a,r)
    assert ex(n,'grep','SigIgn','/proc/self/status').stdout.split()[1]==b'0'*16; r=ex(n,'echo','x'*300000); assert r.returncode==125 and b'too long' in r.stderr; assert ex(n,'sh','-c','echo ${#1}','x','y'*200000).stdout in (b'200000\n',b''); r=ex('-d',n,'nosuch'); assert r.returncode==127 and b'not found' in r.stderr,r
    r=subprocess.run(['bash','-c',f'{F} exec {n} yes | head -2; echo ${{PIPESTATUS[0]}}; {F} exec -i {n} cat <&-; echo $?'],capture_output=True,text=True,timeout=20); assert r.stdout=='y\ny\n141\n0\n',r; gone(n)
def t_bad_client(): # nonsense on the socket changes nothing
    n=up('e-bad',A,'sleep','300'); code='''import socket,sys,os,struct,random
os.chdir(sys.argv[1]); r=random.Random(3); f=lambda k,n,b=b"":struct.pack("<II",k,n)+b
def go(b):
    s=socket.socket(socket.AF_UNIX); s.settimeout(.1); s.connect("exec")
    try: s.sendall(b); s.recv(999)
    except OSError: pass
    s.close()
q=b"Asleep\\0A44\\0"
for b in [b"",b"x",f(1,1<<31),f(2,5,b"hello"),f(1,0),f(1,len(q),q)+f(2,1<<30),f(1,len(q),q)+f(99,7),f(1,len(q),q)+f(6,999)+f(6,0),f(1,3,b"T\\0A")+f(7,1<<31),f(1,len(q),b"T\\0"+q[:-2])]+[r.randbytes(r.randrange(200)) for _ in range(60)]+[f(1,40,r.randbytes(40)) for _ in range(60)]: go(b)'''
    r=subprocess.run([sys.executable,'-c',code,os.path.join(R,'servers',n)],capture_output=True,text=True,timeout=60); assert r.returncode==0,r; assert until(lambda:not running(n,'sleep 44')); assert ex(n,'echo','ok').stdout==b'ok\n'; gone(n)
tests=[(k[2:],f) for k,f in list(globals().items()) if k.startswith('t_') and (len(sys.argv)<2 or sys.argv[1] in k)]
def go(t):
    try: a=time.time(); x=t[1](); return t[0]+f' {time.time()-a:.1f}s '+(x or ''),None
    except Exception as e: return t[0],f'{type(e).__name__}: {str(e)[:1500]}'
bad=0
with ThreadPoolExecutor(6) as pool:
  for n,e in pool.map(go,tests): bad+=bool(e); print('ok  ' if not e else 'FAIL',n,e or '',flush=True)
sys.exit(bool(bad))
