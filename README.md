# Financial Decision Engine (FDE)

***"Know before you spend."*** An India-first, INR-only web app for personal financial decision support.

[![CI](https://img.shields.io/github/actions/workflow/status/PRANAY1836/Financial-Decision-Engine/ci.yml?branch=main&label=CI&logo=githubactions&logoColor=white)](https://github.com/PRANAY1836/Financial-Decision-Engine/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![React 19](https://img.shields.io/badge/React-19-20232A?logo=react&logoColor=61DAFB)
![TypeScript 6](https://img.shields.io/badge/TypeScript-6-3178C6?logo=typescript&logoColor=white)
![Tailwind CSS 4](https://img.shields.io/badge/Tailwind_CSS-4-06B6D4?logo=tailwindcss&logoColor=white)

### **[Open the live demo →](https://financial-decision-engine-tau.vercel.app)**

The API runs on Render's free tier, so the first request after a quiet spell can take about 50 seconds.

## Demo videos

| Video | Length | Covers | Link |
|---|---|---|---|
| **Product and features** | 5:32 | All 13 views, how each one feeds Safe-to-Spend, and the Purchase Impact Simulator | Coming soon <!-- VIDEO 1: replace "Coming soon" with [Watch](URL) --> |
| **Architecture and tech stack** | 3:47 | Request lifecycle, modular monolith, PostgreSQL row-level security, triggers and cloud deployment | Coming soon <!-- VIDEO 2: replace "Coming soon" with [Watch](URL) --> |

## Why it exists

- Expense trackers look back: *"Where did my money go?"* FDE looks ahead: *"Can I afford this?"*
- **Safe-to-Spend** = `Liquid Cash − Upcoming Obligations − Earmarked Savings − Safety Buffer`, taken at the lowest point of a day-by-day projection and never below zero.
- The **Purchase Impact Simulator** compares paying now, waiting for the first safe date, and EMI, without changing any of your financial records.

## Features

| Area | View | What it does |
|---|---|---|
| **Decision** | Overview | Safe-to-Spend, projected cash curve, and a warning for trouble just past the horizon |
| | Simulator | Pay now vs. wait vs. EMI, with optional saved scenarios |
| | Alerts | Rule-based warnings: shortfalls, buffer breaches, overdue bills, budget pace, stale balances |
| **Money** | Accounts & Balances | Bank, cash and wallet accounts, anchored to dated balance snapshots |
| | Transactions | Income, expenses, refunds and transfers; entries are voided, never hard-deleted |
| | Budgets | Monthly limits by category |
| | Recurring | Bills and income, weekly to yearly, matched to real transactions |
| | Savings | Goals, with earmarks that lower Safe-to-Spend without moving cash |
| **Workspace** | Import CSV | Bank statement preview, duplicate detection, then commit |
| | Categories | Income and expense categories |
| | Activity | Append-only audit trail |
| | Profile | Safety buffer, default horizon, income certainty and time zone |
| | Account & Privacy | Account deletion requests |

Every view shares a light/dark theme and a quick-add drawer for logging expenses.

## Architecture

```mermaid
flowchart LR
    subgraph vercel["Vercel"]
        SPA["Browser app<br/>React + Vite SPA"]
    end

    subgraph render["Render, Oregon: FastAPI modular monolith"]
        direction TB
        API["api/<br/>routes and validation"]
        SVC["services/<br/>orchestration"]
        DOM["domain/<br/>pure-Python engine<br/>no DB, clock or floats"]
        REPO["repositories/<br/>SQLAlchemy queries"]
        API --> SVC
        SVC --> DOM
        SVC --> REPO
    end

    subgraph supabase["Supabase, us-west-1 (Data API disabled)"]
        AUTH["Supabase Auth"]
        DB[("PostgreSQL 16<br/>RLS on every app table")]
    end

    SPA -->|"HTTPS + Bearer JWT"| API
    SPA -.->|"sign-in only"| AUTH
    API -.->|"public keys (JWKS)"| AUTH
    REPO -->|"restricted role per transaction"| DB
```

The browser uses Supabase only to sign in; all financial data goes through the API. `domain/` imports only the
standard library and itself, and does all money math in `Decimal`. It is one service because a write and its audit
event must commit together. Key decisions are recorded as [ADRs](docs/decisions/README.md).

## Engineering and security

**Tenant isolation in the database**
- 18 application tables across migrations `0001`–`0009`, with 39 RLS policies and `FORCE ROW LEVEL SECURITY` on all 18.
- 7 least-privilege roles, none with `BYPASSRLS`.
- The API's login role has no table access. Each transaction switches to a restricted role and sets `app.current_user_id`, so a query that forgets its user filter still returns only that user's rows.

**Asymmetric authentication**
- Supabase access tokens are verified locally against a cached JWKS. Only ES256 and RS256 are accepted, so the API holds no shared JWT signing secret.

**Invariants enforced by the database**

| SQLSTATE | Raised by | Rejects |
|---|---|---|
| `FDE01` | Trigger | Balance snapshots dated in the future |
| `FDE02` | Deferred trigger, at commit | Transfers whose two sides don't match |
| `FDE03` | Trigger | Overwriting a completed idempotency key before it expires |
| `FDE04` | Trigger | Illegal account-deletion state changes |
| `FDE05` | Deletion routines | Calls with the wrong status, an expired lease or too many requeues |

**Quality gates**
- 1,585 backend tests, including 54 acceptance tests (`AT-01`–`AT-54`), run against real PostgreSQL 16.
- 439 frontend tests.
- Ruff, Mypy strict, ESLint and `tsc`, plus a full migration downgrade/upgrade round trip, all in [GitHub Actions](.github/workflows/ci.yml).

**The $0 hosting trade-off**
- `fde-deletion-worker` is disabled because Render's background workers need a paid plan. A deletion request locks the account immediately, but **the data is not purged until the worker runs**. It must be enabled before outside users are admitted. See [DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Local development

**You need** Docker with Compose v2, [uv](https://docs.astral.sh/uv/) 0.9+, Node.js 24 (22.12+ works), and `bash` with a PostgreSQL 16 `psql` client. Signing in also needs a Supabase project with asymmetric signing keys.

Each block starts from the repository root.

**1. Configure.** Replace every `<...>` placeholder in `.env`; the file explains each one. Never commit it.

```bash
cp .env.example .env
```

**2. Start PostgreSQL 16.** The first start also creates the roles and the `app` schema.

```bash
docker compose up -d --wait
```

**3. Migrate, then run the API** at `http://localhost:8000` (interactive docs at `/api/v1/docs`).

```bash
(cd backend && uv sync)
set -a; . ./.env; set +a
PGHOST=localhost PGPORT=5432 PGPASSWORD="$POSTGRES_PASSWORD" \
  bash infra/postgres/run-migrations.sh upgrade head
cd backend
uv run uvicorn app.main:create_app --factory --reload --port 8000
```

Always migrate through `run-migrations.sh`. It grants the temporary role memberships that `0004` and `0009` need, then revokes them. A bare `alembic upgrade head` stops at `0004`.

**4. Run the frontend** at `http://localhost:5173`, in a second terminal.

```bash
cd frontend
npm ci
npm run dev
```

**5. Run the checks CI runs.**

```bash
cd backend
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest                        # needs the database and psql
uv run pytest -m "not integration"   # no database needed
```

```bash
cd frontend
npm run lint
npm run typecheck
npm test
npm run build
```

To reset the local database, run `docker compose down -v` (this deletes its data), then repeat steps 2 and 3. On Windows, if `uv` picks an unsuitable interpreter, run `uv python install 3.12`.

## Documentation

| Topic | Document |
|---|---|
| Architecture and decisions | [ARCHITECTURE.md](docs/ARCHITECTURE.md), [ADR index](docs/decisions/README.md) |
| Financial rules and formulas | [FINANCIAL_RULES.md](docs/FINANCIAL_RULES.md) |
| Database schema | [DATA_MODEL.md](docs/DATA_MODEL.md) |
| API reference | [API_CONTRACTS.md](docs/API_CONTRACTS.md) |
| Security and privacy | [SECURITY_PRIVACY.md](docs/SECURITY_PRIVACY.md) |
| Testing | [TEST_STRATEGY.md](docs/TEST_STRATEGY.md) |
| Deployment and operations | [DEPLOYMENT.md](docs/DEPLOYMENT.md) |
