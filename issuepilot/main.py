import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from urllib.parse import urlencode

import httpx
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis
from sqlalchemy import delete, text

from . import github as gh
from . import inbox, providers
from . import review as reviews
from .coding import CodingRun, publish
from .db import (
    AISetting,
    AnalysisRun,
    AuditEvent,
    CodeSymbol,
    DuplicateCandidate,
    GitHubAccount,
    IndexingJob,
    IssueAnalysis,
    OAuthSession,
    PlanRun,
    RepositoryIndex,
    Session,
    Store,
    User,
    cfg,
    cipher,
    save,
)
from .index import search
from .intelligence import analyze
from .planning import plan
from .worker import enqueue

app = FastAPI(title="IssuePilot AI")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("issuepilot")
log.setLevel(logging.INFO)
log.addHandler(logging.StreamHandler())
COOKIE = "__Host-pilot"
limits = {}


def digest(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def now():
    return datetime.now(timezone.utc)


def sid(req):
    return digest(req.cookies.get(COOKIE, ""))


def csrf(req):
    return hmac.digest(
        cfg.encryption_key.get_secret_value().encode(), sid(req).encode(), "sha256"
    ).hex()


@app.exception_handler(RequestValidationError)
async def bad_input(req, exc):
    return JSONResponse({"detail": "Invalid input"}, 422)


@app.middleware("http")
async def guard(req: Request, call_next):
    start = time.monotonic()
    trace = secrets.token_hex(8)
    key = req.client.host if req.client else "local"
    minute = int(start // 60)
    if len(limits) > 10000:
        limits.clear()
    if limits.get(key, (0,))[0] != minute:
        limits[key] = [minute, 0]
    limits[key][1] += 1
    try:
        if limits[key][1] > 120:
            response = JSONResponse(
                {"detail": "Too many requests"}, 429, headers={"Retry-After": "60"}
            )
        elif req.method not in ("GET", "HEAD") and (
            req.headers.get("origin") != cfg.origin
            or not secrets.compare_digest(
                req.headers.get("x-csrf-token", "").encode(), csrf(req).encode()
            )
        ):
            response = JSONResponse({"detail": "Invalid CSRF token or origin"}, 403)
        else:
            response = await call_next(req)
    except httpx.HTTPError:
        response = JSONResponse({"detail": "Upstream unavailable"}, 502)
    except Exception as exc:
        log.error(json.dumps(dict(trace=trace, error=type(exc).__name__)))
        response = JSONResponse({"detail": "Internal error"}, 500)
    if req.url.path == "/":
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
        )
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "X-Request-ID": trace,
            "X-Frame-Options": "DENY",
        }
    )
    log.info(
        json.dumps(
            dict(
                trace=trace,
                route=getattr(req.scope.get("route"), "path", "unknown"),
                status=response.status_code,
                ms=int((time.monotonic() - start) * 1000),
            )
        )
    )
    return response


redis = Redis.from_url(os.environ["REDIS_URL"]) if os.getenv("REDIS_URL") else None


async def identity(req: Request):
    if not cfg.github_ready:
        raise HTTPException(503, "GitHub setup pending")
    async with Session() as db:
        session = await db.get(OAuthSession, sid(req))
        if not session or not session.uid or session.expires <= now():
            raise HTTPException(401, "Sign in required")
        account = await db.get(GitHubAccount, session.uid)
        if redis:
            quota = f"usage:{session.uid}:{int(time.time() // 86400)}"
            cost = 10 if req.method == "POST" else 1
            async with redis.pipeline() as pipe:
                count, _ = (
                    await pipe.incrby(quota, cost).expire(quota, 172800).execute()
                )
            if (
                count > int(os.getenv("DAILY_UNITS", "10000"))
                and req.method != "DELETE"
                and req.url.path != "/auth/logout"
            ):
                raise HTTPException(
                    429,
                    "Daily allowance used",
                    headers={"Retry-After": str(86400 - int(time.time()) % 86400)},
                )
        if req.method == "POST":
            await save(
                db,
                AuditEvent,
                uid=session.uid,
                repo=0,
                key=secrets.token_hex(16),
                data=dict(action=req.scope["route"].path, at=time.time()),
            )
        yield db, session.uid, cipher.decrypt(account.token).decode()
        await db.commit()


