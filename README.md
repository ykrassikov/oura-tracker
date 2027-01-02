# Oura Health Tracker

## Render environment variables
Keep existing values for `FLASK_SECRET_KEY`, `OURA_CLIENT_ID`, `OURA_CLIENT_SECRET`, `OURA_REDIRECT_URI`, and `DATABASE_URL`.
Add `DASHBOARD_PASSWORD` with a strong unique password.

`OURA_REDIRECT_URI` must exactly equal:
`https://oura-tracker-1.onrender.com/callback`

## Deploy
Push the updated files to the GitHub repository connected to Render. Render will build and deploy the commit automatically.

## First run
1. Open the app and sign in with `DASHBOARD_PASSWORD`.
2. Click "Подключить Oura" and approve requested scopes.
3. Click "Синхронизировать" and choose a period.
4. Dashboard reads saved records from PostgreSQL.

The app protects personal data routes behind a password. Keep credentials and OAuth secrets out of Git.
