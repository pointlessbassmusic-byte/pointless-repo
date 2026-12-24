"""Game-winner markets of five sports: result, ESPN start and one-minute quotes from an hour before to 3.5 h after.
Usage: python3 fetch.py OUTDIR. Public reads only."""
import concurrent.futures as cf, datetime as dt, json, os, random, re, sys, time
import httpx
OUT, B = sys.argv[1], "https://api.elections.kalshi.com/trade-api/v2/"
SPORTS = {"NBA": ("KXNBAGAME", "basketball/nba", ""), "NHL": ("KXNHLGAME", "hockey/nhl", ""), "NFL": ("KXNFLGAME", "football/nfl", ""),
          "NCAAF": ("KXNCAAFGAME", "football/college-football", "80"), "NCAAMB": ("KXNCAAMBGAME", "basketball/mens-college-basketball", "50")}
T0 = dt.datetime(2026, 11, 8, tzinfo=dt.timezone.utc); cl = httpx.Client(timeout=40)
P = lambda s: int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
f = lambda v: None if v in (None, "") else float(v)
def get(u, p):
    """One read. Every read costs 100 of a budget that a shared address may find empty: ask again after a pause."""
    for k in range(400):
        r = cl.get(B + u, params=p)
        if r.status_code != 429:
            r.raise_for_status(); return r.json()
        time.sleep(random.uniform(0.7, 1.6))
    raise SystemExit("refused too often")
norm = lambda x: re.sub(r"[^a-z0-9&]", "", re.sub(r"\bst\.?$", "state", (x or "").lower()))
def board(a):                                                   # one ESPN day; a dead read is tried again, never skipped
    path, grp, d = a
    for k in range(5):
        try:
            r = httpx.get(f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard", timeout=40,
                          params={"dates": d.strftime("%Y%m%d"), "limit": 400} | ({"groups": grp} if grp else {}))
            return d.strftime("%y%b%d").upper(), r.json()["events"]
        except Exception:
            time.sleep(2 + k)
    raise SystemExit(f"ESPN gave nothing for {path} {d}")
G, HIST, days = {}, [], [dt.date(2026, 10, 15) + dt.timedelta(days=i) for i in range(71)]
for sp, (ser, path, grp) in SPORTS.items():
    cur, ev, n, all_n = None, {}, 0, 0
    if os.path.exists(OUT + f"/{sp}.json"):
        g, hh = json.load(open(OUT + f"/{sp}.json")); G |= g; HIST += hh; print(sp, "kept", len(g), flush=True); continue
    while True:
        j = get("markets", {"series_ticker": ser, "status": "settled", "limit": 1000, "min_close_ts": int(T0.timestamp())} | ({"cursor": cur} if cur else {}))
        for m in j["markets"]: ev.setdefault(m["event_ticker"], {})[m["ticker"].split("-")[-1]] = m
        cur = j.get("cursor")
        if not cur or not j["markets"]: break
    byday = {}
    for e, ms in ev.items():
        if len(ms) == 2: byday.setdefault(e.split("-")[1][:7], []).append(ms)
    with cf.ThreadPoolExecutor(4) as ex: boards = list(ex.map(board, [(path, grp, d) for d in days]))
    for day, events in boards:
        for e in events:
            c = {x["homeAway"]: x for x in e["competitions"][0]["competitors"]}
            if not e["status"]["type"].get("completed") or c["home"].get("winner") == c["away"].get("winner"): continue
            s, t = P(e["date"]), {k: x["team"] for k, x in c.items()}
            HIST.append([sp, s, t["away"]["id"], t["home"]["id"], bool(c["home"].get("winner"))]); all_n += 1
            hit = []                                            # a team plays once a day: its exact name is its game
            for ms in byday.get(day, []):
                for code, m in ms.items():
                    for k in ("home", "away"):
                        same = norm(m.get("yes_sub_title")) in (norm(t[k].get("location")), norm(t[k].get("shortDisplayName")))
                        if same or (sp in ("NBA", "NHL", "NFL") and code == t[k].get("abbreviation")):
                            hit.append(m if k == "home" else next(x for q, x in ms.items() if q != code))
            tick = {m["ticker"]: m for m in hit}
            if len(tick) != 1: continue
            m = next(iter(tick.values()))
            if m.get("result") in ("yes", "no") and (m["result"] == "yes") == bool(c["home"].get("winner")):
                G[m["ticker"]] = [sp, s, t["away"]["id"], t["home"]["id"], m["result"]]; n += 1
            elif m.get("result") in ("yes", "no"): print("  result differs", m["ticker"])
    print(sp, "finished on ESPN", all_n, "Kalshi games", len(ev), "matched", n, flush=True)
    json.dump([{k: v for k, v in G.items() if v[0] == sp}, [x for x in HIST if x[0] == sp]], open(OUT + f"/{sp}.json", "w"))
json.dump(HIST, open(OUT + "/hist.json", "w"))
json.dump(G, open(OUT + "/games.json", "w"))
PART = OUT + "/quotes_part.json"
Q, t0, i, n_req = json.load(open(PART)) if os.path.exists(PART) else {}, time.time(), 0, 0
ks = sorted((t for t in G if t not in Q), key=lambda t: G[t][1])
while i < len(ks):
    grp = [ks[i]]
    while i + len(grp) < len(ks) and (len(grp) + 1) * ((G[ks[i + len(grp)]][1] - G[grp[0]][1]) / 60 + 275) < 9500: grp.append(ks[i + len(grp)])
    i += len(grp); n_req += 1
    j = get("markets/candlesticks", {"market_tickers": ",".join(grp), "start_ts": G[grp[0]][1] - 3600, "end_ts": G[grp[-1]][1] + 12600, "period_interval": 1})
    for a in j["markets"]:
        s, q = G[a["market_ticker"]][1], []
        for c in a["candlesticks"]:
            n = (c["end_period_ts"] - s) // 60
            if -60 <= n <= 210:
                b, k, p = c.get("yes_bid") or {}, c.get("yes_ask") or {}, c.get("price") or {}
                q.append([n, f(b.get("close_dollars")), f(k.get("close_dollars")), f(p.get("low_dollars")), f(p.get("high_dollars"))])
        Q[a["market_ticker"]] = q
    if n_req % 10 == 0: json.dump(Q, open(PART, "w")); print(i, "/", len(ks), round(time.time() - t0), "s", flush=True)
json.dump(Q, open(OUT + "/quotes.json", "w")); print("done", len(Q), round(time.time() - t0), "s")
