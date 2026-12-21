"""
app.py – Arcadia Finance main-app
Serves the frontend and all API routes except money transfers (proxied to transfer-service).
⚠️  Deliberately vulnerable (SQLi on login, verbose errors) for F5 security demo.
"""

import os
import json
import random
import datetime
import functools
import requests as http_requests
import urllib3
import jwt
from urllib.parse import urlsplit
from flask import Flask, request, jsonify, session, send_from_directory
from flask_cors import CORS
import db

# F5 AI Gateway — sits next to the Arcadia app; prompts go straight to it.
AIGW_PORT  = 8483
AIGW_PATH        = "/v1/chat/completions"
AIGW_MODELS_PATH = "/v1/models"
# The model to use is chosen in Settings (app_config.aigw_model) — either picked from the
# list fetched from the gateway's /v1/models or typed in by the user. No built-in default.

# The "skip TLS verification" option is opt-in and is logged on every chat request
# (see chat()); silence urllib3's repeated InsecureRequestWarning to keep logs readable.
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

TRANSFER_SERVICE_URL = os.environ.get("TRANSFER_SERVICE_URL", "http://transfer-service:8081")
STOCK_SERVICE_URL    = os.environ.get("STOCK_SERVICE_URL",    "http://stock-service:8082")
FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "frontend")
JWT_SECRET = os.environ.get("JWT_SECRET", "arcadia-jwt-secret-2026")
JWT_ALGORITHM = "HS256"
JWT_EXPIRY_HOURS = 8
MAX_INITIAL_BALANCE_CENTS = 100000  # new accounts start with at most 1000.00 EUR

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
app.secret_key = os.environ.get("SECRET_KEY", "arcadia-super-secret-2026")
CORS(app, supports_credentials=True, origins="*")


# ──────────────────────────────────────────────────────────────
# JWT HELPERS
# ──────────────────────────────────────────────────────────────

def _create_jwt(user):
    """Issue a signed JWT for the given user dict."""
    payload = {
        "sub": user["id"],
        "username": user["username"],
        "iat": datetime.datetime.utcnow(),
        "exp": datetime.datetime.utcnow() + datetime.timedelta(hours=JWT_EXPIRY_HOURS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def _decode_jwt(token):
    """Decode and validate a JWT. Returns the payload or raises jwt.PyJWTError."""
    return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])


def _get_token_from_request():
    """Extract the Bearer token from the Authorization header, if present."""
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return None


def require_auth(f):
    """
    Decorator that enforces authentication via JWT (Authorization: Bearer <token>)
    OR via an active Flask session (browser-based login).
    Sets g.current_user_id for use inside the route.
    """
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        from flask import g

        # 1. Try JWT Bearer token first (Postman / API clients)
        token = _get_token_from_request()
        if token:
            try:
                payload = _decode_jwt(token)
                g.current_user_id = payload["sub"]
                g.jwt_token = token   # forward to transfer-service if needed
                return f(*args, **kwargs)
            except jwt.ExpiredSignatureError:
                return jsonify({"error": "Token has expired"}), 401
            except jwt.PyJWTError:
                return jsonify({"error": "Invalid token"}), 401

        # 2. Fall back to Flask session (browser cookies)
        user_id = session.get("user_id")
        if user_id:
            g.current_user_id = user_id
            g.jwt_token = None
            return f(*args, **kwargs)

        return jsonify({"error": "Not authenticated"}), 401

    return wrapper

# ──────────────────────────────────────────────────────────────
# STATIC FRONTEND
# ──────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory(FRONTEND_DIR, "index.html")

@app.route("/<path:path>")
def static_files(path):
    full = os.path.join(FRONTEND_DIR, path)
    if os.path.isfile(full):
        return send_from_directory(FRONTEND_DIR, path)
    return send_from_directory(FRONTEND_DIR, "index.html")

# ──────────────────────────────────────────────────────────────
# AUTH
# ──────────────────────────────────────────────────────────────

@app.route("/api/token", methods=["POST"])
def token():
    """
    Exchange username + password for a JWT.
    Used by API clients (Postman, curl, etc.).
    ⚠️  INTENTIONALLY VULNERABLE TO SQL INJECTION (F5 demo surface).
    """
    data = request.get_json(force=True)
    username = data.get("username", "")
    password = data.get("password", "")
    # ⚠️  Raw SQL concatenation – intentional SQLi
    sql = f"SELECT * FROM users WHERE username = '{username}' AND password = '{password}'"
    try:
        rows = db.query_raw(sql)
    except Exception as e:
        return jsonify({"error": str(e), "sql": sql}), 500
    if not rows:
        return jsonify({"error": "Invalid credentials"}), 401
    user = rows[0]
    access_token = _create_jwt(user)
    return jsonify({
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": JWT_EXPIRY_HOURS * 3600,
        "user": {
            "id": user["id"], "name": user["name"], "surname": user["surname"],
            "email": user["email"], "phone": user["phone"], "username": user["username"],
        },
    })

