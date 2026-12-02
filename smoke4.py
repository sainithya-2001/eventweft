import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from eventweft.api.app import create_app
from eventweft.api.context import ApiContext, Paths
from eventweft.runs.triggers import installed_triggers
tmp=Path(tempfile.mkdtemp())
ctx=ApiContext(Paths(runtime_dir=tmp/"rt", database_url="postgresql+psycopg://postgres@127.0.0.1:62225/postgres"))
c=TestClient(create_app(ctx))
print([s["id"] for s in c.get("/scenarios").json()][-2:])
print(installed_triggers(ctx.engine))
r=c.post("/scenarios/live-s-outage/runs"); print(r.status_code, r.json()["scenario"])
# a second app instance on the same database: scenarios already exist
c2=TestClient(create_app(ApiContext(Paths(runtime_dir=tmp/"rt2", database_url="postgresql+psycopg://postgres@127.0.0.1:62225/postgres"))))
print(len(c2.get("/scenarios").json()))
