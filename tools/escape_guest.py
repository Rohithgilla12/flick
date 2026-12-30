"""Runs in the guest as root. Talks to the VM program directly, bypassing the guest kernel, and tries to leave the shared folder."""
import os,mmap,struct,ctypes,random,sys
os.sched_setaffinity(0,{0}) # the devices answer only the first CPU
os.mknod('/m',0o600|0o020000,os.makedev(1,1)); fd=os.open('/m',os.O_RDWR|os.O_SYNC); share=mmap.mmap(fd,0x200000,offset=0x43000000); regs=mmap.mmap(fd,0x1000,offset=0x0b000000)
reg=lambda o:ctypes.c_uint64.from_buffer(regs,o)
def call(op,node,body,which=0,n=None):
    m=struct.pack('<IIQQIIII',40+len(body),op,7,node,0,0,1,0)+body; share[0x100000:0x100000+len(m)]=m; reg(0x40).value=which<<32|(len(m) if n is None else n)
    l=struct.unpack('<Q',share[:8])[0]
    if not l: return None,b''
    size,err=struct.unpack('<Ii',share[0x180000:0x180008]); return err,share[0x180010:0x180000+size]
z=lambda s:s.encode()+b'\0'
def look(p,s): e,b=call(1,p,z(s)); return e,(struct.unpack('<Q',b[:8])[0] if e==0 else 0)
mode=sys.argv[1]
if mode=='aimed':
    assert look(1,'inside')[0]==0
    for s in ['..','.','','../secret','/etc/passwd','sub/../../secret','inside/','a'*5000]:
        e,n=look(1,s); print('lookup',s[:20],e); assert e!=0
    e,ln=look(1,'out'); print('link to a file outside: lookup',e); assert e==0
    e,b=call(14,ln,struct.pack('<II',0,0)); print('open it',e); assert e!=0
    e,b=call(4,ln,struct.pack('<IIQQQQQQIIIIIIII',8,0,0,0,0,0,0,0,0,0,0,0o777,0,0,0,0)); print('truncate it',e); assert e!=0
    e,b=call(4,ln,struct.pack('<IIQQQQQQIIIIIIII',1,0,0,0,0,0,0,0,0,0,0,0o777,0,0,0,0)); print('chmod it',e)
    e,b=call(4,ln,struct.pack('<IIQQQQQQIIIIIIII',0x30,0,0,0,0,5,5,0,0,0,0,0,0,0,0,0)); print('set its time',e)
    e,b=call(13,1,struct.pack('<Q',ln)+z('hard')); print('hard link it',e)
    e,ld=look(1,'outdir'); assert e==0
    for op in (27,): e,b=call(op,ld,struct.pack('<II',0,0)); print('list a linked folder',e); assert e!=0
    e,n=look(ld,'secret'); print('lookup through a linked folder',e); assert e!=0
    e,b=call(35,ld,struct.pack('<IIII',0x42,0o644,0,0)+z('made')); print('create through it',e); assert e!=0
    e,b=call(12,1,struct.pack('<Q',1)+z('inside')+z('../moved')); print('rename to ..',e); assert e!=0
    e,b=call(12,1,struct.pack('<Q',ld)+z('inside')+z('moved')); print('rename into a linked folder',e); assert e!=0
    e,b=call(10,1,z('../secret')); print('unlink ..',e); assert e!=0
    for node in (0,2**63,2**64-1,99999): 
        for op in (1,3,4,5,14,27,10,35): e,b=call(op,node,struct.pack('<IIII',0,0,0,0)+z('x')*30); assert e!=0,(op,node)
    for h in (2**63,2**64-1,99999):
        for op in (15,16,28,44,20): e,b=call(op,1,struct.pack('<QQIIII',h,0,64,0,0,0)); assert e!=0,(op,h)
    e,b=call(27,1,struct.pack('<II',0,0)); h=struct.unpack('<Q',b[:8])[0]
    for node in (1,ld,ln,0,99999,2**64-1): e,b=call(44,node,struct.pack('<QQIIII',h,0,65536,0,0,0)); print('details of a listing under node',node,e,len(b))
    e,b=call(44,1,struct.pack('<QQIIII',h,2**64-1,2**32-1,0,0,0)); print('listing from an absurd place',e,len(b))
    e,b=call(1,2,z('secret'),which=2); print('lookup beside a shared file',e); assert e!=0
    e,b=call(27,2,struct.pack('<II',0,0),which=2); print('list its folder',e); assert e!=0
    e,b=call(35,2,struct.pack('<IIII',0x42,0o644,0,0)+z('made'),which=2); print('create beside it',e); assert e!=0
    e,b=call(8,1,struct.pack('<IIII',0o010644,0,0,0)+z('pipe')); assert e==0; e,b=call(35,1,struct.pack('<IIII',0x41,0o644,0,0)+z('pipe')); print('create over a pipe that nobody reads',e); assert e!=0
    e,b=call(1,1,z('inside'),which=0); assert e==0; print('still answering')
else:
    R=random.Random(int(sys.argv[2])); ops=[1,2,3,4,5,6,8,9,10,11,12,13,14,15,16,17,18,20,25,26,27,27,28,29,35,42,44,44,45,99]; names=['inside','out','outdir','sub','..','../secret','x','y','/','.']
    for i in range(20000):
        op=R.choice(ops); body=R.choice([b'',struct.pack('<Q',R.choice([0,1,2,3,4,5,6,2**64-1]))*R.randrange(0,12),R.randbytes(R.randrange(0,64)),struct.pack('<IIII',R.choice([0,1,2,0x42,0x241]),0o644,0,0),struct.pack('<IIQQIIII',0x1ff,0,0,0,0,0,0,0)+R.randbytes(48)])+z(R.choice(names))+z(R.choice(names))
        call(op,R.choice([0,1,1,1,2,3,4,5,6,7,8,2**64-1]),body,which=R.choice([0,0,0,2]))
    print('done')
