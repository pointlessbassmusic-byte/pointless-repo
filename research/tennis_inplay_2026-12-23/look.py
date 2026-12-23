import json,sys,numpy as np
from datetime import datetime,timezone
d=sys.argv[1]; mk=json.load(open(d+"/pm_markets.json")); lo,hi=[datetime.fromisoformat(x+"T00:00:00+00:00").timestamp() for x in sys.argv[2:4]]
S,D=1.2881,-.2098; lg=lambda p:np.log(p/(1-p)); sg=lambda z:1/(1+np.exp(-z)); fee=lambda p,r=.0695:r*p*(1-p)
B=[];F=[]
for l in open(d+"/pm.jsonl"):
    s,h=json.loads(l); m=mk[s]
    if not lo<=m["start"]<hi: continue
    q=[(t,a,b) for t,a,b in h if a and b and 1<=a+b<=1.06 and .02<a<.98 and .02<b<.98]
    pre=[x for x in q if x[0]<=m["start"]+300]; liv=[x for x in q if x[0]>=m["start"]+1500]
    if not pre or len(liv)<10: continue
    m0=(pre[-1][1]+1-pre[-1][2])/2; lgn=s.split("-")[1]; nxt={t:(a,b) for t,a,b in h}
    for j,(t,a,b) in enumerate(liv):
        if j%5: continue
        mid=(a+1-b)/2
        if not .05<=mid<=.95: continue
        F.append((s,lgn,m["start"],lg(mid),m["y"]))
        if a+b>1.03+1e-9: continue
        f=sg(S*lg(mid)+D*(lg(mid)-lg(m0))); hit=None
        for k,(p,fr,w) in enumerate(((a,f,m["y"]),(b,1-f,1-m["y"]))):
            if .08<=p<=.92 and fr-p-fee(p)>=.03: hit=(k,p,w)
        if hit:
            n=nxt.get(t+60); p2=n[hit[0]] if n else None
            B.append((m["start"],lgn,hit[1],p2,hit[2],m["start"]//86400)); break
def out(n,X):
    for nm,ix in(("same minute",2),("next minute",3)):
        r=[(x[4]-x[ix]-fee(x[ix]),x[ix],x[0]) for x in X if x[ix] and x[ix]<.985]
        if len(r)<15: print(n,nm,"n",len(r)); continue
        v=np.array([a for a,_,_ in r]); p=np.array([b for _,b,_ in r]); t=np.array([c for *_,c in r]); h=np.median(t)
        print(f"{n:9} {nm}: n {len(v):4d} price {p.mean():.2f} {100*v.mean():+.2f}c a share (t {v.mean()/(v.std(ddof=1)/len(v)**.5):+.2f}), {100*(v/p).mean():+.1f}% a dollar, halves {100*v[t<h].mean():+.2f}/{100*v[t>=h].mean():+.2f}, with 70% rebate {100*(v+.7*fee(p)).mean():+.2f}c")
out("not UTR",[b for b in B if b[1]!="utr"]); out("UTR",[b for b in B if b[1]=="utr"]); out("all",B)
for L in sorted({b[1] for b in B}): out(L,[b for b in B if b[1]==L])
# calibration slope by league, each match weight one
for L in ("itfme","itfwo","utr","atp"):
    X=[f for f in F if f[1]==L]
    if len(X)<500: continue
    g,i,n=np.unique([f[0] for f in X],return_inverse=True,return_counts=True); w=1/n[i]; x=np.array([f[3] for f in X]); y=np.array([f[4] for f in X]); b=1.
    for _ in range(25):
        p=sg(b*x); H=(w*p*(1-p)*x*x).sum(); b+=(w*x*(y-p)).sum()/H
    p=sg(b*x); se=np.sqrt((np.bincount(i,w*x*(y-p))**2).sum())/H; print("slope",L,"%.2f (se %.2f) on %d matches"%(b,se,len(g)))
