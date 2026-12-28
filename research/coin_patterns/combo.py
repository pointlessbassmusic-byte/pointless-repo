import json,os; from base import *
px={}
for c in C:
    if os.path.exists(f"cb_{c}.json"):
        d=json.load(open(f"cb_{c}.json")); p={int(k)+60:v[1] for k,v in d.items()}; p.update({int(k):v[0] for k,v in d.items()}); px[c]=p
print("coins",list(px)); G={}
for i in range(20,len(T)):
    o=int(T[i])
    for c in px:
        j=C.index(c); q=R[i-3:i,j]
        if np.isnan(q).any() or not q[0]==q[1]==q[2]: continue
        d=q[2]==1; t=0 if ok(i,j,0) else 1
        if not ok(i,j,t): continue
        v=[px[c].get(o-300*k) for k in range(0,13)]
        if None in v[:4]: continue
        n=0
        while n<12 and v[n] is not None and v[n+1] is not None and v[n]!=v[n+1] and (v[n]>v[n+1])==d: n+=1
        clean=n>=3; x=(i,res(i,j,t,not d)); add=lambda k:G.setdefault(k,[]).append(x)
        add("1 all streak bets"); add("2 steady: last three 5m all with the streak" if clean else "3 choppy: at least one 5m went back")
        add(("4 steady, " if clean else "5 choppy, ")+("BTC/ETH/SOL" if j<3 else "smaller coins"))
        if clean: add("6 steady, 5m run 3-4" if n<5 else "7 steady, 5m run 5+")
        if c not in("XRP","DOGE"): add("8 live coins, steady" if clean else "9 live coins, choppy")
table(dict(sorted(G.items())),"LIVE STREAK BET split by the 5-minute path (Kalshi prices)"); d=len(T)/96
print({k:round(len(v)/d,1) for k,v in sorted(G.items())})
