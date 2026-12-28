import json,os; from base import *
if not os.path.exists("res5.json"): print("results still downloading"); raise SystemExit
W={(a,b):r for a,b,r in json.load(open("res5.json"))}; ix={int(t):i for i,t in enumerate(T)}; print(len(W),"real 5-minute results"); G={}
for (x,s),w in W.items():
    l=[W.get((x,s-300*k)) for k in(1,2,3,4,5)]
    if None in l: continue
    i=ix.get(s//900*900); j=("btc","eth","sol").index(x); add=lambda k,y:G.setdefault(k,[]).append((s,float(w==y)-.5,P[i] if i is not None else ""))
    add("against the last 5m",not l[0])
    if i is None or i<4 or np.isnan(R[i-3:i,j]).any(): continue
    p=R[i-3:i,j]; st=p[0]==p[1]==p[2]; d=p[2]==1; r3=l[0]==l[1]==l[2]
    if r3: add("against a 5m run of 3+",not l[0]); add("  with a 15m streak the same way" if st and d==l[0] else "  with a 15m streak the other way" if st else "  with no 15m streak",not l[0])
    if r3 and st and d==l[0]: add(f"     ... {('first','middle','last')[s%900//300]} 5m of the window",not l[0])
    if len(set(l))==1: add("against a 5m run of 5+",not l[0])
    if st and s%900==0: add("15m streak, first 5m after it: against",not d)
for n,v in G.items():
    s=f"{n:42s}"
    for q in(("nov",),("dec",),("fresh28",),("nov","dec","fresh28")):
        z=[a for a in v if a[2] in q]; r=ct([a[0] for a in z],[a[1] for a in z]); s+=f" | {r[0]:6d} {50+100*r[2]:5.1f}% t{r[3]:+5.1f}"
    print(s)
