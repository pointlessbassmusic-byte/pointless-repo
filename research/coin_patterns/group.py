from base import *
sd=np.full(RET.shape,N)
for i in range(24,len(T)): sd[i]=np.nanstd(RET[max(0,i-96):i],axis=0)
Z=np.clip(RET/sd,-5,5); G1,G2,G3,G4={},{},{},{}
add=lambda G,n,i,j,t,y: G.setdefault(n+" follow",[]).append((i,res(i,j,t,y))) or G.setdefault(n+" fade",[]).append((i,res(i,j,t,not y)))
one=lambda G,n,i,j,t,y: G.setdefault(n,[]).append((i,res(i,j,t,y)))
peers={}
for i in range(700,len(T)):
    if (i-700)%96==0:
        z=np.nan_to_num(Z[i-672:i]); K=np.corrcoef(z.T); peers={j:[a for a in np.argsort(-K[j]) if a!=j][:3] for j in range(9)}
        rc=np.corrcoef(np.nan_to_num(Z[i-96:i]).T); hi=(rc.sum()-9)/72; HC=globals().setdefault("HCs",[]); HC.append(hi); tight=hi>np.median(HC)
    streak=[(R[i-3:i,j]==R[i-1,j]).all() for j in range(9)]
    # leftover move: what the coin did last window / last hour beyond the group
    for w,lab in((1,"last window"),(4,"last hour"),(16,"last 4 hours")):
        z=Z[i-w:i].sum(0)/w**.5; 
        if np.isnan(z).any(): continue
        for j in range(9):
            e=z[j]-np.delete(z,j).mean()
            if abs(e)>=1.2 and ok(i,j,1): add(G1,f"coin beat/trailed the group, {lab}:",i,j,1,e>0)
    for t in(3,6,10):
        m=M[i,:,t]
        if np.isnan(m[:3]).any(): continue
        a=np.nanmean(m[3:]) if (~np.isnan(m[3:])).sum()>=4 else N; g=m[:3].mean()-a
        if abs(g)>=.12:
            for j in range(3,9):
                if ok(i,j,t): add(G2,f"min {t}: small-coin group 12c+ behind big 3, smalls catch up:",i,j,t,g>0)
            for j in range(3):
                if ok(i,j,t): add(G2,f"min {t}: same moment, big 3 go to the smalls:",i,j,t,g<0)
        for j in range(3):
            o=[x for x in range(3) if x!=j]
            if (m[o]>.6).all() and m[j]<.45 or (m[o]<.4).all() and m[j]>.55:
                if ok(i,j,t): add(G2,f"min {t}: 2 of big 3 agree, third {'(BTC)' if j==0 else '(ETH/SOL)'} joins:",i,j,t,m[o[0]]>.5)
        if (~np.isnan(m)).sum()>=8 and (np.nanmin(m)>.55 or np.nanmax(m)<.45):
            for j in range(9):
                if ok(i,j,t): add(G3,f"min {t}: every coin on the same side, stays:",i,j,t,m[j]>.5)
        if (~np.isnan(m)).sum()>=8 and (m>.55).sum()>=3 and (m<.45).sum()>=3:
            for j in range(9):
                if ok(i,j,t) and abs(m[j]-.5)>.05: add(G3,f"min {t}: coins split in two camps, each stays:",i,j,t,m[j]>.5)
    seen=set()
    for t in(2,3,4):
        for j in range(9):
            if j in seen or not ok(i,j,t) or streak[j]: continue
            p=M[i,peers[j],t]; q=M[i,[x for x in(0,1,2) if x!=j],t]
            if np.isnan(p).any() or np.isnan(q).any(): continue
            gp,gb=M[i,j,t]-p.mean(),M[i,j,t]-q.mean()
            if max(abs(gp),abs(gb))<.2-1e-9: continue
            seen.add(j); P1,B1=abs(gp)>=.2-1e-9,abs(gb)>=.2-1e-9
            if P1 and B1 and (gp>0)==(gb>0): one(G4,"far from big 3 AND its closest 3 coins",i,j,t,gb>0)
            elif B1: one(G4,"far from big 3 only (live bet too)",i,j,t,gb>0)
            else: one(G4,"far from closest 3 only (new bet)",i,j,t,gp>0)
            if B1: one(G4,"live gap bet, coins "+("tightly" if tight else "loosely")+" linked last day",i,j,t,gb>0)
    for j in range(9):
        t=0 if ok(i,j,0) else 1
        if streak[j] and ok(i,j,t): one(G4,"streak bet, coins "+("tightly" if tight else "loosely")+" linked last day",i,j,t,R[i-1,j]==0)
table(G1,"RUBBER BAND: a coin away from the group before the window"); table(G2,"BIG 3 vs SMALL-COIN GROUP, inside the window"); table(G3,"AGREEMENT"); table(G4,"WHO IS A COIN'S GROUP, AND HOW TIGHT IS IT")
