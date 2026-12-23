import sys; sys.argv=[sys.argv[0]]+sys.argv[1:]
from cand import *
mid0=T[len(T)//2]
def rows(ts,gmin,gmax=9,lo=.1,hi=.9,coins=None,anchor=BIG):
    out=[]
    for o in T:
        for t in ts:
            l=[quote(o,x,t) for x in anchor]
            if not all(l): continue
            B=sum(map(mid,l))/len(l)
            for c in W[o]:
                if c in anchor or (coins and c not in coins): continue
                q=quote(o,c,t)
                if not q: continue
                g=mid(q)-B
                if not gmin<=abs(g)<gmax: continue
                y=g>0; a=q[1] if y else 1-q[0]; b=q[0] if y else 1-q[1]
                if not lo<=a<=hi: continue
                w=float(R[o,c]==y); out.append((o,c,t,a,b,w,abs(g)))
    return out
def show(n,r):
    if len(r)<30: print(f"{n:34s} n={len(r)}"); return
    k=[x[0] for x in r]; tk=[x[5]-x[3]-fee(x[3]) for x in r]; md=[x[5]-(x[3]+x[4])/2 for x in r]
    a,b=ct(k,tk),ct(k,md); h=[np.mean([v for kk,v in zip(k,tk) if (kk<mid0)==z]) for z in(True,False)]
    print(f"{n:34s} n={a[0]:5d} w={a[1]:4d} at ask net fee {100*a[2]:+6.2f}c t={a[3]:+5.2f} | at mid {100*b[2]:+6.2f}c t={b[3]:+5.2f} | halves {100*h[0]:+.1f}/{100*h[1]:+.1f} | avg ask {np.mean([x[3] for x in r]):.2f}")
if __name__=="__main__":
    print("windows",len(T))
    for t in range(3,15): show(f"minute {t} gap>=.15",rows((t,),.15))
    for g,h in((.05,.15),(.15,.25),(.25,.4),(.4,.6),(.6,9)): show(f"m11-13 gap {g}-{h}",rows((11,12,13),g,h))
    for lo,hi in((.02,.1),(.1,.3),(.3,.5),(.5,.7),(.7,.9),(.9,.99)): show(f"m11-13 gap>=.15 ask {lo}-{hi}",rows((11,12,13),.15,9,lo,hi))
    for c in COINS[2:9]:
        if c not in BIG: show(f"m11-13 gap>=.15 {c}",rows((11,12,13),.15,coins=(c,)))
    for a in(("BTC",),("ETH",),("SOL",),("XRP",)): show(f"m11-13 gap>=.15 vs {a[0]}",rows((11,12,13),.15,anchor=a))
