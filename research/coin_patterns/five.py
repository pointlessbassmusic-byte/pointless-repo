import json,os
from base import *
px={}
for c in C:
    if os.path.exists(f"cb_{c}.json"):
        d=json.load(open(f"cb_{c}.json")); 
        if len(d)>40000: px[c]={int(k):v[0] for k,v in d.items()}|{}; px[c,"c"]={int(k)+60:v[1] for k,v in d.items()}
def at(c,ts):
    v=px[c].get(ts); return v if v is not None else px[c,"c"].get(ts)
cs=[c for c in C if c in px]; print("coins with minute prices:",cs)
def d5(c,s):                                             # direction of the 5-minute window starting at s
    a,b=at(c,s),at(c,s+300)
    return None if a is None or b is None else (None if a==b else b>a)
def run5(c,s):                                           # finished 5-minute windows the same way, ending at s
    d=d5(c,s-300); n=0
    while d is not None and n<12 and d5(c,s-300*(n+1))==d: n+=1
    return n,d
ag=[ (at(c,int(T[i])+900)>at(c,int(T[i])))==(R[i,C.index(c)]==1) for c in cs for i in range(50,len(T)) if at(c,int(T[i])) and at(c,int(T[i])+900) and at(c,int(T[i])+900)!=at(c,int(T[i])) and not np.isnan(R[i,C.index(c)])]
print(f"Coinbase direction = Kalshi result in {100*np.mean(ag):.1f}% of {len(ag)} windows")
G1,G2,G3={},{},{}
def one(G,n,i,j,t,y): G.setdefault(n,[]).append((i,res(i,j,t,y)))
def two(G,n,i,j,t,y): one(G,n+": with",i,j,t,y); one(G,n+": against",i,j,t,not y)
W=[]
for i in range(20,len(T)):
    o=int(T[i])
    for c in cs:
        j=C.index(c); p=[R[i-k,j] for k in range(1,6)]
        if np.isnan(p[:3]).any(): continue
        s15=p[0]==p[1]==p[2]; d15=p[0]==1; n,d=run5(c,o)
        if d is not None:
            t=0 if ok(i,j,0) else 1
            if ok(i,j,t):
                if s15:
                    one(G1,"15m streak, last 5m turned back" if d!=d15 else "15m streak, 5m run 1-2 same way" if n<3 else "15m streak, 5m run 3-4 same way" if n<5 else "15m streak, 5m run 5+ same way",i,j,t,not d15)
                else:
                    if n>=5: two(G1,"no 15m streak, 5m run of 5+",i,j,t,d)
                    elif n>=3: two(G1,"no 15m streak, 5m run of 3-4",i,j,t,d)
                    if d!=d15: two(G1,"no 15m streak, last 5m against last 15m",i,j,t,d)
        a=d5(c,o); b=d5(c,o+300)
        if a is not None and ok(i,j,5):
            two(G2,"min 5: first 5m direction",i,j,5,a)
            if s15: two(G2,"min 5: first 5m "+("continues" if a==d15 else "breaks")+" a 15m streak",i,j,5,a)
        if a is not None and b is not None and ok(i,j,10): two(G2,"min 10: both 5m same way" if a==b else "min 10: second 5m undid the first",i,j,10,b)
        for k in(0,1,2):                                  # 5-minute markets: bet on the next 5-minute window
            s=o+300*k; w=d5(c,s); n,d=run5(c,s)
            if w is None or d is None: continue
            W.append((s,c,P[i],k,s15,d15,n,d,w,(at(c,s)>at(c,o)) if k and at(c,s)!=at(c,o) else None))
table(G1,"5-MINUTE HISTORY -> THE 15-MINUTE BET (Kalshi prices)"); table(G2,"INSIDE THE WINDOW: first and second 5 minutes -> 15-minute result")
print("\nTHE OTHER WAY: 15-minute pattern -> next 5-minute window. Win rate; a bet costs about 50c, so ~52% is needed after getting filled at bad moments")
BIG=("BTC","ETH","SOL")
rules={"bet against last 5m":lambda x:not x[7],
"5m run 3+: against":lambda x:None if x[6]<3 else not x[7],
"5m run 3+, 15m streak same way: against":lambda x:None if x[6]<3 or not x[4] or x[5]!=x[7] else not x[7],
"5m run 3+, no 15m streak: against":lambda x:None if x[6]<3 or x[4] else not x[7],
"5m run 3+, 15m streak other way: against":lambda x:None if x[6]<3 or not x[4] or x[5]==x[7] else not x[7],
"5m run 5+: against":lambda x:None if x[6]<5 else not x[7],
"15m streak, first 5m: against streak":lambda x:None if not x[4] or x[3] else not x[5],
"15m streak, 2nd/3rd 5m: against streak":lambda x:None if not x[4] or not x[3] else not x[5],
"15m streak, last 5m turned: keep turning":lambda x:None if not x[4] or x[5]==x[7] else not x[5],
"last 5m of a 15m, back to its start":lambda x:None if x[3]!=2 or x[9] is None else not x[9]}
for grp,nm in((BIG,"BTC/ETH/SOL (have 5m markets)"),(cs,"all coins")):
    print(nm); 
    for n,f in rules.items():
        z=[(x[0],float(f(x)==x[8])-.5,x[2]) for x in W if x[1] in grp and f(x) is not None]; s=f"  {n:42s}"
        for q in(("nov",),("dec",),("fresh28",),("nov","dec","fresh28")):
            v=[x for x in z if x[2] in q]; r=ct([x[0] for x in v],[x[1] for x in v]); s+=f" | {r[0]:6d} {50+100*r[2]:5.1f}% t{r[3]:+5.1f}"
        print(s)
