"""BTC and SOL alone, windows with no run of three: would a smaller gap, or no gap, pay? Exploratory (2026-12-27).
Usage: btc_sol.py nov.jsonl dec.jsonl fresh.jsonl   (files from fetch.py)"""
import sys
from load import ct, load
BIG = ("BTC", "ETH", "SOL"); Q, R, P, T = {}, {}, {}, []
for name, path in zip(("Nov", "Dec", "fresh"), sys.argv[1:]):
    W = load(path); T += [o for o in W if o not in P]
    for o in W:
        P.setdefault(o, name)
        for c, m in W[o].items():
            Q[o, c] = {x[0]: x[1:] for x in m["q"]}; R[o, c] = m["r"] == "yes"
T.sort()
def quote(o, c, t):
    x = Q.get((o, c), {}).get(t)
    b, a = (x[3], x[7]) if x else (None, None)
    return (b, a) if b and a and 0 < b < a < 1 and a - b <= .03 + 1e-9 else None
mid = lambda q: (q[0] + q[1]) / 2
def filled(o, c, t, y, p, through):
    e = -1e-9 if through else 1e-9
    for j in (t + 1, t + 2):
        x = Q[o, c].get(j)
        if x and x[9] is not None and x[-1] and (x[9] <= p + e if y else x[10] >= 1 - p - e): return True
    return False
def no_run(o, c):
    d = [R.get((o - 900 * k, c)) for k in (1, 2, 3)]
    return None not in d and len(set(d)) > 1
def side(rule, o, c, t, q):
    """True/False = buy up/down, None = no bet at this look."""
    if rule == "favourite": return None if mid(q) == .5 else mid(q) > .5
    if rule == "last window": return R[o - 900, c]
    l = [quote(o, x, t) for x in BIG if x != c]
    if not all(l): return None
    g = mid(q) - sum(map(mid, l)) / len(l)
    return g > 0 if rule[0] - 1e-9 <= abs(g) < rule[1] - 1e-9 else None
def bets(rule, c):
    for o in T:
        if (o, c) not in Q or not no_run(o, c): continue
        for t in (2, 3, 4):
            q = quote(o, c, t); y = side(rule, o, c, t, q) if q else None
            if y is None: continue
            b, a = (q[0], q[1]) if y else (1 - q[1], 1 - q[0])
            if not .1 <= a <= .9: continue
            yield o, b, float(R[o, c] == y), filled(o, c, t, y, b, False), filled(o, c, t, y, b, True); break
RULES = [("gap >= 10c", (.10, 9)), ("gap >= 15c", (.15, 9)), ("gap >= 20c (live)", (.20, 9)), ("gap 10-15c", (.10, .15)),
         ("gap 15-20c", (.15, .20)), ("favourite", "favourite"), ("last window's side", "last window")]
def cell(v, i):
    v = [x for x in v if x[i]]
    n, _, m, t = ct([x[0] for x in v], [x[2] - x[1] for x in v])
    return f"{n:5d} {100*sum(x[1] for x in v)/max(n,1):5.1f}c {100*sum(x[2] for x in v)/max(n,1):5.1f}% {100*m:+6.2f}c t{t:+5.2f}" if n > 1 else f"{n:5d}" + " " * 29
if __name__ == "__main__":
    days = {p: len({o // 86400 for o in T if P[o] == p}) for p in ("Nov", "Dec", "fresh")}
    windows = {p: sum(P[o] == p for o in T) / 96 for p in days}
    print("days of windows", {p: round(x, 1) for p, x in windows.items()})
    print(f"{'':37s}asked/day | touch fills: n, price, won, result, t       | through fills: n, price, won, result, t")
    for c in ("BTC", "SOL"):
        for name, rule in RULES:
            B = list(bets(rule, c))
            for p in (("Nov",), ("Dec",), ("Nov", "Dec"), ("fresh",)):
                v = [x for x in B if P[x[0]] in p]
                print(f"{c} {name:19s} {'+'.join(p):8s}{len(v)/sum(windows[k] for k in p):8.1f}  | {cell(v,3)} | {cell(v,4)}")
    # Proposed 2026-12-27: no minimum gap, at minute 4 only, and only where no 20c gap came at minutes 2, 3 or 4.
    def lean(c):
        for o in T:
            if (o, c) not in Q or not no_run(o, c): continue
            g = None
            for t in (2, 3, 4):
                q = quote(o, c, t); l = [quote(o, x, t) for x in BIG if x != c]
                g = mid(q) - sum(map(mid, l)) / 2 if q and all(l) else None
                if g is not None and abs(g) >= .2 - 1e-9 and .1 <= (q[1] if g > 0 else 1 - q[0]) <= .9: break
            else:
                if not g or abs(g) < 1e-9: continue
                y = g > 0; b, a = (q[0], q[1]) if y else (1 - q[1], 1 - q[0])
                if .1 <= a <= .9: yield o, b, float(R[o, c] == y), filled(o, c, 4, y, b, False), filled(o, c, 4, y, b, True)
    pooled = {}
    for c in ("BTC", "SOL", "both"):
        B = pooled.setdefault(c, list(lean(c))) if c != "both" else pooled["BTC"] + pooled["SOL"]
        for p in (("Nov",), ("Dec",), ("Nov", "Dec"), ("fresh",)):
            v = [x for x in B if P[x[0]] in p]
            print(f"{c:4s}lean, minute 4      {'+'.join(p):8s}{len(v)/sum(windows[k] for k in p):8.1f}  | {cell(v,3)} | {cell(v,4)}")
