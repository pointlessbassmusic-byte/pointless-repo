from base import *
from collections import defaultdict
sd=np.full(RET.shape,N)
for i in range(24,len(T)): sd[i]=np.nanstd(RET[max(0,i-96):i],axis=0)
Z=RET/sd; X=defaultdict(list)
for i in range(30,len(T)):
    for b in range(9):
        t=1
        good=ok(i,b,t); 
        for a in range(9):
            if a==b: continue
            if good and not np.isnan(R[i-1,a]+R[i-1,b]):
                y=R[i-1,a]==1; X["last window: B does what A did",a,b].append((i,b,t,y))
                if R[i-1,a]!=R[i-1,b]: X["last window A and B split: B goes A's way",a,b].append((i,b,t,y))
                if abs(Z[i-1,a])>=1.5: X["A made a big move last window: B follows",a,b].append((i,b,t,y))
        for t in(2,4,6,8,10,12):
            if not ok(i,b,t): continue
            db=M[i,b,t]-M[i,b,t-1]
            if abs(db)>.03: continue
            for a in range(9):
                da=M[i,a,t]-M[i,a,t-1]
                if a!=b and abs(da)>=.12: X["A jumped 12c in a minute, B still: B follows",a,b].append((i,b,t,da>0))
rules=sorted({k[0] for k in X})
def edge(v,per): 
    z=[(x[0],((R[x[0],x[1]]-M[x[0],x[1],x[2]])*(1 if x[3] else -1))) for x in v if P[x[0]] in per]
    return ct([q[0] for q in z],[q[1] for q in z])
for r in rules:
    prs=[(a,b) for q,a,b in X if q==r]; E={p:[edge(X[r,*p],(k,)) for k in("nov","dec","fresh28")] for p in prs}
    n,d=np.array([E[p][0][2] for p in prs]),np.array([E[p][1][2] for p in prs])
    big=[p for p in prs if abs(E[p][0][3])>=1.65]
    print(f"\n{r}\n  72 pairs. Do November's best pairs repeat in December? correlation {np.corrcoef(n,d)[0,1]:+.2f}; pairs past t 1.65 in Nov: {len(big)} (luck alone gives ~7), of which same sign and past 1.65 in Dec: {sum(E[p][1][3]*np.sign(E[p][0][3])>=1.65 for p in big)}")
    G={}
    for w,p in [("follow",None),("fade",None)]:
        G["all pairs, "+w]=[(x[0],res(x[0],x[1],x[2],x[3]==(w=="follow"))) for q in prs for x in X[r,*q]]
    pick=[(x[0],res(x[0],x[1],x[2],x[3]==(E[p][0][2]>0))) for p in big for x in X[r,*p]]
    if big: G["pairs picked on November only"]=pick
    both=[p for p in big if E[p][1][3]*np.sign(E[p][0][3])>=1.65]
    for a,b in both: G[f"  {C[a]} -> {C[b]} {'follow' if E[a,b][0][2]>0 else 'fade'}"]=[(x[0],res(x[0],x[1],x[2],x[3]==(E[a,b][0][2]>0))) for x in X[r,a,b]]
    table(G,"")
