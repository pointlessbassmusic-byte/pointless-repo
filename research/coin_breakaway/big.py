import sys; from rest_lib import *
def bets3(ts,g,coins,every):
    seen=set();S=[];U=[]
    for t in ts:
        for o in T:
            for c in coins:
                if c not in W[o] or (o,c) in seen: continue
                A=[x for x in every if x!=c]; l=[quote(o,x,t) for x in A]; q=quote(o,c,t)
                if not q or not all(l): continue
                d=mid(q)-sum(map(mid,l))/len(l)
                if abs(d)<g: continue
                y=d>0; b=q[0] if y else 1-q[1]; a=q[1] if y else 1-q[0]
                if not .1<=a<=.9: continue
                seen.add((o,c)); w=float(R[o,c]==y)
                if touch(o,c,t,y,b): U.append((o,c,w-b,b))
                if fill(o,c,t,y,b): S.append((o,c,w-b,b))
    return S,U
for g in(.1,.15,.2):
    S,U=bets3((2,3,4),g,BIG,BIG); print(f"big3, each against the other two, gap>={g} | strict {f(S)} | touch {f(U)}")
    for c in BIG:
        s=[x for x in S if x[1]==c];u=[x for x in U if x[1]==c]
        if len(s)>20: print("   ",c,"strict",f(s),"touch",f(u))
# the rule the bot uses now (no run of three): against the last window at the first minute, best case
for name,cs in(("big3",BIG),("alts",[c for c in COINS if c not in BIG])):
    U=[]
    for o in T:
        for c in cs:
            d=R.get((o-900,c)); q=quote(o,c,1) if c in W[o] else None
            if d is None or not q or (R.get((o-1800,c))==d and R.get((o-2700,c))==d): continue
            y=not d; b=q[0] if y else 1-q[1]
            if .1<=b<=.9 and touch(o,c,1,y,b): U.append((o,c,float(R[o,c]==y)-b,b))
    print("reversal, no run of three,",name,"touch",f(U))
