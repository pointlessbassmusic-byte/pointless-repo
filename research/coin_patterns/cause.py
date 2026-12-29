"""The live no-streak bet (20c+ gap at minutes 2-4), split by why the gap opened."""
import sys; F=sys.argv[1]; sys.argv=["x",F,"0"]; exec(open("pat.py").read().split("res={}")[0])
G={}
for o in T:
    for c in C:
        p=[R.get((o-900*k,c)) for k in (1,2,3)]
        if (o,c) not in Q or None in p or len(set(p))==1: continue
        for t in (2,3,4):
            q=quote(o,c,t); l=[M(o,x,t) for x in("BTC","ETH","SOL") if x!=c]
            if not q or None in l: continue
            g=mid(q)-np.mean(l)
            if abs(g)<.2-1e-9: continue
            y=g>0; a=q[1] if y else 1-q[0]; b=q[0] if y else 1-q[1]
            if not .1<=a<=.9: continue
            tc,th=fills(o,c,t,y,b); own=(mid(q)-.5)*(1 if y else -1); big=(np.mean(l)-.5)*(-1 if y else 1)
            x=(o,float(R[o,c]==y)-b,tc,th,P[o])
            G.setdefault("all",[]).append(x)
            G.setdefault("mostly the coin moved" if own>=.15 and big<.05 else "mostly the big three moved" if big>=.15 and own<.05 else "both moved apart",[]).append(x)
            G.setdefault("price <50c" if b<.5 else "price 50-70c" if b<.7 else "price 70c+",[]).append(x)
            G.setdefault("gap 20-30c" if abs(g)<.3 else "gap 30-40c" if abs(g)<.4 else "gap 40c+",[]).append(x)
            G.setdefault("live coins" if c not in("XRP","DOGE") else "XRP, DOGE",[]).append(x)
            break
d=len(T)/96
for n,v in sorted(G.items()):
    s=f"{n:28s} {len(v)/d:5.1f}/day"
    for f in [None]+names:
        for i in (2,3):
            z=[x for x in v if x[i] and (f is None or x[4]==f)]; r=ct([x[0] for x in z],[x[1] for x in z]); s+=f" | {r[0]:5d} {100*r[2]:+6.2f}c t{r[3]:+5.2f}" if r[0]>5 else " |   -"
    print(s)
