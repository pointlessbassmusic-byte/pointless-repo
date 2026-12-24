"""Does a coin's recent win rate predict its next bet? Reads settled.json (pull.py)."""
import json,math,collections as C,datetime as dt
S=json.load(open("settled.json"))
res={t:r for v in S.values() for t,_,r in v}
print("PART 2: 45 days, bet against a run of 3+"); T={}
for s,v in S.items():
    v=sorted((dt.datetime.fromisoformat(c.replace("Z","+00:00")).timestamp(),r) for _,c,r in v); run=0;last=None;lt=0;t=[]
    for ts,r in v:
        if ts-lt!=900: run=0;last=None
        if run>=3: t.append((ts,int(r!=last)))
        run=run+1 if r==last else 1; last=r; lt=ts
    T[s]=t
def rate(x):
    # clustered by window
    n=len(x); m=sum(a for _,a in x)/n; c=C.defaultdict(float)
    for ts,a in x:c[ts]+=a-m
    return n,m,math.sqrt(sum(q*q for q in c.values()))/n
for s,t in T.items(): 
    h=len(t)//2; print(s,len(t),"all %.1f%%  first half %.1f%%  second half %.1f%%"%tuple(100*sum(a for _,a in q)/len(q) for q in(t,t[:h],t[h:])))
print("overall %d %.4f se %.4f"%rate([x for t in T.values() for x in t]))
print("does a coin's own recent win rate predict its next bet?")
for N in(20,50,100):
    b=C.defaultdict(list)
    for s,t in T.items():
        for i in range(N,len(t)):
            q=sum(a for _,a in t[i-N:i])/N; b["75%+" if q>=.75 else "over 54%" if q>.54 else "54% or less"].append(t[i])
    for k in("54% or less","over 54%","75%+"):
        if b[k]: r=rate(b[k]); print(f" last {N:3} bets {k:12} next: n {r[0]:5} win {100*r[1]:.1f}% +- {196*r[2]:.1f}")
