# AutoTrader Operational Runbook & Deployment Guide

This document describes the operational requirements, static IP configuration, security practices, and daily workflows for AutoTrader.

---

## 1. Network & Static IP Egress Architecture

Zerodha Kite Connect requires API order traffic to originate from a registered static IP address for retail algo compliance (per NSE and SEBI directives).

### 1.1 VPS Egress Configuration
- Deploy the application stack (`compose.yaml`) on a VPS with a dedicated, non-shared static public IPv4 address (e.g., AWS EC2 Elastic IP, DigitalOcean Droplet with Reserved IP, Hetzner Cloud).
- Verify the public IPv4 address with:
  ```bash
  curl -s https://api.ipify.org
  ```
- Register this exact static IPv4 in the Zerodha Kite Developer Console under your app's **Static IP** settings.
- Zerodha order placements originating from any other IP will be rejected with an authorization error.

### 1.2 Ingress & TLS (Caddy)
- Caddy terminates HTTPS at ports 80/443 and automatically provisions Let's Encrypt certificates for `APP_DOMAIN`.
- Configure an `A` record in your DNS provider pointing your domain to the server's public IP.
- Webhook endpoints exposed for external providers:
  - ChartInk Alerts: `POST https://yourdomain.com/hooks/chartink/{scanner_secret}`
  - WhatsApp Webhook Verification: `GET https://yourdomain.com/hooks/whatsapp`
  - WhatsApp Interactive Decision Callback: `POST https://yourdomain.com/hooks/whatsapp`
  - Zerodha Kite Postbacks: `POST https://yourdomain.com/hooks/kite/postback`
  - Operator Dashboard: `https://yourdomain.com/admin`

---

## 2. Environment Variables & Secret Generation

Before starting the containers, generate required cryptographic keys:

1. **Session Secret** (for signed dashboard cookies):
   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
2. **Encryption Key** (Fernet key for encrypting Kite access tokens in PostgreSQL):
   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
3. **Owner Password Hash** (scrypt hash of your master operator password):
   ```bash
   python -c "from autotrader.api.app import hash_password; print(hash_password('YOUR_STRONG_PASSWORD'))"
   ```

Copy `.env.example` to `.env` and fill in:
- `AUTOTRADER_SESSION_SECRET`
- `AUTOTRADER_ENCRYPTION_KEY`
- `AUTOTRADER_OWNER_PASSWORD_HASH`
- `AUTOTRADER_CONFIGURED_ZERODHA_USER_ID` (your Zerodha Client ID, e.g., `AB1234`)
- `AUTOTRADER_KITE_API_KEY` & `AUTOTRADER_KITE_API_SECRET`
- `AUTOTRADER_WHATSAPP_*` credentials from Meta Developer Portal

---

## 3. Daily Trading Workflow

AutoTrader is designed for daily human oversight:

```
08:30 IST  Operator completes daily Zerodha login on Dashboard (/admin)
09:00 IST  System checks NSE calendar and confirms active session
09:15 IST  Exchange opens; ChartInk alerts ingested and deduplicated
           WhatsApp approval messages sent for review
15:30 IST  Exchange closes; pending approvals expire automatically
16:00 IST  Post-market order book and position reconciliation verified
```

### 3.1 Daily Kite Login
1. Log in to the operator dashboard at `https://yourdomain.com/admin`.
2. Click **Connect Zerodha Kite**.
3. You will be redirected to Zerodha Kite login with 2FA/TOTP.
4. After authenticating, Zerodha redirects back to `/admin/kite/callback`.
5. The service exchanges the request token for an access token, verifies the user ID, encrypts it, and saves it with expiry at 06:00 IST the next morning.

### 3.2 CDSL TPIN Depository Authorization
- When selling holdings via CNC delivery, Zerodha requires valid CDSL TPIN pre-authorization.
- If CDSL authorization has expired, Kite rejects the order with code 428 / depository authorization error.
- AutoTrader immediately marks the order as `BLOCKED` with message `Depository authorization required`.
- Complete TPIN authorization in the Kite app or web console before market hours to avoid blockages.

---

## 4. Dry-Run Validation to Live Trading Checklist

Do **NOT** enable live trading until every scanner has completed dry-run validation:

- [ ] Deploy stack with `AUTOTRADER_LIVE_ENABLED=false` and `AUTOTRADER_GLOBAL_PAUSE=false`.
- [ ] Configure scanners on the dashboard with valid rupee amounts and price buffers.
- [ ] Receive live-market ChartInk alerts during trading hours and verify signals appear in `/admin/signals`.
- [ ] Verify simulated order candidates in `/admin/orders` have correctly rounded CNC LIMIT prices and quantities.
- [ ] Receive WhatsApp interactive notification on approver phone, click **Approve**, and verify order moves to `SIMULATED`.
- [ ] Verify no actual order call was made to Zerodha Kite Connect.
- [ ] Mark each scanner as **Validated** in `/admin/scanners`.
- [ ] Confirm Zerodha static IP registration is active.
- [ ] Switch to **Live Execution** on the dashboard.

---

## 5. Maintenance, Backup & Restore

### 5.1 Database Backup
Create a snapshot of the PostgreSQL container:
```bash
docker exec -t autotrader_postgres pg_dump -U autotrader -d autotrader -F c -b -v -f /tmp/autotrader_backup.dump
docker cp autotrader_postgres:/tmp/autotrader_backup.dump ./autotrader_$(date +%Y%m%d_%H%M%S).dump
```

### 5.2 Database Restore
```bash
docker cp ./autotrader_backup.dump autotrader_postgres:/tmp/restore.dump
docker exec -it autotrader_postgres pg_restore -U autotrader -d autotrader -c -v /tmp/restore.dump
```

### 5.3 Emergency Procedures
- **Global Emergency Stop:** Click **Trigger Emergency Pause** on `/admin` or set `AUTOTRADER_GLOBAL_PAUSE=true` in `.env` and restart containers. This immediately blocks all new order placements at the submission boundary.
- **Revoke Kite Session:** Click **Disconnect Kite** on `/admin` or delete the session in Kite Developer Console.
