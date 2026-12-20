# Steward backend

FastAPI service for the Steward Control Dashboard, built from the agent core in
`src/steward/`. It is deployed as the `backend` service in the root `vercel.json`
(entrypoint `main:app`), with the queue subscriber (`worker`) and durable workflow
(`workflows:wf`) registered in `[tool.vercel]`.

## Run locally

From the repository root:

```bash
pip install -r backend/requirements.txt
uvicorn main:app --app-dir backend --port 8000
```

The API is served under `/api` (health at `/api/health`, docs at `/api/docs`). With no
`DATABASE_URL` it uses SQLite at `$STEWARD_HOME/state/steward.db`.

## Layout

```
main.py          FastAPI entrypoint (main:app)
worker.py        Vercel Queues subscriber entrypoint
workflows.py     Vercel Workflows registry entrypoint
requirements.txt dependencies installed by Vercel's Python builder
src/steward/     agent core, API routes, database adapters, runtime and queue
```

See the repository root `README.md` for the full documentation, and
`docs/DEPLOYMENT.md` for Vercel configuration, environment variables and deployment
notes.
