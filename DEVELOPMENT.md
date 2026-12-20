# Development

How to set up, run, test and extend Steward.

## Prerequisites

- Python 3.11+ (3.12 recommended)
- Node.js 20+
- PostgreSQL for a production-like database (SQLite is used locally and in tests)

## Setup

```bash
cp .env.example .env                 # Windows: Copy-Item .env.example .env
pip install -e "backend[dev]"        # installs the steward package + test deps
cd frontend && npm install && cd ..
```

Run the stack:

```bash
# single origin: build the SPA, then serve everything from FastAPI
cd frontend && npm run build && cd ..
uvicorn main:app --app-dir backend --port 8000 --reload

# or hot reload for the UI
cd frontend && npm run dev           # proxies /api to 127.0.0.1:8000
```

Open http://127.0.0.1:8000. In development a demo admin is created:
`admin@steward.local` / `steward-demo`.

The legacy file-based CLI still works with no dashboard:

```bash
steward demo-seed
steward run --once
steward dashboard
```

## Layout

```
backend/
  main.py worker.py workflows.py     deployment entrypoints
  src/steward/                       core agent, db adapters, api, runtime
    api/                             FastAPI routes, middleware, errors
    db/                              SQLAlchemy models, engine, queue, adapters
  migrations/                        Alembic migrations (see below)
frontend/src/                        React SPA (pages, components, context, lib)
tests/                               backend unit/integration tests + trap pack
docs/                                ARCHITECTURE, API, DEPLOYMENT
```

## Running tests

```bash
# backend (all)
python -m unittest discover -s tests

# one module
python -m unittest tests.test_runner -v

# trap pack (mock extractor)
python tests/trap-pack/run_trap_pack.py

# frontend
cd frontend
npm run build        # tsc --noEmit + vite build
npm test             # vitest component tests
```

## Database and migrations

`Database.init_schema()` creates missing tables with `create_all`, which is convenient for
SQLite development but does not alter existing tables. For PostgreSQL (and any existing
database) use Alembic:

```bash
cd backend
alembic upgrade head                       # apply migrations
alembic revision --autogenerate -m "msg"    # after changing db/models.py
alembic downgrade -1                       # roll back one
```

`DATABASE_URL` is read from the environment (`.env` is loaded by the app, not by Alembic;
export it or use `--sqlalchemy-url` via `env.py`). Never edit an applied migration; add a new
one.

## Adding an agent tool

1. Add the method to `Toolbox` (`tools.py`) and its DB counterpart (`db/toolbox_db.py`).
2. Allow it and its exact argument names in `policy.ALLOWED_ARGS`, and add a policy rule if
   it can cause a side effect.
3. Call it only from the runner through `ToolGateway.call`.
4. Add a test for the allowed path and for the denied path.

## Adding an API route

1. Add a Pydantic schema in `api/schemas.py` and the route in the matching `api/routes_*.py`.
2. Enforce a capability (`require_capability`) and audited mutations (`audit_control`).
3. Add a test in `tests/test_dashboard_*_api.py`.

## Adding a page

1. Create `frontend/src/pages/YourPage.tsx`, register it in `App.tsx`, add it to the layout nav.
2. Use `src/lib/api.ts`, `useAsync` and `useToast`; implement loading, empty and error states.
3. Add the styles in `src/styles.css` (CSS variables, light/dark, responsive).

## Code conventions

- Python: full type hints, small functions, no bare `except`, fail safe (hold, never act
  confidently on bad input).
- The LLM only ever returns data; code makes decisions.
- Keep secrets out of code, logs, audit data and API responses.
- Frontend: TypeScript strict, no UI framework, pure CSS.

## CI

`.github/workflows/ci.yml` runs the backend suite, the trap pack, the frontend build + tests
and the Docker image build on every push and pull request.
