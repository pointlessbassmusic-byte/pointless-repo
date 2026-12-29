from base import *
def run(i,j):
    d=R[i-1,j]; n=0
    if np.isnan(d): return 0,None
    while i-1-n>=0 and R[i-1-n,j]==d: n+=1
    return n,bool(d)
G={k:[] for k in["1 coin on a streak","2-3 coins, same way","4-6 coins, same way","7-9 coins, same way","-- BTC/ETH/SOL: BTC also on it","-- BTC/ETH/SOL: BTC not on it","-- smaller coin: BTC also on it","-- smaller coin: BTC not on it","streaks both ways at once"]}
H2={k:[] for k in["no streak, 1-3 others on one: with it","no streak, 1-3 others on one: against","no streak, 4+ others on one: with it","no streak, 4+ others on one: against"]}
for i in range(12,len(T)):
    r=[run(i,j) for j in range(9)]; up=sum(n>=3 and d is True for n,d in r); dn=sum(n>=3 and d is False for n,d in r)
    for j in range(9):
        t=0 if ok(i,j,0) else 1
        if not ok(i,j,t): continue
        n,d=r[j]
        if n>=3:
            k=up if d else dn; x=(i,res(i,j,t,not d))
            G["1 coin on a streak" if k==1 else "2-3 coins, same way" if k<4 else "4-6 coins, same way" if k<7 else "7-9 coins, same way"].append(x)
            if (dn if d else up): G["streaks both ways at once"].append(x)
            if j: G[f"-- {'BTC/ETH/SOL' if j<3 else 'smaller coin'}: BTC {'also' if r[0][0]>=3 and r[0][1]==d else 'not'} on it"].append(x)
        elif max(up,dn) and up!=dn:
            y=up>dn; q="4+" if max(up,dn)>=4 else "1-3"
            H2[f"no streak, {q} others on one: with it"].append((i,res(i,j,t,y))); H2[f"no streak, {q} others on one: against"].append((i,res(i,j,t,not y)))
table(G,"STREAK BETS (against the run) by how many coins are on the same streak"); table(H2,"COINS WITHOUT A STREAK while others have one")
