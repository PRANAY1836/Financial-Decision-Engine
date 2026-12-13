# Financial Decision Engine

**Know before you spend.** A modular monolith with a FastAPI backend, a React
frontend and PostgreSQL 16.

| Path | Contents |
|------|----------|
| `backend/` | Python 3.12, FastAPI, SQLAlchemy 2.x, Alembic, Pytest, Ruff, Mypy (managed with [uv](https://docs.astral.sh/uv/)) |
| `frontend/` | React 19, TypeScript 6, Vite 8, Tailwind CSS 4, Vitest, ESLint |
| `infra/postgres/init-roles.sh` | PostgreSQL role and `app` schema bootstrap (runs on first container start) |
| `docker-compose.yml` | Local PostgreSQL 16 |
| `docs/` | Requirements, architecture, ADRs and project status ([PROJECT_STATUS.md](docs/PROJECT_STATUS.md)) |

## Prerequisites

- Docker with Docker Compose v2
- [uv](https://docs.astral.sh/uv/) 0.9 or newer (it installs Python 3.12 if needed)
- Node.js 24 LTS (22.12 or newer works) with npm

## Fresh-clone setup

All commands run from the repository root unless a `cd` is shown.

### 1. Configure the environment

```bash
cp .env.example .env
```

Replace every `<...>` placeholder in `.env`. Generate each password
separately, for example with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Put the same role passwords into the four connection URLs
(`DATABASE_URL`, `DIRECT_DATABASE_URL`, `WORKER_DATABASE_URL`,
`OPERATOR_DATABASE_URL`) and `TEST_ADMIN_DATABASE_URL`. Never commit `.env`.

### 2. Start PostgreSQL 16

```bash
docker compose up -d --wait
docker compose ps          # postgres should be "healthy"
```

On the first start of an empty volume, `infra/postgres/init-roles.sh` creates
the seven application roles, the `anon` and `authenticated` parity roles, and
schema `app` owned by `fde_migrator`. If any of the four role passwords is
missing, Compose refuses to start, and the script would fail on its own as well.

To reset the database, run `docker compose down -v` and then `docker compose up -d --wait`.

### 3. Backend

```bash
cd backend
uv sync                                   # create .venv and install pinned deps (uv.lock)
uv run alembic upgrade head               # as fde_migrator via DIRECT_DATABASE_URL
uv run uvicorn app.main:create_app --factory --reload --port 8000
```

Check it with `curl -i http://localhost:8000/api/v1/health`:

```json
{"status":"ok","database":"connected","environment":"local","request_id":"…"}
```

Authenticated routes (`/api/v1/me`, `/api/v1/accounts`, `/api/v1/categories`) need `SUPABASE_URL` (the API
verifies Supabase access tokens locally against
`{SUPABASE_URL}/auth/v1/.well-known/jwks.json`; RS256/ES256 only). The
frontend needs `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY` for sign-in;
without them it shows the health indicator and a "Sign-in is not configured"
notice. See `docs/API_CONTRACTS.md`.

### 4. Frontend

```bash
cd frontend
npm ci
npm run dev                               # http://localhost:5173
```

The page shows the title, the tagline and a live backend health indicator.
`VITE_API_BASE_URL` comes from the root `.env`.

## Quality gates (same as CI)

### Backend (`cd backend`)

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run alembic upgrade head
uv run pytest                            # unit + integration (needs the database from step 2)
uv run pytest -m "not integration"       # unit tests only, no database
uv run alembic downgrade base && uv run alembic upgrade head   # migration round trip
```

### Frontend (`cd frontend`)

```bash
npm run lint          # eslint
npm run typecheck     # tsc --noEmit
npm test              # vitest run
npm run build         # vite build
```

## Continuous integration

`.github/workflows/ci.yml` runs two jobs on every push to `main` and on every
pull request:

- **backend**:
  1. Generates disposable per-run credentials.
  2. Proves that `init-roles.sh` fails when a password is missing.
  3. Starts PostgreSQL 16 through `docker compose` and re-runs bootstrap to check it is idempotent.
  4. Runs Ruff, Ruff format, Mypy, `alembic upgrade head` and Pytest against the real database.
  5. Runs an Alembic downgrade/upgrade round trip.
- **frontend**: ESLint, `tsc --noEmit`, Vitest and `vite build`.

## Notes

- `infra/postgres/init-roles.sh` must keep LF line endings (enforced by `.gitattributes`).
  The script re-executes itself under `bash`, so it works whether or not the
  file is executable. After `git init`, you can still mark it executable:
  `git update-index --chmod=+x infra/postgres/init-roles.sh`.
- Windows: if `uv` picks an unsuitable interpreter, run `uv python install 3.12` first.
