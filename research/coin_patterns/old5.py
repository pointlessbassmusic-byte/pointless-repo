import json,random,httpx,time,threading; from concurrent.futures import ThreadPoolExecutor
from base import *
W={(a,b):r for a,b,r in json.load(open("res5.json"))}; ix={int(t):i for i,t in enumerate(T)}; need=[]
for (x,s),w in W.items():
    l=[W.get((x,s-300*k)) for k in(1,2,3)]; i=ix.get(s//900*900); j=("btc","eth","sol").index(x)
    if None in l or len(set(l))>1 or i is None or i<4 or s>1797782400 or np.isnan(R[i-3:i,j]).any(): continue
    p=R[i-3:i,j]
    if p[0]==p[1]==p[2] and (p[2]==1)==l[0]: need.append((x,s,l[0],w))
random.seed(5); random.shuffle(need); print("combo bets before Dec 21:",len(need),f"won {100*np.mean([w!=d for _,_,d,w in need]):.1f}%",flush=True); need=need[:900]
c=httpx.Client(timeout=20); lock=threading.Lock(); last=[0.]; out=[]
def get(u,p):
    for k in range(5):
        with lock:
            z=last[0]+.13-time.time(); time.sleep(max(z,0)); last[0]=time.time()
        try: r=c.get(u,params=p)
        except httpx.HTTPError: time.sleep(1); continue
        if r.status_code==200: return r.json()
        time.sleep(2*(k+1))
def one(a):
    x,s,d,w=a; m=get("https://gamma-api.polymarket.com/markets",dict(slug=f"{x}-updown-5m-{s}",closed="true"))
    if not m: return
    j=(get("https://data-api.polymarket.com/v2/prices-history",dict(token_id=json.loads(m[0]["clobTokenIds"])[0],start=s-300,end=s+300)) or {}).get("data") or []
    out.append((x,s,d,w,[(z["timestamp"]-s,z["price"],z["resolution_seconds"]) for z in j]))
    if len(out)%50==0: json.dump(out,open("old5.json","w"))
with ThreadPoolExecutor(10) as ex: list(ex.map(one,need))
json.dump(out,open("old5.json","w")); print("done",len(out),flush=True)