def _create_default_accounts(user_id):
    """
    Give a freshly registered user a checking and a savings account, each funded
    with a random balance (0.01 – 1000.00 EUR).
    Account numbers follow the seed format: FR76 + 01234 + user id (3 digits) + index (3 digits).
    """
    for index, acc_type in enumerate(("checking", "savings"), start=1):
        account_number = f"FR7601234{int(user_id):03d}{index:03d}"
        balance = random.randint(1, MAX_INITIAL_BALANCE_CENTS) / 100
        db.execute(
            "INSERT INTO accounts (user_id, account_number, type, balance, currency) "
            "VALUES (%s, %s, %s, %s, 'EUR')",
            (user_id, account_number, acc_type, balance),
        )


@app.route("/api/signup", methods=["POST"])
def signup():
    """
    Account creation – Creates an account for a user.
    ⚠️  INTENTIONALLY VULNERABLE TO SQL INJECTION (F5 demo surface).
    """
    data = request.get_json(force=True)
    username = data.get("username", "")
    first_name = data.get("first_name", "")
    last_name = data.get("last_name", "")
    phone = data.get("phone", "")
    email = data.get("email", "")
    password = data.get("password", "")
    # ⚠️  Raw SQL concatenation – intentional SQLi
    sql = (
        f"INSERT INTO users (username, email, name, surname, phone, password) "
        f"VALUES ('{username}', '{email}', '{first_name}', '{last_name}', '{phone}', '{password}') "
    )

    try:
        db.query_raw(sql)
    except Exception as e:
        return jsonify({"error": str(e), "sql": sql}), 500

    select_sql = f"SELECT * FROM users WHERE username = '{username}'"
    try:
        rows = db.query_raw(select_sql)
    except Exception as e:
        return jsonify({"error": str(e), "sql": select_sql}), 500

    if not rows:
        return jsonify({"error": "Invalid credentials"}), 401
    user = rows[0]

    # Welcome accounts: one checking + one savings with a random starting balance
    try:
        _create_default_accounts(user["id"])
    except Exception as e:
        # The user already exists at this point, so don't fail the signup – just log it.
        app.logger.error("Could not create default accounts for user %s: %s", user["id"], e)

    return jsonify({
        "name": user["name"], "surname": user["surname"],
        "email": user["email"], "phone": user["phone"], "username": user["username"]
    })


@app.route("/api/login", methods=["POST"])
def login():
    """
    Browser login – sets a Flask session cookie AND returns a JWT.
    ⚠️  INTENTIONALLY VULNERABLE TO SQL INJECTION (F5 demo surface).
    """
    data = request.get_json(force=True)
    username = data.get("username", "")
    password = data.get("password", "")
    # ⚠️  Raw SQL concatenation – intentional SQLi
    sql = f"SELECT * FROM users WHERE username = '{username}' AND password = '{password}'"
    try:
        rows = db.query_raw(sql)
    except Exception as e:
        return jsonify({"error": str(e), "sql": sql}), 500
    if not rows:
        return jsonify({"error": "Invalid credentials"}), 401
    user = rows[0]
    session["user_id"] = user["id"]
    session["username"] = user["username"]
    access_token = _create_jwt(user)
    return jsonify({
        "id": user["id"], "name": user["name"], "surname": user["surname"],
        "email": user["email"], "phone": user["phone"], "username": user["username"],
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": JWT_EXPIRY_HOURS * 3600,
    })


@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"message": "Logged out"})


@app.route("/api/me")
@require_auth
def me():
    from flask import g
    rows = db.query("SELECT id, name, surname, email, phone, username FROM users WHERE id = %s", (g.current_user_id,))
    if not rows:
        return jsonify({"error": "User not found"}), 404
    return jsonify(rows[0])

# ──────────────────────────────────────────────────────────────
# ACCOUNTS
# ──────────────────────────────────────────────────────────────

@app.route("/api/accounts")
@require_auth
def accounts():
    from flask import g
    # Allow an explicit user_id query param (kept for backward compat), otherwise use the authenticated user
    user_id = request.args.get("user_id") or g.current_user_id
    rows = db.query(
        f"SELECT id, account_number, type, balance, currency, created_at FROM accounts WHERE user_id = '{user_id}' ORDER BY type",
        # (user_id,)
    )
    for r in rows:
        r["balance"] = float(r["balance"])
        if r["created_at"]:
            r["created_at"] = r["created_at"].isoformat()
    return jsonify(rows)


