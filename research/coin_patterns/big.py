from base import *
sd=np.full(RET.shape,N)
for i in range(24,len(T)): sd[i]=np.nanstd(RET[max(0,i-96):i],axis=0)
Z=RET/sd; G={}
for i in range(30,len(T)):
    z=Z[i-1]; u,d=(z>=1.5).sum(),(z<=-1.5).sum(); k=max(u,d)
    if not k or u==d: continue
    for b in range(9):
        if not ok(i,b,1): continue
        x=(i,res(i,b,1,not u>d)); run=(R[i-3:i,b]==R[i-1,b]).all()
        n="1" if k==1 else "2-4" if k<5 else "5-7" if k<8 else "8-9"
        G.setdefault(f"{n} coins made a big move: bet against",[]).append(x)
        if k>=5: G.setdefault("5+ coins, "+("coin on a streak" if run else "coin NOT on a streak (new bets)"),[]).append(x)
        if k>=5: G.setdefault("5+ coins, "+("after a jump up" if u>d else "after a drop"),[]).append(x)
table(dict(sorted(G.items())),"AFTER A SHARED BIG MOVE IN THE LAST WINDOW")
d=len(T)/96
for n in sorted(G): print(f"{n:50s} {len({x[0] for x in G[n]})/d:5.1f} windows a day, {len(G[n])/d:5.1f} bets a day")
