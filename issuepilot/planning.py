import time
import uuid
from typing import TypedDict

from fastapi import HTTPException
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy
from pydantic import BaseModel, Field

from .db import Checkpoint, IssueAnalysis, PlanRun, RepositoryIndex
from .index import search
from .intelligence import generate, model_config


class Hypothesis(BaseModel):
    explanation: str
    evidence: str
    file: str
    confidence: float = Field(ge=0, le=1)
    validation: str


class Proposal(BaseModel):
    affected_files: list[str] = Field(min_length=1)
    implementation_steps: list[str] = Field(min_length=1)
    risks: list[str]
    dependencies: list[str]
    confidence: float = Field(ge=0, le=1)


class Checks(BaseModel):
    test_cases: list[str] = Field(min_length=1)


class State(TypedDict, total=False):
    summary: str
    criteria: list
    constraints: list
    commit: str
    hits: list
    hypotheses: list
    proposal: dict
    tests: list
    errors: list


async def plan(store, number):
    analysis = await store.get(IssueAnalysis, number)
    index = await store.get(RepositoryIndex, "current")
    if not analysis or not index:
        raise HTTPException(409, "Analyze issue and index repository first")
    estimate = analysis["estimate"]
    usage = []
    remote = model_config()[0] != "local"
    run_id = str(uuid.uuid4())

    def understand(state):
        return dict(
            summary=estimate["summary"],
            criteria=estimate["acceptance"]
            or [estimate["expected"] or estimate["summary"]],
            constraints=estimate["missing"],
        )

    def context(state):
        return dict(commit=index["commit"])

    async def retrieve(state):
        return dict(hits=await search(store, state["summary"]))

    async def hypothesis(state):
        hit = state["hits"][0]
        h = Hypothesis(
            explanation="The behavior may originate near the matched code. Confirm before editing.",
            file=hit["path"],
            evidence=hit["excerpt"][:180],
            confidence=0.3,
            validation="Reproduce " + state["summary"] + " and trace the caller.",
        )
        if remote:
            h = await generate(
                Hypothesis,
                "Propose a tentative cause using only cited evidence.",
                state,
                usage,
            )
        return dict(hypotheses=[h.model_dump()])

    async def implement(state):
        hit = state["hits"][0]
        symbol = next((s["name"] for s in hit["symbols"]), f"line {hit['line']}")
        p = Proposal(
            affected_files=[hit["path"]],
            implementation_steps=[
                f"Trace {symbol} in {hit['path']} to reproduce {state['summary']}",
                *[
                    f"Update the responsible path to satisfy {c}"
                    for c in state["criteria"]
                ],
            ],
            dependencies=[],
            risks=["Check related callers and existing interfaces"],
            confidence=0.35,
        )
        if remote:
            p = await generate(
                Proposal,
                "Order edits by function and file, address every criterion. Use only retrieved paths and existing manifest names for dependencies.",
                dict(state, manifests=index["dependencies"]),
                usage,
            )
        return dict(proposal=p.model_dump())

    async def tests(state):
        cases = [
            "Unit test the affected symbol with invalid input",
            "Integration test the calling path",
            "Run related regression tests: " + ", ".join(index["tests"][:4]),
        ]
        if remote:
            cases = (
                await generate(
                    Checks,
                    "Design unit, integration, regression and boundary tests.",
                    state,
                    usage,
                )
            ).test_cases
        return dict(
            tests=cases + ["Acceptance check — " + c for c in state["criteria"]]
        )

    def validate(state):
        errors = []
        if not state["hits"]:
            return dict(errors=["No supporting evidence"])
        p = state["proposal"]
        if any(
            f not in index["hashes"]
            for f in p["affected_files"] + [h["file"] for h in state["hypotheses"]]
        ):
            errors.append("Unknown path")
        if any(d not in index["dependencies"] for d in p["dependencies"]):
            errors.append("Unverified dependency")
        if any(not any(c in t for t in state["tests"]) for c in state["criteria"]):
            errors.append("Missing acceptance test")
        return dict(errors=errors)

    graph = StateGraph(State)
    nodes = dict(
        understand=understand,
        context=context,
        retrieve=retrieve,
        hypothesis=hypothesis,
        implement=implement,
        tests=tests,
        validate=validate,
    )
    for name, fn in nodes.items():
        graph.add_node(
            name, fn, retry_policy=RetryPolicy(max_attempts=2, retry_on=TimeoutError)
        )
    for a, b in [
        (START, "understand"),
        ("understand", "context"),
        ("context", "retrieve"),
        ("hypothesis", "implement"),
        ("implement", "tests"),
        ("tests", "validate"),
        ("validate", END),
    ]:
        graph.add_edge(a, b)
    graph.add_conditional_edges(
        "retrieve", lambda state: "hypothesis" if state["hits"] else "validate"
    )
    state = {}
    trace = []
    async for update in graph.compile().astream({}, stream_mode="updates"):
        for name, delta in update.items():
            state.update(delta)
            trace.append(dict(node=name, at=time.time()))
            await store.put(Checkpoint, run_id + ":" + name, delta)
    result = dict(
        issue_summary=state["summary"],
        root_cause_hypotheses=state.get("hypotheses", []),
        test_cases=state.get("tests", []),
        **state.get("proposal", {}),
    )
    data = dict(
        id=run_id,
        number=number,
        status="invalid" if state["errors"] else "pending",
        errors=state["errors"],
        trace=trace,
        result=result,
        usage=usage,
        commit=state["commit"],
        fingerprint=analysis["fingerprint"],
    )
    await store.put(PlanRun, run_id, data)
    return data
