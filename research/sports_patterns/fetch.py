"""Game-winner markets of five sports: result, ESPN start and one-minute quotes from an hour before to 3.5 h after.
Usage: python3 fetch.py OUTDIR. Public reads only."""
import datetime as dt, json, sys, time
import httpx
OUT, B = sys.argv[1], "https://api.elections.kalshi.com/trade-api/v2/"
SPORTS = {"NBA": ("KXNBAGAME", "basketball/nba", ""), "NHL": ("KXNHLGAME", "hockey/nhl", ""), "NFL": ("KXNFLGAME", "football/nfl", ""),
          "NCAAF": ("KXNCAAFGAME", "football/college-football", "80"), "NCAAMB": ("KXNCAAMBGAME", "basketball/mens-college-basketball", "50")}
T0 = dt.datetime(2026, 11, 8, tzinfo=dt.timezone.utc); cl = httpx.Client(timeout=40)
P = lambda s: int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
f = lambda v: None if v in (None, "") else float(v)
def get(u, p):
    for k in range(60):
        time.sleep(0.1); r = cl.get(B + u, params=p)
        if r.status_code != 429:
            r.raise_for_status(); return r.json()
        time.sleep(min(1 + k * 0.5, 4))
    raise SystemExit("refused too often")
G = {}
for sp, (ser, path, grp) in SPORTS.items():
    start, d = {}, dt.date(2026, 11, 7)
    while d <= dt.date(2026, 12, 24):
        for k in range(4):
            try:
                j = cl.get(f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard", params={"dates": d.strftime("%Y%m%d"), "limit": 400} | ({"groups": grp} if grp else {})).json(); break
            except Exception: time.sleep(2)
        for e in j.get("events", []):
            a = {c["homeAway"]: c["team"].get("abbreviation", "") for c in e["competitions"][0]["competitors"]}
            start[(d.strftime("%y%b%d").upper(), a["away"], a["home"])] = P(e["date"])
        d += dt.timedelta(days=1)
    cur, n, ms = None, 0, {}
    while True:
        j = get("markets", {"series_ticker": ser, "status": "settled", "limit": 1000, "min_close_ts": int(T0.timestamp())} | ({"cursor": cur} if cur else {}))
        for m in j["markets"]: ms[m["ticker"]] = m
        cur = j.get("cursor")
        if not cur or not j["markets"]: break
    for (day, a, h), s in start.items():
        m = ms.get(f"{ser}-{day}{a}{h}-{h}")
        if m and m.get("result") in ("yes", "no"): G[m["ticker"]] = [sp, s, a, h, m["result"]]; n += 1
    print(sp, "espn", len(start), "kalshi", len(ms) // 2, "matched", n, flush=True)
json.dump(G, open(OUT + "/games.json", "w"))
ks, Q, t0, i = sorted(G, key=lambda t: G[t][1]), {}, time.time(), 0
while i < len(ks):
    grp = [ks[i]]
    while i + len(grp) < len(ks) and (len(grp) + 1) * ((G[ks[i + len(grp)]][1] - G[grp[0]][1]) / 60 + 275) < 9500: grp.append(ks[i + len(grp)])
    i += len(grp)
    j = get("markets/candlesticks", {"market_tickers": ",".join(grp), "start_ts": G[grp[0]][1] - 3600, "end_ts": G[grp[-1]][1] + 12600, "period_interval": 1})
    for a in j["markets"]:
        s, q = G[a["market_ticker"]][1], []
        for c in a["candlesticks"]:
            n = (c["end_period_ts"] - s) // 60
            if -60 <= n <= 210:
                b, k, p = c.get("yes_bid") or {}, c.get("yes_ask") or {}, c.get("price") or {}
                q.append([n, f(b.get("close_dollars")), f(k.get("close_dollars")), f(p.get("low_dollars")), f(p.get("high_dollars"))])
        Q[a["market_ticker"]] = q
    if len(Q) % 500 < 40: print(i, "/", len(ks), round(time.time() - t0), "s", flush=True)
json.dump(Q, open(OUT + "/quotes.json", "w")); print("done", len(Q), round(time.time() - t0), "s")
