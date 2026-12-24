"""Read live issues across GitHub App installations, in bounded batches."""

import asyncio

import httpx
from fastapi import HTTPException
from sqlalchemy import select, tuple_

from . import github as gh
from .db import IssueAnalysis, Repository, cfg, save

BATCH = 8
PAGE_SIZE = 50


async def issue_page(ctx, repo, page):
    rows = await gh.request(
        f"/repos/{repo.name}/issues",
        ctx[2],
        state="open",
        sort="updated",
        direction="desc",
        page=page,
        per_page=PAGE_SIZE,
    )
    items = await gh.format_issues(ctx, repo, rows)
    for item in items:
        # Keep aggregate responses bounded. Full text stays available on GitHub.
        if len(item["body"] or "") > 4000:
            item["body"] = item["body"][:4000] + "…"
    return dict(id=repo.id, name=repo.name, items=items, more=len(rows) == PAGE_SIZE)


async def estimates(ctx, groups):
    db, uid, _ = ctx
    items = {(g["id"], str(i["number"])): i for g in groups for i in g["items"]}
    if not items:
        return

    rows = await db.execute(
        select(
            IssueAnalysis.repo, IssueAnalysis.key, IssueAnalysis.data["estimate"]
        ).where(
            IssueAnalysis.uid == uid,
            tuple_(IssueAnalysis.repo, IssueAnalysis.key).in_(items.keys()),
        )
    )
    for repo, number, estimate in rows:
        items[repo, number]["estimate"] = estimate


async def batch(ctx, account, page, offset):
    db, uid, token = ctx
    # Paginate raw installations before filtering suspended or unrelated apps.
    installs = []
    n = 1
    while True:
        rows = (await gh.request("/user/installations", token, page=n, per_page=100))[
            "installations"
        ]
        installs.extend(
            i["id"]
            for i in rows
            if i["app_id"] == cfg.app_id and not i.get("suspended_at")
        )
        if len(rows) < 100:
            break
        n += 1
    if account >= len(installs):
        return dict(groups=[], count=0, failed=[], next=None)
    installation = installs[account]
    rows = (
        await gh.request(
            f"/user/installations/{installation}/repositories",
            token,
            page=page,
            per_page=100,
        )
    )["repositories"]
    # Offset is into the raw page, so issue count changes cannot shift the cursor.
    selected = []
    end = offset
    for r in rows[offset:]:
        end += 1
        if r.get("has_issues", True) and r.get("open_issues_count", 1) > 0:
            selected.append(
                Repository(
                    uid=uid, id=r["id"], name=r["full_name"], installation=installation
                )
            )
            if len(selected) == BATCH:
                break
    if end < len(rows):
        cursor = dict(account=account, page=page, offset=end)
    elif len(rows) == 100:
        cursor = dict(account=account, page=page + 1, offset=0)
    elif account + 1 < len(installs):
        cursor = dict(account=account + 1, page=1, offset=0)
    else:
        cursor = None

    async def fetch(repo):
        try:
            return await issue_page(ctx, repo, 1)
        except HTTPException as exc:
            if exc.status_code in (401, 429):
                raise
        except httpx.HTTPError:
            pass
        return None

    results = await asyncio.gather(*(fetch(r) for r in selected))
    groups = []
    failed = []
    for repo, group in zip(selected, results):
        if group is None:
            failed.append(repo.name)
            continue
        if group["items"] or group["more"]:
            await save(
                db,
                Repository,
                uid=uid,
                id=repo.id,
                name=repo.name,
                installation=installation,
            )
            groups.append(dict(group, installation=installation, repo_page=page))
    await estimates(ctx, groups)
    return dict(groups=groups, count=end - offset, failed=failed, next=cursor)