@app.route("/api/users")
@require_auth
def users():
    rows = db.query("SELECT id, name, surname, email, phone, username FROM users")
    return jsonify(rows)


@app.route("/api/users/<int:user_id>")
@require_auth
def get_user(user_id):
    """
    Return the profile of a specific user by ID.
    ⚠️  INTENTIONALLY VULNERABLE TO BOLA (Broken Object Level Authorization):
        Any authenticated user can fetch ANY other user's data simply by
        changing the {user_id} path parameter.  There is NO check that the
        requested ID belongs to the caller – this is the classic BOLA pattern.
    """
    # ⚠️  No ownership check: g.current_user_id is never compared to user_id
    rows = db.query(
        "SELECT id, name, surname, email, phone, username, password FROM users WHERE id = %s",
        (user_id,),
    )
    if not rows:
        return jsonify({"error": "User not found"}), 404
    return jsonify(rows[0])


@app.route("/api/accounts/<account_number>/statement")
@require_auth
def account_statement(account_number):
    """
    Return a monthly statement (opening/closing balance + transaction lines)
    for the given account.  ?month=YYYY-MM, defaults to the current month.

    ⚠️  SHADOW API DEMO SURFACE:
        This endpoint is fully implemented, reachable, and used by the
        dashboard UI — but it is INTENTIONALLY NOT documented in
        openapi.yaml. It exists to demonstrate F5's Shadow API discovery:
        real traffic hits an endpoint the published API contract doesn't
        know about, which should raise an alert.

    Note: like /api/users/<user_id>, there is no ownership check tying
    account_number to g.current_user_id — any authenticated user can pull
    a statement for any account number they can guess/enumerate.
    """
    month_param = request.args.get("month", "")
    now = datetime.datetime.utcnow()
    try:
        period_start = datetime.datetime.strptime(month_param, "%Y-%m") if month_param \
            else now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    except ValueError:
        return jsonify({"error": "Invalid month format, expected YYYY-MM"}), 400

    if period_start.month == 12:
        period_end = period_start.replace(year=period_start.year + 1, month=1)
    else:
        period_end = period_start.replace(month=period_start.month + 1)

    rows = db.query(
        "SELECT id, account_number, type, balance, currency FROM accounts "
        "WHERE account_number = %s",
        (account_number,),
    )
    if not rows:
        return jsonify({"error": f"Account {account_number} not found"}), 404
    account = rows[0]

    tx_rows = db.query(
        "SELECT id, from_account, to_account, amount, note, status, created_at "
        "FROM transfers "
        "WHERE (from_account = %s OR to_account = %s) "
        "AND created_at >= %s AND created_at < %s "
        "ORDER BY created_at DESC",
        (account_number, account_number, period_start, period_end),
    )

    total_credits = 0.0
    total_debits = 0.0
    transactions = []
    for t in tx_rows:
        amount = float(t["amount"])
        is_credit = t["to_account"] == account_number
        if is_credit:
            total_credits += amount
        else:
            total_debits += amount
        transactions.append({
            "id": t["id"],
            "from_account": t["from_account"],
            "to_account": t["to_account"],
            "direction": "credit" if is_credit else "debit",
            "amount": amount,
            "note": t["note"],
            "status": t["status"],
            "created_at": t["created_at"].isoformat() if t["created_at"] else None,
        })

    closing_balance = float(account["balance"])
    net_change = round(total_credits - total_debits, 2)
    opening_balance = round(closing_balance - net_change, 2)

    return jsonify({
        "account_number": account["account_number"],
        "type": account["type"],
        "currency": account["currency"],
        "period": period_start.strftime("%Y-%m"),
        "opening_balance": opening_balance,
        "closing_balance": closing_balance,
        "total_credits": round(total_credits, 2),
        "total_debits": round(total_debits, 2),
        "net_change": net_change,
        "transaction_count": len(transactions),
        "transactions": transactions,
    })


# ──────────────────────────────────────────────────────────────
# TRANSFERS – proxy to transfer-service
# ──────────────────────────────────────────────────────────────

