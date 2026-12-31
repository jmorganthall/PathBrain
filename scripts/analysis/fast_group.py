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

import time,hashlib
OLD=sys.argv[2] if len(sys.argv)>2 else None
OFF=hashlib.sha1(b'\x00sqm_off').hexdigest()[:12]
um=[usual[m]/100 for m in M]
def cg(L,own,want):
    x=[0.]*len(own);r=want[:];z=[a/d for a,d in zip(r,own)];q=z[:];rz=first=sum(a*b for a,b in zip(r,z))
    for _ in range(200):
        if rz<=first*1e-18:break
        Aq=[d*v-sum(w*q[j] for j,w in l.items()) for d,v,l in zip(own,q,L)];al=rz/sum(a*b for a,b in zip(q,Aq))
        x=[a+al*c for a,c in zip(x,q)];r=[a-al*c for a,c in zip(r,Aq)];z=[a/d for a,d in zip(r,own)];nz=sum(a*b for a,b in zip(r,z));q=[a+nz/rz*c for a,c in zip(z,q)];rz=nz
    return x
def places(idx,yy=None,pull=16.):
    """the live chart's own method: FCP and LCP place of every profile, percent, minus = faster than the middle"""
    L=[defaultdict(float) for _ in F];o=[pull]*n;out=[]
    for i in idx:
        a,b,w=ix[P[i][1]],ix[P[i][2]],P[i][4];L[a][b]+=w;L[b][a]+=w;o[a]+=w;o[b]+=w
    for m in M:
        v=[0.]*n;g=[(yy[m][i] if yy else P[i][3][m]) for i in idx];c=4*median([abs(q) for q in g if q] or [0])
        for i,q in zip(idx,g):
            q=max(-c,min(c,q))*P[i][4];v[ix[P[i][1]]]-=q;v[ix[P[i][2]]]+=q
        out.append(cg(L,o,v))
    return out
def front(pl,idx,cut=.45):
    seen=sorted({ix[f] for i in idx for f in P[i][1:3]});c=[(pl[0][a]+pl[1][a])/2 for a in seen];md=median(c)
    return {a for a,v in zip(seen,c) if v<md-cut},{a for a,v in zip(seen,c) if v>md+cut},seen
pl=places(allx:=list(range(len(P))));T,Sl,seen=front(pl,allx)
rk=J('ranking.json');rows={r['fingerprint']:r for r in rk['rows']}
com=[f for f in F if f in rows];of=[rows[f]['behind_pct'] for f in com];me=[(pl[0][ix[f]]+pl[1][ix[f]])/2 for f in com]
a,b=mean(of),mean(me);print('my places against PathBrain own ranking: profiles',len(com),'of',len(rows),'corr %.3f'%(sum((p-a)*(q-b) for p,q in zip(of,me))/math.sqrt(sum((p-a)**2 for p in of)*sum((q-b)**2 for q in me))))
cnt=Counter(f for p in P for f in p[1:3]);dc=Counter(f for p in P if p[4]==1 for f in p[1:3]);opp=defaultdict(set)
for p in P:opp[p[1]].add(p[2]);opp[p[2]].add(p[1])
print('\nCHART SHAPE fast group (0.45% or more in front of the middle, FCP and LCP together):',len(T),'slow group (same distance behind):',len(Sl),'of',len(seen))
q=lambda v:[round(sorted(v)[int(len(v)*z)]) for z in(.1,.25,.5,.75,.9)] if v else []
rest=[a for a in seen if a not in T and a not in Sl]
for lab,g in(('fast',T),('slow',Sl),('middle',rest)):print(lab,'comparisons 10/25/50/75/90%',q([cnt[F[a]] for a in g]),'duels',q([dc[F[a]] for a in g]),'rivals',q([len(opp[F[a]]) for a in g]),'at FCP %.1f LCP %.1f'%tuple(usual[m]+median(pl[k][a] for a in g)*um[k] for k,m in enumerate(M)) if g else '')
def vs(A,B,idx,yy=None):
    """group A against group B in these pairs: (pairs, wins of A on both together, FCP gap ms, se, LCP gap ms, se), minus = A faster"""
    r=[]
    for i in idx:
        a,b=ix[P[i][1]],ix[P[i][2]];sg=1 if b in A and a in B else -1 if a in A and b in B else 0
        if sg:r.append([sg*y[m][i] for m in M])
    if not r:return None
    e=[(mean(v)*u,math.sqrt(mean(x*x for x in v)/len(v))*u) for v,u in zip(zip(*r),um)]
    return dict(pairs=len(r),won='%.0f%%'%(100*mean(sum(v)<0 for v in r)),FCP='%.1f+-%.1f'%e[0],LCP='%.1f+-%.1f'%e[1])
