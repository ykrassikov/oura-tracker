import os
import secrets
from datetime import datetime, timedelta, timezone, date
from urllib.parse import urlencode

import requests
import psycopg2
from psycopg2.extras import Json, RealDictCursor
from flask import Flask, redirect, request, session, jsonify, render_template_string

app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=True,
    PERMANENT_SESSION_LIFETIME=timedelta(days=14),
)

CLIENT_ID = os.environ["OURA_CLIENT_ID"]
CLIENT_SECRET = os.environ["OURA_CLIENT_SECRET"]
REDIRECT_URI = os.environ["OURA_REDIRECT_URI"]
DATABASE_URL = os.environ["DATABASE_URL"]
DASHBOARD_PASSWORD = os.environ["DASHBOARD_PASSWORD"]

AUTH_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"
API_URL = "https://api.ouraring.com/v2"

COLLECTIONS = [
    "daily_sleep", "daily_readiness", "daily_activity",
    "sleep", "workout", "session", "heartrate",
    "daily_stress", "spo2", "sleep_time", "rest_mode_period"
]
SCOPES = "daily heartrate personal workout session spo2 stress"


def db():
    url = DATABASE_URL.replace("postgres://", "postgresql://", 1)
    return psycopg2.connect(url, sslmode="require")


def init_db():
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS oura_tokens (
                    id INTEGER PRIMARY KEY,
                    access_token TEXT NOT NULL,
                    refresh_token TEXT NOT NULL,
                    expires_at TIMESTAMPTZ NOT NULL
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS oura_data (
                    id BIGSERIAL PRIMARY KEY,
                    collection TEXT NOT NULL,
                    record_date TEXT NOT NULL,
                    record_id TEXT NOT NULL,
                    data JSONB NOT NULL,
                    updated_at TIMESTAMPTZ DEFAULT NOW(),
                    UNIQUE(collection, record_id)
                )
            """)


def save_tokens(tokens):
    expires_at = datetime.now(timezone.utc) + timedelta(
        seconds=int(tokens.get("expires_in", 86400))
    )
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO oura_tokens
                    (id, access_token, refresh_token, expires_at)
                VALUES (1, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    access_token = EXCLUDED.access_token,
                    refresh_token = EXCLUDED.refresh_token,
                    expires_at = EXCLUDED.expires_at
            """, (tokens["access_token"], tokens["refresh_token"], expires_at))


def get_tokens():
    with db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM oura_tokens WHERE id = 1")
            return cur.fetchone()


def valid_access_token():
    tokens = get_tokens()
    if not tokens:
        raise RuntimeError("Oura is not connected. Please connect your ring again.")

    if tokens["expires_at"] > datetime.now(timezone.utc) + timedelta(minutes=5):
        return tokens["access_token"]

    response = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
        },
        timeout=30,
    )
    if response.status_code >= 400:
        raise RuntimeError(
            "Oura token refresh failed. Reconnect Oura from the dashboard. "
            f"Provider status: {response.status_code}"
        )
    save_tokens(response.json())
    return response.json()["access_token"]


def fetch_collection(name, start_date, end_date):
    token = valid_access_token()
    url = f"{API_URL}/usercollection/{name}"
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "PersonalOuraTracker/2.0"}
    records = []
    next_token = None

    while True:
        params = {"start_date": start_date, "end_date": end_date}
        if next_token:
            params["next_token"] = next_token
        response = requests.get(url, headers=headers, params=params, timeout=45)
        if response.status_code == 401:
            raise RuntimeError(
                f"Oura returned 401 for '{name}'. Reconnect Oura and approve "
                "the requested permissions (scopes)."
            )
        if response.status_code == 403:
            raise RuntimeError(
                f"Oura denied access to '{name}' (403). This data type may not "
                "be included in the approved permissions."
            )
        response.raise_for_status()
        payload = response.json()
        records.extend(payload.get("data", []))
        next_token = payload.get("next_token")
        if not next_token:
            break
    return records


def save_records(collection, records):
    saved = 0
    with db() as conn:
        with conn.cursor() as cur:
            for item in records:
                record_id = item.get("id") or item.get("timestamp") or item.get("day")
                if not record_id:
                    continue
                record_date = item.get("day") or item.get("timestamp") or item.get("start_datetime") or ""
                cur.execute("""
                    INSERT INTO oura_data (collection, record_date, record_id, data)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (collection, record_id) DO UPDATE SET
                        record_date = EXCLUDED.record_date,
                        data = EXCLUDED.data,
                        updated_at = NOW()
                """, (collection, str(record_date), str(record_id), Json(item)))
                saved += 1
    return saved


def require_login():
    return bool(session.get("dashboard_authenticated"))


@app.before_request
def protect_personal_data():
    public = {"login_page", "login", "logout", "callback", "health", "static"}
    if request.endpoint not in public and not require_login():
        return redirect("/login")