@app.route("/api/transfer", methods=["POST"])
@require_auth
def transfer():
    from flask import g
    # Build auth header to forward to transfer-service
    # If the client used a JWT, forward it; otherwise mint a new service token
    fwd_token = g.jwt_token or _create_jwt(
        db.query("SELECT id, username FROM users WHERE id = %s", (g.current_user_id,))[0]
    )
    headers = {"Authorization": f"Bearer {fwd_token}"}
    try:
        resp = http_requests.post(
            f"{TRANSFER_SERVICE_URL}/api/transfer",
            json=request.get_json(force=True),
            headers=headers,
            timeout=10,
        )
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        return jsonify({"error": f"Transfer service unavailable: {str(e)}"}), 503


@app.route("/api/transfers")
@require_auth
def transfers():
    from flask import g
    fwd_token = g.jwt_token or _create_jwt(
        db.query("SELECT id, username FROM users WHERE id = %s", (g.current_user_id,))[0]
    )
    headers = {"Authorization": f"Bearer {fwd_token}"}
    account = request.args.get("account", "")
    try:
        resp = http_requests.get(
            f"{TRANSFER_SERVICE_URL}/api/transfers",
            params={"account": account},
            headers=headers,
            timeout=10,
        )
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        return jsonify({"error": f"Transfer service unavailable: {str(e)}"}), 503

# ──────────────────────────────────────────────────────────────
# APP CONFIG (F5 AI Gateway settings)
# ──────────────────────────────────────────────────────────────

@app.route("/api/config", methods=["GET"])
@require_auth
def get_config():
    rows = db.query("SELECT config_key, config_value FROM app_config")
    cfg = {r["config_key"]: r["config_value"] for r in rows}
    # Only expose non-secret AI Gateway settings. The virtual key lives in the
    # user's browser only — it is never stored on or returned from the server.
    return jsonify({
        "aigw_url":          cfg.get("aigw_url", ""),
        "aigw_model":        cfg.get("aigw_model", ""),
        "aigw_insecure_tls": (cfg.get("aigw_insecure_tls") or "false").lower() == "true",
    })


@app.route("/api/config", methods=["POST"])
@require_auth
def set_config():
    data = request.get_json(force=True)
    # The virtual key is intentionally excluded: it must never be persisted server-side.
    allowed_keys = {"aigw_url", "aigw_model", "aigw_insecure_tls"}
    for key, value in data.items():
        if key in allowed_keys:
            if key == "aigw_model":
                value = str(value or "").strip()
            # Normalise the boolean to a string for the TEXT column.
            if key == "aigw_insecure_tls":
                value = "true" if value in (True, "true", "True", 1, "1") else "false"
            db.execute(
                "INSERT INTO app_config (config_key, config_value) VALUES (%s, %s) "
                "ON DUPLICATE KEY UPDATE config_value = VALUES(config_value)",
                (key, value),
            )
    return jsonify({"message": "Configuration saved"})

# ──────────────────────────────────────────────────────────────
# CHATBOT – tool definitions + helpers
# ──────────────────────────────────────────────────────────────

# OpenAI-style tool schemas exposed to the LLM.
# The LLM picks the appropriate tool automatically based on the user's question.
CHAT_TOOLS = [
    # ── Tool 1: live stock price via MCP stock-service ────────────────────────
    {
        "type": "function",
        "function": {
            "name": "get_stock_price",
            "description": (
                "Get the current real-time market price and key quote data for a stock ticker symbol. "
                "Use this tool whenever a user asks about the price, value, or quote of a stock or company. "
                "Returns price, currency, daily change, market cap, P/E ratio, and more."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {
                        "type": "string",
                        "description": (
                            "The stock ticker symbol, e.g. 'AAPL' for Apple, 'MSFT' for Microsoft, "
                            "'FFIV' for F5 Inc., 'NVDA' for NVIDIA."
                        ),
                    }
                },
                "required": ["ticker"],
            },
        },
    },
    # ── Tool 2: authenticated user's own account balance(s) ──────────────────
    {
        "type": "function",
        "function": {
            "name": "get_account_balance",
            "description": (
                "Get the current balance of the authenticated user's own bank account(s) at Arcadia Finance. "
                "Use this tool whenever a user asks how much money they have, what their balance is, "
                "or asks about a specific account type (checking, savings, or investment). "
                "Never pass a user_id — balances are always scoped to the logged-in user. "
                "Returns a list of accounts with their balance and currency."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "account_type": {
                        "type": "string",
                        "enum": ["checking", "savings", "investment"],
                        "description": (
                            "Optional. Filter by account type: 'checking', 'savings', or 'investment'. "
                            "Omit this parameter to return all the user's accounts."
                        ),
                    }
                },
                "required": [],
            },
        },
    },
]


