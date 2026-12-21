"""Milestone 11 in PostgreSQL 16: ``app.account_deletion_requests`` and its routines.

Catalog checks run as the bootstrap superuser. Behavioural checks connect as the
real login roles: ``fde_api_role`` (switching to ``fde_rls_user`` like the API),
``fde_deletion_worker`` (``WORKER_DATABASE_URL``) and ``fde_deletion_operator``
(``OPERATOR_DATABASE_URL``). The state-machine trigger is exercised as the
superuser, which bypasses RLS but never the trigger.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from tests.integration.conftest import connect
from tests.integration.helpers import CHECK_VIOLATION, INSUFFICIENT_PRIVILEGE, rls_tx, sqlstate

pytestmark = pytest.mark.usefixtures("clean_profiles")

TABLE = "account_deletion_requests"
TRANSITION = "FDE04"
UNIQUE_VIOLATION = "23505"
POLICY_EXPR = (
    "(user_id = (NULLIF(current_setting('app.current_user_id'::text, true), ''::text))::uuid)"
)
ALL_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
USER_TABLES = (
    "csv_import_rows",
    "snapshot_transaction_decisions",
    "scheduled_occurrences",
    "recurring_rules",
    "planned_savings_allocations",
    "savings_goals",
    "budgets",
    "transactions",
    "transfers",
    "csv_import_batches",
    "balance_snapshots",
    "purchase_scenarios",
    "idempotency_keys",
    "audit_events",
    "categories",
    "accounts",
    "user_profiles",
)
WORKER_ROUTINES = {
    "claim_deletion_job": "app.claim_deletion_job(integer)",
    "record_auth_deletion_result": "app.record_auth_deletion_result(uuid, uuid, integer, text)",
    "execute_user_purge": "app.execute_user_purge(uuid, uuid)",
}
OPERATOR_ROUTINES = {"requeue_failed_deletion": "app.requeue_failed_deletion(uuid, text)"}
ROUTINES = {**WORKER_ROUTINES, **OPERATOR_ROUTINES}
NO_TABLE_PRIVILEGE_ROLES = (
    "fde_api_role",
    "fde_deletion_worker",
    "fde_deletion_operator",
    "fde_integrity_validator",
    "anon",
    "authenticated",
    "public",
)
INSERT_REQUEST = text(
    "INSERT INTO app.account_deletion_requests (user_id) VALUES (:u) RETURNING id"
)


@pytest.fixture
def worker_conn(db_env: dict[str, str]) -> Iterator[Connection]:
    yield from connect(db_env["WORKER_DATABASE_URL"])


@pytest.fixture
def operator_conn(db_env: dict[str, str]) -> Iterator[Connection]:
    yield from connect(db_env["OPERATOR_DATABASE_URL"])


def admin_request(admin_conn: Connection, user_id: str | None = None) -> str:
    request_id = admin_conn.execute(INSERT_REQUEST, {"u": user_id or str(uuid.uuid4())})
    value = str(request_id.scalar_one())
    admin_conn.commit()
    return value


def admin_update(admin_conn: Connection, request_id: str, assignments: str) -> None:
    try:
        admin_conn.execute(
            text(f"UPDATE app.account_deletion_requests SET {assignments} WHERE id = :id"),  # noqa: S608
            {"id": request_id},
        )
        admin_conn.commit()
    except DBAPIError:
        admin_conn.rollback()
        raise


TO_AUTH_DELETED = "status = 'AUTH_DELETED', auth_deleted_at = now()"
TO_FAILED = "status = 'FAILED', failed_at = now(), failure_stage = 'AUTH_DELETE'"
TO_COMPLETED = "status = 'COMPLETED', completed_at = now()"
TO_PENDING = (
    "status = 'PENDING_AUTH_DELETION', failed_at = NULL, failure_stage = NULL, "
    "requeue_count = requeue_count + 1, requeued_at = now(), operator_reason = 'operator ok 1'"
)


def request_in(admin_conn: Connection, status: str) -> str:
    request_id = admin_request(admin_conn)
    if status == "AUTH_DELETED":
        admin_update(admin_conn, request_id, TO_AUTH_DELETED)
    elif status == "FAILED":
        admin_update(admin_conn, request_id, TO_FAILED)
    elif status == "COMPLETED":
        admin_update(admin_conn, request_id, TO_AUTH_DELETED)
        admin_update(admin_conn, request_id, TO_COMPLETED)
    return request_id


def acl(admin_conn: Connection, table: str) -> list[tuple[str, str]]:
    rows = admin_conn.execute(
        text(
            "SELECT CASE WHEN a.grantee = 0 THEN 'public' ELSE pg_get_userbyid(a.grantee) END "
            "AS grantee, a.privilege_type "
            "FROM pg_catalog.pg_class c, aclexplode(c.relacl) a "
            "WHERE c.oid = CAST(:t AS regclass) AND a.grantee <> c.relowner"
        ),
        {"t": f"app.{table}"},
    ).all()
    return sorted((r.grantee, r.privilege_type) for r in rows)


# --- catalog ----------------------------------------------------------------------------------


def test_table_owner_forced_rls_and_columns(admin_conn: Connection) -> None:
    row = admin_conn.execute(
        text(
            "SELECT pg_get_userbyid(c.relowner) AS owner, c.relrowsecurity, c.relforcerowsecurity "
            "FROM pg_catalog.pg_class c WHERE c.oid = 'app.account_deletion_requests'::regclass"
        )
    ).one()
    assert tuple(row) == ("fde_migrator", True, True)
    columns = admin_conn.execute(
        text(
            "SELECT column_name, data_type, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_schema = 'app' AND table_name = :t "
            "ORDER BY ordinal_position"
        ),
        {"t": TABLE},
    ).all()
    assert [(c.column_name, c.data_type, c.is_nullable) for c in columns] == [
        ("id", "uuid", "NO"),
        ("user_id", "uuid", "NO"),
        ("status", "character varying", "NO"),
        ("requested_at", "timestamp with time zone", "NO"),
        ("auth_deleted_at", "timestamp with time zone", "YES"),
        ("completed_at", "timestamp with time zone", "YES"),
        ("failed_at", "timestamp with time zone", "YES"),
        ("failure_stage", "character varying", "YES"),
        ("last_error", "text", "YES"),
        ("attempt_count", "integer", "NO"),
        ("requeue_count", "integer", "NO"),
        ("operator_reason", "text", "YES"),
        ("requeued_at", "timestamp with time zone", "YES"),
        ("next_attempt_at", "timestamp with time zone", "NO"),
        ("lease_token", "uuid", "YES"),
        ("lease_expires_at", "timestamp with time zone", "YES"),
        ("created_at", "timestamp with time zone", "NO"),
        ("updated_at", "timestamp with time zone", "NO"),
    ]
    defaults = {c.column_name: c.column_default for c in columns if c.column_default}
    assert defaults["status"] == "'PENDING_AUTH_DELETION'::character varying"
    assert defaults["attempt_count"] == "0"
    assert defaults["requeue_count"] == "0"
    assert defaults["next_attempt_at"] == "now()"


def test_user_id_has_no_foreign_key_so_completed_rows_survive_the_purge(
    admin_conn: Connection,
) -> None:
    foreign_keys = admin_conn.execute(
        text(
            "SELECT count(*) FROM pg_catalog.pg_constraint "
            "WHERE conrelid = 'app.account_deletion_requests'::regclass AND contype = 'f'"
        )
    ).scalar_one()
    assert foreign_keys == 0


def test_constraint_and_index_names_fit_postgres_identifiers(admin_conn: Connection) -> None:
    names = admin_conn.execute(
        text(
            "SELECT conname AS name FROM pg_catalog.pg_constraint "
            "WHERE conrelid = 'app.account_deletion_requests'::regclass "
            "UNION ALL SELECT indexrelid::regclass::text FROM pg_catalog.pg_index "
            "WHERE indrelid = 'app.account_deletion_requests'::regclass "
            "UNION ALL SELECT tgname FROM pg_catalog.pg_trigger "
            "WHERE tgrelid = 'app.account_deletion_requests'::regclass AND NOT tgisinternal "
            "UNION ALL SELECT policyname FROM pg_policies WHERE schemaname = 'app'"
        )
    ).scalars()
    assert all(len(name.encode()) <= 63 for name in names)


def test_one_active_request_per_user_partial_unique_index(admin_conn: Connection) -> None:
    definition = admin_conn.execute(
        text("SELECT pg_get_indexdef('app.uq_account_deletion_requests_active_user'::regclass)")
    ).scalar_one()
    assert "UNIQUE INDEX" in definition
    assert "(user_id)" in definition
    for status in ("PENDING_AUTH_DELETION", "AUTH_DELETED", "FAILED"):
        assert status in definition
    assert "COMPLETED" not in definition

    user_id = str(uuid.uuid4())
    first = admin_request(admin_conn, user_id)
    with pytest.raises(DBAPIError) as exc:
        admin_request(admin_conn, user_id)
    assert sqlstate(exc) == UNIQUE_VIOLATION
    admin_conn.rollback()
    # Once COMPLETED, the row is history: it no longer blocks a new one at the DB level.
    admin_update(admin_conn, first, TO_AUTH_DELETED)
    admin_update(admin_conn, first, TO_COMPLETED)
    admin_request(admin_conn, user_id)


@pytest.mark.parametrize(
    ("assignments", "description"),
    [
        ("failure_stage = 'NETWORK'", "unknown failure stage"),
        ("attempt_count = -1", "negative attempts"),
        ("requeue_count = 4, requeued_at = now()", "more than 3 requeues"),
        ("lease_token = gen_random_uuid()", "lease token without expiry"),
        ("status = 'AUTH_DELETED'", "AUTH_DELETED without auth_deleted_at"),
        ("status = 'FAILED', failed_at = now()", "FAILED without a stage"),
        ("last_error = repeat('x', 501)", "unbounded last_error"),
    ],
)
def test_check_constraints(admin_conn: Connection, assignments: str, description: str) -> None:
    request_id = admin_request(admin_conn)
    with pytest.raises(DBAPIError) as exc:
        admin_update(admin_conn, request_id, assignments)
    assert sqlstate(exc) == CHECK_VIOLATION, description


def test_unknown_status_is_rejected_on_insert(admin_conn: Connection) -> None:
    # On UPDATE the FDE04 trigger refuses an unknown status first; on INSERT the CHECK does.
    with pytest.raises(DBAPIError) as exc:
        admin_conn.execute(
            text(
                "INSERT INTO app.account_deletion_requests (user_id, status) "
                "VALUES (gen_random_uuid(), 'DELETED')"
            )
        )
    assert sqlstate(exc) == CHECK_VIOLATION
    admin_conn.rollback()


# --- privileges and policies -----------------------------------------------------------------


def test_table_privileges_are_exact(admin_conn: Connection) -> None:
    # fde_rls_user: SELECT, INSERT only (zero UPDATE, zero DELETE); every state change goes
    # through the executor-owned routines, whose owner needs SELECT, UPDATE.
    assert acl(admin_conn, TABLE) == [
        ("fde_deletion_executor", "SELECT"),
        ("fde_deletion_executor", "UPDATE"),
        ("fde_rls_user", "INSERT"),
        ("fde_rls_user", "SELECT"),
    ]


@pytest.mark.parametrize("role", NO_TABLE_PRIVILEGE_ROLES)
def test_no_effective_privileges_for_other_roles_on_any_app_table(
    admin_conn: Connection, role: str
) -> None:
    tables = admin_conn.execute(
        text("SELECT tablename FROM pg_tables WHERE schemaname = 'app'")
    ).scalars()
    for table in tables:
        for privilege in ALL_PRIVILEGES:
            if (role, privilege) == ("fde_integrity_validator", "SELECT") and table in (
                "transfers",
                "transactions",
            ):
                continue  # the deferred transfer validator's reads (Milestone 4)
            allowed = admin_conn.execute(
                text("SELECT has_table_privilege(:r, CAST(:t AS regclass), :p)"),
                {"r": role, "t": f"app.{table}", "p": privilege},
            ).scalar_one()
            assert allowed is False, (role, table, privilege)


def test_rls_user_has_no_update_or_delete(admin_conn: Connection) -> None:
    for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
        assert (
            admin_conn.execute(
                text(
                    "SELECT has_table_privilege('fde_rls_user', "
                    "'app.account_deletion_requests', :p)"
                ),
                {"p": privilege},
            ).scalar_one()
            is False
        )


def test_policies_on_account_deletion_requests(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT policyname, permissive, roles::text[] AS roles, cmd, qual, with_check "
            "FROM pg_policies WHERE schemaname = 'app' AND tablename = :t ORDER BY policyname"
        ),
        {"t": TABLE},
    ).all()
    policies = {r.policyname: r for r in rows}
    assert set(policies) == {
        "account_deletion_requests_deletion_executor",
        "account_deletion_requests_owner_insert",
        "account_deletion_requests_owner_read",
    }
    read = policies["account_deletion_requests_owner_read"]
    assert (read.permissive, read.roles, read.cmd, read.qual) == (
        "PERMISSIVE",
        ["fde_rls_user"],
        "SELECT",
        POLICY_EXPR,
    )
    insert = policies["account_deletion_requests_owner_insert"]
    assert (insert.roles, insert.cmd, insert.qual) == (["fde_rls_user"], "INSERT", None)
    assert insert.with_check.startswith(f"({POLICY_EXPR} AND")
    assert "'PENDING_AUTH_DELETION'" in insert.with_check
    executor = policies["account_deletion_requests_deletion_executor"]
    assert (executor.roles, executor.cmd, executor.qual) == (
        ["fde_deletion_executor"],
        "ALL",
        "true",
    )


def test_executor_reaches_user_tables_only_in_the_owner_context(admin_conn: Connection) -> None:
    for table in USER_TABLES:
        executor_acl = [
            entry for entry in acl(admin_conn, table) if entry[0] == "fde_deletion_executor"
        ]
        assert executor_acl == [
            ("fde_deletion_executor", "DELETE"),
            ("fde_deletion_executor", "SELECT"),
        ], table
        policy = admin_conn.execute(
            text(
                "SELECT permissive, roles::text[] AS roles, cmd, qual, with_check "
                "FROM pg_policies WHERE schemaname = 'app' AND tablename = :t "
                "AND policyname = :p"
            ),
            {"t": table, "p": f"{table}_deletion_executor"},
        ).one()
        assert tuple(policy) == (
            "PERMISSIVE",
            ["fde_deletion_executor"],
            "ALL",
            POLICY_EXPR,
            POLICY_EXPR,
        ), table


def test_executor_role_attributes(admin_conn: Connection) -> None:
    row = admin_conn.execute(
        text(
            "SELECT rolcanlogin, rolbypassrls, rolsuper FROM pg_roles "
            "WHERE rolname = 'fde_deletion_executor'"
        )
    ).one()
    assert tuple(row) == (False, False, False)
    assert (
        admin_conn.execute(
            text("SELECT has_schema_privilege('fde_deletion_executor', 'app', 'CREATE')")
        ).scalar_one()
        is False
    )
    memberships = admin_conn.execute(
        text("SELECT count(*) FROM pg_auth_members WHERE roleid = 'fde_deletion_executor'::regrole")
    ).scalar_one()
    assert memberships == 0  # nobody can SET ROLE to it outside run-migrations.sh


# --- routines ---------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(ROUTINES))
def test_routine_owner_security_definer_and_search_path(admin_conn: Connection, name: str) -> None:
    row = admin_conn.execute(
        text(
            "SELECT pg_get_userbyid(p.proowner) AS owner, p.prosecdef, p.proconfig "
            "FROM pg_proc p WHERE p.oid = CAST(:sig AS regprocedure)"
        ),
        {"sig": ROUTINES[name]},
    ).one()
    assert tuple(row) == ("fde_deletion_executor", True, ['search_path=""'])


@pytest.mark.parametrize("name", sorted(ROUTINES))
def test_routine_execute_grants_are_exact(admin_conn: Connection, name: str) -> None:
    grantees = admin_conn.execute(
        text(
            "SELECT DISTINCT CASE WHEN a.grantee = 0 THEN 'public' "
            "ELSE pg_get_userbyid(a.grantee) END FROM pg_proc p, "
            "aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
            "WHERE p.oid = CAST(:sig AS regprocedure) AND a.grantee <> p.proowner"
        ),
        {"sig": ROUTINES[name]},
    ).scalars()
    expected = "fde_deletion_operator" if name in OPERATOR_ROUTINES else "fde_deletion_worker"
    assert sorted(grantees) == [expected]
    for role in (
        "fde_api_role",
        "fde_rls_user",
        "fde_integrity_validator",
        "fde_migrator",
        "anon",
        "authenticated",
    ):
        assert (
            admin_conn.execute(
                text("SELECT has_function_privilege(:r, CAST(:sig AS regprocedure), 'EXECUTE')"),
                {"r": role, "sig": ROUTINES[name]},
            ).scalar_one()
            is False
        ), role


def test_guard_trigger_function(admin_conn: Connection) -> None:
    row = admin_conn.execute(
        text(
            "SELECT pg_get_userbyid(p.proowner) AS owner, p.prosecdef, p.proconfig, "
            "t.tgtype, t.tgenabled FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid "
            "WHERE t.tgrelid = 'app.account_deletion_requests'::regclass AND NOT t.tgisinternal"
        )
    ).one()
    # tgtype 19 = ROW (1) + BEFORE (2) + UPDATE (16).
    assert tuple(row) == ("fde_migrator", False, ['search_path=""'], 19, "O")


def test_worker_has_no_direct_table_access(worker_conn: Connection) -> None:
    for statement in (
        "SELECT * FROM app.account_deletion_requests",
        "INSERT INTO app.account_deletion_requests (user_id) VALUES (gen_random_uuid())",
        "UPDATE app.account_deletion_requests SET attempt_count = 0",
        "DELETE FROM app.account_deletion_requests",
        "DELETE FROM app.transactions",
        "SELECT * FROM app.user_profiles",
    ):
        with pytest.raises(DBAPIError) as exc:
            worker_conn.execute(text(statement))
        assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE, statement
        worker_conn.rollback()


def test_operator_has_no_direct_table_access(operator_conn: Connection) -> None:
    for statement in (
        "SELECT * FROM app.account_deletion_requests",
        "UPDATE app.account_deletion_requests SET status = 'PENDING_AUTH_DELETION'",
        "DELETE FROM app.account_deletion_requests",
        "SELECT * FROM app.user_profiles",
    ):
        with pytest.raises(DBAPIError) as exc:
            operator_conn.execute(text(statement))
        assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE, statement
        operator_conn.rollback()


def test_worker_cannot_requeue(worker_conn: Connection) -> None:
    with pytest.raises(DBAPIError) as exc:
        worker_conn.execute(
            text("SELECT app.requeue_failed_deletion(gen_random_uuid(), 'a long enough reason')")
        )
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE


@pytest.mark.parametrize(
    "call",
    [
        "SELECT * FROM app.claim_deletion_job(60)",
        "SELECT app.record_auth_deletion_result(gen_random_uuid(), gen_random_uuid(), 204)",
        "SELECT app.execute_user_purge(gen_random_uuid(), gen_random_uuid())",
    ],
)
def test_operator_cannot_run_worker_steps(operator_conn: Connection, call: str) -> None:
    with pytest.raises(DBAPIError) as exc:
        operator_conn.execute(text(call))
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE


@pytest.mark.parametrize(
    "call",
    [
        "SELECT * FROM app.claim_deletion_job(60)",
        "SELECT app.execute_user_purge(gen_random_uuid(), gen_random_uuid())",
        "SELECT app.requeue_failed_deletion(gen_random_uuid(), 'a long enough reason')",
    ],
)
def test_api_role_cannot_run_any_routine(api_conn: Connection, call: str) -> None:
    with pytest.raises(DBAPIError) as exc:
        api_conn.execute(text(call))
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE
    api_conn.rollback()
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, str(uuid.uuid4())) as conn:
        conn.execute(text(call))
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE


# --- fde_rls_user behaviour ------------------------------------------------------------------


def test_rls_user_inserts_and_reads_only_its_own_pending_request(
    api_conn: Connection, admin_conn: Connection
) -> None:
    alice, bob = str(uuid.uuid4()), str(uuid.uuid4())
    with rls_tx(api_conn, alice) as conn:
        conn.execute(INSERT_REQUEST, {"u": alice})
    with rls_tx(api_conn, bob) as conn:
        conn.execute(INSERT_REQUEST, {"u": bob})
    with rls_tx(api_conn, alice) as conn:
        seen = conn.execute(text("SELECT user_id::text FROM app.account_deletion_requests"))
        assert list(seen.scalars()) == [alice]

    carol = str(uuid.uuid4())
    attempts: list[tuple[str, dict[str, Any]]] = [
        # Another user's row: rejected by the WITH CHECK of the owner policy.
        ("INSERT INTO app.account_deletion_requests (user_id) VALUES (:u)", {"u": bob}),
        # Only a brand-new PENDING_AUTH_DELETION row may be inserted.
        (
            "INSERT INTO app.account_deletion_requests (user_id, status, auth_deleted_at) "
            "VALUES (:u, 'AUTH_DELETED', now())",
            {"u": carol},
        ),
        (
            "INSERT INTO app.account_deletion_requests (user_id, attempt_count) VALUES (:u, 1)",
            {"u": carol},
        ),
        # No UPDATE and no DELETE privilege at all.
        ("UPDATE app.account_deletion_requests SET attempt_count = 1", {}),
        ("DELETE FROM app.account_deletion_requests", {}),
    ]
    for statement, params in attempts:
        with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, carol) as conn:
            conn.execute(text(statement), params)
        assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE, statement


def test_rls_user_without_context_sees_and_inserts_nothing(api_conn: Connection) -> None:
    with rls_tx(api_conn, None) as conn:
        assert (
            conn.execute(text("SELECT count(*) FROM app.account_deletion_requests")).scalar_one()
            == 0
        )
    with pytest.raises(DBAPIError) as exc, rls_tx(api_conn, None) as conn:
        conn.execute(INSERT_REQUEST, {"u": str(uuid.uuid4())})
    assert sqlstate(exc) == INSUFFICIENT_PRIVILEGE


# --- state machine (FDE04) -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "assignments"),
    [
        ("PENDING_AUTH_DELETION", TO_COMPLETED + ", auth_deleted_at = now()"),
        ("AUTH_DELETED", TO_FAILED),
        ("FAILED", TO_AUTH_DELETED + ", failed_at = NULL, failure_stage = NULL"),
        (
            "FAILED",
            TO_COMPLETED + ", auth_deleted_at = now(), failed_at = NULL, failure_stage = NULL",
        ),
        ("COMPLETED", "last_error = 'touch'"),
        ("COMPLETED", "status = 'PENDING_AUTH_DELETION', completed_at = NULL"),
        ("COMPLETED", "updated_at = now()"),
        ("AUTH_DELETED", "status = 'PENDING_AUTH_DELETION', auth_deleted_at = NULL"),
        ("FAILED", "attempt_count = attempt_count + 1"),
    ],
)
def test_forbidden_transitions_raise_fde04(
    admin_conn: Connection, start: str, assignments: str
) -> None:
    request_id = request_in(admin_conn, start)
    with pytest.raises(DBAPIError) as exc:
        admin_update(admin_conn, request_id, assignments)
    assert sqlstate(exc) == TRANSITION
    assert "ACCOUNT_DELETION_INVALID_TRANSITION" in str(exc.value)


@pytest.mark.parametrize(
    "column",
    [
        "user_id = gen_random_uuid()",
        "requested_at = now() - interval '1 day'",
        "id = gen_random_uuid()",
    ],
)
def test_identity_columns_are_immutable(admin_conn: Connection, column: str) -> None:
    request_id = request_in(admin_conn, "PENDING_AUTH_DELETION")
    with pytest.raises(DBAPIError) as exc:
        admin_update(admin_conn, request_id, column)
    assert sqlstate(exc) == TRANSITION


def test_allowed_transitions(admin_conn: Connection) -> None:
    request_id = request_in(admin_conn, "PENDING_AUTH_DELETION")
    admin_update(admin_conn, request_id, "attempt_count = attempt_count + 1")  # same-status
    admin_update(admin_conn, request_id, TO_FAILED)
    admin_update(admin_conn, request_id, TO_PENDING)
    admin_update(admin_conn, request_id, TO_AUTH_DELETED)
    admin_update(admin_conn, request_id, "next_attempt_at = now() + interval '1 minute'")
    admin_update(admin_conn, request_id, TO_COMPLETED)
    row = admin_conn.execute(
        text(
            "SELECT status, requeue_count, updated_at > created_at AS touched "
            "FROM app.account_deletion_requests WHERE id = :id"
        ),
        {"id": request_id},
    ).one()
    admin_conn.rollback()
    assert tuple(row) == ("COMPLETED", 1, True)