duel=[i for i in allx if P[i][4]==1];notT=lambda T,s:{a for a in s if a not in T}
print('\nIN THE RACES THAT PICKED IT: fast group against everyone else',vs(T,notT(T,seen),allx))
if OLD:
    oldruns={l['run_id'] for f in('loads_fcp.json',) for r in json.load(open(os.path.join(OLD,f),encoding='utf-8'))['rows'] for l in r['loads']}
    last=max(t_of[i] for i in oldruns if i in t_of);past=[i for i in allx if P[i][0]<=last];new=[i for i in allx if P[i][0]>last]
    T0,S0,s0=front(places(past),past);print('\nFRESH RACES: picked from everything up to',dt(last),'fast group',len(T0),'slow group',len(S0),'; races since',len(new))
    print(' while picking:',vs(T0,notT(T0,s0),past),'\n since, against everyone else:',vs(T0,notT(T0,set(range(n))),new),'\n since, slow group against everyone else:',vs(S0,notT(S0,set(range(n))),new))
    pp=places(past);pr=[(sum(pp[k][ix[P[i][2]]]-pp[k][ix[P[i][1]]] for k in(0,1)),y[M[0]][i]+y[M[1]][i]) for i in new];pr=[z for z in pr if z[0] and z[1]]
    print(' every fresh race called from the chart: right %.1f%% of %d'%(100*mean(a*b>0 for a,b in pr),len(pr)))
    print(' still in the fast group now',len({F[a] for a in T0}&{F[a] for a in T}),'of',len(T0),'; now fast but not then',len(T-T0))
print('\nROLLING: at each point the fast group so far, then its next races against the rest')
S1=[];S2=[];K=[int(len(P)*z/16) for z in range(5,17)]
def add(S,A,idx):
    for i in idx:
        a,b=ix[P[i][1]],ix[P[i][2]]
        if (a in A)!=(b in A):sg=1 if b in A else -1;S.append([sg*y[m][i] for m in M])
for c,d in zip(K,K[1:]):
    p=list(range(c));A,_,_=front(places(p),p);add(S1,A,p);add(S2,A,range(c,d))
for lab,S in(('races that picked it',S1),('next races',S2)):
    if S:print(lab,len(S),'won %.1f%%'%(100*mean(sum(v)<0 for v in S)),*['%s %.1f+-%.1f ms'%(m,mean(v[k] for v in S)*um[k],math.sqrt(mean(v[k]**2 for v in S)/len(S))*um[k]) for k,m in enumerate(M)])