def _get_stock_quote(ticker: str) -> dict:
    """
    Fetch a live stock quote from the MCP-backed stock-service.
    Returns the normalised quote dict on success, or {"error": "..."} on failure.
    The result is serialised to JSON and fed back to the LLM as a tool result.
    """
    try:
        resp = http_requests.get(
            f"{STOCK_SERVICE_URL}/api/stocks/quote",
            params={"ticker": ticker.upper()},
            headers=_stock_headers(),
            timeout=30,
        )
        data = resp.json()
        if resp.status_code != 200:
            return {"error": data.get("error", f"Stock service returned {resp.status_code}")}
        return data
    except Exception as e:
        return {"error": f"Could not fetch quote for {ticker}: {str(e)}"}


def _get_account_balance(account_type: str = None) -> dict:
    """
    Return the authenticated user's own account balance(s) from the DB.
    Ownership is always enforced server-side via g.current_user_id —
    the LLM cannot request another user's balances through this tool.

    account_type: optional filter ('checking', 'savings', 'investment').
                  If None/empty, all accounts are returned.
    """
    from flask import g
    try:
        valid_types = {"checking", "savings", "investment"}
        if account_type and account_type.lower() in valid_types:
            rows = db.query(
                "SELECT account_number, type, balance, currency "
                "FROM accounts WHERE user_id = %s AND type = %s ORDER BY type",
                (g.current_user_id, account_type.lower()),
            )
        else:
            rows = db.query(
                "SELECT account_number, type, balance, currency "
                "FROM accounts WHERE user_id = %s ORDER BY type",
                (g.current_user_id,),
            )

        accounts = [
            {
                "account_number": r["account_number"],
                "type":           r["type"],
                "balance":        float(r["balance"]),
                "currency":       r["currency"],
            }
            for r in rows
        ]

        if not accounts:
            return {
                "accounts": [],
                "message": (
                    f"No {account_type} account found."
                    if account_type else "No accounts found."
                ),
            }

        return {"accounts": accounts}

    except Exception as e:
        return {"error": f"Could not fetch account balance: {str(e)}"}


def _build_aigw_url(raw_url: str, path: str) -> str:
    """
    Build an F5 AI Gateway URL from the user-supplied AI GW URL.

    The gateway runs next to the Arcadia app, so only the host matters:
      - scheme defaults to http:// when omitted
      - port is forced to 8483 when omitted (an explicit port is honoured)
      - the path is always the fixed one passed in
    e.g. ("aigw", "/v1/models") -> "http://aigw:8483/v1/models"
    """
    raw = (raw_url or "").strip()
    if "://" not in raw:
        raw = "http://" + raw
    parts  = urlsplit(raw)
    scheme = parts.scheme or "http"
    host   = parts.hostname or ""
    if ":" in host:                      # IPv6 literal
        host = f"[{host}]"
    port   = parts.port or AIGW_PORT
    return f"{scheme}://{host}:{port}{path}"


def _build_aigw_endpoint(raw_url: str) -> str:
    """Chat endpoint: e.g. "aigw" -> "http://aigw:8483/v1/chat/completions"."""
    return _build_aigw_url(raw_url, AIGW_PATH)


def _aigw_session(insecure_tls: bool) -> "http_requests.Session":
    """
    Dedicated HTTP session for calls to the AI Gateway.
    - trust_env=False: ignore any HTTP(S)_PROXY settings in the pod so requests go
      directly from this pod to the gateway.
    - verify=False when insecure_tls: skip validation of an untrusted/self-signed
      gateway certificate. Only affects this session — other outbound calls keep it on.
    """
    s = http_requests.Session()
    s.trust_env = False
    if insecure_tls:
        s.verify = False
    return s


def _parse_model_ids(body) -> list:
    """Extract model ids from an OpenAI-style /v1/models response (tolerant of variants)."""
    items = body.get("data", body.get("models", [])) if isinstance(body, dict) else body
    ids = []
    for m in items or []:
        mid = m if isinstance(m, str) else (m.get("id") or m.get("name") or m.get("model"))
        if mid and mid not in ids:
            ids.append(mid)
    return ids


