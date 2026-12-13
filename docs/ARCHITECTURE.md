# Architecture

> **Provenance:** Written in Milestone 1 from the frozen invariants quoted in the Milestone 1 task brief. The full Architecture v1.3 / v1.3.1 Addendum text was not in the repository. Sections marked *Pending transcription* must be filled from the frozen source, not invented.

## Overview

A modular monolith (Architecture v1.3 foundation invariant):

```
frontend/  React + TypeScript + Vite + Tailwind CSS ──HTTP──▶ backend/ FastAPI (/api/v1)
                                                                 │ SQLAlchemy 2.x + psycopg 3
                                                                 ▼
                                                      PostgreSQL 16, schema "app"
```

## Backend layout (`backend/app`)

| Package | Responsibility | M1 state |
|---------|----------------|----------|
| `main.py` | App factory: middleware, error handlers, routers | Implemented |
| `core/config.py` | Fail-closed settings from the environment | Implemented |
| `core/logging.py` | JSON logging, `request_id` correlation, redaction | Implemented |
| `core/middleware.py` | `X-Request-ID` assignment and request logging | Implemented |
| `core/errors.py` | Standard error envelope handlers | Implemented |
| `db/session.py` | Runtime engine (`fde_api_role`), session factory | Implemented |
| `db/base.py` | Declarative base, metadata pinned to schema `app` | Implemented |
| `db/migrations/` | Alembic env and revisions (`fde_migrator`) | Baseline only |
| `api/v1/` | Versioned routers; `endpoints/health.py` | Health only |
| `domain/`, `services/`, `repositories/`, `adapters/`, `models/` | Business layers | Empty placeholders |

## Request pipeline

1. `RequestContextMiddleware` (outermost) accepts a valid incoming
   `X-Request-ID` (8–128 chars of `[A-Za-z0-9._-]`) or generates a UUID4.
   It stores the id in `request.state` and a context variable, adds it to
   every response, and logs one JSON line per request.
2. `CORSMiddleware` allows only the origins in `CORS_ALLOWED_ORIGINS`, with no credentials.
3. Routers under `/api/v1`.
4. Exception handlers render the standard envelope (Architecture v1.3).

## Database

See [DATA_MODEL.md](DATA_MODEL.md) and [ADR-0007](decisions/ADR-0007.md) (Supabase Auth, `app` schema ownership, the 7 application roles, RLS). The ADR register is in [decisions/README.md](decisions/README.md).

## Frontend layout (`frontend/src`)

| File | Responsibility |
|------|----------------|
| `App.tsx` | Shell: title, tagline, system status panel |
| `components/HealthStatus.tsx` | Loading, healthy and error states for `/api/v1/health` |
| `lib/apiClient.ts` | Typed fetch wrapper; parses the error envelope into `ApiError` |
| `lib/formatters.ts` | `formatINR` (`en-IN`, INR, 2 decimals) |
