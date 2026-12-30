"""Shared folders against the Mac's own view of them. usage: folders.py [FOLDER]
1. A tree of awkward files, and FOLDER if given: every detail and all contents that a walk in the guest sees.
2. Folders that changed places, looked up again after the VM program closed them.
3. The guest and the Mac take turns with the same files.
4. Files that the Mac changes while the guest is halfway through a listing of their folder.
5. A file that eight processes open at once after a change.
6. Files that are opened after a change while another process lists their folder.
7. Files that the Mac changes while the guest walks through the same tree: the guest must see each change at once."""
import subprocess,sys,os,tempfile,shutil,socket,random,time,json
T=os.path.dirname(os.path.realpath(__file__)); F=os.environ.get('FLICK') or os.path.join(os.path.dirname(T),'bin/flick'); sys.path.insert(0,T)
from folders_guest import view
def guest(d,*a,**k): return subprocess.Popen([F,'run','-i','-v',d+':/w','-v',T+'/folders_guest.py:/g.py:ro','python:3.14-slim-trixie','python3','/g.py',*a],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,**k)
def awkward(d):
    w=lambda p,b:(os.makedirs(os.path.dirname(d+'/'+p),exist_ok=True),open(d+'/'+p,'wb').write(b))
    for i in range(3000): w('many/%d'%i,b'%d'%i*(i%7))
    for i in range(300): w('wide/%d/deep/f'%i,b'x'*i)
    for n in (0,1,4095,4096,4097,65535,65536,65537,300000): w('sizes/%d'%n,random.Random(n).randbytes(n))
    for n in ('sp ace','ünï','new\nline','-dash','x'*255,'字'*80,'.hidden','a\\b'): w('names/'+n,n.encode())
    w('links/one',b'one'); os.link(d+'/links/one',d+'/links/two'); os.symlink('one',d+'/links/good'); os.symlink('nowhere/at/all',d+'/links/bad'); os.symlink('../sizes',d+'/links/folder')
    w('modes/none',b'n'); os.chmod(d+'/modes/none',0o200); w('modes/set',b's'); os.chmod(d+'/modes/set',0o4755); w('modes/ro',b'r'); os.chmod(d+'/modes/ro',0o444)
    os.mkfifo(d+'/links/pipe'); h=os.getcwd(); os.chdir(d+'/links'); s=socket.socket(socket.AF_UNIX); s.bind('sock'); os.chdir(h)
    w('old',b'o'); os.utime(d+'/old',ns=(123456789,-987654321)); w('plain',b'compress me '*20000); subprocess.run(['ditto','--hfsCompression',d+'/plain',d+'/packed'],check=True)
    with open(d+'/sparse','wb') as f: f.truncate(1<<24); f.seek(1<<23); f.write(b'middle')
def same(d,name):
    p=guest(d,'view'); out=json.loads(p.communicate()[0]); mine=json.loads(json.dumps(view(d)))
    bad=[(k,mine.get(k),out.get(k)) for k in sorted(set(mine)|set(out)) if mine.get(k)!=out.get(k)]
    print('ok ' if not bad and p.returncode==0 else 'BAD',name,len(mine),'entries',*bad[:4]); return not bad
SWAP='''set -e; cd /w; mkdir -p swap/a/b swap/many; cd swap; echo hello > a/b/file; echo top > a/top; mv a/b b; mv a b/a; ls b/a b >/dev/null; mv b/a a; mv b a/b; ls a a/b >/dev/null
for i in $(seq 2300); do mkdir many/$i; done; for i in many/*; do ls $i; done; sleep 1.2; cat a/b/file a/top; echo more >> a/b/file; tail -n 1 a/b/file; ls a/b'''
def swapped(d):
    p=subprocess.run([F,'run','-v',d+':/w','python:3.14-slim-trixie','sh','-c',SWAP],capture_output=True,text=True); good=p.stdout=='hello\ntop\nmore\nfile\n' and p.returncode==0
    print('ok ' if good else 'BAD','folders that changed places',*([] if good else [p.returncode,p.stdout[-200:],p.stderr[-200:]])); return good
def late(d):
    p=guest(d,'late'); wrong=[]; sizes=[0,250,70000]
    for was,now,replace in [(a,b,c) for a in sizes for b in sizes if a!=b for c in (0,1)]:
        for name in os.listdir(d+'/many'): open(d+'/many/'+name,'w').write('x'*was) if was<70000 else os.truncate(d+'/many/'+name,was)
        p.stdin.write('go\n'); p.stdin.flush(); f=p.stdout.readline().strip(); open(d+'/'+f+('.new' if replace else ''),'w').write('y'*now); replace and os.replace(d+'/'+f+'.new',d+'/'+f); p.stdin.write('changed\n'); p.stdin.flush()
        got=p.stdout.readline().split(); (len(got)==3 and got[1:]==[str(now)]*2) or wrong.append((was,now,replace,got))
    p.stdin.close(); p.wait(); print('ok ' if not wrong else 'BAD','12 files changed or replaced in the middle of a listing,',len(wrong),'wrong',*wrong[:4]); return not wrong
