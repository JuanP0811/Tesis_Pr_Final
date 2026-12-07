import json, os, re, hashlib, collections, statistics as st, urllib.request, urllib.parse
from datetime import datetime, timezone
R="C:/rca_runs/export_propios_v4"; V2="C:/rca_runs/export_propios_v2"; OLD="agentes_v2_luna/fixtures_reales"
cases=sorted(c for c in os.listdir(R) if c.startswith("case-"))
J=lambda c,n,root=R: json.load(open(f"{root}/{c}/{n}",encoding="utf-8"))
def ts(s): return datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()
def L(c,root=R): return [json.loads(l) for l in open(f"{root}/{c}/logs.jsonl",encoding="utf-8") if l.strip()]
cands=J(cases[0],"manifest.json")["parameters"]["candidates_effective"]
out={}
print("## 1 integridad")
bad=[]; diff=collections.Counter()
for c in cases:
    m=J(c,"manifest.json")
    for n,r in m["files"].items():
        b=open(f"{R}/{c}/{n}","rb").read()
        if hashlib.sha256(b).hexdigest()!=r["sha256"] or len(b)!=r.get("bytes",len(b)): bad.append((c,n))
    for n in os.listdir(f"{R}/{c}"):
        if not os.path.exists(f"{V2}/{c}/{n}") or open(f"{V2}/{c}/{n}","rb").read()!=open(f"{R}/{c}/{n}","rb").read(): diff[n]+=1
    a=J(c,"metrics.json",V2); b=J(c,"metrics.json")
    for k in set(a)|set(b):
        if a.get(k)!=b.get(k): diff["metrics:"+k]+=1
    assert m["candidates" if False else "case_id"]==c
print("casos",len(cases),"hashes/bytes malos",bad,"cambios vs v2",dict(diff))
print("exporter",collections.Counter(J(c,"manifest.json")["exporter"]["version"] for c in cases))
print("truncados",[c for c in cases if J(c,"manifest.json")["any_truncated"]])

print("## 2 ventanas y limpieza")
rows=[]
for c in cases:
    m=J(c,"manifest.json"); t=m["times"]; p=m["parameters"]
    rows.append((ts(t["start"]),ts(t["t_inject"]),ts(t["end"]),c,p.get("other_intervals"),p.get("other_injections"),m["ventana_limpia"],t["export_finished_at"]))
print("pre/post",collections.Counter((int(r[1]-r[0]),int(r[2]-r[1])) for r in rows))
print("casos con other_intervals no vacío:",sum(bool(r[4]) for r in rows),"| ventana_limpia:",collections.Counter(r[6] for r in rows))
rows.sort()
gaps=[(rows[i][3],rows[i-1][3],rows[i][0]-rows[i-1][2]) for i in range(1,len(rows))]
print("huecos entre fin del caso anterior (cronológico) e inicio PRE (s): min",min(g[2] for g in gaps),"solapes:",[g for g in gaps if g[2]<0])
print("menores de 240s:",[(g[0],g[1],int(g[2])) for g in gaps if g[2]<240])

print("## 3 logs vs Loki")
try:
    def q(expr,t): 
        u="http://localhost:3100/loki/api/v1/query?"+urllib.parse.urlencode({"query":expr,"time":t})
        return json.load(urllib.request.urlopen(u,timeout=90))["data"]["result"]
    dif=[]; n=0
    for c in cases:
        t=J(c,"manifest.json")["times"]
        got=collections.Counter((r["service"],r["phase"]) for r in L(c))
        for ph,a,b in (("PRE",t["start"],t["t_inject"]),("POST",t["t_inject"],t["end"])):
            loki=collections.Counter()
            for x in q('sum by (pod) (count_over_time({namespace="online-boutique", container="server"}[%ds]))'%int(ts(b)-ts(a)),int(ts(b))):
                mm=re.fullmatch(r"(.+?)-[a-z0-9]+-[a-z0-9]{5}",x["metric"]["pod"])
                if mm and mm[1] in cands: loki[mm[1]]+=int(x["value"][1])
            for s in cands:
                n+=1
                if abs(loki[s]-got[(s,ph)])>max(3,0.01*loki[s]) or (loki[s]>0)!=(got[(s,ph)]>0): dif.append((c,s,ph,loki[s],got[(s,ph)]))
    print("celdas comparadas",n,"discrepancias",len(dif),dif[:20])
