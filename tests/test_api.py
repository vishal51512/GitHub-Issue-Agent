from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from issuepilot import github
from issuepilot.main import app, cfg, limits


@pytest.fixture
def client(monkeypatch):
    limits.clear()  # Each test starts with an independent client quota.
    assert cfg.client_id == "test", "Use isolated test settings"

    async def fake(path, token="", method="GET", body=None, **params):
        repo = dict(id=70, full_name="org/demo", default_branch="main", size=10)
        if path == "oauth":
            return dict(access_token="restricted")
        if path == "/user":
            return dict(id=42, login="pilot")
        if path == "/user/installations":
            return dict(
                installations=[
                    dict(id=12, app_id=cfg.app_id, account=dict(login="org"))
                ]
            )
        if path == "/user/installations/12/repositories":
            return dict(repositories=[repo])
        if path == "/repos/org/demo":
            return repo
        if path == "/repos/org/demo/issues":
            return [
                dict(
                    number=7,
                    title="Crash on login",
                    body="Expected to sign in",
                    state="open",
                    labels=[],
                    comments=1,
                ),
                dict(pull_request={}),
            ]
        if path.endswith("/comments"):
            return [dict(body="repro", created_at=None, updated_at=None)]
        raise github.HTTPException(404)

    monkeypatch.setattr(github, "request", fake)
    with TestClient(app, base_url=cfg.origin, follow_redirects=False) as c:
        r = c.get("/auth/github/login")
        state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
        url = "/auth/github/callback?code=abc&state="
        assert c.get(url + "x" * 40).status_code == 400
        assert c.get(url + state).status_code == 303
        assert c.get(url + state).status_code == 400
        assert c.get("/api/installations").json()[0]["id"] == 12
        assert c.get("/api/repositories?installation_id=12").json()[0]["id"] == 70
        assert c.post("/auth/logout").status_code == 403
        c.headers.update(
            {"Origin": cfg.origin, "X-CSRF-Token": c.get("/api/me").json()["csrf"]}
        )
        yield c
        from issuepilot.db import engine

        c.portal.call(engine.dispose)


def test_access(client):
    assert client.get("/health").status_code == 200
    assert client.get("/api/repositories/71").status_code == 404
    assert client.get("/api/repositories?installation_id=99").status_code == 404
    items = client.get("/api/issues/org/demo?comments=true").json()
    assert len(items) == 1 and items[0]["discussion"][0]["body"] == "repro"
    assert "restricted" not in client.get("/api/me").text
    assert client.post("/auth/logout").status_code == 200
    assert client.get("/api/me").status_code == 401


def test_analysis(client):
    url = "/api/analysis/org/demo"
    assert client.post(url).json()["total"] == 1
    assert client.post(url).json()["changed"] == 0
    assert (
        client.get("/api/analysis/issues/7?repository_id=70").json()["estimate"][
            "category"
        ]
        == "Bug"
    )


def test_index(client, monkeypatch):
    from issuepilot import index, worker

    async def token(*a):
        return "test"

    monkeypatch.setattr(index, "installation_token", token)
    monkeypatch.setattr(
        index,
        "acquire",
        lambda *a: (
            "abc",
            {
                "login.py": "def login():\n    # Crash on login\n    pass",
                "export.py": "def export_csv(): pass",
                "theme.ts": "function darkMode() {}",
            },
        ),
    )
    assert client.post("/api/repositories/70/index").status_code == 202
    assert client.portal.call(worker.work)
    assert client.get("/api/repositories/70/jobs").json()[0]["status"] == "complete"
    for q, path in [
        ("Crash on login", "login.py"),
        ("export csv", "export.py"),
        ("dark mode", "theme.ts"),
    ]:
        assert (
            client.get("/api/repositories/70/search", params={"q": q}).json()[0]["path"]
            == path
        )
    client.post("/api/analysis/org/demo")
    run = client.post("/api/planner/7?repository_id=70").json()
    assert run["status"] == "pending" and len(run["trace"]) == 7
    assert run["result"]["affected_files"] == ["login.py"]
    prefix = "/api/planner/runs/" + run["id"]
    assert (
        client.post(prefix + "/approve?repository_id=70").json()["status"] == "approved"
    )
    assert client.post(prefix + "/reject?repository_id=70").status_code == 409
    from issuepilot import coding

    async def generate(*args):
        return coding.Edits(
            files={"login.py": "def login():\n    return True\n"},
            summary="test",
            risks=[],
        )

    async def sandbox(files, suite):
        return dict(exit_code=0)

    monkeypatch.setattr(coding, "generate", generate)
    monkeypatch.setattr(coding, "sandbox", sandbox)

    def action(a):
        return client.post("/api/coding/" + run["id"] + "/" + a + "?repository_id=70")

    monkeypatch.delenv("ENABLE_CODING", raising=False)
    assert action("start").status_code == 403
    monkeypatch.setenv("ENABLE_CODING", "yes")
    assert action("start").status_code == 200
    assert action("approve").status_code == 409
    assert client.portal.call(worker.work)
    assert action("create-draft-pr").status_code == 409
    assert action("approve").json()["report"]["added"] == 1
    assert action("cancel").status_code == 200
    assert action("create-draft-pr").status_code == 409


