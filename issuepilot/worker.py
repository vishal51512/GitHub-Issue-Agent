"""Database-backed job queue. Workers claim jobs with SKIP LOCKED."""

import asyncio
import time
import uuid

from sqlalchemy import select

from .coding import CodingRun, execute
from .db import GitHubAccount, IndexingJob, Repository, Session, Store, cipher
from .github import authorize
from .index import index_repo
from .providers import use_model


async def enqueue(store, kind, **args):
    job = dict(
        id=str(uuid.uuid4()), kind=kind, status="queued", at=time.time(), args=args
    )
    await store.put(IndexingJob, job["id"], job)
    return job


async def work():
    async with Session.begin() as db:
        stmt = (
            select(IndexingJob)
            .where(IndexingJob.data["status"].astext == "queued")
            .order_by(IndexingJob.data["at"].astext)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        row = await db.scalar(stmt)
        if not row:
            return False
        row.data = dict(row.data, status="running", started=time.time())
    try:
        async with Session.begin() as db:
            account = await db.get(GitHubAccount, row.uid)
            ctx = db, row.uid, cipher.decrypt(account.token).decode()
            await db.get(Repository, (row.uid, row.repo), with_for_update=True)
            repo, _ = await authorize(ctx, row.repo)
            store = Store(ctx, repo)
            if row.data["kind"] == "index":
                result = await index_repo(store, **row.data["args"])
            else:
                async with use_model(db, row.uid, "coding"):
                    result = await execute(store, **row.data["args"])
            status = dict(status="complete", result=result)
    except Exception as e:
        status = dict(status="failed", error=type(e).__name__)
    async with Session.begin() as db:
        current = await db.get(IndexingJob, (row.uid, row.repo, row.key))
        if row.data["kind"] == "coding" and status["status"] == "failed":
            run = await db.get(
                CodingRun,
                (row.uid, row.repo, row.data["args"]["key"]),
                with_for_update=True,
            )
            if run and run.data["status"] != "cancelled":
                run.data = dict(run.data, **status)
        if current:
            current.data = dict(current.data, **status, finished=time.time())
    return True


async def loop():
    while True:
        if not await work():
            await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(loop())
