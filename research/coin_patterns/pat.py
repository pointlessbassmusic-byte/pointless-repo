"""New 15-minute coin patterns, only windows with NO run of three. pat.py nov,dec | pat.py oct,fresh28"""
import sys; sys.path.insert(0,"../coin_breakaway")
import numpy as np, pickle
from load import load, ct, fee
D=__import__("os").environ["COIN_DATA"] + "/"
names=sys.argv[1].split(","); Q,R,Z,P={},{},{},{}
for f in names:
    W=load(D+f+".jsonl"); T0=sorted(W); hist={}
    for o in T0:
        for c,m in W[o].items():
            Q[o,c]={x[0]:x[1:] for x in m["q"]}; R[o,c]=m["r"]=="yes"; P[o]=f
            try: r=float(m["x"])/float(m["k"])-1
            except Exception: continue
            h=hist.setdefault(c,[]); 
            if len(h)>=24: Z[o,c]=r/(np.std(h[-96:])+1e-12)
            h.append(r)
C=sorted({c for _,c in Q}); T=sorted(P)
def quote(o,c,t):
    x=Q.get((o,c),{}).get(max(t,1))
    if not x: return None
    b,a=(x[0],x[4]) if t==0 else (x[3],x[7])
    return (b,a) if b and a and 0<b<a<1 and a-b<=.03+1e-9 else None
mid=lambda q:(q[0]+q[1])/2
def M(o,c,t):
    q=quote(o,c,t); return mid(q) if q else None
def fills(o,c,t,y,p):
    tc=th=False
    for j in (t+1,t+2):
        x=Q[o,c].get(j)
        if x and x[9] is not None and x[-1]:
            lo=x[9] if y else 1-x[10]
            tc|=lo<=p+1e-9; th|=lo<p-1e-9
    return tc,th
def both(n,y): return [(n+" follow",y),(n+" fade",not y)]
def sig(o,c,t):
    p=[R.get((o-900*k,c)) for k in (1,2,3)]
    if None in p or len(set(p))==1: return
    m=M(o,c,t)
    if t in (0,1):
        z=[Z.get((o-900*k,c)) for k in range(1,5)]
        if z[0] is not None:
            if abs(z[0])>=1.5: yield from both("big last move",z[0]>0)
            if abs(z[0])<=.15: yield from both("tiny last move",p[0])
        if None not in z and abs(sum(z))>=3: yield from both("big last hour",sum(z)>0)
        l=M(o-900,c,12)
        if l is not None and (l>.7 and not p[0] or l<.3 and p[0]): yield from both("last window flipped late",p[0])
        a=[R.get((o-900,x)) for x in C if x!=c]
        if len(a)>=7 and None not in a:
            k=sum(a)
            if k in(0,len(a)):
                yield from both("all coins same way last window" if (k>0)==p[0] else "odd one out last window",p[0])
        if p[0]==p[1]: yield from both("run of two",p[0])
        if p[0]!=p[1] and p[1]!=p[2]: yield from both("zigzag",p[0])
        yield "always up",True; yield "always down",False
        if m is not None and abs(m-.5)>=.06: yield from both("lopsided open",m>.5)
    if m is None or t<3: return
    m2=M(o,c,t-2)
    if m2 is not None and abs(m-m2)>=.2: yield from both("20c jump in 2 min",m>m2)
    past=[M(o,c,k) for k in range(1,t-1)]; past=[x for x in past if x is not None]
    if past and .42<=m<=.58 and max(abs(x-.5) for x in past)>=.25:
        w=max(past,key=lambda x:abs(x-.5)); yield from both("lead lost, back to even",w<.5)
    v=[Q[o,c][k][-1] or 0 for k in range(1,t+1) if k in Q[o,c]]
    if len(v)>=3 and v[-1]>=3*np.mean(v[:-1])+1 and m2 is not None and abs(m-M(o,c,t-1) if M(o,c,t-1) else 0)>=.05: yield from both("volume burst",m>M(o,c,t-1))
    if t>=8:
        if .80<=m<.90: yield "favourite 80-90c",True
        if .10<m<=.20: yield "favourite 80-90c",False
        if .90<=m<.98: yield "favourite 90-98c",True
        if .02<m<=.10: yield "favourite 90-98c",False
        if .60<=m<.80: yield "favourite 60-80c",True
        if .20<m<=.40: yield "favourite 60-80c",False
    mv=[(M(o,x,t),M(o,x,t-2)) for x in("BTC","ETH","SOL") if x!=c]
    if m2 is not None and all(a is not None and b is not None for a,b in mv):
        g=np.mean([a-b for a,b in mv])
        if abs(g)>=.12 and abs(m-m2)<=.04: yield from both("big three moved, coin has not",g>0)
res={}
for o in T:
    for c in C:
        if (o,c) not in Q: continue
        for t in (0,1,3,5,8,10,12):
            q=quote(o,c,t)
            if not q: continue
            for n,y in sig(o,c,t):
                b,a=(q[0],q[1]) if y else (1-q[1],1-q[0]); w=float(R[o,c]==y); tc,th=fills(o,c,t,y,b)
                res.setdefault((n,t),[]).append((o,c,P[o],w,b,a,tc,th))
pickle.dump(res,open(f"{'_'.join(names)}.pkl","wb"))
days={f:sum(P[o]==f for o in T)/96 for f in names}; print({k:round(v,1) for k,v in days.items()})
def st(v): 
    a=ct([x[0] for x in v],[x[1] for x in v]); return (f"{100*a[2]:+6.2f}c t{a[3]:+5.1f}" if a[0]>20 else " "*13),(a[3] if a[0]>20 else 0)
print(f"{'pattern':42s} min | bids/day won price | touch: both, {names[0]}, {names[1]} | through: both | taker net: both")
out=[]
for (n,t),r in res.items():
    F=lambda k,s=None:[(x[0],x[3]-x[4]) for x in r if x[k] and (s is None or x[2]==s)]
    A,ta=st(F(6)); h=[st(F(6,s)) for s in names]; B,tb=st(F(7)); K,tk=st([(x[0],x[3]-x[5]-fee(x[5])) for x in r])
    kt=[st([(x[0],x[3]-x[5]-fee(x[5])) for x in r if x[2]==s])[1] for s in names]
    f=[x for x in r if x[6]] or r
    out.append((max(tb,tk),f"{n:42s} {t:3d} | {len(r)/sum(days.values()):6.1f} {100*np.mean([x[3] for x in f]):4.0f}% {100*np.mean([x[4] for x in f]):4.0f}c | {A} | {h[0][0]} | {h[1][0]} | {B} | {K} ({kt[0]:+.1f}/{kt[1]:+.1f})"))
out.sort(key=lambda x:-x[0]); print(len(out),"cells")
for x in out[:int(sys.argv[2])]: print(x[1])
