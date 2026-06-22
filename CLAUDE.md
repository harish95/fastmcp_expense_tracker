# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Install dependencies
uv sync

# Run locally in stdio/debug mode (no HTTP, uses dev_user)
uv run fastmcp dev main.py

# Run locally as SSE server (matches cloud deployment)
uv run uvicorn main:app --reload --port 8000

# Test SSE connectivity and auto-registration
curl -N "http://localhost:8000/sse?api_key=client_key_001"

# Deploy to Google Cloud Run
gcloud run deploy expense-tracker-mcp --source . --port 8080 --allow-unauthenticated --region us-central1
```

## Architecture

The entire server lives in [`main.py`](main.py). There are no other source files.

**Single-file FastMCP server** with three MCP tools (`add_expense`, `list_expenses`, `summarize`) and one MCP resource (`expense://categories`). The ASGI app is exported as `app = mcp.http_app(transport="sse")` for uvicorn.

**Dual-transport identity resolution** (`get_current_user_id`): In SSE/HTTP mode, user identity is resolved in priority order — (1) FastMCP `AccessToken` claims (`sub`/`email`), used when running under Prefect Horizon OAuth; (2) `user_id` injected into ASGI `scope["state"]` by `APIKeyAuthMiddleware`; (3) raw API key from `api_key` query param, `X-API-Key` header, or `Authorization: Bearer` header. JWTs are decoded without signature verification to extract a stable `sub`/`email` as the canonical key. In stdio mode (no HTTP context), a `RuntimeError` is caught and falls back to a hardcoded `dev_user`.

**`APIKeyAuthMiddleware`** (ASGI middleware wrapping the FastMCP app): On `GET /sse`, it authenticates the API key, auto-registers new users, and intercepts the SSE handshake response to extract the `session_id` and map it to `user_id` in `SESSION_TO_USER` (in-memory dict). On `POST /messages/`, it reads `session_id` from query params and injects the mapped `user_id` into `scope["state"]`. This is how tool calls (which arrive as `POST /messages/`) are linked back to the authenticated SSE session.

**Database**: SQLite at a path resolved by `_resolve_db_path()` — prefers `DB_PATH` env var, then the app directory if writable, then `/tmp/expenses.db` as a fallback for read-only container filesystems (Horizon, Cloud Run without a volume). All queries are scoped by `user_id` (foreign key to the `users` table).

**`categories.json`**: Flat config file mapping top-level category names to subcategory lists. Read fresh on every call to `categories()` so edits don't require a server restart. Exposed as an MCP resource at `expense://categories`.

**Deployment manifests**: `fastmcp.json` targets Prefect Horizon (auto-detected). `pyproject.toml` lists runtime deps (`fastmcp`, `mcp[cli]`, `pyjwt`). No Dockerfile is checked in — Cloud Run builds from source via `gcloud run deploy --source .`.
