"""Milestone 10 in PostgreSQL 16: ``app.idempotency_keys`` and ``app.audit_events``.

Catalog checks (owners, forced RLS, policies, privileges, columns, constraints,
indexes, the guard trigger) run as the bootstrap superuser. Behavioural checks
connect as the runtime login role (``fde_api_role``) and switch with ``SET
LOCAL ROLE fde_rls_user`` exactly like the API does.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from tests.integration.helpers import (
    CHECK_VIOLATION,
    FOREIGN_KEY_VIOLATION,
    INSUFFICIENT_PRIVILEGE,
    rls_tx,
    sqlstate,
)

pytestmark = pytest.mark.usefixtures("clean_profiles")

KEYS = "idempotency_keys"
EVENTS = "audit_events"
FENCE = "FDE03"
UNIQUE_VIOLATION = "23505"
POLICY_EXPR = (
    "(user_id = (NULLIF(current_setting('app.current_user_id'::text, true), ''::text))::uuid)"
)
ALL_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
NO_PRIVILEGE_ROLES = (
    "fde_api_role",
    "fde_deletion_worker",
    "fde_deletion_operator",
    # fde_deletion_executor: SELECT, DELETE since Milestone 11 (test_m11_schema_rls.py).
    "fde_integrity_validator",
    "anon",
    "authenticated",
    "public",
)
HASH = "a" * 64

INSERT_KEY = text(
    "INSERT INTO app.idempotency_keys (id, user_id, method, route_template, idempotency_key, "
    "request_hash, claim_token, status, locked_until, expires_at, response_status, "
    "response_body, completed_at) VALUES (:id, :user_id, :method, :route_template, "
    ":idempotency_key, :request_hash, :claim_token, :status, now() + :lease, now() + :ttl, "
    ":response_status, CAST(:response_body AS jsonb), :completed_at)"
)
INSERT_EVENT = text(
    "INSERT INTO app.audit_events (id, user_id, event_type, entity_type, entity_id, "
    "request_id, idempotency_key, metadata) VALUES (:id, :user_id, :event_type, :entity_type, "
    ":entity_id, :request_id, :idempotency_key, CAST(:metadata AS jsonb))"
)


def new_user(admin_conn: Connection) -> str:
    user_id = str(uuid.uuid4())
    admin_conn.execute(text("INSERT INTO app.user_profiles (user_id) VALUES (:u)"), {"u": user_id})
    admin_conn.commit()
    return user_id


@pytest.fixture
def owner(admin_conn: Connection) -> str:
    return new_user(admin_conn)


@pytest.fixture
def other(admin_conn: Connection) -> str:
    return new_user(admin_conn)


def key_row(user_id: str, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "method": "POST",
        "route_template": "/api/v1/transactions",
        "idempotency_key": f"key-{uuid.uuid4()}",
        "request_hash": HASH,
        "claim_token": str(uuid.uuid4()),
        "status": "IN_PROGRESS",
        "lease": "60 seconds",
        "ttl": "24 hours",
        "response_status": None,
        "response_body": None,
        "completed_at": None,
    }
    values.update(overrides)
    return values


def completed_row(user_id: str, **overrides: Any) -> dict[str, Any]:
    done = {
        "status": "COMPLETED",
        "response_status": 201,
        "response_body": '{"id": "x"}',
        "completed_at": "2026-12-21T00:00:00Z",
    }
    return key_row(user_id, **(done | overrides))


def event_row(user_id: str, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "event_type": "transaction.created",
        "entity_type": "transaction",
        "entity_id": str(uuid.uuid4()),
        "request_id": "req-1",
        "idempotency_key": None,
        "metadata": '{"amount_inr": "10.00"}',
    }
    values.update(overrides)
    return values


def insert(conn: Connection, user_id: str, statement: Any, values: dict[str, Any]) -> None:
    with rls_tx(conn, user_id):
        conn.execute(statement, values)


def expect_violation(
    conn: Connection, user_id: str | None, code: str, statement: Any, values: Any
) -> pytest.ExceptionInfo[DBAPIError]:
    with pytest.raises(DBAPIError) as exc, rls_tx(conn, user_id):
        conn.execute(statement, values)
    assert sqlstate(exc) == code, exc.value
    return exc


def _privileges(admin_conn: Connection, role: str, table: str) -> set[str]:
    return {
        privilege
        for privilege in ALL_PRIVILEGES
        if admin_conn.execute(
            text("SELECT has_table_privilege(:r, :t, :p)"),
            {"r": role, "t": f"app.{table}", "p": privilege},
        ).scalar_one()
    }


# --- catalog ---------------------------------------------------------------------------------


@pytest.mark.parametrize("table", [KEYS, EVENTS])
def test_table_owned_by_migrator_with_forced_rls(admin_conn: Connection, table: str) -> None:
    row = admin_conn.execute(
        text(
            "SELECT pg_get_userbyid(c.relowner) AS owner, c.relrowsecurity, "
            "c.relforcerowsecurity FROM pg_class c JOIN pg_namespace n "
            "ON n.oid = c.relnamespace WHERE n.nspname = 'app' AND c.relname = :t"
        ),
        {"t": table},
    ).one()
    assert tuple(row) == ("fde_migrator", True, True)


@pytest.mark.parametrize("table", [KEYS, EVENTS])
def test_single_fail_closed_owner_policy(admin_conn: Connection, table: str) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT policyname, permissive, roles, cmd, qual, with_check "
            "FROM pg_policies WHERE schemaname = 'app' AND tablename = :t"
            # The purge executor's policies (Milestone 11) are checked in test_m11_schema_rls.py.
            " AND policyname NOT LIKE '%\\_deletion\\_executor'"
        ),
        {"t": table},
    ).all()
    assert [tuple(r) for r in rows] == [
        (
            f"{table}_owner_isolation",
            "PERMISSIVE",
            ["fde_rls_user"],
            "ALL",
            POLICY_EXPR,
            POLICY_EXPR,
        )
    ]


def test_rls_user_privileges_never_include_delete(admin_conn: Connection) -> None:
    assert _privileges(admin_conn, "fde_rls_user", KEYS) == {"SELECT", "INSERT", "UPDATE"}
    # Append-only: no UPDATE and no DELETE on audit events.
    assert _privileges(admin_conn, "fde_rls_user", EVENTS) == {"SELECT", "INSERT"}


@pytest.mark.parametrize("table", [KEYS, EVENTS])
@pytest.mark.parametrize("role", NO_PRIVILEGE_ROLES)
def test_no_privileges_for_other_roles(admin_conn: Connection, table: str, role: str) -> None:
    assert _privileges(admin_conn, role, table) == set()


def _columns(admin_conn: Connection, table: str) -> dict[str, tuple[str, str, str | None]]:
    rows = admin_conn.execute(
        text(
            "SELECT column_name, format_type(a.atttypid, a.atttypmod) AS type, "
            "is_nullable, column_default FROM information_schema.columns c "
            "JOIN pg_attribute a ON a.attrelid = ('app.' || c.table_name)::regclass "
            "AND a.attname = c.column_name "
            "WHERE c.table_schema = 'app' AND c.table_name = :t"
        ),
        {"t": table},
    ).all()
    return {r.column_name: (r.type, r.is_nullable, r.column_default) for r in rows}


def test_idempotency_key_columns(admin_conn: Connection) -> None:
    assert _columns(admin_conn, KEYS) == {
        "id": ("uuid", "NO", "gen_random_uuid()"),
        "user_id": ("uuid", "NO", None),
        "method": ("character varying(10)", "NO", None),
        "route_template": ("character varying(160)", "NO", None),
        "idempotency_key": ("character varying(128)", "NO", None),
        "request_hash": ("character(64)", "NO", None),
        "claim_token": ("uuid", "NO", None),
        "status": ("character varying(20)", "NO", "'IN_PROGRESS'::character varying"),
        "locked_until": ("timestamp with time zone", "NO", None),
        "expires_at": ("timestamp with time zone", "NO", None),
        "response_status": ("integer", "YES", None),
        "response_body": ("jsonb", "YES", None),
        "completed_at": ("timestamp with time zone", "YES", None),
        "created_at": ("timestamp with time zone", "NO", "now()"),
        "updated_at": ("timestamp with time zone", "NO", "now()"),
    }


def test_audit_event_columns(admin_conn: Connection) -> None:
    assert _columns(admin_conn, EVENTS) == {
        "id": ("uuid", "NO", "gen_random_uuid()"),
        "user_id": ("uuid", "NO", None),
        "event_type": ("character varying(80)", "NO", None),
        "entity_type": ("character varying(64)", "NO", None),
        "entity_id": ("uuid", "YES", None),
        "request_id": ("character varying(64)", "YES", None),
        "idempotency_key": ("character varying(128)", "YES", None),
        "metadata": ("jsonb", "NO", "'{}'::jsonb"),
        "created_at": ("timestamp with time zone", "NO", "now()"),
    }


def _constraints(admin_conn: Connection, table: str) -> dict[str, str]:
    rows = admin_conn.execute(
        text(
            "SELECT conname, pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid = ('app.' || :t)::regclass"
        ),
        {"t": table},
    ).all()
    return {r.conname: r.definition for r in rows}


def test_idempotency_key_constraints(admin_conn: Connection) -> None:
    constraints = _constraints(admin_conn, KEYS)
    assert set(constraints) == {
        "pk_idempotency_keys",
        "fk_idempotency_keys_user_id_user_profiles",
        "uq_idempotency_keys_user_method_route_key",
        "ck_idempotency_keys_method",
        "ck_idempotency_keys_route_template_not_blank",
        "ck_idempotency_keys_idempotency_key_not_blank",
        "ck_idempotency_keys_request_hash_hex",
        "ck_idempotency_keys_status",
        "ck_idempotency_keys_response_status_range",
        "ck_idempotency_keys_status_response",
        "ck_idempotency_keys_expires_after_created",
    }
    assert all(len(name.encode()) <= 63 for name in constraints)
    assert constraints["uq_idempotency_keys_user_method_route_key"] == (
        "UNIQUE (user_id, method, route_template, idempotency_key)"
    )
    assert constraints["fk_idempotency_keys_user_id_user_profiles"] == (
        "FOREIGN KEY (user_id) REFERENCES app.user_profiles(user_id)"
    )
    assert constraints["ck_idempotency_keys_request_hash_hex"] == (
        "CHECK ((request_hash ~ '^[0-9a-f]{64}$'::text))"
    )
    assert constraints["ck_idempotency_keys_expires_after_created"] == (
        "CHECK ((expires_at > created_at))"
    )
    assert "BETWEEN 200 AND 599" not in constraints["ck_idempotency_keys_response_status_range"]
    assert ">= 200" in constraints["ck_idempotency_keys_response_status_range"]
    assert "<= 599" in constraints["ck_idempotency_keys_response_status_range"]


def test_audit_event_constraints(admin_conn: Connection) -> None:
    constraints = _constraints(admin_conn, EVENTS)
    assert constraints == {
        "pk_audit_events": "PRIMARY KEY (id)",
        "fk_audit_events_user_id_user_profiles": (
            "FOREIGN KEY (user_id) REFERENCES app.user_profiles(user_id)"
        ),
        "ck_audit_events_event_type_not_blank": "CHECK ((btrim((event_type)::text) <> ''::text))",
        "ck_audit_events_entity_type_not_blank": (
            "CHECK ((btrim((entity_type)::text) <> ''::text))"
        ),
        "ck_audit_events_metadata_object": "CHECK ((jsonb_typeof(metadata) = 'object'::text))",
    }


def test_indexes(admin_conn: Connection) -> None:
    rows = admin_conn.execute(
        text(
            "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'app' "
            "AND tablename IN ('idempotency_keys', 'audit_events') ORDER BY indexname"
        )
    ).all()
    defs = {r.indexname: r.indexdef.split(" USING btree ")[1] for r in rows}
    assert defs == {
        "pk_idempotency_keys": "(id)",
        "uq_idempotency_keys_user_method_route_key": (
            "(user_id, method, route_template, idempotency_key)"
        ),
        "ix_idempotency_keys_user_id_expires_at": "(user_id, expires_at)",
        "pk_audit_events": "(id)",
        "ix_audit_events_user_id_created_at": "(user_id, created_at DESC, id DESC)",
        "ix_audit_events_user_id_event_type_created_at": ("(user_id, event_type, created_at DESC)"),
    }


def test_guard_trigger_function_definition(admin_conn: Connection) -> None:
    row = admin_conn.execute(
        text(
            "SELECT pg_get_userbyid(p.proowner) AS owner, p.prosecdef, p.proconfig, "
            "has_function_privilege('public', p.oid, 'EXECUTE') AS public_exec, "
            "has_function_privilege('fde_rls_user', p.oid, 'EXECUTE') AS rls_exec "
            "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'app' AND p.proname = 'trg_guard_idempotency_key_update'"
        )
    ).one()
    assert (row.owner, row.prosecdef, row.proconfig) == ("fde_migrator", False, ['search_path=""'])
    assert not row.public_exec
    assert not row.rls_exec
    trigger = admin_conn.execute(
        text(
            "SELECT tgname, tgenabled, pg_get_triggerdef(t.oid) AS definition FROM pg_trigger t "
            "WHERE tgrelid = 'app.idempotency_keys'::regclass AND NOT tgisinternal"
        )
    ).one()
    assert trigger.tgname == "trg_idempotency_keys_guard_update"
    assert trigger.tgenabled == "O"
    assert "BEFORE UPDATE ON app.idempotency_keys FOR EACH ROW" in trigger.definition
    assert "EXECUTE FUNCTION app.trg_guard_idempotency_key_update()" in trigger.definition
    assert (
        admin_conn.execute(
            text(
                "SELECT count(*) FROM pg_trigger WHERE tgrelid = 'app.audit_events'::regclass "
                "AND NOT tgisinternal"
            )
        ).scalar_one()
        == 0
    )


# --- behaviour as fde_rls_user ---------------------------------------------------------------


def test_owner_inserts_and_reads_and_others_see_nothing(
    api_conn: Connection, owner: str, other: str
) -> None:
    insert(api_conn, owner, INSERT_KEY, key_row(owner))
    insert(api_conn, owner, INSERT_EVENT, event_row(owner))
    with rls_tx(api_conn, owner):
        assert api_conn.execute(text("SELECT count(*) FROM app.idempotency_keys")).scalar() == 1
        assert api_conn.execute(text("SELECT count(*) FROM app.audit_events")).scalar() == 1
    for user in (other, None):
        with rls_tx(api_conn, user):
            assert api_conn.execute(text("SELECT count(*) FROM app.idempotency_keys")).scalar() == 0
            assert api_conn.execute(text("SELECT count(*) FROM app.audit_events")).scalar() == 0


def test_rows_for_another_user_are_refused(api_conn: Connection, owner: str, other: str) -> None:
    expect_violation(api_conn, owner, INSUFFICIENT_PRIVILEGE, INSERT_KEY, key_row(other))
    expect_violation(api_conn, owner, INSUFFICIENT_PRIVILEGE, INSERT_EVENT, event_row(other))
    expect_violation(api_conn, None, INSUFFICIENT_PRIVILEGE, INSERT_EVENT, event_row(owner))


def test_rows_cannot_change_owner(api_conn: Connection, owner: str, other: str) -> None:
    row = key_row(owner)
    insert(api_conn, owner, INSERT_KEY, row)
    expect_violation(
        api_conn,
        owner,
        INSUFFICIENT_PRIVILEGE,
        text("UPDATE app.idempotency_keys SET user_id = :o WHERE id = :id"),
        {"o": other, "id": row["id"]},
    )


def test_delete_is_denied_on_both_tables(api_conn: Connection, owner: str) -> None:
    insert(api_conn, owner, INSERT_KEY, key_row(owner))
    insert(api_conn, owner, INSERT_EVENT, event_row(owner))
    for table in (KEYS, EVENTS):
        expect_violation(
            api_conn,
            owner,
            INSUFFICIENT_PRIVILEGE,
            text(f"DELETE FROM app.{table}"),  # noqa: S608
            {},
        )
        expect_violation(api_conn, owner, INSUFFICIENT_PRIVILEGE, text(f"TRUNCATE app.{table}"), {})


def test_audit_events_cannot_be_updated(api_conn: Connection, owner: str) -> None:
    row = event_row(owner)
    insert(api_conn, owner, INSERT_EVENT, row)
    expect_violation(
        api_conn,
        owner,
        INSUFFICIENT_PRIVILEGE,
        text("UPDATE app.audit_events SET event_type = 'x' WHERE id = :id"),
        {"id": row["id"]},
    )


def test_unknown_user_is_a_foreign_key_violation(api_conn: Connection) -> None:
    ghost = str(uuid.uuid4())
    expect_violation(api_conn, ghost, FOREIGN_KEY_VIOLATION, INSERT_KEY, key_row(ghost))
    expect_violation(api_conn, ghost, FOREIGN_KEY_VIOLATION, INSERT_EVENT, event_row(ghost))


def test_one_claim_per_user_method_route_and_key(
    api_conn: Connection, owner: str, other: str
) -> None:
    first = key_row(owner, idempotency_key="same")
    insert(api_conn, owner, INSERT_KEY, first)
    expect_violation(
        api_conn, owner, UNIQUE_VIOLATION, INSERT_KEY, key_row(owner, idempotency_key="same")
    )
    # Another route, another method or another user may use the same key.
    insert(api_conn, owner, INSERT_KEY, key_row(owner, idempotency_key="same", route_template="/x"))
    insert(api_conn, owner, INSERT_KEY, key_row(owner, idempotency_key="same", method="PATCH"))
    insert(api_conn, other, INSERT_KEY, key_row(other, idempotency_key="same"))


@pytest.mark.parametrize(
    "overrides",
    [
        {"method": "GET"},
        {"method": "DELETE"},
        {"route_template": "  "},
        {"idempotency_key": " "},
        {"request_hash": "A" * 64},
        {"request_hash": "a" * 63 + "g"},
        {"status": "DONE"},
        {"response_status": 201},  # IN_PROGRESS with a response
        {"response_body": "{}"},
        {"completed_at": "2026-12-21T00:00:00Z"},
        {"ttl": "0 seconds"},  # expires_at must be after created_at
        {"ttl": "-1 hour"},
    ],
)
def test_idempotency_key_checks(
    api_conn: Connection, owner: str, overrides: dict[str, Any]
) -> None:
    expect_violation(api_conn, owner, CHECK_VIOLATION, INSERT_KEY, key_row(owner, **overrides))


@pytest.mark.parametrize(
    "overrides",
    [
        {"response_status": None},  # COMPLETED without a response status
        {"completed_at": None},
        {"response_status": 199},
        {"response_status": 600},
    ],
)
def test_completed_row_checks(api_conn: Connection, owner: str, overrides: dict[str, Any]) -> None:
    expect_violation(
        api_conn, owner, CHECK_VIOLATION, INSERT_KEY, completed_row(owner, **overrides)
    )


def test_completed_row_may_have_no_body(api_conn: Connection, owner: str) -> None:
    insert(api_conn, owner, INSERT_KEY, completed_row(owner, response_body=None))


@pytest.mark.parametrize(
    "overrides",
    [
        {"event_type": " "},
        {"entity_type": ""},
        {"metadata": "[]"},
        {"metadata": '"text"'},
        {"metadata": "null"},  # a JSON null, not SQL NULL
    ],
)
def test_audit_event_checks(api_conn: Connection, owner: str, overrides: dict[str, Any]) -> None:
    expect_violation(api_conn, owner, CHECK_VIOLATION, INSERT_EVENT, event_row(owner, **overrides))


def test_audit_metadata_defaults_to_an_empty_object(api_conn: Connection, owner: str) -> None:
    with rls_tx(api_conn, owner):
        api_conn.execute(
            text(
                "INSERT INTO app.audit_events (user_id, event_type, entity_type) "
                "VALUES (:u, 'snapshot.created', 'balance_snapshot')"
            ),
            {"u": owner},
        )
        assert api_conn.execute(text("SELECT metadata FROM app.audit_events")).scalar() == {}


# --- the guard trigger (FDE03) ---------------------------------------------------------------


def test_completion_with_another_claim_token_is_rejected(api_conn: Connection, owner: str) -> None:
    row = key_row(owner)
    insert(api_conn, owner, INSERT_KEY, row)
    exc = expect_violation(
        api_conn,
        owner,
        FENCE,
        text(
            "UPDATE app.idempotency_keys SET status = 'COMPLETED', response_status = 201, "
            "completed_at = now(), claim_token = gen_random_uuid() WHERE id = :id"
        ),
        {"id": row["id"]},
    )
    assert "different claim token" in str(exc.value)
    # With the same token the transition is allowed.
    with rls_tx(api_conn, owner):
        api_conn.execute(
            text(
                "UPDATE app.idempotency_keys SET status = 'COMPLETED', response_status = 201, "
                "completed_at = now() WHERE id = :id"
            ),
            {"id": row["id"]},
        )


@pytest.mark.parametrize(
    "assignment",
    [
        "response_status = 500",
        "response_body = '{}'::jsonb",
        "locked_until = now()",
        "request_hash = repeat('b', 64)",
        "status = 'IN_PROGRESS', response_status = NULL, response_body = NULL, completed_at = NULL",
    ],
)
def test_unexpired_completed_row_is_immutable(
    api_conn: Connection, admin_conn: Connection, owner: str, assignment: str
) -> None:
    row = completed_row(owner)
    insert(api_conn, owner, INSERT_KEY, row)
    statement = text(f"UPDATE app.idempotency_keys SET {assignment} WHERE id = :id")  # noqa: S608
    expect_violation(api_conn, owner, FENCE, statement, {"id": row["id"]})
    # The trigger binds the bootstrap superuser too.
    with pytest.raises(DBAPIError) as exc:
        admin_conn.execute(statement, {"id": row["id"]})
    admin_conn.rollback()
    assert sqlstate(exc) == FENCE


def test_expired_completed_row_can_be_reclaimed(api_conn: Connection, owner: str) -> None:
    row = completed_row(owner, ttl="1 second")
    insert(api_conn, owner, INSERT_KEY, row)
    api_conn.execute(text("SELECT pg_sleep(1.1)"))
    api_conn.rollback()
    with rls_tx(api_conn, owner):
        api_conn.execute(
            text(
                "UPDATE app.idempotency_keys SET status = 'IN_PROGRESS', "
                "claim_token = gen_random_uuid(), response_status = NULL, response_body = NULL, "
                "completed_at = NULL, locked_until = now() + interval '60 seconds', "
                "expires_at = now() + interval '24 hours' WHERE id = :id"
            ),
            {"id": row["id"]},
        )


def test_in_progress_row_can_be_reclaimed_and_released(api_conn: Connection, owner: str) -> None:
    row = key_row(owner)
    insert(api_conn, owner, INSERT_KEY, row)
    with rls_tx(api_conn, owner):
        api_conn.execute(
            text(
                "UPDATE app.idempotency_keys SET claim_token = gen_random_uuid(), "
                "locked_until = now() WHERE id = :id"
            ),
            {"id": row["id"]},
        )
