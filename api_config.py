import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Supabase Configuration
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

# Brevo SMTP Configuration
BREVO_SMTP_HOST = os.getenv("BREVO_SMTP_HOST", "smtp-relay.brevo.com")
BREVO_SMTP_PORT = int(os.getenv("BREVO_SMTP_PORT", 587))
BREVO_TRANSACTIONAL_EMAIL_URL = os.getenv("BREVO_TRANSACTIONAL_EMAIL_URL", "https://api.brevo.com/v3/smtp/email")

# Brevo API Credentials
BREVO_API_KEY = os.getenv("BREVO_API_KEY")
BREVO_SENDER_EMAIL = os.getenv("BREVO_SENDER_EMAIL")
BREVO_SMTP_LOGIN = os.getenv("BREVO_SMTP_LOGIN")
BREVO_SMTP_KEY = os.getenv("BREVO_SMTP_KEY")

# AI Configuration
AI_API_KEY = os.getenv("AI_API_KEY")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", AI_API_KEY)
AI_TEMPLATE_MODEL = os.getenv("AI_TEMPLATE_MODEL", "deepseek-v4-flash-free")
AI_API_BASE_URL = os.getenv("AI_API_BASE_URL", "https://opencode.ai/zen/v1")

# Database Configuration (for direct Postgres access)
DATABASE_URL = os.getenv("DATABASE_URL")

import psycopg2.pool

db_pool = None

def get_db_pool():
    global db_pool
    if db_pool is None:
        if not DATABASE_URL:
            raise Exception("DATABASE_URL not found in .env file.")
        db_pool = psycopg2.pool.ThreadedConnectionPool(1, 20, DATABASE_URL)
    return db_pool

def get_db_conn():
    return get_db_pool().getconn()

def release_db_conn(conn):
    if db_pool:
        db_pool.putconn(conn)
