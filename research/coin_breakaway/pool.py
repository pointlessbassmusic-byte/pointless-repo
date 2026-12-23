import sys,pickle; from rest_lib import *
exec(open("big.py").read().split("for g in(.1,.15,.2):")[0].split("from rest_lib import *")[1])
n,S,U=bets((2,3,4),.2); s2,u2=bets3((2,3,4),.2,BIG,BIG)
pickle.dump((S+s2,U+u2,n,len(T)),open(sys.argv[2],"wb"))
