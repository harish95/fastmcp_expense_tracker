# Multi-User Cloud-Ready FastMCP Expense Tracker

This repository contains a FastMCP server designed for expense tracking. It is fully configured for multi-user isolation and is ready to be deployed to **Google Cloud Run** or **Google Cloud Functions (2nd Gen)** as a containerized Server-Sent Events (SSE) server.

---

## Features

- **Multi-User Isolation:** Expense data is separated by user. All database queries and operations are scoped to the authenticated user's ID.
- **Self-Signup / Auto-Registration:** When a user connects for the first time with a new API key, the server automatically registers them in the database.
- **Dual Transport Mode:**
  - **SSE (Server-Sent Events):** Standard HTTP/SSE transport for remote/cloud client access.
  - **Stdio (Local Dev):** Automatically falls back to a local `dev_user` when run via Stdio (e.g. `fastmcp dev main.py` or standard local MCP clients), ensuring you don't lose local debugging capabilities.
- **Robust API Key Injection:** Authentication keys can be passed through query parameters or headers.
- **Persistent Storage Option:** Built-in support for custom `DB_PATH` environment variables (ideal for mounting persistent volumes in cloud containers).

---

## Database Schema

The database `expenses.db` is managed automatically:
- **`users` table:** Maps `api_key` to a hashed unique `username` and unique auto-incrementing `id`.
- **`expenses` table:** Stores transaction details (`date`, `amount`, `category`, `subcategory`, `note`) mapped to a specific `user_id` foreign key.

---

## Authentication Methods

For SSE connections, clients can authenticate in three ways:

1. **URL Query Parameter (Recommended for SSE):**
   ```
   http://<your-host>/sse?api_key=my-secure-api-key-123
   ```
2. **HTTP Custom Header:**
   Include the `X-API-Key` header with your request:
   ```http
   X-API-Key: my-secure-api-key-123
   ```
3. **Authorization Header:**
   Standard Bearer token header:
   ```http
   Authorization: Bearer my-secure-api-key-123
   ```

---

## Local Development & Testing

### 1. Stdio Mode (Debugging)
To debug or explore tools interactively using the FastMCP developer interface:
```bash
uv run fastmcp dev main.py
```
*Note: In stdio mode, there is no active HTTP request context. The server automatically routes all actions to a default local `'dev_user'`.*

### 2. SSE Server Mode (Local Run)
To run the server locally using the SSE transport (matching the cloud deployment):
```bash
uv run uvicorn main:app --reload --port 8000
```
To test connectivity and user registration via HTTP:
```bash
# Connect to the SSE endpoint to trigger auto-registration
curl -N "http://localhost:8000/sse?api_key=client_key_001"
```

---

## Cloud Deployment (Google Cloud Run)

To deploy the container to Google Cloud Run, execute the following command:

```bash
gcloud run deploy expense-tracker-mcp \
    --source . \
    --port 8080 \
    --allow-unauthenticated \
    --region us-central1
```

### Persistence on Google Cloud Run (Important!)
By default, SQLite databases in Cloud Run containers are **ephemeral** and will reset when container instances scale down or restart. To persist your database:

1. Create a Cloud Storage bucket or a network file share (like Filestore).
2. Mount the volume to Cloud Run under `/data`.
3. Set the environment variable `DB_PATH` to `/data/expenses.db` via Cloud Run settings.

---

## Cloud Deployment (Prefect Horizon)

This server includes a `fastmcp.json` manifest and is ready for [Prefect Horizon](https://horizon.prefect.io) deployment:

1. Connect your GitHub repository at [horizon.prefect.io](https://horizon.prefect.io).
2. Horizon will auto-detect `fastmcp.json`, build the container, and provide a live URL.
3. Authentication is handled automatically via Horizon's built-in OAuth 2.1.

### Database on Horizon (Important!)
Horizon containers have a **read-only app directory**. The server automatically detects this and falls back to `/tmp/expenses.db`, which is writable but **ephemeral** — data will be lost on container restart or scale-to-zero. To use persistent storage, set the `DB_PATH` environment variable in the Horizon dashboard to a writable, persistent path.