except Exception as e: print("Loki no disponible",e)
tot=[len(L(c)) for c in cases]; print("líneas por caso",min(tot),int(st.median(tot)),max(tot))
oldtot=[len(L(c,OLD)) for c in cases]; print("antiguos",min(oldtot),int(st.median(oldtot)),max(oldtot))
Z={r:collections.Counter() for r in (R,OLD)}
for r in (R,OLD):
    for c in cases:
        for s,v in J(c,"metrics.json",r)["log_volume"].items():
            for ph in ("PRE","POST"): Z[r][s]+=v[ph]["lines"]==0
for s in cands: print(f"  {s:22s} fases sin logs: nuevo {Z[R][s]:2d}/58  antiguo {Z[OLD][s]:2d}/58")
bad=[]
for c in cases:
    lv=J(c,"metrics.json")["log_volume"]; got=collections.Counter((r["service"],r["phase"]) for r in L(c))
    t=J(c,"manifest.json")["times"]
    for s in cands:
        for ph in ("PRE","POST"):
            if lv[s][ph]["lines"]!=got[(s,ph)]: bad.append((c,s,ph))
    for r in L(c):
        x=ts(r["ts"][:19]+"+00:00") if len(r["ts"])>19 else ts(r["ts"])
        if (r["phase"]=="PRE") != (x<ts(t["t_inject"])) and abs(x-ts(t["t_inject"]))>1: bad.append((c,"fase",r["ts"])); break
print("log_volume vs archivo / fase mal asignada:",bad[:5],len(bad))

print("## 4 métricas")
def series(root,c):
    d={}
    m=J(c,"metrics.json",root); w=m["window"]; ti=ts(w["t_inject"])
    for s,v in m["services"].items():
        for k,lst in v["series"].items():
            pre=[p[1] for e in lst for p in e["points"] if p[0]<ti and p[1] is not None]
            post=[p[1] for e in lst for p in e["points"] if p[0]>=ti and p[1] is not None]
            d[(s,k)]=(pre,post)
    return d
keys=set(); S={}
for c in cases: S[c]=series(R,c); keys|=set(S[c])
names=sorted({k for _,k in keys}); print("series:",names)
for k in names:
    for s in cands:
        full=sum(1 for c in cases if len(S[c].get((s,k),([],[]))[0])>=16 and len(S[c].get((s,k),([],[]))[1])>=16)
        empty=sum(1 for c in cases if not any(S[c].get((s,k),([],[]))))
        if full<29: print(f"  {k:28s} {s:22s} completas {full:2d}/29 vacías {empty:2d}")
O={c:series(OLD,c) for c in cases}
for k in names:
    f=lambda D: sum(1 for c in cases for s in cands if len(D[c].get((s,k),([],[]))[0])>=16 and len(D[c].get((s,k),([],[]))[1])>=16)
    print(f"  cobertura {k:28s} nuevo {f(S):3d}/290 antiguo {f(O):3d}/290")

print("## 5 trazas")
tr=collections.defaultdict(list); flags=collections.Counter()
for c in cases:
    t=J(c,"traces_agg.json"); m=J(c,"manifest.json")
    flags[(t["available"],t["partial"],t["reliable"])]+=1
    if m["jaeger_state"].get("restarted_during_export"): flags["jaeger reinicio"]+=1
    if any(v["truncated"] for v in m["truncation"].get("jaeger",{}).values()): flags["jaeger truncado"]+=1
    pre=sum(e["PRE"]["count"] for e in t["edges"] if e.get("PRE") and "Health" not in e["operation"]); post=sum(e["POST"]["count"] for e in t["edges"] if e.get("POST") and "Health" not in e["operation"])
    tr["pre"].append((pre,c)); tr["post"].append((post,c)); tr["u"].append((t["unique_traces"],c))
    for s,v in t["service_trace_status"].items(): flags[(s,v["status"])]+=1
