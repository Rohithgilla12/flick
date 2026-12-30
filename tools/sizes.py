"""VM sizes: options, settings, first use, clocks that agree between CPUs, and a hostile guest on a second CPU. Independent checks run in parallel."""
import subprocess,os,sys,time,shutil,mmap
from concurrent.futures import ThreadPoolExecutor
F=os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),'bin/flick'); S=os.path.join(os.path.dirname(os.path.dirname(F)),'store'); A,P='alpine:3','python:3.14-slim-trixie'
def flick(*a,env={},**k): return subprocess.run([F,*a],capture_output=True,text=True,timeout=60,stdin=subprocess.DEVNULL,env={**{k:v for k,v in os.environ.items() if k not in ('FLICK_CPUS','FLICK_MEMORY')},**env},**k)
def shape(*opts,env={}):
    r=flick('run',*opts,A,'sh','-c','nproc; grep MemTotal /proc/meminfo; ls -d /sys/devices/system/cpu/cpu[0-9]* | wc -l; grep Cpus_allowed_list /proc/self/status',env=env); assert r.returncode==0,r
    l=r.stdout.split(); return int(l[0]),int(l[2]),int(l[4]),l[6]
def near(kb,mb): return mb*0.95<kb/1024<=mb
def t_options():
    n,kb,seen,allowed=shape(); assert (n,seen,allowed)==(1,1,'0') and near(kb,1024),(n,kb)
    n,kb,seen,allowed=shape('--cpus','4','-m','2g'); assert (n,seen,allowed)==(4,4,'0-3') and near(kb,2048),(n,kb)
    n,kb,*_=shape('--cpus=2','--memory=600m'); assert n==2 and near(kb,640),(n,kb)
def t_settings():
    n,kb,*_=shape(env={'FLICK_CPUS':'2','FLICK_MEMORY':'512m'}); assert n==2 and near(kb,512),(n,kb)
    n,kb,*_=shape('--cpus','3',env={'FLICK_CPUS':'2','FLICK_MEMORY':'512m'}); assert n==3 and near(kb,512),(n,kb)
def t_refused():
    for o in (['--cpus','0'],['--cpus','1.5'],['--cpus','999'],['--cpus',''],['-m','1'],['-m','200m'],['-m','9999g'],['-m','1x'],['-m','g'],['-m','']): r=flick('run',*o,A,'echo','no'); assert r.returncode==125 and r.stderr and not r.stdout,(o,r)
def t_limit(): # a small VM must kill the greedy program, and a large one must not
    c=['python3','-c','x=bytearray(700<<20); print(len(x))']; r=flick('run','-m','512m',P,*c); assert r.returncode in (1,137),r
    r=flick('run','-m','2g',P,*c); assert r.stdout=='734003200\n',r
def t_memory_is_zero_and_kept(): # every page of fresh memory reads as zero, then holds what was written
    r=flick('run','--cpus','4','-m','4g',P,'python3','-c','''
import mmap,os
n=3<<30; bad=0; kids=[]
for k in range(4):
    if not os.fork():
        m=mmap.mmap(-1,n//4)
        for i in range(0,n//4,4096): bad+=m[i]|m[i+4095]; m[i:i+8]=(i^k).to_bytes(8,"little")
        for i in range(0,n//4,4096): bad+=m[i:i+8]!=(i^k).to_bytes(8,"little")
        os._exit(1 if bad else 0)
print([os.wait()[1] for k in range(4)])'''); assert r.stdout=='[0, 0, 0, 0]\n',r
def t_clocks(): # after a wait in the pool, time never steps back when a program hops between CPUs
    n='clocks:1'; d=os.path.join(S,n); os.makedirs(d); [subprocess.run(['cp','-c',os.path.join(S,P,f),d],check=True) for f in ('rootfs.erofs','spec')]
    try:
        flick('run','--cpus','8',n,'true'); time.sleep(5)
        r=flick('run','--cpus','8',n,'python3','-c','''
import os,time
last=time.monotonic_ns(); back=0; gap=0
for i in range(20000):
    os.sched_setaffinity(0,{i%8}); now=time.monotonic_ns(); back+=now<last; gap=max(gap,now-last); last=now
print(back,gap<200e6,time.time())'''); b,g,t=r.stdout.split(); assert b=='0' and g=='True' and abs(float(t)-time.time())<.5,r
    finally: flick('stop',n); time.sleep(.5); shutil.rmtree(d)
