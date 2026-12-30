"""Terminals, signals, dropped clients, pool start, idle shutdown. Independent checks run in parallel."""
import faulthandler; faulthandler.dump_traceback_later(75,exit=True)
import subprocess,os,pty,re,time,signal,struct,fcntl,termios,select,tempfile,shutil,sys
from concurrent.futures import ThreadPoolExecutor
F=os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),'bin/flick'); S=os.path.join(os.path.dirname(os.path.dirname(F)),'store'); A='alpine:3'
def flick(*a,**k): return subprocess.run([F,*a],capture_output=True,text=True,timeout=30,stdin=k.pop('stdin',subprocess.DEVNULL),**k)
def term(args,steps,size=(33,101)):
    m,s=pty.openpty(); fcntl.ioctl(m,termios.TIOCSWINSZ,struct.pack('4H',*size,0,0)); before=termios.tcgetattr(m)
    p=subprocess.Popen([F,*args],stdin=s,stdout=s,stderr=s,start_new_session=True,preexec_fn=lambda:fcntl.ioctl(0,termios.TIOCSCTTY,0)); out=b''
    def until(t,limit=8):
        nonlocal out; end=time.time()+limit
        while t not in out and time.time()<end:
            if select.select([m],[],[],0.05)[0]: out+=os.read(m,65536)
        assert t in out,(t,out[-300:])
    try:
        for wait,send in steps:
            until(wait)
            if callable(send): send(m)
            elif send: os.write(m,send)
        end=time.time()+10
        while time.time()<end:
            if select.select([m],[],[],0.05)[0]:
                got=os.read(m,65536)
                if got: out+=got; continue
            if p.poll() is not None: break
            time.sleep(.01)
        code=p.poll()
    finally: p.kill()
    same=termios.tcgetattr(m)==before; os.close(m); os.close(s); return code,out,same
def t_terminal():
    c,o,same=term(['run','-it',A,'sh'],[(b'# ',b'stty size; tty; echo $TERM\r'),(b'/dev/pts/0',lambda m:fcntl.ioctl(m,termios.TIOCSWINSZ,struct.pack('4H',50,120,0,0))),(b'# ',b'sleep 0.3; stty size; exit 6\r'),(b'50 120',None)]); assert c==6 and b'33 101' in o and same,(c,o,same)
def t_ctrl_c_terminal(): c,o,same=term(['run','-it',A,'sh','-c','echo up; sleep 60'],[(b'up',lambda m:(time.sleep(.01),os.write(m,b'\x03')))]); assert c==130 and same,(c,o,same)
def t_ctrl_c_raw(): c,o,_=term(['run','-it',A,'sh','-c','stty raw; echo up; head -c1 | od -An -tx1; exit 4'],[(b'up',b'\x03')]); assert c==4 and b'03' in o,(c,o)
def t_ctrl_c_shell(): c,o,_=term(['run','-it',A,'sh'],[(b'# ',b'sleep 60\r'),(b'sleep 60',lambda m:(time.sleep(.3),os.write(m,b'\x03'))),(b'^C',b'echo al""ive; exit 3\r')]); assert c==3 and b'alive' in o,(c,o)
def t_ctrl_d(): c,o,_=term(['run','-it',A,'cat'],[(b'',b'hey\r'),(b'hey\r\nhey',b'\x04')]); assert c==0,(c,o)
def sig(cmd,s,want):
    p=subprocess.Popen([F,'run',A,'sh','-c',cmd],stdout=subprocess.PIPE,stdin=subprocess.DEVNULL); assert p.stdout.readline()==b"up\n"; time.sleep(.01); t=time.time(); p.send_signal(s); o=p.stdout.read(); c=p.wait(10); assert c==want and time.time()-t<3,(c,o,time.time()-t)
def t_term_unhandled(): sig('echo up; sleep 5',signal.SIGTERM,143)
def t_int_unhandled(): sig('echo up; sleep 5',signal.SIGINT,130)
def t_term_trapped(): sig('trap "echo bye; exit 9" TERM; echo up; while :; do sleep 0.05; done',signal.SIGTERM,9)
def t_client_killed():
    d=os.path.realpath(tempfile.mkdtemp(prefix='flick-life-')); p=subprocess.Popen([F,'run','-v',d+':/w',A,'sh','-c','while :; do date +%s%N > /w/t; sleep 0.05; done'],stdin=subprocess.DEVNULL); time.sleep(.7); p.kill(); p.wait(); time.sleep(.7); a=open(d+'/t').read(); time.sleep(.5); assert a and a==open(d+'/t').read(),'still running'; shutil.rmtree(d)
def t_head():
    t=time.time(); p=subprocess.run(['bash','-c',f'{F} run {A} yes | head -2; echo ${{PIPESTATUS[0]}}'],capture_output=True,text=True,timeout=20); assert p.stdout=='y\ny\n141\n' and time.time()-t<3,(p.stdout,p.stderr,time.time()-t)
def t_closed_stdin():
    p=subprocess.run(['bash','-c',f'{F} run -i {A} cat <&-; echo $?'],capture_output=True,text=True,timeout=10); assert p.stdout.endswith('\n'),p
    assert flick('run','-i',A,'head','-c1',stdin=open('/dev/zero')).stdout=='\0'
def t_slow_stdin():
    p=subprocess.run(['bash','-c',f'(echo a; sleep .3; echo b) | {F} run -i {A} cat'],capture_output=True,text=True,timeout=10); assert p.stdout=='a\nb\n',p
