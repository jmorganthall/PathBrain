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
# settings
S={}
def num(v):
    x=re.search(r'[\d.]+',str(v));return float(x.group()) if x else None
raw={}
for f,key in(('optimizer.json','profiles'),('profiles.json','profiles')):
    for p in J(f)[key]:
        if p.get('settings') and p['fingerprint'] not in raw: raw[p['fingerprint']]=p['settings']
for f in F:
    st=raw.get(f)
    if not isinstance(st,list):continue
    d={}
    for q in st:
        w='dn' if 'down' in str(q.get('label')).lower() else 'up'
        for k in('quantum','target','interval','limit','ecn','download_bandwidth','flows'):
            v=q.get(k); v={True:1.,False:0.}.get(v) if isinstance(v,bool) else num(v) if v is not None else None
            if v is not None:d[w+'_'+k]=v
        if q.get('enabled') is False:d['off']=1.
    S[f]=d
off=[f for f in F if 'off' in name.get(f,'').lower() or not S.get(f) or S[f].get('off')]
print('profiles with settings',len(S),'no usable settings:',[(name.get(f),f[:8]) for f in off])
G=[f for f in F if f not in off]
feat=[]
for k in sorted({k for f in G for k in S[f]}):
    v=Counter(S[f].get(k) for f in G)
    print(' setting',k,'values',len(v),sorted(v.items(),key=lambda x:-x[1])[:8],'range',min(x for x in v if x is not None),max(x for x in v if x is not None))
    if len(v)>1 and None not in v and min(v[x]for x in v)<len(G) and len(G)-max(v.values())>=5: feat.append(k)
X={}
for k in feat:
    l=[math.log(S[f][k]) if min(S[g][k] for g in G)>0 else S[f][k] for f in G];a=mean(l);s=math.sqrt(mean((z-a)**2 for z in l))
    for f,z in zip(G,l):X[(f,k)]=(z-a)/s
print('varying settings used',feat)
sim=[[0.]*n for _ in F]
for i,f in enumerate(F):
    for j,g in enumerate(F):
        if f in off or g in off: sim[i][j]=float(i==j)
        else: sim[i][j]=math.exp(-sum((X[(f,k)]-X[(g,k)])**2 for k in feat)/2/1.0)
def lu(A,B):
    A=[r[:]+b[:] for r,b in zip(A,B)];N=len(A);ld=0
    for c in range(N):
        p=max(range(c,N),key=lambda r:abs(A[r][c]))
        A[c],A[p]=A[p],A[c];pc=A[c];d=pc[c];ld+=math.log(abs(d));tail=[x/d for x in pc[c+1:]];pc[c+1:]=tail
        for r in range(c+1,N):
            q=A[r];m=q[c]
            if m: q[c+1:]=[a-m*b for a,b in zip(q[c+1:],tail)]
    K=len(B[0]);R=[None]*N
    for c in range(N-1,-1,-1):
        v=A[c][N:];rw=A[c]
        for j in range(c+1,N):
            m=rw[j]
            if m: v=[a-m*b for a,b in zip(v,R[j])]
        R[c]=v
    return R,ld
def fit(idx,yy,tp,ts,s,full=False):
    act=sorted({ix[f] for i in idx for f in P[i][1:3]});at={a:k for k,a in enumerate(act)};N=len(act)
    st=[[0.]*N for _ in act];r=[0.]*N;yy2=0;ln=0
    for i in idx:
        _,a,b,_,w=P[i];w/=s*s;a=at[ix[a]];b=at[ix[b]];st[a][a]+=w;st[b][b]+=w;st[a][b]-=w;st[b][a]-=w;r[a]-=w*yy[i];r[b]+=w*yy[i];yy2+=w*yy[i]**2;ln+=math.log(w)
    K=[[ts*ts*sim[i][j]+(tp*tp if i==j else 0) for j in act] for i in act]
    IK=[[sum(m*K[q][j] for q,m in e) +(i==j) for j in range(N)] for i,e in enumerate([[(q,m) for q,m in enumerate(rw) if m] for rw in st])]
    z,ld=lu(IK,[[v] for v in r]); z=[v[0] for v in z]
    u=[sum(ts*ts*sim[i][a]*v for a,v in zip(act,z))+(tp*tp*z[at[i]] if i in at else 0) for i in range(n)]
    ll=-.5*(yy2-sum(r[k]*u[a] for k,a in enumerate(act))+ld-ln)
    if not full:return u,ll
    KK=[[ts*ts*sim[i][j]+(tp*tp if i==j else 0) for j in range(n)] for i in range(n)]
    # posterior cov = K - K S (I+KS)^-1 K for all profiles active
    inv,_=lu(IK,st);C=[[KK[i][j] for j in range(n)] for i in range(n)]
    T=[[sum(a*b for a,b in zip(inv[q],[K[t][j] for t in range(N)])) for j in range(N)] for q in range(N)]
    for i in range(N):
        for j in range(N): C[act[i]][act[j]]-=sum(K[i][q]*T[q][j] for q in range(N))
    return u,C
