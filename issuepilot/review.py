"""Read-only review and patch proposals. No repository code runs in the API."""

import asyncio
import base64
import difflib
import os
import re
from pathlib import PurePosixPath
from typing import Literal
from urllib.parse import quote

from fastapi import HTTPException
from pydantic import BaseModel, Field, PositiveInt

from . import github as gh
from .index import valid
from .intelligence import generate, model_config

EXTENSIONS = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".java",
    ".cpp",
    ".h",
    ".go",
    ".rs",
    ".css",
    ".html",
    ".md",
    ".rst",
}
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
NONE = re.compile(r"^(\s*(?:if|elif|while) [a-zA-Z_]\w*(?:\.\w+)* )(==|!=)( None\s*:)")
SHA = r"^[0-9a-f]{40}$"


def provider():
    name, model = model_config()
    if name in ("groq", "gemini") and model and os.getenv(name.upper() + "_KEY"):
        return name
    return None


def eligible(path):
    return (
        valid(path)
        and path.strip() == path
        and not any(x.startswith(".") for x in path.split("/"))
        and PurePosixPath(path).suffix in EXTENSIONS
        and not re.search(r"secret|credential|private[_-]?key|\.min\.", path, re.I)
    )


class Finding(BaseModel):
    path: str
    line: PositiveInt
    severity: Literal["High", "Medium", "Low"]
    message: str = Field(min_length=1, max_length=700)
    suggestion: str = Field(min_length=1, max_length=700)


class Review(BaseModel):
    summary: str = Field(max_length=1000)
    findings: list[Finding] = Field(max_length=30)
    tests: list[str] = Field(max_length=10)


class Draft(BaseModel):
    path: str = Field(min_length=1, max_length=240)
    commit: str = Field(pattern=SHA)
    pull: PositiveInt | None = None
    mode: Literal["cleanup", "replace", "ai"] = "cleanup"
    instruction: str = Field(default="", max_length=2000)
    before: str = Field(default="", max_length=4000)
    after: str = Field(default="", max_length=4000)


class Proposal(BaseModel):
    source: str = Field(min_length=1, max_length=60000)
    summary: str = Field(max_length=600)
    tests: list[str] = Field(max_length=10)


async def pull_api(store, suffix="", **params):
    try:
        return await gh.request(
            f"/repos/{store.repo.name}/pulls{suffix}", store.token, **params
        )
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(
                404,
                "Pull request unavailable. Check the GitHub App’s Pull requests read permission and installation access.",
            ) from exc
        raise


async def pulls(store, page):
    rows = await pull_api(store, state="open", page=page, per_page=20)
    return [
        dict(
            number=r["number"],
            title=r["title"],
            author=gh.author(r),
            draft=r["draft"],
            base=r["base"]["ref"],
            head=r["head"]["ref"],
            url=r["html_url"],
        )
        for r in rows
    ]


def added_lines(patch):
    line = None
    for raw in patch.split("\n"):
        match = HUNK.match(raw)
        if match:
            line = int(match[1])
        elif line is not None and raw.startswith(("+", " ")):
            if raw.startswith("+"):
                yield line, raw[1:].rstrip("\r")
            line += 1


def inspect_line(path, line):
    if (
        line.startswith(("<<<<<<< ", ">>>>>>> "))
        or line == "======="
        and not path.endswith((".rst", ".md"))
    ):
        yield (
            "High",
            "Possible unresolved merge conflict.",
            "Resolve the conflict and rerun tests.",
        )
    if path.endswith(".py"):
        if NONE.match(line):
            yield (
                "Medium",
                "Equality can invoke a custom comparison when checking None.",
                "Use is None or is not None.",
            )
        if re.match(r"^\s*except\s*:", line):
            yield (
                "Medium",
                "A bare except catches interrupts and shutdown signals.",
                "Catch the expected exception types.",
            )
        if re.match(r"^\s*def \w+\([^)]*=\s*(?:\[\]|\{\})", line):
            yield (
                "Medium",
                "Mutable default arguments can leak state between calls.",
                "Default to None and initialize inside the function.",
            )
        if line.strip() == "breakpoint()":
            yield (
                "High",
                "A debugger can halt a running process.",
                "Remove the breakpoint before merging.",
            )
    if path.endswith((".ts", ".js", ".tsx", ".jsx")) and line.strip() in (
        "debugger;",
        "debugger",
    ):
        yield (
            "Medium",
            "A debugger statement remains in the change.",
            "Remove it before merging.",
        )
    if not path.endswith((".md", ".rst")) and line.rstrip(" \t") != line:
        yield "Low", "Trailing whitespace.", "Trim the end of this line."


