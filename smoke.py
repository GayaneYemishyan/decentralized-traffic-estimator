import sys, json, threading, tempfile, urllib.request, urllib.error, os
os.environ["CONTRACTS_DIR"]="contracts"
sys.path.insert(0,"orchestration")
from datetime import datetime, timezone
from pathlib import Path
from src import serializer as s
from src.ledger import Ledger
from src.microservice import Microservice, ServiceConfig
from src.status_api import StatusServer
from src.triggers import TriggerConfig

class Inf:
    def local_state(self,m):
        o=m["lanes"][0]["avg_occupancy"]
        return {"schema_version":"0.2.0","node_id":m["node_id"],"seq":m["seq"],"timestamp":m["interval_end"],"state":"congested" if o>=.7 else "free","congestion_score":o,"confidence":.9,"scope":"local","contributing_peers":[]}
    def regional_state(self,m,l,p,*,now): return {**l,"scope":"regional"}
m=json.loads(Path("/mnt/project/metrics_example.json").read_text())
with tempfile.TemporaryDirectory() as t, Ledger(Path(t)/"l.db") as led:
    svc=Microservice(ServiceConfig(ledger_path="x",node_id="node-t",trigger=TriggerConfig(enter_consecutive=1,exit_consecutive=1,cooldown_s=0)),bridge=None,ledger=led,inference=Inf(),handlers=[])
    svc.resolve_identity()
    for i,o in enumerate([.1,.2,.95]):
        m["seq"]=i; m["lanes"][0]["avg_occupancy"]=o; svc.handle_metrics(m)
    srv=StatusServer(svc,led,port=0,ui_dir="orchestration/ui").start()
    base=f"http://127.0.0.1:{srv.port}"
    st=json.load(urllib.request.urlopen(base+"/api/status"))
    print(st["alert"],st["vehicles"],len(st["history"]),st["ledger"]["entries"],st["node"]["source"])
    print(json.load(urllib.request.urlopen(base+"/api/verify")))
    r=urllib.request.urlopen(base+"/"); print(r.status, r.headers["Content-Security-Policy"][:30])
    for m_,u in (("POST","/api/status"),("GET","/../etc/passwd"),("GET","/nope")):
        try: urllib.request.urlopen(urllib.request.Request(base+u,method=m_,data=b"x" if m_=="POST" else None))
        except urllib.error.HTTPError as e: print(m_,u,e.code)
    srv.stop()
