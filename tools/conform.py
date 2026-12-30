"""Runs the same commands through docker and flick and compares stdout, stderr, and exit status. usage: conform.py [filter]"""
import subprocess,sys,os,tempfile,re,atexit,shutil
from concurrent.futures import ThreadPoolExecutor
F=os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),'bin/flick')
W=os.path.realpath(tempfile.mkdtemp(prefix='flick-conform-')); os.chmod(W,0o755); atexit.register(shutil.rmtree,W,True)
open(W+'/hello.py','w').write('import sys,os\nprint("from the mac", sys.argv[1:], os.getcwd())\n'); os.mkdir(W+'/sub'); open(W+'/sub/a.txt','w').write('alpha\n'); os.symlink('sub/a.txt',W+'/link')
A,P,N,U,R='alpine:3','python:3.14-slim-trixie','node:22-alpine','ubuntu:24.04','redis:7-alpine'
BB='busybox:latest'; TF='hashicorp/terraform:1.17.3'; GL='ghcr.io/gitleaks/gitleaks:v8.30.1'; PG='postgres:18-alpine'
# (options, image, command, stdin). None as command means the image's own default.
C=[([],A,['echo','a b','c'],None),([],A,['sh','-c','echo out; echo err >&2; exit 42'],None),([],A,['nosuchcommand'],None),([],A,['/etc/passwd'],None),([],A,['id'],None),
 (['-u','nobody'],A,['id'],None),(['-u','1234:99'],A,['id'],None),(['-u','postgres'],PG,['id'],None),(['-u','nosuchuser'],A,['id'],None),
 (['-w','/new/dir'],A,['pwd'],None),(['-e','A=1','-e','B=x y'],A,['sh','-c','echo $A-$B-$HOME-$PATH'],None),(['-i'],A,['cat'],b'line1\nline2\n'),(['-i'],A,['wc','-c'],b'z'*3000000),([],A,['cat'],b'ignored'),
 ([],A,['sh','-c','kill -9 $$; echo no'],None),([],A,['sh','-c','sh -c "kill -SEGV \\$\\$"; echo $?'],None),([],A,['env'],None),([],A,['sh','-c','ls -la /dev | wc -l; ls /dev; ls -la /dev/fd/ | wc -l'],None),
 ([],A,['sh','-c','echo $$; ps | wc -l'],None),([],A,['sh','-c','ulimit -n; umask; ulimit -c'],None),([],A,['sh','-c','cat /proc/self/cgroup | wc -l; mount | grep -c " / "'],None),([],A,['stat','-c','%a %u %g %n','/','/tmp','/etc','/root','/dev/shm','/dev/null','/proc','/run'],None),
 ([],A,['sh','-c','yes | head -c 5000000 | md5sum'],None),([],A,['seq','1','200000'],None),([],A,['sh','-c','(sleep 5; echo late) & echo now'],None),([],A,['tty'],None),([],A,['sh','-c','dd if=/dev/zero of=/big bs=1M count=200 2>/dev/null; ls -la /big | cut -c1-40 | cut -d" " -f1; rm -rf /usr; ls /usr 2>&1'],None),
 (['--entrypoint','cat'],A,['/etc/alpine-release'],None),(['--entrypoint',''],R,['echo','x'],None),([],BB,['uname','-m'],None),([],BB,None,None),([],'hello-world:latest',None,None),([],'gcr.io/distroless/static-debian12:latest',['/bin/sh'],None),
 ([],P,['python3','-c','import sys,os,json,ssl,sqlite3,socket,multiprocessing as m;print(sys.version,os.getuid(),json.dumps({"a":1}),ssl.OPENSSL_VERSION,sqlite3.sqlite_version)'],None),
 ([],P,['python3','-c','import multiprocessing as m\nif __name__=="__main__":\n p=m.Pool(3);print(p.map(abs,range(-5,5)))'],None),([],P,['python3','-c','import threading,asyncio,subprocess;print(subprocess.check_output(["echo","sub"]));print(asyncio.run(asyncio.sleep(0.01,"slept")))'],None),
 ([],P,['python3','-c','import socket,threading;s=socket.create_server(("127.0.0.1",0));threading.Thread(target=lambda:s.accept()[0].sendall(b"net")).start();print(socket.create_connection(s.getsockname()).recv(9))'],None),
 ([],P,['python3','-c','import mmap,os;m=mmap.mmap(-1,1<<28);m[0]=1;print(len(m));raise SystemExit(3)'],None),([],P,['python3','-c','1/0'],None),([],P,['sh','-c','python3 -m venv /tmp/v && /tmp/v/bin/python -c "print(1)"'],None),([],P,['pip','--version'],None),
 (['-v',W+':/w','-w','/w'],P,['python3','hello.py','x'],None),(['-v',W+':/w:ro'],A,['sh','-c','cat /w/link; ls -1 /w /w/sub; echo no > /w/x; echo $?'],None),(['-v',W+'/hello.py:/h.py'],A,['sh','-c','head -1 /h.py; ls -la /h.py | cut -c1-10'],None),(['-v',W+'/sub:/a','-v',W+':/b'],A,['sh','-c','cat /a/a.txt /b/sub/a.txt'],None),
 ([],N,['node','-e','console.log(process.version,process.arch,require("os").platform());setTimeout(()=>process.exit(5),10)'],None),([],N,['node','-e','const {Worker}=require("worker_threads");new Worker("require(\\"worker_threads\\").parentPort.postMessage(7)",{eval:true}).on("message",m=>console.log("worker",m))'],None),([],N,['npm','--version'],None),([],N,['node','-e','console.log(new WebAssembly.Module(new Uint8Array([0,97,115,109,1,0,0,0])) instanceof WebAssembly.Module)'],None),
 ([],U,['bash','-c','echo ${BASH_VERSION%%.*}; cat /etc/os-release | head -2; dpkg -l | wc -l; perl -e "print 6*7"'],None),([],U,['bash','-lc','for i in 1 2 3; do echo $i; done | tac'],None),([],U,None,None),([],U,['bash','-c','diff <(echo a) <(echo a) && echo same'],None),
 ([],R,['redis-server','--version'],None),([],R,['sh','-c','redis-server --save "" --daemonize yes >/dev/null; for i in 1 2 3 4 5 6 7 8 9; do redis-cli ping >/dev/null 2>&1 && break; sleep 0.1; done; redis-cli set k v; redis-cli get k; redis-benchmark -q -n 1000 -t set >/dev/null 2>&1; echo $?'],None),
 ([],TF,['version'],None),([],TF,['-help'],None),([],GL,['version'],None),(['-v',W+':/w'],GL,['dir','--no-banner','--log-level','error','/w'],None),
 (['-e','POSTGRES_PASSWORD=x'],PG,['sh','-c','docker-entrypoint.sh postgres >/tmp/log 2>&1 & for i in $(seq 100); do pg_isready -h 127.0.0.1 -q && break; sleep 0.1; done; sleep 0.3; PGPASSWORD=x psql -h 127.0.0.1 -U postgres -Atc "select 6*7, count(*) from generate_series(1,1000)"'],None),([],PG,None,None),
 ([],'nginx:alpine',['sh','-c','nginx; sleep 0.2; wget -qO- http://127.0.0.1/ | head -4'],None),([],'ruby:3.4-slim',['ruby','-e','puts RUBY_VERSION; puts [3,1,2].sort.inspect; puts `echo sub`'],None),([],'eclipse-temurin:21-jre',['java','-version'],None),([],'eclipse-temurin:21-jre',['java','-XX:+PrintFlagsFinal','-Xmx64m','-version'],'count'),
 ([],'perl:5-slim',['perl','-e','print "$]\\n"; fork ? wait : print "kid\\n"'],None),([],'php:8-cli-alpine',['php','-r','echo PHP_VERSION, " ", md5("x"), "\\n";'],None),([],'oven/bun:latest',['bun','-e','console.log(Bun.version, 6*7)'],None)]