Ctx = Annotated[tuple, Depends(identity, scope="function")]
Name = Annotated[str, Path(pattern=r"^[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,99}$")]
Page = Annotated[int, Query(ge=1, le=10000)]
callback = cfg.origin + "/auth/github/callback"


@app.get("/api/health")
@app.get("/health")
async def health():
    async with Session() as db:
        await db.execute(text("select id from users limit 0"))
    return {"status": "ok", "github_ready": cfg.github_ready}


def redirect(url, raw, ttl):
    response = RedirectResponse(url, 303)
    response.set_cookie(
        COOKIE, raw, secure=True, httponly=True, samesite="lax", max_age=ttl
    )
    return response


@app.get("/auth/github/login")
async def login(req: Request):
    if not cfg.github_ready:
        raise HTTPException(503, "GitHub setup pending")
    raw, state = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(raw.encode()).digest())
        .decode()
        .rstrip("=")
    )
    async with Session.begin() as db:
        await db.execute(
            delete(OAuthSession).where(
                (OAuthSession.expires <= now()) | (OAuthSession.digest == sid(req))
            )
        )
        db.add(
            OAuthSession(
                digest=digest(raw),
                state=digest(state),
                expires=now() + timedelta(minutes=10),
            )
        )
    params = urlencode(
        dict(
            client_id=cfg.client_id,
            redirect_uri=callback,
            state=state,
            code_challenge=challenge,
            code_challenge_method="S256",
        )
    )
    return redirect("https://github.com/login/oauth/authorize?" + params, raw, 600)


@app.get("/auth/github/callback")
async def finish(
    req: Request,
    state: str = Query(min_length=32, max_length=128),
    code: str = Query(min_length=1, max_length=256),
):
    async with Session.begin() as db:
        match = await db.scalar(
            delete(OAuthSession)
            .where(
                OAuthSession.digest == sid(req),
                OAuthSession.state == digest(state),
                OAuthSession.expires > now(),
            )
            .returning(OAuthSession.digest)
        )
        if not match:
            raise HTTPException(400, "Invalid or expired login")
    result = await gh.request(
        "oauth",
        method="POST",
        body=dict(
            client_id=cfg.client_id,
            client_secret=cfg.client_secret.get_secret_value(),
            code=code,
            redirect_uri=callback,
            code_verifier=req.cookies[COOKIE],
        ),
    )
    token = result["access_token"]
    user = await gh.request("/user", token)
    raw = secrets.token_urlsafe(48)
    ttl = min(28800, result.get("expires_in", 28800))
    async with Session.begin() as db:
        await save(db, User, id=user["id"], login=user["login"])
        await save(
            db, GitHubAccount, uid=user["id"], token=cipher.encrypt(token.encode())
        )
        db.add(
            OAuthSession(
                digest=digest(raw),
                uid=user["id"],
                expires=now() + timedelta(seconds=ttl),
            )
        )
    return redirect("/", raw, ttl)


@app.get("/api/me")
async def me(req: Request, ctx: Ctx):
    return dict(
        login=(await ctx[0].get(User, ctx[1])).login,
        csrf=csrf(req),
        install_url=f"https://github.com/apps/{cfg.app_slug}/installations/new",
    )


@app.get("/api/me/models")
async def model_settings(ctx: Ctx):
    return await providers.settings(ctx[0], ctx[1])


@app.put("/api/me/models/{purpose}")
async def save_model(ctx: Ctx, purpose: providers.Purpose, data: providers.Input):
    await providers.update(ctx[0], ctx[1], purpose, data)
    return {"ok": True}


@app.delete("/api/me/models/{purpose}")
async def remove_model(ctx: Ctx, purpose: providers.Purpose):
    await ctx[0].execute(
        delete(AISetting).where(AISetting.uid == ctx[1], AISetting.purpose == purpose)
    )
    return {"ok": True}


@app.post("/auth/logout")
async def logout(req: Request, ctx: Ctx):
    await ctx[0].execute(delete(OAuthSession).where(OAuthSession.digest == sid(req)))
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE, secure=True, httponly=True)
    return response


@app.get("/api/installations")
async def installations(ctx: Ctx, page: Page = 1):
    return await gh.installations(ctx, page)


