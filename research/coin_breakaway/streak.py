# Smaller coins after a run of three: bid against the run at the end of minute 1, rests two minutes, held.
import sys; from rest_lib import *
def run(o,c):
    d=R.get((o-900,c)); n=0
    while d is not None and R.get((o-900*(n+1),c))==d and n<12: n+=1
    return n,d
ALT=[c for c in COINS if c not in BIG]; X=[]
for o in T:
    for c in COINS:
        if c not in W[o]: continue
        n,d=run(o,c); q=quote(o,c,1)
        if n<3 or not q: continue
        y=not d; b=q[0] if y else 1-q[1]
        if not .1<=b<=.9: continue
        same=sum(R.get((o-900,x))==d for x in BIG if x!=c); big=[quote(o,x,1) for x in BIG if x!=c]
        gap=None if not all(big) else (mid(q)-sum(map(mid,big))/len(big))*(1 if y else -1)
        X.append(dict(o=o,c=c,n=n,b=b,y=y,w=float(R[o,c]==y),same=same,gap=gap,h=o//3600%24,T=bool(touch(o,c,1,y,b)),S=bool(fill(o,c,1,y,b)),wide=q[1]-q[0]))
def show(name,v):
    a=[(x["o"],0,x["w"]-x["b"]) for x in v if x["S"]]; b=[(x["o"],0,x["w"]-x["b"]) for x in v if x["T"]]
    if len(a)>30: print(f"{name:34s} strict {f(a)} | touch {f(b)}")
A=[x for x in X if x["c"] in ALT]
show("BIG run>=3",[x for x in X if x["c"] in BIG]); show("ALT run>=3",A)
for c in ALT: show("  "+c,[x for x in A if x["c"]==c])
for n in(3,4,5): show(f"ALT run=={n}",[x for x in A if x["n"]==n])
show("ALT run>=6",[x for x in A if x["n"]>=6])
for lo,hi in((.1,.4),(.4,.5),(.5,.6),(.6,.9)): show(f"ALT price {lo}-{hi}",[x for x in A if lo<=x["b"]<hi])
for s in range(4): show(f"ALT big3 same last window={s}",[x for x in A if x["same"]==s])
G=[x for x in A if x["gap"] is not None]
for lo,hi in((-9,-.1),(-.1,-.03),(-.03,.03),(.03,.1),(.1,9)): show(f"ALT our side vs big3 {lo}..{hi}",[x for x in G if lo<=x["gap"]<hi])
for h in range(0,24,6): show(f"ALT hours {h}-{h+5}Z",[x for x in A if h<=x["h"]<h+6])
