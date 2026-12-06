import json,sys,statistics as st,collections
D=sys.argv[1]
def rd(f): return [json.loads(l) for l in open(f)]
def cv(x): return 100*st.pstdev(x)/st.mean(x) if len(x)>1 else 0
for name in ("speed_curve","speed_curve_repeat"):
    r=rd(f"{D}/{name}.jsonl"); print("==",name)
    cur=[x for x in r if x["part"]=="curve"]
    by=collections.OrderedDict()
    for x in cur: by.setdefault((x["block"],x["k"]),[]).append(x["rate"])
    base=st.mean(by[(0,1)])
    for (b,k),v in by.items(): print(f" block{b} k={k}: mean {st.mean(v)/1e6:.3f}M it/s  x of k=1 {st.mean(v)/base:.3f}  CV {cv(v):.2f}%")
    print(f" hysteresis (last k=1 / first k=1): {st.mean(list(by.values())[-1])/base:.3f}")
    for g in sorted({x['gap_s'] for x in r if x['part']=='gap'}):
        v=[x['rate'] for x in r if x['part']=='gap' and x['gap_s']==g]; print(f" gap {g}s: {st.mean(v)/base:.3f} of k=1")
    s=[x['rate'] for x in r if x['part']=='steady']
    if s:
        n=len(s)//3; print(f" steady k=4: n={len(s)} CV {cv(s):.2f}%  last third/first third {st.mean(s[-n:])/st.mean(s[:n]):.3f}")
a=rd(f"{D}/speed_curve.jsonl"); b=rd(f"{D}/speed_curve_repeat.jsonl")
for k in (1,2,4,8):
    ma=st.mean([x['rate'] for x in a if x['part']=='curve' and x['k']==k and x['block']<4]); mb=st.mean([x['rate'] for x in b if x['part']=='curve' and x['k']==k and x['block']<4])
    print(f"repeat/first k={k}: {mb/ma:.3f}")
print("== tool_contention (max-tool secs per config; ratio to alone for same-size tool)")
t=rd(f"{D}/tool_contention.jsonl"); g=collections.defaultdict(lambda: collections.defaultdict(list))
for x in t: g[x['config']][x['procs']].append(x['secs'])
alone={p:st.mean(g[str(p)][p]) for p in (1,2,4)}
print(" alone:",{p:round(v,3) for p,v in alone.items()}, "CV%:",{p:round(cv(g[str(p)][p]),2) for p in (1,2,4)})
for c,d in g.items():
    print(f" {c:10s} total={sum(map(int,c.split('+')))}: "+"  ".join(f"{p}-proc tool {st.mean(v):.3f}s ({st.mean(v)/alone[p]:.2f}x)" for p,v in sorted(d.items())))
