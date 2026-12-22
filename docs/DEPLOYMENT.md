# Deployment

> **Status:** deployed on free tiers, with the account-deletion worker switched off. The app is live at
> <https://financial-decision-engine-tau.vercel.app>. The steps below are how to provision an environment
> from scratch. Hosting choices follow [ADR-0008](decisions/ADR-0008.md) (development tiers; paid plans
> before any external user; weekly `pg_dump`).

Checked on 2026-12-23 with public, unauthenticated requests:

| Check | Result |
|-------|--------|
| Frontend | 200, with `nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer` |
| `GET /api/v1/health` | 200, `database: connected`, `environment: production` |
| `GET /api/v1/me` without a token | 401 `UNAUTHORIZED` |
| API headers | The same three, plus `Cache-Control: no-store` and `X-Request-ID` |
| CORS | The Vercel origin is allowed; another origin is not |
| `/api/v1/docs` and the OpenAPI document | 404, as intended in production |

Signed-in use was confirmed separately: the project owner checked it by hand on the live site, through Supabase
Auth (reported 2026-12-23). Neither check covered the live migration revision or role grants, backups, or the
deletion worker.

## 1. Target architecture

| Part | Host | What runs |
|------|------|-----------|
| Database and Auth | **Supabase** Free, `us-west-1` (PostgreSQL 16 + Auth) | the `app` schema, the nine Alembic revisions, Supabase Auth (JWKS signing keys) |
| API | **Render** Free web service, region **Oregon (US West)** | `uvicorn app.main:create_app --factory` from `backend/` |
| Deletion worker | **Not running.** Needs a paid **Render** background worker, same region | `python -m app.workers.account_deletion` from `backend/` (a separate process; never inside the API) |
| Frontend | **Vercel** Hobby | the Vite build of `frontend/` (static) |

Keep the database close to the Render services (a US West Supabase region) so each request is a short round trip. The browser talks to Supabase **only for Auth** and to
the API for every piece of data.

The four database login roles are separate on purpose: `fde_migrator` (migrations only), `fde_api_role`
(API runtime), `fde_deletion_worker` (worker), `fde_deletion_operator` (manual requeue). Each has its own
connection URL and password. `fde_rls_user`, `fde_integrity_validator` and `fde_deletion_executor` are
`NOLOGIN` roles and never get a password.

## 2. Environment variables

Every variable is documented, with placeholders only, in [`.env.example`](../.env.example). Where each one
belongs:

