import json, numpy as np
COINS="BTC ETH XRP SOL DOGE NEAR ZEC BNB HYPE ADA BCH TON".split()
def load(path):
    W={}
    for l in open(path):
        m=json.loads(l); c=m["s"][2:-3]
        if c not in COINS or m["r"] not in("yes","no"): continue
        W.setdefault(m["o"],{})[c]=m
    return W
def ct(k,x,w=None):
    x=np.asarray(x,float)
    if len(x)<2: return len(x),0,np.nan,np.nan
    mu=x.mean(); u,i=np.unique(k,return_inverse=True); s=np.bincount(i,x-mu); g=len(u)
    se=(g/(g-1)*(s**2).sum())**.5/len(x); return len(x),g,mu,mu/se
fee=lambda p:0.07*p*(1-p)
