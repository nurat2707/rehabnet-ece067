# Running RehabNet securely

This guide covers running RehabNet as a real, hosted service. The local demo (`run_app.ps1`) runs in development mode and needs none of this. Background: [security_audit.md](security_audit.md).

## 1. Modes and settings

| Variable | Default | Meaning |
|---|---|---|
| `REHABNET_ENV` | `production` | `production` turns on: compulsory two-factor for doctors and administrators, HTTPS redirect + HSTS, no `/docs`, keys must come from the environment. `development`: the local demo only. |
| `REHABNET_JWT_SECRET` | none (required in production) | Signs login tokens. At least 32 random characters. |
| `REHABNET_DATA_KEY` | none (required in production) | Encrypts health data (Fernet key). A comma-separated list means key rotation: the first key encrypts, all keys decrypt. |
| `REHABNET_BACKUP_KEY` | none | Encrypts backups. Keep it separate from the data key. |
| `REHABNET_DATA_DIR` / `REHABNET_DB_URL` | `app/data` / SQLite | Where data lives. Use managed PostgreSQL for a hosted service. |
| `REHABNET_TRUSTED_PROXIES` | `127.0.0.1` | The reverse proxy's address. Only it may set `X-Forwarded-For`; never use `*`, or clients could fake their address and dodge the rate limits. |
| `REHABNET_ALLOWED_ORIGINS` | the app's own host | Extra origins allowed to open live sessions. |
| `REHABNET_SESSION_HOURS` / `REHABNET_SESSION_IDLE_MINUTES` | 12 / 120 | Absolute lifetime of a sign-in, and idle sign-out. |
| `REHABNET_TEMP_PASSWORD_HOURS` | 72 | Lifetime of a temporary password. |
| `REHABNET_MAX_BODY_BYTES` / `REHABNET_MAX_UPLOAD_BYTES` | 1 MB / 12 MB | Request size limits (the larger one applies only to exercise recordings). |
| `REHABNET_REQUIRE_DOCTOR_MFA` | on in production | Two-factor compulsory for doctors and administrators. |
| `REHABNET_PRIVACY_CONTACT` / `REHABNET_RETENTION_DAYS` | none / 365 | Contact person in the privacy notice; days before deleted data is erased. See [DATA_PROTECTION.md](DATA_PROTECTION.md). |

**Generating the keys** (once, into your secrets manager):

```
python -c "import secrets; print(secrets.token_urlsafe(48))"                          # REHABNET_JWT_SECRET
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"   # REHABNET_DATA_KEY
python -P tools/backup.py --new-key                                                     # REHABNET_BACKUP_KEY
```

## 2. Keys: escrow and rotation

* **Where the keys live.** Keep them in the host's secrets manager (environment variables), never in a file next to the database and never in git. In production the server refuses to start without them.
* **Escrow the data key.** Keep a copy offline, for example in two separate password-manager vaults held by two people. **Without it, all stored health data is unreadable**, and so is every backup.
* **Rotation** (yearly, or when a key may have leaked):
  1. Generate a NEW key.
  2. Set `REHABNET_DATA_KEY="NEW,OLD"` and restart the server.
  3. Run `python -P tools/rotate_key.py`.
  4. Make a backup.
  5. Set `REHABNET_DATA_KEY="NEW"` and restart.
  6. Escrow NEW, then destroy OLD.
* **If the token secret leaks:** set a new `REHABNET_JWT_SECRET` and restart. Every sign-in ends, which is intended.

## 3. Backups and recovery

* **Daily backup:** `python -P tools/backup.py --keep 14`.
  * It writes `rehabnet-YYYYMMDD-HHMMSS.rnbak` to `REHABNET_BACKUP_DIR` (default `data/backups`), encrypted with the backup key and checked after writing.
  * Schedule it with cron or Windows Task Scheduler.
  * Copy the folder **off the server** (another region or provider). A backup on the same disk is not a backup.
* **Restore:**
  1. Stop the server.
  2. Run `python -P tools/restore.py <file>`. It keeps the current database next to it as `*.before-restore-*`.
  3. Start the server with the **same data key** as when the backup was made.
* **Test a restore once a quarter** on a spare machine. A backup that was never restored is a hope, not a backup.
* **PostgreSQL:** turn on the provider's automatic backups and point-in-time recovery; `tools/backup.py` covers SQLite only.