@app.route("/api/config/models", methods=["POST"])
@require_auth
def list_aigw_models():
    """
    Fetch the list of models from the AI Gateway (GET <aigw>:8483/v1/models).
    The body may carry the not-yet-saved form values (aigw_url, aigw_insecure_tls) so the
    user can fetch before saving; stored values are used for anything omitted.
    The virtual key comes from the X-AIGW-Virtual-Key header and is never stored.
    """
    rows = db.query("SELECT config_key, config_value FROM app_config")
    cfg = {r["config_key"]: r["config_value"] for r in rows}
    data = request.get_json(silent=True) or {}

    aigw_url = str(data.get("aigw_url") or cfg.get("aigw_url") or "").strip()
    if "aigw_insecure_tls" in data:
        insecure_tls = data.get("aigw_insecure_tls") in (True, "true", "True", 1, "1")
    else:
        insecure_tls = (cfg.get("aigw_insecure_tls") or "false").lower() == "true"
    virtual_key = (request.headers.get("X-AIGW-Virtual-Key") or "").strip()

    if not aigw_url:
        return jsonify({"error": "Enter the AI GW URL first."}), 400

    headers = {}
    if virtual_key:
        headers["Authorization"] = f"Bearer {virtual_key}"

    url = _build_aigw_url(aigw_url, AIGW_MODELS_PATH)
    try:
        print(f"[AI Gateway] GET {url}")
        resp = _aigw_session(insecure_tls).get(url, headers=headers, timeout=15)
        resp.raise_for_status()
        return jsonify({"models": _parse_model_ids(resp.json())})
    except http_requests.exceptions.Timeout:
        return jsonify({"error": "AI Gateway request timed out"}), 504
    except Exception as e:
        return jsonify({"error": f"Could not fetch models from the AI Gateway: {str(e)}"}), 502


# ──────────────────────────────────────────────────────────────
# CHATBOT – sends prompts directly to the F5 AI Gateway (with tool calling)
# ──────────────────────────────────────────────────────────────

@app.route("/api/chat", methods=["POST"])
@require_auth
def chat():
    rows = db.query("SELECT config_key, config_value FROM app_config")
    cfg = {r["config_key"]: r["config_value"] for r in rows}

    aigw_url   = (cfg.get("aigw_url") or "").strip()
    aigw_model = (cfg.get("aigw_model") or "").strip()
    # When true, the gateway's TLS certificate is NOT validated (untrusted / self-signed cert).
    insecure_tls = (cfg.get("aigw_insecure_tls") or "false").lower() == "true"
    sys_prompt = cfg.get("chatbot_system_prompt") or "You are Aria, a helpful Arcadia Finance virtual assistant."

    # The virtual key is stored exclusively in the user's browser (localStorage).
    # The browser sends it per-request via the X-AIGW-Virtual-Key header.
    # It is used only in-memory here to build the outbound request — never written to DB or disk.
    virtual_key = (request.headers.get("X-AIGW-Virtual-Key") or "").strip()

    if not aigw_url:
        return jsonify({
            "reply": "I'm not configured yet. Please go to **Settings > F5 AI Gateway** and enter the AI GW URL and your Virtual key.",
            "configured": False,
        })

    if not aigw_model:
        return jsonify({
            "reply": "No model selected yet. Please go to **Settings > F5 AI Gateway**, click **Fetch models** (or type a model name) and save.",
            "configured": False,
        })

    data = request.get_json(force=True)
    messages = data.get("messages", [])
    full_messages = [{"role": "system", "content": sys_prompt}] + messages

    # ── AI Gateway request headers ────────────────────────────────────────────
    gw_headers = {"Content-Type": "application/json"}
    if virtual_key:
        gw_headers["Authorization"] = f"Bearer {virtual_key}"

    endpoint = _build_aigw_endpoint(aigw_url)

    # Direct session to the gateway (no proxy; optional skip of TLS verification).
    gw_session = _aigw_session(insecure_tls)
    if insecure_tls:
        print("[AI Gateway] TLS certificate verification is DISABLED (aigw_insecure_tls=true)")

    # ── First gateway call — include all chat tools ───────────────────────────
    payload = {
        "model":       aigw_model,
        "messages":    full_messages,
        "tools":       CHAT_TOOLS,
        "tool_choice": "auto",
        "stream":      False,
    }

    try:
        print(f"[AI Gateway] POST {endpoint}")
        resp   = gw_session.post(endpoint, json=payload, headers=gw_headers, timeout=60)
        resp.raise_for_status()
        result   = resp.json()
        choice   = result["choices"][0]
        finish   = choice.get("finish_reason", "")
        asst_msg = choice["message"]

        # ── Tool-call branch: LLM wants to call one or more tools ────────────
        if finish == "tool_calls" or asst_msg.get("tool_calls"):
            tool_calls = asst_msg.get("tool_calls", [])
            full_messages.append(asst_msg)          # keep assistant turn in context

            for tc in tool_calls:
                fn_name = tc.get("function", {}).get("name", "")
                tc_id   = tc.get("id", "")

                if fn_name == "get_stock_price":
                    # ── Tool: live stock quote via MCP stock-service ──────────
                    try:
                        args   = json.loads(tc["function"].get("arguments", "{}"))
                        ticker = args.get("ticker", "").strip().upper()
                    except (json.JSONDecodeError, KeyError):
                        ticker = ""
                    tool_result = _get_stock_quote(ticker) if ticker else {"error": "No ticker provided."}
                    print(f"[Stock tool] {ticker} → {tool_result}")

                elif fn_name == "get_account_balance":
                    # ── Tool: authenticated user's own account balance(s) ─────
                    # Ownership is enforced server-side (g.current_user_id).
                    # The LLM can only optionally filter by account_type.
                    try:
                        args         = json.loads(tc["function"].get("arguments", "{}"))
                        account_type = args.get("account_type", "").strip().lower() or None
                    except (json.JSONDecodeError, KeyError):
                        account_type = None
                    tool_result = _get_account_balance(account_type)
                    print(f"[Account tool] type={account_type!r} → {tool_result}")

                else:
                    tool_result = {"error": f"Unknown tool: {fn_name}"}

                full_messages.append({
                    "role":         "tool",
                    "tool_call_id": tc_id,
                    "content":      json.dumps(tool_result),
                })

            # ── Second gateway call — produce the final natural-language reply ─
            resp2  = gw_session.post(
                endpoint,
                json={"model": aigw_model, "messages": full_messages, "stream": False},
                headers=gw_headers,
                timeout=60,
            )
            resp2.raise_for_status()
            reply = resp2.json()["choices"][0]["message"]["content"]

        else:
            # ── Standard branch: no tool call ─────────────────────────────────
            reply = asst_msg.get("content", "")

        return jsonify({"reply": reply, "configured": True})

    except http_requests.exceptions.Timeout:
        return jsonify({"error": "AI Gateway request timed out", "configured": True}), 504
    except Exception as e:
        return jsonify({"error": str(e), "configured": True}), 502


