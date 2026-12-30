"""Random file operations in a shared folder, checked against the guest's own tmpfs, then the Mac's copy checked against the guest's. usage: files.py SEEDS STEPS"""
import subprocess,sys,os,tempfile,shutil
from concurrent.futures import ThreadPoolExecutor
T=os.path.dirname(os.path.realpath(__file__)); F=os.path.join(os.path.dirname(T),'bin/flick')
def one(seed):
    d=os.path.realpath(tempfile.mkdtemp(prefix='flick-files-'))
    try:
        c='mkdir /t && python3 /g.py /w /t %d %s && cd /w && find . -type f -exec md5sum {} + | sort -k2 >&2'%(seed,sys.argv[2])
        p=subprocess.run([F,'run','-v',d+':/w','-v',T+'/files_guest.py:/g.py:ro','python:3.14-slim-trixie','sh','-c',c],capture_output=True,text=True,timeout=120)
        import hashlib
        host={}
        for r,_,fs in os.walk(d):
            for f in fs:
                q=os.path.join(r,f)
                if not os.path.islink(q):
                    try: host['./'+os.path.relpath(q,d)]=hashlib.md5(open(q,'rb').read()).hexdigest()
                    except PermissionError: pass
        import unicodedata
        g={unicodedata.normalize('NFC',l[34:]):l[:32] for l in p.stderr.splitlines() if len(l)>34}
        ok=p.returncode==0 and all(g.get(unicodedata.normalize('NFC',k))==v for k,v in host.items())
        return ok,p.stdout.strip() or p.stderr[-300:]
    finally: subprocess.run(['chmod','-R','u+rwx',d],stderr=subprocess.DEVNULL); shutil.rmtree(d,ignore_errors=True)
with ThreadPoolExecutor(4) as ex: r=list(ex.map(one,range(int(sys.argv[1]))))
for ok,m in r[:3]+[x for x in r[3:] if not x[0]][:6]: print('ok ' if ok else 'BAD',m)
print(sum(x[0] for x in r),'of',len(r),'seeds clean')
