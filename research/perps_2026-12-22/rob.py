from bt import *
sd=R[CR].rolling(168).std().shift(1)      # sd WITHOUT the shock hour (stricter than the registered rule)
def trades(k,h,fee=12e-4,late=1,sdv=None,cols=CR):
    z=R[CR]/(sd if sdv is None else sdv); out=[]
    for c in cols:
        ev=np.where(z[c].abs()>k)[0]; busy=-1
        for i in ev:
            e=i+late; x=e+h
            if e<=busy or x>=len(idx) or np.isnan(B[c].iat[e]) or np.isnan(B[c].iat[x]): continue
            s=-np.sign(z[c].iat[i]); en=A[c].iat[e] if s>0 else B[c].iat[e]; ex=B[c].iat[x] if s>0 else A[c].iat[x]
            fu=-s*FR[c].iloc[e+1:x+1].sum(); mid=s*(M[c].iat[x]/M[c].iat[e]-1)
            out.append((idx[e],c,s,mid,s*(ex/en-1)-2*fee+fu)); busy=x
    return pd.DataFrame(out,columns=["t","c","s","mid","net"])
def cl(d,v="net"):
    if len(d)<8: return "n<8"
    g=d.groupby(d.t.dt.floor("4h"))[v]; e=(d[v]-d[v].mean()).groupby(d.t.dt.floor("4h")).sum(); se=np.sqrt((e**2).sum())/len(d)
    return f"n {len(d):>4} blocks {g.ngroups:>3} mean {1e4*d[v].mean():+6.1f}bp t {d[v].mean()/se:+5.2f}"
print("per trade, 4h-block clustered; registered setting first (sd incl. shock)")
z0=trades(3,4,sdv=R[CR].rolling(168).std()); print("registered k3 h4      ",cl(z0),"| mid-to-mid",cl(z0,"mid"))
for k in (2.5,3,3.5,4,5):
    print(f"k {k}",*[f"h{h}: {cl(trades(k,h))}" for h in (1,2,4,8,12,24)],sep="\n    ")
d=trades(3,4); half_t=d.t.sort_values().iloc[len(d)//2]
print("halves",cl(d[d.t<half_t]),"|",cl(d[d.t>=half_t])); print("long(after drop)",cl(d[d.s>0]),"| short(after spike)",cl(d[d.s<0]))
q=d.sort_values("net"); print("drop best 5%",cl(q.iloc[:int(len(q)*.95)]),"| median",round(1e4*d.net.median(),1),"win",round((d.net>0).mean(),2),"worst",round(100*d.net.min(),1),"%")
print("late 0h",cl(trades(3,4,late=0)),"| late 2h",cl(trades(3,4,late=2))); print("fee 5bp",cl(trades(3,4,fee=5e-4)),"| fee 20bp",cl(trades(3,4,fee=20e-4)))
print("majors BTC ETH SOL XRP",cl(d[d.c.isin(["KXBTCPERP","KXETHPERP","KXSOLPERP","KXXRPPERP"])])); print(d.groupby("c").net.agg(["size","mean"]).assign(mean=lambda x:(1e4*x["mean"]).round(1)).T.to_string())
m=d.groupby(d.t.dt.to_period("M")).net.agg(["size","mean"]); print((1e4*m["mean"]).round(1).to_dict())