def test_execution_guards(monkeypatch):
    import asyncio

    from issuepilot import coding

    for path in [
        "../x.py",
        ".github/workflows/a.py",
        "hook.sh",
        "/file.py",
        "a/.git/b.py",
    ]:
        with pytest.raises(ValueError):
            coding.validate({path: "original"}, {path: "new"}, [path])
    monkeypatch.delenv("ENABLE_SANDBOX", raising=False)
    with pytest.raises(RuntimeError):
        asyncio.run(coding.sandbox({}, "unittest"))


def test_isolation_and_deletion(client, monkeypatch):
    from issuepilot.db import (
        GitHubAccount,
        IssueAnalysis,
        Repository,
        Session,
        User,
        cipher,
        save,
    )

    async def seed():
        async with Session.begin() as db:
            await save(db, User, id=500, login="other")
            await save(db, GitHubAccount, uid=500, token=cipher.encrypt(b"other"))
            await save(
                db, Repository, uid=500, id=99, name="org/private", installation=20
            )
            await save(
                db, IssueAnalysis, uid=500, repo=70, key="555", data={"secret": "other"}
            )
            assert (await db.get(GitHubAccount, 42)).token != b"restricted"

    client.portal.call(seed)
    assert client.get("/api/repositories/99").status_code == 404
    assert client.get("/api/analysis/issues/555?repository_id=70").status_code == 404
    assert client.delete("/api/me").status_code == 200
    assert client.get("/api/me").status_code == 401

    async def verify():
        async with Session() as db:
            assert await db.get(User, 500)
            assert not await db.get(Repository, (42, 70))

    client.portal.call(verify)


def test_revoked(client, monkeypatch):
    original = github.request

    async def revoked(path, *a, **kw):
        if path.startswith("/user/installations/"):
            return {"repositories": []}
        return await original(path, *a, **kw)

    monkeypatch.setattr(github, "request", revoked)
    assert client.get("/api/repositories/70").status_code == 404


def test_jwt_and_renewal(monkeypatch):
    import asyncio

    import jwt
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    pub = load_pem_private_key(cfg.private_key_file.read_bytes(), None).public_key()
    calls = []

    async def fake(path, token, method, body):
        claims = jwt.decode(token, pub, algorithms=["RS256"])
        assert claims["exp"] - claims["iat"] < 600
        assert (
            body["repository_ids"] == [70] and body["permissions"]["contents"] == "read"
        )
        calls.append(path)
        return {"token": "token" + str(len(calls))}

    monkeypatch.setattr(github, "request", fake)
    assert asyncio.run(github.installation_token(12, 70)) != asyncio.run(
        github.installation_token(12, 70)
    )


