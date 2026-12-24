import asyncio
import base64
import hashlib
import importlib
import os
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import PurePosixPath

from fastapi import HTTPException
from tree_sitter import Language, Parser

from .db import CodeChunk, CodeFile, CodeSymbol, DependencyEdge, RepositoryIndex
from .github import installation_token
from .intelligence import embed, nearest

LANG = {
    "py": "python",
    "js": "javascript",
    "jsx": "javascript",
    "ts": "typescript",
    "tsx": "typescript",
    "java": "java",
    "cpp": "cpp",
    "hpp": "cpp",
    "cc": "cpp",
    "h": "cpp",
}


def valid(path):
    return bool(re.fullmatch(r"[a-zA-Z0-9_.@+ /-]{1,240}", path)) and all(
        x not in ("", ".", "..", ".git", "node_modules", "vendor", "dist", "build")
        for x in path.split("/")
    )


def git(root, token, *args):
    auth = base64.b64encode(("x-access-token:" + token).encode()).decode()
    env = dict(
        PATH="/usr/bin:/bin",
        HOME=root,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="https",
    )
    if os.getenv("HTTPS_PROXY"):
        env["https_proxy"] = os.environ["HTTPS_PROXY"]
    if token:
        env.update(
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="http.extraHeader",
            GIT_CONFIG_VALUE_0="Authorization: Basic " + auth,
        )
    return subprocess.run(
        [
            "prlimit",
            "--fsize=104857600",
            "--as=1073741824",
            "--",
            "git",
            "-c",
            "http.followRedirects=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        cwd=root,
        env=env,
        timeout=90,
        check=True,
        capture_output=True,
    ).stdout


def acquire(name, ref, token):
    if (
        not re.fullmatch(r"[\w.-]+/[\w.-]+", name)
        or not re.fullmatch(r"[\w][\w./-]{0,199}", ref)
        or ".." in ref
    ):
        raise ValueError("Invalid ref")
    with tempfile.TemporaryDirectory() as root:
        git(root, "", "init", "--bare")
        git(
            root,
            token,
            "fetch",
            "--depth=1",
            "--no-tags",
            "https://github.com/" + name + ".git",
            ref,
        )
        sha = git(root, "", "rev-parse", "FETCH_HEAD^{commit}").decode().strip()
        files = {}
        total = 0
        for entry in git(root, "", "ls-tree", "-rlz", sha).split(b"\0"):
            if not entry:
                continue
            info, path = entry.decode(errors="replace").split("\t", 1)
            mode, kind, oid, size = info.split()
            if (
                not mode.startswith("100")
                or not valid(path)
                or any(part.startswith(".") for part in path.split("/"))
                or path.lower().endswith((".pem", ".key", ".p12", ".pfx", ".env"))
                or int(size) > 200000
            ):
                continue
            total += int(size)
            if total > 5000000 or len(files) >= 600:
                raise ValueError("Repository exceeds indexing budget")
            raw = git(root, "", "cat-file", "blob", oid)
            if b"\0" not in raw:
                files[path] = raw.decode(errors="replace").replace("\x00", "")
        return sha, files


def parse(path, source):
    ext = path.split(".")[-1]
    language = LANG.get(ext)
    symbols, imports = [], []
    if language:
        module = importlib.import_module("tree_sitter_" + language)
        fn = {"ts": "language_typescript", "tsx": "language_tsx"}.get(ext, "language")
        parser = Parser(Language(getattr(module, fn)()))
        stack = [parser.parse(source.encode()).root_node]
        while stack:
            node = stack.pop()
            stack.extend(reversed(node.named_children))
            if node.type.startswith(("import", "preproc_include")):
                imports.append(node.text.decode()[:200])
            if node.type in (
                "class_definition",
                "class_declaration",
                "class_specifier",
                "function_definition",
                "function_declaration",
                "method_definition",
                "method_declaration",
            ):
                name = node.child_by_field_name("name") or node.child_by_field_name(
                    "declarator"
                )
                if name:
                    symbols.append(
                        dict(
                            name=name.text.decode().split("(")[0][:100],
                            kind=node.type,
                            line=node.start_point.row + 1,
                            signature=node.text.decode().splitlines()[0][:240],
                        )
                    )
    return dict(language=language, symbols=symbols, imports=imports)


async def build(store, sha, files):
    previous = await store.get(RepositoryIndex, "current") or {}
    hashes = {p: hashlib.sha256(src.encode()).hexdigest() for p, src in files.items()}
    parsed = {}
    manifests = {}
    for path, src in files.items():
        if hashes[path] == previous.get("hashes", {}).get(path):
            parsed[path] = await store.get(CodeSymbol, path)
        else:
            parsed[path] = await asyncio.to_thread(parse, path, src)
            await store.put(CodeFile, path, dict(source=src))
            await store.put(CodeSymbol, path, parsed[path])
            chunks = [
                dict(line=1 + src.count("\n", 0, i), text=src[i : i + 1200])
                for i in range(0, len(src), 1100)
            ]
            vectors = (
                await asyncio.to_thread(
                    embed, [path + "\n" + c["text"] for c in chunks]
                )
                if chunks
                else []
            )
            await store.put(
                CodeChunk,
                path,
                dict(parts=[dict(c, vector=v) for c, v in zip(chunks, vectors)]),
            )
        if PurePosixPath(path).name in (
            "requirements.txt",
            "requirements.in",
            "package.json",
            "pom.xml",
            "pyproject.toml",
            "CMakeLists.txt",
        ):
            manifests[path] = src[:5000]
    names = {}
    for p, row in parsed.items():
        for name in [PurePosixPath(p).stem] + [s["name"] for s in row["symbols"]]:
            names.setdefault(name, set()).add(p)
    edges = {}
    for p, src in files.items():
        refs = set(re.findall(r"\b[A-Za-z_]\w+\b", src)) & names.keys()
        edges[p] = sorted({f for n in refs for f in names[n] if f != p})[:50]
        await store.put(DependencyEdge, p, dict(paths=edges[p]))
    info = dict(
        commit=sha,
        hashes=hashes,
        files=list(files),
        languages=dict(
            Counter(v["language"] for v in parsed.values() if v["language"])
        ),
        dependencies=manifests,
        frameworks=[
            n
            for n in ("fastapi", "flask", "django", "react", "vue", "spring", "express")
            if n in str(manifests).lower()
        ],
        tests=[p for p in files if re.search("test|spec", p)],
        entrypoints=[
            p for p in files if re.search(r"(^|/)(app|main|index|server)\.", p)
        ],
        config=[
            p for p in files if p.endswith((".json", ".toml", ".yaml", ".ini", ".yml"))
        ],
    )
    await store.put(RepositoryIndex, "current", info)
    return dict(commit=sha, files=len(files))


async def index_repo(store, ref):
    token = await installation_token(store.repo.installation, store.repo.id)
    sha, files = await asyncio.to_thread(acquire, store.repo.name, ref, token)
    return await build(store, sha, files)


async def search(store, q, language=None, limit=6):
    info = await store.get(RepositoryIndex, "current")
    if not info:
        raise HTTPException(409, "Index this repository first")
    parts = []
    chunks = await store.all(CodeChunk)
    symbols = await store.all(CodeSymbol)
    edges = await store.all(DependencyEdge)
    for path in info["files"]:
        if language and symbols[path]["language"] != language:
            continue
        for chunk in chunks[path]["parts"]:
            parts.append((path, chunk))
    vector = (await asyncio.to_thread(embed, [q]))[0]
    matches = nearest([c["vector"] for _, c in parts], vector, limit * 4)
    hits = {}
    for i, score in matches:
        p, c = parts[i]
        if p in hits:
            continue
        hits[p] = dict(
            path=p,
            line=c["line"],
            excerpt=c["text"],
            confidence=max(0, min(1, score)),
            symbols=symbols[p]["symbols"][:12],
            reason="BGE similarity to query",
        )
    for p, hit in hits.items():
        related = set(edges[p]["paths"]) & hits.keys()
        if related:
            hit["confidence"] = min(1, hit["confidence"] + 0.03)
            hit["reason"] += " and possible symbol links to " + ", ".join(
                sorted(related)[:2]
            )
    return sorted(hits.values(), key=lambda h: -h["confidence"])[:limit]
