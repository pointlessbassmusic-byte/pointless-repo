"""Scores docs/COIN_PATTERNS_PREREG_2026-12-24.md. Usage: python3 score.py DATADIR"""
import collections as C, json, math, statistics as st, sys, time
D = sys.argv[1]; M = json.load(open(D + "/windows.json")); Q = json.load(open(D + "/quotes.json"))
W = C.defaultdict(dict)
for t, (c, ts, r, a, b) in M.items(): W[c][ts] = (t, 1 if r == "yes" else -1, math.log(b / a) if a and b else None)
rows = []                                                       # one per coin and window with a full, unbroken past
for c, w in W.items():
    for ts in sorted(w):
        past = [w.get(ts - 900 * k) for k in range(1, 98)]
        if past[0] is None: continue
        d, run = past[0][1], 0
        for p in past:
            if p is None or p[1] != d: break
            run += 1
        mv = [p[2] for p in past if p and p[2] is not None]
        if len(mv) < 80 or past[0][2] is None: continue
        sd = st.pstdev(mv)
        four = [p[2] for p in past[:4] if p and p[2] is not None]
        rows.append(dict(c=c, ts=ts, t=w[ts][0], won=w[ts][1], d=d, run=run, z=past[0][2] / sd, vol=st.pstdev(mv[:16]) / sd,
                         z4=sum(four) / (2 * sd) if len(four) == 4 else 0.0))
by = C.defaultdict(dict)
for r in rows: by[r["ts"]][r["c"]] = r
for r in rows:
    r["same"] = sum(x["d"] == r["d"] for x in by[r["ts"]].values()); r["n9"] = len(by[r["ts"]])
    b = by[r["ts"]].get("BTC"); r["bz"] = b["z"] if b else 0.0
med = {c: st.median(r["vol"] for r in rows if r["c"] == c) for c in W}
def bid(r, side):
    """(price, touched, through) of a bid at the best bid at the end of minute 1, resting minutes 2 to 4."""
    q = Q.get(r["t"]) or {}; q1 = q.get("1")
    if not q1 or q1[0] is None or q1[1] is None or not 0 < q1[1] - q1[0] <= 0.03 + 1e-9: return None
    p = q1[0] if side > 0 else 1 - q1[1]
    if not 0.10 - 1e-9 <= p <= 0.90 + 1e-9: return None
    ext = [(q[k][2] if side > 0 else (None if q[k][3] is None else 1 - q[k][3])) for k in "234" if k in q]
    ext = [x for x in ext if x is not None and x > 0]
    lo = min(ext) if ext else 9
    return p, lo <= p + 1e-9, lo < p - 1e-9
hr = lambda r: ((r["ts"] - 900) // 3600) % 24
wk = lambda r: time.gmtime(r["ts"] - 900).tm_wday >= 5
R3 = lambda r: r["run"] >= 3
CELLS = {f"run of {k}": (lambda r, k=k: r["run"] == k) for k in (1, 2, 3, 4)} | {
    "run of 5+": lambda r: r["run"] >= 5,
    "run 3+, 8-9 coins same way": lambda r: R3(r) and r["n9"] == 9 and r["same"] >= 8,
    "run 3+, 6 or fewer same way": lambda r: R3(r) and r["n9"] == 9 and r["same"] <= 6,
    "last move over 1.5 sd": lambda r: abs(r["z"]) > 1.5, "last move under 0.5 sd": lambda r: abs(r["z"]) < 0.5,
    "four-window move over 2 sd": lambda r: abs(r["z4"]) > 2 and r["z4"] * r["d"] > 0,
    "Bitcoin over 1 sd, coin went the other way": lambda r: r["c"] != "BTC" and abs(r["bz"]) > 1 and r["bz"] * r["d"] < 0,
    "run 3+, 00-08 UTC": lambda r: R3(r) and hr(r) < 8, "run 3+, 08-14 UTC": lambda r: R3(r) and 8 <= hr(r) < 14,
    "run 3+, 14-21 UTC": lambda r: R3(r) and 14 <= hr(r) < 21, "run 3+, 21-24 UTC": lambda r: R3(r) and hr(r) >= 21,
    "run 3+, weekday": lambda r: R3(r) and not wk(r), "run 3+, weekend": lambda r: R3(r) and wk(r),
    "run 3+, volatile": lambda r: R3(r) and r["vol"] > med[r["c"]], "run 3+, calm": lambda r: R3(r) and r["vol"] <= med[r["c"]]}
def score(rs, fade):
    out = []
    for i in (1, 2):
        x = []
        for r in rs:
            side = -r["d"] if fade else r["d"]; b = bid(r, side)
            if b and b[i]: x.append((r["ts"], 100 * ((r["won"] == side) - b[0])))
        if len(x) < 2: out.append((len(x), 0.0, 0.0)); continue
        m = sum(v for _, v in x) / len(x); c = C.defaultdict(float)
        for t, v in x: c[t] += v - m
        se = math.sqrt(sum(v * v for v in c.values())) / len(x); out.append((len(x), m, m / se if se else 0.0))
    return out
t0 = min(r["ts"] for r in rows); cut = max(r["ts"] for r in rows) - 15 * 86400
A, B = [r for r in rows if r["ts"] <= cut], [r for r in rows if r["ts"] > cut]
print(len(rows), "coin-windows;", len(A), "searched,", len(B), "held back;", time.strftime("%m-%d", time.gmtime(t0)), "to", time.strftime("%m-%d %H:%MZ", time.gmtime(max(r["ts"] for r in rows))))
go = []
print(f"{'SEARCH':44} bet     touch: n   c      t     through: n   c      t")
for k, fn in CELLS.items():
    rs = [r for r in A if fn(r)]
    for fade in (True, False):
        (n1, m1, t1), (n2, m2, t2) = score(rs, fade); ok = n2 >= 150 and m1 > 0 and m2 > 0 and t1 >= 2
        if ok: go.append((k, fade))
        print(f"{k:44} {'fade  ' if fade else 'follow'} {n1:7} {m1:+6.2f} {t1:+5.1f} {n2:12} {m2:+6.2f} {t2:+5.1f} {'  -> goes on' if ok else ''}")
print("\nHELD BACK, read once;", len(go), "cells")
if go:
    z = st.NormalDist().inv_cdf(1 - 0.05 / len(go))
    for k, fade in go:
        (n1, m1, t1), (n2, m2, t2) = score([r for r in B if CELLS[k](r)], fade)
        print(f"{k:44} {'fade  ' if fade else 'follow'} {n1:7} {m1:+6.2f} {t1:+5.1f} {n2:12} {m2:+6.2f} {t2:+5.1f}  bar t {z:.2f}: {'PASS' if m2 > 0 and m1 > 0 and t1 >= z else 'FAIL'}")
