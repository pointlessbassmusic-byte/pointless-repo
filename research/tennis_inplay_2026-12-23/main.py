# Polymarket main (public reads): 5-minute history of the same matches
import json,time,httpx,threading
from datetime import datetime,date,timedelta
from concurrent.futures import ThreadPoolExecutor
c=httpx.Client(timeout=30,headers={"User-Agent":"Mozilla/5.0"}); L=threading.Lock(); last=[0.]
def g(u,**p):
    for a in range(7):
        with L:
            w=last[0]+.11-time.time()
            if w>0: time.sleep(w)
            last[0]=time.time()
        try:
            r=c.get(u,params=p)
            if r.status_code==200: return r.json()
        except Exception: pass
        time.sleep(1.5+a)
out={}; d=date(2026,12,13)                          # end dates trail the start by about a week
while d<date(2027,1,2):
    off=0
    while True:
        ev=g("https://gamma-api.polymarket.com/events",tag_slug="tennis",closed="true",limit=100,offset=off,end_date_min=f"{d}T00:00:00Z",end_date_max=f"{d+timedelta(1)}T00:00:00Z") or []
        for e in ev:
            for m in e.get("markets") or []:
                if m.get("sportsMarketType")!="moneyline" or not m.get("gameStartTime"): continue
                o=json.loads(m["outcomes"]); t=json.loads(m["clobTokenIds"]); p=json.loads(m["outcomePrices"])
                if p not in(["1","0"],["0","1"]): continue
                out[t[0]]=dict(a=o[0],b=o[1],y=float(p[0]),start=int(datetime.fromisoformat(m["gameStartTime"].replace(" ","T").replace("+00","+00:00")).timestamp()),slug=m["slug"])
        if len(ev)<100: break
        off+=100
    d+=timedelta(1)
print("main markets",len(out),flush=True); json.dump(out,open("main_markets.json","w"))
def h(it):
    t,m=it; r=g("https://data-api.polymarket.com/v2/prices-history",token_id=t,start=m["start"],end=m["start"]+5*3600,fidelity=1) or {}
    return t,[[x["timestamp"],x["price"],x.get("resolution_seconds")] for x in r.get("data",[])]
with open("main.jsonl","w") as f, ThreadPoolExecutor(5) as ex:
    for t,x in ex.map(h,out.items()): f.write(json.dumps([t,x])+"\n")
print("DONE",flush=True)
