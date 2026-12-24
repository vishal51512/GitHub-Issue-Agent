import asyncio
import difflib
import json
import os
import time
import uuid
from typing import TypedDict

from fastapi import HTTPException
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from . import github as gh
from .db import (
    CodeFile,
    CodingRun,
    PlanRun,
    RepositoryIndex,
    Session,
    Store,
)
from .index import valid
from .intelligence import generate


class Edits(BaseModel):
    files: dict[str, str]
    summary: str
    risks: list[str]


class State(TypedDict, total=False):
    sources: dict
    changes: dict
    report: dict
    tests: dict


def validate(sources, changes, allowed):
    if not changes or len(changes) > 8:
        raise ValueError("Invalid edit count")
    for path, text in changes.items():
        if (
            not valid(path)
            or path not in allowed
            or path not in sources
            or path.startswith(".")
            or "/." in path
            or not path.endswith((".py", ".md", ".rst"))
            or len(text) > 100000
            or "\0" in text
            or text == sources[path]
        ):
            raise ValueError("Invalid edit")


def diff(sources, changes):
    lines = []
    for path, text in changes.items():
        lines.extend(
            difflib.unified_diff(
                sources[path].splitlines(),
                text.splitlines(),
                "a/" + path,
                "b/" + path,
                lineterm="",
            )
        )
    return dict(
        diff="\n".join(lines),
        added=sum(l.startswith("+") and not l.startswith("+++") for l in lines),
        removed=sum(l.startswith("-") and not l.startswith("---") for l in lines),
    )


async def docker(*args, stdin=None, timeout=90):
    proc = await asyncio.create_subprocess_exec(
        "docker",
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except (TimeoutError, asyncio.CancelledError):
        proc.kill()
        await proc.wait()
        raise
    return (
        proc.returncode,
        stdout.decode(errors="replace")[:16000],
        stderr.decode(errors="replace")[:16000],
    )


async def sandbox(files, suite):
    if os.getenv("ENABLE_SANDBOX") != "yes":
        raise RuntimeError("Sandbox disabled")
    code, driver, _ = await docker("info", "--format", "{{.CgroupDriver}}")
    if code or driver.strip() not in ("systemd", "cgroupfs"):
        raise RuntimeError("Missing cgroups")
    name = "pilot-" + uuid.uuid4().hex
    start = time.monotonic()
    try:
        code, out, err = await docker(
            "run",
            "--rm",
            "--pull=never",
            "--name",
            name,
            "-i",
            "--network=none",
            "--read-only",
            "--user=65534:65534",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=64",
            "--memory=512m",
            "--cpus=1",
            "--tmpfs=/work:rw,noexec,nosuid,size=64m,uid=65534",
            "--tmpfs=/tmp:rw,noexec,nosuid,size=32m",
            "issuepilot-runner:local",
            suite,
            stdin=json.dumps(files).encode(),
        )
        return dict(
            exit_code=code,
            stdout=out,
            stderr=err,
            duration=time.monotonic() - start,
            suite=suite,
        )
    finally:
        await docker("rm", "-f", name, timeout=10)


async def execute(store, key):
    run = await store.get(CodingRun, key)
    plan = await store.get(PlanRun, key)
    index = await store.get(RepositoryIndex, "current")
    if (
        plan["status"] != "approved"
        or index["commit"] != plan["commit"]
        or run["status"] != "queued"
    ):
        raise ValueError("Stale run")
    usage = []

    async def record(node):
        async with Session.begin() as db:
            s = Store((db, store.uid, ""), store.repo)
            row = await db.scalar(
                s.query(CodingRun).where(CodingRun.key == key).with_for_update()
            )
            if not row or row.data["status"] == "cancelled":
                raise ValueError("Cancelled")
            row.data = dict(
                row.data,
                status="running",
                trace=row.data["trace"] + [dict(node=node, at=time.time())],
            )
            return row.data

    async def prepare(state):
        await record("workspace")
        files = await store.all(CodeFile)
        return dict(
            sources={
                p: files[p]["source"]
                for p in index["files"]
                if valid(p)
                and not any(x.startswith(".") for x in p.split("/"))
                and p.endswith((".py", ".md", ".rst", ".json", ".txt"))
                and "secret" not in p.lower()
            }
        )

    async def code(state):
        await record("generation")
        allowed = plan["result"]["affected_files"]
        edits = await generate(
            Edits,
            "Implement approved changes. Return full replacement contents only for specified files. No tests bypasses, credentials, shell or network operations.",
            dict(plan=plan["result"], files={p: state["sources"][p] for p in allowed}),
            usage,
        )
        return dict(
            changes=edits.files, report=dict(summary=edits.summary, risks=edits.risks)
        )

    async def review(state):
        await record("security and diff")
        validate(state["sources"], state["changes"], plan["result"]["affected_files"])
        return dict(
            report=dict(
                state["report"],
                **diff(state["sources"], state["changes"]),
                security="Path and size checks only. Review code and CI triggers manually.",
            )
        )

    async def test(state):
        await record("isolated tests")
        return dict(
            tests=await sandbox({**state["sources"], **state["changes"]}, run["suite"])
        )

    graph = StateGraph(State)
    prev = START
    for fn in (prepare, code, review, test):
        graph.add_node(fn.__name__, fn)
        graph.add_edge(prev, fn.__name__)
        prev = fn.__name__
    graph.add_edge(prev, END)
    state = await graph.compile().ainvoke({})
    current = await store.db.scalar(
        store.query(CodingRun)
        .where(CodingRun.key == key)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if current.data["status"] == "cancelled":
        return dict(cancelled=True)
    status = "review" if state["tests"]["exit_code"] == 0 else "failed"
    current.data = dict(
        current.data,
        status=status,
        files=state["changes"],
        report=state["report"],
        tests=state["tests"],
        usage=usage,
    )
    return dict(status=status)


async def publish(store, run):
    repo = store.repo
    path = "/repos/" + repo.name
    user = await gh.request(path, store.token)
    if not user.get("permissions", {}).get("push"):
        raise HTTPException(403, "Push access required")
    token = await gh.installation_token(repo.installation, repo.id, write=True)

    async def post(route, **body):
        return await gh.request(path + route, token, "POST", body)

    base = run["commit"]
    head = await gh.request(path + "/commits/" + user["default_branch"], token)
    if head["sha"] != base:
        raise HTTPException(409, "Reindex the latest default branch")
    tree = await post(
        "/git/trees",
        base_tree=head["commit"]["tree"]["sha"],
        tree=[
            dict(path=p, mode="100644", type="blob", content=t)
            for p, t in run["files"].items()
        ],
    )
    message = f"IssuePilot changes for #{run['number']}"
    commit = await post(
        "/git/commits", message=message, tree=tree["sha"], parents=[base]
    )
    branch = "issuepilot/" + run["id"]
    await post("/git/refs", ref="refs/heads/" + branch, sha=commit["sha"])
    pr = await post(
        "/pulls",
        head=branch,
        base=user["default_branch"],
        title=message,
        body="Human-reviewed draft. Review test scope and security before merging.",
        draft=True,
    )
    return pr["html_url"]
