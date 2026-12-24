from urllib.parse import urlparse,parse_qs
import pytest
from fastapi.testclient import TestClient
from issuepilot.main import app,cfg
from issuepilot import github

@pytest.fixture
def client(monkeypatch):
    assert cfg.client_id=="test","Use isolated test settings"
    async def fake(path,token="",method="GET",body=None,**params):
        repo=dict(id=70,full_name="org/demo",default_branch="main",size=10)
        if path=="oauth":return dict(access_token="restricted")
        if path=="/user":return dict(id=42,login="pilot")
        if path=="/user/installations":return dict(installations=[dict(id=12,app_id=cfg.app_id,account=dict(login="org"))])
        if path=="/user/installations/12/repositories":return dict(repositories=[repo])
        if path=="/repos/org/demo":return repo
        if path=="/repos/org/demo/issues":return [dict(number=7,title="Crash on login",body="Expected to sign in",state="open",labels=[],comments=1),dict(pull_request={})]
        if path.endswith("/comments"):return [dict(body="repro",created_at=None,updated_at=None)]
        raise github.HTTPException(404)
    monkeypatch.setattr(github,"request",fake)
    with TestClient(app,base_url=cfg.origin,follow_redirects=False) as c:
        r=c.get("/auth/github/login")
        state=parse_qs(urlparse(r.headers["location"]).query)["state"][0]
        url="/auth/github/callback?code=abc&state="
        assert c.get(url+"x"*40).status_code==400
        assert c.get(url+state).status_code==303
        assert c.get(url+state).status_code==400
        assert c.get("/api/installations").json()[0]["id"]==12
        assert c.get("/api/repositories?installation_id=12").json()[0]["id"]==70
        assert c.post("/auth/logout").status_code==403
        c.headers.update({"Origin":cfg.origin,"X-CSRF-Token":c.get("/api/me").json()["csrf"]})
        yield c
        from issuepilot.db import engine
        c.portal.call(engine.dispose)

def test_access(client):
    assert client.get("/health").status_code==200
    assert client.get("/api/repositories/71").status_code==404
    assert client.get("/api/repositories?installation_id=99").status_code==404
    items=client.get("/api/issues/org/demo?comments=true").json()
    assert len(items)==1 and items[0]["discussion"][0]["body"]=="repro"
    assert "restricted" not in client.get("/api/me").text
    assert client.post("/auth/logout").status_code==200
    assert client.get("/api/me").status_code==401

def test_analysis(client):
    url="/api/analysis/org/demo"
    assert client.post(url).json()["total"]==1
    assert client.post(url).json()["changed"]==0
    assert client.get("/api/analysis/issues/7?repository_id=70").json()["estimate"]["category"]=="Bug"

def test_index(client,monkeypatch):
    from issuepilot import index,worker
    async def token(*a):return "test"
    monkeypatch.setattr(index,"installation_token",token)
    monkeypatch.setattr(index,"acquire",lambda *a:("abc",{"login.py":"def login():\n    # Crash on login\n    pass","export.py":"def export_csv(): pass","theme.ts":"function darkMode() {}"}))
    assert client.post("/api/repositories/70/index").status_code==202
    assert client.portal.call(worker.work)
    assert client.get("/api/repositories/70/jobs").json()[0]["status"]=="complete"
    for q,path in [("Crash on login","login.py"),("export csv","export.py"),("dark mode","theme.ts")]:
        assert client.get("/api/repositories/70/search",params={"q":q}).json()[0]["path"]==path
    client.post("/api/analysis/org/demo")
    run=client.post("/api/planner/7?repository_id=70").json()
    assert run["status"]=="pending" and len(run["trace"])==7
    assert run["result"]["affected_files"]==["login.py"]
    prefix="/api/planner/runs/"+run["id"]
    assert client.post(prefix+"/approve?repository_id=70").json()["status"]=="approved"
    assert client.post(prefix+"/reject?repository_id=70").status_code==409
    from issuepilot import coding
    async def generate(*args):
        return coding.Edits(files={"login.py":"def login():\n    return True\n"},summary="test",risks=[])
    async def sandbox(files,suite):return dict(exit_code=0)
    monkeypatch.setattr(coding,"generate",generate)
    monkeypatch.setattr(coding,"sandbox",sandbox)
    def action(a):return client.post("/api/coding/"+run["id"]+"/"+a+"?repository_id=70")
    assert action("start").status_code==200
    assert action("approve").status_code==409
    assert client.portal.call(worker.work)
    assert action("create-draft-pr").status_code==409
    assert action("approve").json()["report"]["added"]==1
    assert action("cancel").status_code==200
    assert action("create-draft-pr").status_code==409

def test_execution_guards(monkeypatch):
    import asyncio
    from issuepilot import coding
    for path in ["../x.py",".github/workflows/a.py","hook.sh","/file.py","a/.git/b.py"]:
        with pytest.raises(ValueError):coding.validate({path:"original"},{path:"new"},[path])
    monkeypatch.delenv("ENABLE_SANDBOX",raising=False)
    with pytest.raises(RuntimeError):asyncio.run(coding.sandbox({},"unittest"))