def together(d,seconds):
    q=d+'/one'; open(q,'w').close(); p=guest(d,'together'); wrong=[]; n=0; end=time.time()+seconds
    while time.time()<end:
        n+=1; open(q,'r+' if n%2 else 'w').write(('%08d'%n)*random.choice([12500,15000])); p.stdin.write('go\n'); p.stdin.flush()
        got=p.stdout.readline().strip(); got==view(d,q) or wrong.append((n,got,view(d,q)))
    p.stdin.close(); p.wait(); print('ok ' if not wrong else 'BAD',n,'changes, each read by 8 processes at once,',len(wrong),'wrong',*wrong[:2]); return not wrong
def turns(d):
    """The guest looks, the Mac changes something, and the guest acts within the second in which it may remember what it saw."""
    p=guest(d,'do'); wrong=[]; w=lambda f,b,how='w':open(d+'/'+f,how).write(b); r=lambda f:open(d+'/'+f).read()
    def ask(e): p.stdin.write(e+'\n'); p.stdin.flush(); return json.loads(p.stdout.readline())
    def new(f,b): w('new',b); os.replace(d+'/new',d+'/'+f)
    def check(what,got,want): got==want or wrong.append((what,got,want))
    for i in range(20):
        os.mkdir(d+'/turns'); t='turns/'
        w(t+'a','a'*100); ask("os.stat('/w/turns/a').st_size"); w(t+'a','b'*50,'a'); ask("os.write(os.open('/w/turns/a',os.O_WRONLY|os.O_APPEND),b'x')"); check('append after the Mac appended',r(t+'a'),'a'*100+'b'*50+'x')
        w(t+'s','a'*100); ask("os.stat('/w/turns/s').st_size"); w(t+'s','b'*50,'a'); check('sendfile after the Mac appended',ask("sent('turns/s')"),'a'*100+'b'*50)
        w(t+'f','old'); os.link(d+'/turns/f',d+'/turns/g'); ask("[e.stat().st_size for e in os.scandir('/w/turns')]"); new(t+'f','new one'); check('one of two names replaced',[ask("read('turns/f')"),ask("read('turns/g')")],['new one','old'])
        w(t+'log','first'); ask("[e.stat().st_size for e in os.scandir('/w/turns')]"); os.rename(d+'/turns/log',d+'/turns/log.1'); w(t+'log','second'); check('rotated log',[ask("read('turns/log.1')"),ask("read('turns/log')")],['first','second'])
        check('not there yet',ask("read('turns/h')"),'error 2'); w(t+'h','here'); check('just created',ask("read('turns/h')"),'here')
        w(t+'m','1'); [(new(t+'m',str(k)),check('replaced again and again',ask("read('turns/m')"),str(k))) for k in range(5)]
        shutil.rmtree(d+'/turns')
    p.stdin.close(); p.wait(); print('ok ' if not wrong else 'BAD','20 rounds of the Mac and the guest taking turns,',len(wrong),'wrong',*{x[0]:x for x in wrong}.values()); return not wrong
def beside(d,seconds):
    p=guest(d,'beside'); wrong=[]; n=0; names=os.listdir(d+'/many'); end=time.time()+seconds
    while time.time()<end:
        n+=1; f=random.choice(names[:200]); q=d+'/many/'+f; open(q,'w').write('z'*(n%3000)); p.stdin.write(f+'\n'); p.stdin.flush()
        got=p.stdout.readline().strip(); got==view(d,q) or wrong.append((n,got,view(d,q)))
    p.kill(); p.wait(); print('ok ' if not wrong else 'BAD',n,'changes, each read while the folder was being listed,',len(wrong),'wrong',*wrong[:2]); return not wrong
def changes(d,seconds,seed):
    R=random.Random(seed); names=['wide/%d/deep/f'%i for i in range(300)]+['many/%d'%i for i in range(3000)]; p=guest(d,'watch'); p.stdout.readline(); n=0; wrong=[]; end=time.time()+seconds
    while time.time()<end:
        n+=1; f=R.choice(names[:300] if R.random()<.7 else names); q=d+'/'+f; b=('%d '%n)*R.choice([1,1,50,20000]); how=R.randrange(4)
        if how==0: open(q,'w').write(b)
        elif how==1: open(q+'.new','w').write(b); os.replace(q+'.new',q)
        elif how==2:
            with open(q,'r+') as g: g.write(b); g.truncate()
        else: # the same size and time as before, as some tools leave it
            s=os.stat(q); b=(b*(s.st_size//len(b)+1))[:s.st_size]; open(q,'w').write(b); os.utime(q,ns=(s.st_atime_ns,s.st_mtime_ns))
        p.stdin.write(f+'\n'); p.stdin.flush(); got=p.stdout.readline().strip(); want=view(d,q)
        if got!=want: wrong.append((n,how,f,got,want))
    p.stdin.close(); walks=p.stdout.read().strip(); p.wait()
    print('ok ' if not wrong else 'BAD',n,'changes on the Mac during',walks,'walks,',len(wrong),'not seen',*wrong[:3]); return not wrong
if __name__=='__main__':
    d=os.path.realpath(tempfile.mkdtemp(prefix='flick-folders-')); good=True
    try:
        awkward(d); good&=same(d,'awkward files')
        if len(sys.argv)>1: good&=same(os.path.realpath(sys.argv[1]),sys.argv[1])
        good&=swapped(d); good&=turns(d); good&=late(d); good&=together(d,8); good&=beside(d,8)
        for seed in range(2): good&=changes(d,8,seed)
    finally: subprocess.run(['chmod','-R','u+rwx',d]); shutil.rmtree(d)
    sys.exit(not good)
