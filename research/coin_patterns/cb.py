import httpx,json,sys,time,threading
from concurrent.futures import ThreadPoolExecutor
lo,hi=int(sys.argv[2]),int(sys.argv[3]); lock=threading.Lock(); last=[0.]; c=httpx.Client(timeout=20)
def get(a):
    s,t=a
    for k in range(8):
        with lock:
            w=last[0]+.16-time.time(); time.sleep(max(w,0)); last[0]=time.time()
        try: r=c.get(f"https://api.exchange.coinbase.com/products/{s}-USD/candles",params=dict(granularity=60,start=t,end=t+299*60))
        except httpx.HTTPError: time.sleep(1); continue
        if r.status_code==200: return s,[(x[0],x[3],x[4]) for x in r.json()]     # stamped by OPEN time: (open ts, open, close)
        if r.status_code==404: return s,[]
        time.sleep(1.5*(k+1))
    return s,None
for s in sys.argv[1].split(","):
    d={};bad=0
    with ThreadPoolExecutor(6) as ex:
        for _,v in ex.map(get,[(s,t) for t in range(lo,hi,18000)]):
            if v is None: bad+=1; continue
            for t,o,cl in v: d[t]=(o,cl)
    json.dump(d,open(f"cb_{s}.json","w")); print(s,len(d),"minutes, of",(hi-lo)//60,"failed",bad,flush=True)
