import json, numpy as np, pandas as pd
D=json.load(open("hourly.json")); FEE=12e-4
def px(d,k): 
    try: return float(d[k]["close"])
    except Exception: return np.nan
B={};A={};F={}
for t,o in D.items():
    if len(o["h"])<300: continue
    ix=pd.to_datetime([c["end_period_ts"] for c in o["h"]],unit="s")
    B[t]=pd.Series([px(c,"bid") for c in o["h"]],ix); A[t]=pd.Series([px(c,"ask") for c in o["h"]],ix)
    F[t]=pd.Series([float(f["funding_rate"] or 0) for f in o["f"]],pd.to_datetime([f["funding_time"] for f in o["f"]]).tz_localize(None).ceil("h")).groupby(level=0).last()
B=pd.DataFrame(B).sort_index(); A=pd.DataFrame(A).sort_index(); idx=pd.date_range(B.index[0],B.index[-1],freq="h"); B=B.reindex(idx); A=A.reindex(idx)
B=B.where((B>0)&(A>B)); A=A.where(B.notna()); M=((A+B)/2)
Mf=M.ffill(limit=6); half=((A-B)/2/M).rolling(24,min_periods=1).median()
FR=pd.DataFrame(F).reindex(idx).fillna(0.0)
MS=json.load(open("markets.json")); CR=[m["ticker"] for m in MS if m["asset_class"]=="Crypto" and m["ticker"] in M]
MX=[t for t in ("KXBTCPERP","KXETHPERP","KXSOLPERP","KXXRPPERP","KXGOLDPERP","KXSILVERPERP","KXUSTECH100PERP","KXUS500PERP","KXWTIFUTURE") if t in M]
R=np.log(Mf).diff()
def run(W,name,fee=FEE):
    """W: target weights decided at t close; traded at t+1 close."""
    W=W.reindex(columns=M.columns).fillna(0.0); P=W.shift(1)          # position held from t+1 close
    P=P.where(Mf.notna(),0.0)
    ret=Mf.pct_change().shift(-1).fillna(0.0)
    gross=(P*ret).sum(axis=1); fund=-(P*FR.shift(-1).fillna(0)).sum(axis=1)
    tr=(P-P.shift(1).fillna(0)).abs(); cost=(tr*(half.ffill().fillna(5e-4)+fee)).sum(axis=1)
    net=gross+fund-cost; d=net.resample("D").sum(); act=(P.abs().sum(axis=1)>0).resample("D").max(); d=d[act.astype(bool)]
    g=(gross.resample("D").sum())[d.index]; fu=(fund.resample("D").sum())[d.index]; c=(cost.resample("D").sum())[d.index]
    if len(d)<10: print(f"{name:<14} too few days {len(d)}"); return d
    h=len(d)//2; t=d.mean()/d.std()*np.sqrt(len(d))
    print(f"{name:<14} days {len(d):>3} net {1e4*d.mean():+7.1f}bp/day t {t:+5.2f} | halves {1e4*d[:h].mean():+7.1f} {1e4*d[h:].mean():+7.1f} | gross {1e4*g.mean():+6.1f} funding {1e4*fu.mean():+5.1f} cost {1e4*c.mean():5.1f} | worst day {100*d.min():+.1f}%")
    return d
def daily(sig,hour=1): 
    s=sig[sig.index.hour==hour]; return s.reindex(idx).ffill(limit=23)
def xs(score,cols,n,sign):
    s=score[cols]; r=s.rank(axis=1); k=s.notna().sum(axis=1)
    top=r.gt(k-n,axis=0)&s.notna(); bot=(r<=n)&s.notna(); w=(top.astype(float)-bot.astype(float))*sign/(2*n); w[k<2*n+2]=0; return w
f3=pd.DataFrame({t:FR[t][FR[t].index.isin(F[t].index)].rolling(3).mean() for t in CR}).reindex(idx).ffill(limit=12)
def hold(ev,h): 
    o=ev.copy()*0.0
    for i in range(h): o=o+ev.shift(i).fillna(0)
    return o.clip(-1,1)
def all_rules():
    L=np.log(Mf)
    yield "R1 carry_xs", daily(xs(f3,CR,3,-1))
    yield "R2 carry_ts", daily((-(f3>2e-4).astype(float)+(f3<-2e-4).astype(float))/len(CR))
    yield "R3 tsmom_1d", daily(np.sign(L[MX]-L[MX].shift(24)).fillna(0)/len(MX))
    yield "R4 tsmom_7d", daily(np.sign(L[MX]-L[MX].shift(168)).fillna(0)/len(MX))
    yield "R5 xs_mom_7d", daily(xs(L-L.shift(168),CR,3,1))
    yield "R6 xs_rev_1d", daily(xs(L-L.shift(24),CR,3,-1))
    s=np.sign(R[CR]); yield "R7 streak_rev", -s.where((s==s.shift(1))&(s==s.shift(2)),0).fillna(0)/len(CR)
    hi=Mf[MX].shift(1).rolling(72).max(); lo=Mf[MX].shift(1).rolling(72).min(); yield "R8 breakout", hold((Mf[MX]>hi).astype(float)-(Mf[MX]<lo).astype(float),24)/len(MX)
    b=R["KXBTCPERP"]; z=b/b.rolling(168).std(); alts=[c for c in CR if c!="KXBTCPERP"]
    beta=R[alts].rolling(168).cov(b).div(b.rolling(168).var(),axis=0); lag=(R[alts]*np.sign(b).values[:,None]) < (0.5*beta.mul(b.abs(),axis=0))
    yield "R9 btc_lead", (lag.astype(float).mul(np.sign(b)*(z.abs()>1.5),axis=0)).fillna(0)/len(alts)
    zz=R[CR]/R[CR].rolling(168).std(); yield "R10 big_fade", hold(-np.sign(R[CR]).where(zz.abs()>3,0).fillna(0),4)/len(CR)
if __name__=="__main__":
    print("window",idx[0],idx[-1],"crypto",len(CR),"mixed",len(MX)); print("median half-spread bp",(1e4*half[CR].median()).round(1).to_dict())
    print("funding bp/8h: mean",round(1e4*np.mean([F[t].mean() for t in CR]),2),"share zero",round(np.mean([(F[t]==0).mean() for t in CR]),2))
    for n,W in all_rules(): run(W,n)
