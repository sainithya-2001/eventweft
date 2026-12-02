import time, json, tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from eventweft.api.app import create_app
from eventweft.api.context import ApiContext, Paths
from eventweft.api.labels import bare_numbers
tmp=Path(tempfile.mkdtemp())
ctx=ApiContext(Paths(runtime_dir=tmp/"rt"))
c=TestClient(create_app(ctx))
def get(u):
    t=time.time(); r=c.get(u); dt=time.time()-t
    b=bare_numbers(r.json()) if r.status_code==200 else []
    print(r.status_code, f"{dt:5.1f}s", len(r.content), u, "bare:",len(b), b[:3], (r.json().get("detail") if r.status_code!=200 else ""))
    return r
a=get("/incidents/faa-notam-2023-01-11/network/airport/JFK").json()
tail=next(f["tail"] for f in a["departures"] if f["tail"])
r=get("/incidents/faa-notam-2023-01-11/network/tail/"+tail)
print(json.dumps(r.json()["chain"][0],indent=1)[:1500])
recs=get("/validation").json()["records"]
rid=recs[0]["record_id"]
d=get("/validation/"+rid).json()
print(d["detail"], list(d.keys()))
get("/validation/"+rid+"/airport-hours?airport=JFK")
frozen=json.load(open("../data/frozen/baseline_2023.json"))
run=frozen["runs"][0]["outage"]["run_id"]
get("/runs/"+run); get("/runs/"+run+"/states?airport=JFK")
