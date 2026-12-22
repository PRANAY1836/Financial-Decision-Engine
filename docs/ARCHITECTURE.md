# Architecture

> **Status:** describes the code as of Milestone 12 plus the post-M12 deployment and UI work (2026-12-23). The system is deployed; see [DEPLOYMENT.md](DEPLOYMENT.md).
>
> **Provenance:** started in Milestone 1 from the frozen invariants quoted in that task brief. The full Architecture v1.3 / v1.3.1 Addendum text is not in this repository.

## Overview

A modular monolith (Architecture v1.3 foundation invariant):

```
Browser: React SPA (Vercel) ──sign-in only──▶ Supabase Auth
   │                                              ▲
   │ HTTPS, Bearer JWT                            │ public keys (JWKS)
   ▼                                              │
FastAPI /api/v1 (Render) ─────────────────────────┘
   │ SQLAlchemy 2.x + psycopg 3
   ▼
PostgreSQL 16, schema "app" (Supabase)
   ▲
   │ three SECURITY DEFINER routines only
Deletion worker: separate process, disabled on the free tier
```

The browser never queries tables. Every piece of financial data goes through the API.

## Backend layout (`backend/app`)

| Package | Responsibility |
|---------|----------------|
| `main.py` | App factory: middleware, error handlers, routers, token verifier, rate limiter |
| `core/` | Fail-closed settings, JWT verification and the JWKS cache, rate limiting, security headers, request ids, JSON logging with redaction, the error envelope |
| `api/` | Request dependencies (authentication, RLS session, deletion lockout) and `Idempotency-Key` handling |
| `api/v1/` | 58 routes in 17 endpoint modules, plus the request and response schemas |
| `services/` | Use cases: orchestration, row locking, audit events, idempotency |
| `domain/` | The financial engine: pure functions and dataclasses |
| `repositories/` | SQLAlchemy queries, always on an RLS-bound session |
| `models/` | SQLAlchemy models for schema `app` |
| `db/` | Runtime engine (`fde_api_role`), RLS binding, SQLSTATE handling, Alembic revisions `0001`–`0009` (run as `fde_migrator`) |
| `workers/` | The account-deletion worker, its own process with its own database role |
| `adapters/` | Reserved for external integrations; unused today |

### Layer rules

- Requests flow `api/` → `services/` → `domain/` and `repositories/`. Services load data, hand it to the domain as plain values, and store the result.
- `domain/` imports only the standard library and other `domain/` modules. It does no I/O, reads no clock and uses no floats: money is `Decimal`, and "today" is always passed in.
- `domain/` never calls `repositories/`, and `services/`, `domain/` and `repositories/` never import from `api/`.
- `api/` may import types and constants from the inner layers: response schemas map domain results, and three endpoints use repository filter or key types. Queries still run through services.

### Domain modules

| Module | Responsibility |
|--------|----------------|
| `cashflow.py` | Day-by-day projection of liquid (`L`) and unencumbered (`U`) cash |
| `sts.py` | Safe-to-Spend and the Horizon Cliff |
| `simulator.py`, `emi.py` | Pay now, wait or EMI; exact amortisation schedules |
| `alerts.py` | Early-warning alerts, computed on read |
| `snapshot_rules.py` | Balance anchors and freshness |
| `recurrence.py` | Recurring dates |
| `reconciliation.py` | Scoring matches between occurrences and transactions |
| `csv_import.py` | Statement parsing and duplicate detection |

The rules themselves are in [FINANCIAL_RULES.md](FINANCIAL_RULES.md).

## Request pipeline

Middleware, outermost first:

1. `SecurityHeadersMiddleware` adds `nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer` to every response, and `Cache-Control: no-store` under `/api/v1/`.
2. `RequestContextMiddleware` accepts a valid incoming `X-Request-ID` (8–128 characters of `[A-Za-z0-9._-]`) or generates a UUID4. It adds the id to the response and logs one JSON line per request.
3. `CORSMiddleware` allows only the origins in `CORS_ALLOWED_ORIGINS`, with no credentials.
4. `RateLimitMiddleware` applies in-process limits per verified user, or per client address without a valid token. It runs before any route or database work.

Then, for every route except `GET /api/v1/health`:

5. `get_current_user` verifies the Supabase access token against the cached JWKS (RS256 or ES256 only). A bad token gets 401 before a database connection is taken.
6. `get_rls_session` opens the request's transaction, runs `SET LOCAL ROLE fde_rls_user` and sets `app.current_user_id`.
7. The profile is created on first use, and an account being deleted gets `403 ACCOUNT_DELETION_IN_PROGRESS`. The two `/me/deletion` routes handle this themselves, so the status stays readable.
8. The endpoint calls its service. The transaction commits **before** the response is sent, so a failed commit is never reported as success.

Errors use the standard envelope. See [API_CONTRACTS.md](API_CONTRACTS.md).

### Idempotent writes

Nine write routes accept an `Idempotency-Key`. With one, the key is claimed in a short transaction that commits first. The business write, its audit event and the stored response then commit together in the request's own transaction, fenced by a claim token. Repeating the request returns the stored response ([ADR-0009](decisions/ADR-0009.md)).

## Database

- 18 application tables in schema `app`, all with row-level security enabled and forced, and 39 policies in total.
- 7 application roles, none with `SUPERUSER` or `BYPASSRLS`. The API logs in as `fde_api_role`, which has no table access until it switches to `fde_rls_user` for a transaction.
- Triggers enforce snapshot dates (`FDE01`), transfer integrity at commit (`FDE02`), completed idempotency keys (`FDE03`) and the deletion state machine (`FDE04`). The deletion routines raise `FDE05`.
- Migrations always run through `infra/postgres/run-migrations.sh`.

See [DATA_MODEL.md](DATA_MODEL.md), [SECURITY_PRIVACY.md](SECURITY_PRIVACY.md), [ADR-0007](decisions/ADR-0007.md) and the [ADR register](decisions/README.md).

## Account deletion

`POST /api/v1/me/deletion` records a request and locks the account at once. The worker then claims the request, deletes the Supabase Auth user, and purges the user's rows from all 17 user-owned tables in one transaction. Its database role has no table access and can only call three routines. **The worker is not running on the free tier**, so requests wait at the first step ([DEPLOYMENT.md](DEPLOYMENT.md)).

## Frontend layout (`frontend/src`)

| Path | Responsibility |
|------|----------------|
| `App.tsx` | Signed-in shell: grouped sidebar, top bar, quick-add drawer, and 13 views loaded with `React.lazy` |
| `auth/` | Session state. `gateway.ts` is the only file allowed to import `@supabase/*` (enforced by ESLint) |
| `components/` | The view panels, charts (Recharts), forms and shared UI |
| `lib/apiClient.ts` | Typed API client: Bearer token, runtime checks on response shapes, error envelope to `ApiError` |
| `lib/` (rest) | Formatting, form and view helpers; amounts stay decimal strings |
| `nav/` | Navigation context shared by the views |
| `theme.ts`, `index.css` | Light (default) and dark themes from CSS variables, saved in `localStorage` |
