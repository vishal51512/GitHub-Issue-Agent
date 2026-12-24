# IssuePilot AI

Explore open GitHub issues, identify relevant code, and review implementation plans. Optional coding runs require separate approval for the plan, generated diff and draft PR. The existing terminal agent and one-time Gmail digest still work independently.

**Development build.** The six phases are implemented to varying depths. Read [verification and limitations](docs/verification.md) before granting repository access. See [deployment and security](docs/deployment.md) for setup.

![IssuePilot dashboard with test data](docs/dashboard.png)

The dashboard screenshot uses example issues from the browser test.

<details><summary>Sign-in screen</summary>

![Sign in to IssuePilot](docs/signin.png)
</details>

```mermaid
flowchart LR
  Browser[React SPA] -->|HTTPS and session cookie| API[FastAPI]
  API --> GitHub
  API --> Redis[Usage limits]
  API --> DB[(PostgreSQL)]
  DB <--> Worker[Queue worker]
  Worker -->|Shallow bare fetch| GitHub
  Worker --> BGE[BGE and FAISS]
  API --> BGE
  API --> Planner[LangGraph planner]
  Planner --> Model[Gemini or Groq]
  Worker --> Model
  Worker -->|Filtered files only| Sandbox[Optional isolated Docker runner]
  API -->|Approved draft only| GitHub
```

1. Install the GitHub App and choose a repository in the dashboard.
2. **Analyze page** estimates issue categories, priority and complexity. **Index repository** builds a searchable snapshot asynchronously.
3. Expand an analyzed issue and choose **Create plan**. Compare proposed changes with the cited source before approval.
4. Review test output and the diff before publishing any draft. Sandbox execution and publishing are disabled by default.

## All repositories

Open **Issues** or choose **All repositories** in the header to see open issues across all accessible GitHub App installations. Use **Manage access** to include missing repositories. Search loaded titles, repositories, authors, issue numbers and labels. Priority and type filters use existing analyses. Choose **View repository issues** to analyze a single repository.

The inbox sorts by recent updates and checks up to eight active repositories per batch. The first 50 open GitHub records per repository can include pull requests, which are filtered out. Use **Load older** for subsequent pages and **Show more issues** to expand the visible list. Body previews stop at 4,000 characters. Opening the inbox does not send any content to an AI provider.

## Personal AI settings

