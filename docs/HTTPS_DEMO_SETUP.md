# HTTPS Demo Setup Guide (Windows PowerShell)

Follow these steps to run the Kerala Relief Coordination System locally and open it on a phone over HTTPS for a demo.

## 1. Why HTTPS Is Needed

Mobile browsers block camera access (`getUserMedia`) on plain `http://` LAN addresses like `http://192.168.x.x:8000`. The camera only works on:

- An **HTTPS** URL (`https://...`), such as a `cloudflared` quick tunnel, or
- **`http://localhost:8000`** / **`http://127.0.0.1:8000`** on the same laptop.

## 2. Run the App Locally

1. Open Windows PowerShell in the project folder.
2. Start the server using the virtual environment's Python module:
   ```powershell
   .\venv\Scripts\python.exe -m uvicorn main:app --reload
   ```
   > **Note:** Do not run plain `uvicorn` directly — Windows Application Control may block the generated `.exe` shim. Always invoke it through `.\venv\Scripts\python.exe -m uvicorn`.
3. Confirm the server prints that it is running on `http://127.0.0.1:8000`.
4. Leave this PowerShell window open while you demo.

## 3. Expose the App with a `cloudflared` Quick Tunnel

1. Install `cloudflared` (one-time setup):
   ```powershell
   winget install --id Cloudflare.cloudflared
   ```
   Close and reopen PowerShell after installing so `cloudflared` is on your `PATH`.
   *(If `winget` is unavailable, download `cloudflared-windows-amd64.exe` from Cloudflare's official GitHub Releases page.)*
2. Open a **second** PowerShell window (keep the server running in the first).
3. Start a quick tunnel pointing at your local server:
   ```powershell
   cloudflared tunnel --url http://127.0.0.1:8000
   ```
4. Look for the generated URL in the output:
   `https://<random-words>.trycloudflare.com`
5. Copy the **full** `https://...trycloudflare.com` address and open it in your phone's browser (Chrome on Android or Safari on iOS).
6. **When the URL changes:** Every quick tunnel restart creates a brand-new random address.
   - Update any bookmark, QR link, or phone tab to the new URL.
   - Sign in again on the phone (session cookies are scoped to the hostname).
7. Press `Ctrl+C` in the tunnel window when your demo ends to close the public link immediately.

## 4. Localhost Fallback (Laptop Browser Only)

If `cloudflared` is blocked or you have no internet access:

1. Keep the app running in PowerShell (`.\venv\Scripts\python.exe -m uvicorn main:app --reload`).
2. Open `http://localhost:8000/login` in your laptop browser.
3. Most pages (and laptop webcam testing if available) work on `localhost`, but a separate phone cannot reach `localhost` on your laptop.

## 5. Pre-Demo Checklist

1. **Generate a random `SECRET_KEY` in `.env`:**
   ```powershell
   .\venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
   ```
   Paste the output into `SECRET_KEY=` in your local `.env` file. **Never commit `.env`.**
2. **Change the demo password (`test1234`):** Before any phone or non-local tunnel demo, change the seeded password on every demo account you will expose, and confirm `DEV_BYPASS_LOGIN=false` in `.env`.
3. **Production env flag (if supported on your branch):** Set `APP_ENV=production` in `.env` if your branch includes the `SECRET_KEY` startup guard so weak/default keys are rejected.
4. **Optional scheduler switch:** Set `DISABLE_SCHEDULER=1` in `.env` (or in your PowerShell session before starting the server) to keep the 6 AM daily draft scheduler turned off during testing or demos:
   ```powershell
   $env:DISABLE_SCHEDULER = "1"
   ```
5. **First-time DB migration only:** Run migrations safely with:
   ```powershell
   .\venv\Scripts\python.exe migrations/run_migration.py
   ```
   **Never** run `schema.sql` or `reset_db.py` against the real database — both can wipe or reset live data.
6. **Verify the four demo roles and phone flows:**
   - **Admin (`admin`):** Dashboard KPIs/map, approvals, users/invites, and "Run 6 AM Drafts Now".
   - **Camp Officer (`camp_officer`):** Daily camp update, requests/emergency button, supplies coming, and QR delivery scan.
   - **Hub Coordinator (`hub_coordinator`):** Hub cockpit, stock/batches, dispatch allocation, and QR slip display.
   - **Donor (`donor`):** Open needs, create a pledge (with expiry for perishables), and pledge history.
   - **Phone checks to run over HTTPS:** Login form & session persistence, OTP invite/registration banner (when SMTP is unset), donor pledge form, mobile hamburger menu (`375px` width), and QR scan (rear camera + manual token fallback).

## 6. Troubleshooting

1. **"This site can't be reached" on phone:**
   - Make sure you copied the **entire** `https://...trycloudflare.com` URL (including `https://`).
   - Confirm **both** PowerShell windows are still open (uvicorn server and `cloudflared` tunnel).
   - Check that `cloudflared` points to `http://127.0.0.1:8000` (same port as uvicorn).
   - If you restarted `cloudflared`, use the newly printed URL.
2. **Camera permission denied or blank preview:**
   - Confirm the phone address bar shows `https://` with no warning.
   - Reset camera permission for the site in the phone browser settings and reload.
   - If the camera is still unavailable, paste the signed token into the **manual token input box** on the scanner page to call the same verification endpoint.
3. **Session cookie not set / keeps bouncing to `/login`:**
   - Session cookies use `HttpOnly` and `SameSite=Lax`, which work normally over the `https://...trycloudflare.com` tunnel.
   - Do not mix `http://127.0.0.1:8000` and `http://localhost:8000` in the same session, and clear old cookies if switching tunnel URLs.
   - Make sure `DEV_BYPASS_LOGIN` is set correctly for your test (`false` for real login demos).
4. **OneDrive deletion prompts:**
   - If OneDrive pops up asking to delete files (often triggered when switching Git branches inside a OneDrive Desktop folder), click **Keep** — do not let OneDrive remove repository or `venv` files.