# ──────────────────────────────────────────────────────────────
# STOCKS – proxy to stock-service + portfolio/buy in main-app
# ──────────────────────────────────────────────────────────────

def _stock_headers():
    """Build auth headers to forward (or mint) a JWT for stock-service."""
    from flask import g
    fwd_token = g.jwt_token or _create_jwt(
        db.query("SELECT id, username FROM users WHERE id = %s", (g.current_user_id,))[0]
    )
    return {"Authorization": f"Bearer {fwd_token}"}


@app.route("/api/stocks/quote")
@require_auth
def stock_quote():
    """Proxy GET /api/stocks/quote?ticker=X to stock-service."""
    try:
        resp = http_requests.get(
            f"{STOCK_SERVICE_URL}/api/stocks/quote",
            params={"ticker": request.args.get("ticker", "")},
            headers=_stock_headers(),
            timeout=30,
        )
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        return jsonify({"error": f"Stock service unavailable: {str(e)}"}), 503


@app.route("/api/stocks/history")
@require_auth
def stock_history():
    """Proxy GET /api/stocks/history?ticker=X&period=1mo&interval=1d to stock-service."""
    try:
        resp = http_requests.get(
            f"{STOCK_SERVICE_URL}/api/stocks/history",
            params={
                "ticker":   request.args.get("ticker", ""),
                "period":   request.args.get("period",   "1mo"),
                "interval": request.args.get("interval", "1d"),
            },
            headers=_stock_headers(),
            timeout=30,
        )
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        return jsonify({"error": f"Stock service unavailable: {str(e)}"}), 503


@app.route("/api/stocks/search")
@require_auth
def stock_search():
    """Proxy GET /api/stocks/search?q=X to stock-service."""
    try:
        resp = http_requests.get(
            f"{STOCK_SERVICE_URL}/api/stocks/search",
            params={"q": request.args.get("q", "")},
            headers=_stock_headers(),
            timeout=30,
        )
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        return jsonify({"error": f"Stock service unavailable: {str(e)}"}), 503


@app.route("/api/stocks/portfolio")
@require_auth
def stock_portfolio():
    """Return the authenticated user's stock holdings."""
    from flask import g
    rows = db.query(
        "SELECT ticker, quantity, avg_price, currency, updated_at "
        "FROM stock_holdings WHERE user_id = %s ORDER BY ticker",
        (g.current_user_id,),
    )
    result = []
    for r in rows:
        result.append({
            "ticker":    r["ticker"],
            "quantity":  float(r["quantity"]),
            "avg_price": float(r["avg_price"]),
            "currency":  r["currency"],
            "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
        })
    return jsonify(result)


