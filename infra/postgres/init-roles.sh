#!/usr/bin/env bash
# =============================================================================
# Financial Decision Engine: PostgreSQL 16 role and schema bootstrap
# (Milestone 1; frozen Architecture v1.3 / v1.3.1 Audit Addendum; ADR-0007
#  roles and schema ownership; ADR-0006 fde_integrity_validator; ADR-0009
#  deletion roles)
#
# Runs automatically from /docker-entrypoint-initdb.d/ in the official
# postgres:16 image on first initialisation of an empty data volume. It can
# also be run by hand against an existing server with libpq environment
# variables (PGHOST, PGPORT, PGPASSWORD) set for a bootstrap superuser:
#
#   POSTGRES_USER=... POSTGRES_DB=... PGHOST=... PGPASSWORD=... \
#   FDE_MIGRATOR_PASSWORD=... FDE_API_ROLE_PASSWORD=... \
#   FDE_DELETION_WORKER_PASSWORD=... FDE_DELETION_OPERATOR_PASSWORD=... \
#   bash infra/postgres/init-roles.sh
#
# Credentials:
#   * The four LOGIN role passwords come only from the environment variables
#     below, or from Docker secrets through the matching <NAME>_FILE variable.
#   * Nothing is hardcoded. A missing or empty password fails the bootstrap
#     before any SQL runs.
#   * Passwords reach psql through `\getenv` (never on the command line, so
#     they do not show up in the process list) and are quoted server-side with
#     format('%L'), so no shell or SQL quoting issues can arise.
#   * NOLOGIN roles never receive a password (PASSWORD NULL is enforced).
#
# The script is idempotent: running it again converges roles, attributes,
# ownership and grants to the frozen state.
# =============================================================================

# The postgres image *sources* non-executable *.sh init files. Re-execute in a
# child bash so that `set -euo pipefail` and `exit` never leak into the
# entrypoint shell, whatever file mode the bind mount ends up with.
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
  bash "${BASH_SOURCE[0]}"
  return $?
fi

set -euo pipefail

log() { printf 'init-roles: %s\n' "$*" >&2; }
die() { log "ERROR: $*"; exit 1; }

# Resolve VAR from VAR or VAR_FILE (Docker secrets). Setting both is an error.
file_env() {
  local var="$1"
  local file_var="${var}_FILE"
  local val="${!var:-}"
  local file_path="${!file_var:-}"
  if [[ -n "$val" && -n "$file_path" ]]; then
    die "both ${var} and ${file_var} are set; set exactly one"
  fi
  if [[ -n "$file_path" ]]; then
    [[ -r "$file_path" ]] || die "${file_var} points to an unreadable file"
    val="$(<"$file_path")"
  fi
  export "$var"="$val"
  unset "$file_var"
}

REQUIRED_PASSWORD_VARS=(
  FDE_MIGRATOR_PASSWORD
  FDE_API_ROLE_PASSWORD
  FDE_DELETION_WORKER_PASSWORD
  FDE_DELETION_OPERATOR_PASSWORD
)

missing=()
for var in "${REQUIRED_PASSWORD_VARS[@]}"; do
  file_env "$var"
  if [[ -z "${!var}" ]]; then
    missing+=("$var")
  fi