LOGIN_HTML = """
<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Вход — Oura Health Tracker</title><style>
body{font-family:Inter,Arial,sans-serif;background:#101827;color:#eef2f7;display:grid;place-items:center;min-height:100vh;margin:0}
.card{background:#1b2738;padding:32px;border-radius:18px;width:min(90%,380px);box-sizing:border-box}
input,button{width:100%;padding:13px;border-radius:9px;border:0;margin-top:12px;box-sizing:border-box;font-size:16px}
button{background:#b8d7c5;color:#12251b;font-weight:700;cursor:pointer}.muted{color:#aab7c6;font-size:14px}
</style></head><body><form class="card" method="post"><h1>Oura Health Tracker</h1><p class="muted">Введи пароль доступа к личной панели.</p>
{% if error %}<p style="color:#ff9b9b">{{error}}</p>{% endif %}
<input type="password" name="password" placeholder="Пароль dashboard" autofocus required><button>Войти</button></form></body></html>
"""


@app.route("/login", methods=["GET"])
def login_page():
    return render_template_string(LOGIN_HTML, error=None)


@app.route("/login", methods=["POST"])
def login():
    supplied = request.form.get("password", "")
    if secrets.compare_digest(supplied, DASHBOARD_PASSWORD):
        session.clear()
        session.permanent = True
        session["dashboard_authenticated"] = True
        return redirect("/")
    return render_template_string(LOGIN_HTML, error="Неверный пароль."), 401


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")


@app.route("/")
def home():
    return render_template_string(open("index.html", encoding="utf-8").read())


@app.route("/login/oura")
def login_oura():
    state = secrets.token_urlsafe(24)
    session["oauth_state"] = state
    params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "state": state,
        "scope": SCOPES,
    }
    return redirect(AUTH_URL + "?" + urlencode(params))


@app.route("/callback")
def callback():
    if request.args.get("error"):
        return "Oura authorization was denied. Return to the dashboard and try again.", 400
    if request.args.get("state") != session.pop("oauth_state", None):
        return "Invalid OAuth state. Please start Oura connection again.", 400
    code = request.args.get("code")
    if not code:
        return "Authorization code missing.", 400

    response = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
        },
        timeout=30,
    )
    response.raise_for_status()
    save_tokens(response.json())
    return redirect("/?oura=connected")


@app.route("/health")
def health():
    return {"status": "ok"}


@app.route("/sync")
def sync():
    try:
        days = min(max(int(request.args.get("days", 30)), 1), 365)
        end_date = datetime.now(timezone.utc).date()
        start_date = end_date - timedelta(days=days - 1)
        results, errors = {}, {}
        for collection in COLLECTIONS:
            try:
                records = fetch_collection(collection, start_date.isoformat(), end_date.isoformat())
                results[collection] = save_records(collection, records)
            except Exception as exc:
                app.logger.exception("Sync failed for %s", collection)
                errors[collection] = str(exc)
        status = "success" if not errors else ("partial" if results else "error")
        return jsonify({
            "status": status,
            "period": {"from": start_date.isoformat(), "to": end_date.isoformat()},
            "records_saved": results,
            "errors": errors,
        }), (200 if results else 502)
    except Exception as exc:
        app.logger.exception("Oura synchronization failed")
        return jsonify({"status": "error", "message": str(exc)}), 500


@app.route("/api/data")
def api_data():
    days = min(max(int(request.args.get("days", 90)), 1), 3650)
    collection = request.args.get("collection")
    cutoff = (datetime.now(timezone.utc).date() - timedelta(days=days - 1)).isoformat()
    with db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if collection:
                cur.execute("""
                    SELECT collection, record_date, data, updated_at
                    FROM oura_data
                    WHERE collection = %s AND record_date >= %s
                    ORDER BY record_date ASC
                """, (collection, cutoff))
            else:
                cur.execute("""
                    SELECT collection, record_date, data, updated_at
                    FROM oura_data
                    WHERE record_date >= %s
                    ORDER BY record_date ASC
                """, (cutoff,))
            rows = cur.fetchall()
    for row in rows:
        row["updated_at"] = row["updated_at"].isoformat() if row["updated_at"] else None
    return jsonify({"days": days, "count": len(rows), "records": rows})


@app.route("/api/summary")
def api_summary():
    with db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
                SELECT collection, COUNT(*) AS records,
                       MAX(updated_at) AS last_updated,
                       MIN(record_date) AS first_date,
                       MAX(record_date) AS last_date
                FROM oura_data GROUP BY collection ORDER BY collection
            """)
            rows = cur.fetchall()
    for row in rows:
        row["last_updated"] = row["last_updated"].isoformat() if row["last_updated"] else None
    tokens = get_tokens()
    return jsonify({
        "oura_connected": bool(tokens),
        "collections": rows,
        "last_sync": max((r["last_updated"] for r in rows if r["last_updated"]), default=None),
    })


@app.route("/data")
def data():
    return redirect("/api/data?days=90")


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
