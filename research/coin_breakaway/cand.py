import sys; from load import *
W=load(sys.argv[1]); T=sorted(W); print("windows",len(T))
# q row: min, yb(o,l,h,c), ya(o,l,h,c), pr(o,l,h,c), vol
Q={};R={}
for o in T:
    for c,m in W[o].items(): Q[o,c]={x[0]:x[1:] for x in m["q"]}; R[o,c]=m["r"]=="yes"
def quote(o,c,t):
    """bid/ask known at the END of minute t (t=0: the first quote of minute 1)."""
    q=Q.get((o,c),{}); x=q.get(1 if t==0 else t)
    if not x: return None
    b,a=(x[0],x[4]) if t==0 else (x[3],x[7])
    return (b,a) if b and a and 0<b<a<1 and a-b<=.03+1e-9 else None
mid=lambda q:(q[0]+q[1])/2
def fill(o,c,t,yes,p,k=2):
    """Bid p for our side resting over minutes t+1..t+k; filled only by a print strictly through it."""
    for j in range(t+1,t+1+k):
        x=Q[o,c].get(j)
        if x and x[8+1] is not None and x[-1]:
            if yes and x[9]<p-1e-9: return j
            if not yes and x[10]>1-p+1e-9: return j
    return None
BIG=("BTC","ETH","SOL")
def sig(o,c,t):
    q=quote(o,c,t)
    if not q: return
    m=mid(q); d=R.get((o-900,c))
    if d is not None: yield "reversal",(not d); yield "momentum",d
    if t:
        if abs(m-.5)>.05: yield "favourite",m>.5; yield "underdog",m<.5
        p=quote(o,c,t-1)
        if p and abs(m-mid(p))>=.05: yield "follow_1m",m>mid(p); yield "fade_1m",m<mid(p)
        if c!="BTC":
            b0,b1=quote(o,"BTC",t-1),quote(o,"BTC",t)
            if p and b0 and b1:
                lead=(mid(b1)-mid(b0))-(m-mid(p))
                if abs(lead)>=.05: yield "btc_lead",lead>0; yield "btc_lag",lead<0
        if c not in BIG:
            l=[quote(o,x,t) for x in BIG]
            if all(l):
                g=sum(map(mid,l))/3-m
                if abs(g)>=.15: yield "to_big3",g>0; yield "from_big3",g<0
res={}
for o in T:
    for c in W[o]:
        for t in(0,1,2,4,6,8,10,12):
            for n,y in sig(o,c,t):
                b,a=quote(o,c,t); p=b if y else 1-a
                if not .1<=p<=.9: continue
                w=float(R[o,c]==y); r=res.setdefault((n,t),dict(k=[],fv=[],mk=[],ks=[],fs=[],n=0,tk=[],kt=[]))
                r["n"]+=1; r["kt"].append(o); ap=a if y else 1-b; r["tk"].append(w-ap-fee(ap))
                j=fill(o,c,t,y,p)
                if j:
                    r["k"].append(o); r["fv"].append(w-p)
                    z=quote(o,c,min(j+1,15))
                    if z: r["ks"].append(o); r["mk"].append((mid(z) if y else 1-mid(z))-p)
if __name__=="__main__":
    print(f"{'rule':12s} at  asked  filled |  maker: held to end    |  1-2 min after fill   | taker, held")
    for (n,t),r in sorted(res.items()):
        a=ct(r["k"],r["fv"]);b=ct(r["ks"],r["mk"]);d=ct(r["kt"],r["tk"])
        print(f"{n:12s} {t:2d} {r['n']:6d} {a[0]:6d}  | {100*a[2]:+6.2f}c t={a[3]:+5.2f} | {100*b[2]:+6.2f}c t={b[3]:+6.2f} | {100*d[2]:+6.2f}c t={d[3]:+5.2f}")
