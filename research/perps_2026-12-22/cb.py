# Independent data: same rule on Coinbase spot hourly, 2024-01..2026-05 (BEFORE Kalshi perps existed), costs 12bp/side + 4bp half spread
import httpx, time, json, numpy as np, pandas as pd
from concurrent.futures import ThreadPoolExecutor
C=["BTC","ETH","SOL","XRP","DOGE","LINK","LTC","ADA","AAVE","BCH","NEAR","SUI","UNI","SHIB","ZEC"]; c=httpx.Client(timeout=20)
T0=1704067200; T1=1780272000; S=300*3600
def one(a):
    s,t=a
    for i in range(6):
        try:
            r=c.get(f"https://api.exchange.coinbase.com/products/{s}-USD/candles",params={"granularity":3600,"start":pd.Timestamp(t,unit="s").isoformat(),"end":pd.Timestamp(t+S-3600,unit="s").isoformat()})
            if r.status_code==200: return s,r.json()
            if r.status_code==404: return s,[]
        except Exception: pass
        time.sleep(0.7*(i+1))
    return s,[]
J=[(s,t) for s in C for t in range(T0,T1,S)]
P={s:{} for s in C}
with ThreadPoolExecutor(8) as ex:
    for s,rows in ex.map(one,J):
        for r in rows: P[s][r[0]+3600]=r[4]
json.dump(P,open("cb.json","w")); print({s:len(v) for s,v in P.items()})
