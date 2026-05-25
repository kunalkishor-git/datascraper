import re
import time
import random
import html
import pandas as pd
import requests
import psycopg2
import psycopg2.extras
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, flash, get_flashed_messages
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from functools import wraps

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import undetected_chromedriver as uc

from auth import auth, create_user, hash_password, init_users_table, is_valid_email

import json

import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import threading

from api_config import (
    AI_API_KEY,
    AI_TEMPLATE_MODEL,
    BREVO_API_KEY,
    BREVO_SENDER_EMAIL,
    BREVO_SMTP_KEY,
    BREVO_SMTP_HOST,
    BREVO_SMTP_LOGIN,
    BREVO_SMTP_PORT,
    BREVO_TRANSACTIONAL_EMAIL_URL,
    OPENAI_API_KEY,
    AI_API_BASE_URL,
    DATABASE_URL,
    get_db_conn as get_db,
    release_db_conn as release_db,
)

app = Flask(__name__)
app.secret_key = "lead_scraper_secret_key_change_in_production"

@app.template_filter('from_json')
def from_json_filter(s):
    if not s:
        return {}
    try:
        return json.loads(s)
    except:
        return {}

# Register auth blueprint
app.register_blueprint(auth)

# ─────────────────────────────────────────────
#  AUTH GUARD
# ─────────────────────────────────────────────

from functools import wraps

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("auth.login"))
        return f(*args, **kwargs)
    return decorated_function

def permission_required(perm):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if "user_id" not in session:
                return redirect(url_for("auth.login"))
            
            # Fresh state from DB
            user = refresh_session_user()
            if not user or not user.get("is_active", 1):
                session.clear()
                return jsonify({"status": "error", "message": "Access denied. Account inactive or not found."}), 403
            
            # Admins always bypass permission checks
            if user.get("role") == "admin":
                return f(*args, **kwargs)
            
            # Managers get default access to most features unless explicitly revoked
            # But here we follow the granular permission logic: 
            # if user is manager, check their perms too.
            # (Note: Admins are already handled above)
                
            perms = session.get("perms", {})
            if not perms.get(perm):
                return jsonify({"status": "error", "message": f"Access denied. Permission '{perm}' required."}), 403
            return f(*args, **kwargs)
        return decorated_function
    return decorator