print('\nSPLIT IN HALF 20 times: fast group picked on one half, checked on the other')
ra=random.Random(3);R1=[];R2=[]
for _ in range(20):
    h=allx[:];ra.shuffle(h);A,B=h[:len(h)//2],h[len(h)//2:];G,_,_=front(places(A),A,.3);u=[];v=[];add(u,G,A);add(v,G,B)
    if u and v:R1.append([mean(q[k] for q in u)*um[k] for k in(0,1)]);R2.append([mean(q[k] for q in v)*um[k] for k in(0,1)]+[mean(sum(q)<0 for q in v)])
print('on the half that picked it FCP %.1f LCP %.1f ms | on the other half FCP %.1f LCP %.1f ms, won %.1f%%'%(*[mean(r[k] for r in R1) for k in(0,1)],*[mean(r[k] for r in R2) for k in(0,1)],100*mean(r[2] for r in R2)))
print('\nSAME RACES, WINNERS DRAWN BY LOT (30 times): sizes of fast/slow group',end=' ')
z=[]
for _ in range(30):
    sg=[ra.choice((-1,1)) for _ in P];g=front(places(allx,{m:[a*b for a,b in zip(sg,y[m])] for m in M}),allx);z.append((len(g[0]),len(g[1])))
print(z)
print('\nSTALLS: fast group size with the 5%% biggest gaps left out',end=' ')
lim=sorted(max(abs(P[i][3][m]) for m in M) for i in allx)[int(.95*len(P))];kp=[i for i in allx if max(abs(P[i][3][m]) for m in M)<=lim];G2=front(places(kp),kp)[0];print(len(G2),'shared with the chart',len(G2&T),'gap limit %.0f%%'%lim)
print('WITHOUT THE PULL TO THE MIDDLE (pull 1): fast',len(front(places(allx,pull=1.),allx)[0]),'slow',len(front(places(allx,pull=1.),allx)[1]))
print('who the fast group raced: share of its comparisons against its own members %.0f%%'%(100*mean((ix[p[2]] in T) for p in P if ix[p[1]] in T)))
raw={}
for f in('profiles.json','optimizer.json'):
    for p in J(f)['profiles']:
        if p.get('settings') and p['fingerprint'] not in raw:raw[p['fingerprint']]=p['settings']
def se(f):
    d={}
    for q_ in raw.get(f) or []:
        w='down ' if 'down' in str(q_.get('label')).lower() else 'up '
        for k in('quantum','target','interval','limit','ecn','download_bandwidth','flows'):d[w+k]=str(q_.get(k))
    return d
Q={a:se(F[a]) for a in seen};GT=[a for a in T if Q[a]];GR=[a for a in rest if Q[a]]
print('\nSETTINGS known for',len(GT),'of',len(T),'fast and',len(GR),'of',len(rest),'middle. Values where the shares differ most')
if GT and GR:
    o=[]
    for k in sorted({k for a in GT+GR for k in Q[a]}):
        for v in {Q[a].get(k) for a in GT+GR}:
            x=sum(Q[a].get(k)==v for a in GT);w=sum(Q[a].get(k)==v for a in GR);pp=(x+w)/(len(GT)+len(GR))
            if x+w>=5 and pp<1:o.append(((x/len(GT)-w/len(GR))/math.sqrt(pp*(1-pp)*(1/len(GT)+1/len(GR))),k,v,'%.0f%% of fast, %.0f%% of middle'%(100*x/len(GT),100*w/len(GR))))
    o.sort(key=lambda r:-abs(r[0]));print(len(o),'values compared; about',round(len(o)*.046,1),'would pass 2.0 by luck');[print(' z %.1f'%r[0],*r[1:]) for r in o[:14]]
print('\nFAST GROUP, front first: name, comparisons, duels, chart FCP LCP, plain average gap to rivals ms, won, last tested')
for a in sorted(T,key=lambda a:pl[0][a]+pl[1][a]):
    f=F[a];v=[(1 if p[2]==f else -1,i,p[0]) for i,p in enumerate(P) if f in p[1:3]]
    print(name[f],len(v),dc[f],'%.1f %.1f'%tuple(usual[m]+pl[k][a]*um[k] for k,m in enumerate(M)),'| %.1f %.1f'%tuple(mean(s*y[m][i] for s,i,_ in v)*um[k] for k,m in enumerate(M)),'| won %.0f%%'%(100*mean(s*(y[M[0]][i]+y[M[1]][i])<0 for s,i,_ in v)),dt(max(t for *_,t in v)))
if OFF in ix:
    a=ix[OFF];v=[(1 if p[2]==OFF else -1,i) for i,p in enumerate(P) if OFF in p[1:3]]
    print('\nSQM OFF: comparisons',len(v),'duels',dc[OFF],'plain average slower by FCP %.1f LCP %.1f ms'%tuple(mean(s*P[i][3][m] for s,i in v)*um[k] for k,m in enumerate(M)),'| on the chart behind the median by FCP %.1f LCP %.1f ms'%tuple((pl[k][a]-median(pl[k][c] for c in seen))*um[k] for k in(0,1)))
    for s,i in v:print(' ',dt(P[i][0]),name[P[i][1] if s==1 else P[i][2]],'duel' if P[i][4]==1 else 'light','FCP %.1f LCP %.1f'%tuple(s*P[i][3][m]*um[k] for k,m in enumerate(M)))
