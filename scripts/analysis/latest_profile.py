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

allx=list(range(len(P)))
# settings: the saved exports first, then one GET per profile that has none (the stored test, no firewall read)
raw={}
for f in('profiles.json','optimizer.json','extra_settings.json'):
    q=os.path.join(D,f)
    if os.path.exists(q):
        o=json.load(open(q,encoding='utf-8'))
        for p in o['profiles']:
            if p.get('settings') and p['fingerprint'] not in raw:raw[p['fingerprint']]=p['settings']
if len(sys.argv)>2:
    import urllib.request
    run1={}
    for i,f in fp_of.items():run1.setdefault(f,i)
    extra=[]
    for f in F:
        if f in raw:continue
        try:
            r=json.load(urllib.request.urlopen(sys.argv[2]+'/api/results/%d'%run1[f],timeout=60))
            if r.get('settings') and r.get('settings_fingerprint')==f:raw[f]=r['settings'];extra.append(dict(fingerprint=f,settings=r['settings']))
        except Exception as e:print('no settings for',name[f],type(e).__name__)
    json.dump({'profiles':extra},open(os.path.join(D,'extra_settings.json'),'w'))
def se(f):
    d={}
    for q_ in raw.get(f) or []:
        w='dn' if 'down' in str(q_.get('label')).lower() else 'up'
        for k in('quantum','target','interval','limit','download_bandwidth'):d[w+'_'+k]=num(q_.get(k))
        if q_.get('enabled') is False:d['off']=1
    return d
def num(v):
    x=re.search(r'[\d.]+',str(v));return float(x.group()) if x and v is not None else None
Q={f:se(f) for f in F};sh=lambda f:' '.join('%s q%g t%g i%g l%g'%(w,*[Q[f].get(w+'_'+k) or 0 for k in('quantum','target','interval','limit')]) for w in('dn','up')) if Q[f] and not Q[f].get('off') else 'OFF' if f==OFF else '?'
print('settings known for',sum(bool(Q[f]) for f in F),'of',n)
pl=places(allx);com=[(pl[0][a]+pl[1][a])/2 for a in range(n)];R=sorted(range(n),key=com.__getitem__);md=[median(pl[k]) for k in(0,1)]
rk=J('ranking.json')['rows'];v=J('verdict.json')
def find(o,k):
    if isinstance(o,dict):
        for a,b in o.items():
            if a==k:return b
        for b in o.values():
            r=find(b,k)
            if r is not None:return r
W=find(v,'fingerprint') or rk[0]['fingerprint']
print('PathBrain says number one:',name.get(rk[0]['fingerprint']),'| verdict',name.get(W,W),'| detail',str(find(v,'detail') or find(v,'why'))[:300])
print('its own top 12:',[(r['name'],r['pairs'],r.get('duels'),*[round(b['gap'],1) for b in r['behind']]) for r in rk[:12]])
born={};last={}
for i,f in fp_of.items():born[f]=min(born.get(f,9e99),t_of[i]);last[f]=max(last.get(f,0),t_of[i])
def line(f):
    v_=[(1 if p[2]==f else -1,i) for i,p in enumerate(P) if f in p[1:3]]
    return ' '.join(str(z) for z in(name[f],'| comparisons',len(v_),'duels',sum(P[i][4]==1 for _,i in v_),'| chart FCP %.1f LCP %.1f'%tuple(usual[m]+pl[k][ix[f]]*um[k] for k,m in enumerate(M)),'| plain gap to rivals FCP %.1f+-%.1f LCP %.1f+-%.1f'%tuple(z for k,m in enumerate(M) for z in(mean(s*y[m][i] for s,i in v_)*um[k],math.sqrt(mean(y[m][i]**2 for _,i in v_)/len(v_))*um[k])),'won %.0f%%'%(100*mean(s*(y[M[0]][i]+y[M[1]][i])<0 for s,i in v_)),'| first',dt(born[f]),'last',dt(last[f]),'|',sh(f)))
