import json,collections
from datetime import datetime
R="C:/rca_runs/export_propios_v4"
J=lambda c,n: json.load(open(f"{R}/{c}/{n}",encoding="utf-8"))
T=lambda s: datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()
print("reinicios: caso | servicio restart_count, delta restarts_total en ventana, fin del último estado respecto de inicio PRE (s) | pod creado en ventana")
for i in range(2001,2030):
    c=f"case-{i}"; k=J(c,"k8s_state.json"); m=J(c,"metrics.json"); t=J(c,"manifest.json")["times"]; a,x=T(t["start"]),T(t["t_inject"])
    for p in k["pods"]:
        if p["service"] not in m["services"]: continue
        for ct in p["containers"]:
            if ct["restart_count"]>0:
                s=m["services"][p["service"]]["series"]["restarts_total"]
                d=[(round(e["points"][0][1]),round(e["points"][-1][1])) for e in s]
                lt=ct.get("last_terminated") or {}
                fin=lt.get("finished_at") or lt.get("finishedAt")
                print(c,"|",p["service"][:12],ct["restart_count"],"series",d,"último fin",int(T(fin)-a) if fin else lt, "| nuevo" if a<=T(p["created"]) else "")
print("eventos de rollout respecto de t_inject (s):")
for i in (2002,2004,2009,2011,2013,2014,2016):
    c=f"case-{i}"; t=J(c,"manifest.json")["times"]; x=T(t["t_inject"])
    ev=[e for e in J(c,"k8s_state.json")["events_grouped"] if e["reason"] in("ScalingReplicaSet","Killing","SuccessfulCreate")]
    print(c,[(e["reason"][:7],e["service"][:6],int(T(e["first"])-x),int(T(e["last"])-x)) for e in ev])
