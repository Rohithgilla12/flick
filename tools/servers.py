"""Background servers: start errors, names, logs, stopping, crashes, and what must not end them. Independent checks run in parallel."""
import subprocess,os,sys,time,random,signal,socket,tempfile,shutil,pty
from concurrent.futures import ThreadPoolExecutor
R=os.path.dirname(os.path.dirname(os.path.realpath(__file__))); F=os.path.join(R,'bin/flick'); A,P='alpine:3','python:3.14-slim-trixie'
def flick(*a,**k): return subprocess.run([F,*a],capture_output=True,text=True,timeout=40,stdin=subprocess.DEVNULL,**k)
def up(name,*a): r=flick('run','-d','--name',name,*a); assert (r.returncode,r.stdout)==(0,name+'\n'),(name,r); return name
def row(name,*o): return next((l for l in flick('ps',*o).stdout.splitlines() if l.split()[0]==name),'')
def until(f,limit=8):
    end=time.time()+limit
    while time.time()<end:
        if f(): return True
        time.sleep(.02)
    return False
def gone(*names): r=flick('rm','-f',*names); assert r.returncode==0,r
def free():
    s=socket.create_server(('127.0.0.1',0)); p=s.getsockname()[1]; s.close(); return p
def pids(folder): return {int(x) for x in subprocess.run(['lsof','-t',os.path.join(R,'servers',folder,'log')],capture_output=True,text=True).stdout.split()}
def t_start_errors():
    for a,code,text in ((['nosuch'],127,'not found'),(['/etc/passwd'],126,'denied'),):
        r=flick('run','-d','--name','t-bad',A,*a); assert r.returncode==code and text in r.stderr and not r.stdout,(a,r); assert not row('t-bad','-a')
    r=flick('run','-d','--name','t-bad','-u','nobody2',A,'true'); assert r.returncode==125 and 'no such user' in r.stderr and not row('t-bad','-a'),r
    s=socket.create_server(('127.0.0.1',0)); r=flick('run','-d','--name','t-bad','-p',f'{s.getsockname()[1]}:80',A,'sleep','9'); assert r.returncode==125 and 'already in use' in r.stderr and not row('t-bad','-a'),r
def t_options():
    for a in (['run','--name','x',A,'true'],['run','-d','--name','../x',A,'true'],['run','-d','--name','-x',A,'true'],['run','-d','--name','a b',A,'true'],['run','-dx',A],['logs'],['logs','t-none'],['logs','--tail','x','t-none'],['rm'],['rm','t-none'],['rm','../store'],['stop','t-none'],['stop','-t','x','t-none'],['ps','-z']):
        r=flick(*a); assert r.returncode==125 and r.stderr and not r.stdout,(a,r)
def t_quick_ends(): # a program that ends at once still counts as started, and its status is kept
    def one(i): n=up(f't-quick{i}',A,'sh','-c',f'echo {i}; exit {i}'); ok=until(lambda:f'Exited ({i})' in row(n,'-a')); o=flick('logs',n).stdout; gone(n); return ok and o==f'{i}\n'
    with ThreadPoolExecutor(4) as ex: assert all(ex.map(one,range(60)))
def t_one_name(): # many callers want one name, and exactly one gets it
    with ThreadPoolExecutor(12) as ex: r=list(ex.map(lambda i:flick('run','-d','--name','t-one',A,'sleep','60'),range(12)))
    assert sorted(x.returncode for x in r)==[0]+[125]*11,[x.stderr for x in r]; assert 'Up' in row('t-one'); gone('t-one')
def t_own_names():
    with ThreadPoolExecutor(8) as ex: n=[x.stdout.strip() for x in ex.map(lambda i:flick('run','-d',A,'sleep','60'),range(8))]
    try: assert len(set(n))==8 and all(x=='alpine' or x.startswith('alpine-') for x in n),n
    finally: gone(*n)
def t_logs(): # both streams, every byte, in order, for large and small pieces
    n=up('t-logs',P,'python3','-c','''
import os,random
r=random.Random(5)
for i in range(3000): os.write(1+r.randrange(2),r.randbytes(r.choice([1,9,80,5000,60000])))''')
    assert until(lambda:'Exited (0)' in row(n,'-a'),20); r=random.Random(5); want={1:b'',2:b''}
    want={1:bytearray(),2:bytearray()}
    for i in range(3000): s=1+r.randrange(2); want[s]+=r.randbytes(r.choice([1,9,80,5000,60000]))
    o=subprocess.run([F,'logs',n],capture_output=True); assert o.stdout==want[1] and o.stderr==want[2],(len(o.stdout),len(want[1]),len(o.stderr),len(want[2])); gone(n); return f'{(len(want[1])+len(want[2]))>>20} MB'
