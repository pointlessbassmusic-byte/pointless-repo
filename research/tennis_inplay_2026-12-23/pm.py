import json,time,threading,httpx,os
from datetime import datetime,timezone,date,timedelta
from concurrent.futures import ThreadPoolExecutor
G="https://gateway.polymarket.us"; c=httpx.Client(timeout=40,headers={"User-Agent":"Mozilla/5.0"}); L=threading.Lock(); last=[0.]
def g(u,**p):
    for a in range(10):
        with L:
            w=last[0]+.12-time.time()
            if w>0: time.sleep(w)
            last[0]=time.time()
        try:
            r=c.get(G+u,params=p)
            if r.status_code==200: return r.json()
            if r.status_code==404: return None
        except Exception: pass
        time.sleep(1.5+a)
ts=lambda s:int(datetime.fromisoformat(s.replace("Z","+00:00")).timestamp())
out={}; day=date(2026,12,7)
while day<date(2026,12,24):
    off=0
    while True:
        ms=(g("/v1/markets",limit=500,offset=off,closed="true",tagIds=22,startDateMin=f"{day}T00:00:00Z",startDateMax=f"{day+timedelta(1)}T00:00:00Z") or {}); ms=ms if isinstance(ms,list) else ms.get("markets",[])
        for m in ms:
            if not m["slug"].startswith("aec-") or m.get("status")!="MARKET_STATUS_RESOLVED": continue
            sd=m.get("marketSides") or []; lo=next((s for s in sd if s.get("long")),None); sh=next((s for s in sd if not s.get("long")),None)
            if len(sd)!=2 or not lo or not sh or str(lo.get("price")) not in("1","0","1.0","0.0") or not m.get("gameStartTime"): continue
            out[m["slug"]]=dict(start=ts(m["gameStartTime"]),y=float(lo["price"]),home=lo.get("description"),away=sh.get("description"))
        if len(ms)<500: break
        off+=500
    day+=timedelta(1)
print("markets",len(out),flush=True); json.dump(out,open("pm_markets.json","w"))
def pull(it):
    s,m=it; h=(g("/v1/price-history",**{"symbol":s,"fidelity":1,"timestamp.startTimestamp":m["start"]-900,"timestamp.endTimestamp":m["start"]+5*3600}) or {}).get("history",[])
    return s,[[x["timestamp"],x.get("longPrice"),x.get("shortPrice")] for x in h]
with open("pm.jsonl","w") as f, ThreadPoolExecutor(5) as ex:
    for s,h in ex.map(pull,sorted(out.items(),key=lambda x:-x[1]["start"])): f.write(json.dumps([s,h])+"\n")
print("DONE",flush=True)
