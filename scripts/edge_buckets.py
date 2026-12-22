"""Run: python scripts/edge_buckets.py polymarket-edge/docs/sportsbook_rows.csv polymarket-edge/docs/venue_rows.csv

Edge-bucket analysis: does a larger model-vs-price gap earn more per $?
Rule fixed before looking: take the model's side at the recorded price
whenever |model - price| >= 0.5c; return per $ net of a Polymarket taker
fee rate*p*(1-p) per share; bucket by |gap|; t clustered by match."""
import csv
import math
import sys
from collections import defaultdict

BUCKETS = [(0.005, 0.01), (0.01, 0.02), (0.02, 0.04), (0.04, 0.07), (0.07, 1.0)]

def trade(model, price, outcome, fee_rate):
    if not (0.03 < price < 0.97):
        return None
    gap = model - price
    if abs(gap) < 0.005:
        return None
    p, won = (price, outcome) if gap > 0 else (1 - price, 1 - outcome)
    fee = fee_rate * p * (1 - p)
    return abs(gap), (won - p - fee) / p

def clustered(rows):
    by = defaultdict(list)
    for k, r in rows:
        by[k].append(r)
    n = sum(len(v) for v in by.values())
    if n < 2:
        return n, float("nan"), float("nan"), float("nan")
    mean = sum(r for v in by.values() for r in v) / n
    var = sum(sum(r - mean for r in v) ** 2 for v in by.values()) / n ** 2
    se = math.sqrt(var * len(by) / max(len(by) - 1, 1))
    return n, mean, se, mean / se if se else float("nan")

def run(name, rows):
    print(f"\n{name}")
    print(f"  {'gap':>10} {'n':>6} {'clusters':>8} {'net per $':>10} {'se':>7} {'t':>6}")
    allr = []
    for lo, hi in BUCKETS:
        sel = [(k, r) for k, g, r in rows if lo <= g < hi]
        allr += [(k, g, r) for k, g, r in rows if lo <= g < hi]
        n, m, se, t = clustered(sel)
        print(f"  {lo*100:4.1f}-{min(hi,0.5)*100:4.1f}c {n:6d} {len({k for k,_ in sel}):8d} {m*100:+9.2f}% {se*100:6.2f} {t:+6.2f}")
    # slope of return on gap (pooled OLS, cluster-robust)
    xs = [g for _, g, _ in allr]
    ys = [r for _, _, r in allr]
    if len(xs) > 2:
        mx, my = sum(xs)/len(xs), sum(ys)/len(ys)
        sxx = sum((x-mx)**2 for x in xs)
        b = sum((x-mx)*(y-my) for x, y in zip(xs, ys)) / sxx
        by = defaultdict(float)
        for (k, x, y) in allr:
            by[k] += (x-mx)*((y-my) - b*(x-mx))
        seb = math.sqrt(sum(v*v for v in by.values())) / sxx
        print(f"  slope: {b:+.3f} per $ per unit gap (se {seb:.3f}, t {b/seb:+.2f}); +1c gap -> {b*1:+.2f}% per $")

def soccer(path, model_col, horizon, fee=0.05):
    rows = []
    for r in csv.DictReader(open(path)):
        if r["horizon_h"] != str(horizon) or not r[model_col]:
            continue
        t = trade(float(r[model_col]), float(r["pm_price"]), int(r["outcome"]), fee)
        if t:
            rows.append((r["slug"], t[0], t[1]))
    return rows

def venue(path, horizon, fee=0.05):
    rows = []
    for r in csv.DictReader(open(path)):
        if r["horizon_h"] != str(horizon) or not r["k_mid"]:
            continue
        t = trade(float(r["k_mid"]), float(r["pm_price"]), int(r["outcome"]), fee)
        if t:
            rows.append((r["slug"], t[0], t[1]))
    return rows

if __name__ == "__main__":
    sb, vr = sys.argv[1], sys.argv[2]
    for h in (1, 6, 24):
        run(f"SOCCER h={h}h: model = sportsbook OPENING consensus (known in advance) vs Polymarket print", soccer(sb, "avg_open", h))
    for h in (1, 24):
        run(f"SOCCER h={h}h: model = Pinnacle CLOSE (stamped at kickoff: look-ahead, an upper bound)", soccer(sb, "pin_close", h))
    for h in (1, 6, 24):
        run(f"KALSHI mid as model vs Polymarket print, h={h}h", venue(vr, h))