@pytest.mark.parametrize("provider", ["gemini", "groq"])
def test_provider(provider, monkeypatch):
    import asyncio

    import httpx

    from issuepilot import intelligence as ai
    from issuepilot.planning import Checks

    monkeypatch.setenv("PROVIDER", provider)
    monkeypatch.setenv(provider.upper() + "_KEY", "fake")
    monkeypatch.setenv(provider.upper() + "_MODEL", "mock")

    async def post(self, url, headers, json):
        assert "untrusted" in json["messages"][0]["content"]
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [{"message": {"content": '{"test_cases":["case"]}'}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    usage = []
    assert asyncio.run(ai.generate(Checks, "test", {}, usage)).test_cases == ["case"]
    assert usage[0]["tokens"] == 7


def test_publication_contract(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from fastapi import HTTPException

    from issuepilot import coding

    store = SimpleNamespace(
        repo=SimpleNamespace(name="acme/demo", id=70, installation=12), token="user"
    )
    calls = []

    async def token(*args, **kwargs):
        assert kwargs["write"]
        return "installation"

    async def fake(path, auth, method="GET", body=None):
        if path == "/repos/acme/demo":
            assert auth == "user"
            return {"permissions": {"push": True}, "default_branch": "main"}
        if path.endswith("/commits/main"):
            return {"sha": "base", "commit": {"tree": {"sha": "root"}}}
        assert auth == "installation" and method == "POST"
        calls.append((path, body))
        if path.endswith("/pulls"):
            assert body["draft"] and body["head"] == "issuepilot/run"
            return {"html_url": "https://github.com/acme/demo/pull/1"}
        return {"sha": "new"}

    monkeypatch.setattr(github, "request", fake)
    monkeypatch.setattr(github, "installation_token", token)
    run = dict(id="run", commit="stale", number=7, files={"demo.py": "x = 1"})
    with pytest.raises(HTTPException):
        asyncio.run(coding.publish(store, run))
    assert not calls
    assert asyncio.run(coding.publish(store, dict(run, commit="base"))).endswith(
        "/pull/1"
    )
    assert len(calls) == 4 and calls[2][1]["ref"] == "refs/heads/issuepilot/run"


def test_sandbox_arguments(monkeypatch):
    import asyncio

    from issuepilot import coding

    calls = []

    async def docker(*args, **kwargs):
        calls.append(args)
        if args[0] == "info":
            return 0, "systemd", ""
        return 1, "", "failure"

    monkeypatch.setattr(coding, "docker", docker)
    monkeypatch.setenv("ENABLE_SANDBOX", "yes")
    result = asyncio.run(coding.sandbox({"demo.py": "pass"}, "pytest"))
    assert result["exit_code"] == 1
    assert {
        "--network=none",
        "--read-only",
        "--memory=512m",
        "--cpus=1",
        "--cap-drop=ALL",
    } <= set(calls[1])
    assert calls[-1][0] == "rm"


def test_github_quota(monkeypatch):
    import asyncio

    import httpx
    from fastapi import HTTPException

    async def rate_limited(*args, **kwargs):
        return httpx.Response(403, headers={"Retry-After": "17"})

    monkeypatch.setattr(httpx.AsyncClient, "request", rate_limited)
    with pytest.raises(HTTPException) as error:
        asyncio.run(github.request("/user"))
    assert error.value.status_code == 429
    assert error.value.headers["Retry-After"] == "17"


def test_redis_quota(client, monkeypatch):
    import os
    import time

    from redis.asyncio import Redis

    from issuepilot import main

    url = os.getenv("TEST_REDIS_URL")
    if not url:
        pytest.skip("Use an isolated TEST_REDIS_URL to exercise Redis limits")
    redis = Redis.from_url(url)
    key = f"usage:42:{int(time.time() // 86400)}"
    monkeypatch.setattr(main, "redis", redis)
    monkeypatch.setenv("DAILY_UNITS", "1")
    try:
        assert client.get("/api/me").status_code == 200
        response = client.get("/api/me")
        assert response.status_code == 429
        assert int(response.headers["retry-after"]) > 0
        assert client.post("/auth/logout").status_code == 200
    finally:
        client.portal.call(redis.delete, key)
        client.portal.call(redis.aclose)


def test_unconfigured_github(client, monkeypatch):
    monkeypatch.setattr(cfg, "app_id", None)
    assert client.get("/api/health").json() == {"status": "ok", "github_ready": False}
    assert client.get("/auth/github/login").status_code == 503
    assert client.get("/api/me").status_code == 503


def test_review_and_patch(client, monkeypatch, tmp_path):
    import base64
    import subprocess

    from issuepilot import review

    old = github.request
    sha = "a" * 40
    pr = dict(
        number=8,
        title="Fix",
        state="open",
        draft=False,
        changed_files=2,
        html_url="https://github.com/org/demo/pull/8",
        head=dict(sha=sha, ref="fix"),
        base=dict(sha="b" * 40, ref="main"),
    )
    source = b"def check(x):\n    if x == None:  \n        return True"

    async def fake(path, token="", method="GET", body=None, **params):
        assert method == "GET"
        if path.endswith("/pulls"):
            assert params["state"] == "open"
            return [pr]
        if path.endswith("/pulls/8"):
            return pr
        if path.endswith("/pulls/8/files"):
            return [
                dict(
                    filename="app.py",
                    status="modified",
                    additions=1,
                    deletions=1,
                    patch="@@ -1,3 +1,3 @@\n def check(x):\n-    breakpoint()\n+    if x == None:  \n         return True",
                ),
                dict(
                    filename="secrets.py",
                    status="added",
                    additions=1,
                    deletions=0,
                    patch="@@ -0,0 +1 @@\n+breakpoint()",
                ),
            ]
        if path.endswith("/commits/main"):
            return dict(sha=sha)
        if path.endswith("/git/trees/" + sha):
            return dict(
                tree=[
                    dict(path=p, type="blob", mode=m, size=32, sha="blob")
                    for p, m in [
                        ("app.py", "100644"),
                        ("secrets.py", "100644"),
                        ("link.py", "120000"),
                    ]
                ]
            )
        if path.endswith("/git/blobs/blob"):
            return dict(content=base64.b64encode(source).decode())
        return await old(path, token, method, body, **params)

    monkeypatch.setattr(github, "request", fake)
    base = "/api/repositories/70"
    assert client.get("/api/repositories/71/pulls").status_code == 404
    assert client.get(base + "/pulls").json()[0]["number"] == 8
    url = base + "/pulls/8/review"
    report = client.post(url).json()
    assert report["partial"]
    assert [(f["severity"], f["line"]) for f in report["findings"]] == [
        ("Medium", 2),
        ("Low", 2),
    ]

    async def model(schema, task, data, usage):
        if schema is review.Proposal:
            return schema(source="pass", summary="Test", tests=[])
        assert len(data) == 1
        return schema(
            summary="ok",
            tests=[],
            findings=[
                dict(
                    path="app.py",
                    line=i,
                    severity="Low",
                    message="note",
                    suggestion="fix",
                )
                for i in (2, 9)
            ],
        )

    monkeypatch.setattr(review, "generate", model)
    assert len(client.post(url + "?ai=true").json()["findings"]) == 3
    assert client.get(base + "/coding/sources").json()["paths"] == ["app.py"]
    patch = base + "/coding/patch"
    data = dict(path="app.py", commit=sha, pull=8)
    diff = client.post(patch, json=data).json()["diff"]
    assert "+    if x is None:" in diff
    (tmp_path / "app.py").write_bytes(source)
    subprocess.run(
        ["git", "apply", "--check", "-"], input=diff.encode(), cwd=tmp_path, check=True
    )
    assert (
        "+pass"
        in client.post(
            patch, json=dict(data, mode="ai", instruction="simplify")
        ).json()["diff"]
    )
    assert client.post(patch, json=dict(data, path="../app.py")).status_code == 422
    assert (
        client.post(patch, json=dict(data, mode="replace", before="x")).status_code
        == 422
    )
    assert (
        "+        return False"
        in client.post(
            patch, json=dict(data, mode="replace", before="True", after="False")
        ).json()["diff"]
    )
    pr["head"]["sha"] = "c" * 40
    assert client.post(patch, json=data).status_code == 409
    pr["state"] = "closed"
    assert client.post(url).status_code == 409


def test_personal_models(client, monkeypatch):
    import asyncio

    import httpx

    from issuepilot import intelligence, providers
    from issuepilot.db import AISetting, Session, User, save
    from issuepilot.planning import Checks

    root = "/api/me/models"
    general = root + "/general"
    coding = root + "/coding"
    a = dict(provider="gemini", model="flash", key="example-gemini-key")
    b = dict(provider="groq", model="llama", key="example-groq-key")
    assert (
        client.put(general, json=a, headers={"X-CSRF-Token": "bad"}).status_code == 403
    )
    assert client.put(general, json=dict(a, uid=500)).status_code == 422
    assert client.put(general, json=dict(a, provider="arbitrary")).status_code == 422
    assert client.put(general, json=dict(a, model=a["key"])).status_code == 422
    assert client.put(general, json=a).json() == {"ok": True}
    assert (
        client.put(general, json=dict(provider="groq", model="llama")).status_code
        == 422
    )
    assert (
        client.put(general, json=dict(provider="gemini", model="new")).status_code
        == 200
    )
    assert client.get(root).json() == {
        "general": {"provider": "gemini", "model": "new"}
    }
    assert client.put(coding, json=b).status_code == 200
    assert b["key"] not in client.get(root).text
    calls = []

    async def post(self, url, headers, json):
        calls.append((url, json["model"], headers["Authorization"]))
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": '{"test_cases":["ok"]}'}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)

    async def run(uid, purpose):
        async with Session() as db:
            row = await db.get(AISetting, (uid, purpose))
            if row:
                assert a["key"].encode() not in row.credential
                assert b["key"].encode() not in row.credential
            async with providers.use_model(db, uid, purpose):
                await asyncio.sleep(0)
                if uid == 505:
                    assert providers.label() is None
                else:
                    await intelligence.generate(Checks, "test", {}, [])
            assert providers.label() is None

    async def concurrent():
        async with Session.begin() as db:
            await save(db, User, id=505, login="unconfigured")
        await asyncio.gather(run(42, "general"), run(42, "coding"), run(505, "general"))

    client.portal.call(concurrent)
    assert sorted(calls) == sorted(
        [
            (
                "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                "new",
                "Bearer " + a["key"],
            ),
            (
                "https://api.groq.com/openai/v1/chat/completions",
                "llama",
                "Bearer " + b["key"],
            ),
        ]
    )
    assert client.delete(coding).status_code == 200
    client.portal.call(run, 42, "coding")
    assert calls[-1][1] == "new"
    assert client.delete(general).status_code == 200
    assert client.get(root).json() == {}


def test_inbox(client, monkeypatch):
    from issuepilot import inbox
    from issuepilot.db import IssueAnalysis, Session, save

    async def seed():
        async with Session.begin() as db:
            await save(
                db,
                IssueAnalysis,
                uid=42,
                repo=70,
                key="7",
                data={"fingerprint": "sample", "estimate": {"priority": "High"}},
            )

    client.portal.call(seed)
    old = github.request
    monkeypatch.setattr(inbox, "BATCH", 2)
    monkeypatch.setattr(inbox, "PAGE_SIZE", 3)

    async def fake(path, token="", method="GET", body=None, **params):
        assert token == "restricted"
        if path == "/user/installations":
            return {
                "installations": [
                    dict(
                        id=i,
                        app_id=cfg.app_id,
                        suspended_at="date" if i == 14 else None,
                    )
                    for i in [12, 13, 14]
                ]
            }
        if path == "/user/installations/12/repositories":
            return dict(
                repositories=[
                    dict(id=70, full_name="org/demo"),
                    dict(id=71, full_name="org/empty", open_issues_count=0),
                    dict(id=72, full_name="org/unavailable"),
                    dict(id=73, full_name="org/more"),
                ]
            )
        if path == "/user/installations/13/repositories":
            return dict(repositories=[dict(id=80, full_name="personal/demo")])
        if path == "/repos/org/unavailable/issues":
            raise github.HTTPException(404)
        if path.endswith("/issues"):
            assert path in (
                "/repos/org/demo/issues",
                "/repos/personal/demo/issues",
                "/repos/org/more/issues",
            )
            assert params["state"] == "open"
            return [
                dict(
                    number=7 if params["page"] == 1 else 6,
                    title="Fix",
                    state="open",
                    labels=[],
                ),
                dict(pull_request={}),
                dict(state="closed"),
            ]
        return await old(path, token, method, body, **params)

    monkeypatch.setattr(github, "request", fake)
    root = "/api/issues/inbox"
    a = client.get(root).json()
    assert a["count"] == 3 and a["failed"] == ["org/unavailable"]
    g = a["groups"][0]
    assert (
        g["more"]
        and len(g["items"]) == 1
        and g["items"][0]["estimate"]["priority"] == "High"
    )
    b = client.get(root, params=a["next"]).json()
    assert b["groups"][0]["name"] == "org/more"
    c = client.get(root, params=b["next"]).json()
    assert c["next"] is None
    assert c["groups"][0]["name"] == "personal/demo"
    assert "estimate" not in c["groups"][0]["items"][0]
    assert (
        client.get("/api/repositories/70/inbox?page=2").json()["items"][0]["number"]
        == 6
    )
    assert client.get("/api/repositories/71/inbox?page=2").status_code == 404