for k,v in flags.items(): print(" ",k,v)
for k,v in tr.items():
    x=sorted(v); print(" ",k,"min",x[:3],"mediana",x[14][0],"max",x[-1][0])
oc=sorted(J(c,"traces_agg.json",OLD)["unique_traces"] for c in cases); print("  antiguos unique_traces",oc[0],oc[14],oc[-1])

print("## 6 salud en PRE (contaminación residual)")
vals=collections.defaultdict(dict)
for c in cases:
    for (s,k),(pre,post) in S[c].items():
        if s in cands and pre: vals[(s,k)][c]=st.median(pre)
    for e in J(c,"traces_agg.json")["edges"]:
        if e.get("PRE") and e["PRE"]["count"]>=20 and "Health" not in e["operation"]:
            vals[(e["source"]+">"+e["target"]+" "+e["operation"].split("/")[-1],"p50_ms")][c]=e["PRE"]["p50_ms"]
            vals[(e["source"]+">"+e["target"]+" "+e["operation"].split("/")[-1],"err")][c]=e["PRE"]["error_count"]/e["PRE"]["count"]
outl=collections.defaultdict(list)
for key,d in vals.items():
    med=st.median(d.values())
    for c,v in d.items():
        k=key[1]
        if (k=="p50_ms" and v>3*med and v-med>5) or (k=="err" and v>med+0.05) or ("cpu" in k and "throttl" not in k and v>3*med and v-med>0.02) or ("memory" in k and med>0 and v>1.8*med) or ("throttl" in k and v>med+0.2):
            outl[c].append((key[0],k,round(v,4),round(med,4)))
for c in cases:
    if outl[c]: print(" ",c,len(outl[c]),outl[c][:4])
print("  casos con PRE atípico:",sum(bool(outl[c]) for c in cases))

print("## 7 kubernetes")
created=collections.Counter(); one=[]; rs=[]; ev=collections.Counter(); nev=[]
for c in cases:
    k=J(c,"k8s_state.json"); t=J(c,"manifest.json")["times"]; a,b=ts(t["start"]),ts(t["end"])
    new=[p["service"] for p in k["pods"] if p["service"] in cands and a<=ts(p["created"])<=b]
    after=[p["service"] for p in k["pods"] if p["service"] in cands and ts(p["created"])>b]
    rst=[p["service"] for p in k["pods"] if p["service"] in cands and any(x["restart_count"]>0 for x in p["containers"])]
    created[(len(set(new)),len(set(after)))]+=1; rs.append((c,len(rst)))
    nev.append(len(k["events_grouped"]))
    for e in k["events_grouped"]: ev[e["reason"]]+=1
    mt=J(c,"metrics.json")["services"]
    multi=[s for s in cands if len(mt[s]["pods"])>1]
    one.append((c,len(set(new)),len(set(after)),len(multi),len(set(rst))))
print("  (servicios con pod creado en la ventana, creados después):",dict(created))
for r in one: 
    if any(r[1:]): print("  ",r[0],"creado_en_ventana",r[1],"creado_despues",r[2],"varios_pods_en_metricas",r[3],"con_reinicios",r[4])
print("  grupos de eventos por caso",nev); print("  razones",dict(ev))

print("## 8 fugas de texto en lo que ve el agente")
pat=re.compile(r"chaos|stresschaos|networkchaos|inject|inyec|stress-ng|stressng|fault",re.I)
for fn in ("logs.jsonl","metrics.json","k8s_state.json","traces_agg.json","missing_signals.json","ip_to_service.json"):
    h=collections.Counter()
    for c in cases:
        for mm in pat.findall(open(f"{R}/{c}/{fn}",encoding="utf-8").read()): h[mm.lower()]+=1
    if h: print(" ",fn,dict(h))
ms=collections.Counter((x["source"],x["service"],x["signal"],x["reason"]) for c in cases for x in J(c,"missing_signals.json")["missing"])
for k,v in sorted(ms.items(),key=lambda z:-z[1]): print("  missing",k,v)
