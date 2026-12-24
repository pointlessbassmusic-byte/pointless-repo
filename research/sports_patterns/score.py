"""Scores docs/SPORTS_PATTERNS_PREREG_2026-12-24.md. Usage: python3 score.py DATADIR"""
import collections as C, datetime as dt, json, math, statistics as st, sys
D = sys.argv[1]; G = json.load(open(D + "/games.json")); Q = json.load(open(D + "/quotes.json"))
CUT = int(dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc).timestamp()); DAY = 86400
hist = C.defaultdict(list)                                                   # (sport, team) -> [(start, won)]
for sp, s, a, h, w in json.load(open(D + "/hist.json")): hist[sp, h].append((s, w)); hist[sp, a].append((s, not w))
for v in hist.values(): v.sort()
def form(sp, team, s):
    past = [(t, w) for t, w in hist[sp, team] if t < s - 3 * 3600]
    run = 0
    for t, w in reversed(past):
        if run and w != (run > 0): break
        run += 1 if w else -1
    return run, bool(past) and s - past[-1][0] < 30 * 3600
class Game:
    def __init__(g, k):
        g.k = k; g.sp, g.s, g.a, g.h, r = G[k]; g.won = 1 if r == "yes" else -1
        g.q = {}; last = None
        raw = {x[0]: x for x in Q.get(k, [])}; g.raw = raw
        for n in range(-60, 211):                                            # a quote stands until the next, for 3 minutes
            x = raw.get(n)
            if x and x[1] is not None and x[2] is not None: last = x
            if last and n - last[0] <= 3: g.q[n] = (last[1], last[2])
        p0 = [g.q[n] for n in range(-10, 1) if n in g.q and g.ok(n)]
        g.p0 = sum(p0[-1]) / 2 if p0 else None
        g.n0 = max((n for n in range(-10, 1) if n in g.q and g.ok(n)), default=None)
    def ok(g, n):
        x = g.q.get(n); return bool(x) and 0 < x[1] - x[0] <= 0.04 + 1e-9 and 0.05 <= sum(x) / 2 <= 0.95
    def mid(g, n):
        x = g.q.get(n); return sum(x) / 2 if x else None
    def bets(g, n, side):
        """cents a contract: take, rest on touch, rest on through (None = not filled)"""
        b, a = g.q[n]; bid, ask = (b, a) if side > 0 else (1 - a, 1 - b); w = float(g.won == side)
        ext = [x for k in range(n + 1, n + 6) if k in g.raw and (x := (g.raw[k][3] if side > 0 else None if g.raw[k][4] is None else 1 - g.raw[k][4])) is not None and 0 < x < 1]
        lo = min(ext) if ext else 9; rest = 100 * (w - bid - 0.0175 * bid * (1 - bid))
        return 100 * (w - ask - 0.07 * ask * (1 - ask)), rest if lo <= bid + 1e-9 else None, rest if lo < bid - 1e-9 else None
sg = lambda x: 1 if x > 0 else -1
def swing(g, back, size):
    for n in range(5, 151):
        if g.ok(n) and n - back >= -10 and (p := g.mid(n - back)) is not None and abs(g.mid(n) - p) >= size - 1e-9: return n, sg(g.mid(n) - p)
def fallen(g, start, now):
    if g.p0 is None or max(g.p0, 1 - g.p0) < start - 1e-9: return None
    f = sg(g.p0 - 0.5)
    for n in range(5, 151):
        if g.ok(n) and (g.mid(n) if f > 0 else 1 - g.mid(n)) <= now + 1e-9: return n, f
def ninety(g):
    if g.p0 is None or max(g.p0, 1 - g.p0) >= 0.90: return None
    for n in range(5, 151):
        if g.ok(n) and max(g.mid(n), 1 - g.mid(n)) >= 0.90 - 1e-9: return n, sg(g.mid(n) - 0.5)
