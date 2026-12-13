# RehabNet security audit and penetration test

**Date:** 13 Dec 2026
**Version tested:** commit `6ba416e` (branch `scoring-v2`)
**Purpose:** decide what to fix before hosting the app on the internet, possibly on Vercel. Nothing has been changed yet; the fixes are to be discussed first.

## 0. Remediation status (13 Dec 2026, after the fixes)

**Every High, Medium and Low finding below is fixed.** Each fix was verified in three ways:
1. **The original attacks rerun** against new copies of the hardened app (port 8011 development mode, port 8012 production mode).
2. **New regression tests:** `app/tests/test_security.py`, 28 tests.
3. **The web app in a browser:** sign-in through the cookie, the pose model loading under the Content-Security-Policy, and the CSRF check.

The full test suite passes (61 tests, 1 skipped as before). Operating instructions: [OPERATIONS.md](OPERATIONS.md).

| Id | Fix | Verified (retest result) |
|---|---|---|
| H-1 | Two-factor locks for 15 min after 5 wrong codes, per account, so new sign-in tokens don't help | 300-code brute force: 5 checked, then HTTP 429 (attack M1, test `test_mfa_locks_after_five_wrong_codes`) |
| H-2 | Two-factor setup needs the password and keeps two-factor on until the new code is confirmed; turning it off needs the password **and** a code; doctors can't turn it off in production | Stolen-session `mfa/setup` without the password: HTTP 422, two-factor still on (M3) |
| H-3 | Rate limits: sign-in per address, per account and per address+account; 1,200 API calls/min per address; per-user limits on reports, recordings, builds, new patients, resets, live sessions | Password spraying: 429 after 20 attempts (A4); 25 reports: 19 served, then 429 (D2) |
| H-4 | Server-side sessions (the token names a session), checked on every request; 2 h idle and 12 h absolute timeouts; sign-out, password change and doctor reset revoke sessions; Settings lists devices and can sign out the others | Old token after a doctor reset: 401 (T1); after sign-out: 401 (T2) |
| H-5 | Temporary passwords of 15 random characters (~74 bits) that expire after 72 h; the server refuses everything except changing them; `seed.py` refuses to run outside development; `tools/create_doctor.py` for onboarding | A5, A7 (403 `password_change_required`); expiry and seed refusal in tests |
| H-6 | Keys must come from the environment in production (the server won't start otherwise); key rotation (`MultiFernet` + `tools/rotate_key.py`); encrypted, verified backups with a separate key (`tools/backup.py`), `tools/restore.py`; escrow and restore procedure in OPERATIONS.md | Production start without keys refused; backup → restore round trip (S1, S2, `test_backup_restore_roundtrip`) |
| M-1 | Dummy password hash for unknown users (equal timing); identical answers; locks per address+account instead of a hard account lock | Timing 247 ms (unknown) vs 261 ms (known) (A1); same 429 text for both (A3) |
| M-2 | Two-factor compulsory for doctors in production: until it is set up, only Settings works | `test_doctor_mfa_compulsory` |
| M-3 | Strict CSP (`default-src 'self'`, no inline scripts, `wasm-unsafe-eval` only for the pose model, `frame-ancestors 'none'`); the sign-in is an HttpOnly, SameSite=Strict cookie, so page scripts can't read it; CSRF needs the `X-Requested-With` header and the same origin | CSP header present (H1); `document.cookie` and storage empty in the browser; a bare cross-site-style request gets 403 |
| M-4 | All database text in the PDF report is escaped | An injected `<link>` is no longer clickable and malformed markup no longer crashes the report (I2) |
| M-5 | Body limit 1 MB (12 MB for recordings), enforced while the body streams in; live sessions: 64 KB messages, own origin only, 2 at a time per user, 10 starts/min, 200 messages/s (faster senders are slowed, not dropped), 60,000 frames and 30 min per session, frames validated, target clamped | 30 MB body: 413 (D1); 2,000 frames took 9.2 s instead of 0.2 s (W3); 60 sessions: 2 accepted (W5) |
| M-6 | Password policy: 12–128 characters, no common passwords, no username, no long sequences, at least 5 different characters | `aaaaaaaa` and `password1234` rejected (A6) |
| M-7 | Each two-factor code works once (the last used time step is stored) | The same code a second time: 401 (M2) |
| M-8 | HSTS on HTTPS responses; plain HTTP redirected to HTTPS in production (except localhost) | On 8012: HSTS present; `http://rehab.example.org` → 308 to https |
| L-1 | `/docs`, `/redoc`, `/openapi.json` off in production | All 404 on 8012 |
| L-2 | Live sessions only from the app's own origin (or `REHABNET_ALLOWED_ORIGINS`) | Foreign Origin refused (W2) |
| L-3 | Live-session input validated (frame shape and range, timestamps, target, side, source, view) | Target -5 clamped to 1 (W2b); malformed frames ignored |
| L-4 | Server dependencies pinned (`requirements-server.txt`); Dependabot config; `pip-audit` step in the release checklist | — |
| L-5 | Forwarded addresses trusted only from `REHABNET_TRUSTED_PROXIES` (Docker), never `*`; `--no-server-header`; local HTTP bound to 127.0.0.1 | Server banner gone (H4) |
| L-6 | Audit log with IP address and device; security events written to `security.log` (JSON) for alerting; Settings shows users their devices and recent security activity | `test_audit_log_records_address_and_device`; the browser showed the attack's failed sign-ins |

**Still open, by design** (information items):
* **I-1. Sessions can be faked:** the pose runs in the browser for privacy. Unchanged.
* **I-2. Passkeys:** a future phishing-resistant option.
* **I-3. Doctor onboarding:** now available via `tools/create_doctor.py`; an admin web UI does not exist yet.

**Needs your hosting setup:** a volumetric DDoS must be stopped at the edge (Cloudflare or the host's firewall); see OPERATIONS.md §6. The original findings follow, unchanged.

## 1. Summary

**What was tested:**
* **Code review:** all server code (sign-in, two-factor, tokens, encryption, every API endpoint, the live-session WebSocket), the web client, and the deployment files.
* **Live attacks:** 50 attacks against a separate copy of the app on this PC (port 8011), with its own test database and keys. The real database and accounts were never touched.

**Results:**

| | Count |
|---|---|
| High | 6 |
| Medium | 8 |
| Low | 6 |
| Info / design | 3 |

**Verdict:** the foundations are good.
* **Access control holds:** in all 9 attempts, no doctor could reach another doctor's patients and no patient could reach another patient's data.
* **No injection found:** no SQL injection, path traversal or cross-site scripting.
* **Stored data is protected:** passwords are hashed with bcrypt and health data is encrypted at rest.

But the app is **not ready to be exposed to the internet** as it is:
* **Two-factor sign-in can be defeated in two ways:** the code can be brute-forced, and a stolen login can switch two-factor off.
* **No rate limits or size limits:** nothing protects against brute force or flooding (denial of service).
* **Logins can't be revoked:** a stolen login stays valid for 12 hours, even after a password reset.
* **No backups:** the encryption key sits next to the database, so a lost key or disk means all health data is gone.
* **Weak temporary passwords:** they have only about 90,000 possible values, and nothing forces the patient to change them.

## 2. What is already secure (passed)

| Test | Result |
|---|---|
| Forged token (`alg=none`) or token with a changed user id | rejected (401) |
| Doctor B reads / changes / resets Doctor A's patients, reports, assignments (6 tests) | refused (404) |
| Patient reads another patient, lists patients, creates patients or exercises (3 tests) | refused (403/404) |
| SQL injection in sign-in and ids | refused (401/422) |
| Path traversal to `secrets.json` and server code (4 tests) | 404 |
| Requests from a foreign website (CORS) | blocked (no CORS headers) |
| Clickjacking | blocked (`X-Frame-Options: DENY`) |
| Cross-site scripting in names, conditions, notes, exercise names | stored as typed, escaped everywhere in the web client (code review) |
| Live session without a valid login | refused |
| Passwords | bcrypt, cost 12 |
| Health data at rest | encrypted (Fernet: AES with HMAC) |
| Secrets, database or demo passwords in git history | none, ever |
| Docker image | runs as a non-root user |
| Third-party scripts | none; the pose model is served from the app itself, with no CDN |

## 3. Findings

Severity reflects internet hosting with real patient data. **Evidence** is what the live test showed (test id from `attack.py`).

### High

**H-1. Two-factor code can be brute-forced** (test M1)
* *Evidence:* 300 wrong codes in a row were all checked: no lock-out, no delay, about 70 checks per second from a single connection. Each 5-minute sign-in token allows about 21,000 guesses, and anyone who has the password can get new tokens without limit.
* *Impact:* an attacker who has stolen or phished a password gets past two-factor within hours.
* *Fix:* at most about 5 code attempts per sign-in token, then a lock with increasing delays; count the attempts per account.

**H-2. A stolen login can switch two-factor off** (test M3)
* *Evidence:* `POST /api/me/mfa/setup` with only a login token returned 200 and set `mfa_enabled = false`. No code and no password were needed.
* *Impact:* anyone who briefly gets a doctor's session (an unlocked PC, a stolen token) removes two-factor for good.
* *Fix:* setting up again, or turning off, requires the current code or the password; notify the user when this happens.

**H-3. No rate limiting anywhere** (tests A4, M1, D3, W3, W5)
* *Evidence:* 40 sign-ins with different usernames from one address in 0.1 s were all answered. Sign-in, two-factor, uploads, reports and live sessions are all unlimited.
* *Impact:* password spraying, brute force, and one client exhausting the server.
* *Fix:* per-IP and per-account limits on sign-in and two-factor (for example 10 per minute); per-user limits on expensive endpoints; edge protection (Vercel Firewall or Cloudflare) in front.

**H-4. Logins cannot be revoked** (tests T1, T2)
* *Evidence:* after the doctor reset a patient's password, the patient's old token still worked (200). Tokens live 12 hours; "Sign out" only deletes the token in the browser.
* *Impact:* a stolen token, or a lost device that is still signed in, cannot be shut out: not by a password change, a reset, or deactivating the patient.
* *Fix:* add a token version or session id per user and check it on every request; bump it on password change, reset and sign-out; shorter tokens (about 30 min) with refresh.

**H-5. Weak temporary passwords, and no forced change** (tests A5, A7)
* *Evidence:* temporary passwords have the form word-word-NNN from 10 words: 90,000 combinations (about 16.5 bits). A patient with a temporary password can use the whole app (200); the "please change" notice is only shown in the browser.
* *Impact:* a temporary password can be guessed. The demo accounts are generated the same way, and the doctor username `dr.demo` is public in the repo.
* *Fix:*
  * longer random temporary passwords (at least 60 bits) or one-time sign-up links that expire;
  * the server refuses everything except changing the password while it is temporary;
  * never run `seed.py` on a hosted server.

**H-6. No backups, and the encryption key sits next to the data** (tests S1, S2)
* *Evidence:* `app/data/secrets.json` (token secret and data key) is on the same disk as `rehabnet.db`. There is no backup job.
* *Impact:*
  * **Recovery:** losing that disk, or just `secrets.json`, destroys every patient's records for good.
  * **Breach:** anyone who copies the folder has both the data and the key, so the encryption doesn't protect against that.
* *Fix:*
  * keys from a secrets manager or environment variables, never on disk next to the data;
  * automatic encrypted off-site backups, with a restore test;
  * the key escrowed somewhere safe;
  * key rotation (Fernet supports several keys at once).

### Medium

**M-1. Anyone can lock any account, and the lock reveals usernames** (tests A2, A3, A1)
* *Evidence:* 5 wrong passwords lock a real account for 5 minutes; even the right password is then refused (429). A real user gets a different answer (429) from an unknown one (401). The answer time also differs: 259 ms for a real user against 3 ms for an unknown one.
* *Impact:* an attacker can keep a doctor locked out (denial of service), and can find out which usernames exist.
* *Fix:* identical answers and timing for unknown users (run a dummy password hash); lock by IP plus account with growing delays instead of a hard lock any stranger can trigger.

**M-2. Two-factor is optional, even for doctors**
* *Evidence:* doctors can view and download every patient's health data with a password alone.
* *Fix:* two-factor compulsory for doctors.

**M-3. No Content-Security-Policy, and the token is readable by scripts** (tests H1, T5)
* *Evidence:* no CSP header. The login token is in `sessionStorage`, where any script on the page can read it.
* *Impact:* no cross-site scripting was found, but any future one would mean account takeover.
* *Fix:* a strict CSP (`default-src 'self'`; `wasm-unsafe-eval` for MediaPipe; no inline scripts); consider an HttpOnly session cookie plus CSRF protection.

**M-4. PDF report: link injection and a permanent crash** (test I2)
* *Evidence:* a note containing `<link href="https://evil.example/login">…</link>` becomes a **clickable link** in the patient's PDF report. Malformed markup makes that patient's report fail for good (HTTP 500).
* *Impact:* a malicious or hijacked doctor account can put phishing links into official-looking reports.
* *Fix:* escape all text before it goes into the report.

**M-5. No limit on request size, live-session length, frames or concurrent sessions** (tests D1, W3, W5)
* *Evidence:* a 30 MB body was read and parsed before sign-in was even checked. One patient pushed 6,000 frames in 0.2 s and opened 60 live sessions at once; each one keeps growing in memory.
* *Impact:* any signed-in user, or an anonymous one with large bodies, can exhaust memory or CPU.
* *Fix:*
  * a body-size limit of about 1 MB (larger only for the recording upload);
  * a cap on frames per second, session length (for example 30 min) and concurrent sessions per user;
  * validate the frame shape and the target.

**M-6. Weak password policy** (test A6)
* *Evidence:* `aaaaaaaa` was accepted as a new password.
* *Fix:* at least 12 characters, and a check against common or breached passwords.

**M-7. Two-factor codes can be reused** (test M2)
* *Evidence:* the same 6-digit code signed in twice.
* *Fix:* remember the last code used per account and refuse it again.

**M-8. HTTPS not enforced** (test H2)
* *Evidence:* no HSTS header. The camera needs HTTPS anyway, but nothing forces it.
* *Fix:* HSTS and HTTPS redirect at the host.

### Low

| Id | Finding | Fix |
|---|---|---|
| L-1 | `/docs`, `/redoc`, `/openapi.json` public: the full map of the API (E1) | turn them off in production |
| L-2 | WebSocket accepts connections from any website's page (W2). Low because the token is sent in the message, not a cookie | allow only the app's own origin |
| L-3 | Live session accepts nonsense values (target -5, malformed frames) (W2) | validate them |
| L-4 | Dependencies not pinned; no automated vulnerability scan | lock file and `pip-audit` / Dependabot |
| L-5 | Docker trusts `X-Forwarded-For` from anyone (`--forwarded-allow-ips *`): IP-based limits could be dodged | trust only the proxy's address |
| L-6 | Audit log has no IP address or device, and nothing alerts on suspicious activity | log IP and user agent; alert on lock-outs, two-factor changes and bulk downloads |

### Info / design

* **I-1. Sessions can be faked.** Pose estimation runs in the browser, so a patient can send recorded or invented movement and inflate their adherence. This is inherent to the privacy-preserving design. Consider flagging implausible sessions for the doctor.
* **I-2. Two-factor codes can be phished.** A fake sign-in page can capture a code and use it at once. Passkeys (WebAuthn) are phishing-resistant and would fit doctors well.
* **I-3. No way to create a doctor account except the seed script or the database.** A hosted version needs an admin onboarding flow that verifies who the doctor is.

## 4. By threat

| Threat | Current state | Main fixes |
|---|---|---|
| **DDoS / flooding** | no rate limits, no size limits, unlimited live sessions (H-3, M-5) | edge protection (Vercel Firewall / Cloudflare), rate limits, body and WebSocket caps |
| **Account takeover** | two-factor can be brute-forced or switched off, tokens can't be revoked, weak temporary passwords (H-1, H-2, H-4, H-5) | fix those four; two-factor compulsory for doctors |
| **Phishing** | two-factor codes can be phished; links can be injected into PDF reports (I-2, M-4) | escape report text; passkeys for doctors; HSTS; a clear official domain; tell patients that RehabNet never asks for passwords by email |
| **Data breach** | access control is solid, but the key sits next to the data (H-6) | secrets manager, managed database with encryption, least-privilege access |
| **Recovery / data loss** | no backups; losing the key destroys the data (H-6) | automatic off-site backups, key escrow, a written restore procedure tested once |
| **Insider / compromised doctor** | full access to their patients (expected), PDF link injection, no alerting (M-4, L-6) | escape report text, alerting, audit-log review |
| **Locking users out** | anyone can lock any account (M-1) | throttling instead of hard locks |

## 5. Hosting on Vercel

Vercel can host the **web pages** easily. The **Python server** in its current form does not fit Vercel's serverless functions:

| Vercel limit (from Vercel's documentation) | What it means for RehabNet |
|---|---|
| The filesystem is read-only except a temporary `/tmp` per instance | The SQLite database, `secrets.json` and the models of doctor-created exercises would vanish. A managed database (e.g. Vercel Postgres / Neon), blob storage for the models, and environment-variable secrets are needed. |
| WebSockets: beta or tied to the function's maximum duration (300 s on Hobby, 800 s on Pro); state is per instance | Live sessions longer than 5 minutes would drop. A session must stay on one instance, so a reconnect strategy, or another live channel, is needed. |
| Request bodies capped at 4.5 MB by default | Long exercise recordings (up to about 6 MB of landmarks) would be refused; they would need compressing or uploading in parts. |
| Python bundle up to 500 MB | Probably fine (numpy, matplotlib, reportlab, dtaidistance, scikit-learn). |
| Built-in DDoS mitigation and a Firewall with rate-limit rules | Covers much of H-3 at the edge. |

**Recommendation:**
* **Simplest secure path:**
  * the static web app on Vercel;
  * the Python server as a container on a host with persistent disks and WebSockets (Render, Railway, Fly.io, Azure Container Apps, AWS);
  * managed Postgres with automatic backups;
  * Cloudflare or the host's proxy in front for TLS, DDoS protection and rate limits.
* **Fully on Vercel:** possible, but it is a re-architecture (database, storage, live channel), not a deployment setting.

## 6. Suggested order of fixes (for discussion)

1. **Before any hosting:**
   * account takeover: H-1, H-2, H-4, H-5;
   * rate and size limits: H-3, M-5;
   * secrets out of the data folder, plus backups: H-6;
   * PDF escaping: M-4.
2. **Before real patients:**
   * M-1, M-2, M-3, M-6, M-7, M-8, L-1, L-2, L-5.
3. **Ongoing:**
   * dependency scanning (L-4);
   * alerting (L-6);
   * passkeys for doctors (I-2);
   * doctor onboarding (I-3);
   * implausible-session flags (I-1).

## 7. Method and limits

**Method:**
* Code review of `app/server/*`, `rehabnet/core/*` (where the server uses it), `app/web/*`, `Dockerfile`, `run_app.ps1` and `requirements*.txt`.
* Live tests with `attack.py` (kept in the session scratchpad): HTTP and WebSocket attacks against a separate copy of the app with its own test database. Denial-of-service tests were kept small on purpose; they show missing limits, not how much traffic it takes to bring the server down.

**Not covered:**
* a vulnerability scan of the installed library versions (no scanner installed; the versions are recent);
* the hosting infrastructure itself, since none exists yet;
* social engineering;
* the MediaPipe browser library's own security;
* a load test at real DDoS scale.