async def review(store, number, page, ai):
    suffix = f"/{number}"
    pr = await pull_api(store, suffix)
    if pr["state"] != "open":
        raise HTTPException(409, "Pull request closed. Refresh the list.")
    sha = pr["head"]["sha"]
    rows = await pull_api(store, suffix + "/files", page=page, per_page=30)
    latest = await pull_api(store, suffix)
    if (
        latest["head"]["sha"] != sha
        or latest["base"]["sha"] != pr["base"]["sha"]
        or latest["state"] != "open"
    ):
        raise HTTPException(
            409, "Pull request changed during review. Refresh and retry."
        )
    files = []
    snippets = []
    allowed = set()
    findings = []
    budget = 30000
    for row in rows:
        path = row["filename"]
        patch = row.get("patch") or ""
        readable = eligible(path) and row["status"] != "removed"
        scanned = 0
        if readable and patch and len(patch) <= 100000 and len(files) < 30:
            for line, code in added_lines(patch):
                scanned += 1
                if len(findings) < 50:
                    for severity, msg, tip in inspect_line(path, code):
                        findings.append(
                            Finding(
                                path=path,
                                line=line,
                                severity=severity,
                                message=msg,
                                suggestion=tip,
                            )
                        )
                if ai and budget >= len(code) + len(path) + 40:
                    snippets.append(dict(path=path, line=line, code=code))
                    allowed.add((path, line))
                    budget -= len(code) + len(path) + 40
        files.append(
            dict(
                path=path,
                status=row["status"],
                added=row["additions"],
                removed=row["deletions"],
                scanned=scanned,
                editable=readable,
            )
        )
    total = sum(f["scanned"] for f in files)
    checks = ["Exercise each modified behavior and its failure path."]
    if not any(
        re.search(r"(^|[/_.-])(tests?|specs?)([/_.-]|$)", f["path"]) for f in files
    ):
        checks.append("No test file detected on this page. Check regression coverage.")
    usage = []
    summary = f"Checked {total} added lines in {len(files)} files on this page."
    if ai:
        if not snippets:
            raise HTTPException(422, "No supported added lines for model review.")
        extra = await generate(
            Review,
            "Review added lines for concrete correctness issues. Cite only supplied paths and line numbers. No claims of test execution.",
            snippets,
            usage,
        )
        findings.extend(f for f in extra.findings if (f.path, f.line) in allowed)
        summary += " " + extra.summary
        checks.extend(extra.tests)
    findings.sort(key=lambda f: ("High", "Medium", "Low").index(f.severity))
    return dict(
        commit=sha,
        files=files,
        summary=summary,
        findings=findings,
        tests=checks,
        changed=pr["changed_files"],
        usage=usage,
        model_lines=len(snippets),
        partial=any(f["scanned"] != f["added"] for f in files) or len(findings) >= 50,
        provider=provider(),
    )


async def snapshot(store, branch, pull=None):
    if pull:
        pr = await pull_api(store, f"/{pull}")
        if pr["state"] != "open":
            raise HTTPException(409, "Pull request closed.")
        return pr["head"]["sha"]
    commit = await gh.request(
        f"/repos/{store.repo.name}/commits/{quote(branch, safe='')}", store.token
    )
    return commit["sha"]


async def sources(store, sha):
    tree = await gh.request(
        f"/repos/{store.repo.name}/git/trees/{sha}", store.token, recursive=1
    )
    paths = {
        n["path"]: n["sha"]
        for n in tree["tree"]
        if n["type"] == "blob"
        and n["mode"] in ("100644", "100755")
        and 0 < n.get("size", 0) <= 60000
        and eligible(n["path"])
    }
    return paths, tree.get("truncated", False)


def cleanup(path, source):
    result = []
    for raw in source.splitlines(keepends=True):
        code = raw.rstrip("\r\n")
        end = raw[len(code) :]
        if path.endswith(".py"):
            code = NONE.sub(
                lambda m: m[1] + ("is" if m[2] == "==" else "is not") + m[3], code
            )
        if not path.endswith((".md", ".rst")):
            code = code.rstrip(" \t")
        result.append(code + end)
    return "".join(result)


def unified(path, old, new):
    def lines(text):
        parts = text.split("\n")
        return [s + "\n" for s in parts[:-1]] + ([parts[-1]] if parts[-1] else [])

    output = []
    for line in difflib.unified_diff(lines(old), lines(new), "a/" + path, "b/" + path):
        output.append(
            line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        )
    return "".join(output)


async def draft_patch(store, branch, task):
    if not eligible(task.path):
        raise HTTPException(422, "Unsupported file")
    sha = await snapshot(store, branch, task.pull)
    if sha != task.commit:
        raise HTTPException(
            409, "Source changed. Refresh and review the latest revision."
        )
    paths, _ = await sources(store, sha)
    if task.path not in paths:
        raise HTTPException(422, "File unavailable, unsupported or over 60 KB.")
    blob = await gh.request(
        f"/repos/{store.repo.name}/git/blobs/{paths[task.path]}", store.token
    )
    try:
        source = base64.b64decode(blob["content"]).decode("utf-8")
        if "\0" in source:
            raise ValueError()
    except ValueError as exc:
        raise HTTPException(422, "UTF-8 text required.") from exc
    usage = []
    tests = ["Inspect the patch, run the repository formatter and relevant tests."]
    if task.mode == "ai":
        if not task.instruction.strip():
            raise HTTPException(422, "Describe the requested change.")
        result = await generate(
            Proposal,
            "Propose the requested edit. Return the complete revised text of this file only in source. Never claim tests ran.",
            dict(path=task.path, source=source, request=task.instruction),
            usage,
        )
        new = result.source
        summary = result.summary
        tests = result.tests
    elif task.mode == "replace":
        if not task.before or source.count(task.before) != 1:
            raise HTTPException(
                422, "Enter an exact snippet that occurs once in the selected file."
            )
        new = source.replace(task.before, task.after, 1)
        summary = "Replaced one exact match."
    else:
        new = cleanup(task.path, source)
        summary = "Applied local whitespace and Python None comparison rules."
    if not new.strip() or "\0" in new:
        raise HTTPException(422, "Invalid replacement.")
    if source == new:
        raise HTTPException(422, "No changes found. Try a different edit.")
    patch = await asyncio.to_thread(unified, task.path, source, new)
    return dict(
        path=task.path,
        commit=sha,
        diff=patch,
        summary=summary,
        tests=tests,
        usage=usage,
    )
