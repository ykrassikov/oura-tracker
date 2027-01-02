
import os
import json
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import requests
import psycopg2
from psycopg2.extras import Json, RealDictCursor
from flask import Flask, redirect, request, session, jsonify

app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]

CLIENT_ID = os.environ["OURA_CLIENT_ID"]
CLIENT_SECRET = os.environ["OURA_CLIENT_SECRET"]
REDIRECT_URI = os.environ["OURA_REDIRECT_URI"]
DATABASE_URL = os.environ["DATABASE_URL"]

AUTH_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"
API_URL = "https://api.ouraring.com/v2"

COLLECTIONS = [
    "daily_sleep",
    "daily_readiness",
    "daily_activity",
    "workout",
    "session",
    "heartrate"
]


def db():
    url = DATABASE_URL.replace(
        "postgres://", "postgresql://", 1
    )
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
            """, (
                tokens["access_token"],
                tokens["refresh_token"],
                expires_at
            ))


def get_tokens():
    with db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
                SELECT * FROM oura_tokens WHERE id = 1
            """)
            return cur.fetchone()


def valid_access_token():
    tokens = get_tokens()

    if not tokens:
        raise RuntimeError("Oura is not connected")

    if tokens["expires_at"] > datetime.now(timezone.utc) + timedelta(minutes=5):
        return tokens["access_token"]

    response = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET
        },
        timeout=30
    )
    response.raise_for_status()

    new_tokens = response.json()
    save_tokens(new_tokens)

    return new_tokens["access_token"]


def fetch_collection(name, start_date, end_date):
    token = valid_access_token()

    response = requests.get(
        f"{API_URL}/usercollection/{name}",
        headers={"Authorization": f"Bearer {token}"},
        params={
            "start_date": start_date,
            "end_date": end_date
        },
        timeout=30
    )
    response.raise_for_status()

    return response.json().get("data", [])


def save_records(collection, records):
    with db() as conn:
        with conn.cursor() as cur:
            for item in records:
                record_id = str(item.get("id") or item.get("timestamp"))
                record_date = str(
                    item.get("day") or item.get("timestamp") or ""
                )

                cur.execute("""
                    INSERT INTO oura_data
                        (collection, record_date, record_id, data)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (collection, record_id)
                    DO UPDATE SET
                        record_date = EXCLUDED.record_date,
                        data = EXCLUDED.data,
                        updated_at = NOW()
                """, (
                    collection,
                    record_date,
                    record_id,
                    Json(item)
                ))


@app.route("/")
def home():
    return """
    <h1>Yevgeniy Oura Health Tracker</h1>
    <p>Oura cloud connection is running.</p>
    <p><a href="/login">Connect Oura Ring</a></p>
    <p><a href="/sync">Sync Oura data</a></p>
    <p><a href="/data">View saved data</a></p>
    """


@app.route("/login")
def login():
   @app.route("/login")
def login():
    state = secrets.token_urlsafe(24)
    session["oauth_state"] = state

    params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "state": state,
        "scope": "daily heartrate personal workout session"
    }

    return redirect(AUTH_URL + "?" + urlencode(params))


@app.route("/callback")
def callback():
    if request.args.get("error"):
        return "Oura authorization was denied", 400

    if request.args.get("state") != session.pop("oauth_state", None):
        return "Invalid OAuth state. Please connect again.", 400

    code = request.args.get("code")
    if not code:
        return "Authorization code missing", 400

    response = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET
        },
        timeout=30
    )
    response.raise_for_status()

    save_tokens(response.json())

    return """
    <h2>Oura connected successfully!</h2>
    <p>Your tokens have been saved.</p>
    <a href="/sync">Start data synchronization</a>
    """


@app.route("/health")
def health():
    return {"status": "ok"}


@app.route("/sync")
def sync():
    try:
        end_date = datetime.now(timezone.utc).date()
        start_date = end_date - timedelta(days=30)

        results = {}

        for collection in COLLECTIONS:
            def fetch_collection(name, start_date, end_date):
    token = valid_access_token()

    response = requests.get(
        f"{API_URL}/usercollection/{name}",
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": "YevgeniyOuraTracker/1.0"
        },
        params={
            "start_date": start_date,
            "end_date": end_date
        },
        timeout=30
    )

    if response.status_code == 401:
        raise RuntimeError(
            f"Oura rejected access token for {name}. "
            "Reconnect Oura and authorize the requested scopes."
        )

    response.raise_for_status()
    return response.json().get("data", [])
    except Exception as e:
        app.logger.exception("Oura synchronization failed")
        return jsonify({
            "status": "error",
            "message": str(e)
        }), 500


@app.route("/data")
def data():
    with db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
                SELECT collection, record_date, data, updated_at
                FROM oura_data
                ORDER BY updated_at DESC
                LIMIT 200
            """)
            records = cur.fetchall()

    return jsonify(records)


init_db()

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000))
    )
