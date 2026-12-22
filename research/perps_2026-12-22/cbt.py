import json, numpy as np, pandas as pd
P=json.load(open("cb.json")); M=pd.DataFrame({k:pd.Series({int(t):p for t,p in v.items()}) for k,v in P.items()}).sort_index(); M.index=pd.to_datetime(M.index,unit="s")
idx=pd.date_range(M.index[0],M.index[-1],freq="h"); M=M.reindex(idx); L=np.log(M.ffill(limit=6)); R=L.diff(); C=list(M.columns); HS=4e-4; FEE=12e-4
def ev(k,h):
    z=R/R.rolling(168).std(); o=[]
    for c in C:
        busy=-1; a=M[c].values
        for i in np.where(z[c].abs()>k)[0]:
            e=i+1;x=e+h
            if e<=busy or x>=len(idx) or np.isnan(a[e]) or np.isnan(a[x]): continue
            s=-np.sign(z[c].iat[i]); g=s*(a[x]/a[e]-1); o.append((idx[e],c,g,g-2*(HS+FEE))); busy=x
    d=pd.DataFrame(o,columns=["t","c","g","net"]); b=d.t.dt.floor("4h")
    f=lambda v:(d[v].mean()*1e4, d[v].mean()/(np.sqrt((((d[v]-d[v].mean()).groupby(b).sum())**2).sum())/len(d)))
    return "n %d gross %+.1fbp t %+.2f | net %+.1fbp t %+.2f"%(len(d),*f("g"),*f("net"))
print("COINBASE 2024-01..2026-05, big fade"); [print(" k",k,"h",h,ev(k,h)) for k in (3,4) for h in (4,8)]
def port(S,name,hr=1):
    s=S[S.index.hour==hr].reindex(idx).ffill(limit=23).fillna(0); Q=s.shift(1).fillna(0); ret=M.ffill(limit=6).pct_change().shift(-1).fillna(0)
    c=((Q-Q.shift(1).fillna(0)).abs().sum(axis=1)*(HS+FEE)); g=(Q*ret).sum(axis=1); d=(g-c).resample("D").sum(); gd=g.resample("D").sum(); h=len(d)//2
    print(f" {name:<22} net {1e4*d.mean():+6.1f}bp/day t {d.mean()/d.std()*len(d)**.5:+5.2f} | gross {1e4*gd.mean():+6.1f} t {gd.mean()/gd.std()*len(gd)**.5:+5.2f} | halves {1e4*d[:h].mean():+.1f} {1e4*d[h:].mean():+.1f}")
def xs(sc,n,sg):
    r=sc.rank(axis=1);k=sc.notna().sum(axis=1); return (r.gt(k-n,axis=0).astype(float)-(r<=n).astype(float))*sg/(2*n)
mj=["BTC","ETH","SOL","XRP"]
port((np.sign(L-L.shift(168))[mj]/4).reindex(columns=C),"R4 7d trend, majors"); port((np.sign(L-L.shift(168))/len(C)),"R4 7d trend, all"); port((np.sign(L-L.shift(24))[mj]/4).reindex(columns=C),"R3 1d trend, majors")
port(xs(L-L.shift(168),3,1),"R5 xs mom 7d"); port(xs(L-L.shift(24),3,-1),"R6 xs reversal 1d")
