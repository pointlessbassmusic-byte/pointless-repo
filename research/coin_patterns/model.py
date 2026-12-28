from base import *
def feat(i,b,t):
    o=[b]+[a for a in range(9) if a!=b]
    f=[M[i,o,t]-.5,M[i,o,t]-M[i,o,max(t-1,1)],R[i-1,o]-.5,np.clip(RET[i-1,o]/np.nanstd(RET[max(0,i-96):i,:][:,o],axis=0),-3,3)/4]
    return np.concatenate(f)
def fit(tr,X,y,l=300.):
    s=X[tr].std(0)+1e-9; Q=X[tr]/s; return np.linalg.solve(Q.T@Q+l*np.eye(Q.shape[1]),Q.T@y[tr])/s
G={}
for t in(1,3,6,10):
    for b in range(9):
        I=[i for i in range(30,len(T)) if ok(i,b,t)]; X=np.array([feat(i,b,t) for i in I]); k=~np.isnan(X).any(1); I=np.array(I)[k]; X=X[k]; y=R[I,b]-M[I,b,t]
        for tr,te in((("nov",),"dec"),(("nov","dec"),"fresh28")):
            p=X@fit(np.isin(P[I],tr),X,y); s=P[I]==te
            for i,q in zip(I[s],p[s]):
                for h in(.02,.05):
                    if abs(q)>=h: G.setdefault(f"minute {t}, model sees {int(h*100)}c+ edge",[]).append((i,res(i,b,t,q>0)))
table(G,"MODEL: all nine coins' prices, moves and last results -> each coin (never trained on the days it is scored on)")
