from base import *
G={k:[] for k in["1 coin away","2 coins away, same side","3+ coins away, same side","coins away on both sides"]}
for i in range(3,len(T)):
    done=set()
    for t in(2,3,4):
        g={}
        for j in range(9):
            o=[x for x in(0,1,2) if x!=j]; b=M[i,o,t]
            if np.isnan(b).any() or np.isnan(M[i,j,t]): continue
            g[j]=M[i,j,t]-b.mean()
        far={j:v for j,v in g.items() if abs(v)>=.2-1e-9}
        for j,v in far.items():
            if j in done or not ok(i,j,t) or (R[i-3:i,j]==R[i-1,j]).all(): continue
            done.add(j); k=sum((x>0)==(v>0) for x in far.values()); x=(i,res(i,j,t,v>0))
            G["1 coin away" if k==1 else "2 coins away, same side" if k==2 else "3+ coins away, same side"].append(x)
            if k<len(far): G["coins away on both sides"].append(x)
table(G,"LIVE NO-STREAK BET (20c gap) by how many coins broke away together")
