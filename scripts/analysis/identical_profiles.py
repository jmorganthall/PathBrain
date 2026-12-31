# All profiles EQUAL. PathBrain's own rules (number one races the field, closest first, 8 h rest, light tests by night) and pair noise as measured. What does the chart look like?
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
import numpy as np,sys
seed=int(sys.argv[1]);r=np.random.default_rng(seed)
N0=150;NP=369;DUELS=2563
C=np.array([[5.32**2,13.6],[13.6,5.02**2]]);Lc=np.linalg.cholesky(C)
pairs=[];met={};t=0.
known=list(range(N0))
def light(a,b):pairs.append((a,b,.5,*(Lc@r.normal(size=2))))
for a,b in zip(known,known[1:]):light(a,b)
def place():
    n=len(known);A=np.eye(n)*16.;P=np.array(pairs);a=P[:,0].astype(int);b=P[:,1].astype(int);w=P[:,2]
    np.add.at(A,(a,a),w);np.add.at(A,(b,b),w);np.add.at(A,(a,b),-w);np.add.at(A,(b,a),-w)
    X=[]
    for k in(3,4):
        g=P[:,k];c=4*np.median(abs(g));g=np.clip(g,-c,c)*w;v=np.zeros(n);np.add.at(v,a,-g);np.add.at(v,b,g);X.append(v)
    return np.linalg.solve(A,np.array(X).T)
nd=0;hub=[];turn=0
while nd<DUELS:
    if turn%6==0:o=np.argsort(place().mean(1))
    turn+=1
    night=(t%24)<8
    if night and len(known)<NP and r.random()<.4:
        known.append(len(known));light(len(known)-2,len(known)-1);t+=.03;continue
    m=None;chal=r.random()<.6
    for one in o:
        for rng in((o[12:],o[:12]) if chal else (o[:12],o[12:])):
            for x in rng:
                if x!=one and t-met.get(frozenset((one,x)),-99)>=8:m=(one,x);break
            if m:break
        if m:break
    met[frozenset(m)]=t;hub.append(m[0])
    for _ in range(2):pairs.append((*m,1.,*(Lc@r.normal(size=2))));nd+=1
    t+=.06
u=place();s=u.mean(1);d=s-np.median(s);cnt=np.bincount(np.array(pairs)[:,:2].astype(int).ravel())
f=d<-.45;l=d>.45
print(seed,'fast',f.sum(),'slow',l.sum(),'front %.1f ms FCP %.1f LCP'%tuple((u[np.argmin(s)]-np.median(u,0))*[5.27,10.42]),'back FCP %.1f LCP %.1f'%tuple((u[np.argmax(s)]-np.median(u,0))*[5.27,10.42]),'comparisons fast/slow/mid',np.median(cnt[f]) if f.any() else 0,np.median(cnt[l]) if l.any() else 0,np.median(cnt[~f&~l]),'number ones',len(set(hub)))
if len(sys.argv)>2:np.savetxt(sys.argv[2],np.c_[529+(u[:,0]-np.median(u[:,0]))*5.27,1049+(u[:,1]-np.median(u[:,1]))*10.42,cnt,s])
