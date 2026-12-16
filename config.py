# config.py
# System configuration and environment loading

import os
from pathlib import Path
from dotenv import load_dotenv

_BASE_DIR = Path(__file__).resolve().parent
load_dotenv(_BASE_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/relief_db")

# Real authentication is enabled by default; set DEV_BYPASS_LOGIN=true only for explicit local bypass.
DEV_BYPASS_LOGIN = os.getenv("DEV_BYPASS_LOGIN", "false").lower() in ("true", "1", "yes")
DEV_FAKE_ROLE = os.getenv("DEV_FAKE_ROLE", "admin")
DEV_FAKE_CAMP_ID = int(os.getenv("DEV_FAKE_CAMP_ID", "1")) if os.getenv("DEV_FAKE_CAMP_ID") else 1
DEV_FAKE_HUB_ID = int(os.getenv("DEV_FAKE_HUB_ID", "1")) if os.getenv("DEV_FAKE_HUB_ID") else 1

SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key-relief-coordination-2026")
SESSION_MAX_AGE_SECONDS = int(os.getenv("SESSION_MAX_AGE_SECONDS", "28800"))
QR_TOKEN_MAX_AGE_SECONDS = 7 * 24 * 3600

# Placeholder pending DDMA confirmation (also defined as defaults in priority_engine)
SAW_WEIGHTS = {
    "people": 0.25,
    "vulnerable": 0.20,
    "damage": 0.15,
    "access": 0.10,
    "time": 0.15,
    "escalation": 0.15,
}
TIME_CAP_HOURS = 72.0

# Operational rule defaults
PLEDGE_EXPIRY_HOURS = int(os.getenv("PLEDGE_EXPIRY_HOURS", "24"))
INACTIVITY_THRESHOLD_DAYS = int(os.getenv("INACTIVITY_THRESHOLD_DAYS", "2"))
SAFE_PERISHABLE_MIN_DAYS = int(os.getenv("SAFE_PERISHABLE_MIN_DAYS", "2"))
OTP_EXPIRY_MINUTES = int(os.getenv("OTP_EXPIRY_MINUTES", "15"))
OTP_MAX_ATTEMPTS = int(os.getenv("OTP_MAX_ATTEMPTS", "5"))

# Optional free SMTP configuration (falls back to in-app/console display when unset)
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", "noreply@relief-kerala.local")
