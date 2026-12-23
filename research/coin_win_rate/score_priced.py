import json,math,collections as C
P=json.load(open("px.json")); T=C.defaultdict(list)
for ts,s,last,res,b,a in sorted(P):
    side="no" if last=="yes" else "yes"; bid=b if side=="yes" else 1-a
    if 0.03<bid<0.97: T[s].append((ts,int(res==side),bid))
def st(x):
    n=len(x); e=[(t,w-p) for t,w,p in x]; m=sum(v for _,v in e)/n; c=C.defaultdict(float)
    for t,v in e:c[t]+=v-m
    return n,100*sum(w for _,w,_ in x)/n,100*sum(p for *_,p in x)/n,100*m,196*math.sqrt(sum(q*q for q in c.values()))/n
f=lambda k,x:print("%-24s n %5d win %.1f%% paid %.1fc gain per contract %+.2fc +- %.2f"%((k,)+st(x)))
print("best case: every resting bid fills, no fee")
for s,t in T.items(): f(s,t)
f("all",[x for t in T.values() for x in t])
for N in(20,50):
    b=C.defaultdict(list)
    for t in T.values():
        for i in range(N,len(t)):
            q=sum(w for _,w,_ in t[i-N:i])/N; b["75%+" if q>=.75 else "over 54%" if q>.54 else "54% or less"].append(t[i])
    for k in("54% or less","over 54%","75%+"):
        if b[k]: f(f"last {N}: {k}",b[k])