@app.get("/api/repositories")
async def repositories(ctx: Ctx, installation_id: int = Query(gt=0), page: Page = 1):
    return await gh.repositories(ctx, installation_id, page)


@app.get("/api/repositories/{repository_id}")
async def repository(ctx: Ctx, repository_id: int):
    return (await gh.authorize(ctx, repository_id))[1]


@app.get("/api/issues/inbox")
async def issue_inbox(
    ctx: Ctx,
    account: int = Query(0, ge=0),
    page: Page = 1,
    offset: int = Query(0, ge=0, le=99),
):
    return await inbox.batch(ctx, account, page, offset)


@app.get("/api/repositories/{repository_id}/inbox")
async def older_issues(ctx: Ctx, repository_id: int, page: Page):
    repo, _ = await gh.authorize(ctx, repository_id)
    group = await inbox.issue_page(ctx, repo, page)
    await inbox.estimates(ctx, [group])
    return group


@app.get("/api/issues/{issue_number}/related-code")
async def related(ctx: Ctx, repository_id: int, issue_number: int):
    s = await store_for(ctx, repository_id)
    item = await required(s, IssueAnalysis, issue_number)
    return await search(s, item["estimate"]["summary"])


@app.get("/api/issues/{owner}/{repo}")
async def issues(
    ctx: Ctx,
    owner: Name,
    repo: Name,
    page: Page = 1,
    per_page: int = Query(20, ge=1, le=100),
    comments: bool = False,
):
    record, _ = await gh.authorize(ctx, owner + "/" + repo)
    return await gh.issues(ctx, record, page, per_page, comments)


@app.get("/api/repositories/{repo_id}/issues/{number}/comments")
async def comments(ctx: Ctx, repo_id: int, number: int, page: Page = 1):
    record, _ = await gh.authorize(ctx, repo_id)
    return await gh.discussion(ctx, record, number, page)


async def store_for(ctx, key):
    return Store(ctx, (await gh.authorize(ctx, key))[0])


async def required(store, model, key):
    item = await store.get(model, key)
    if not item:
        raise HTTPException(404, "Run the prerequisite step first")
    return item


@app.post("/api/analysis/{owner}/{repo}")
async def analyze_page(ctx: Ctx, owner: Name, repo: Name, page: Page = 1):
    s = await store_for(ctx, owner + "/" + repo)
    async with providers.use_model(ctx[0], ctx[1], "general"):
        return await analyze(s, await gh.issues(ctx, s.repo, page, 10))


@app.get("/api/analysis/issues/{issue_number}")
async def analysis(ctx: Ctx, issue_number: int, repository_id: int):
    return await required(
        await store_for(ctx, repository_id), IssueAnalysis, issue_number
    )


@app.get("/api/analysis/duplicates/{issue_number}")
async def duplicates(ctx: Ctx, issue_number: int, repository_id: int):
    return await required(
        await store_for(ctx, repository_id), DuplicateCandidate, issue_number
    )


@app.get("/api/analysis/priority/{owner}/{repo}")
async def priorities(ctx: Ctx, owner: Name, repo: Name):
    rows = await (await store_for(ctx, owner + "/" + repo)).all(IssueAnalysis)
    return sorted(
        rows.values(),
        key=lambda r: ["Critical", "High", "Medium", "Low"].index(
            r["estimate"]["priority"]
        ),
    )


@app.get("/api/analysis/statistics/{owner}/{repo}")
async def statistics(ctx: Ctx, owner: Name, repo: Name):
    from collections import Counter

    rows = await priorities(ctx, owner, repo)
    return {
        k: Counter(r["estimate"][k] for r in rows)
        for k in ("category", "priority", "complexity")
    }


@app.post("/api/repositories/{id}/index", status_code=202)
async def index(ctx: Ctx, id: int, ref: str | None = Query(None, max_length=200)):
    repo, info = await gh.authorize(ctx, id)
    if info["size"] > 100000:
        raise HTTPException(413, "Repository too large")
    return await enqueue(Store(ctx, repo), "index", ref=ref or info["default_branch"])


