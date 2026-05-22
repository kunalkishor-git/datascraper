import re
import hashlib
import psycopg2
import psycopg2.extras
from flask import Blueprint, render_template, request, redirect, url_for, session, flash
import os
from api_config import DATABASE_URL, get_db_conn as get_db, release_db_conn as release_db

auth = Blueprint("auth", __name__)

# ─────────────────────────────────────────────
#  DB HELPER
# ─────────────────────────────────────────────

def init_users_table():
    """Creates and upgrades the users/settings tables if they don't exist."""
    db = None
    try:
        db  = get_db()
        cur = db.cursor()
        
        # Check if user_role type exists
        cur.execute("SELECT 1 FROM pg_type WHERE typname = 'user_role'")
        if not cur.fetchone():
            cur.execute("CREATE TYPE user_role AS ENUM ('admin', 'manager', 'contributor')")
            
        # Check if user_status type exists
        cur.execute("SELECT 1 FROM pg_type WHERE typname = 'user_status'")
        if not cur.fetchone():
            cur.execute("CREATE TYPE user_status AS ENUM ('active', 'blocked')")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
              id         SERIAL       PRIMARY KEY,
              full_name  VARCHAR(150) NOT NULL,
              email      VARCHAR(150) NOT NULL UNIQUE,
              password   VARCHAR(64)  NOT NULL,
              role       user_role    NOT NULL DEFAULT 'contributor',
              is_active  BOOLEAN      NOT NULL DEFAULT TRUE,
              can_view_all_leads BOOLEAN NOT NULL DEFAULT TRUE,
              can_use_maps_api BOOLEAN NOT NULL DEFAULT FALSE,
              status     user_status  NOT NULL DEFAULT 'active',
              perm_scraper BOOLEAN DEFAULT FALSE,
              perm_leads BOOLEAN DEFAULT FALSE,
              perm_templates BOOLEAN DEFAULT FALSE,
              perm_campaigns BOOLEAN DEFAULT FALSE,
              perm_company BOOLEAN DEFAULT FALSE,
              perm_email BOOLEAN DEFAULT FALSE,
              perm_users BOOLEAN DEFAULT FALSE,
              created_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
        """)
        
        cur.execute("""
            CREATE TABLE IF NOT EXISTS app_settings (
              setting_key VARCHAR(100) PRIMARY KEY,
              setting_value TEXT DEFAULT NULL
            );
        """)
        
        cur.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'")
        has_admin = cur.fetchone()[0] > 0
        if not has_admin:
            cur.execute("UPDATE users SET role = 'admin', can_use_maps_api = TRUE, perm_scraper = TRUE, perm_leads = TRUE, perm_templates = TRUE, perm_campaigns = TRUE, perm_company = TRUE, perm_email = TRUE, perm_users = TRUE WHERE id = (SELECT id FROM users ORDER BY id ASC LIMIT 1)")
        db.commit()
        cur.close()
    except Exception as e:
        print(f"[Auth] init_users_table error: {e}")
    finally:
        if db: release_db(db)

# ─────────────────────────────────────────────
#  HELPERS
# ─────────────────────────────────────────────

def hash_password(password: str) -> str:
    """SHA-256 hash with a fixed app-level salt."""
    salt = "lead_scraper_salt_2026"
    return hashlib.sha256((salt + password).encode()).hexdigest()


def is_valid_email(email: str) -> bool:
    return bool(re.match(r"[^@\s]+@[^@\s]+\.[^@\s]+", email))

def get_user_by_email(email: str):
    db = None
    try:
        db  = get_db()
        cur = db.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT * FROM users WHERE email = %s", (email,))
        user = cur.fetchone()
        cur.close()
        return user
    except Exception as e:
        print(f"[Auth] get_user_by_email error: {e}")
        return None
    finally:
        if db: release_db(db)


def create_user(full_name: str, email: str, password: str, role: str = "contributor", perms: dict = None) -> bool:
    db = None
    try:
        if role not in ('admin', 'manager', 'contributor'):
            role = 'contributor'
        
        # Default permissions if none provided
        if perms is None:
            if role == 'admin':
                perms = {k: True for k in ('perm_scraper', 'perm_leads', 'perm_templates', 'perm_campaigns', 'perm_company', 'perm_email', 'perm_users')}
            elif role == 'manager':
                perms = {
                    'perm_scraper': True, 'perm_leads': True, 'perm_templates': True, 
                    'perm_campaigns': True, 'perm_email': True, 'perm_users': True,
                    'perm_company': True # User said "manager have also option to give permissions of any tab (permissions of any tab , company info )"
                }
            else: # contributor
                perms = {'perm_scraper': True, 'perm_leads': True}
            
        db  = get_db()
        cur = db.cursor()
        cur.execute(
            """INSERT INTO users (full_name, email, password, role, can_use_maps_api, 
               perm_scraper, perm_leads, perm_templates, perm_campaigns, perm_company, perm_email, perm_users) 
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                full_name.strip(), 
                email.strip().lower(), 
                hash_password(password), 
                role, 
                True if role == 'admin' else False,
                perms.get('perm_scraper', False),
                perms.get('perm_leads', False),
                perms.get('perm_templates', False),
                perms.get('perm_campaigns', False),
                perms.get('perm_company', False),
                perms.get('perm_email', False),
                perms.get('perm_users', False)
            )
        )
        db.commit()
        cur.close()
        return True
    except psycopg2.IntegrityError:
        return False   # duplicate email
    except Exception as e:
        print(f"[Auth] create_user error: {e}")
        return False
    finally:
        if db: release_db(db)


# ─────────────────────────────────────────────
#  ROUTES
# ─────────────────────────────────────────────

@auth.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("index"))

    error = None
    if request.method == "POST":
        email    = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            error = "Please fill in all fields."
        elif not is_valid_email(email):
            error = "Enter a valid email address."
        else:
            user = get_user_by_email(email)
            if user and user["password"] == hash_password(password):
                if not user.get("is_active", 1):
                    error = "Your account has been blocked by the admin."
                    return render_template("login.html", error=error)
                
                session["user_id"]    = user["id"]
                session["user_name"]  = user["full_name"]
                session["user_email"] = user["email"]
                session["user_role"]  = user.get("role", "contributor")
                session["can_view_all_leads"] = bool(user.get("can_view_all_leads", 1))
                session["can_use_maps_api"] = bool(user.get("can_use_maps_api", 0))
                
                # Store permissions in session
                session["perms"] = {
                    "scraper": bool(user.get("perm_scraper", False)),
                    "leads": bool(user.get("perm_leads", False)),
                    "templates": bool(user.get("perm_templates", False)),
                    "campaigns": bool(user.get("perm_campaigns", False)),
                    "company": bool(user.get("perm_company", False)),
                    "email": bool(user.get("perm_email", False)),
                    "users": bool(user.get("perm_users", False))
                }
                
                return redirect(url_for("index"))
            else:
                error = "Incorrect email or password."

    return render_template("login.html", error=error)


@auth.route("/signup", methods=["GET", "POST"])
def signup():
    return redirect(url_for("auth.login"))


@auth.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
