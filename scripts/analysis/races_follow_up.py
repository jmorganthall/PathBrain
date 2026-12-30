import json,math,random,re,sys,os
from collections import defaultdict,Counter
from datetime import datetime
from statistics import median,mean
D=sys.argv[1]; J=lambda f:json.load(open(os.path.join(D,f),encoding='utf-8'))
random.seed(1)
M=('first_paint','largest_paint')
val={m:defaultdict(dict) for m in M}; fp_of={};t_of={};name={};dev=Counter();forced=set()
for m,f in zip(M,('loads_fcp.json','loads_lcp.json')):
    tmp=defaultdict(list)
    for r in J(f)['rows']:
        name[r['fingerprint']]=r['name']
        for l in r['loads']:
            i=l['run_id'];tmp[(i,r['site'])].append(l['value']);fp_of[i]=r['fingerprint']
            t=datetime.fromisoformat(l['at'].replace('Z','+00:00')).timestamp();t_of[i]=min(t_of.get(i,t),t)
            if m==M[0]:dev[l['device']]+=1
            if l['forced']:forced.add(i)
    for (i,s),v in tmp.items(): val[m][i][s]=median(v)
usual={}
for m in M:
    s=defaultdict(list)
    for d in val[m].values():
        for k,v in d.items(): s[k].append(v)
    top=max(map(len,s.values())); usual[m]=mean(median(v) for v in s.values() if 2*len(v)>=top)
    print(m,'usual ms',round(usual[m]),{k:(len(v),round(median(v))) for k,v in s.items()})
def gap(i,j):
    out={}
    for m in M:
        c=set(val[m][i])&set(val[m][j]); g=[100*math.log(val[m][j][s]/val[m][i][s]) for s in c if val[m][i][s]>0 and val[m][j][s]>0]
        if not g:return None
        out[m]=median(g)
    out['both']=mean(out[m] for m in M);return out
mu=J('matchups.json');P=[];used=set()
for h in mu['matchups']:
    for r in h['results']:
        i,j=sorted((r['a_window'],r['b_window']),key=lambda x:(t_of.get(x,0),x))
        if i in fp_of and j in fp_of and (g:=gap(i,j)): P.append((t_of[j],fp_of[i],fp_of[j],g,1.0));used|={i,j}
nj=len(P);o=sorted((i for i in fp_of if i not in forced),key=lambda i:(t_of[i],i))
for i,j in zip(o,o[1:]):
    if fp_of[i]!=fp_of[j] and t_of[j]-t_of[i]<1800 and not(i in used and j in used) and (g:=gap(i,j)): P.append((t_of[j],fp_of[i],fp_of[j],g,.5))
P.sort(key=lambda p:p[0])
F=sorted({f for p in P for f in p[1:3]});ix={f:k for k,f in enumerate(F)};n=len(F)
dt=lambda t:datetime.fromtimestamp(t).strftime('%m-%d %H:%M')
print('devices',dict(dev),'runs',len(fp_of),'duel pairs',nj,'light pairs',len(P)-nj,'profiles',n,dt(P[0][0]),dt(P[-1][0]),'rule',J('grade_rule.json').get('measures'))
cap={k:4*median(abs(p[3][k]) for p in P) for k in (*M,'both')}
y={k:[max(-cap[k],min(cap[k],p[3][k])) for p in P] for k in cap}
S={};sim=None

import time
T0=time.time()
def lu1(A,b):
    A=[r[:]+[v] for r,v in zip(A,b)];N=len(A);ld=0
    for c in range(N):
        pc=A[c];d=pc[c];ld+=math.log(d);tail=[x/d for x in pc[c+1:]]
        for r in range(c+1,N):
            q=A[r];m=q[c]
            if m:q[c+1:]=[a-m*b for a,b in zip(q[c+1:],tail)]
    R=[0.]*N
    for c in range(N-1,-1,-1):R[c]=(A[c][N]-sum(a*b for a,b in zip(A[c][c+1:N],R[c+1:])))/A[c][c]
    return R,ld
def own(idx,yy,tp,s,wt=lambda i:P[i][4]):
    act=sorted({ix[f] for i in idx for f in P[i][1:3]});at={a:k for k,a in enumerate(act)};N=len(act)
    H=[[0.]*N for _ in act];r=[0.]*N;c0=ln=0
    for i in range(N):H[i][i]=1/tp**2
    for i in idx:
        w=wt(i)/s/s;a=at[ix[P[i][1]]];b=at[ix[P[i][2]]];H[a][a]+=w;H[b][b]+=w;H[a][b]-=w;H[b][a]-=w;r[a]-=w*yy[i];r[b]+=w*yy[i];c0+=w*yy[i]**2;ln+=math.log(w)
    z,ld=lu1(H,r);u=[0.]*n
    for a,v in zip(act,z):u[a]=v
    return u,-.5*(c0-sum(a*b for a,b in zip(r,z))+ld+N*math.log(tp**2)-ln)
def curve(idx,yy,grid=(.1,.2,.3,.45,.6,.8,1.,1.5)):
    s0=math.sqrt(mean(yy[i]**2 for i in idx));res=[(0,0)]
    for tp in grid:
        # noise shrinks by the part the spread explains
        s=math.sqrt(max(s0*s0-2*tp*tp,1));l0=-.5*sum(yy[i]**2/s0/s0+2*math.log(s0) for i in idx);res.append((own(idx,yy,tp,s,lambda i:1.)[1]-l0,tp))
    m=max(res)[0];return s0,max(res)[1],max(t for v,t in res if v>m-1.92),[(t,round(v,1)) for v,t in res]