def t_tail():
    n=up('t-tail',A,'sh','-c','for i in $(seq 500); do echo $i; done; printf last'); assert until(lambda:'Exited' in row(n,'-a')); full=[str(i) for i in range(1,501)]+['last']
    for k in (0,1,2,7,500,501,9999): o=flick('logs','--tail',str(k),n).stdout; assert o=='\n'.join(full[len(full)-min(k,501):]),(k,o[-60:])
    assert flick('logs','--tail=all',n).stdout==flick('logs',n).stdout; gone(n)
def t_follow(): # sees output as it comes, and ends with the server without missing its last words
    n=up('t-follow',A,'sh','-c','for i in 1 2 3; do echo $i; sleep .4; done; echo end'); t=time.time(); p=subprocess.Popen([F,'logs','-f',n],stdout=subprocess.PIPE,text=True); got=[(l,time.time()-t) for l in p.stdout]; assert [g[0] for g in got]==['1\n','2\n','3\n','end\n'] and got[2][1]-got[1][1]>.2 and p.wait()==0,got; gone(n)
def t_follow_burst():
    def one(i): n=up(f't-burst{i}',A,'sh','-c','seq 20000'); o=flick('logs','-f',n).stdout; gone(n); return o==''.join(f'{k}\n' for k in range(1,20001))
    with ThreadPoolExecutor(3) as ex: assert all(ex.map(one,range(12)))
def t_stop():
    n=up('t-stop',A,'sh','-c','trap "echo bye; exit 7" TERM; echo up; while :; do sleep .05; done'); assert until(lambda:flick('logs',n).stdout); r=flick('stop',n); assert r.stdout==n+'\n' and 'Exited (7)' in row(n,'-a') and flick('logs',n).stdout=='up\nbye\n',(r,row(n,'-a')); assert flick('stop',n).returncode==0; gone(n)
def t_stop_stubborn():
    n=up('t-deaf',A,'sh','-c','trap "" TERM; echo up; while :; do sleep .05; done'); assert until(lambda:flick('logs',n).stdout); t=time.time(); flick('stop','-t','1',n); d=time.time()-t; assert .9<d<2 and 'Exited (137)' in row(n,'-a'),(d,row(n,'-a')); gone(n)
def t_image_signal(): # nginx asks for QUIT, which lets it finish the request it is serving
    p=free(); n=up('t-nginx','-p',f'{p}:80','nginx:alpine'); assert until(lambda:subprocess.run(['curl','-sf','-o','/dev/null',f'127.0.0.1:{p}']).returncode==0); flick('stop',n); assert 'Exited (0)' in row(n,'-a') and '(SIGQUIT)' in flick('logs',n).stderr,flick('logs',n).stderr[-400:]; gone(n)
def t_stays_open():
    a,b,c=up('t-i','-i',A,'cat'),up('t-it','-it',A,'sh'),up('t-null',A,'cat'); assert until(lambda:'Exited (0)' in row(c,'-a')); time.sleep(.5); assert 'Up' in row(a) and 'Up' in row(b),(row(a,'-a'),row(b,'-a')); gone(a,b,c)
def t_rm_option():
    n=up('t-rm','--rm',A,'sleep','.5'); assert 'Up' in row(n); assert until(lambda:not row(n,'-a')); assert not os.path.exists(os.path.join(R,'servers',n)); up(n,'--rm',A,'sleep','60'); assert flick('stop',n).stdout==n+'\n' and not row(n,'-a')
def t_rm_running(): n=up('t-busy',A,'sleep','60'); r=flick('rm',n); assert r.returncode==125 and 'Up' in row(n),r; gone(n); assert not row(n,'-a')
def t_crash(): # the VM process is killed: no status, no false "Up", and the name can be freed
    n=up('t-crash',A,'sleep','60'); p=pids(n); assert len(p)==1,p; os.kill(p.pop(),9); assert until(lambda:'Lost' in row(n,'-a')),row(n,'-a'); assert flick('stop',n).returncode==0; gone(n)
