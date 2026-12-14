import json
import os
import smtplib
import time
from email.message import EmailMessage

import psycopg2
from psycopg2.extras import RealDictCursor
import requests
from dotenv import load_dotenv

load_dotenv()

AUDITOR_API_BASE = "https://global-auditor-api.onrender.com/audit"
AUDITOR_DOCS_URL = "https://global-auditor-api.onrender.com/docs"
GEMINI_ENDPOINT = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-3.5-flash-lite:generateContent"
)

FETCH_LEADS_SQL = """
SELECT id, post_title AS company, email, niche, country, currency
FROM public.leads
WHERE status = 'new' AND email IS NOT NULL
ORDER BY id ASC
LIMIT 15;
"""

ISSUE_TRIAL_KEY_SQL = """
WITH k AS (
    SELECT 'sk_' || replace(gen_random_uuid()::text, '-', '') || replace(gen_random_uuid()::text, '-', '') AS key
),
ins AS (
    INSERT INTO api_keys (key_hash, email, plan, monthly_quota, sale_id)
    SELECT encode(sha256(convert_to(k.key, 'UTF8')), 'hex'), %s::text, 'trial', 20, %s::text
    FROM k
    RETURNING id
)
SELECT k.key AS trial_key
FROM k, ins;
"""

MARK_LEAD_EMAILED_SQL = """
UPDATE public.leads
SET status = 'emailed'
WHERE id = %s;
"""


def get_required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def issue_trial_key(conn, lead: dict) -> str:
    company = lead.get("company") or "Partner Team"
    email_or_fallback = lead.get("email") or f"prospect-{company}"
    sale_id = f"trial-{company}"

    with conn.cursor() as cur:
        cur.execute(ISSUE_TRIAL_KEY_SQL, (email_or_fallback, sale_id))
        row = cur.fetchone()
    conn.commit()

    if not row or not row[0]:
        raise RuntimeError(f"Failed to issue trial key for lead {lead.get('id')}")
    return row[0]


def run_custom_niche_audit(lead: dict, auditor_api_key: str) -> dict:
    niche = lead.get("niche") or "construction"
    sample_text = (
        lead.get("clean_text")
        or lead.get("post_title")
        or "Sample Kenyan construction BOQ"
    )

    resp = requests.post(
        f"{AUDITOR_API_BASE}/{niche}",
        headers={
            "x-api-key": auditor_api_key,
            "Content-Type": "application/json",
        },
        json={
            "country": "Kenya",
            "currency": "KES",
            "text": sample_text,
        },
        timeout=180,
    )
    resp.raise_for_status()
    data = resp.json()

    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(f"Audit failed: {json.dumps(data['error'])}")
    return data


def build_pitch_prompt(lead: dict, audit_result: dict) -> dict:
    raw_company = lead.get("company") or lead.get("post_title") or "your team"
    company = str(raw_company).split("(")[0].strip()
    niche = lead.get("niche") or "construction"
    audit_snippet = json.dumps(audit_result)[:2500]

    prompt = (
        f"Write a short, friendly 120-word cold email to {company} offering to embed a "
        f'"Free AI {niche} Quote Check" widget on their site powered by our API '
        f"($79/mo or $299 Done-For-You install). Include 2 specific findings from this "
        f"sample audit to prove it works:\n{audit_snippet}"
    )

    return {
        "id": lead["id"],
        "to_email": lead["email"],
        "company": company,
        "niche": niche,
        "prompt": prompt,
    }


def draft_partner_email(prompt: str, gemini_api_key: str) -> str:
    resp = requests.post(
        GEMINI_ENDPOINT,
        headers={
            "x-goog-api-key": gemini_api_key,
            "Content-Type": "application/json",
        },
        json={"contents": [{"parts": [{"text": prompt}]}]},
        timeout=45,
    )
    resp.raise_for_status()
    payload = resp.json()

    draft = (
        payload.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text")
    )
    if not draft:
        raise RuntimeError("Gemini returned no draft")
    return draft


def send_draft_via_gmail(
    gmail_user: str,
    gmail_app_password: str,
    recipient: str,
    prospect_email: str,
    draft_email: str,
) -> None:
    msg = EmailMessage()
    msg["From"] = gmail_user
    msg["To"] = recipient
    msg["Subject"] = str(prospect_email)
    msg.set_content(f"To: {prospect_email}\n\n{draft_email}")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(gmail_user, gmail_app_password)
        smtp.send_message(msg)


def mark_lead_emailed(conn, lead_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute(MARK_LEAD_EMAILED_SQL, (lead_id,))
    conn.commit()


def main() -> None:
    database_url = get_required_env("DATABASE_URL")
    auditor_api_key = get_required_env("AUDITOR_API_KEY")
    gemini_api_key = get_required_env("GEMINI_API_KEY")
    gmail_user = get_required_env("GMAIL_USER")
    gmail_app_password = get_required_env("GMAIL_APP_PASSWORD")
    draft_recipient = os.environ.get("DRAFT_RECIPIENT_EMAIL") or gmail_user

    conn = psycopg2.connect(database_url)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(FETCH_LEADS_SQL)
            leads = cur.fetchall()

        if not leads:
            print("No new leads with email found.")
            return

        print(f"Fetched {len(leads)} lead(s) to process.")

        for idx, lead in enumerate(leads):
            lead_id = lead["id"]
            prospect_email = lead["email"]
            print(f"[{idx + 1}/{len(leads)}] Processing lead id={lead_id} ({prospect_email})")

            try:
                trial_key = issue_trial_key(conn, lead)
                audit_result = run_custom_niche_audit(lead, auditor_api_key)
                pitch = build_pitch_prompt(lead, audit_result)
                draft = draft_partner_email(pitch["prompt"], gemini_api_key)

                full_draft = (
                    f"{draft}\n\n"
                    f"Free trial key (20 audits): {trial_key}\n"
                    f"Docs: {AUDITOR_DOCS_URL}  (send it as header x-api-key)"
                )

                send_draft_via_gmail(
                    gmail_user=gmail_user,
                    gmail_app_password=gmail_app_password,
                    recipient=draft_recipient,
                    prospect_email=pitch["to_email"],
                    draft_email=full_draft,
                )

                mark_lead_emailed(conn, lead_id)
                print(f"Draft sent to {draft_recipient} and lead id={lead_id} marked 'emailed'.")
            except Exception as exc:
                conn.rollback()
                print(f"Error processing lead id={lead_id} ({prospect_email}): {exc}")

            if idx < len(leads) - 1:
                print("Waiting 4 minutes before next lead...")
                time.sleep(240)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
