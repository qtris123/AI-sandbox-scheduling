import json,sys,glob,os,statistics as st
D=sys.argv[1]
names=[os.path.basename(f)[:-6] for f in sorted(glob.glob(f"{D}/*.jsonl"))]
runs={n:[json.loads(l) for l in open(f"{D}/{n}.jsonl")] for n in names}
strict=[n for n in names if n.startswith("strict_")]
def calls(n): return {(x["agent"],x["call"]):x for x in runs[n] if x["part"]=="call"}
def summ(n): return [x for x in runs[n] if x["part"]=="summary"][0]
def refs(excl=None):
    ref={}
    for n in strict:
        if n==excl: continue
        for k,x in calls(n).items(): ref[k]=max(ref.get(k,0),x["exec_s"])
    return ref
ref=refs()
def fid(n,ref,hold=False):
    c=[x for k,x in calls(n).items() if ref[k]>=1.0]
    ok=[x for x in c if x["exec_s"]+(x["held_s"] if hold else 0)<=1.10*ref[(x["agent"],x["call"])]]
    return 100*len(ok)/len(c)
def infl(n,ref):
    v=sorted(x["exec_s"]/ref[k] for k,x in calls(n).items() if ref[k]>=1.0); return st.median(v),v[int(.95*(len(v)-1))]
order=strict[:1]+[n for n in names if n.startswith("oc_")]+[n for n in names if n.startswith("tidesand")]+strict[1:]
base=summ(strict[0])["throughput_per_hr"]
print(f"reference = slowest of {len(strict)} strict runs ({', '.join(strict)}); fidelity counts calls with ref>=1 s, inflation<10%")
print(f"{'run':11s} {'calls/h':>8s} {'x strict':>8s} {'fid% (exec)':>11s} {'fid% (leave-one-out ref)':>24s} {'fid% (incl. hold)':>17s} {'med infl':>8s} {'p95 infl':>8s} {'held s':>6s} {'wall':>5s}")
for n in order:
    s=summ(n); r=refs(excl=n) if n in strict else ref
    m,p=infl(n,r); held=st.mean(x["held_s"] for x in calls(n).values())
    loo=fid(n,refs(excl=n)) if n in strict else float('nan')
    print(f"{n:11s} {s['throughput_per_hr']:8.0f} {s['throughput_per_hr']/base:8.2f} {fid(n,r):11.1f} {loo:24.1f} {fid(n,r,hold=True):17.1f} {m:8.3f} {p:8.3f} {held:6.2f} {s['wall_s']:5.0f}")
