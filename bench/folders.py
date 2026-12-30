"""Walks through a project's node_modules in a shared folder, with Docker and with flick. Medians in seconds; the sides take turns.
usage: folders.py [--cold] PROJECT [ROUNDS] [NAME=PATH-OF-FLICK...]
--cold makes macOS forget the project's files before each run, by looking at 420,000 others."""
import subprocess,sys,time,os,statistics as S
a=sys.argv[1:]; cold='--cold' in a; a=[x for x in a if x!='--cold']; P=os.path.realpath(a[0]); rounds=int(a[1]) if len(a)>1 else 5
here=os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),'bin/flick')
sides=[('docker',['docker','run','--rm'])]+[(n,[p,'run']) for n,p in (x.split('=',1) for x in a[2:] or ['flick='+here])]
I='node:24-slim'
jobs={'names: find':'find node_modules | wc -l','sizes: find -size +100k':'find node_modules -size +100k | wc -l','sizes: du':'du -s --apparent-size node_modules | wc -l','ls -lR':'ls -lR node_modules | wc -l',
 'search: grep -r':'grep -rl useState node_modules | wc -l','read all: tar':'tar cf - node_modules | wc -c','npm ls':'npm ls --all 2>/dev/null | wc -l'}
def forget():
    n,todo=0,['/System/Library','/Applications','/usr/share','/opt/homebrew','/Library/Developer']
    while todo and n<420000:
        try:
            for e in os.scandir(todo.pop()):
                n+=1
                try: e.stat(follow_symlinks=False)
                except OSError: pass
                if e.is_dir(follow_symlinks=False): todo.append(e.path)
        except OSError: pass
times,outs={},{}
for _,c in sides: subprocess.run(c+[I,'true'],check=True)
for r in range(rounds):
    for j,cmd in jobs.items():
        for n,c in sides[::1 if r%2 else -1]:
            if cold: forget()
            t=time.time(); p=subprocess.run(c+['-v',P+':/w','-w','/w',I,'sh','-c',cmd],capture_output=True,text=True); times.setdefault((j,n),[]).append(time.time()-t)
            if p.returncode or outs.setdefault(j,p.stdout)!=p.stdout: sys.exit(f'{j}: {n} answered {p.stdout!r} {p.stderr[-300:]!r}, not {outs[j]!r}')
print('%-26s'%('first walk' if cold else 'again')+''.join('%-24s'%n for n,_ in sides))
for j in jobs: print('%-26s'%j+''.join('%-24s'%('%.2f (%.2f to %.2f)'%(S.median(t),min(t),max(t))) for t in (times[j,n] for n,_ in sides)))
