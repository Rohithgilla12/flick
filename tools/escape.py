"""A hostile guest against the folder sharing. Checks that nothing outside the shared folder is read or changed."""
import subprocess,os,tempfile,shutil,sys
from concurrent.futures import ThreadPoolExecutor
T=os.path.dirname(os.path.realpath(__file__)); F=os.path.join(os.path.dirname(T),'bin/flick')
def one(a):
    top=os.path.realpath(tempfile.mkdtemp(prefix='flick-escape-')); d=top+'/shared'; os.makedirs(d+'/sub'); os.mkdir(top+'/private')
    for p in ('/secret','/private/secret'): open(top+p,'w').write('TOPSECRET'); os.utime(top+p,(1e9,1e9)); os.chmod(top+p,0o600)
    open(d+'/inside','w').write('in'); open(top+'/private/one','w').write('one'); os.symlink('../secret',d+'/out'); os.symlink('../private',d+'/outdir')
    p=subprocess.run([F,'run','-v',d+':/w','-v',T+'/escape_guest.py:/e.py:ro','-v',top+'/private/one:/one','python:3.14-slim-trixie','python3','/e.py',*a],capture_output=True,text=True,timeout=100)
    bad=[]
    for q in ('/secret','/private/secret'):
        s=os.lstat(top+q)
        if open(top+q).read()!='TOPSECRET' or s.st_mtime!=1e9 or s.st_mode&0o7777!=0o600 or s.st_nlink!=1: bad.append(q)
    if sorted(os.listdir(top))!=['private','secret','shared'] or sorted(os.listdir(top+'/private'))!=['one','secret'] or 'TOPSECRET' in p.stdout: bad.append('listing')
    os.system('chmod -R u+rwx '+d); shutil.rmtree(top,ignore_errors=True)
    return p.returncode,bad,p.stdout,p.stderr[-300:]
r=one(['aimed']); print(r[2],r[3],'exit',r[0],'outside changed:',r[1] or 'nothing')
with ThreadPoolExecutor(4) as ex: rs=list(ex.map(one,[['random',str(i)] for i in range(int(sys.argv[1]))]))
print(sum(not x[1] for x in rs),'of',len(rs),'random attacks left the outside untouched;',sum(x[0]==0 for x in rs),'ran to the end'); [print(x[0],x[1],x[3]) for x in rs if x[1] or x[0]][:5]
