#!/usr/bin/env bash
# =============================================================================
# Financial Decision Engine: Alembic migrations with the v1.3.1 Section 1.2
# migration-time role switch for fde_integrity_validator (Milestone 4;
# ADR-0006 DB-enforced transfers) and fde_deletion_executor (Milestone 11;
# ADR-0009 account deletion), ADR-0007 roles and provisioning.
#
# Used for local development, CI and the integration tests. Every Alembic
# command (upgrade AND downgrade) goes through this wrapper:
#
#   POSTGRES_USER=... POSTGRES_DB=... PGHOST=... PGPORT=... PGPASSWORD=... \
#   DIRECT_DATABASE_URL=postgresql+psycopg://fde_migrator:...@host:port/db \
#   bash infra/postgres/run-migrations.sh [alembic args, default: upgrade head]
#
# Phases:
#   1. Pre-migration (bootstrap superuser), for each routine-owning role
#      R in (fde_integrity_validator, fde_deletion_executor):
#        GRANT R TO fde_migrator WITH ADMIN FALSE, INHERIT FALSE, SET TRUE
#      (no ADMIN OPTION). fde_migrator gains no privileges of R; it may only
#      run SET LOCAL ROLE R inside a revision.
#   2. Migration: alembic <args> as fde_migrator via DIRECT_DATABASE_URL.
#      Revision 0004 creates app.trg_verify_transfer_balance() as the
#      validator; revision 0009 creates the four account-deletion routines as
#      fde_deletion_executor. Neither leaves a grant behind (see their
#      docstrings).
#   3. Post-migration (bootstrap superuser), ALWAYS, through an EXIT trap, even
#      when phase 1 or 2 failed:
#        REVOKE R FROM fde_migrator GRANTED BY <every recorded grantor>
#      then fail-closed verification:
#        * fde_migrator has zero memberships in either role;
#        * neither role has CREATE on schema app;
#        * if the validator function exists: owned by fde_integrity_validator,
#          SECURITY DEFINER, search_path = '', EXECUTE held by its owner only;
#        * if the deletion routines exist: owned by fde_deletion_executor,
#          SECURITY DEFINER, search_path = '', EXECUTE held by the owner plus
#          exactly fde_deletion_worker (claim_deletion_job,
#          record_auth_deletion_result, execute_user_purge) or exactly
#          fde_deletion_operator (requeue_failed_deletion).
#
# Credentials: the bootstrap superuser connects through the standard libpq
# variables (PGHOST, PGPORT, PGPASSWORD or ~/.pgpass); nothing is passed on a
# command line. Alembic reads DIRECT_DATABASE_URL from the environment.
#
# Alembic is run as `uv run alembic` from backend/. Set FDE_ALEMBIC_PYTHON to
# a Python interpreter to run `<python> -m alembic` instead (integration tests).
# =============================================================================

set -euo pipefail

log() { printf 'run-migrations: %s\n' "$*" >&2; }
die() { log "ERROR: $*"; exit 1; }

: "${POSTGRES_USER:?POSTGRES_USER must be set (bootstrap superuser)}"
: "${POSTGRES_DB:=$POSTGRES_USER}"
[[ -n "${DIRECT_DATABASE_URL:-}" ]] || die "DIRECT_DATABASE_URL (fde_migrator) must be set"
command -v psql >/dev/null 2>&1 || die "psql (PostgreSQL 16 client) is required on PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(cd "${SCRIPT_DIR}/../../backend" && pwd)"

