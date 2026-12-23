"""Polymarket main (5-minute points) as a guide for Polymarket US. A point stamped t is used only from t+300 (its bucket may close then)."""
import json,re,unicodedata,numpy as np
from collections import defaultdict
nm=lambda s:set(w for w in re.sub(r"[^a-z ]"," ",unicodedata.normalize("NFKD",s or "").encode("ascii","ignore").decode().lower()).split() if len(w)>1)
pm=json.load(open("pm_markets.json")); mm=json.load(open("main_markets.json")); MQ=dict(map(json.loads,open("main.jsonl"))); PQ=dict(map(json.loads,open("pm.jsonl")))
idx=defaultdict(list)
for t,m in mm.items():
    if MQ.get(t): idx[m["start"]//86400].append((t,m,nm(m["a"]),nm(m["b"])))
ok=lambda q,r:len(q&r)>=min(len(q),len(r),2)
R=[];n=0;ag=[];res=defaultdict(int)
fee=lambda p:.0695*p*(1-p)
for s,p in pm.items():
    h,a=nm(p["home"]),nm(p["away"]); hit=[]
    if not h or not a or not PQ.get(s): continue
    for d in(-1,0,1):
        for t,m,x,y in idx[p["start"]//86400+d]:
            if abs(m["start"]-p["start"])>6*3600: continue
            if ok(h,x) and ok(a,y): hit.append((t,m,1))
            elif ok(h,y) and ok(a,x): hit.append((t,m,0))
    if len(hit)!=1: continue
    t0,m,o=hit[0]; n+=1; same=(m["y"]==1)==((p["y"]==1)==(o==1)); ag.append(same)
    if not same: continue
    q={t//60*60:(l,x) for t,l,x in PQ[s] if l and x and 1<=l+x<=1.03+1e-9 and .03<l<.97 and .03<x<.97}
    for t,pr,rs in MQ[t0]:
        res[rs]+=1; u=t//60*60+300
        if u<p["start"] or u not in q or u+60 not in q: continue
        f=pr if o else 1-pr; l,x=q[u]; mid=(l+1-x)/2; z=q.get(u+300); m5=(z[0]+1-z[1])/2 if z else np.nan
        eL,eS=f-l-fee(l),1-f-x-fee(x); L=eL>=eS; px=q[u+60][0] if L else q[u+60][1]; w=p["y"] if L else 1-p["y"]
        R.append((hash(s)%10**9,u,f-mid,m5-mid,max(eL,eS),px,w-px-fee(px),(f-p["y"])**2,(mid-p["y"])**2))
R=np.array(R,float); print("matched",n,"same winner %.1f%%"%(100*np.mean(ag)),"point spacing",dict(res),"points",len(R))
k=~np.isnan(R[:,3]); a,b=R[k,2],R[k,3]; bt=(a*b).sum()/(a*a).sum(); u,i=np.unique(R[k,0],return_inverse=True); e=np.bincount(i,a*(b-bt*a)); print("mean gap %.1fc; US moves toward main in the next 5 min: %.2f (se %.2f); Brier main %.4f US %.4f"%(100*np.abs(a).mean(),bt,np.sqrt((e**2).sum())/(a*a).sum(),R[:,7].mean(),R[:,8].mean()))
T=np.median(R[:,1])
for th in(0,.01,.02,.03,.05,.08):
    X=R[R[:,4]>th]; X=X[np.lexsort((X[:,1],X[:,0]))]; _,i=np.unique(X[:,0],return_index=True); X=X[i]; v=X[:,6]
    if len(v)>25: print(f"US cheaper by >{100*th:.0f}c after fee, bought a minute later: {len(v)} bets, price {X[:,5].mean():.2f}, {100*v.mean():+.2f}c (t {v.mean()/(v.std(ddof=1)/len(v)**.5):+.2f}), halves {100*v[X[:,1]<T].mean():+.1f}/{100*v[X[:,1]>=T].mean():+.1f}")
