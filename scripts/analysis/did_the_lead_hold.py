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

WHO=sys.argv[3:]
old={};
for r in json.load(open(os.path.join(OLD,'loads_fcp.json'),encoding='utf-8'))['rows']:
    for l in r['loads']:old[l['run_id']]=1
cut=max(t_of[i] for i in old if i in t_of);allx=list(range(len(P)));pl=places(allx);R=sorted(range(n),key=lambda a:pl[0][a]+pl[1][a])
rk=J('ranking.json')['rows'];print('cutoff',dt(cut),'| PathBrain top 8 (ms behind first)',[(r['name'],r['pairs'],*[round(b['gap'],1) for b in r['behind']]) for r in rk[:8]])
def show(lab,v):
    if v:print('  ',lab,len(v),'comparisons,',sum(P[i][4]==1 for _,i in v),'duels,',len({P[i][1] if s==1 else P[i][2] for s,i in v}),'rivals',dt(P[v[0][1]][0]),'to',dt(P[v[-1][1]][0]),*['%s %.1f+-%.1f ms'%(m,mean(s*y[m][i] for s,i in v)*um[k],math.sqrt(mean(y[m][i]**2 for i in allx)/len(v))*um[k]) for k,m in enumerate(M)],'both %.2f%%+-%.2f'%(mean(s*y['both'][i] for s,i in v),math.sqrt(mean(q*q for q in y['both'])/len(v))),'won %.0f%%'%(100*mean(s*(y[M[0]][i]+y[M[1]][i])<0 for s,i in v)))
for w in WHO or [rk[0]['name']]:
    f=next((f for f in F if name[f]==w),None)
    if not f:print('no',w);continue
    v=[(1 if p[2]==f else -1,i) for i,p in enumerate(P) if f in p[1:3]];a=ix[f]
    print(w,'place',R.index(a)+1,'PathBrain place',next((k+1 for k,r in enumerate(rk) if r['fingerprint']==f),None),'chart FCP %.1f LCP %.1f'%tuple(usual[m]+pl[k][a]*um[k] for k,m in enumerate(M)),'middle FCP %.1f LCP %.1f'%tuple(usual[m]+median(pl[k])*um[k] for k,m in enumerate(M)))
    new=[q for q in v if P[q[1]][0]>cut];show('BEFORE',[q for q in v if P[q[1]][0]<=cut]);show('NEW',new);show('NEW duels only',[q for q in new if P[q[1]][4]==1])
    h=len(new)//2;show('new, first half',new[:h]);show('new, second half',new[h:]);show('all',v)
