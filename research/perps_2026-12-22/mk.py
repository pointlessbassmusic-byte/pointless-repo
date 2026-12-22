import httpx, json, time, numpy as np, pandas as pd
from concurrent.futures import ThreadPoolExecutor
B="https://external-api.kalshi.com/trade-api/v2/margin"; c=httpx.Client(timeout=30); now=int(time.time())//60*60
MS=[m for m in json.load(open("markets.json"))]; MS.sort(key=lambda m:-float(m["volume_24h_notional_value_dollars"]))
T=[m["ticker"] for m in MS if m["asset_class"]=="Crypto"]+[m["ticker"] for m in MS if m["asset_class"]!="Crypto"][:22]
DAYS=21; st=4990*60
def one(a):
    t,s=a
    for i in range(7):
        try:
            r=c.get(f"{B}/markets/{t}/candlesticks",params=dict(start_ts=s,end_ts=min(s+st,now),period_interval=1))
            if r.status_code==200: return t,r.json().get("candlesticks",[])
        except Exception: pass
        time.sleep(1+i)
    return t,[]
J=[(t,s) for t in T for s in range(now-DAYS*86400,now,st)]; X={t:[] for t in T}
with ThreadPoolExecutor(5) as ex:
    for t,r in ex.map(one,J): X[t]+=r
g=lambda d,a,b: float((d.get(a) or {}).get(b) or "nan")
O={}
for t,r in X.items():
    if len(r)<3000: continue
    O[t]=pd.DataFrame([(x["end_period_ts"],g(x,"bid","close"),g(x,"ask","close"),g(x,"price","low"),g(x,"price","high"),float(x["volume"])) for x in r],columns=["ts","b","a","lo","hi","v"]).drop_duplicates("ts").set_index("ts").sort_index()
pd.to_pickle(O,"min.pkl"); print(len(O),{t:len(d) for t,d in list(O.items())[:6]}, sum(len(d) for d in O.values()))
