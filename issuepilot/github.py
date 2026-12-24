import time

import httpx
import jwt
from fastapi import HTTPException

from .db import GitHubInstallation, Repository, cfg, save


async def request(path: str, token: str = "", method: str = "GET", body=None, **params):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    url = (
        "https://github.com/login/oauth/access_token"
        if path == "oauth"
        else "https://api.github.com" + path
    )
    async with httpx.AsyncClient(timeout=20, trust_env=True) as client:
        r = await client.request(method, url, headers=headers, json=body, params=params)
    if (
        r.status_code == 429
        or r.status_code == 403
        and (
            r.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in r.headers
        )
    ):
        delay = r.headers.get("retry-after") or str(
            max(1, int(r.headers.get("x-ratelimit-reset", 0)) - int(time.time())) or 60
        )
        raise HTTPException(429, "GitHub quota reached", headers={"Retry-After": delay})
    if r.status_code == 401:
        raise HTTPException(401, "Sign in again")
    if r.status_code in (403, 404):
        raise HTTPException(404, "Resource unavailable")
    if not r.is_success:
        raise HTTPException(502, "GitHub request failed")
    data = r.json()
    if path == "oauth" and "access_token" not in data:
        raise HTTPException(400, "Authorization failed")
    return data


async def installation_token(installation: int, repo: int, write=False) -> str:
    now = int(time.time())
    signed = jwt.encode(
        {"iat": now - 60, "exp": now + 480, "iss": str(cfg.app_id)},
        cfg.private_key_file.read_bytes(),
        algorithm="RS256",
    )
    permissions = {"contents": "read", "issues": "read"}
    if write:
        permissions = {"contents": "write", "pull_requests": "write"}
    result = await request(
        f"/app/installations/{installation}/access_tokens",
        signed,
        "POST",
        {"repository_ids": [repo], "permissions": permissions},
    )
    return result["token"]


async def installations(ctx, page=1):
    db, uid, token = ctx
    rows = (await request("/user/installations", token, page=page, per_page=100))[
        "installations"
    ]
    result = []
    for i in rows:
        if i["app_id"] == cfg.app_id and not i.get("suspended_at"):
            info = dict(id=i["id"], owner=i["account"]["login"])
            await save(db, GitHubInstallation, uid=uid, **info)
            result.append(info)
    return result


def metadata(r):
    return {
        k: r.get(k)
        for k in (
            "id",
            "full_name",
            "description",
            "language",
            "default_branch",
            "html_url",
            "private",
            "size",
            "pushed_at",
        )
    }


async def repositories(ctx, installation: int, page=1):
    db, uid, token = ctx
    # GitHub checks both the signed-in user's rights and this app's installation.
    rows = (
        await request(
            f"/user/installations/{installation}/repositories",
            token,
            page=page,
            per_page=100,
        )
    )["repositories"]
    for r in rows:
        await save(
            db,
            Repository,
            uid=uid,
            id=r["id"],
            name=r["full_name"],
            installation=installation,
        )
    return [dict(metadata(r), installation_id=installation) for r in rows]


async def authorize(ctx, key):
    db, uid, token = ctx
    if isinstance(key, int):
        record = await db.get(Repository, (uid, key))
        if not record:
            raise HTTPException(404, "Select a repository first")
        name = record.name
    else:
        name = key
    r = await request("/repos/" + name, token)
    record = await db.get(Repository, (uid, r["id"]))
    if (
        not record
        or record.name != r["full_name"]
        or isinstance(key, int)
        and key != r["id"]
    ):
        raise HTTPException(404, "Refresh repository selection")
    # An OAuth user can see unrelated public repos. Require live installation membership too.
    page = 1
    while True:
        rows = (
            await request(
                f"/user/installations/{record.installation}/repositories",
                token,
                page=page,
                per_page=100,
            )
        )["repositories"]
        if any(x["id"] == record.id for x in rows):
            return record, metadata(r)
        if len(rows) < 100:
            raise HTTPException(404, "Repository access revoked")
        page += 1


def author(obj):
    return (obj.get("user") or {}).get("login")


async def issues(ctx, repo, page, per_page, comments=False):
    path = f"/repos/{repo.name}/issues"
    rows = await request(path, ctx[2], state="open", page=page, per_page=per_page)
    return await format_issues(ctx, repo, rows, comments)


async def format_issues(ctx, repo, rows, comments=False):
    result = []
    for r in rows:
        if "pull_request" in r or r["state"] != "open":
            continue
        item = {
            k: r.get(k)
            for k in (
                "number",
                "title",
                "body",
                "created_at",
                "updated_at",
                "html_url",
                "comments",
            )
        }
        item.update(author=author(r), labels=[x["name"] for x in r["labels"]])
        if comments and r["comments"]:
            item["discussion"] = await discussion(ctx, repo, r["number"], 1)
        result.append(item)
    return result


async def discussion(ctx, repo, number, page):
    rows = await request(
        f"/repos/{repo.name}/issues/{number}/comments", ctx[2], page=page, per_page=100
    )
    return [
        dict(
            author=author(x),
            body=x["body"],
            created_at=x["created_at"],
            updated_at=x["updated_at"],
        )
        for x in rows
    ]
