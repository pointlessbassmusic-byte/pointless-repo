import json; from base import *
o=json.load(open("old5.json")); 
for stamp in (0,-300):
    z=[]
    for x,s,d,w,h in o:
        p=[a[1] for a in h if a[0]==stamp and a[2]==300]
        if p: z.append((s,float(w!=d),(1-p[0]) if d else p[0]))
    if len(z)<30: continue
    q=np.array([a[2] for a in z]); y=np.array([a[1] for a in z]); r=ct([a[0] for a in z],y-q)
    print(f"price stamped {stamp:+d}s: n {len(z)}, won {100*y.mean():.1f}% at {100*q.mean():.1f}c, {100*r[2]:+.1f}c t{r[3]:+.1f}; price range 5-95%: {np.quantile(q,.05):.2f}-{np.quantile(q,.95):.2f}; share outside .1-.9: {np.mean((q<.1)|(q>.9)):.2f}; corr with result {np.corrcoef(q,y)[0,1]:.2f}")
