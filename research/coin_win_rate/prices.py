import json,time,httpx,collections as C,datetime as dt,concurrent.futures as cf
S=json.load(open("settled.json")); need=C.defaultdict(list)
for s,v in S.items():
    v=sorted((int(dt.datetime.fromisoformat(c.replace("Z","+00:00")).timestamp()),r,t) for t,c,r in v);run=0;last=None;lt=0
    for ts,r,t in v:
        if ts-lt!=900: run=0;last=None
        if run>=3: need[ts//10800].append((t,s,ts,last,r))
        run=run+1 if r==last else 1;last=r;lt=ts
jobs=[(d,x[i:i+100]) for d,x in sorted(need.items(),reverse=True)[:168] for i in range(0,len(x),100)]
print(len(jobs),"requests",sum(map(len,need.values())),"bets"); T0=time.time(); out=[]; bad=C.Counter()
def f(v):
    try: return float(v)
    except: return None
def job(j):
    d,x=j;r=[]
    if time.time()-T0>75: bad["time"]+=1;return r
    p={"market_tickers":",".join(a[0] for a in x),"start_ts":min(a[2] for a in x)-900,"end_ts":max(a[2] for a in x),"period_interval":1}
    for k in range(8):
        q=cl.get("https://api.elections.kalshi.com/trade-api/v2/markets/candlesticks",params=p)
        if q.status_code!=429:break
        time.sleep(1+k)
    if q.status_code!=200: bad[(q.status_code,q.text[:120])]+=1;return r
    m={a["market_ticker"]:a["candlesticks"] for a in q.json()["markets"]}
    for t,s,ts,last,res in x:
        for c in m.get(t,[]):
            if c["end_period_ts"]==ts-840:      # end of the first minute
                b,a=f((c.get("yes_bid") or {}).get("close_dollars")),f((c.get("yes_ask") or {}).get("close_dollars"))
                if b and a and a>b: r.append((ts,s,last,res,b,a))
    return r
with httpx.Client(timeout=40) as cl, cf.ThreadPoolExecutor(2) as ex:
    for r in ex.map(job,jobs): out+=r
json.dump(out,open("px.json","w")); print(len(out),"priced",dict(bad),round(time.time()-T0),"s")