| Variable | API | Worker | Operator | Frontend (build) | Migration job |
|----------|:---:|:------:|:--------:|:----------------:|:-------------:|
| `APP_ENV` (`production`), `LOG_LEVEL` | yes | yes (`LOG_LEVEL`) | | | |
| `DATABASE_URL` (`fde_api_role`) | yes | | | | |
| `CORS_ALLOWED_ORIGINS` (the exact Vercel origin; no wildcard) | yes | | | | |
| `SUPABASE_URL`, `SUPABASE_JWT_AUDIENCE`, `JWKS_CACHE_TTL_SECONDS` (+ optional `SUPABASE_JWKS_URL`, `SUPABASE_JWT_ISSUER`) | yes | | | | |
| `RATE_LIMIT_*` | yes | | | | |
| `WORKER_DATABASE_URL` (`fde_deletion_worker`) | | yes | | | |
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | | yes | | | |
| `DELETION_WORKER_LEASE_SECONDS`, `DELETION_WORKER_POLL_SECONDS` | | yes | | | |
| `OPERATOR_DATABASE_URL` (`fde_deletion_operator`) | | | yes (on the operator's machine) | | |
| `VITE_API_BASE_URL`, `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY` | | | | yes | |
| `POSTGRES_USER`, `POSTGRES_DB`, `PGHOST`, `PGPORT`, `PGPASSWORD` (bootstrap superuser), `FDE_*_PASSWORD`, `DIRECT_DATABASE_URL` | | | | | yes |

Rules:

* **Never** put `SUPABASE_SERVICE_ROLE_KEY` anywhere but the worker, and never behind a `VITE_` name.
* The frontend only ever receives the **anon** key.
* Use URL-safe passwords (letters, digits, `-`, `_`) so the connection URLs need no percent-encoding.
* The API refuses to start on a missing required value, a wildcard CORS origin or a non-PostgreSQL URL.
* Never commit a real `.env`.

## 3. Provisioning order

Run these once per environment, from a trusted machine with `psql` (PostgreSQL 16 client) and `bash`, in
this order. Passwords come from your secret store; nothing is typed on a command line.

1. **Create the Supabase project** (PostgreSQL 16). Enable Auth with email sign-in and use the project's
   **asymmetric signing keys** (the API accepts RS256/ES256 only and rejects HS256 shared secrets). Note
   the project URL, the anon key and the service role key. Turn off the project's **Data API**: nothing here
   uses it (the API connects to PostgreSQL directly, and the browser uses Auth only).
2. **Bootstrap the roles and schema** as the bootstrap role (a superuser on a self-hosted server; on
   Supabase see §3.1):

   ```bash
   export POSTGRES_USER=<bootstrap-user> POSTGRES_DB=<db> PGHOST=<host> PGPORT=5432 PGPASSWORD=<bootstrap-password>
   export FDE_MIGRATOR_PASSWORD=... FDE_API_ROLE_PASSWORD=... \
          FDE_DELETION_WORKER_PASSWORD=... FDE_DELETION_OPERATOR_PASSWORD=...
   bash infra/postgres/init-roles.sh
   ```

   `init-roles.sh` is idempotent. It fails closed when a password is missing and refuses `BYPASSRLS` on every role.
3. **Migrate through the wrapper, never with a bare `alembic upgrade head`:**

   ```bash
   export DIRECT_DATABASE_URL=postgresql+psycopg://fde_migrator:<password>@<host>:5432/<db>
   bash infra/postgres/run-migrations.sh upgrade head
   ```

   The wrapper grants `fde_migrator` the two temporary memberships that revisions `0004` and `0009` need,
   runs Alembic, **always** revokes them in an `EXIT` trap, and then verifies that no membership or
   `CREATE` privilege is left and that every routine has the expected owner and `EXECUTE` grantees. Its
   last log line must read `verified (no lingering membership, no CREATE on app, ...)`. The expected head is
   `0009_account_deletion_requests`.
4. **Deploy the API** on Render (web service, Oregon):
   * the repository's [`render.yaml`](../render.yaml) Blueprint defines this service (`fde-api`, Oregon, one
     instance); every variable in it is `sync: false`, so you enter the values in the Render dashboard;
   * build: `pip install uv && uv sync --frozen --no-dev` (from `backend/`);
   * start: `uv run --no-dev uvicorn app.main:create_app --factory --host 0.0.0.0 --port $PORT --proxy-headers`;
   * `FORWARDED_ALLOW_IPS=*` is already set in the Blueprint, so uvicorn trusts Render's proxy headers;
   * health check path: `/api/v1/health`;
   * set `APP_ENV=production` (this also turns off `/api/v1/docs` and the OpenAPI document).

   Together with `FORWARDED_ALLOW_IPS`, `--proxy-headers` makes the rate limiter see the real client address for unauthenticated calls instead
   of Render's proxy. Run **one** API instance: the rate-limit counters are per process (see §6).
5. **Deploy the worker** on Render (background worker, same region): same build, start command
   `uv run python -m app.workers.account_deletion`. Give it only the worker variables from §2.
   **The Blueprint ships with this service commented out** so it deploys entirely on Render's free tier:
   background workers need `plan: starter`. Until it is uncommented and re-applied, deletion requests are
   accepted and lock the account but never complete, so enable it **before admitting external users**. A `--once`
   flag runs one pass and exits, which suits a cron job instead of a long-lived worker.
6. **Deploy the frontend** on Vercel (`frontend/vercel.json` sets the SPA rewrite and the baseline security
   headers): root `frontend/`, build `npm ci && npm run build`, output `dist`,
   with the three `VITE_*` variables. Add the resulting origin (and only that) to the API's
   `CORS_ALLOWED_ORIGINS`.
7. **Smoke checks** (by hand): `GET /api/v1/health` returns 200; an unauthenticated `GET /api/v1/me` returns
   401 in the standard error envelope; a response carries `X-Content-Type-Options: nosniff`,
   `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` and `Cache-Control: no-store`; sign in through
   the frontend and open all 13 views.

### 3.1 Supabase specifics (Session Pooler, non-superuser bootstrap)

Supabase's `postgres` role is **not** a superuser (`rolsuper = false`; `rolcreaterole`, `rolreplication`
and `rolbypassrls` are true). `init-roles.sh` and `run-migrations.sh` are written for that:

* `init-roles.sh` gives a non-superuser bootstrap role a temporary `fde_migrator` membership
  (`INHERIT`, `SET`) so it can create and grant on the schema `fde_migrator` owns, and revokes it before
  `COMMIT`. It does not alter Supabase's own `anon` and `authenticated` roles (it still verifies them).
* Through the **Session Pooler** (`aws-1-us-west-1.pooler.supabase.com:5432`) every user name carries the
  project reference: the bootstrap user is `postgres.<project-ref>`, and the application roles connect as
  `fde_migrator.<project-ref>`, `fde_api_role.<project-ref>`, `fde_deletion_worker.<project-ref>` and
  `fde_deletion_operator.<project-ref>`. Inside SQL the roles keep their plain names; the suffix belongs
  only in `POSTGRES_USER` and the connection URLs.