def role_required(roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if "user_id" not in session:
                return redirect(url_for("auth.login"))
            if session.get("user_role") not in roles:
                return redirect(url_for("index"))
            return f(*args, **kwargs)
        return decorated_function
    return decorator

def admin_required(f):
    return role_required(["admin"])(f)

def manager_required(f):
    return role_required(["admin", "manager"])(f)

# ─────────────────────────────────────────────
#  EMAIL OUTREACH HELPERS & ROUTES
# ─────────────────────────────────────────────

DEFAULT_EMAIL_TEMPLATES = [
    {
        "id": "intro",
        "name": "Short Introduction",
        "mail_type": "Intro",
        "subject": "Quick question for {business_name}",
        "body": (
            "Hi {business_name},\n\n"
            "I am reaching out from {company_name}. We help with {company_services}.\n\n"
            "{offer_block}"
            "Would you be open to a quick reply if this is useful for your team?\n\n"
            "Thanks,\n{sender_name}"
        ),
    }
]


def get_json_setting(key, default):
    raw = get_setting(key, "")
    if not raw:
        return json.loads(json.dumps(default))
    try:
        value = json.loads(raw)
        return value if value is not None else json.loads(json.dumps(default))
    except Exception:
        return json.loads(json.dumps(default))


def set_json_setting(key, value):
    set_setting(key, json.dumps(value))


def get_email_templates():
    templates = get_json_setting("email_templates", DEFAULT_EMAIL_TEMPLATES)
    return templates or json.loads(json.dumps(DEFAULT_EMAIL_TEMPLATES))


def get_campaigns():
    return get_json_setting("email_campaigns", [])


def get_company_details():
    return get_json_setting(
        "company_details",
        {
            "company_name": "",
            "sender_name": "",
            "company_email": "",
            "company_phone": "",
            "company_description": "",
            "company_services": "",
            "company_location": "",
            "company_website": "",
        },
    )


def make_id(prefix):
    return f"{prefix}_{int(time.time() * 1000)}"


def safe_format(template, values):
    class Missing(dict):
        def __missing__(self, key):
            return "{" + key + "}"

    return (template or "").format_map(Missing(values))


def campaign_offer_block(campaign):
    if not campaign:
        return ""
    title = campaign.get("title", "").strip()
    details = campaign.get("details", "").strip()
    cta = campaign.get("cta", "").strip()
    parts = []
    if title:
        parts.append(title)
    if details:
        parts.append(details)
    if cta:
        parts.append(cta)
    return "Offer: " + " ".join(parts) + "\n\n" if parts else ""


def render_outreach_email(template, campaign, lead, company):
    values = {
        "business_name": lead.get("business_name") or "your business",
        "lead_website": lead.get("website") or "",
        "lead_snippet": lead.get("snippet") or lead.get("address") or "",
        "company_name": company.get("company_name") or "our company",
        "sender_name": company.get("sender_name") or company.get("company_name") or "Team",
        "company_email": company.get("company_email") or "",
        "company_phone": company.get("company_phone") or "",
        "company_description": company.get("company_description") or "",
        "company_services": company.get("company_services") or "business services",
        "company_location": company.get("company_location") or "",
        "company_website": company.get("company_website") or "",
        "offer_title": campaign.get("title", "") if campaign else "",
        "offer_details": campaign.get("details", "") if campaign else "",
        "offer_cta": campaign.get("cta", "") if campaign else "",
        "offer_block": campaign_offer_block(campaign),
    }
    return safe_format(template.get("subject", ""), values), safe_format(template.get("body", ""), values)


def find_by_id(items, item_id):
    return next((item for item in items if item.get("id") == item_id), None)


def mask_value(value):
    value = str(value or "")
    if len(value) <= 6:
        return "***"
    return f"{value[:3]}***{value[-3:]}"


def config_value(*values):
    return next((str(value).strip() for value in values if str(value or "").strip()), "")


def ensure_business_name_code(text):
    text = text or ""
    if "{business_name}" in text:
        return text
    return f"Hi {{business_name}},\n\n{text.lstrip()}"


def fallback_ai_template(mail_type, goal, company):
    mail_type = mail_type or "Introduction"
    company_name = company.get("company_name") or "{company_name}"
    service_line = company.get("company_services") or "{company_services}"
    goal_line = goal or "introduce how we can help"
    return {
        "id": make_id("ai_template"),
        "name": f"AI {mail_type} Template",
        "mail_type": mail_type,
        "subject": f"{mail_type} idea for {{business_name}}",
        "body": (
            "Hi {business_name},\n\n"
            f"I am reaching out from {company_name}. We help businesses with {service_line}.\n\n"
            f"I wanted to {goal_line}. {{offer_block}}"
            "Would you be open to a quick conversation?\n\n"
            "Thanks,\n{sender_name}"
        ),
    }


def generate_ai_email_template(mail_type, goal, company):
    api_key = config_value(AI_API_KEY, OPENAI_API_KEY)
    if not api_key:
        return fallback_ai_template(mail_type, goal, company)

    prompt = {
        "mail_type": mail_type or "Introduction",
        "goal": goal or "Generate a concise B2B outreach email template.",
        "company": company,
        "required_placeholders": [
            "{business_name}",
            "{company_name}",
            "{sender_name}",
            "{company_email}",
            "{company_phone}",
            "{company_services}",
            "{company_description}",
            "{offer_block}",
            "{company_website}",
        ],
    }

    try:
        payload = {
            "model": AI_TEMPLATE_MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Create one reusable B2B outreach email template. "
                        "Return only JSON with keys: name, mail_type, subject, body. "
                        "The subject or body must include {business_name} exactly. "
                        "Use only the supplied placeholder codes."
                    ),
                },
                {"role": "user", "content": json.dumps(prompt)},
            ],
            "temperature": 0.7,
        }
        print(f"[AI] Request Payload: {json.dumps(payload, indent=2)}")
        
        response = requests.post(
            f"{AI_API_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=60,
        )
        response.raise_for_status()
        resp_json = response.json()
        print(f"[AI] Response Body: {json.dumps(resp_json, indent=2)}")
        
        content = resp_json["choices"][0]["message"]["content"].strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?|```$", "", content, flags=re.MULTILINE).strip()
        data = json.loads(content)
        subject = data.get("subject", "").strip() or f"{mail_type or 'Introduction'} for {{business_name}}"
        body = ensure_business_name_code(data.get("body", "").strip())
        return {
            "id": make_id("ai_template"),
            "name": data.get("name", "").strip() or f"AI {mail_type or 'Outreach'} Template",
            "mail_type": data.get("mail_type", "").strip() or mail_type or "General",
            "subject": subject if "{business_name}" in subject or "{business_name}" in body else f"{subject} for {{business_name}}",
            "body": body,
        }
    except Exception as e:
        print(f"[AI] template generation fallback used: {e}")
        return fallback_ai_template(mail_type, goal, company)





def send_smtp_email(to_email, subject, body):
    """Helper to send email via Brevo SMTP"""
    sender_email = config_value(BREVO_SENDER_EMAIL)
    smtp_user = config_value(BREVO_SMTP_LOGIN, sender_email)
    smtp_pass = config_value(BREVO_SMTP_KEY)

    if not sender_email or not smtp_user or not smtp_pass:
        raise Exception("Brevo SMTP credentials missing in api_config.py.")

    msg = MIMEMultipart()
    msg['From'] = sender_email
    msg['To'] = to_email
    msg['Subject'] = subject
    msg.attach(MIMEText(body, 'plain'))

    try:
        with smtplib.SMTP(BREVO_SMTP_HOST, BREVO_SMTP_PORT) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise Exception(
            "Brevo SMTP authentication failed. Use the Brevo SMTP Login and SMTP "
            "Master Password/SMTP key, not your Brevo account password or API key. "
            f"Login used: {mask_value(smtp_user)}"
        ) from e


def send_brevo_api_email(to_email, subject, body):
    """Send a one-to-one outreach email through Brevo's transactional email API."""
    api_key = config_value(BREVO_API_KEY)
    sender_email = config_value(BREVO_SENDER_EMAIL)
    company = get_company_details()
    sender_name = company.get("sender_name") or company.get("company_name") or sender_email

    if not api_key or not sender_email:
        raise Exception("Brevo API key or sender email missing in api_config.py.")

    response = requests.post(
        BREVO_TRANSACTIONAL_EMAIL_URL,
        headers={
            "accept": "application/json",
            "api-key": api_key,
            "content-type": "application/json",
        },
        json={
            "sender": {"name": sender_name, "email": sender_email},
            "to": [{"email": to_email}],
            "subject": subject,
            "htmlContent": html.escape(body).replace("\n", "<br>"),
        },
        timeout=20,
    )
    if response.status_code >= 400:
        raise Exception(f"Brevo API send failed ({response.status_code}): {response.text}")


def send_outreach_email(to_email, subject, body):
    if config_value(BREVO_API_KEY):
        send_brevo_api_email(to_email, subject, body)
    else:
        send_smtp_email(to_email, subject, body)


def process_outreach_queue(email_tasks):
    """Background thread to process emails with delay"""
    count = 0
    for task in email_tasks:
        if count >= 300: # Brevo Free Limit Safety
            print("[Outreach] ❌ Critical Error: Brevo Daily 300-Email Free Limit Reached! Remaining queue paused.")
            break
        
        try:
            send_outreach_email(task['email'], task['subject'], task['body'])
            
            # Update DB
            db = None
            try:
                db = get_db()
                cur = db.cursor()
                cur.execute(
                    "UPDATE leads SET email_sent=TRUE, sent_to_email=%s, sent_at=CURRENT_TIMESTAMP WHERE id=%s",
                    (task['email'], task['lead_id'])
                )
                db.commit()
                cur.close()
            finally:
                if db: release_db(db)
            
            count += 1
            time.sleep(3) # Throttle
        except Exception as e:
            print(f"[Outreach] Error sending to {task['email']}: {e}")
            if "Daily" in str(e) or "limit" in str(e) or "quota" in str(e).lower():
                print("[Outreach] ❌ Critical Error: Brevo Daily Limit Reached! Remaining queue paused.")
                break

@app.route("/api/generate-previews", methods=["POST"])
@login_required
@permission_required("email")
def generate_previews():
    data = request.json
    lead_ids = data.get("ids", [])
    template_id = data.get("template_id", "")
    campaign_id = data.get("campaign_id", "")
    templates = get_email_templates()
    campaigns = get_campaigns()
    company = get_company_details()
    template = find_by_id(templates, template_id) or templates[0]
    campaign = find_by_id(campaigns, campaign_id) if campaign_id and campaign_id != "none" else None

    previews = []
    db = None
    try:
        db = get_db()
        cur = db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

        for lid in lead_ids:
            cur.execute("SELECT * FROM leads WHERE id = %s", (lid,))
            lead = cur.fetchone()
            if not lead:
                continue

            try:
                subject, body = render_outreach_email(template, campaign, lead, company)
                lead_email = str(lead.get("email") or "")
                emails = [e.strip() for e in lead_email.split(",") if e.strip() and e.strip() != "N/A"]
                if not emails:
                    continue

                previews.append({
                    "lead_id": lid,
                    "business_name": lead["business_name"],
                    "emails": emails,
                    "subject": subject,
                    "body": body,
                })
            except Exception as e:
                return jsonify({"status": "error", "message": f"Template error: {str(e)}"}), 500
        cur.close()
    finally:
        if db: release_db(db)

    return jsonify({"status": "success", "previews": previews})
@app.route("/api/send-outreach", methods=["POST"])
@login_required
@permission_required("email")
def send_outreach():
    tasks = request.json.get("tasks", [])
    if not tasks:
        return jsonify({"status": "error", "message": "No emails to send."})
    
    # Start background process
    thread = threading.Thread(target=process_outreach_queue, args=(tasks,))
    thread.start()
    
    return jsonify({"status": "success", "message": f"Queued {len(tasks)} emails for background sending."})

# ─────────────────────────────────────────────
#  CONSTANTS
# ─────────────────────────────────────────────

SOCIAL_DOMAINS = {
    "facebook":  "facebook.com",
    "instagram": "instagram.com",
    "twitter":   "twitter.com",
    "x":         "x.com",
    "linkedin":  "linkedin.com",
    "youtube":   "youtube.com",
    "tiktok":    "tiktok.com",
    "pinterest": "pinterest.com",
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/121.0.0.0 Safari/537.36"
    )
}

# ─────────────────────────────────────────────
#  DATABASE & POOLING
# ─────────────────────────────────────────────

def init_app_tables():
    db = None
    try:
        db = get_db()
        cur = db.cursor()
        
        # Check if columns exist and add them if not
        columns_to_add = [
            ("leads", "scraped_by_user_id", "INT DEFAULT NULL"),
            ("leads", "email_sent", "BOOLEAN DEFAULT FALSE"),
            ("leads", "sent_to_email", "VARCHAR(150) DEFAULT NULL"),
            ("leads", "sent_at", "TIMESTAMP NULL DEFAULT NULL")
        ]
        
        for table, col, col_type in columns_to_add:
            cur.execute(f"""
                SELECT 1 FROM information_schema.columns 
                WHERE table_name = '{table}' AND column_name = '{col}'
            """)
            if not cur.fetchone():
                cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
                
        db.commit()
        cur.close()
    except Exception as e:
        print(f"[DB] init_app_tables error: {e}")
    finally:
        if db: release_db(db)


def get_current_user():
    if "user_id" not in session:
        return None
    db = None
    try:
        db = get_db()
        cur = db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT * FROM users WHERE id = %s", (session["user_id"],))
        user = cur.fetchone()
        cur.close()
        return user
    except Exception as e:
        print(f"[DB] get_current_user error: {e}")
        return None
    finally:
        if db: release_db(db)


def refresh_session_user():
    user = get_current_user()
    if not user:
        session.clear()
        return None
    session["user_name"] = user["full_name"]
    session["user_email"] = user["email"]
    session["user_role"] = user.get("role", "contributor")
    session["can_view_all_leads"] = bool(user.get("can_view_all_leads", True))
    session["can_use_maps_api"] = bool(user.get("can_use_maps_api", False))
    
    # Refresh permissions
    session["perms"] = {
        "scraper": bool(user.get("perm_scraper", False)),
        "leads": bool(user.get("perm_leads", False)),
        "templates": bool(user.get("perm_templates", False)),
        "campaigns": bool(user.get("perm_campaigns", False)),
        "company": bool(user.get("perm_company", False)),
        "email": bool(user.get("perm_email", False)),
        "users": bool(user.get("perm_users", False))
    }
    session.modified = True
    return user


def fetch_users():
    db = None
    try:
        db = get_db()
        cur = db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("""
            SELECT id, full_name, email, role, is_active, can_view_all_leads, can_use_maps_api, 
                   perm_scraper, perm_leads, perm_templates, perm_campaigns, perm_company, perm_email, perm_users,
                   created_at 
            FROM users 
            ORDER BY created_at DESC
        """)
        rows = cur.fetchall()
        cur.close()
        return rows
    except Exception as e:
        print(f"[DB] fetch_users error: {e}")
        return []
    finally:
        if db: release_db(db)


# Settings Caching
_settings_cache = {}
_settings_expiry = 0

def get_setting(key, default=""):
    global _settings_cache, _settings_expiry
    now = time.time()
    if now > _settings_expiry:
        db = None
        try:
            db = get_db()
            cur = db.cursor()
            cur.execute("SELECT setting_key, setting_value FROM app_settings")
            rows = cur.fetchall()
            _settings_cache = {r[0]: r[1] for r in rows}
            _settings_expiry = now + 60 # Cache for 60s
            cur.close()
        except Exception as e:
            print(f"[DB] get_setting error: {e}")
        finally:
            if db: release_db(db)
    return _settings_cache.get(key, default)


def set_setting(key, value):
    db = None
    try:
        db = get_db()
        cur = db.cursor()
        cur.execute(
            "INSERT INTO app_settings (setting_key, setting_value) VALUES (%s, %s) "
            "ON CONFLICT (setting_key) DO UPDATE SET setting_value = EXCLUDED.setting_value",
            (key, value),
        )
        db.commit()
        cur.close()
        # Invalidate cache
        global _settings_expiry
        _settings_expiry = 0
    except Exception as e:
        print(f"[DB] set_setting error: {e}")
    finally:
        if db: release_db(db)


def save_to_db(records, mode, user_id=None):
    if not records:
        return 0
    db = None
    try:
        db     = get_db()
        cur    = db.cursor()
        saved  = 0
        for row in records:
            email = row.get("Email", "N/A")
            phone = row.get("Phone", "N/A")
            if email == "N/A" and phone == "N/A":
                continue
            if mode == "maps":
                cur.execute(
                    "INSERT INTO leads (business_name, website, phone, email, address, rating, source, scraped_by_user_id) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        row.get("Business Name", "N/A"),
                        row.get("Website", "N/A"),
                        phone, email,
                        row.get("Address", "N/A"),
                        row.get("Rating", "N/A"),
                        "Google Maps",
                        user_id,
                    )
                )
            else:
                # Collect any social URLs found
                social_json = {}
                import json
                
                # Check if pandas is available for isna, otherwise use string check
                def is_valid(val):
                    if val is None: return False
                    s = str(val).lower()
                    return s not in ("nan", "n/a", "", "none", "null")

                for k, v in row.items():
                    if ("_url" in k or "_email" in k or "_phone" in k):
                        if is_valid(v):
                            social_json[k] = v
                
                cur.execute(
                    "INSERT INTO leads (business_name, website, phone, email, snippet, tags_matched, social_data, source, scraped_by_user_id) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        row.get("Title", "N/A"),
                        row.get("Website", "N/A"),
                        phone, email,
                        row.get("Snippet", "N/A"),
                        row.get("Tags Matched", ""),
                        json.dumps(social_json) if social_json else None,
                        "Google Search",
                        user_id,
                    )
                )
            saved += 1
        db.commit()
        cur.close()
        return saved
    except Exception as e:
        print(f"[DB] Error: {e}")
        return 0
    finally:
        if db: release_db(db)


def fetch_all_leads(user=None):
    db = None
    try:
        db  = get_db()
        cur = db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        if user and user.get("role") != "admin" and not user.get("can_view_all_leads", True):
            cur.close()
            return []
        cur.execute("SELECT leads.* FROM leads ORDER BY leads.created_at DESC")
        rows = cur.fetchall()
        cur.close()
        return rows
    except Exception as e:
        print(f"[DB] Fetch error: {e}")
        return []
    finally:
        if db: release_db(db)

# ─────────────────────────────────────────────
#  DRIVER
# ─────────────────────────────────────────────

def get_chrome_main_version():
    """Helper to get the major version of Chrome on Windows and Linux."""
    # Try Windows Registry
    try:
        import winreg
        reg_path = r"Software\Google\Chrome\BLBeacon"
        for hive in [winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE]:
            try:
                with winreg.OpenKey(hive, reg_path) as key:
                    version, _ = winreg.QueryValueEx(key, "version")
                    return int(version.split('.')[0])
            except:
                continue
    except ImportError:
        # Not on Windows, try Linux binary
        try:
            import subprocess
            import re
            output = subprocess.check_output(["google-chrome", "--version"]).decode("utf-8")
            match = re.search(r"Google Chrome (\d+)", output)
            if match:
                return int(match.group(1))
        except Exception:
            pass
    except Exception:
        pass
    return None

def build_driver():
    opts = uc.ChromeOptions()
    opts.add_argument("--headless")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--disable-extensions")
    opts.add_argument("--disable-software-rasterizer")
    opts.add_argument("--disable-dev-tools")
    opts.add_argument("--no-zygote")
    opts.add_argument("--single-process")
    opts.add_argument("--window-size=320,240")
    opts.add_argument("--disable-background-networking")
    opts.add_argument("--disable-background-timer-throttling")
    opts.add_argument("--disable-backgrounding-occluded-windows")
    opts.add_argument("--disable-breakpad")
    opts.add_argument("--disable-client-side-phishing-detection")
    opts.add_argument("--disable-component-update")
    opts.add_argument("--disable-default-apps")
    opts.add_argument("--disable-domain-reliability")
    opts.add_argument("--disable-features=AudioServiceOutOfProcess")
    opts.add_argument("--disable-hang-monitor")
    opts.add_argument("--disable-ipc-flooding-protection")
    opts.add_argument("--disable-notifications")
    opts.add_argument("--disable-popup-blocking")
    opts.add_argument("--disable-print-preview")
    opts.add_argument("--disable-prompt-on-repost")
    opts.add_argument("--disable-renderer-backgrounding")
    opts.add_argument("--disable-setuid-sandbox")
    opts.add_argument("--disable-speech-api")
    opts.add_argument("--disable-sync")
    opts.add_argument("--hide-scrollbars")
    opts.add_argument("--metrics-recording-only")
    opts.add_argument("--no-first-run")
    opts.add_argument("--no-pings")
    opts.add_argument("--password-store=basic")
    opts.add_argument("--use-mock-keychain")
    
    # Try to detect version to avoid mismatch
    v = get_chrome_main_version()
    if v:
        print(f"[DRIVER] Detected Chrome version {v}")
        return uc.Chrome(options=opts, version_main=v)
    
    # uc handles user-agent and other stealth features automatically
    return uc.Chrome(options=opts)

# ─────────────────────────────────────────────
#  CONTACT HELPERS
# ─────────────────────────────────────────────

def extract_emails(text):
    emails = set(re.findall(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', text))
    bad    = ['@2x', '.png', '.jpg', '.gif', 'sentry', 'example', 'wixpress', 'schema', 'w3.org']
    return ", ".join(e for e in emails if not any(b in e.lower() for b in bad)) or "N/A"


def extract_phone(soup):
    tel = soup.find("a", href=re.compile(r'^tel:'))
    if tel:
        return tel["href"].replace("tel:", "").strip()
    m = re.search(
        r'(\+?\d{1,3}[\s\-.]?)?\(?\d{3}\)?[\s\-.]?\d{3}[\s\-.]?\d{4}',
        soup.get_text(separator=' ')
    )
    return m.group().strip() if m else "N/A"


def fetch_page(url):
    try:
        # Mimic human "reading" delay
        time.sleep(random.uniform(1.5, 3.5))
        r    = requests.get(url, timeout=10, headers=HEADERS)
        soup = BeautifulSoup(r.text, "html.parser")
        return soup, r.text
    except Exception as e:
        print(f"    ✗ fetch_page({url}): {e}")
        return None, ""

# ─────────────────────────────────────────────
#  SOCIAL HELPERS
# ─────────────────────────────────────────────

def find_social_links(soup, base_url):
    found = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith("/"):
            href = urljoin(base_url, href)
        for platform, domain in SOCIAL_DOMAINS.items():
            if domain in href and platform not in found:
                if len(href.split(domain)[-1].strip("/")) > 2:
                    found[platform] = href
    return found


def scrape_social_contacts(social_links, driver, selected_platforms=None):
    result = {}
    for platform, url in social_links.items():
        if selected_platforms and platform not in selected_platforms:
            continue
        if not url or str(url) == "nan" or url == "N/A":
            continue
            
        result[f"{platform}_url"] = url
        try:
            driver.get(url)
            time.sleep(2.5)
            soup = BeautifulSoup(driver.page_source, "html.parser")
            e    = extract_emails(soup.get_text(separator=' '))
            p    = extract_phone(soup)
            if e != "N/A" and e: result[f"{platform}_email"] = e
            if p != "N/A" and p: result[f"{platform}_phone"] = p
        except Exception as ex:
            print(f"    ✗ social scrape {platform}: {ex}")
    return result


def extract_all_contacts(site_url, scrape_social=False, driver=None, selected_platforms=None):
    contacts = {"email": "N/A", "phone": "N/A"}
    soup, raw = fetch_page(site_url)
    if not soup:
        return contacts
    contacts["email"] = extract_emails(raw)
    contacts["phone"] = extract_phone(soup)
    
    # Only search on social media if no info (mobile no- NA , email id -NA) found in website
    if scrape_social and (contacts["email"] == "N/A" or contacts["phone"] == "N/A"):
        links = find_social_links(soup, site_url)
        if links:
            if driver:
                social_results = scrape_social_contacts(links, driver, selected_platforms)
                contacts.update(social_results)
            else:
                for p, u in links.items():
                    if selected_platforms and p not in selected_platforms:
                        continue
                    contacts[f"{p}_url"] = u
    return contacts

# ─────────────────────────────────────────────
#  MODE 1 — GOOGLE MAPS (API & Selenium)
# ─────────────────────────────────────────────

def scrape_google_maps_api(keyword, location, category, max_results=20):
    """Uses Google Places API (Text Search) for memory-efficient scraping."""
    api_key = get_setting("google_maps_api_key", "")
    if not api_key:
        print("[Maps API] ❌ Error: No API key found.")
        return pd.DataFrame()

    query = " ".join(filter(None, [keyword, category, location]))
    print(f"[Maps API] Query: {query!r} | max_results={max_results}")

    rows = []
    next_page_token = None
    
    try:
        while len(rows) < max_results:
            params = {
                "query": query,
                "key": api_key
            }
            if next_page_token:
                params["pagetoken"] = next_page_token
                time.sleep(2) # Required by Google before using a page token

            response = requests.get(
                "https://maps.googleapis.com/maps/api/place/textsearch/json",
                params=params,
                timeout=20
            )
            data = response.json()
            
            if data.get("status") != "OK":
                print(f"[Maps API] ❌ API Error: {data.get('status')} - {data.get('error_message', 'No details')}")
                break

            results = data.get("results", [])
            for place in results:
                if len(rows) >= max_results:
                    break
                
                # Fetch more details for website (if not in textsearch)
                place_id = place.get("place_id")
                website = "N/A"
                email = "N/A"
                
                if place_id:
                    detail_res = requests.get(
                        "https://maps.googleapis.com/maps/api/place/details/json",
                        params={"place_id": place_id, "fields": "website", "key": api_key},
                        timeout=10
                    ).json()
                    website = detail_res.get("result", {}).get("website", "N/A")
                
                if website != "N/A":
                    _, raw = fetch_page(website)
                    email = extract_emails(raw)

                rows.append({
                    "Business Name": place.get("name", "N/A"),
                    "Phone": place.get("formatted_phone_number") or place.get("international_phone_number") or "N/A",
                    "Email": email,
                    "Website": website,
                    "Address": place.get("formatted_address", "N/A"),
                    "Rating": place.get("rating", "N/A")
                })
                print(f"  ✓ {place.get('name')} | {rows[-1]['Phone']} | {email}")

            next_page_token = data.get("next_page_token")
            if not next_page_token:
                break
                
        df = pd.DataFrame(rows)
        return df.drop_duplicates(subset=["Business Name"]) if not df.empty else df
    except Exception as e:
        print(f"[Maps API] ❌ Exception: {e}")
        return pd.DataFrame()

def scrape_google_maps(keyword, location, category, max_results=20):
    query  = " ".join(filter(None, [keyword, category, location]))
    url    = f"https://www.google.com/maps/search/{query.replace(' ', '+')}"
    driver = build_driver()
    rows   = []

    try:
        driver.get(url)
        try:
            WebDriverWait(driver, 20).until(
                EC.presence_of_element_located((By.XPATH, '//div[@role="feed"]'))
            )
        except Exception:
            print("[Maps] ⚠ Timeout waiting for results feed. It might be a slow connection or no results found.")
            if "detected unusual traffic" in driver.page_source.lower():
                print("[Maps] ⚠ CAPTCHA detected. Try again later.")
                return pd.DataFrame()

        feed_els = driver.find_elements(By.XPATH, '//div[@role="feed"]')
        if not feed_els:
            print("[Maps] ⚠ No results feed found.")
            return pd.DataFrame()
        
        feed = feed_els[0]
        seen, hrefs = set(), []

        for _ in range(max_results + 10):
            if len(hrefs) >= max_results:
                break
            driver.execute_script("arguments[0].scrollTop += 1500", feed)
            time.sleep(1.5)
            for el in driver.find_elements(By.XPATH, '//div[@role="feed"]//a[contains(@href,"/maps/place/")]'):
                h = el.get_attribute("href")
                if h and h not in seen:
                    seen.add(h); hrefs.append(h)

        print(f"[Maps] {len(hrefs)} listings found, processing {min(len(hrefs), max_results)}")

        for idx, href in enumerate(hrefs[:max_results]):
            # Mimic human behavior: occasional long break (e.g., every 5 results)
            if idx > 0 and idx % 5 == 0:
                break_time = random.uniform(15, 30)
                print(f"[Maps] ☕ Taking a {break_time:.1f}s human-like break...")
                time.sleep(break_time)
            
            # Randomized delay between result items
            item_delay = random.uniform(3, 7)
            time.sleep(item_delay)

            try:
                driver.get(href)
                WebDriverWait(driver, 12).until(
                    EC.presence_of_element_located((By.TAG_NAME, "h1"))
                )
                time.sleep(1.2)
                soup = BeautifulSoup(driver.page_source, "html.parser")

                name   = (soup.find("h1") or {}).get_text(strip=True) or "N/A"
                pb     = soup.find("button", attrs={"aria-label": re.compile(r"^Phone:", re.I)})
                phone  = pb["aria-label"].replace("Phone:", "").strip() if pb else extract_phone(soup)
                wa     = soup.find("a", attrs={"aria-label": re.compile(r"website", re.I), "href": True})
                web    = wa["href"] if wa else "N/A"
                if web == "N/A":
                    for a in soup.find_all("a", href=True):
                        h = a["href"]
                        if h.startswith("http") and "google" not in h:
                            web = h; break

                email = "N/A"
                if web != "N/A":
                    _, raw = fetch_page(web)
                    email  = extract_emails(raw)

                if name != "N/A":
                    rows.append({"Business Name": name, "Phone": phone, "Email": email, "Website": web})
                    print(f"  ✓ {name} | {phone} | {email}")
            except Exception as e:
                print(f"  ✗ {e}")

        df = pd.DataFrame(rows)
        return df.drop_duplicates(subset=["Business Name"]) if not df.empty else df
    finally:
        driver.quit()

# ─────────────────────────────────────────────
#  MODE 2 — GOOGLE SEARCH (Selenium)  ← FIXED
# ─────────────────────────────────────────────

def scrape_google_search(query, tags=None, num_pages=2, scrape_social=False, selected_platforms=None):
    """
    KEY FIX: Instead of relying on Google's unstable CSS classes (div.g etc.),
    we find every <a> that directly contains an <h3> — this is Google's universal
    pattern for organic result links and works regardless of class name changes.
    We also use a fresh page load with Accept-Language header to avoid consent pages.
    """
    tag_list   = [t.strip() for t in (tags or []) if t.strip()]
    full_query = query + (" " + " ".join(f'"{t}"' for t in tag_list) if tag_list else "")

    print(f"[Search] Query: {full_query!r} | pages={num_pages} | social={scrape_social}")

    driver  = build_driver()
    results = []
    visited = set()

    try:
        for page in range(num_pages):
            # Mimic human behavior: occasional long break (e.g., every 3 pages)
            if page > 0 and page % 3 == 0:
                break_time = random.uniform(30, 60)
                print(f"[Search] ☕ Taking a {break_time:.1f}s human-like break...")
                time.sleep(break_time)
            elif page > 0:
                # Randomized delay between pages
                page_delay = random.uniform(5, 12)
                print(f"[Search] ⏳ Waiting {page_delay:.1f}s before next page...")
                time.sleep(page_delay)

            start = page * 10
            url   = (
                f"https://www.google.com/search"
                f"?q={full_query.replace(' ', '+')}"
                f"&start={start}&hl=en&gl=us&num=10"
            )
            driver.get(url)

            # Dismiss consent pages (EU/India pop-ups)
            try:
                btn = WebDriverWait(driver, 5).until(
                    EC.element_to_be_clickable((By.XPATH,
                        '//button[contains(.,"Accept") or contains(.,"I agree") or contains(.,"Reject all") or contains(.,"Agree")]'
                    ))
                )
                btn.click()
                time.sleep(1)
            except Exception:
                pass

            # Wait for search results container, but don't crash if it's missing (might be a different layout or CAPTCHA)
            try:
                WebDriverWait(driver, 10).until(
                    EC.presence_of_element_located((By.ID, "search"))
                )
            except Exception:
                # If #search is missing, check for CAPTCHA
                if "detected unusual traffic" in driver.page_source.lower() or "not a robot" in driver.page_source.lower():
                    print(f"[Search] ⚠ CAPTCHA detected on page {page+1}. Try again later or use a proxy.")
                    break
                print(f"[Search] ⚠ Timeout waiting for #search on page {page+1}. Attempting to parse anyway...")

            time.sleep(1)

            soup   = BeautifulSoup(driver.page_source, "html.parser")
            blocks = []

            # ── Robust selector: any <a href> that directly wraps an <h3> ──
            for a in soup.find_all("a", href=True):
                h3 = a.find("h3")
                if not h3:
                    continue
                href = a["href"]
                if (
                    href.startswith("http")
                    and "google.com" not in href
                    and "goo.gl"     not in href
                    and href not in visited
                ):
                    blocks.append({"url": href, "title": h3.get_text(strip=True), "anchor": a})

            print(f"[Search] Page {page+1}: {len(blocks)} organic results")

            for item in blocks:
                # Randomized delay between result items (mimics reading results)
                item_delay = random.uniform(2, 5)
                time.sleep(item_delay)

                site_url = item["url"]
                if site_url in visited:
                    continue
                visited.add(site_url)

                # Snippet: walk up the DOM from the anchor to find description text
                snippet    = "N/A"
                container  = item["anchor"]
                for _ in range(6):          # walk up at most 6 levels
                    container = container.parent
                    if not container:
                        break
                    for sel in ["[data-sncf]", ".VwiC3b", ".aCOpRe", ".Uroaid", ".st"]:
                        el = container.select_one(sel)
                        if el and el.get_text(strip=True):
                            snippet = el.get_text(strip=True)
                            break
                    if snippet != "N/A":
                        break

                print(f"  → {site_url}")
                contacts = extract_all_contacts(
                    site_url, scrape_social=scrape_social,
                    driver=driver if scrape_social else None,
                    selected_platforms=selected_platforms
                )

                # Tag matching
                tags_col = ""
                if tag_list:
                    soup2, raw2 = fetch_page(site_url)
                    text2       = soup2.get_text(separator=' ').lower() if soup2 else ""
                    matched     = [t for t in tag_list if t.lower() in text2]
                    tags_col    = ", ".join(matched) if matched else "N/A"

                row = {
                    "Title":   item["title"],
                    "Website": site_url,
                    "Phone":   contacts.get("phone", "N/A"),
                    "Email":   contacts.get("email", "N/A"),
                    "Snippet": snippet,
                }
                if tag_list:
                    row["Tags Matched"] = tags_col
                for k, v in contacts.items():
                    if k not in ("email", "phone"):
                        row[k] = v

                results.append(row)
                print(f"  ✓ {item['title'][:50]} | {row['Phone']} | {row['Email']}")

        df = pd.DataFrame(results)
        return df.drop_duplicates(subset=["Website"]) if not df.empty else df
    finally:
        driver.quit()

# ─────────────────────────────────────────────
#  MODE 3 — GOOGLE SEARCH API (SerpApi)
# ─────────────────────────────────────────────

def scrape_google_search_api(query, tags=None, num_pages=1, scrape_social=False, selected_platforms=None):
    """
    Uses SerpApi for robust Google Search without CAPTCHAs.
    Requires SERP_API_KEY to be set in admin settings.
    """
    api_key = get_setting("serp_api_key", "")
    if not api_key:
        print("[SerpApi] ❌ Error: No API key found in settings.")
        return pd.DataFrame()

    tag_list   = [t.strip() for t in (tags or []) if t.strip()]
    full_query = query + (" " + " ".join(f'"{t}"' for t in tag_list) if tag_list else "")
    
    print(f"[SerpApi] Query: {full_query!r} | pages={num_pages} | social={scrape_social}")

    results = []
    visited = set()
    
    # We might need a driver for social scraping if requested
    driver = None
    if scrape_social:
        driver = build_driver()

    try:
        for page in range(num_pages):
            params = {
                "q": full_query,
                "engine": "google",
                "api_key": api_key,
                "start": page * 10,
                "num": 10
            }
            
            try:
                response = requests.get("https://serpapi.com/search", params=params, timeout=30)
                response.raise_for_status()
                data = response.json()
            except Exception as e:
                print(f"[SerpApi] ❌ Request failed: {e}")
                break

            organic_results = data.get("organic_results", [])
            print(f"[SerpApi] Page {page+1}: {len(organic_results)} results found")

            for item in organic_results:
                site_url = item.get("link")
                if not site_url or site_url in visited or "google.com" in site_url:
                    continue
                visited.add(site_url)

                title = item.get("title", "N/A")
                snippet = item.get("snippet", "N/A")

                print(f"  → {site_url}")
                contacts = extract_all_contacts(
                    site_url, scrape_social=scrape_social,
                    driver=driver if scrape_social else None,
                    selected_platforms=selected_platforms
                )

                # Tag matching
                tags_col = ""
                if tag_list:
                    soup2, raw2 = fetch_page(site_url)
                    text2       = soup2.get_text(separator=' ').lower() if soup2 else ""
                    matched     = [t for t in tag_list if t.lower() in text2]
                    tags_col    = ", ".join(matched) if matched else "N/A"

                row = {
                    "Title":   title,
                    "Website": site_url,
                    "Phone":   contacts.get("phone", "N/A"),
                    "Email":   contacts.get("email", "N/A"),
                    "Snippet": snippet,
                }
                if tag_list:
                    row["Tags Matched"] = tags_col
                for k, v in contacts.items():
                    if k not in ("email", "phone"):
                        row[k] = v

                results.append(row)
                print(f"  ✓ {title[:50]} | {row['Phone']} | {row['Email']}")

        df = pd.DataFrame(results)
        return df.drop_duplicates(subset=["Website"]) if not df.empty else df
    finally:
        if driver:
            driver.quit()

# ─────────────────────────────────────────────
#  FLASK ROUTES
# ─────────────────────────────────────────────

@app.route("/")
@login_required
def index():
    user = refresh_session_user()
    if not user or not user.get("is_active", 1):
        session.clear()
        return redirect(url_for("auth.login"))
    
    # Check scraper permission
    if user.get("role") != "admin" and not user.get("perm_scraper"):
        # Redirect to first available tab
        if user.get("perm_leads"): return redirect(url_for("dashboard"))
        
        # Admin tabs logic
        if user.get("role") == "manager":
            if user.get("perm_users"): return redirect(url_for("admin_panel", _anchor="dashboard"))
            if user.get("perm_templates"): return redirect(url_for("admin_panel", _anchor="templates"))
            if user.get("perm_campaigns"): return redirect(url_for("admin_panel", _anchor="campaigns"))
            if user.get("perm_company"): return redirect(url_for("admin_panel", _anchor="company"))
            if user.get("perm_email"): return redirect(url_for("admin_panel", _anchor="email"))
        
        return "Access denied. Please contact admin."

    maps_api_key = get_setting("google_maps_api_key", "")
    maps_search_mode = get_setting("maps_search_mode", "browser")
    return render_template(
        "index.html",
        user_name=session.get("user_name"),
        user_role=session.get("user_role"),
        has_maps_api_key=bool(maps_api_key),
        maps_requires_api=maps_search_mode == "api",
        active_page="scraper",
        perms=session.get("perms")
    )


@app.route("/dashboard")
@login_required
def dashboard():
    user = refresh_session_user()
    if not user or not user.get("is_active", 1):
        session.clear()
        return redirect(url_for("auth.login"))
        
    if user.get("role") != "admin" and not user.get("perm_leads"):
        return redirect(url_for("index"))

    leads = fetch_all_leads(user)
    return render_template(
        "dashboard.html",
        leads=leads,
        user_name=session.get("user_name"),
        user_role=session.get("user_role"),
        active_page="leads",
        perms=session.get("perms")
    )


@app.route("/admin")
@login_required
def admin_panel():
    user = refresh_session_user()
    if not user or not user.get("is_active", 1):
        session.clear()
        return redirect(url_for("auth.login"))
        
    role = user.get("role")
    perms = session.get("perms", {})
    
    # Check if user has ANY reason to be here
    has_any_admin_perm = any([
        perms.get("templates"), 
        perms.get("campaigns"), 
        perms.get("company"), 
        perms.get("email"), 
        perms.get("users")
    ])

    if role not in ("admin", "manager") and not has_any_admin_perm:
        return redirect(url_for("index"))

    # Determine default section if dashboard is disabled for user
    admin_section = "dashboard"
    if role != "admin" and not perms.get("users"):
        if perms.get("templates"): admin_section = "templates"
        elif perms.get("campaigns"): admin_section = "campaigns"
        elif perms.get("company"): admin_section = "company"
        elif perms.get("email"): admin_section = "email"
        else:
            return redirect(url_for("index"))

    users = fetch_users() if role in ("admin", "manager") or perms.get("users") else []
    leads = fetch_all_leads(user)
    admin_count = sum(1 for u in users if u.get("role") == "admin")
    standard_count = sum(1 for u in users if u.get("role") != "admin")
    lead_count = len(leads)
    email_leads = [
        {"id": lead["id"], "business_name": lead.get("business_name") or "", "email": lead.get("email") or ""}
        for lead in leads
        if lead.get("email") and lead.get("email") != "N/A" and "@" in str(lead.get("email"))
    ]
    return render_template(
        "admin.html",
        users=users,
        leads=leads,
        admin_count=admin_count,
        standard_count=standard_count,
        lead_count=lead_count,
        current_user_id=session.get("user_id"),
        user_name=session.get("user_name"),
        user_role=session.get("user_role"),
        active_page="admin",
        admin_section=admin_section,
        google_maps_api_key=get_setting("google_maps_api_key", "") if role == "admin" else "",
        maps_search_mode=get_setting("maps_search_mode", "browser") if role == "admin" else "browser",
        serp_api_key=get_setting("serp_api_key", "") if role == "admin" else "",
        google_search_mode=get_setting("google_search_mode", "browser") if role == "admin" else "browser",
        email_templates=get_email_templates(),
        campaigns=get_campaigns(),
        company_details=get_company_details(),
        email_leads_json=json.dumps(email_leads),
        perms=session.get("perms")
    )


@app.route("/scrape", methods=["POST"])
@login_required
@permission_required("scraper")
def run_scrape():
    data  = request.json
    mode  = data.get("mode", "maps")
    user = refresh_session_user()
    if not user or not user.get("is_active", 1):
        return jsonify({"status": "error", "message": "Your account is blocked."}), 403

    if mode == "maps":
        search_mode = get_setting("maps_search_mode", "browser")
        if search_mode == "api":
            if not get_setting("google_maps_api_key", ""):
                return jsonify({"status": "error", "message": "Admin must add a Google Maps API key."}), 400
            df = scrape_google_maps_api(
                data.get("keyword", ""),
                data.get("location", ""),
                data.get("category", ""),
                max_results=max(1, int(data.get("max_results", 20))),
            )
        else:
            df = scrape_google_maps(
                data.get("keyword", ""),
                data.get("location", ""),
                data.get("category", ""),
                max_results=max(1, int(data.get("max_results", 20))),
            )
    else:
        q = data.get("search_query", "").strip()
        if not q:
            return jsonify({"status": "no_data"})
            
        search_mode = get_setting("google_search_mode", "browser")
        if search_mode == "api":
            df = scrape_google_search_api(
                q,
                tags               = [t for t in data.get("tags", []) if t.strip()],
                num_pages          = max(1, min(int(data.get("pages", 2)), 10)),
                scrape_social      = data.get("scrape_social", False),
                selected_platforms = data.get("selected_platforms", [])
            )
        else:
            df = scrape_google_search(
                q,
                tags               = [t for t in data.get("tags", []) if t.strip()],
                num_pages          = max(1, min(int(data.get("pages", 2)), 10)),
                scrape_social      = data.get("scrape_social", False),
                selected_platforms = data.get("selected_platforms", [])
            )

    if df is None or df.empty:
        return jsonify({"status": "no_data"})

    saved = save_to_db(df.to_dict("records"), mode, user_id=session.get("user_id"))
    if saved == 0:
        return jsonify({
            "status": "error",
            "message": "Scraping finished but no leads had a phone number or email to save."
        })
    return jsonify({"status": "success", "count": saved})


@app.route("/api/leads")
@login_required
def api_leads():
    user = refresh_session_user()
    rows = fetch_all_leads(user)
    # make datetime serialisable
    for r in rows:
        if r.get("created_at"):
            r["created_at"] = str(r["created_at"])
    return jsonify(rows)


@app.route("/api/leads/<int:lead_id>", methods=["DELETE"])
@login_required
def delete_lead(lead_id):
    if session.get("user_role") != "admin":
        return jsonify({"status": "error", "message": "Admin access required."}), 403
    db = None
    try:
        db  = get_db()
        cur = db.cursor()
        cur.execute("DELETE FROM leads WHERE id = %s", (lead_id,))
        db.commit()
        cur.close()
        return jsonify({"status": "ok"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})
    finally:
        if db: release_db(db)


@app.route("/api/leads/bulk-delete", methods=["DELETE"])
@login_required
def bulk_delete_leads():
    if session.get("user_role") != "admin":
        return jsonify({"status": "error", "message": "Admin access required."}), 403
    data = request.get_json(silent=True) or {}
    lead_ids = data.get("ids", [])
    lead_ids = [int(i) for i in lead_ids if str(i).isdigit()]
    if not lead_ids:
        return jsonify({"status": "error", "message": "Select at least one lead."}), 400
    db = None
    try:
        db = get_db()
        cur = db.cursor()
        placeholders = ",".join(["%s"] * len(lead_ids))
        cur.execute(f"DELETE FROM leads WHERE id IN ({placeholders})", tuple(lead_ids))
        deleted = cur.rowcount
        db.commit()
        cur.close()
        return jsonify({"status": "ok", "deleted": deleted})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})
    finally:
        if db: release_db(db)


@app.route("/admin/users", methods=["POST"])
@manager_required
def admin_create_user():
    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    role = request.form.get("role", "contributor")
    
    # Manager can only create Manager and Contributor
    if session.get("user_role") == "manager" and role == "admin":
        role = "contributor"
        
    perms = {
        "perm_scraper": "perm_scraper" in request.form,
        "perm_leads": "perm_leads" in request.form,
        "perm_templates": "perm_templates" in request.form,
        "perm_campaigns": "perm_campaigns" in request.form,
        "perm_company": "perm_company" in request.form,
        "perm_email": "perm_email" in request.form,
        "perm_users": "perm_users" in request.form,
    }
    
    if full_name and is_valid_email(email) and len(password) >= 6:
        create_user(full_name, email, password, role, perms)
    return redirect(url_for("admin_panel", _anchor="users"))


@app.route("/admin/users/<int:user_id>/update", methods=["POST"])
@manager_required
def admin_update_user(user_id):
    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    role = request.form.get("role", "contributor")
    
    # Get target user to check role
    db = None
    target_user = None
    try:
        db = get_db()
        cur = db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT role FROM users WHERE id = %s", (user_id,))
        target_user = cur.fetchone()
        cur.close()
    finally:
        if db: release_db(db)
        
    if not target_user:
        return redirect(url_for("admin_panel", _anchor="users"))

    # Manager cannot update Admin
    if session.get("user_role") == "manager" and target_user["role"] == "admin":
        return redirect(url_for("admin_panel", _anchor="users"))
    
    # Manager cannot promote to Admin
    if session.get("user_role") == "manager" and role == "admin":
        role = target_user["role"]

    is_active = "is_active" in request.form
    can_view_all_leads = "can_view_all_leads" in request.form
    password = request.form.get("password", "")
    
    # Permissions
    perms_to_save = {
        "perm_scraper": "perm_scraper" in request.form,
        "perm_leads": "perm_leads" in request.form,
        "perm_templates": "perm_templates" in request.form,
        "perm_campaigns": "perm_campaigns" in request.form,
        "perm_company": "perm_company" in request.form,
        "perm_email": "perm_email" in request.form,
        "perm_users": "perm_users" in request.form,
    }

    if user_id == session.get("user_id"):
        is_active = True
        
    if not full_name or not is_valid_email(email):
        flash("Invalid name or email.", "error")
        return redirect(url_for("admin_panel", _anchor="users"))
        
    db = None
    try:
        db = get_db()
        cur = db.cursor()
        if password:
            cur.execute(
                """UPDATE users SET full_name=%s, email=%s, role=%s, is_active=%s, 
                   can_view_all_leads=%s, password=%s,
                   perm_scraper=%s, perm_leads=%s, perm_templates=%s, 
                   perm_campaigns=%s, perm_company=%s, perm_email=%s, perm_users=%s
                   WHERE id=%s""",
                (full_name, email, role, is_active, can_view_all_leads, hash_password(password), 
                 perms_to_save["perm_scraper"], perms_to_save["perm_leads"], perms_to_save["perm_templates"], 
                 perms_to_save["perm_campaigns"], perms_to_save["perm_company"], perms_to_save["perm_email"], perms_to_save["perm_users"], user_id),
            )
        else:
            cur.execute(
                """UPDATE users SET full_name=%s, email=%s, role=%s, is_active=%s, 
                   can_view_all_leads=%s,
                   perm_scraper=%s, perm_leads=%s, perm_templates=%s, 
                   perm_campaigns=%s, perm_company=%s, perm_email=%s, perm_users=%s
                   WHERE id=%s""",
                (full_name, email, role, is_active, can_view_all_leads, 
                 perms_to_save["perm_scraper"], perms_to_save["perm_leads"], perms_to_save["perm_templates"], 
                 perms_to_save["perm_campaigns"], perms_to_save["perm_company"], perms_to_save["perm_email"], perms_to_save["perm_users"], user_id),
            )
        db.commit()
        cur.close()
        flash(f"User '{full_name}' updated successfully.", "success")
    except Exception as e:
        flash(f"Error updating user: {str(e)}", "error")
        print(f"[DB] admin_update_user error: {e}")
    finally:
        if db: release_db(db)
        
    if user_id == session.get("user_id"):
        refresh_session_user()
    return redirect(url_for("admin_panel", _anchor="users"))


@app.route("/admin/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def admin_delete_user(user_id):
    if user_id != session.get("user_id"):
        db = None
        try:
            db = get_db()
            cur = db.cursor()
            cur.execute("UPDATE leads SET scraped_by_user_id = NULL WHERE scraped_by_user_id = %s", (user_id,))
            cur.execute("DELETE FROM users WHERE id = %s", (user_id,))
            db.commit()
            cur.close()
        finally:
            if db: release_db(db)
    return redirect(url_for("admin_panel", _anchor="users"))


@app.route("/admin/users/bulk-delete", methods=["POST"])
@admin_required
def admin_bulk_delete_users():
    user_ids = request.form.getlist("user_ids")
    user_ids = [int(i) for i in user_ids if str(i).isdigit()]
    user_ids = [i for i in user_ids if i != session.get("user_id")]
    if user_ids:
        db = None
        try:
            db = get_db()
            cur = db.cursor()
            placeholders = ",".join(["%s"] * len(user_ids))
            cur.execute(f"UPDATE leads SET scraped_by_user_id = NULL WHERE scraped_by_user_id IN ({placeholders})", tuple(user_ids))
            cur.execute(f"DELETE FROM users WHERE id IN ({placeholders})", tuple(user_ids))
            db.commit()
            cur.close()
        finally:
            if db: release_db(db)
    return redirect(url_for("admin_panel", _anchor="users"))


@app.route("/admin/company", methods=["POST"])
@admin_required
def admin_company():
    details = {
        "company_name": request.form.get("company_name", "").strip(),
        "sender_name": request.form.get("sender_name", "").strip(),
        "company_email": request.form.get("company_email", "").strip(),
        "company_phone": request.form.get("company_phone", "").strip(),
        "company_description": request.form.get("company_description", "").strip(),
        "company_services": request.form.get("company_services", "").strip(),
        "company_location": request.form.get("company_location", "").strip(),
        "company_website": request.form.get("company_website", "").strip(),
    }
    set_json_setting("company_details", details)
    return redirect(url_for("admin_panel", _anchor="company"))


@app.route("/admin/templates", methods=["POST"])
@admin_required
def admin_create_template():
    templates = get_email_templates()
    templates.append({
        "id": make_id("template"),
        "name": request.form.get("name", "Untitled Template").strip() or "Untitled Template",
        "mail_type": request.form.get("mail_type", "General").strip() or "General",
        "subject": request.form.get("subject", "").strip(),
        "body": request.form.get("body", "").strip(),
    })
    set_json_setting("email_templates", templates)
    return redirect(url_for("admin_panel", _anchor="templates"))





@app.route("/admin/templates/ai-generate", methods=["POST"])
@admin_required
def admin_generate_template():
    mail_type = request.form.get("mail_type", "").strip()
    goal = request.form.get("goal", "").strip()
    company = get_company_details()
    templates = get_email_templates()
    templates.append(generate_ai_email_template(mail_type, goal, company))
    set_json_setting("email_templates", templates)
    return redirect(url_for("admin_panel", _anchor="templates"))


@app.route("/admin/templates/<template_id>/delete", methods=["POST"])
@admin_required
def admin_delete_template(template_id):
    templates = [t for t in get_email_templates() if t.get("id") != template_id]
    set_json_setting("email_templates", templates or DEFAULT_EMAIL_TEMPLATES)
    return redirect(url_for("admin_panel", _anchor="templates"))


@app.route("/admin/templates/<template_id>/edit", methods=["POST"])
@admin_required
def admin_edit_template(template_id):
    templates = get_email_templates()
    for t in templates:
        if t.get("id") == template_id:
            t["name"] = request.form.get("name", "Untitled Template").strip() or "Untitled Template"
            t["mail_type"] = request.form.get("mail_type", "General").strip() or "General"
            t["subject"] = request.form.get("subject", "").strip()
            t["body"] = request.form.get("body", "").strip()
            break
    set_json_setting("email_templates", templates)
    return redirect(url_for("admin_panel", _anchor="templates"))


@app.route("/admin/campaigns", methods=["POST"])
@admin_required
def admin_create_campaign():
    campaigns = get_campaigns()
    campaigns.append({
        "id": make_id("campaign"),
        "title": request.form.get("title", "").strip(),
        "details": request.form.get("details", "").strip(),
        "cta": request.form.get("cta", "").strip(),
    })
    set_json_setting("email_campaigns", campaigns)
    return redirect(url_for("admin_panel", _anchor="campaigns"))


@app.route("/admin/campaigns/<campaign_id>/delete", methods=["POST"])
@admin_required
def admin_delete_campaign(campaign_id):
    campaigns = [c for c in get_campaigns() if c.get("id") != campaign_id]
    set_json_setting("email_campaigns", campaigns)
    return redirect(url_for("admin_panel", _anchor="campaigns"))


@app.route("/admin/campaigns/<campaign_id>/edit", methods=["POST"])
@admin_required
def admin_edit_campaign(campaign_id):
    campaigns = get_campaigns()
    for c in campaigns:
        if c.get("id") == campaign_id:
            c["title"] = request.form.get("title", "").strip()
            c["details"] = request.form.get("details", "").strip()
            c["cta"] = request.form.get("cta", "").strip()
            break
    set_json_setting("email_campaigns", campaigns)
    return redirect(url_for("admin_panel", _anchor="campaigns"))


@app.route("/admin/settings", methods=["POST"])
@admin_required
def admin_settings():
    maps_search_mode = request.form.get("maps_search_mode", "browser")
    if maps_search_mode not in ("browser", "api"):
        maps_search_mode = "browser"
    
    google_search_mode = request.form.get("google_search_mode", "browser")
    if google_search_mode not in ("browser", "api"):
        google_search_mode = "browser"

    set_setting("google_maps_api_key", request.form.get("google_maps_api_key", "").strip())
    set_setting("maps_search_mode", maps_search_mode)
    set_setting("serp_api_key", request.form.get("serp_api_key", "").strip())
    set_setting("google_search_mode", google_search_mode)
    
    return redirect(url_for("admin_panel", _anchor="dashboard"))


# Initialize tables
try:
    init_users_table()
    init_app_tables()
except Exception as e:
    print(f"[INIT] Database initialization error: {e}")

if __name__ == "__main__":
    app.run(debug=True)
