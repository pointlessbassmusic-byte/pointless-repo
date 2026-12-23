import sys; from div import *
def touch(o,c,t,yes,p,k=2):
    for j in range(t+1,t+1+k):
        x=Q[o,c].get(j)
        if x and x[9] is not None and x[-1] and ((yes and x[9]<=p+1e-9) or (not yes and x[10]>=1-p-1e-9)): return j
def bets(ts,g,gmax=9,rev=False):
    seen=set();S=[];U=[];n=0
    for t in ts:
        for o,c,_,a,b,w,gg in rows((t,),g,gmax):
            if (o,c) in seen: continue
            seen.add((o,c)); n+=1
            y=mid(quote(o,c,t))>sum(mid(quote(o,x,t)) for x in BIG)/3
            if touch(o,c,t,y,b): U.append((o,c,w-b,b))
            if fill(o,c,t,y,b): S.append((o,c,w-b,b))
    return n,S,U
def f(v):
    a=ct([x[0] for x in v],[x[2] for x in v]); return f"{a[0]:5d} {100*a[2]:+.2f}c t={a[3]:+.2f}"