def t_parallel(): # work spreads over the CPUs
    c='import os,time\ndef f():\n x=0\n for k in range(5000000): x+=k&7\nt=time.time()\nfor i in range(4):\n if not os.fork(): f(); os._exit(0)\nfor i in range(4): os.wait()\nprint(time.time()-t)'
    one,four=[min(float(flick('run','--cpus',n,P,'python3','-c',c).stdout) for _ in range(3)) for n in '14']; assert one/four>2,(one,four)
def t_two_sizes_first_use(): # a new image, asked for in several sizes at once
    n='sizes:1'; d=os.path.join(S,n); os.makedirs(d); [subprocess.run(['cp','-c',os.path.join(S,A,f),d],check=True) for f in ('rootfs.erofs','spec')]
    try:
        with ThreadPoolExecutor(12) as ex: r=list(ex.map(lambda i:flick('run','--cpus',str(1+i%3),n,'nproc'),range(12)))
        assert [x.stdout for x in r]==[f'{1+i%3}\n' for i in range(12)],[(x.returncode,x.stdout,x.stderr) for x in r]
        assert sorted(f for f in os.listdir(d) if 'snap' in f)==['1x1024.snap','2x1024.snap','3x1024.snap'],os.listdir(d)
        flick('stop',n); time.sleep(1); assert 'store/'+n not in subprocess.run(['ps','-axo','command='],capture_output=True,text=True).stdout
    finally: flick('stop',n); time.sleep(.5); shutil.rmtree(d)
def t_hostile_cpu(): # devices answer only the first CPU, so a guest cannot make two threads race in the VM program
    c='''import os,mmap,struct,sys
os.mknod("/tmp/mem",0o20600,os.makedev(1,1)); f=os.open("/tmp/mem",os.O_RDWR|os.O_SYNC); os.sched_setaffinity(0,{int(sys.argv[1])})
m=mmap.mmap(f,4096,offset=int(sys.argv[2],0)); print(struct.unpack("<Q",m[int(sys.argv[3],0):int(sys.argv[3],0)+8])[0]>0,flush=True)'''
    ok=flick('run','--cpus','4',P,'python3','-c',c,'0','0xb000000','0x10'); assert ok.stdout=='True\n',ok
    for cpu in '13':
        for page in ('0xb000000','0xb001000'): r=flick('run','--cpus','4',P,'python3','-c',c,cpu,page,'0x38'); assert r.returncode!=0 and not r.stdout,(cpu,page,r)
    assert flick('run','--cpus','4',A,'echo','fine').stdout=='fine\n'
def t_busy_neighbours(): # output, folders, and network work while every CPU is busy
    d=os.path.realpath(subprocess.run(['mktemp','-d'],capture_output=True,text=True).stdout.strip())
    try:
        r=flick('run','--cpus','4','-v',d+':/w',A,'sh','-c','for i in 1 2 3 4 5 6; do yes >/dev/null & done; for i in $(seq 200); do echo $i > /w/$i; done; seq 1 50000 | md5sum; nslookup example.com >/dev/null && echo dns; kill $(jobs -p)')
        assert len(os.listdir(d))==200 and open(d+'/77').read()=='77\n'
        want=subprocess.run('seq 1 50000 | md5',shell=True,capture_output=True,text=True).stdout.split()[0]; assert want in r.stdout and 'dns' in r.stdout,r
    finally: shutil.rmtree(d)
tests=[(k[2:],f) for k,f in list(globals().items()) if k.startswith('t_') and (len(sys.argv)<2 or sys.argv[1] in k)]
def go(t):
    a=time.time()
    try: t[1](); return f'{t[0]} {time.time()-a:.1f}s',None
    except Exception as e: return t[0],f'{type(e).__name__}: {str(e)[:1500]}'
with ThreadPoolExecutor(3) as ex:
    for n,e in ex.map(go,tests): print('ok  ' if not e else 'FAIL',n,e or '',flush=True)
