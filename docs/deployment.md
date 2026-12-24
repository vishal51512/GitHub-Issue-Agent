# Deployment and security

## Local service

Use Linux with Docker Compose v2 and a working HTTPS reverse proxy. For source development use Python 3.12, Node 24, Git, util-linux, libgomp, PostgreSQL 16 and Redis 7. Build the SPA before starting FastAPI so it mounts web/dist. Hash routing keeps browser paths on the same origin.

1. Create a GitHub App. Set the homepage to your exact HTTPS origin and the authorization callback to ORIGIN/auth/github/callback. Use read-only repository metadata, issues and contents permissions initially. Disable webhooks. Set the installation setup URL to the homepage. Do not enable OAuth during installation. IssuePilot signs users in separately. Choose only repositories you have permission to process.
2. Copy .env.example to .env outside version control. Supply the numeric App ID, slug, client ID, client secret and absolute path to its PEM. Restrict access to this file. Supply ORIGIN without a trailing slash. Generate the encryption key as described in the README and use a random long POSTGRES_PASSWORD containing only hex characters. Compose supplies internal database and Redis URLs. For development outside Compose set DATABASE_URL and REDIS_URL manually.
3. Run the commands below. Configure your HTTPS proxy to forward to 127.0.0.1:8000 and suppress sensitive request headers, bodies and query strings in logs. Only trust forwarded headers from your proxy. Don't expose PostgreSQL or Redis to the internet.
4. Sign in, install the app and refresh. Check /health and /docs. The first analysis or index needs outbound HTTPS for the pinned BGE tokenizer and model. Set BGE_CACHE to a writable persistent directory to avoid repeated downloads. Keep credentials out of repository snapshots.

```sh
docker compose build
docker compose run --rm api alembic upgrade head
docker compose up -d
docker compose ps
```

The API and worker are distinct processes. Each queue item is claimed with PostgreSQL SKIP LOCKED. Index and code jobs re-check GitHub access. Monitor failed or stuck jobs. Worker interruption may leave a running record requiring operator investigation. Never automatically retry publication. Analysis and planning are synchronous HTTP operations. Configure appropriate proxy timeouts.

## Render

Review render.yaml and current compute prices before provisioning. Use a shared region and enough RAM for ONNX, FAISS and the database. A paid worker and pre-deploy migrations may incur costs. Connect the repository and select the branch under review. Populate the same OAuth settings, origin and encryption key on both services. Add app.pem as a secret file on the worker. It is also needed on the API if using draft publishing. Do not commit secrets. Keep the default provider local until the data owner authorizes external inference. Choose a model supporting JSON objects and provide its API key and pricing on both services as needed.

The blueprint uses private Postgres and Key Value connections. Check migrations and health before enabling traffic. The workflow verifies pushes to main and pull requests. Manual dispatch on main can invoke the API and worker deploy hooks after checks pass. Store RENDER_API_DEPLOY_HOOK and RENDER_WORKER_DEPLOY_HOOK as protected production environment secrets. Require reviewer approval in GitHub. Verify both deploy statuses in Render. Hooks only trigger deployments. Restore a database backup or deploy the previous compatible revision if needed.

## Security checklist before public use

- [ ] Exercise real OAuth login, installation changes, revocation and expiry with two independent GitHub users. Review app permissions and access logs. Delete local data with Settings and separately revoke the app in GitHub.
- [ ] Use HTTPS, secure backups, storage encryption, short retention and separate secret management. Protect all indexed files, logs and model outputs. Token values are encrypted in PostgreSQL. Indexed source text is not individually encrypted. Account deletion cascades through local artifacts but excludes backups, GitHub and provider copies.
- [ ] Configure edge rate limits and private Redis. DAILY_UNITS defaults to 10,000 per user per UTC day when Redis is configured. A POST uses 10 units and a read uses one. The local IP guard is per API process. Review quota accuracy, provider costs and logs before considering billing.
- [ ] Restrict egress to trusted services. Enable monitoring on structured request logs, worker failures and queue age. Verify the secrets policy and source exclusions on your own repositories. Do not index repositories containing secrets.
- [ ] Keep ENABLE_CODING=no on the API and ENABLE_SANDBOX=no on workers until an independent security review and actual sandbox tests pass. Standard Render workers lack a dedicated Docker daemon. Use a separate hardened machine for this option and ensure it is the only job consumer. Never mount a host Docker socket into the public service.
- [ ] For a reviewed deployment only, follow the runner instructions in the README. Set ENABLE_CODING=yes on the API, ENABLE_SANDBOX=yes on the dedicated worker. Confirm effective memory, CPU, process, network and timeout controls. Add contents and pull request write access only if publishing is needed. Protect branches and CI secrets. Review PR-triggered workflows.
- [ ] Run dependency scans, test recovery and load-test large inputs and concurrent tenant access. Never enable automatic merges.

## Vercel frontend

Deploy branch issuepilot-ai with root directory web, framework Vite, Node 24, and output dist. With no BACKEND_URL the Vercel build displays the landing page and a sample dashboard screenshot. For live sign-in deploy the FastAPI service and database separately, set BACKEND_URL in Vercel Production to the API HTTPS origin with no path, then redeploy. Set ORIGIN on the API to your production Vercel origin and register that origin plus /auth/github/callback on GitHub. Vercel proxies /api and /auth to the backend. Keep GitHub and AI credentials on the backend only.

### IssuePilot's free Singapore deployment

The Render Docker web service on branch issuepilot-ai uses the Supabase session pooler over TLS on port 5432. PRIVATE_SCHEMA=true selects the private issuepilot schema. The dedicated issuepilot_app login has data access only. Run future migrations separately as an administrator with the same search path. Generate the SQL for the installed revision with `alembic upgrade CURRENT_REVISION:head --sql` and grant the runtime role only the necessary privileges on new objects. Keep DATABASE_URL and ENCRYPTION_KEY private and stable.

The health check at /api/health reads the users table without returning user data. Until GitHub is configured, the frontend offers a dashboard screenshot and authentication endpoints return 503. Set APP_ID, APP_SLUG, CLIENT_ID and CLIENT_SECRET in the Render service environment and add the GitHub App private key as a secret file named app.pem. Register https://issuepilot-ai-ten.vercel.app/auth/github/callback as the GitHub App callback. The API defaults to local analysis. Optional model keys and model names belong on Render.

Free web services can sleep. The separate indexing and coding worker and Redis are not included in this deployment. Avoid provisioning the managed services in render.yaml unless you have reviewed pricing.

Supabase TLS uses verify-full with PGSSLROOTCERT=/app/issuepilot/supabase-ca.crt. The included [Supabase Root 2021 CA](https://supabase-downloads.s3-ap-southeast-1.amazonaws.com/prod/ssl/prod-ca-2021.crt) is a public certificate. Replace it with the trusted CA from Supabase Database Settings on rotation or before April 26, 2031. The session pooler connection uses port 5432 and the issuepilot_app login qualified by project reference. Render uses PORT=8000. The /api/health route on the frontend proxies to the same database check as /health on Render.
