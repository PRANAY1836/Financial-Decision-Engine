# Deployment Runbook

Day-to-day operations for the live environment and the local database. To provision an environment from
scratch, follow [DEPLOYMENT.md](DEPLOYMENT.md) instead.

> **Provenance:** started in Milestone 1 from the frozen invariants quoted in that task brief. The full
> Architecture v1.3 / v1.3.1 Addendum text is not in this repository.

## Current state (2026-12-23)

| Part | Where | State |
|------|-------|-------|
| Frontend | Vercel Hobby, <https://financial-decision-engine-tau.vercel.app> | Live |
| API | Render Free, Oregon, one instance (`fde-api` in [`render.yaml`](../render.yaml)) | Live |
| Database and Auth | Supabase Free, PostgreSQL 16 | Live |
| Account-deletion worker | Commented out in `render.yaml` (needs a paid plan) | **Not running** |
| Backups | No scheduled job is defined | **Manual** |

These are development tiers. [ADR-0008](decisions/ADR-0008.md) requires paid plans before any external user.

## Release a change

1. Merge to `main` only when GitHub Actions is green. CI runs both test suites, applies every migration and
   makes a downgrade / upgrade round trip on its own PostgreSQL 16. It does not touch the hosted services.
2. **If the change adds a migration, apply it to the hosted database before the new API starts.** Neither
   Render nor CI does this for you:

   ```bash
   # Supabase values and TLS settings: DEPLOYMENT.md section 3.1
   export POSTGRES_USER=<bootstrap-user> POSTGRES_DB=<db> PGHOST=<host> PGPORT=5432 PGPASSWORD=<bootstrap-password>
   export DIRECT_DATABASE_URL=postgresql+psycopg://fde_migrator:<password>@<host>:5432/<db>
   bash infra/postgres/run-migrations.sh upgrade head
   ```

   Never run a bare `alembic upgrade head`. The last log line must start with
   `run-migrations: post-migration: verified`. The current head is `0009_account_deletion_requests`.
3. Confirm in the Render and Vercel dashboards that the new commit was deployed.
4. Run the health check below.

## Health check

| Check | Expected |
|-------|----------|
| `GET <api-origin>/api/v1/health` | 200 with `database: connected`. After a quiet spell the first call can take about 50 seconds |
| `GET <api-origin>/api/v1/me` without a token | 401 `UNAUTHORIZED` |
| Open the frontend | The sign-in screen loads and its health pill reports a healthy backend |
| Sign in and open the views | Each one loads. No automated test covers this on the hosted app |

## When something is wrong

| Symptom | Likely cause | What to do |
|---------|--------------|------------|
| First request is very slow | Render's free service was asleep | Wait about 50 seconds and retry |
| Health returns 503 | The API cannot reach the database | Check the Supabase project is running, then `DATABASE_URL` in Render |
| The API does not start | Missing or invalid setting: it refuses a missing required value, a wildcard CORS origin or a non-PostgreSQL URL | Read the Render log and fix the variable |
| The browser reports a CORS error | `CORS_ALLOWED_ORIGINS` is not the exact Vercel origin | Correct it in Render |
| 503 `AUTH_UNAVAILABLE` | The API cannot fetch the Supabase signing keys | Check `SUPABASE_URL` and Supabase Auth |
| 429 `RATE_LIMITED` | The client passed its limit | Wait for the time in `Retry-After` |
| 403 `ACCOUNT_DELETION_IN_PROGRESS` | The user asked to delete the account | Expected. It stays locked until the worker runs |
| A deletion request is `FAILED` | The Auth deletion step failed | [DEPLOYMENT.md, section 5](DEPLOYMENT.md#5-operator-runbook-a-deletion-stuck-in-failed) |

**Undo a bad release:** revert the commit on `main` and release again. Prefer a new forward migration to a
downgrade on the hosted database, because downgrades drop tables and the data in them.

## Backups

Take a `pg_dump` by hand every week, and before every hosted migration. Restore one into a scratch database
now and then to prove it works. See [DEPLOYMENT.md, section 4](DEPLOYMENT.md#4-backups) for what a restore
does to deleted accounts.

## Before admitting external users

- [ ] Move to paid plans (ADR-0008).
- [ ] Enable the deletion worker, and try it on a throwaway account first: it has never run against the real
  Supabase Auth admin API.
- [ ] Schedule backups and test a restore.
- [ ] Review the known gaps in [SECURITY_PRIVACY.md](SECURITY_PRIVACY.md).

## Database bootstrap on an existing server

`infra/postgres/init-roles.sh` runs against any PostgreSQL 16 server, as a superuser or as Supabase's
non-superuser `postgres` role ([DEPLOYMENT.md, section 3.1](DEPLOYMENT.md#31-supabase-specifics-session-pooler-non-superuser-bootstrap)):

```bash
export POSTGRES_USER=<bootstrap-user> POSTGRES_DB=<db> PGHOST=<host> PGPORT=5432 PGPASSWORD=<bootstrap-password>
export FDE_MIGRATOR_PASSWORD=... FDE_API_ROLE_PASSWORD=... \
       FDE_DELETION_WORKER_PASSWORD=... FDE_DELETION_OPERATOR_PASSWORD=...
bash infra/postgres/init-roles.sh
```

It is idempotent: re-running it converges attributes, ownership and grants. It also **resets the four LOGIN
passwords** to the values supplied, so on a live server use the current ones, or update the connection URLs
at the same time.

## Resetting the local database

For local setup, see the root [README.md](../README.md).

`docker compose down -v` deletes the volume and all local data. The next `docker compose up -d` re-runs
bootstrap; then apply the migrations again. The init scripts run **only** on an empty volume. After changing a
role password in `.env`, either reset the volume, or recreate the container with the new values and re-run the
script:

```bash
docker compose up -d --wait
docker compose exec -T postgres bash /docker-entrypoint-initdb.d/10-init-roles.sh
```
