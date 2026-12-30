"""Sends one signal at a random moment around the start of a command and counts the lost ones. usage: signals.py RUNS"""
import subprocess,os,random,signal,sys,time
from concurrent.futures import ThreadPoolExecutor
F=os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),'bin/flick')
def one(i):
    s=random.choice([signal.SIGINT,signal.SIGTERM]); p=subprocess.Popen([F,'run','alpine:3','sh','-c',['echo up; sleep 1.5','echo up; sleep 1.5; true','echo up; :; sleep 0.001; sleep 1.5'][i%3]],stdout=subprocess.PIPE,stdin=subprocess.DEVNULL)
    p.stdout.readline(); time.sleep(random.choice([0,0,0.0002,0.0005,0.001,0.002])); p.send_signal(s); t=time.time(); c=p.wait(20); return i%3,s,c,time.time()-t
with ThreadPoolExecutor(3) as ex: r=list(ex.map(one,range(int(sys.argv[1]))))
bad=[x for x in r if x[2]!=128+x[1]]; print(len(r),'signals,',len(bad),'lost',sorted({(a,int(b),c) for a,b,c,_ in bad}))
print({(k,int(g)):f'{len(l)} runs, {sum(t>.5 for t in l)} slow' for k in range(3) for g in (2,15) for l in [[x[3] for x in r if x[0]==k and x[1]==g]]})