## 4. Accounts

* **Doctors:** `python -P tools/create_doctor.py --username dr.rao --name "Dr. Priya Rao"`.
  * There is no public sign-up.
  * Hand over the temporary password in person or by phone, after checking identity.
  * At the first sign-in the doctor must choose a password (at least 12 characters, not a common one) and set up two-factor before seeing patient data.
* **Administrators:** `python -P tools/create_admin.py --username admin --name "Meera Nair"`. They answer patients' data requests and send breach notices; they cannot open health records.
* **Patients:** created by their doctor, with a temporary password that expires after 72 hours. They must change it at the first sign-in, and agree to the privacy notice.
* **Lost phone (two-factor):** the doctor uses "Reset password". It signs the patient out everywhere, clears two-factor and issues a new temporary password.
* **Never** run `app/seed.py` on a hosted server. It refuses to run outside development mode.

## 5. Monitoring and alerts

* **Where events go:** security events go to the audit table (with IP address and device) and to `data/security.log` as JSON lines (also printed to stderr).
* **What to alert on** (ship the log to your monitoring and alert on these events):
  * `login_failed_burst` (an account under attack);
  * `mfa_locked`;
  * `mfa_disabled`;
  * `patient_password_reset`;
  * `csrf_blocked`;
  * `ws_origin_blocked`;
  * many `sessions_revoked`.
* **Users can check their own account:** Settings shows each user their signed-in devices and recent security activity, and lets them sign out other devices.

## 6. Built-in limits (denial of service)

**Per address:**
* 1,200 API requests per minute;
* 20 failed sign-ins per 10 minutes.

**Per address and account:** 5 failed sign-ins per 15 minutes. An attacker elsewhere cannot lock the real user out.

**Per account:**
* 50 failed sign-ins per hour, from anywhere;
* 5 wrong two-factor codes lock two-factor for 15 minutes;
* 5 wrong password confirmations per 15 minutes.

**Per user:**
* 20 PDF reports per minute;
* 20 exercise recordings per hour;
* 10 exercise builds per 10 minutes;
* 30 new patients per hour;
* 20 password resets per hour.

**Requests:**
* bodies over 1 MB are refused (12 MB for recordings), even without a Content-Length header;
* WebSocket messages over 64 KB are refused.

**Live sessions:**
* own origin only;
* 2 at a time per user;
* 10 starts per minute;
* 40 frames per second;
* 30 minutes at most;
* frames are validated.

The limits live in the server's memory, per process. With several server processes, add a shared limiter (Redis) or rely on the edge firewall. **Volumetric DDoS** (a flood of traffic) cannot be stopped inside the app: run behind Cloudflare, or your host's DDoS protection, with its rate-limit rules.

## 7. Deployment checklist

- [ ] `REHABNET_ENV=production`; keys from the secrets manager; data key escrowed.
- [ ] HTTPS-only behind a reverse proxy or load balancer; `REHABNET_TRUSTED_PROXIES` = the proxy's address.
- [ ] Managed PostgreSQL with automatic backups, or `tools/backup.py` daily with an off-site copy and a tested restore.
- [ ] Cloudflare or equivalent in front (DDoS, WAF, rate rules).
- [ ] `security.log` shipped to monitoring, with alerts on the events above.
- [ ] Dependabot alerts on; `pip-audit -r requirements-server.txt` before each release.
- [ ] First doctor created with `tools/create_doctor.py`, an administrator with `tools/create_admin.py`; demo data never seeded.
- [ ] `REHABNET_PRIVACY_CONTACT` set; Hindi and Tamil notices checked by a fluent speaker.
- [ ] A written incident plan: who rotates keys, who tells affected users, how to restore.

## 8. If something goes wrong

| Situation | Do this |
|---|---|
| A device is lost or a password leaked | The user changes their password: other devices are signed out. A doctor can reset a patient. |
| A server or keys may be compromised | Rotate the JWT secret (everyone is signed out) and the data key (section 2); review the audit log; tell the affected people with a breach notice (administrator, "Breach notices") and report to CERT-In within 6 hours and to the Data Protection Board. |
| Data is lost or corrupted | Restore the latest good backup (section 3). |
