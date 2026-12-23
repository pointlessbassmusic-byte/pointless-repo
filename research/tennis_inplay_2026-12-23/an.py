"""Fixed before any result was seen. Kalshi's mid as a reference for Polymarket US, in play, same match, same minute."""
import json,re,unicodedata,numpy as np
from collections import defaultdict
nm=lambda s:[w for w in re.sub(r"[^a-z ]"," ",unicodedata.normalize("NFKD",s or "").encode("ascii","ignore").decode().lower()).split() if len(w)>1]
pm=json.load(open("pm_markets.json")); ks=json.load(open("ks_markets.json"))
KQ={a:b for a,b in map(json.loads,open("ks.jsonl"))}; PQ={a:b for a,b in map(json.loads,open("pm.jsonl"))}
idx=defaultdict(list)
for e,v in ks.items():
    v=sorted(v,key=lambda m:m["t"]); m=v[0]
    if m["t"] in KQ and len(v)==2: idx[(m["c"]//86400)].append((m,set(nm(v[0]["yes"])),set(nm(v[1]["yes"]))))
M=[];amb=0
for s,p in pm.items():
    h,a=set(nm(p["home"])),set(nm(p["away"])); hit=[]
    if not h or not a or not PQ.get(s): continue
    for d in (0,1):
        for m,x,y in idx[p["start"]//86400+d]:
            if not 0<m["c"]-p["start"]<8*3600: continue
            ok=lambda q,r:len(q&r)>=min(len(q),len(r),2)
            if ok(h,x) and ok(a,y): hit.append((m,1))
            elif ok(h,y) and ok(a,x): hit.append((m,0))
    if len(hit)==1: M.append((s,p,)+hit[0])
    elif hit: amb+=1
agree=[(m["r"]=="yes")==((p["y"]==1)==(o==1)) for s,p,m,o in M]
print("polymarket us matches",len(pm),"kalshi",len(ks),"matched",len(M),"ambiguous",amb,"same winner on both: %.1f%%"%(100*np.mean(agree)))
R=[]
for (s,p,m,o),g in zip(M,agree):
    if not g: continue
    k={t:((b+a)/2,a-b) for t,b,a,v in KQ[m["t"]] if b is not None and a is not None and 0<b<a<1}
    q={}
    for t,l,sh in PQ[s]: 
        if l and sh: q[t//60*60]=(l,sh)
    for t in sorted(q):
        if t<p["start"] or t not in k or t+60 not in q or k[t][1]>.05: continue
        l,sh=q[t]; km=k[t][0] if o else 1-k[t][0]
        if not(.03<l<.97 and .03<sh<.97) or l+sh-1>.10 or l+sh<1: continue
        f=lambda j:q.get(t+60*j,(np.nan,np.nan)); kk=lambda j:(k[t+60*j][0] if o else 1-k[t+60*j][0]) if t+60*j in k else np.nan
        mid=lambda x:(x[0]+1-x[1])/2
        R.append((hash(s)%10**9,t,km,l,sh,*f(1),mid(f(5)),kk(1),kk(5),p["y"],("utr" in s),k[t][1]))
R=np.array(R,float); print("minutes",len(R),"matches",len(set(R[:,0])))
g,t,km,l,sh,l1,s1,mid5,k1,k5,y=R[:,:11].T; mid=(l+1-sh)/2; T=np.median(t)
def cl(x,c):
    u,i=np.unique(c,return_inverse=True); m=x.mean(); e=np.bincount(i,x-m); return m,np.sqrt((e**2).sum())/len(x)
gap=km-mid; ok=~np.isnan(mid5)&~np.isnan(k5)
def reg(a,b,c): 
    bt=(a*b).sum()/(a*a).sum(); u,i=np.unique(c,return_inverse=True); e=np.bincount(i,a*(b-bt*a)); return bt,np.sqrt((e**2).sum())/(a*a).sum()
print("mean |gap| %.2fc"%(100*np.abs(gap).mean()),"| polymarket us moves toward kalshi in 5 min: %.2f (se %.2f)"%reg(gap[ok],(mid5-mid)[ok],g[ok]),"| kalshi toward polymarket: %.2f (se %.2f)"%reg(-gap[ok],(k5-km)[ok],g[ok]))
print("Brier kalshi %.4f polymarket us %.4f"%(((km-y)**2).mean(),((mid-y)**2).mean()))
fee=lambda p,r=1.:.0695*p*(1-p)*r
for th in (0,.01,.02,.03,.05,.08):
    for nm_,L0,S0 in (("same minute",l,sh),("a minute later",l1,s1)):
        eL,eS=km-l-fee(l),(1-km)-sh-fee(sh); side=np.where(eL>=eS,1,0); e=np.maximum(eL,eS); i=np.flatnonzero((e>th)&~np.isnan(L0)&~np.isnan(S0)); i=i[np.lexsort((t[i],g[i]))]
        if len(i)<20: print(th,nm_,len(i)); continue
        _,ff=np.unique(g[i],return_index=True); j=i[ff]; pr=np.where(side[j]==1,L0[j],S0[j]); w=np.where(side[j]==1,y[j],1-y[j])
        a=w-pr-fee(pr); b=w-pr-fee(pr,.3); m1=a[t[j]<T].mean() if (t[j]<T).any() else np.nan; m2=a[t[j]>=T].mean()
        print(f"gap after fee > {100*th:.0f}c, buy {nm_:14}: {len(j):4d} bets, avg price {pr.mean():.2f}, {100*a.mean():+.2f}c a share (t {a.mean()/(a.std()/len(a)**.5):+.2f}) | halves {100*m1:+.1f} / {100*m2:+.1f} | with 70% rebate {100*b.mean():+.2f}c")
