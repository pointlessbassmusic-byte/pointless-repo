import sys; sys.path.insert(0,"../coin_breakaway")
import numpy as np, warnings; warnings.filterwarnings("ignore")
from load import load, ct, fee
D=__import__("os").environ["COIN_DATA"] + "/"; C="BTC ETH SOL XRP DOGE BNB HYPE NEAR ZEC".split(); N=np.nan
def build():
    raw={}; per={}
    for f in("nov","dec","fresh28"):
        for o,d in load(D+f+".jsonl").items():
            raw.setdefault(o,{}).update(d); per.setdefault(o,f)
    lo,hi=min(raw),max(raw); T=np.arange(lo,hi+1,900); n=len(T)
    P=np.array([per.get(o,"") for o in T]); R=np.full((n,9),N); RET=np.full((n,9),N)
    B,A,L,H=(np.full((n,9,16),N) for _ in range(4))
    for i,o in enumerate(T):
        for c,m in raw.get(o,{}).items():
            j=C.index(c); R[i,j]=m["r"]=="yes"
            try: RET[i,j]=float(m["x"])/float(m["k"])-1
            except Exception: pass
            for x in m["q"]:
                t=x[0]
                if t==1 and x[1] and x[5] and 0<x[1]<x[5]<1 and x[5]-x[1]<=.0301: B[i,j,0],A[i,j,0]=x[1],x[5]
                if x[4] and x[8] and 0<x[4]<x[8]<1 and x[8]-x[4]<=.0301: B[i,j,t],A[i,j,t]=x[4],x[8]
                if x[10] is not None and x[-1]: L[i,j,t],H[i,j,t]=x[10],x[11]
    return T,P,R,RET,B,A,L,H
import os,pickle
F="base.pkl"
if not os.path.exists(F): pickle.dump(build(),open(F,"wb"))
T,P,R,RET,B,A,L,H=pickle.load(open(F,"rb")); M=(A+B)/2
def res(i,j,t,y):
    """price paid, result, touch?, through?, taker net  for a bid on side y"""
    b=B[i,j,t] if y else 1-A[i,j,t]; a=A[i,j,t] if y else 1-B[i,j,t]; w=R[i,j]==y
    lo=np.nanmin(L[i,j,t+1:t+3]) if y else 1-np.nanmax(H[i,j,t+1:t+3])
    return b,float(w),lo<=b+1e-9,lo<b-1e-9,w-a-fee(a),float(w)-(a+b)/2
def ok(i,j,t): return not np.isnan(M[i,j,t]+R[i,j]) and .1<=M[i,j,t]<=.9
def cell(v,k,per=None):
    z=[x for x in v if (per is None or P[x[0]] in per) and (k in("mid","tk") or x[1][2 if k=="touch" else 3])]
    if len(z)<15: return f"{len(z):5d}        -      "
    y=[x[1][5] if k=="mid" else x[1][4] if k=="tk" else x[1][1]-x[1][0] for x in z]; r=ct([x[0] for x in z],y)
    return f"{r[0]:5d} {100*r[2]:+5.1f}c t{r[3]:+5.1f}"
def table(G,title):
    print(f"\n{title}\n{'':40s}| touch Nov          | touch Dec          | touch newest 5d    | touch all          | through all        | at ask+fee all")
    for n,v in G.items(): print(f"{n:40s}| "+" | ".join([cell(v,"touch",(p,)) for p in("nov","dec","fresh28")]+[cell(v,"touch"),cell(v,"through"),cell(v,"tk")]))
