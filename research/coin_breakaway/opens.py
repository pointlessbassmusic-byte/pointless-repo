# the bot's own rule from minute quotes: bid against the last window's direction at the open; run length 1, 2, 3+
import sys; from cand import *
def run(o,c):
    d=R.get((o-900,c)); n=0; t=o-900
    while d is not None and R.get((t,c))==d and n<6: n+=1; t-=900
    return n,d
G={}
for o in T:
    for c in W[o]:
        n,d=run(o,c); x=Q[o,c].get(1)
        if not n or not x or x[3] is None or x[7] is None: continue
        w=float(R[o,c]!=d); m=mid((x[3],x[7])); s=(1-m if d else m)
        grp="big3" if c in BIG else "alts"
        for t in(1,2):
            q=quote(o,c,t)
            if not q: continue
            y=not d; p=q[0] if y else 1-q[1]
            j=fill(o,c,t,y,p)
            if j and .1<=p<=.9: G.setdefault((grp,min(n,4),t),[]).append((o,w-p,0))
print(sys.argv[1])
for k,v in sorted(G.items()):
    a=ct([x[0] for x in v],[x[1] for x in v]); print(k,a[0],f"{100*a[2]:+.2f}c t={a[3]:+.2f}")
