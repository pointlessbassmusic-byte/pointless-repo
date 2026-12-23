import httpx,json,time,datetime as dt,concurrent.futures as cf
COINS=["BTC","ETH","SOL","XRP","DOGE","NEAR","ZEC","BNB","HYPE"]
B="https://api.elections.kalshi.com/trade-api/v2/markets"
def get(p,cl):
    for k in range(8):
        r=cl.get(B,params=p)
        if r.status_code==429: time.sleep(1.5*(k+1)); continue
        r.raise_for_status(); return r.json()
    raise SystemExit("429")
def one(c):
    out=[];cur=None;t0=time.time()
    with httpx.Client(timeout=30) as cl:
        while time.time()-t0<85:
            p=dict(series_ticker=f"KX{c}15M",status="settled",limit=1000,min_close_ts=int(time.time())-45*86400)
            if cur:p["cursor"]=cur
            j=get(p,cl)
            out+=[(m["ticker"],m["close_time"],m.get("result")) for m in j["markets"]]
            cur=j.get("cursor")
            if not cur or not j["markets"]: break
    return c,out
with cf.ThreadPoolExecutor(3) as ex: d=dict(ex.map(one,COINS))
json.dump(d,open("settled.json","w"))
for c,v in d.items(): print(c,len(v),min(x[1] for x in v) if v else None,max(x[1] for x in v) if v else None)
