import pandas as pd, numpy as np, json
O=pd.read_pickle("min.pkl"); AC={m["ticker"]:m["asset_class"] for m in json.load(open("markets.json"))}
def clt(x,cl):
    x=np.asarray(x,float); ok=~np.isnan(x); x=x[ok]; cl=np.asarray(cl)[ok]
    if len(x)<20: return (len(x),np.nan,np.nan)
    e=pd.Series(x-x.mean()).groupby(cl).sum(); return len(x),x.mean(),x.mean()/(np.sqrt((e**2).sum())/len(x))
def prep(d):
    ix=np.arange(d.index[0],d.index[-1]+60,60); d=d.reindex(ix); m=(d.a+d.b)/2; sp=(d.a-d.b)/m; med=sp.median()
    dt=pd.to_datetime(ix,unit="s"); bad=(sp>5*med)|(sp<=0)|((dt.dayofweek==3)&(dt.hour>=8)&(dt.hour<12)); m=m.where(~bad); return d.where(~bad),m,med,dt
rows=[]; M1=[]; M2={x:[] for x in(.015,.03,.05)}; M3=[]
for t,d0 in O.items():
    d,m,med,dt=prep(d0); b,a=d.b.shift(1),d.a.shift(1); hr=pd.Series(dt.floor("h"),d.index)
    fb=(d.lo<b-1e-9)&m.notna(); fa=(d.hi>a+1e-9)&m.notna(); r=dict(t=t,ac=AC[t],spr=1e4*med,vol=float((d.v*m).sum()),fills=int(fb.sum()+fa.sum()))
    for k in(1,5,15):
        x=pd.concat([(m.shift(-k)/b-1)[fb],(1-m.shift(-k)/a)[fa]])*1e4; n,mu,tt=clt(x.values,hr.reindex(x.index).values); r[f"m{k}"]=mu; r[f"t{k}"]=tt
        if k==5: M1.append(pd.DataFrame({"x":x.values,"h":hr.reindex(x.index).values,"t":t,"ac":AC[t],"spr":1e4*med}))
    rows.append(r)
    H=60; mm=m.values; lo=d.lo.values; hi=d.hi.values
    for i in range(0,len(mm)-2*H,H):
        if np.isnan(mm[i]) or np.isnan(mm[i+2*H]): continue
        if np.all(np.isnan(lo[i+1:i+H+1])): continue
        l=np.nanmin(lo[i+1:i+H+1]); h=np.nanmax(hi[i+1:i+H+1]); xs=med/2+17e-4
        for D in M2:
            if l<mm[i]*(1-D): M2[D].append((t,i,1e4*(mm[i+2*H]/(mm[i]*(1-D))-1-xs)))
            if h>mm[i]*(1+D): M2[D].append((t,i,1e4*(1-mm[i+2*H]/(mm[i]*(1+D))-xs)))
    q=m.values[::15]; s=np.sign(np.diff(q))
    for j in range(3,len(s)-1):
        if s[j-1]==s[j-2]==s[j-3]!=0:
            i=j*15; side=-s[j-1]
            if i+17>=len(mm) or np.isnan(mm[i]): continue
            px=d.b.values[i] if side>0 else d.a.values[i]; f=(np.nanmin(lo[i+1:i+3])<px) if side>0 else (np.nanmax(hi[i+1:i+3])>px) if not np.all(np.isnan(lo[i+1:i+3])) else False
            if f and not np.isnan(mm[i+17]): M3.append((t,i,1e4*(side*(mm[i+17]/px-1))))
R=pd.DataFrame(rows).sort_values("m5",ascending=False); pd.set_option("display.width",200)
print("M1 touch maker, bp per strict fill BEFORE any fee (needs >5 to beat one maker fee, >10 to round-trip as maker)"); print(R[["t","ac","spr","fills","m1","m5","t5","m15"]].round(1).to_string(index=False))
A=pd.concat(M1); 
for n,g in [("ALL",A)]+list(A.groupby("ac"))+[("spread>8bp",A[A.spr>8]),("spread<3bp",A[A.spr<3])]:
    k,mu,tt=clt(g.x.values,g.h.values); print(f"  {n:<12} fills {k:>7} +5min {mu:+.2f}bp t {tt:+.1f}")
for D,v in M2.items():
    v=pd.DataFrame(v,columns=["t","i","x"]); print("M2 wick",D,"net of costs",[round(z,1) for z in clt(v.x,v.i//(60*4))]) if len(v) else None
v=pd.DataFrame(M3,columns=["t","i","x"]); print("M3 streak maker gross bp",[round(z,1) for z in clt(v.x,v.i//60)],"needs > ~20")
