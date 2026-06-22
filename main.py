# Creating an expense tracker mcp

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_request
import os
import sqlite3
import hashlib
import json
import jwt

def _is_writable(directory):
    """Probe writability by actually creating a temp file — os.access() is unreliable on overlay filesystems."""
    probe = os.path.join(directory, ".write_probe")
    try:
        with open(probe, "w") as f:
            f.write("x")
        os.remove(probe)
        return True
    except OSError:
        return False

def _resolve_db_path():
    """Resolve the database path with real write probes rather than os.access() permission checks."""
    explicit = os.environ.get("DB_PATH")
    if explicit:
        return explicit

    candidates = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "expenses.db"),
        "/tmp/expenses.db",
    ]
    for path in candidates:
        if _is_writable(os.path.dirname(path)):
            if path != candidates[0]:
                print(f"[DB] App directory is read-only (FastMCP/Horizon/Cloud Run). Using fallback: {path}")
            return path

    # Last resort: in-memory (data lost on restart — set DB_PATH env var to a persistent volume)
    print("[DB] WARNING: No writable path found. Using in-memory SQLite — data will NOT persist across restarts.")
    return ":memory:"

DB_PATH = _resolve_db_path()
CATEGORIES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "categories.json")

mcp = FastMCP("ExpenseTracker")

# Global mapping of session_id (hex string) -> user_id (int)
SESSION_TO_USER = {}

def init_db():
    with sqlite3.connect(DB_PATH) as c:
        # Check if expenses table exists and if it has user_id
        cursor = c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='expenses'")
        table_exists = cursor.fetchone() is not None
        
        should_recreate = False
        if table_exists:
            cursor = c.execute("PRAGMA table_info(expenses)")
            cols = [r[1] for r in cursor.fetchall()]
            if "user_id" not in cols:
                should_recreate = True
                
        if should_recreate:
            print("Wiping old single-user schema database tables...")
            c.execute("DROP TABLE IF EXISTS expenses")
        
        # Create users table
        c.execute("""
            CREATE TABLE IF NOT EXISTS users(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                api_key TEXT UNIQUE NOT NULL
            )
        """)
        
        # Create multi-user expenses table
        c.execute("""
            CREATE TABLE IF NOT EXISTS expenses(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                date TEXT NOT NULL,
                amount REAL NOT NULL,
                category TEXT NOT NULL,
                subcategory TEXT DEFAULT '',
                note TEXT DEFAULT '',
                FOREIGN KEY(user_id) REFERENCES users(id)
            )
        """)

init_db()

def get_current_user_id(db):
    try:
        # 1. Try to get user identity from FastMCP's authenticated AccessToken if available (e.g. under Prefect Horizon OAuth)
        from fastmcp.server.dependencies import get_access_token
        access_token = get_access_token()
        if access_token is not None:
            user_key = access_token.claims.get("sub") or access_token.claims.get("email") or access_token.token
            if user_key:
                cur = db.execute("SELECT id FROM users WHERE api_key = ?", (user_key,))
                row = cur.fetchone()
                if row:
                    return row[0]
                # Register new user dynamically
                username = "user_" + hashlib.sha256(user_key.encode()).hexdigest()[:8]
                cur = db.execute("INSERT INTO users (username, api_key) VALUES (?, ?)", (username, user_key))
                return cur.lastrowid

        request = get_http_request()
        # First check if user_id is injected in request scope by ASGI middleware
        user_id = request.scope.get("state", {}).get("user_id")
        if user_id is not None:
            return user_id
            
        # Fallback for API key in query parameters, X-API-Key, or Authorization header
        api_key = request.query_params.get("api_key")
        if not api_key:
            api_key = request.headers.get("X-API-Key")
        if not api_key:
            auth_header = request.headers.get("Authorization", "")
            if auth_header.lower().startswith("bearer "):
                api_key = auth_header[7:].strip()
                
        # If the API key is a JWT, decode it without signature verification to extract stable subject/email
        if api_key and len(api_key.split('.')) == 3:
            try:
                claims = jwt.decode(api_key, options={"verify_signature": False})
                sub = claims.get("sub") or claims.get("email")
                if sub:
                    api_key = sub
            except Exception:
                pass

        if not api_key:
            raise ValueError("Authentication API key is missing. Please provide 'api_key' in query parameters or headers.")
            
        # Get or create user
        cur = db.execute("SELECT id FROM users WHERE api_key = ?", (api_key,))
        row = cur.fetchone()
        if row:
            return row[0]
            
        # Register new user dynamically
        username = "user_" + hashlib.sha256(api_key.encode()).hexdigest()[:8]
        cur = db.execute("INSERT INTO users (username, api_key) VALUES (?, ?)", (username, api_key))
        return cur.lastrowid
        
    except RuntimeError:
        # Fallback to dev user if we are running locally (stdio mode, no HTTP request context)
        dev_api_key = "dev_api_key"
        cur = db.execute("SELECT id FROM users WHERE api_key = ?", (dev_api_key,))
        row = cur.fetchone()
        if row:
            return row[0]
        cur = db.execute("INSERT INTO users (username, api_key) VALUES (?, ?)", ("dev_user", dev_api_key))
        return cur.lastrowid

