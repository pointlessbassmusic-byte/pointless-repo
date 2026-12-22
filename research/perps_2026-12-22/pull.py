import httpx, json, time, sys
from concurrent.futures import ThreadPoolExecutor
B="https://external-api.kalshi.com/trade-api/v2/margin"; c=httpx.Client(timeout=30)
def get(p,**q):
    for i in range(7):
        try:
            r=c.get(B+p,params=q)
            if r.status_code==200: return r.json()
            if r.status_code!=429: return {"_err":r.status_code,"_t":r.text[:120]}
        except Exception as e: pass
        time.sleep(1.5*(i+1))
    return {"_err":"gave up"}
ms=[m for m in get("/markets")["markets"] if m["status"]=="active"]
json.dump(ms,open("markets.json","w"))
now=int(time.time())
def one(m):
    t=m["ticker"]; out={}
    out["h"]=get(f"/markets/{t}/candlesticks",start_ts=now-207*86400,end_ts=now,period_interval=60).get("candlesticks",[])
    out["f"]=get("/funding_rates/historical",ticker=t).get("funding_rates",[])
    return t,out
D={}
with ThreadPoolExecutor(4) as ex:
    for t,o in ex.map(one,ms): D[t]=o
json.dump(D,open("hourly.json","w"))
from collections import Counter
print(len(ms),Counter(m["asset_class"] for m in ms))
for m in sorted(ms,key=lambda m:-float(m["volume_24h_notional_value_dollars"]))[:24]:
    t=m["ticker"]; h=D[t]["h"]; f=D[t]["f"]; b,a=float(m["bid"] or 0),float(m["ask"] or 0)
    print(t,m["asset_class"],"vol24h $%.1fM"%(float(m["volume_24h_notional_value_dollars"])/1e6),"spr %.1fbp"%(1e4*(a-b)/max((a+b)/2,1e-9)),"hours",len(h),"funding",len(f),"minqty",m["minimum_quantity"],"px",m["price"])
print(json.dumps(D["KXBTCPERP"]["h"][-1])[:700] if "KXBTCPERP" in D else list(D)[:20]); print(D.get("KXBTCPERP",{}).get("f",[])[-2:])