def t_options():
    for a in (['run'],['run','-p','80:80',A],['run','--gpus','all',A],['run','--network','host',A],['run','-v','/nope:/x',A,'ls'],['bogus'],['run','--memory']): r=flick(*a); assert r.returncode==125 or r.returncode==2 or r.returncode==1,(a,r.returncode); assert r.stderr,(a,)
def t_forkbomb_memory():
    r=flick('run','python:3.14-slim-trixie','python3','-c','x=bytearray(3<<30)'); assert r.returncode in (1,137),(r.returncode,r.stderr[-200:])
    r=flick('run',A,'sh','-c','tail /dev/zero'); assert r.returncode!=0,r
    assert flick('run',A,'echo','fine').stdout=='fine\n'
def own(n): # a private copy of one image, so pool tests do not disturb the others
    d=os.path.join(S,n); subprocess.run(['cp','-cR',os.path.join(S,A),d],check=True); return d
def procs(n): return [l for l in subprocess.run(['ps','-axo','pid=,command='],capture_output=True,text=True).stdout.splitlines() if 'store/'+n in l]
def alive(n): r=procs(n); return r
def t_first_use_together():
    n='first:1'; d=own(n)
    try:
        with ThreadPoolExecutor(12) as ex: r=list(ex.map(lambda i:flick('run',n,'echo',str(i)),range(12)))
        assert [x.stdout for x in r]==[f'{i}\n' for i in range(12)],[(x.returncode,x.stderr) for x in r if x.returncode]
        assert len([l for l in procs(n) if ' pool ' in l])==1,procs(n)
        flick('stop',n); time.sleep(1); assert not procs(n),procs(n)
    finally: shutil.rmtree(d)
def t_idle():
    n='idle:1'; d=own(n)
    try:
        assert flick('run',n,'echo','x',env={**os.environ,'FLICK_IDLE':'2'}).stdout=='x\n'; assert procs(n); time.sleep(5); assert not procs(n),procs(n)
        assert flick('run',n,'echo','again').stdout=='again\n'
    finally: flick('stop',n); time.sleep(.5); shutil.rmtree(d)
def t_pool_killed():
    n='killed:1'; d=own(n)
    try:
        flick('run',n,'true'); [os.kill(int(l.split()[0]),9) for l in procs(n) if ' pool ' in l]; time.sleep(1); assert not procs(n),procs(n)
        assert flick('run',n,'echo','back').stdout=='back\n'
    finally: flick('stop',n); time.sleep(.5); shutil.rmtree(d)
def t_burst():
    with ThreadPoolExecutor(40) as ex: r=list(ex.map(lambda i:flick('run',A,'sh','-c',f'echo {i}; exit {i%7}'),range(120)))
    assert all(x.stdout==f'{i}\n' and x.returncode==i%7 for i,x in enumerate(r)),[(x.returncode,x.stderr) for x in r][:5]
def t_long(): r=flick('run',A,'sh','-c','sleep 12; date +%s'); assert abs(int(r.stdout)-time.time())<2,(r.stdout,time.time())
def t_clock_after_wait(): time.sleep(6); r=flick('run','ubuntu:24.04','date','+%s.%N'); assert abs(float(r.stdout)-time.time())<.3,(r.stdout,time.time())
def t_priority():
    # A pool that a background job started must not hold back everyone who uses it later.
    n='nice:1'; d=own(n)
    try:
        assert subprocess.run(['nice','-n','10',F,'run',n,'true'],stdin=subprocess.DEVNULL).returncode==0
        p=subprocess.Popen([F,'run',n,'sh','-c','timeout 4 sh -c "while :; do :; done"; true'],stdin=subprocess.DEVNULL); best=0; end=time.time()+3
        while time.time()<end:
            time.sleep(.3)
            for l in procs(n):
                for r in subprocess.run(['ps','-M','-p',l.split()[0]],capture_output=True,text=True).stdout.splitlines()[1:]:
                    m=re.search(r' (\d+\.\d) +R +(\d+)',r)
                    if m and float(m[1])>5: best=max(best,int(m[2]))
        p.wait(10); assert 35<=best<=47,best
    finally: flick('stop',n); time.sleep(.5); shutil.rmtree(d)
def t_python_compiled():
    # The image has no bytecode for its standard library, and Python accepts what flick added: it compiles nothing again.
    r=flick('run','python:3.14-slim-trixie','python','-v','-c','import json,asyncio,http.server'); assert r.returncode==0 and r.stderr.count(' matches /usr/local/lib/python3.14/')>100 and 'wrote ' not in r.stderr,(r.returncode,r.stderr[-300:])
    r=flick('run','python:3.14-slim-trixie','python','-c','import json; print(json.JSONDecoder.decode.__code__.co_filename)'); assert r.stdout=='/usr/local/lib/python3.14/json/decoder.py\n',r
def t_repeated_layer():
    # Builders add the same empty layer for every WORKDIR, so an image can list one layer several times (Grafana and n8n do).
    import importlib.util
    spec=importlib.util.spec_from_file_location('flick_import',os.path.join(os.path.dirname(os.path.realpath(__file__)),'..','import.py')); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    assert m.topmost(['a','e','b','e','c'])==['a','b','e','c']
tests=[(k[2:],f) for k,f in list(globals().items()) if k.startswith('t_') and (len(sys.argv)<2 or sys.argv[1] in k)]
def go(t):
    try: a=time.time(); t[1](); return t[0]+f' {time.time()-a:.1f}s',None
    except Exception as e: return t[0],f'{type(e).__name__}: {str(e)[:500]}'
with ThreadPoolExecutor(6) as ex:
  for n,e in ex.map(go,tests): print('ok  ' if not e else 'FAIL',n,e or '',flush=True)
