"""Kalshi 15-minute windows: result and one-minute quotes, public reads only."""
import json, sys, time, threading
from concurrent.futures import ThreadPoolExecutor
import httpx
B = "https://api.elections.kalshi.com/trade-api/v2"
S = sys.argv[1].split(","); LO, HI = (int(x) for x in sys.argv[2].split(",")); out = sys.argv[3]
c = httpx.Client(timeout=20)
lock = threading.Lock(); last = [0.0]
def get(p, **q):
    for k in range(9):
        with lock:
            w = last[0] + 0.34 - time.time()
            if w > 0: time.sleep(w)
            last[0] = time.time()
        r = c.get(B + p, params=q)
        if r.status_code == 429: time.sleep(2.0 * (k + 1)); continue
        r.raise_for_status(); return r.json()
    raise SystemExit("rate limited")
from datetime import datetime
ts = lambda s: int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
now = int(time.time())
def markets(s):
    rows, cur = [], None
    while True:
        q = dict(series_ticker=s, status="settled", limit=1000, min_close_ts=LO, max_close_ts=HI)
        if cur: q["cursor"] = cur
        d = get("/markets", **q); rows += d.get("markets") or []; cur = d.get("cursor")
        if not cur: return s, rows
def candles(ms):
    lo = min(m["o"] for m in ms); hi = max(m["c"] for m in ms)
    d = get("/markets/candlesticks", market_tickers=",".join(m["t"] for m in ms), start_ts=lo, end_ts=hi, period_interval=1)
    return {x["market_ticker"]: x["candlesticks"] for x in d.get("markets") or []}
allm = []
with ThreadPoolExecutor(2) as ex:
    for s, rows in ex.map(markets, S):
        r = [dict(t=m["ticker"], s=s, o=ts(m["open_time"]), c=ts(m["close_time"]), r=m["result"], k=m.get("floor_strike"), x=m.get("expiration_value"), v=m.get("volume_fp")) for m in rows if m.get("result") in ("yes", "no")]
        print(s, len(r), flush=True); allm += r
allm.sort(key=lambda m: (m["c"], m["s"]))
f = lambda d, k: None if not d or d.get(k) is None else float(d[k])
by = {}
for m in allm: by.setdefault(m["c"] // 5400, []).append(m)      # six windows a request: under the venue's candle cap
batches = [g[i:i + 90] for g in by.values() for i in range(0, len(g), 90)]
n = 0
with open(out, "w") as fh, ThreadPoolExecutor(2) as ex:
    for ms, cs in zip(batches, ex.map(candles, batches)):
        for m in ms:
            q = []
            for k in cs.get(m["t"], []):
                mi = (k["end_period_ts"] - m["o"]) // 60
                q.append([mi] + [f(k.get(a), b + "_dollars") for a in ("yes_bid", "yes_ask", "price") for b in ("open", "low", "high", "close")] + [f(k, "volume_fp")])
            m["q"] = [x for x in q if 1 <= x[0] <= 15]; n += bool(m["q"]); fh.write(json.dumps(m) + "\n")
print("windows", len(allm), "with quotes", n)
