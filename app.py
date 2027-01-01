
import os
from flask import Flask, redirect, request, session, jsonify
import requests

app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]

CLIENT_ID = os.environ["OURA_CLIENT_ID"]
CLIENT_SECRET = os.environ["OURA_CLIENT_SECRET"]
REDIRECT_URI = os.environ["OURA_REDIRECT_URI"]

@app.route("/")
def home():
    return """
    <h1>Yevgeniy Oura Health Tracker</h1>
    <p>Cloud connection is running.</p>
    <a href="/login">Connect Oura Ring</a>
    """

@app.route("/login")
def login():
    url = "https://cloud.ouraring.com/oauth/authorize"
    params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI
    }
    from urllib.parse import urlencode
    return redirect(url + "?" + urlencode(params))

@app.route("/callback")
def callback():
    code = request.args.get("code")
    if not code:
        return "Authorization code missing", 400

    response = requests.post(
        "https://api.ouraring.com/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET
        },
        timeout=30
    )

    if not response.ok:
        return jsonify({"error": "Token exchange failed"}), 400

    tokens = response.json()
    return jsonify({
        "message": "Oura connected successfully",
        "token_received": bool(tokens.get("access_token"))
    })

@app.route("/health")
def health():
    return {"status": "ok"}

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
