"""Short commands with OrbStack, Docker Desktop, and flick: those of the three that are running. Whole commands, sides in random order, every answer checked. Median ms.
usage: short.py [SCALE]    0.2 makes a fifth of the runs"""
import subprocess,time,os,sys,random,statistics as S,urllib.request,socket
H=os.path.expanduser('~'); k=float(sys.argv[1]) if len(sys.argv)>1 else 1
E=lambda s:{**os.environ,'DOCKER_HOST':'unix://'+H+s}
sides={'orbstack':(['/Applications/OrbStack.app/Contents/MacOS/xbin/docker'],E('/.orbstack/run/docker.sock')),'desktop':(['/Applications/Docker.app/Contents/Resources/bin/docker'],E('/.docker/run/docker.sock')),
 'flick':([os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),'bin/flick')],os.environ)}
def runs(c,e):
    try: return subprocess.run(c+['ps'],env=e,capture_output=True,timeout=20).returncode==0
    except (OSError,subprocess.TimeoutExpired): return False
sides={n:x for n,x in sides.items() if runs(*x)}
t={}
def do(n,*a,want=None):
    c,e=sides[n]; s=time.perf_counter(); p=subprocess.run(c+list(a),capture_output=True,text=True,env=e); d=(time.perf_counter()-s)*1e3
    assert p.returncode==0 and (want is None or p.stdout==want),(n,a,p); return d
def add(j,n,d): t.setdefault(j,{}).setdefault(n,[]).append(d)
rm=lambda n:[] if n=='flick' else ['--rm']
def port():
    s=socket.create_server(('127.0.0.1',0)); p=s.getsockname()[1]; s.close(); return p
for n in sides:
    for i in ('alpine:3','python:3.14-slim-trixie','nginx:alpine'): do(n,'run',*rm(n),i,'true')
def turns(c,f):
    for i in range(max(2,int(c*k))): 
        for n in random.sample(list(sides),len(sides)): f(n,i)
turns(40,lambda n,i:add('echo hello',n,do(n,'run',*rm(n),'alpine:3','echo','hello',want='hello\n')))
turns(20,lambda n,i:add('python print(7)',n,do(n,'run',*rm(n),'python:3.14-slim-trixie','python3','-c','print(7)',want='7\n')))
def web(n,i):
    p=port(); s=time.perf_counter(); do(n,'run','-d','--name','cmp-%s-%d'%(n,i),'-p','127.0.0.1:%d:80'%p,'nginx:alpine')
    while True:
        try: assert b'Welcome' in urllib.request.urlopen('http://127.0.0.1:%d/'%p,timeout=2).read(); break
        except OSError: assert time.perf_counter()-s<20; time.sleep(.002)
    add('nginx first page',n,(time.perf_counter()-s)*1e3)
    for _ in range(3): add('exec echo',n,do(n,'exec','cmp-%s-%d'%(n,i),'echo','hi',want='hi\n'))
    add('stop nginx',n,do(n,'stop','cmp-%s-%d'%(n,i))); do(n,'rm','cmp-%s-%d'%(n,i))
turns(10,web)
def steps(n,i):
    s=time.perf_counter(); [do(n,'run',*rm(n),'alpine:3','echo','hello',want='hello\n') for _ in range(100)]; add('100 steps',n,(time.perf_counter()-s)*1e3)
turns(3,steps)
print('%-18s'%'median ms'+''.join('%-30s'%n for n in sides))
for j in t: print('%-18s'%j+''.join('%-30s'%('%.1f (%.1f to %.1f) n=%d'%(S.median(t[j][n]),min(t[j][n]),max(t[j][n]),len(t[j][n]))) for n in sides))