def t_killed_client(): # interrupted while starting: a server or none, never half of one, and the next start cleans up
    d=os.path.join(R,'servers')
    def cut(i):
        n=f't-cut{i}'; p=subprocess.Popen([F,'run','-d','--name',n,A,'sleep','60'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL); time.sleep(random.random()*.008); p.send_signal(random.choice([2,9,15])); p.wait(); time.sleep(.3); s=row(n,'-a'); s and gone(n); return not s or ' Up ' in s or 'Lost' in s
    with ThreadPoolExecutor(4) as ex: assert all(ex.map(cut,range(80)))
    gone(up('t-after',A,'sleep','60')); left=[x for x in os.listdir(d) if x.startswith('.') and subprocess.run(['kill','-0',x.split('-')[1]],capture_output=True).returncode]; assert not left,left
def t_outlives(): # closing the terminal, stopping the pool, and refreezing leave it running, and nothing of the user's stays open
    m,s=pty.openpty(); p=subprocess.Popen([F,'run','-d','--name','t-lives',A,'sh','-c','while :; do cat /proc/uptime; sleep .05; done'],stdin=s,stdout=s,stderr=s,start_new_session=True); assert p.wait(20)==0; os.close(s); os.close(m); flick('stop',A); time.sleep(1); a=flick('logs','--tail','1','t-lives').stdout; time.sleep(.3); assert a and a!=flick('logs','--tail','1','t-lives').stdout; gone('t-lives')
    t=time.time(); o=subprocess.run(['sh','-c',f'x=$({F} run -d --name t-pipe {A} sleep 60 2>&1); echo "<$x>"'],capture_output=True,text=True,timeout=20).stdout; assert o=='<t-pipe>\n' and time.time()-t<5,o; gone('t-pipe')
def t_folder_and_ports():
    d=os.path.realpath(tempfile.mkdtemp(prefix='flick-srv-')); open(d+'/a','w').write('from the mac'); p=free(); n=up('t-web','-v',d+':/w','-w','/w','-p',f'{p}:8000',P,'python3','-m','http.server','8000')
    get=lambda:subprocess.run(['curl','-s',f'127.0.0.1:{p}/a'],capture_output=True,text=True).stdout; assert until(lambda:get()=='from the mac'); open(d+'/a','w').write('changed'); assert until(lambda:get()=='changed'); assert str(p) in row(n); gone(n); assert get()==''; shutil.rmtree(d)
def t_idle_cost(): # an idle server must not keep the Mac busy
    n=up('t-idle',A,'sleep','60'); q=pids(n).pop(); cpu=lambda:(lambda t:float(t[-1])+60*float(t[-2]))(subprocess.run(['ps','-o','time=','-p',str(q)],capture_output=True,text=True).stdout.strip().split(':')); time.sleep(1); a=cpu(); time.sleep(12); b=cpu()-a; assert b<.12,b; gone(n); return f'{b/12*100:.2f}% of one CPU'
def t_bad_control(): # nonsense on the control socket changes nothing
    n=up('t-ctl',A,'sh','-c','echo up; sleep 60'); d=os.path.join(R,'servers',n); code='import socket,sys,os\nos.chdir(sys.argv[1])\ns=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)\nfor b in (b"",b"\\0",b"\\xff",b"\\x41",b"\\0"*2000,b"\\x1c"[:0]): s.sendto(b,"control")'
    r=subprocess.run([sys.executable,'-c',code,d],capture_output=True,text=True); time.sleep(.3); assert r.returncode==0 and 'Up' in row(n),(r,row(n,'-a')); assert flick('stop',n).returncode==0 and 'Exited (143)' in row(n,'-a'); gone(n)
tests=[(k[2:],f) for k,f in list(globals().items()) if k.startswith('t_') and (len(sys.argv)<2 or sys.argv[1] in k)]
def go(t):
    try: a=time.time(); x=t[1](); return t[0]+f' {time.time()-a:.1f}s '+(x or ''),None
    except Exception as e: return t[0],f'{type(e).__name__}: {str(e)[:700]}'
bad=0
with ThreadPoolExecutor(6) as ex:
  for n,e in ex.map(go,tests): bad+=bool(e); print('ok  ' if not e else 'FAIL',n,e or '',flush=True)
sys.exit(bool(bad))
