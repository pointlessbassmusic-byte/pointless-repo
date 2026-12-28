import httpx,json,time,threading,sys
from concurrent.futures import ThreadPoolExecutor
c=httpx.Client(timeout=20); lock=threading.Lock(); last=[0.]
def get(u,p):
    for k in range(6):
        with lock:
            w=last[0]+.12-time.time(); time.sleep(max(w,0)); last[0]=time.time()
        try: r=c.get(u,params=p)
        except httpx.HTTPError: time.sleep(1); continue
        if r.status_code==200: return r.json()
        time.sleep(2*(k+1))
HI=1798473600; LO=HI-86400*8; COINS=("btc","eth","sol"); mk={}
def meta(a):
    for m in get("https://gamma-api.polymarket.com/markets",[("slug",f"{a[0]}-updown-5m-{s}") for s in a[1]]+[("closed","true"),("limit","100")]) or []:
        p=json.loads(m.get("outcomePrices") or "[]")
        if sorted(p)==["0","1"]: mk[a[0],int(m["slug"].split("-")[-1])]=(p[0]=="1",json.loads(m["clobTokenIds"])[0])
S=list(range(LO,HI,300))
with ThreadPoolExecutor(6) as ex: list(ex.map(meta,[(x,S[i:i+40]) for x in COINS for i in range(0,len(S),40)]))
print("markets",len(mk),"of",len(S)*3,flush=True)
need=[]
for x in COINS:
    for s in S:
        if (x,s) not in mk: continue
        l=[mk.get((x,s-300*k),(None,))[0] for k in(1,2,3,4,5)]
        if None not in l[:3] and len(set(l[:3]))==1: need.append((x,s,l[0]))
print("after a run of three:",len(need),flush=True)
out=[]
def price(a):
    x,s,d=a; w,tok=mk[x,s]; r=[]
    for e in(3,30):
        j=(get("https://data-api.polymarket.com/v2/prices-history",dict(token_id=tok,as_of=s+e)) or {}).get("data") or []
        r.append((j[0]["timestamp"]-s,j[0]["price"],j[0]["resolution_seconds"]) if j else None)
    out.append((x,s,d,w,r))
    if len(out)%100==0: json.dump(out,open("pm5.json","w"))
need.sort(key=lambda a:-a[1])
with ThreadPoolExecutor(6) as ex: list(ex.map(price,need))
json.dump(out,open("pm5.json","w")); json.dump([(k[0],k[1],v[0]) for k,v in mk.items()],open("pm5_res.json","w")); print("priced",len(out),flush=True)
