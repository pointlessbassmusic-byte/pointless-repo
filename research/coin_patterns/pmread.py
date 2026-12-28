import json; from base import *
out=json.load(open("pm5.json")); W={(a,b):r for a,b,r in json.load(open("pm5_res.json"))} if __import__("os").path.exists("pm5_res.json") else {}
ix={int(t):i for i,t in enumerate(T)}
def s15(x,s):
    i=ix.get(s//900*900); j=("btc","eth","sol").index(x)
    if i is None or np.isnan(R[i-3:i,j]).any(): return None
    p=R[i-3:i,j]; return (p[0]==p[1]==p[2]),p[2]==1
def show(n,v):
    k=[x[0] for x in v]
    if len(k)<20: print(f"{n:52s}{len(k)}"); return
    w=ct(k,[x[1]-.5 for x in v]); m=ct(k,[x[1]-x[2] for x in v]); t=ct(k,[x[1]-x[2]-.005-.05*x[2]*(1-x[2]) for x in v])
    print(f"{n:52s}{len(k):5d} bets | won {50+100*w[2]:.1f}% (t vs 50 {w[3]:+.1f}) at {100*np.mean([x[2] for x in v]):.1f}c | against the price {100*m[2]:+.1f}c t{m[3]:+.1f} | buying at ask with fee {100*t[2]:+.1f}c t{t[3]:+.1f}")
for e,lab in((0,"price 3 s after the open"),(1,"price 30 s after the open")):
    print(lab); G={}
    for x,s,d,w,r in out:
        q=r[e]
        if not q or q[2] or not .05<q[1]<.95 or (0,30)[e]-60>q[0]: continue
        y=not d; p=q[1] if y else 1-q[1]; z=(s,float(w==y),p); G.setdefault("all: against a 5m run of 3+",[]).append(z); G.setdefault("  "+x,[]).append(z)
        G.setdefault("  "+("older 4 days" if s<1798473600-86400*4 else "newer 4 days"),[]).append(z)
        c=s15(x,s)
        if c is not None: G.setdefault("  15m streak the same way" if c[0] and c[1]==d else "  15m streak the other way" if c[0] else "  no 15m streak",[]).append(z)
        G.setdefault(f"  {('first','middle','last')[s%900//300]} 5m of a 15m window",[]).append(z)
    for n,v in sorted(G.items()): show(n,v)
