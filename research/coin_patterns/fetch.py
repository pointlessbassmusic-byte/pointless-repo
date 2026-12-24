"""Settled 15-minute coin windows (result, start and end price) and their first four one-minute quotes.
Usage: python3 fetch.py OUTDIR [days]. Public reads only."""
import concurrent.futures as cf, datetime as dt, json, sys, time
import httpx
COINS = "BTC ETH SOL XRP DOGE NEAR ZEC BNB HYPE".split()
B, OUT, DAYS = "https://api.elections.kalshi.com/trade-api/v2/markets", sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 45
cl = httpx.Client(timeout=40)
def get(url, p):
    for k in range(12):
        r = cl.get(url, params=p)
        if r.status_code != 429:
            r.raise_for_status(); return r.json()
        time.sleep(min(1 + k, 6))
    raise SystemExit("refused too often")
f = lambda v: None if v in (None, "") else float(v)
ts = lambda s: int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
def coin(c):
    out, cur, t0 = {}, None, int(time.time()) - DAYS * 86400
    while True:
        j = get(B, {"series_ticker": f"KX{c}15M", "status": "settled", "limit": 1000, "min_close_ts": t0} | ({"cursor": cur} if cur else {}))
        for m in j["markets"]:
            if m.get("result") in ("yes", "no"):
                out[m["ticker"]] = [c, ts(m["close_time"]), m["result"], f(m.get("floor_strike")), f(m.get("expiration_value"))]
        cur = j.get("cursor")
        if not cur or not j["markets"]: return out
with cf.ThreadPoolExecutor(3) as ex: M = {k: v for d in ex.map(coin, COINS) for k, v in d.items()}
json.dump(M, open(OUT + "/windows.json", "w")); print("windows", len(M), flush=True)
blocks = {}
for t, m in M.items(): blocks.setdefault((m[1] - 1) // 7200, []).append(t)
def block(ks):
    r = {}
    for i in range(0, len(ks), 72):
        k = ks[i:i + 72]
        j = get(B + "/candlesticks", {"market_tickers": ",".join(k), "start_ts": min(M[t][1] for t in k) - 900, "end_ts": max(M[t][1] for t in k) - 600, "period_interval": 1})
        for a in j["markets"]:
            c0, q = M[a["market_ticker"]][1], {}
            for c in a["candlesticks"]:
                n = (c["end_period_ts"] - (c0 - 900)) // 60          # 1 = the window's first minute
                if 1 <= n <= 4:
                    b, s, p = c.get("yes_bid") or {}, c.get("yes_ask") or {}, c.get("price") or {}
                    q[n] = [f(b.get("close_dollars")), f(s.get("close_dollars")), f(p.get("low_dollars")), f(p.get("high_dollars"))]
            r[a["market_ticker"]] = q
    return r
Q, t0 = {}, time.time()
with cf.ThreadPoolExecutor(2) as ex:
    for i, r in enumerate(ex.map(block, blocks.values())):
        Q.update(r)
        if i % 60 == 0: print(i, "/", len(blocks), len(Q), round(time.time() - t0), "s", flush=True)
json.dump(Q, open(OUT + "/quotes.json", "w")); print("quotes", len(Q), round(time.time() - t0), "s")
