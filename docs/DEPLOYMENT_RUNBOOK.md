# Deployment Runbook

> **Provenance:** Written in Milestone 1 from the frozen invariants quoted in the Milestone 1 task brief. The full Architecture v1.3 / v1.3.1 Addendum text was not in the repository. Sections marked *Pending transcription* must be filled from the frozen source, not invented.

## Milestone 1: local only

Nothing is deployed. Hosted deployment (Vercel / Render / Supabase) is
planned in Milestone 12 (see [DEPLOYMENT.md](DEPLOYMENT.md)) ([ADR-0008](decisions/ADR-0008.md)). For the local runbook, see the
root [README.md](../README.md).

## Database bootstrap on an existing server (manual)

`infra/postgres/init-roles.sh` can be run against any PostgreSQL 16 server as a superuser:

```bash
export POSTGRES_USER=<superuser> POSTGRES_DB=<db> PGHOST=<host> PGPORT=5432 PGPASSWORD=<superuser-password>
export FDE_MIGRATOR_PASSWORD=... FDE_API_ROLE_PASSWORD=... \
       FDE_DELETION_WORKER_PASSWORD=... FDE_DELETION_OPERATOR_PASSWORD=...
bash infra/postgres/init-roles.sh
```

It is idempotent: re-running it converges attributes, ownership and grants,
and resets the four LOGIN passwords to the supplied values.

## Resetting the local database

`docker compose down -v` deletes the volume. The next `docker compose up -d`
re-runs bootstrap. The init scripts run **only** on an empty volume, so after
changing a role password in `.env`, either reset the volume or re-run the
script: `docker compose exec -T postgres bash /docker-entrypoint-initdb.d/10-init-roles.sh`.

## Hosted deployment

See [DEPLOYMENT.md](DEPLOYMENT.md): target architecture, environment variables, provisioning order and the operator runbook (written in Milestone 12; nothing has been deployed yet).