1. Sign in, open **Settings → AI providers → General AI** and select Gemini or Groq. Enter a model ID supported by your account and a key from [Google AI Studio](https://aistudio.google.com/apikey) or [Groq Console](https://console.groq.com/keys). Save the general model to enable AI for issues, planning, PR reviews and coding. The first request checks provider availability.
2. To use a different provider or model for patches and coding runs, save separate credentials under **Coding agent**. Remove that override to reuse General AI. Queued coding jobs use settings active when the worker starts.
3. To replace a key, save a new one. Leave the key blank to change models within the same provider. Changing providers requires a new key. Removing the general key restores server defaults (local by default). Removing a saved key does not revoke it at the provider.

The server encrypts personal keys with the application encryption key. Authentication determines the account. The API only returns provider and model names. Deleting an account also removes its settings. Keep the server encryption key private and stable. Deploy the Alembic migration before updating the API or worker.

## Pull request review and coding agent

In GitHub App settings, grant **Pull requests → Read-only** and **Contents → Read-only**. Approve the permission update for the installation if prompted.

- Open **Pull requests → Review changes**. Local checks inspect supported added lines for conflict markers, debugging statements, whitespace and common Python mistakes. Each report covers up to 30 files. GitHub limits enumeration to 3,000 files. Deleted lines, unsupported paths and unavailable or large patches can hide problems. Check the full diff manually.
- Select **Draft fix** on a finding, or open **Coding agent** for the default branch. Choose a UTF-8 source file up to 60,000 bytes. Local cleanup trims trailing whitespace outside Markdown and reStructuredText and rewrites simple Python None comparisons. Use exact replacement for a unique snippet. These rules can affect strings, so inspect every change.
- Download the patch and run `git apply --check issuepilot.patch` on the displayed revision before applying it and running tests. The app refuses a stale source revision. This workflow runs no code, posts no comments and writes nothing to GitHub.
- Optional AI review sends a bounded selection of added lines to the configured provider. AI edits send the selected file and instructions. Check for sensitive content before confirming. Select a personal provider in **Settings → AI providers**. Provider charges may apply. These on-demand responses are temporary and usage is excluded from historical totals.

## GitHub Issue Agent CLI

A read-only Python 3.10+ CLI and Codex skill. No packages or checkout required.

```sh
python3 agent.py pallets/flask --list
python3 agent.py pallets/flask
python3 agent.py pallets/flask --issue 6146 --json
python3 agent.py owner/repo --label bug --limit 3
python3 -m unittest -v
```

Replace the example number with a currently open issue. Listing returns up to ten issues by default. Planning defaults to the newest match. The agent pages past pull requests and reads the default branch tree once per run. Set GITHUB_TOKEN or GH_TOKEN for private repositories or higher rate limits. Use read access to metadata, issues and contents.

## Planning modes

* The default extracts up to four issue lines plus the title, prioritizing tasks and expected behavior. It ranks paths by rare terms and filename mentions, reads up to eight matching blobs per issue, and cites relevant lines. Plans use code or documentation templates. This can miss indirect dependencies, unusual file types, large files and terms absent from paths. A path without excerpts has only filename evidence. GitHub may truncate large trees. The CLI does not read comments.
* For deeper analysis in Codex, copy this folder into ~/.agents/skills/issue-agent and start a new session. Try “Use $issue-agent to plan the newest open issue in pallets/flask.” The skill guides Codex through callers, tests, discussion and project conventions.
* For standalone synthesis set OPENAI_API_KEY and append `--model gpt-4.1-mini` or another Responses API model supporting structured outputs. This sends repository metadata, candidate file paths, source excerpts and up to 16,000 issue body characters to OpenAI and may incur costs. Use only with permission. The agent validates returned candidate paths. Review model claims and treat all report content as untrusted before sharing or acting on it.

The CLI writes Markdown or JSON to standard output. It never changes the repository or posts to GitHub. See [an example draft](example.md).

## Email yourself an issue report

Set GMAIL_ADDRESS to your own Gmail account and GMAIL_APP_PASSWORD to a Google app password using your local secret manager. Google requires two-step verification and some accounts disallow app passwords. Never commit credentials or use your regular Gmail password.

```sh
python3 agent.py vishal51512/GitHub-Issue-Agent --email
python3 agent.py owner/repo --limit 5 --email
python3 agent.py owner/repo --issue 123 --email
```

Each invocation sends one plain-text report over Gmail SMTP with TLS to the authenticated address. The default email covers up to ten newest matching issues, including source excerpts. Only send content you can share with Gmail. No schedule is enabled. Empty results produce a status email.

Planning reports sort by estimated difficulty. Explicit difficulty labels take precedence. High-risk title terms such as migrations suggest Hard, good first issues and documentation titles suggest Easy, and other issues default to Medium. Review the rationale before picking work. The discovery-only --list mode skips planning and email.

## IssuePilot AI API

Use Python 3.12, PostgreSQL 16 and a GitHub App with metadata, issues, contents and pull requests read access. Set its user authorization callback to your HTTPS origin followed by `/auth/github/callback`. Copy .env.example to .env, set the App fields and use an absolute path to the PEM file outside this repository. Generate ENCRYPTION_KEY with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Use a random hex database password.

Install requirements.txt, run `alembic upgrade head`, then `uvicorn issuepilot.main:app --no-access-log` behind a same-origin HTTPS proxy that omits query strings from logs. Alternatively use `docker compose run --rm api alembic upgrade head` then `docker compose up -d`. Ensure the container user can read the key. Interactive reference at /docs.

Sign in at /auth/github/login, use /api/me for the install link, then list /api/installations and /api/repositories?installation_id=ID before requesting issues. Use page starting at 1. GitHub issue pages can be short or empty after excluding pull requests. Use comments=true for the first 100 comments and the comments endpoint for subsequent pages. Send Origin and X-CSRF-Token from /api/me for mutations. Sessions expire after at most eight hours. Sign in again on 401, respect Retry-After on 429. Keep the encryption key separate from backups.

### Issue analysis

POST /api/analysis/OWNER/REPO processes one page of ten GitHub results. GET /api/analysis/issues/N and /api/analysis/duplicates/N require repository_id. Use /api/analysis/statistics/OWNER/REPO and /api/analysis/priority/OWNER/REPO for cached results. Refresh after edits. Old snapshots can include closed issues. Scores and priorities are estimates.

PROVIDER=local uses basic title rules. For structured inference choose gemini or groq and supply its model and key. Only enable this with permission to send issue and code data to that provider. Set input and output prices in USD per million tokens for cost estimates. Missing prices produce null. The ONNX loader downloads BGE small English v1.5 on first use. FAISS compares normalized vectors, suggesting pairs at cosine 0.85 or above for human review.

### Indexing

Run `python -m issuepilot.worker` separately for the PostgreSQL job queue. POST /api/repositories/ID/index with optional ref (branch or full commit), poll /api/repositories/ID/jobs, then use /structure, /symbols or /search?q=...&language=python under the repository URL. Related code uses /api/issues/N/related-code?repository_id=ID. Analyze the issue first.

The worker fetches a shallow bare Git snapshot over HTTPS, without checkout or execution. Limits include 100 MB Git pack, 600 text files, 5 MB aggregate and 200 KB per file. Indexing reuses unchanged hashes. Structure includes manifest excerpts. Dependency edges estimate symbol references by name. Search scores combine cosine similarity with a small edge bonus, and indicate relevance only. Treat private source, analyses and embeddings as sensitive database content.

### Planning and review

POST /api/planner/N?repository_id=ID. The seven LangGraph steps store per-node outputs and a run trace in PostgreSQL. GET /api/planner/runs/RUN and /result with the same repository_id. POST to /approve or /reject on that run after reviewing evidence and compatibility. Local plans are templates. Validation checks paths, manifest references and acceptance test coverage. It cannot establish semantic correctness or package compatibility. No code changes occur on plan approval.

### Optional coding worker

Use only on a dedicated isolated worker machine with rootless Docker, cgroup v2 limits, and restricted egress. Never give the API a Docker socket. Build `docker build -t issuepilot-runner:local runner` there and set ENABLE_SANDBOX=yes only for that worker. Leave unset to block tests. Configure a remote model for edits. The worker passes a filtered text snapshot to a networkless ephemeral container via stdin. Never index repositories containing credentials. The runner supports stdlib Python or pytest projects with no extra packages. Formatting and lint must already pass.

POST /api/coding/RUN/start?repository_id=ID&suite=unittest after plan approval. Poll /status and /diff. Cancel discards staged output at the next checkpoint. In-flight operations may finish. Review the exact diff, tests, AI risks and possible CI side effects. POST /approve then separately /create-draft-pr with repository_id. Requires push access and App contents and pull requests write permissions. Only current default branch snapshots qualify. Existing Python and Markdown/reST files only. Changes stay in PostgreSQL until publication. No merge operation. If GitHub fails after branch creation, inspect and clean up that branch manually. Use only for trusted users on reviewed repositories.
