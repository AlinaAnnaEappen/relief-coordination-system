# HTTPS & Deployment Setup

## Production Checklist

Before running DisasterReliefMVP in production or on a public HTTPS endpoint, verify every item below:

- **`APP_ENV=production`**: Enables strict startup validation in [`config.py`](../config.py).
- **`SECRET_KEY`**: Set a unique, high-entropy secret key (never leave blank or use the built-in development default). Generate one with:
  ```bash
  python -c "import secrets; print(secrets.token_urlsafe(48))"
  ```
- **`DEV_BYPASS_LOGIN=false`**: Keep login bypass disabled (`false`) so all routes enforce signed session cookies and role checks.
- **No seeded demo passwords**: Do not keep default accounts or demo passwords from `seed/seed_users.py` active in production; rotate all admin credentials and provision staff via OTP invites (`/admin/users`).