@app.route("/api/stocks/orders")
@require_auth
def stock_orders():
    """Return the authenticated user's stock order history."""
    from flask import g
    rows = db.query(
        "SELECT id, ticker, quantity, price, total, currency, from_account, status, created_at "
        "FROM stock_orders WHERE user_id = %s ORDER BY created_at DESC",
        (g.current_user_id,),
    )
    result = []
    for r in rows:
        result.append({
            "id":           r["id"],
            "ticker":       r["ticker"],
            "quantity":     float(r["quantity"]),
            "price":        float(r["price"]),
            "total":        float(r["total"]),
            "currency":     r["currency"],
            "from_account": r["from_account"],
            "status":       r["status"],
            "created_at":   r["created_at"].isoformat() if r["created_at"] else None,
        })
    return jsonify(result)


@app.route("/api/stocks/buy", methods=["POST"])
@require_auth
def stock_buy():
    """
    Purchase shares of a stock, debiting a bank account.
    Body: { ticker, quantity, from_account }
    """
    from flask import g

    data         = request.get_json(force=True)
    ticker       = (data.get("ticker") or "").strip().upper()
    from_account = (data.get("from_account") or "").strip()
    try:
        quantity = float(data.get("quantity", 0))
        if quantity <= 0:
            raise ValueError()
    except (ValueError, TypeError):
        return jsonify({"error": "quantity must be a positive number"}), 400

    if not ticker:
        return jsonify({"error": "ticker is required"}), 400
    if not from_account:
        return jsonify({"error": "from_account is required"}), 400

    # Step 1: fetch live price from stock-service
    try:
        quote_resp = http_requests.get(
            f"{STOCK_SERVICE_URL}/api/stocks/quote",
            params={"ticker": ticker},
            headers=_stock_headers(),
            timeout=30,
        )
        if not quote_resp.ok:
            return jsonify({"error": quote_resp.json().get("error", "Ticker not found")}), 404
        quote = quote_resp.json()
    except Exception as e:
        return jsonify({"error": f"Cannot reach stock service: {str(e)}"}), 503

    price    = float(quote["price"])
    currency = quote.get("currency", "USD")
    total    = round(quantity * price, 4)

    # Step 2: debit the bank account via transfer-service
    # "STOCK-MARKET-VIRTUAL" acts as the destination so existing
    # balance-check + transfer logic handles the debit.
    fwd_token = g.jwt_token or _create_jwt(
        db.query("SELECT id, username FROM users WHERE id = %s", (g.current_user_id,))[0]
    )
    try:
        debit_resp = http_requests.post(
            f"{TRANSFER_SERVICE_URL}/api/transfer",
            json={
                "from_account": from_account,
                "to_account":   "STOCK-MARKET-VIRTUAL",
                "amount":       total,
                "note":         f"Buy {quantity} × {ticker} @ {price} {currency}",
            },
            headers={"Authorization": f"Bearer {fwd_token}"},
            timeout=15,
        )
        if not debit_resp.ok:
            err = debit_resp.json().get("error", "Debit failed")
            return jsonify({"error": err}), debit_resp.status_code
    except Exception as e:
        return jsonify({"error": f"Transfer service unavailable: {str(e)}"}), 503

    # Step 3: upsert stock_holdings (weighted avg price)
    existing = db.query(
        "SELECT quantity, avg_price FROM stock_holdings WHERE user_id = %s AND ticker = %s",
        (g.current_user_id, ticker),
    )
    if existing:
        old_qty = float(existing[0]["quantity"])
        old_avg = float(existing[0]["avg_price"])
        new_qty = old_qty + quantity
        new_avg = round(((old_qty * old_avg) + (quantity * price)) / new_qty, 4)
        db.execute(
            "UPDATE stock_holdings SET quantity=%s, avg_price=%s, currency=%s "
            "WHERE user_id=%s AND ticker=%s",
            (new_qty, new_avg, currency, g.current_user_id, ticker),
        )
    else:
        db.execute(
            "INSERT INTO stock_holdings (user_id, ticker, quantity, avg_price, currency) "
            "VALUES (%s, %s, %s, %s, %s)",
            (g.current_user_id, ticker, quantity, price, currency),
        )

    # Step 4: record the order
    order_id = db.execute(
        "INSERT INTO stock_orders "
        "(user_id, ticker, quantity, price, total, currency, from_account, status) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, 'completed')",
        (g.current_user_id, ticker, quantity, price, total, currency, from_account),
    )

    return jsonify({
        "message":      f"Successfully purchased {quantity} share(s) of {ticker}",
        "order_id":     order_id,
        "ticker":       ticker,
        "quantity":     quantity,
        "price":        price,
        "total":        total,
        "currency":     currency,
        "from_account": from_account,
    })


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)