duel=[i for i,p in enumerate(P) if p[4]==1]
print('DUELS ONLY: spread between profiles (one sd). likeliest, then the most the data allows (95%)')
for k in('both',*M):
    s0,b,hi,c=curve(duel,y[k]);ms=[usual[m]/100 for m in M]
    print(k,'pair noise %.2f%%'%s0,'likeliest %.2f%%'%b,'at most %.2f%%'%hi,('= FCP %.1f ms, LCP %.1f ms'%(hi*ms[0],hi*ms[1])),c,'%.0fs'%(time.time()-T0),flush=True)
def fwd(yy,s):
    pr=[];cu=[int(len(duel)*q) for q in(.4,.6,.8,1)]
    for c,d in zip(cu,cu[1:]):
        u=own(duel[:c],yy,.8,s,lambda i:1.)[0];pr+=[(u[ix[P[i][2]]]-u[ix[P[i][1]]],yy[i]) for i in duel[c:d]]
    pr=[q for q in pr if q[0] and q[1]];bg=sorted(pr,key=lambda q:-abs(q[0]))[:len(pr)//4]
    c=sum(a*b for a,b in pr)/math.sqrt(sum(a*a for a,_ in pr)*sum(b*b for _,b in pr))
    return 'corr %.3f z %.1f right side %.1f%% of %d, boldest quarter %.1f%%'%(c,c*math.sqrt(len(pr)),100*mean(a*b>0 for a,b in pr),len(pr),100*mean(a*b>0 for a,b in bg))
print('\nPOSITIVE CONTROL: same real races, with made-up profile differences added on top')
print('as measured:',fwd(y['both'],4.3),flush=True)
for add in(.25,.5,1.,1.5):
    for sd in(1,2):
        rr=random.Random(sd*100+int(add*100));e=[rr.gauss(0,add) for _ in F]
        yy=[v+e[ix[P[i][2]]]-e[ix[P[i][1]]] for i,v in enumerate(y['both'])];s0,b,hi,_=curve(duel,yy,(.3,.6,1.,1.5))
        print('added sd %.2f%% (FCP %.1f ms, LCP %.1f ms):'%(add,add*usual[M[0]]/100,add*usual[M[1]]/100),'found %.2f%%'%b,fwd(yy,4.3),'%.0fs'%(time.time()-T0),flush=True)
print('\nDO THE BUSIEST PROFILES REPEAT? each one, first half of its duels against its second half (ms, minus = faster than its rivals)')
by=defaultdict(list)
for i in duel:
    for f,sg in((P[i][1],-1),(P[i][2],1)):by[f].append((i,sg))
rows=[]
for f,v in sorted(by.items(),key=lambda q:-len(q[1])):
    if len(v)<40:break
    h=len(v)//2;g=lambda w,m:mean(sg*y[m][i] for i,sg in w)*usual[m]/100
    rows.append([g(w,m) for w in(v[:h],v[h:]) for m in M]);print(name[f],len(v),'FCP %.1f then %.1f | LCP %.1f then %.1f'%(rows[-1][0],rows[-1][2],rows[-1][1],rows[-1][3]),'+- FCP %.1f LCP %.1f each half'%tuple(math.sqrt(mean(y[m][i]**2 for i,_ in v)/h)*usual[m]/100 for m in M))
print('same direction both halves FCP',sum(r[0]*r[2]>0 for r in rows),'LCP',sum(r[1]*r[3]>0 for r in rows),'of',len(rows))
print('\nSITE BY SITE duels (log gap %, capped at 4x median)')
for m in M:
    for st in sorted({q for d in val[m].values() for q in d}):
        yy=[0.]*len(P);ids=[]
        R={}
        for h in mu['matchups']:
            for r in h['results']:
                i,j=sorted((r['a_window'],r['b_window']),key=lambda x:(t_of.get(x,0),x))
                if i in t_of and j in t_of:R.setdefault((t_of[j],fp_of[i],fp_of[j]),(i,j))
        for i in duel:
            q=R.get(tuple(P[i][:3]))
            if q and all(val[m][x].get(st,0)>0 for x in q):yy[i]=100*math.log(val[m][q[1]][st]/val[m][q[0]][st]);ids.append(i)
        c=4*median(abs(yy[i]) for i in ids);yy=[max(-c,min(c,v)) for v in yy]
        s0,b,hi,cv=curve(ids,yy,(.5,1.,2.,3.));print(m,st,'pairs',len(ids),'pair noise %.1f%%'%s0,'likeliest %.1f%% at most %.1f%%'%(b,hi),cv,'%.0fs'%(time.time()-T0),flush=True)
OFF='4fec6d3d933e'
print('\nSQM OFF tests',[ (f,name[f],sum(v==f for v in fp_of.values())) for f in set(fp_of.values()) if f==OFF or 'off' in name[f].lower() or name[f]=='No Shaper'])
for i,p in enumerate(P):
    if OFF in p[1:3]:
        sg=1 if p[2]==OFF else -1;print(dt(p[0]),'against',name[p[1] if sg==1 else p[2]],'duel' if p[4]==1 else 'light','off slower by FCP %.1f LCP %.1f ms'%tuple(sg*p[3][m]*usual[m]/100 for m in M))