@app.get("/api/repositories/{id}/jobs")
async def jobs(ctx: Ctx, id: int):
    return sorted(
        (await (await store_for(ctx, id)).all(IndexingJob)).values(),
        key=lambda x: -x["at"],
    )


@app.get("/api/repositories/{id}/structure")
async def structure(ctx: Ctx, id: int):
    return await required(await store_for(ctx, id), RepositoryIndex, "current")


@app.get("/api/repositories/{id}/symbols")
async def symbols(ctx: Ctx, id: int):
    s = await store_for(ctx, id)
    info = await required(s, RepositoryIndex, "current")
    return {p: v for p, v in (await s.all(CodeSymbol)).items() if p in info["hashes"]}


@app.get("/api/repositories/{id}/search")
async def query(
    ctx: Ctx,
    id: int,
    q: str = Query(min_length=2, max_length=500),
    language: str | None = None,
):
    return await search(await store_for(ctx, id), q, language)


@app.post("/api/planner/{issue_number}")
async def start_plan(ctx: Ctx, issue_number: int, repository_id: int):
    async with providers.use_model(ctx[0], ctx[1], "general"):
        return await plan(await store_for(ctx, repository_id), issue_number)


@app.get("/api/planner/runs/{run_id}")
async def read_plan(ctx: Ctx, run_id: str, repository_id: int):
    return await required(await store_for(ctx, repository_id), PlanRun, run_id)


@app.get("/api/planner/runs/{run_id}/result")
async def result(ctx: Ctx, run_id: str, repository_id: int):
    return (await read_plan(ctx, run_id, repository_id))["result"]


async def transition(s, model, key, expected, status):
    row = await s.db.scalar(s.query(model).where(model.key == key).with_for_update())
    if not row or row.data["status"] not in expected:
        raise HTTPException(409, "Invalid transition")
    row.data = dict(
        row.data,
        status=status,
        trace=row.data["trace"] + [dict(node=status, at=time.time())],
    )
    return row.data


@app.post("/api/planner/runs/{run_id}/{decision}")
async def decide(
    ctx: Ctx,
    run_id: str,
    repository_id: int,
    decision: str = Path(pattern="^(approve|reject)$"),
):
    return await transition(
        await store_for(ctx, repository_id),
        PlanRun,
        run_id,
        ["pending"],
        {"approve": "approved", "reject": "rejected"}[decision],
    )


@app.post("/api/coding/{run_id}/start")
async def start_code(
    ctx: Ctx,
    run_id: str,
    repository_id: int,
    suite: Literal["pytest", "unittest"] = "unittest",
):
    s = await store_for(ctx, repository_id)
    if os.getenv("ENABLE_CODING") != "yes":
        raise HTTPException(403, "Configure an isolated worker and enable coding first")
    row = await s.db.scalar(
        s.query(PlanRun).where(PlanRun.key == run_id).with_for_update()
    )
    if not row or row.data["status"] != "approved" or await s.get(CodingRun, run_id):
        raise HTTPException(409, "A fresh approved plan is required")
    p = row.data
    item = await required(s, IssueAnalysis, p["number"])
    if item["fingerprint"] != p["fingerprint"]:
        raise HTTPException(409, "Issue changed")
    run = dict(
        id=run_id,
        commit=p["commit"],
        number=p["number"],
        status="queued",
        suite=suite,
        trace=[dict(node="queued", at=time.time())],
    )
    await s.put(CodingRun, run_id, run)
    await enqueue(s, "coding", key=run_id)
    return run


@app.get("/api/coding/{run_id}/status")
async def code_status(ctx: Ctx, run_id: str, repository_id: int):
    run = await required(await store_for(ctx, repository_id), CodingRun, run_id)
    return {k: v for k, v in run.items() if k != "files"}


@app.get("/api/coding/{run_id}/diff")
async def code_diff(ctx: Ctx, run_id: str, repository_id: int):
    return (await code_status(ctx, run_id, repository_id)).get("report", {})


@app.post("/api/coding/{run_id}/cancel")
async def cancel(ctx: Ctx, run_id: str, repository_id: int):
    s = await store_for(ctx, repository_id)
    prior = await transition(
        s,
        CodingRun,
        run_id,
        ["queued", "running", "review", "approved", "failed"],
        "cancelled",
    )
    await s.put(
        CodingRun, run_id, dict(id=run_id, status="cancelled", trace=prior["trace"])
    )
    return {"status": "cancelled"}