allx=list(range(len(P)));best={}
for k in('both',*M):
    s0=math.sqrt(mean(v*v*P[i][4] for i,v in enumerate(y[k])));res=[]
    for s in(s0,.95*s0):
        for tp in(0,.3,.6,1,1.6):
            for ts in(0,.3,.6,1,1.6): 
                if tp or ts: res.append((fit(allx,y[k],tp,ts,s)[1],tp,ts,s))
                else: res.append((-.5*sum(v*v*P[i][4]/s/s-math.log(P[i][4]/s/s) for i,v in enumerate(y[k])),0,0,s))
    z=max(r[0] for r in res if r[1]==r[2]==0);res.sort(reverse=True);best[k]=res[0]
    print('LIKELIHOOD',k,'pair noise sd %',round(s0,2),'best (gain over all-equal, own-spread%, settings-spread%, noise)',[(round(r[0]-z,2),*map(lambda q:round(q,2),r[1:])) for r in res[:5]],'best own-only',max((round(r[0]-z,2),r[1]) for r in res if r[2]==0),'best settings-only',max((round(r[0]-z,2),r[2]) for r in res if r[1]==0))
def score(pr,k,lab):
    pr=[(a,b) for a,b in pr if a]
    if len(pr)<20: print(lab,k,'too few',len(pr));return
    sxy=sum(a*b for a,b in pr);c=sxy/math.sqrt(sum(a*a for a,_ in pr)*sum(b*b for _,b in pr))
    nul=0
    for _ in range(2000): nul+=sum(a*b*random.choice((1,-1)) for a,b in pr)>=sxy
    gain=100*(1-sum((a-b)**2 for a,b in pr)/sum(b*b for _,b in pr));big=sorted(pr,key=lambda q:-abs(q[0]))[:len(pr)//4]
    print(lab,k,'n',len(pr),'corr %.3f'%c,'luck p %.3f'%(nul/2000),'slope %.2f'%(sxy/sum(a*a for a,_ in pr)),'right side %.1f%%'%(100*mean(a*b>0 for a,b in pr)),'error cut %.2f%%'%gain,'| boldest quarter: right %.1f%%, predicted %.2f%%, got %.2f%%'%(100*mean(a*b>0 for a,b in big),mean(abs(a) for a,_ in big),mean(b*(1 if a>0 else -1) for a,b in big)))
print('\nFORWARD: fit on the past, predict the next block of duels')
cuts=[int(len(P)*q) for q in(.35,.45,.55,.65,.75,.85,1)]
for k in('both',*M):
    s=best[k][3];mods={'official scale(pull16)':(s/4,0),'own small':(.6,0),'settings only':(0,1),'own+settings':(.6,.8)}
    for lab,(tp,ts) in mods.items():
        pr=[]
        for c,d in zip(cuts,cuts[1:]):
            u=fit(range(c),y[k],tp,ts,s)[0]; pr+=[(u[ix[P[i][2]]]-u[ix[P[i][1]]],y[k][i]) for i in range(c,d) if P[i][4]==1]
        score(pr,k,lab)
print('\nNEW PROFILES: settings only, profile never seen')
sh=G[:];random.shuffle(sh)
for k in('both',*M):
    for ts in(.6,1.5):
        pr=[]
        for q in range(8):
            H=set(sh[q::8]);u=fit([i for i in allx if not H&set(P[i][1:3])],y[k],0,ts,best[k][3])[0]
            pr+=[(u[ix[p[2]]]-u[ix[p[1]]],y[k][i]) for i,p in enumerate(P) if H&set(p[1:3]) and not set(off)&set(p[1:3])]
        score(pr,k,'unseen ts=%s'%ts)
print('\nONE SETTING AT A TIME (ms, going from its low 10% to its high 10%; minus = higher is faster)')
for m in M:
    for k in feat:
        xs=sorted(X[(f,k)] for f in G);span=xs[int(.9*len(xs))]-xs[int(.1*len(xs))]
        rows=[(X[(p[2],k)]-X[(p[1],k)],y[m][i],p[4],p[1],p[2]) for i,p in enumerate(P) if not set(off)&set(p[1:3])]
        sxx=sum(w*a*a for a,_,w,_,_ in rows);b=sum(w*a*c for a,c,w,_,_ in rows)/sxx;cl=defaultdict(float)
        for a,c,w,f,g in rows:
            e=w*a*(c-b*a);cl[f]+=e/math.sqrt(2);cl[g]+=e/math.sqrt(2)
        se=math.sqrt(sum(v*v for v in cl.values()))/sxx
        print(m,k,'%.1f ms'%(b*span*usual[m]/100),'z %.1f'%(b/se if se else 0),'span',xs[int(.1*len(xs))].__round__(2),xs[int(.9*len(xs))].__round__(2))
        qs=sorted(set(S[f][k] for f in G));
        if k.endswith('quantum'):
            es=[qs[int(len(qs)*z/6)] for z in range(1,6)];bi=lambda f:sum(S[f][k]>=e for e in es);T=defaultdict(list)
            for i,p in enumerate(P):
                if not set(off)&set(p[1:3]) and bi(p[1])!=bi(p[2]): T[bi(p[1])].append(-y[m][i]);T[bi(p[2])].append(y[m][i])
            print('   bins at',es,'mean gap to rivals ms',[(len(T[z]),round(mean(T[z])*usual[m]/100,1),'+-%.1f'%(math.sqrt(mean(v*v for v in T[z])/len(T[z]))*usual[m]/100)) for z in sorted(T)])
print('\nSQM OFF / no settings vs everyone')
for f in off:
    for m in M:
        v=[(y[m][i] if p[2]==f else -y[m][i]) for i,p in enumerate(P) if f in p[1:3]]
        if len(v)>3:print(name.get(f),f[:8],m,'pairs',len(v),'slower by %.1f ms +- %.1f'%(mean(v)*usual[m]/100,math.sqrt(mean(x*x for x in v)/len(v))*usual[m]/100),'lost',sum(x>0 for x in v))
print('\nORDER: second minus first',{m:round(mean(y[m]),2) for m in M})
cnt=Counter(f for p in P for f in p[1:3]);dc=Counter(f for p in P if p[4]==1 for f in p[1:3])
_,tp,ts,s=best['both']
if tp==ts==0: tp=.6
u,C=fit(allx,y['both'],tp,ts,s,True);um={m:fit(allx,y[m],tp,ts,best[m][3])[0] for m in M}
L=[[0.]*n for _ in F]
for i in range(n):
    for j in range(i+1):
        q=C[i][j]-sum(a*b for a,b in zip(L[i][:j],L[j][:j]));L[i][j]=math.sqrt(max(q,1e-9)) if i==j else q/L[j][j]
top=[0]*n;t25=[0]*n;t10=[0]*n;B=1500
for _ in range(B):
    z=[random.gauss(0,1) for _ in F];d=[u[i]+sum(a*b for a,b in zip(L[i],z)) for i in range(n)];r=sorted(range(n),key=d.__getitem__);top[r[0]]+=1
    for a in r[:10]:t10[a]+=1
    for a in r[:n//4]:t25[a]+=1
mid=median(u);R=sorted(range(n),key=u.__getitem__);md={m:median(um[m]) for m in M}
print('\nCANDIDATES own',tp,'settings',ts,'(ms against the middle profile; chance best / top10 / top quarter)')
for r in R[:15]+R[-5:]:
    f=F[r];print(name.get(f),f[:8],'tests',cnt[f],'duelpairs',dc[f],'FCP %.1f LCP %.1f'%tuple((um[m][r]-md[m])*usual[m]/100 for m in M),'sd%% %.2f vs score %.2f'%(math.sqrt(C[r][r]),u[r]-mid),'best %.0f%% top10 %.0f%% topQ %.0f%%'%(100*top[r]/B,100*t10[r]/B,100*t25[r]/B),S.get(f))
print('spread of the scale: best-worst ms',{m:round((max(um[m])-min(um[m]))*usual[m]/100,1) for m in M})
print('official ranking top',[(r['name'],r['pairs'],r['behind']) for r in J('ranking.json')['rows'][:8]])