print('middle of the chart FCP %.1f LCP %.1f'%tuple(usual[m]+md[k]*um[k] for k,m in enumerate(M)));print('\nTOP 12 on my copy of the scale');[print(' ',line(F[a])) for a in R[:12]]
print('\nNEWEST 12 profiles by first test');[print(' ',line(f)) for f in sorted(F,key=lambda f:-born[f])[:12]]
top=[]
for f in dict.fromkeys([W,rk[0]['fingerprint'],F[R[0]],max(F,key=born.get),max(F,key=last.get)]):
    if f in ix:top.append(f)
print('\nWHO LED, over time');led=[];step=max(1,len(P)//120)
for c in list(range(len(P)//4,len(P),step))+[len(P)]:
    p=places(range(c));z=min(range(n),key=lambda a:p[0][a]+p[1][a])
    if not led or led[-1][1]!=F[z]:led.append((P[c-1][0],F[z],c))
print(' ',[(dt(t),name[f]) for t,f,_ in led[-15:]])
for f in top:
    print('\nCLOSE UP',line(f));v_=[(1 if p[2]==f else -1,i) for i,p in enumerate(P) if f in p[1:3]]
    k4=max(1,-(-len(v_)//4))
    for q in range(0,len(v_),k4):
        w=v_[q:q+k4];print('   races',q+1,'to',q+len(w),dt(P[w[0][1]][0]),'to',dt(P[w[-1][1]][0]),*['%s %.1f+-%.1f'%(m,mean(s*y[m][i] for s,i in w)*um[k],math.sqrt(mean(y[m][i]**2 for i in allx)/len(w))*um[k]) for k,m in enumerate(M)],'won %.0f%%'%(100*mean(s*(y[M[0]][i]+y[M[1]][i])<0 for s,i in w)))
    t=[c for _,g,c in led if g==f]
    if t:
        w=[(s,i) for s,i in v_ if i>=t[0]]
        if w:print('   SINCE IT FIRST LED',dt(P[t[0]-1][0]),len(w),'comparisons',*['%s %.1f+-%.1f'%(m,mean(s*y[m][i] for s,i in w)*um[k],math.sqrt(mean(y[m][i]**2 for i in allx)/len(w))*um[k]) for k,m in enumerate(M)],'won %.0f%%'%(100*mean(s*(y[M[0]][i]+y[M[1]][i])<0 for s,i in w)))
    if len(v_)<=16:[print('     ',dt(P[i][0]),name[P[i][1] if s==1 else P[i][2]],'duel' if P[i][4]==1 else 'light','FCP %.0f LCP %.0f'%tuple(s*P[i][3][m]*um[k] for k,m in enumerate(M))) for s,i in v_]
print('\nTARGETS')
for w in('dn_target','up_target'):
    g=defaultdict(list)
    for f in F:
        if Q[f].get(w) is not None and not Q[f].get('off'):g[Q[f][w]].append(f)
    print(w,{k:len(x) for k,x in sorted(g.items())},'median place FCP/LCP ms against the middle',{k:tuple(round((median(pl[z][ix[f]] for f in x)-md[z])*um[z],1) for z in(0,1)) for k,x in sorted(g.items())})
    seen=Counter();first=[]
    for i,p in enumerate(P):
        if seen[p[1]]<4 or seen[p[2]]<4:first.append(i)
        seen[p[1]]+=1;seen[p[2]]+=1
    for lab,ids in(('all races',allx),('only each profile first 4',first)):
        for a in sorted(g):
            for o in [None]+sorted(b for b in g if b>a):
                A=set(g[a]);B=set(g[o]) if o is not None else {f for f in F if f not in A and Q[f] and not Q[f].get('off')}
                r=[]
                for i in ids:
                    sg=1 if P[i][2] in A and P[i][1] in B else -1 if P[i][1] in A and P[i][2] in B else 0
                    if sg:r.append([sg*y[m][i] for m in M])
                if len(r)>=4:print('  ',lab,w,a,'against',o if o is not None else 'every other target',len(r),'comparisons',*['%s %.1f+-%.1f ms'%(m[:7],mean(q[k] for q in r)*um[k],math.sqrt(mean(q[k]**2 for q in r)/len(r))*um[k]) for k,m in enumerate(M)],'won %.0f%%'%(100*mean(sum(q)<0 for q in r)))
