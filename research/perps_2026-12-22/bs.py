import httpx, time, numpy as np, pandas as pd
c=httpx.Client(timeout=20)
def daily(s):
    P={}; t=pd.Timestamp("2021-05-01")
    while t<pd.Timestamp.utcnow().tz_localize(None):
        for i in range(6):
            r=c.get(f"https://api.exchange.coinbase.com/products/{s}-USD/candles",params={"granularity":86400,"start":t.isoformat(),"end":(t+pd.Timedelta(days=290)).isoformat()})
            if r.status_code==200: break
            time.sleep(1)
        for x in r.json(): P[pd.Timestamp(x[0],unit="s")]=(x[3],x[2],x[1],x[4])
        t+=pd.Timedelta(days=290)
    return pd.DataFrame(P,index=["o","h","l","c"]).T.sort_index()
COST=18e-4
def bounce(d,name):
    d=d[d.index<pd.Timestamp.utcnow().tz_localize(None).floor("D")]        # closed days only
    r1=d.c.pct_change(); r3=d.c.pct_change(3); out=[]; free=-1; fires=[]
    for i in range(123,len(d)):
        h1,h3=r1[:i].dropna(),r3[:i].dropna()
        if r1.iat[i]>h1.quantile(2/3) and r3.iat[i]<h3.quantile(1/3):
            fires.append(d.index[i]); 
            if i+1>=len(d) or i<free: continue
            e=d.o.iat[i+1]; free=i+14; res=None
            for j in range(i+1,min(i+15,len(d))):
                if d.h.iat[j]>=e*1.10: res=(-.10,"stop",j);break
                if d.l.iat[j]<=e*0.80: res=(.20,"target",j);break
            if res is None:
                j=min(i+14,len(d)-1); 
                if i+14>len(d)-1: res=(1-d.c.iat[j]/e,"open",j)
                else: res=(1-d.c.iat[j]/e,"time",j)
            out.append((d.index[i],name,e,res[0]-COST-3e-4*(res[2]-i),res[1]))
    q=lambda s,p: s.dropna().quantile(p)
    print(name,"last close",d.index[-1].date(),"| 1d ret %+.1f%% (needs > %+.1f%%) | 3d ret %+.1f%% (needs < %+.1f%%) | last 4 signals"%(100*r1.iat[-1],100*q(r1,2/3),100*r3.iat[-1],100*q(r3,1/3)),[str(x.date()) for x in fires[-4:]])
    return pd.DataFrame(out,columns=["t","coin","e","net","how"])
D={s:daily(s) for s in ("DOGE","SHIB","BTC","ETH","SOL","LTC","ADA","LINK","AVAX","BCH")}
T=pd.concat([bounce(D[s],s) for s in ("DOGE","SHIB")])
def st(x,l):
    x=x[x.how!="open"]
    if len(x)<3: print(" ",l,"n",len(x),list((100*x.net).round(1)),list(x.how)); return
    m=x.t.dt.to_period("M"); e=(x.net-x.net.mean()).groupby(m).sum(); se=np.sqrt((e**2).sum())/len(x)
    print(f"  {l:<34} n {len(x):>3} mean {100*x.net.mean():+.2f}% t {x.net.mean()/se:+.2f} win {100*(x.net>0).mean():.0f}% stops {int((x.how=='stop').sum())} worst {100*x.net.min():.1f}%")
st(T,"DOGE+SHIB all"); st(T[T.t<"2024-04-07"],"first half"); st(T[T.t>="2024-04-07"],"second half"); st(T[T.t>="2026-01-01"],"2026"); st(T[T.t>="2026-10-01"],"since Mandel's test (Oct 2026)")
print(T[T.t>="2026-06-01"].assign(net=lambda x:(100*x.net).round(1)).to_string(index=False))
print("placebo, same rule on other coins:"); 
for s in ("BTC","ETH","SOL","LTC","ADA","LINK","AVAX","BCH"): 
    import io,contextlib
    with contextlib.redirect_stdout(io.StringIO()): x=bounce(D[s],s)
    st(x,s)
b=pd.concat([pd.DataFrame({"r":-(D[s].c.shift(-14)/D[s].o.shift(-1)-1)}) for s in ("DOGE","SHIB")]).r.dropna(); print("just shorting DOGE/SHIB any 14 days: mean %+.2f%%"%(100*b.mean()))