def norm(b): # process-specific values that may differ
    s=b.decode('utf8','replace'); s=re.sub(r'HOSTNAME=\w+','HOSTNAME=_',s); s=re.sub(r'\b0x[0-9a-f]+','0x_',s)
    s=re.sub(r'20\d\d/\d\d/\d\d \d\d:\d\d:\d\d \[(\w+)\] \d+#\d+','<time> [\\1]',s); s=re.sub(r'OS: Linux \S+|start worker process \d+','_',s); s=re.sub(r'\[\d\d/\w+/20\d\d:[\d:]+ ','[_ ',s); s=re.sub(r'(<time> \[notice\]: _\n)+','<workers>\n',s)
    s=re.sub(r'(docker|flick): .*','<runtime message>',s); s=re.sub(r"\nRun 'docker run --help'.*",'',s); return s.rstrip('\n') if '<runtime' in s else s
def go(prog,c):
    o,i,cmd,inp=c; 
    try: p=subprocess.run([*prog,'run',*(['--rm'] if prog==['docker'] else []),*o,i,*(cmd or [])],input=inp if isinstance(inp,bytes) else None,stdin=None if isinstance(inp,bytes) else subprocess.DEVNULL,capture_output=True,timeout=40)
    except subprocess.TimeoutExpired: return ('TIMEOUT','','')
    if inp=='count': return (p.returncode,str(len(p.stdout)>1000),'')
    return (p.returncode,norm(p.stdout),norm(p.stderr))
def one(c): return c,go(['docker'],c),go([F],c)
want=sys.argv[1] if len(sys.argv)>1 else ''; todo=[c for c in C if want in ' '.join([c[1],*(c[2] or [])])]
with ThreadPoolExecutor(6) as ex: res=list(ex.map(one,todo))
bad=[r for r in res if r[1]!=r[2]]
for (o,i,cmd,_),d,f in bad:
    print('DIFF',' '.join(o),i,' '.join(cmd or ['(default)'])[:140])
    for n,a,b in zip(('exit','stdout','stderr'),d,f):
        if a!=b: print(f'   {n}: docker {str(a)[:300]!r}\n   {" "*len(n)}   flick {str(b)[:300]!r}')
print(f'{len(res)} commands over {len({r[0][1] for r in res})} images: {len(res)-len(bad)} the same, {len(bad)} different')
