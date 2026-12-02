import time, json, tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from eventweft.api.app import create_app
from eventweft.api.context import ApiContext, Paths
from eventweft.api.labels import bare_numbers
from eventweft.config import REPO_ROOT
tmp=Path(tempfile.mkdtemp())
paths=Paths(frozen_dir=tmp/"nofrozen", validation_dir=tmp/"novalidation", runtime_dir=tmp/"rt")
# fresh clone: frozen record needed -> copy only the committed record
(tmp/"nofrozen").mkdir()
import shutil; shutil.copy(REPO_ROOT/"data/frozen/baseline_2023.json", tmp/"nofrozen/baseline_2023.json")
c=TestClient(create_app(ApiContext(paths)))
def get(u):
    t=time.time(); r=c.get(u); dt=time.time()-t
    b=bare_numbers(r.json()) if r.status_code==200 else []
    print(r.status_code, f"{dt:5.1f}s", u, "bare:",len(b), b[:3], (r.json().get("detail") if r.status_code!=200 else ""))
    return r
get("/health"); get("/incidents"); get("/incidents/faa-notam-2023-01-11"); get("/incidents/faa-notam-2023-01-11/claims"); get("/incidents/faa-notam-2023-01-11/sources"); get("/incidents/faa-notam-2023-01-11/timeline")
get("/incidents/faa-notam-2023-01-11/network?level=airport")
get("/incidents/faa-notam-2023-01-11/network/airport/JFK")
get("/incidents/faa-notam-2023-01-11/network/tail/N101")
get("/scenarios")
r=get("/validation"); 
ids=[x["record_id"] for x in r.json()["records"]]
print([x["variant"] for x in r.json()["records"]])
get("/validation/"+ids[0])
get("/validation/"+ids[0]+"/airport-hours?airport=JFK")
rec=json.load(open(REPO_ROOT/"data/frozen/baseline_2023.json"))
rid=rec["runs"][0]["outage"]["run_id"]
get("/runs/"+rid); get("/runs/"+rid+"/states")
