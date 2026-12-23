import sys
from div import *
def first(ts,g):
    seen=set();out=[]
    for x in sorted(rows(ts,g),key=lambda x:(x[0],x[2])):
        if (x[0],x[1]) in seen: continue
        seen.add((x[0],x[1])); out.append(x)
    return out
if __name__=="__main__":
    print(sys.argv[1],"windows",len(T))
    P=first((10,11,12),.15); show("PRIMARY first of m10-12, gap>=.15",P)
    show("secondary: XRP DOGE BNB only",[x for x in P if x[1] in("XRP","DOGE","BNB")])
    show("secondary: gap>=.25",first((10,11,12),.25))
    show("secondary: m5-7 gap>=.15",first((5,6,7),.15))
    k=[];v=[]
    for o,c,t,a,b,w,g in P:
        y=mid(quote(o,c,t))>sum(mid(quote(o,x,t)) for x in BIG)/3
        if fill(o,c,t,y,b): k.append(o);v.append(w-b)
    r=ct(k,v); print(f"secondary: rest at the bid, strict-through fill, no fee: n={r[0]} {100*r[2]:+.2f}c t={r[3]:+.2f}")
    k=[x[0] for x in P]; per={}
    for x in P: per.setdefault(x[0],[]).append((x[5]-x[3]-fee(x[3]))/x[3])
    print("per $1 staked:",round(np.mean([v for l in per.values() for v in l]),4),"windows with a bet:",len(per),"of",len(T))