if (( $# == 0 )); then
  set -- upgrade head
fi

admin_psql() {
  psql --no-psqlrc --set=ON_ERROR_STOP=1 --quiet \
    --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" "$@"
}

post_migration() {
  local status=$?
  trap - EXIT
  log "post-migration: revoking fde_integrity_validator and fde_deletion_executor from fde_migrator"
  if ! admin_psql <<'EOSQL'
BEGIN;

-- Revoke every grant of each membership, whoever the grantor was (PG 16 records it).
SELECT format('REVOKE %I FROM fde_migrator GRANTED BY %I',
              pg_catalog.pg_get_userbyid(am.roleid),
              pg_catalog.pg_get_userbyid(am.grantor))
FROM pg_catalog.pg_auth_members am
WHERE am.roleid IN ('fde_integrity_validator'::regrole, 'fde_deletion_executor'::regrole)
  AND am.member = 'fde_migrator'::regrole
\gexec

DO $verify$
DECLARE
  v_oid     oid;
  v_owner   text;
  v_secdef  boolean;
  v_config  text[];
  v_routine record;
  v_bad     text;
BEGIN
  IF EXISTS (
       SELECT 1 FROM pg_catalog.pg_auth_members am
       WHERE am.roleid IN ('fde_integrity_validator'::regrole, 'fde_deletion_executor'::regrole)
         AND am.member = 'fde_migrator'::regrole) THEN
    RAISE EXCEPTION 'post-migration verification failed: fde_migrator is still a member of fde_integrity_validator or fde_deletion_executor';
  END IF;

  IF pg_catalog.has_schema_privilege('fde_integrity_validator', 'app', 'CREATE') THEN
    RAISE EXCEPTION 'post-migration verification failed: fde_integrity_validator has CREATE on schema app';
  END IF;
  IF pg_catalog.has_schema_privilege('fde_deletion_executor', 'app', 'CREATE') THEN
    RAISE EXCEPTION 'post-migration verification failed: fde_deletion_executor has CREATE on schema app';
  END IF;

  -- Account-deletion routines (revision 0009), when present.
  FOR v_routine IN
    SELECT p.oid, p.proname, pg_catalog.pg_get_userbyid(p.proowner) AS owner,
           p.prosecdef, p.proconfig,
           CASE WHEN p.proname = 'requeue_failed_deletion'
                THEN 'fde_deletion_operator' ELSE 'fde_deletion_worker' END AS caller
    FROM pg_catalog.pg_proc p
    JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'app'
      AND p.proname IN ('claim_deletion_job', 'record_auth_deletion_result',
                        'execute_user_purge', 'requeue_failed_deletion')
  LOOP
    IF v_routine.owner IS DISTINCT FROM 'fde_deletion_executor' THEN
      RAISE EXCEPTION 'post-migration verification failed: % owned by %', v_routine.proname, v_routine.owner;
    END IF;
    IF NOT v_routine.prosecdef OR v_routine.proconfig IS DISTINCT FROM ARRAY['search_path=""'] THEN
      RAISE EXCEPTION 'post-migration verification failed: % must be SECURITY DEFINER with search_path = ''''', v_routine.proname;
    END IF;
    SELECT pg_catalog.string_agg(DISTINCT pg_catalog.pg_get_userbyid(a.grantee), ', ')
      INTO v_bad
    FROM pg_catalog.pg_proc p,
         pg_catalog.aclexplode(coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))) a
    WHERE p.oid = v_routine.oid
      AND a.grantee <> p.proowner
      AND a.grantee IS DISTINCT FROM v_routine.caller::regrole;
    IF v_bad IS NOT NULL THEN
      RAISE EXCEPTION 'post-migration verification failed: EXECUTE on % granted to %', v_routine.proname, v_bad;
    END IF;
    IF NOT pg_catalog.has_function_privilege(v_routine.caller, v_routine.oid, 'EXECUTE') THEN
      RAISE EXCEPTION 'post-migration verification failed: % cannot execute %', v_routine.caller, v_routine.proname;
    END IF;
  END LOOP;

  SELECT p.oid, pg_catalog.pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig
    INTO v_oid, v_owner, v_secdef, v_config
  FROM pg_catalog.pg_proc p
  JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
  WHERE n.nspname = 'app' AND p.proname = 'trg_verify_transfer_balance';

  IF v_oid IS NOT NULL THEN
    IF v_owner IS DISTINCT FROM 'fde_integrity_validator' THEN
      RAISE EXCEPTION 'post-migration verification failed: validator function owned by %', v_owner;
    END IF;
    IF NOT v_secdef OR v_config IS DISTINCT FROM ARRAY['search_path=""'] THEN
      RAISE EXCEPTION 'post-migration verification failed: validator function must be SECURITY DEFINER with search_path = ''''';
    END IF;
    IF EXISTS (
         SELECT 1
         FROM pg_catalog.pg_proc p,
              pg_catalog.aclexplode(coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))) a
         WHERE p.oid = v_oid AND a.grantee <> p.proowner) THEN
      RAISE EXCEPTION 'post-migration verification failed: EXECUTE on the validator function is granted beyond its owner';
    END IF;
  END IF;
END
$verify$;

COMMIT;
EOSQL
  then
    log "ERROR: post-migration revoke/verification failed"
    exit 1
  fi
  log "post-migration: verified (no lingering membership, no CREATE on app, routine owners and EXECUTE grants)"
  if (( status != 0 )); then
    log "ERROR: migration failed (exit ${status})"
  fi
  exit "$status"
}
trap post_migration EXIT

log "pre-migration: GRANT fde_integrity_validator, fde_deletion_executor TO fde_migrator WITH ADMIN FALSE, INHERIT FALSE, SET TRUE"
admin_psql <<'EOSQL'
BEGIN;
GRANT fde_integrity_validator TO fde_migrator WITH ADMIN FALSE, INHERIT FALSE, SET TRUE;
GRANT fde_deletion_executor TO fde_migrator WITH ADMIN FALSE, INHERIT FALSE, SET TRUE;
DO $verify$
BEGIN
  IF EXISTS (
       SELECT 1 FROM pg_catalog.pg_auth_members am
       WHERE am.roleid IN ('fde_integrity_validator'::regrole, 'fde_deletion_executor'::regrole)
         AND am.member = 'fde_migrator'::regrole
         AND (am.admin_option OR am.inherit_option OR NOT am.set_option)) THEN
    RAISE EXCEPTION 'pre-migration verification failed: membership must be ADMIN FALSE, INHERIT FALSE, SET TRUE';
  END IF;
  IF (SELECT pg_catalog.count(DISTINCT am.roleid) FROM pg_catalog.pg_auth_members am
      WHERE am.roleid IN ('fde_integrity_validator'::regrole, 'fde_deletion_executor'::regrole)
        AND am.member = 'fde_migrator'::regrole) <> 2 THEN
    RAISE EXCEPTION 'pre-migration verification failed: both temporary memberships must exist';
  END IF;
END
$verify$;
COMMIT;
EOSQL

log "migration: alembic $* (fde_migrator via DIRECT_DATABASE_URL)"
cd "$BACKEND_DIR"
if [[ -n "${FDE_ALEMBIC_PYTHON:-}" ]]; then
  "$FDE_ALEMBIC_PYTHON" -m alembic "$@"
else
  uv run alembic "$@"
fi
log "migration: alembic $* finished"
