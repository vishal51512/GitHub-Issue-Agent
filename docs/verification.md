# Verification and limits

Use disposable PostgreSQL and Redis databases. Test fixtures create synthetic identities and delete their data. Never point the tests at a shared application database. Complete .env using the deployment guide. For CI the workflow supplies placeholder configuration and generates temporary keys.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt pytest
export TEST_DATABASE_URL=postgresql+asyncpg://localhost/issuepilot_test
export TEST_REDIS_URL=redis://localhost:6379/15
DATABASE_URL="$TEST_DATABASE_URL" alembic upgrade head
DATABASE_URL="$TEST_DATABASE_URL" alembic check
python -m pytest -q -s
python -m unittest -v
docker compose config -q
cd web
npm ci
npm test
npm run build
npx playwright install chromium
npx vite preview --port 4173
```

In another terminal run `cd web && node e2e.mjs`. Set CHROMIUM to an existing executable to reuse a local browser. The script intercepts API calls using fixtures and writes the documentation screenshots. Run `npm audit` and `pip-audit -r requirements.txt` for current advisory data.

## Local results

| Area | Evidence | Remaining limitations |
|---|---|---|
| Identity | State replay, wrong state, CSRF, encrypted credentials, signed JWTs, renewed token requests, revocation and tenant isolation tested against local PostgreSQL | OAuth and installation APIs used fixtures. Verify real installation permissions and callback URLs before rollout. |
| Analysis | Title rules matched 8 of 10 labels. Pinned BGE model and FAISS correctly separated two positive and two negative pairs at 0.85 | Tiny hand-labeled dataset. No production accuracy estimate. Gemini and Groq response parsing used mocks. Cost totals cover returned usage only. |
| Index | Five Tree-sitter language fixtures, three of three expected files ranked first, real HTTPS fetch from the public agent repository and three first-place retrieval checks against its main branch | Retrieval examples are synthetic. Index is a bounded text snapshot. Edges use identifier overlap and can be ambiguous. Superseded artifacts are retained until account deletion. |
| Planner | Seven-node trace, expected path and approval transition tested | Node outputs persist on successful completion. There is no mid-node recovery after process loss. Human review must verify dependencies, root causes and completeness. |
| Coding | Denied paths, disabled runner, approval order, cancellation, sandbox flags, failed exits, stale base rejection and draft-only API calls tested | Test generation, container execution and GitHub writes were simulated. The local Docker daemon lacked required cgroups. No privileged execution or live PR. |
| Dashboard | Production frontend compilation, filter test, Chromium sign-in view and fixture navigation, search, expansion and mobile width | Browser tests use API fixtures. Run live provider, worker and browser tests in staging. |

On commit f7a9cf2 the Python search ranked digest.py first for Gmail reporting, agent.py for pagination and planner.py for model response parsing. The lookups used test queries, not actual open issues.

The complete local suite included 25 Python tests including a local Redis quota check, one Vitest test and a browser smoke script. Six database revisions applied successfully. Compose and the Render schema were validated. The Docker image built and served the dashboard and OpenAPI schema as a non-root user in a network-disabled smoke test. Dependency scans found no known advisories in the revised lock files at verification time. These checks do not constitute an independent security review. Hosted CI, deployment hooks, load testing, provider billing and production readiness remain unverified.

## Manual staging exercise

1. Use two test GitHub accounts with disjoint installations. Verify the second cannot retrieve the first account's analysis, source or plan, even using a copied URL.
2. Analyze a page twice. Confirm the second run reuses the cache. Edit an issue and check that it reprocesses. Revoke access and verify a subsequent source request fails.
3. Queue a small index and inspect its job. Compare reported symbols with the chosen commit. Generate a plan, reject it and check that execution is blocked.
4. On the approved hardened runner only, exercise both passing and failing changes with no secrets. Attempt cancellation, inspect outputs, confirm quotas and audit logs, and verify that tests cannot reach the network.
5. Use a disposable repository for an explicitly authorized publication check. Verify the branch base, exact diff, draft flag, no merge, and cleanup. Delete both staging accounts and verify database cascades.