@app.post("/api/coding/{run_id}/approve")
async def approve(ctx: Ctx, run_id: str, repository_id: int):
    return await transition(
        await store_for(ctx, repository_id), CodingRun, run_id, ["review"], "approved"
    )


@app.post("/api/coding/{run_id}/create-draft-pr")
async def draft(ctx: Ctx, run_id: str, repository_id: int):
    s = await store_for(ctx, repository_id)
    run = await transition(s, CodingRun, run_id, ["approved"], "publishing")
    url = await publish(s, run)
    await s.put(
        CodingRun,
        run_id,
        dict(
            run,
            status="published",
            url=url,
            trace=run["trace"] + [dict(node="draft PR created", at=time.time())],
        ),
    )
    return {"url": url}


@app.delete("/api/me")
async def erase(ctx: Ctx):
    await ctx[0].execute(delete(User).where(User.id == ctx[1]))
    return {"deleted": True}


@app.get("/api/repositories/{id}/overview")
async def overview(ctx: Ctx, id: int):
    s = await store_for(ctx, id)
    info = await s.get(RepositoryIndex, "current") or {}
    plans = await s.all(PlanRun)
    codes = await s.all(CodingRun)
    analyses = await s.all(IssueAnalysis)
    history = sorted((await s.all(AnalysisRun)).values(), key=lambda x: -x["at"])
    usage = [
        entry
        for run in [*history, *plans.values(), *codes.values()]
        for entry in run.get("usage", [])
    ]
    counts = await gh.request(
        "/search/issues", s.token, q=f"repo:{s.repo.name} is:open is:issue", per_page=1
    )
    return dict(
        tokens=sum(u["tokens"] for u in usage),
        usd=sum(u["usd"] for u in usage)
        if usage and all(u["usd"] is not None for u in usage)
        else None,
        open=counts["total_count"],
        languages=info.get("languages", {}),
        commit=info.get("commit"),
        analyses=analyses,
        duplicates=await s.all(DuplicateCandidate),
        history=history[:20],
        plans=sorted(plans.values(), key=lambda p: -p["trace"][-1]["at"]),
        coding_enabled=os.getenv("ENABLE_CODING") == "yes",
        runs=[{k: v for k, v in r.items() if k != "files"} for r in codes.values()],
        jobs=sorted((await s.all(IndexingJob)).values(), key=lambda j: -j["at"])[:20],
    )


@app.get("/api/repositories/{id}/pulls")
async def list_pulls(ctx: Ctx, id: int, page: Page = 1):
    return await reviews.pulls(await store_for(ctx, id), page)


@app.post("/api/repositories/{id}/pulls/{number}/review")
async def review_pull(
    ctx: Ctx, id: int, number: int = Path(gt=0), page: Page = 1, ai: bool = False
):
    async with providers.use_model(ctx[0], ctx[1], "general"):
        report = await reviews.review(await store_for(ctx, id), number, page, ai)
    async with providers.use_model(ctx[0], ctx[1], "coding"):
        report["coding_provider"] = providers.label()
    return report


@app.get("/api/repositories/{id}/coding/sources")
async def coding_sources(ctx: Ctx, id: int, pull: int | None = Query(None, gt=0)):
    repo, meta = await gh.authorize(ctx, id)
    store = Store(ctx, repo)
    sha = await reviews.snapshot(store, meta["default_branch"], pull)
    paths, truncated = await reviews.sources(store, sha)
    async with providers.use_model(ctx[0], ctx[1], "coding"):
        coding_label = providers.label()
    return dict(
        commit=sha,
        paths=sorted(paths),
        truncated=truncated,
        provider=coding_label,
    )


@app.post("/api/repositories/{id}/coding/patch")
async def coding_patch(ctx: Ctx, id: int, task: reviews.Draft):
    repo, meta = await gh.authorize(ctx, id)
    async with providers.use_model(ctx[0], ctx[1], "coding"):
        return await reviews.draft_patch(Store(ctx, repo), meta["default_branch"], task)


if os.path.isdir("web/dist"):
    app.mount("/", StaticFiles(directory="web/dist", html=True), name="dashboard")
