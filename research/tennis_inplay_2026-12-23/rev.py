"""Reverse: Polymarket US as the guide, buy on KALSHI at its ask. Strict timing: the guide's price is one minute OLD
(its minute stamps may be opening times), Kalshi is bought `lag` minutes after the decision, taker fee 0.07 p(1-p), held."""
import numpy as np
src=open("an.py").read().split("R=[]")[0]; exec(src)
from datetime import datetime,timezone
fee=lambda p:.07*p*(1-p); Rw=[]; mv=[]
for (s,p,m,o),g in zip(M,agree):
    if not g: continue
    k={t:(b,a,v) for t,b,a,v in KQ[m["t"]] if b is not None and a is not None and 0<b<a<1}
    q={t//60*60:(l+1-x)/2 for t,l,x in PQ[s] if l and x and 1<=l+x<=1.06 and .03<l<.97 and .03<x<.97}
    y=1. if m["r"]=="yes" else 0.; seen=set()
    for t in sorted(k):
        if t<p["start"]: continue
        a=q.get(t-60) 
        if a is None or q.get(t-120) is None: continue
        f=a if o else 1-a; b0,a0,_=k[t]
        if a0-b0>.05: continue
        for side,px,fr,w in (("y",a0,f,y),("n",1-b0,1-f,1-y)):
            e=fr-px-fee(px)
            if e<=0 or not .05<=px<=.95: continue
            row=[]
            for lag in(0,1,2):
                z=k.get(t+60*lag); row.append((z[1] if side=="y" else 1-z[0]) if z else np.nan)
            vol=sum((k.get(t+60*j) or (0,0,0))[2] for j in(1,2))
            Rw.append((hash(s)%10**9,t,e,*row,w,vol,("itf" in s)))
R=np.array(Rw,float); T=np.median(R[:,1]); print("signals",len(R),"matches",len(set(R[:,0])))
for th in(0,.01,.02,.03,.05,.08):
    for lag in(0,1,2):
        X=R[(R[:,2]>th)&~np.isnan(R[:,3+lag])]; X=X[np.lexsort((X[:,1],X[:,0]))]; _,i=np.unique(X[:,0],return_index=True); X=X[i]
        if len(X)<30: continue
        pr=X[:,3+lag]; pr=np.minimum(pr,.99); v=X[:,6]-pr-fee(pr); 
        still=pr<=X[:,3]+1e-9
        print(f"gap>{100*th:.0f}c, bought {lag} min later: n {len(v)} price {pr.mean():.2f} {100*v.mean():+.2f}c (t {v.mean()/(v.std(ddof=1)/len(v)**.5):+.2f}) halves {100*v[X[:,1]<T].mean():+.1f}/{100*v[X[:,1]>=T].mean():+.1f} | only if not dearer: n {still.sum()} {100*v[still].mean():+.2f}c (t {v[still].mean()/(v[still].std(ddof=1)/still.sum()**.5):+.2f}) | traded there in next 2 min: {100*(X[:,7]>0).mean():.0f}%")