done
if (( ${#missing[@]} > 0 )); then
  die "required role password variable(s) missing or empty: ${missing[*]}"
fi

: "${POSTGRES_USER:?POSTGRES_USER must be set (bootstrap superuser)}"
: "${POSTGRES_DB:=$POSTGRES_USER}"

log "provisioning application roles and schema 'app' in database '${POSTGRES_DB}'"

psql --no-psqlrc --set=ON_ERROR_STOP=1 --quiet \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'EOSQL'
\set ON_ERROR_STOP on
\getenv fde_migrator_password FDE_MIGRATOR_PASSWORD
\getenv fde_api_role_password FDE_API_ROLE_PASSWORD
\getenv fde_deletion_worker_password FDE_DELETION_WORKER_PASSWORD
\getenv fde_deletion_operator_password FDE_DELETION_OPERATOR_PASSWORD

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. Create the roles that do not exist yet (CREATE ROLE defaults to NOLOGIN).
--    The runtime LOGIN roles are created NOINHERIT from the start.
-- ---------------------------------------------------------------------------
SELECT format('CREATE ROLE %I%s', r.rolname,
              CASE WHEN r.rolname IN ('fde_api_role', 'fde_deletion_worker',
                                      'fde_deletion_operator')
                   THEN ' NOINHERIT' ELSE '' END)
FROM unnest(ARRAY[
  'fde_migrator', 'fde_api_role', 'fde_deletion_worker', 'fde_deletion_operator',
  'fde_rls_user', 'fde_deletion_executor', 'fde_integrity_validator',
  'anon', 'authenticated'
]) AS r(rolname)
WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles p WHERE p.rolname = r.rolname)
\gexec

-- ---------------------------------------------------------------------------
-- 2. LOGIN roles: least privilege, each with its own password.
--    fde_api_role, fde_deletion_worker and fde_deletion_operator are
--    NOINHERIT: they never pick up privileges implicitly through a role
--    membership; any role switch must be an explicit SET (LOCAL) ROLE.
--    fde_migrator keeps INHERIT (unchanged). Re-running converges drift.
-- ---------------------------------------------------------------------------
-- NOSUPERUSER is only spelled out for a superuser bootstrap role: PostgreSQL 16
-- refuses any mention of the SUPERUSER attribute from a non-superuser (managed
-- Supabase). CREATE ROLE already defaults to NOSUPERUSER, and section 7
-- verifies it.
SELECT format(
  'ALTER ROLE %I WITH LOGIN%s NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS %s PASSWORD %L',
  v.rolname, (SELECT CASE WHEN rolsuper THEN ' NOSUPERUSER' ELSE '' END FROM pg_catalog.pg_roles WHERE rolname = current_user), v.inherit, v.pw)
FROM (VALUES
  ('fde_migrator',          'INHERIT',   :'fde_migrator_password'),
  ('fde_api_role',          'NOINHERIT', :'fde_api_role_password'),
  ('fde_deletion_worker',   'NOINHERIT', :'fde_deletion_worker_password'),
  ('fde_deletion_operator', 'NOINHERIT', :'fde_deletion_operator_password')
) AS v(rolname, inherit, pw)
\gexec

-- ---------------------------------------------------------------------------
-- 3. NOLOGIN roles: no login, no password
--    anon and authenticated are skipped for a non-superuser bootstrap role
--    (managed Supabase): they already exist there, are owned by the platform,
--    and a CREATEROLE role may not alter them. Section 7 still verifies them
--    (read-only).
-- ---------------------------------------------------------------------------
SELECT format(
  'ALTER ROLE %I WITH NOLOGIN%s NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD NULL',
  r.rolname, (SELECT CASE WHEN rolsuper THEN ' NOSUPERUSER' ELSE '' END FROM pg_catalog.pg_roles WHERE rolname = current_user))
FROM unnest(ARRAY[
  'fde_rls_user', 'fde_deletion_executor', 'fde_integrity_validator',
  'anon', 'authenticated'
]) AS r(rolname)
WHERE r.rolname NOT IN ('anon', 'authenticated')
   OR (SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = current_user)
\gexec

-- ---------------------------------------------------------------------------
-- 4. Role memberships
--    fde_api_role is a member of fde_rls_user (ADR-0007) WITHOUT inheritance:
--    it holds none of fde_rls_user's privileges until a request explicitly
--    runs SET LOCAL ROLE fde_rls_user (fail closed). Re-granting with explicit
--    options also converges an existing membership to INHERIT FALSE, SET TRUE.
--    The migrator must never keep a membership in fde_integrity_validator or
--    fde_deletion_executor: any temporary grant used by a later migration is
--    revoked again, and bootstrap converges to "no membership".
-- ---------------------------------------------------------------------------
GRANT fde_rls_user TO fde_api_role WITH INHERIT FALSE, SET TRUE;

SELECT format('REVOKE %I FROM fde_migrator', m.rolname)
FROM pg_catalog.pg_auth_members am
JOIN pg_catalog.pg_roles m ON m.oid = am.roleid
JOIN pg_catalog.pg_roles u ON u.oid = am.member
WHERE u.rolname = 'fde_migrator'
  AND m.rolname IN ('fde_integrity_validator', 'fde_deletion_executor')
\gexec

-- ---------------------------------------------------------------------------
-- 5. Dedicated application schema, owned by fde_migrator
--    A non-superuser bootstrap role (managed Supabase: CREATEROLE only) holds
--    just ADMIN OPTION on the roles it created, which is not enough to create
--    a schema for, or grant on a schema owned by, fde_migrator. It therefore
--    takes a temporary INHERIT + SET membership, revoked again before COMMIT.
-- ---------------------------------------------------------------------------
SELECT format('GRANT fde_migrator TO %I WITH INHERIT TRUE, SET TRUE', current_user)
WHERE NOT (SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = current_user)
\gexec

CREATE SCHEMA IF NOT EXISTS app AUTHORIZATION fde_migrator;
ALTER SCHEMA app OWNER TO fde_migrator;

DO $verify$
DECLARE
  owner_name text;
BEGIN
  SELECT pg_catalog.pg_get_userbyid(n.nspowner) INTO owner_name
  FROM pg_catalog.pg_namespace n
  WHERE n.nspname = 'app';

  IF owner_name IS DISTINCT FROM 'fde_migrator' THEN
    RAISE EXCEPTION 'bootstrap verification failed: schema app owner is %, expected fde_migrator',
      coalesce(owner_name, '<missing>');
  END IF;
END
$verify$;

-- ---------------------------------------------------------------------------
-- 6. Schema privileges
-- ---------------------------------------------------------------------------
REVOKE ALL ON SCHEMA app FROM PUBLIC, anon, authenticated;
REVOKE CREATE ON SCHEMA app FROM
  fde_api_role, fde_rls_user, fde_deletion_worker, fde_deletion_operator,
  fde_deletion_executor, fde_integrity_validator;
GRANT USAGE ON SCHEMA app TO
  fde_rls_user, fde_deletion_worker, fde_deletion_operator,
  fde_deletion_executor, fde_integrity_validator;

-- ---------------------------------------------------------------------------
-- 7. Fail-closed verification of the role attributes
-- ---------------------------------------------------------------------------
DO $verify$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(rolname, ', ') INTO bad
  FROM pg_catalog.pg_roles
  WHERE rolname IN ('fde_migrator', 'fde_api_role', 'fde_deletion_worker',
                    'fde_deletion_operator', 'fde_rls_user',
                    'fde_deletion_executor', 'fde_integrity_validator',
                    'anon', 'authenticated')
    AND (rolsuper OR rolbypassrls);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'bootstrap verification failed: SUPERUSER or BYPASSRLS on %', bad;
  END IF;

  SELECT string_agg(rolname, ', ') INTO bad
  FROM pg_catalog.pg_roles
  WHERE rolname IN ('fde_rls_user', 'fde_deletion_executor',
                    'fde_integrity_validator', 'anon', 'authenticated')
    AND rolcanlogin;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'bootstrap verification failed: NOLOGIN role can log in: %', bad;
  END IF;

  SELECT string_agg(rolname, ', ') INTO bad
  FROM pg_catalog.pg_roles
  WHERE rolname IN ('fde_api_role', 'fde_deletion_worker', 'fde_deletion_operator')
    AND rolinherit;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'bootstrap verification failed: role must be NOINHERIT: %', bad;
  END IF;

  IF NOT EXISTS (
       SELECT 1
       FROM pg_catalog.pg_auth_members am
       JOIN pg_catalog.pg_roles g ON g.oid = am.roleid
       JOIN pg_catalog.pg_roles m ON m.oid = am.member
       WHERE g.rolname = 'fde_rls_user' AND m.rolname = 'fde_api_role'
         AND am.set_option)
     OR EXISTS (
       SELECT 1
       FROM pg_catalog.pg_auth_members am
       JOIN pg_catalog.pg_roles g ON g.oid = am.roleid
       JOIN pg_catalog.pg_roles m ON m.oid = am.member
       WHERE g.rolname = 'fde_rls_user' AND m.rolname = 'fde_api_role'
         AND am.inherit_option) THEN
    RAISE EXCEPTION 'bootstrap verification failed: fde_api_role -> fde_rls_user must be INHERIT FALSE, SET TRUE';
  END IF;

  IF pg_catalog.has_schema_privilege('public', 'app', 'USAGE')
     OR pg_catalog.has_schema_privilege('anon', 'app', 'USAGE')
     OR pg_catalog.has_schema_privilege('authenticated', 'app', 'USAGE') THEN
    RAISE EXCEPTION 'bootstrap verification failed: PUBLIC, anon or authenticated has USAGE on app';
  END IF;
END
$verify$;

-- Drop the temporary membership of a non-superuser bootstrap role (section 5).
SELECT format('REVOKE fde_migrator FROM %I GRANTED BY %I', current_user, current_user)
WHERE NOT (SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = current_user)
\gexec

COMMIT;
EOSQL

log "bootstrap complete"
