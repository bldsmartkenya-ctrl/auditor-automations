Convert this exported n8n workflow (.json) into a clean Python script + GitHub Actions workflow inside a single repo called "auditor-automations".

Target file paths (replace <NAME> with a short snake_case name like 07_outreach or 01_reddit):
- scripts/<NAME>.py
- requirements.txt (merged dependencies: requests, psycopg2-binary, python-dotenv, etc.)
- .github/workflows/<NAME>.yml

Rules:
1. Reproduce every node, SQL query, API call, and AI prompt from the .json accurately.
2. NEVER hardcode any API key, password, token, or database URL. Read all secrets from `os.environ` (with optional `load_dotenv()` for local testing).
3. Use `requests` with `timeout=180` for Render API calls so cold starts never fail.
4. Use Python `smtplib` with `GMAIL_USER` and `GMAIL_APP_PASSWORD` for any Gmail send node.
5. If the workflow loops over leads from Postgres/Supabase, update the lead row (or track processed IDs) so the same lead is never drafted/emailed twice.
6. In `.github/workflows/<NAME>.yml`, convert the n8n schedule to UTC cron (Kenya EAT is UTC+3, so 9:00 AM EAT = `0 6 * * *`) AND include `workflow_dispatch:` so I can click "Run workflow" manually anytime.
7. Output the complete files with zero placeholders, plus the exact list of GitHub Secrets to add.