class APIKeyAuthMiddleware:
    """ASGI Middleware to validate API keys and route SSE session IDs to user IDs."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        from starlette.requests import Request
        request = Request(scope, receive)
        path = scope.get("path", "")

        # 1. Handle GET /sse connection request
        if path == "/sse":
            api_key = request.query_params.get("api_key")
            if not api_key:
                api_key = request.headers.get("X-API-Key")
            if not api_key:
                auth_header = request.headers.get("Authorization", "")
                if auth_header.lower().startswith("bearer "):
                    api_key = auth_header[7:].strip()

            if not api_key:
                await send({
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [(b"content-type", b"application/json")]
                })
                await send({
                    "type": "http.response.body",
                    "body": json.dumps({"detail": "Authentication API key is missing. Please provide 'api_key' in query parameters or headers."}).encode("utf-8"),
                    "more_body": False
                })
                return

            # If the API key is a JWT, decode it without signature verification to extract stable subject/email
            if api_key and len(api_key.split('.')) == 3:
                try:
                    claims = jwt.decode(api_key, options={"verify_signature": False})
                    sub = claims.get("sub") or claims.get("email")
                    if sub:
                        api_key = sub
                except Exception as e:
                    print(f"[Auth] JWT decoding failed: {e}")

            # Authenticate and get/create user_id (self-signup)
            with sqlite3.connect(DB_PATH) as conn:
                cur = conn.execute("SELECT id FROM users WHERE api_key = ?", (api_key,))
                row = cur.fetchone()
                if row:
                    user_id = row[0]
                else:
                    username = "user_" + hashlib.sha256(api_key.encode()).hexdigest()[:8]
                    cur = conn.execute("INSERT INTO users (username, api_key) VALUES (?, ?)", (username, api_key))
                    conn.commit()
                    user_id = cur.lastrowid

            # Intercept response to extract session_id from SSE handshake
            async def wrapped_send(message):
                if message.get("type") == "http.response.body":
                    body = message.get("body", b"").decode("utf-8", errors="ignore")
                    if "session_id=" in body:
                        try:
                            start = body.find("session_id=") + len("session_id=")
                            session_id = body[start:start+32]
                            SESSION_TO_USER[session_id] = user_id
                            print(f"[Auth] Mapped session_id={session_id} to user_id={user_id}")
                        except Exception as e:
                            print(f"[Auth] Error parsing session_id: {e}")
                await send(message)

            await self.app(scope, receive, wrapped_send)

        # 2. Handle POST /messages/ request
        elif path.startswith("/messages"):
            session_id = request.query_params.get("session_id")
            if session_id:
                user_id = SESSION_TO_USER.get(session_id)
                if user_id is not None:
                    if "state" not in scope:
                        scope["state"] = {}
                    scope["state"]["user_id"] = user_id
            await self.app(scope, receive, send)

        else:
            await self.app(scope, receive, send)

@mcp.tool()
def add_expense(date, amount, category, subcategory="", note=""):
    '''Add a new expense entry to the database.'''
    with sqlite3.connect(DB_PATH) as c:
        user_id = get_current_user_id(c)
        cur = c.execute(
            "INSERT INTO expenses(user_id, date, amount, category, subcategory, note) VALUES (?,?,?,?,?,?)",
            (user_id, date, amount, category, subcategory, note)
        )
        return {"status": "ok", "id": cur.lastrowid}
    
@mcp.tool()
def list_expenses(start_date, end_date):
    '''List expense entries within an inclusive date range.'''
    with sqlite3.connect(DB_PATH) as c:
        user_id = get_current_user_id(c)
        cur = c.execute(
            """
            SELECT id, date, amount, category, subcategory, note
            FROM expenses
            WHERE user_id = ? AND date BETWEEN ? AND ?
            ORDER BY id ASC
            """,
            (user_id, start_date, end_date)
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

@mcp.tool()
def summarize(start_date, end_date, category=None):
    '''Summarize expenses by category within an inclusive date range.'''
    with sqlite3.connect(DB_PATH) as c:
        user_id = get_current_user_id(c)
        query = (
            """
            SELECT category, SUM(amount) AS total_amount
            FROM expenses
            WHERE user_id = ? AND date BETWEEN ? AND ?
            """
        )
        params = [user_id, start_date, end_date]

        if category:
            query += " AND category = ?"
            params.append(category)

        query += " GROUP BY category ORDER BY category ASC"

        cur = c.execute(query, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

@mcp.resource("expense://categories", mime_type="application/json")
def categories():
    # Read fresh each time so you can edit the file without restarting
    with open(CATEGORIES_PATH, "r", encoding="utf-8") as f:
        return f.read()

# Expose Starlette SSE ASGI application
app = mcp.http_app(transport="sse")
app.add_middleware(APIKeyAuthMiddleware)