* Set **`POSTGRES_DB=postgres` explicitly**. The scripts default it to the user name, which here would be
  `postgres.<project-ref>`, a database that does not exist.
* Require TLS: `export PGSSLMODE=require` for `psql`, and `?sslmode=require` on every SQLAlchemy URL
  (`DATABASE_URL`, `DIRECT_DATABASE_URL`, `WORKER_DATABASE_URL`, `OPERATOR_DATABASE_URL`).
* Use the Session Pooler (port 5432), not the transaction pooler: the API relies on `SET LOCAL ROLE` and
  session state. The pooler hostname above is an example; take yours from the Supabase dashboard.

```bash
export POSTGRES_USER='postgres.<project-ref>' POSTGRES_DB=postgres PGSSLMODE=require \
       PGHOST=<pooler-host> PGPORT=5432 PGPASSWORD=<postgres-password>
export DIRECT_DATABASE_URL='postgresql+psycopg://fde_migrator.<project-ref>:<password>@<pooler-host>:5432/postgres?sslmode=require'
```

## 4. Backups

Weekly `pg_dump` per ADR-0008, plus the provider's own backups once on a paid plan. No scheduled job is
defined in this repository, so the dumps have to be taken by hand. Test a restore into
a scratch database before relying on it. A restore brings back deletion requests too, so a purged account
whose data reappears from an old dump must be purged again (re-run its deletion request); keep that in
mind when restoring.

## 5. Operator runbook: a deletion stuck in `FAILED`

Account deletion has three steps (ADR-0009). Step 2 (delete the Supabase Auth user) can end in `FAILED`
after a non-2xx/404 answer or a transport error; the worker never retries a `FAILED` request by itself.
Step 3 (the database purge) never ends in `FAILED`: it keeps the request `AUTH_DELETED` and retries with
a growing delay.

1. **Find the request** (as the bootstrap superuser, or any role that can read the table, because the
   operator role itself has no table access):

   ```sql
   SELECT id, user_id, status, failure_stage, failed_at, last_error, requeue_count
   FROM app.account_deletion_requests
   WHERE status = 'FAILED'
   ORDER BY failed_at;
   ```

   `last_error` is a short sanitized summary (for example `auth delete returned HTTP 503`); it never
   contains a token or a key.
2. **Fix the cause** (Supabase outage, wrong `SUPABASE_URL`, an expired service role key on the worker)
   and confirm the worker is running.
3. **Requeue as the operator.** Connect with `OPERATOR_DATABASE_URL` (role `fde_deletion_operator`) and call
   the only routine this role may run:

   ```sql
   SELECT app.requeue_failed_deletion('<request id>', '<reason, 10 to 500 characters>');
   ```

   It returns `PENDING_AUTH_DELETION`. Refusals are errors with SQLSTATE `FDE05`:
   `DELETION_REQUEST_NOT_FOUND`, `DELETION_WRONG_STATUS` (the request is not `FAILED`),
   `DELETION_REASON_INVALID` (shorter than 10 or longer than 500 characters),
   `DELETION_REQUEUE_TOO_SOON` (wait 5 minutes after `failed_at`) and `DELETION_REQUEUE_LIMIT` (a request
   may be requeued at most 3 times; beyond that, investigate instead of retrying).
4. **Watch it finish:** within a poll interval the worker claims the request (Step 2), then purges
   (Step 3). `status` becomes `COMPLETED`, which is permanent: that row is the record that the account was
   deleted and keeps any still-valid token locked out.
5. If Step 3 keeps retrying, read `last_error` (`database purge failed (SQLSTATE ...)`) and the worker log;
   the purge is atomic, so nothing is half-deleted, and the request is retried after a growing delay (a power of two in minutes, at most 64).

The operator never runs ad-hoc `UPDATE`/`DELETE` on the table: the state machine trigger refuses every
transition the routines do not make (`FDE04`).

## 6. Known limits

* **Rate limiting is in-process** (one counter set per API process, no Redis, per the frozen MVP
  exclusions). It protects against a single client, not a distributed attack; keep one API instance, or
  accept that each instance enforces its own limits.
* The worker deletes one user per claim; a large backlog is processed sequentially.
* **Account deletion does not complete.** With the worker off, a request locks the account and then waits.
  The worker has also never run against the real Supabase Auth admin API, so try it on a throwaway account
  first when enabling it.
* **Cold starts.** Render's free web service sleeps when idle, so the first request after a quiet spell can
  take about 50 seconds.
* **Hosted sign-in has no automated test.** GitHub Actions runs the full suite against its own PostgreSQL 16
  with generated keys, never against the hosted services.
* Paid plans must be in place before any external user is admitted (ADR-0008).
