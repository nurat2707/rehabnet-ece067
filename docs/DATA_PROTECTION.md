# Data protection (DPDP Act 2023, DPDP Rules 2025)

What the app does to meet India's data protection law, where it is in the code, and what the clinic must still do. The main duties apply from about 13 May 2027. This is a technical description, not legal advice.

## 1. Rule by rule

| Duty | In the app | Code |
|---|---|---|
| Notice before consent, itemised, in plain language (s.5, rule 3) | Privacy notice in English, Hindi and Tamil, shown at the first sign-in and readable at any time | `privacy_notice.py` |
| Consent by a clear action, withdrawal as easy as giving (s.6) | Two boxes to tick and a button; "Withdraw consent" under My data. Every event is stored with version, language, time and address | `privacy.py`, table `consents` |
| Nothing without consent | Enforced by the server for every endpoint and live session. After withdrawal the doctor sees only the name | `pending_requirement`, `patient_of` in `main.py` |
| Adults only, so no parental consent is needed (s.9) | Birth years under 18 are refused when a doctor creates the patient, at consent, and in corrections; the patient also declares being 18 or older | `age_problem` |
| Access (s.11) | My data: what is stored, who opened the record, and a complete download (JSON) | `export_data`, `access_history` |
| Correction and erasure (s.12) | Requests to the administrator; an accepted correction is applied, an accepted erasure closes the account | `answer`, `close_account` |
| Complaints answered within 90 days (s.13, rule 14) | Complaint form, due date, overdue marks | `DataRequest` |
| Nominee (s.14) | A name, relationship and contact, set by the patient | `User.nominee` |
| Encryption (rule 6) | Names, conditions, birth years, notes, scores, two-factor secrets, requests and all measurements | type `Encrypted` in `db.py` |
| Logs of access (rule 6) | Every view of patient data, with who, when, address and device | `audit` in `main.py`, page "Access log" |
| Keep for a year, then erase (rule 8) | Deleted sessions are hidden at once; sessions, closed accounts and withdrawn accounts are erased after a year | `erase_due` |
| Breach notice to affected people, Board and CERT-In (rule 7) | The administrator writes the notice; affected people see it on every page until they confirm. Deadlines (6 h, 72 h) are tracked | `Breach` |

**Still readable in the database**, because queries need them: usernames, dates, which exercise, side, repetition counts, dose, and which doctor a patient belongs to. Choose usernames that do not reveal the person if that matters.

## 2. Roles

* **Patient:** sees only their own data.
* **Doctor:** sees their own patients, while the patient's consent stands.
* **Administrator:** answers requests, sends breach notices, reads the access log. Cannot open sessions, scores, reports or prescriptions. A correction request shows the old and new values the patient sent, which can include the condition.

```
python -P tools/create_admin.py --username admin --name "Meera Nair"
```

## 3. What happens when

| Event | At once | After one year |
|---|---|---|
| A session is deleted | Hidden from everyone, no longer used for progress or for training a form check | Erased |
| Consent is withdrawn | No sessions; the doctor's access is closed; the patient can still sign in to My data | Whole record erased, unless they agree again |
| An erasure request is accepted | Account closed, all devices signed out, hidden from the doctor | Whole record erased; the access log keeps who and when, without names or addresses |

Erasure runs when the server starts and every 12 hours. A live session with no repetitions, or one started over, is never saved.

## 4. Settings

| Variable | Default | Meaning |
|---|---|---|
| `REHABNET_PRIVACY_CONTACT` | "your clinic's RehabNet administrator" | The contact person named in the notice, e.g. `Dr. A. Rao, privacy@clinic.example`. **Set this before real use.** |
| `REHABNET_RETENTION_DAYS` | 365 | Days before deleted data is erased; never less than 365. The notice says one year: change its text if you change this. |

**Changing the notice:** edit the text in `privacy_notice.py` in every language and raise `NOTICE_VERSION`. Every patient is asked again at their next sign-in.

## 5. Upgrading an older database

The first start encrypts the values that older versions stored readable. Before that it writes an encrypted copy of the old database to `backups/before-encryption-*.rnbak`. If anything fails, nothing is changed.

* To go back: stop the server, set `REHABNET_BACKUP_KEY` to the **data key**, and run `tools/restore.py` on that file with the older version of the app.
* Once you are satisfied, delete that copy: it still holds everything from before.

## 6. What the app cannot do for you

* **Have a fluent speaker check the Hindi and Tamil texts** before real patients use them. The law lets people ask for any of the 22 languages of the Eighth Schedule; add them in `privacy_notice.py`.
* **Backups** still hold data that was erased later. Keep only as many as you need (`tools/backup.py --keep`). After restoring one, repeat the erasures and withdrawals made since it was written.
* **The reports to CERT-In and the Data Protection Board** are made outside the app; the breach page only records when.
* **The doctor enters the name and condition before the patient sees the notice.** Give the patient the notice on paper, or show it (link on the sign-in page), when you register them.
* **On paper:** a privacy policy, a named contact person, a breach plan, contracts with hosting providers, and ethics approval before testing on volunteers.
* **Spoken feedback:** some browsers send the short feedback sentences to an online voice service. The notice says so; patients can switch it off.
