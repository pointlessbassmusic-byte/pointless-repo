import json,time,httpx
from datetime import datetime
B="https://api.elections.kalshi.com/trade-api/v2"; c=httpx.Client(timeout=40); n429=0
def g(u,**p):
    global n429
    for a in range(400):
        r=c.get(B+u,params=p)
        if r.status_code==200: time.sleep(.35); return r.json()
        if r.status_code!=429: print(r.status_code,r.text[:200],flush=True); return {}
        n429+=1; time.sleep(1.5)
    raise SystemExit("refused")
ts=lambda s:int(datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()); lo=int(datetime(2026,12,7).timestamp()); ev={}
for s in ("KXITFMATCH","KXITFWMATCH","KXATPCHALLENGERMATCH","KXWTACHALLENGERMATCH","KXATPMATCH","KXWTAMATCH","KXCHALLENGERMATCH"):
    cur=None; n=0
    while True:
        d=g("/markets",series_ticker=s,status="settled",limit=1000,min_close_ts=lo,**({"cursor":cur} if cur else {}))
        for m in d.get("markets") or []:
            if m.get("result") not in("yes","no"): continue
            n+=1; ev.setdefault(m["event_ticker"],[]).append(dict(t=m["ticker"],s=s,title=m.get("title"),yes=m.get("yes_sub_title"),no=m.get("no_sub_title"),c=ts(m["close_time"]),occ=m.get("occurrence_datetime"),r=m["result"],v=float(m.get("volume_fp") or 0)))
        cur=d.get("cursor")
        if not cur: break
    print(s,n,"refused",n429,flush=True)
json.dump(ev,open("ks_markets.json","w"))
one=sorted([sorted(v,key=lambda m:m["t"])[0] for v in ev.values()],key=lambda m:-m["c"]); f2=lambda d:None if not d or d.get("close_dollars") is None else float(d["close_dollars"])
with open("ks.jsonl","w") as f:
    i=0
    while i<len(one):
        hi=one[i]["c"]; j=i
        while j<len(one) and j-i<25 and hi-one[j]["c"]<5400: j+=1
        b=one[i:j]; d=g("/markets/candlesticks",market_tickers=",".join(m["t"] for m in b),start_ts=b[-1]["c"]-4*3600,end_ts=hi,period_interval=1)
        for x in d.get("markets") or []: f.write(json.dumps([x["market_ticker"],[[k["end_period_ts"],f2(k.get("yes_bid")),f2(k.get("yes_ask")),float(k.get("volume_fp") or 0)] for k in x["candlesticks"]]])+"\n")
        f.flush(); i=j
print("DONE refused",n429,flush=True)
