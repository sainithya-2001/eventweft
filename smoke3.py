import time, json, tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from eventweft.api.app import create_app
from eventweft.api.context import ApiContext, Paths
from eventweft.api.labels import bare_numbers
tmp=Path(tempfile.mkdtemp())
c=TestClient(create_app(ApiContext(Paths(runtime_dir=tmp/"rt"))))
sc=c.get("/scenarios").json(); print([ (s["id"],s["source"]) for s in sc][-2:])
t=time.time(); r=c.post("/scenarios/live-s-no-outage/runs"); print(r.status_code, round(time.time()-t,1), bare_numbers(r.json())[:3]); base=r.json()["id"]
t=time.time(); r=c.post("/scenarios/live-s-outage/runs"); print(r.status_code, round(time.time()-t,1)); out=r.json()["id"]
print(json.dumps(r.json(),indent=1)[:1800])
fz=json.load(open("../data/frozen/baseline_2023.json"))["runs"][0]
print(c.post("/scenarios/%s/runs"%fz["outage"]["scenario_id"]).json())
t=time.time(); r=c.post("/validation",json={"outage_run_id":out,"no_outage_run_id":base}); print(r.status_code, round(time.time()-t,1), r.json().get("detail"), bare_numbers(r.json())[:3])
v=r.json(); print(v["variant"], v["detail"], v["positions"]["included"]["headline"]["total_excess_departure_delay_minutes"]["M"])
t=time.time(); r=c.post("/validation",json={"outage_run_id":fz["outage"]["run_id"],"no_outage_run_id":fz["no_outage"]["run_id"]}); print(r.status_code, round(time.time()-t,1), r.json().get("variant"), r.json().get("results_sha256"))
print(c.get("/validation").json()["records"][-1]["variant"], len(c.get("/validation").json()["records"]))
print(c.post("/validation",json={"outage_run_id":base,"no_outage_run_id":out}).json())