def at75(g): return (75, sg(g.mid(75) - 0.5)) if g.ok(75) and g.mid(75) != 0.5 else None
def quiet(g):
    if g.p0 is None or not g.ok(60) or abs(g.mid(60) - g.p0) > 0.03 + 1e-9 or not 0.55 <= max(g.p0, 1 - g.p0) <= 0.80: return None
    return 60, sg(g.p0 - 0.5)
def pre(fn):
    def run(g):
        if g.n0 is None: return None
        s = fn(g); return (g.n0, s) if s else None
    return run
def one(x, y): return 1 if x and not y else -1 if y and not x else 0
F = lambda g: (form(g.sp, g.h, g.s), form(g.sp, g.a, g.s))
CELLS = {"swing 10c in 10 min": lambda g: swing(g, 10, .10), "swing 20c in 20 min": lambda g: swing(g, 20, .20),
         "favourite 65c+ fell to 50c": lambda g: fallen(g, .65, .50), "favourite 80c+ fell to 65c": lambda g: fallen(g, .80, .65),
         "first to reach 90c": ninety, "ahead at minute 75": at75, "quiet game, favourite": quiet, "home team": pre(lambda g: 1),
         "hot team (3+ wins)": pre(lambda g: one(F(g)[0][0] >= 3, F(g)[1][0] >= 3)),
         "cold team (3+ losses)": pre(lambda g: one(F(g)[0][0] <= -3, F(g)[1][0] <= -3)),
         "tired team": pre(lambda g: one(F(g)[0][1], F(g)[1][1]) if g.sp in ("NBA", "NHL") else 0)}
def stat(x):
    x = [v for v in x if v is not None]
    if len(x) < 2: return len(x), 0.0, 0.0
    return len(x), sum(x) / len(x), (sum(x) / len(x)) / (st.stdev(x) / math.sqrt(len(x)) or 9e9)
games = [Game(k) for k in G]; A, H = [g for g in games if g.s < CUT], [g for g in games if g.s >= CUT]
print(len(games), "games:", dict(C.Counter(g.sp for g in games)), "| searched", len(A), "held back", len(H))
def table(gs, name, side): 
    b = [g.bets(t[0], t[1] * side) for g in gs if (t := CELLS[name](g))]
    return [stat([x[i] for x in b]) for i in range(3)]
fmt = lambda q: "".join(f"{n:6} {m:+6.2f} {t:+5.1f} |" for n, m, t in q)
print(f"{'SEARCH':32}{'':8}|  take: n  c   t |  touch: n  c  t | through: n  c  t"); go = []
for name in CELLS:
    for side in (1, -1):
        q = table(A, name, side); take = q[0][0] >= 100 and q[0][1] > 0 and q[0][2] >= 1.65
        rest = q[1][0] >= 100 and q[1][1] > 0 and q[2][1] > 0 and q[1][2] >= 2
        go += [(name, side, "take")] * take + [(name, side, "rest")] * rest
        print(f"{name:32}{'back' if side > 0 else 'against':8}|{fmt(q)}{' -> ' + ' '.join(['take'] * take + ['rest'] * rest) if take or rest else ''}")
print("\nBY SPORT, search days, take (shown only)")
for name in CELLS:
    print(f"{name:32}" + "  ".join(f"{sp} {q[0]:4} {q[1]:+5.1f} t{q[2]:+4.1f}" for sp in ("NBA", "NHL", "NFL", "NCAAF", "NCAAMB") for q in [table([g for g in A if g.sp == sp], name, 1)[0]]))
print("\nHELD BACK, read once:", len(go), "cells")
z = st.NormalDist().inv_cdf(1 - 0.05 / len(go)) if go else 0
for name, side, way in go:
    q = table(H, name, side); n, m, t = q[0] if way == "take" else q[1]
    ok = t >= z and m > 0 and (way == "take" or q[2][1] > 0)
    print(f"{name:32}{'back' if side > 0 else 'against':8}|{fmt(q)} {way}, bar t {z:.2f}: {'PASS' if ok else 'FAIL'}")
