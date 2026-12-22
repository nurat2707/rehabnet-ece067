# RehabNet — AI-Driven Rehabilitation Exercise Monitoring and Correction

B.Tech project ECE 067 (mentor: Dr. Anusha K S). A patient exercises in front of an ordinary camera (laptop or
phone); RehabNet tracks the body with pose estimation, counts repetitions, scores each one, and gives spoken and
on-screen corrections. Doctors prescribe exercises remotely, follow adherence and progress, set personal baselines
and download PDF reports.

## Quick start (Windows)

```powershell
.\run_app.ps1
```

Then open **http://localhost:8000**. The first run creates the Python environment, builds the exercise
references and creates demo accounts — their sign-in details are written to `app\data\DEMO_ACCOUNTS.md`
(doctor `dr.demo`, patients `asha` with three weeks of demo history, and `ravi`).

To use a **phone or tablet** on the same Wi-Fi (browsers only allow the camera on https pages):

```powershell
.\run_app.ps1 -Https
```

and open the `https://<computer-ip>:8443` address it prints (accept the one-time certificate warning).

`run_app.ps1` runs the **local demo** (development mode). Starting the server by hand needs
`$env:REHABNET_ENV="development"` first; without it the server runs in **production mode** (compulsory two-factor
for doctors, keys from the environment, HTTPS) - see [docs/OPERATIONS.md](docs/OPERATIONS.md).
After the security update, patients signing in with a temporary password are asked to choose their own first
(at least 12 characters).

## Security

A penetration test found 20 issues (6 high); all are fixed and re-tested - see
[docs/security_audit.md](docs/security_audit.md). Summary of the protections:
* **Sign-in:** bcrypt passwords with a policy (12+ characters, no common ones); throttled per address, per account,
  and per address+account (no lock-out by strangers); identical answers and timing for unknown users.
* **Two-factor:** single-use codes, a lock after 5 wrong codes, setup and turn-off need the password; compulsory for
  doctors in production.
* **Sessions:** server-side and revocable; an HttpOnly, SameSite cookie with CSRF protection; idle and absolute
  timeouts; signing out, a password change or reset ends the other sessions.
* **Temporary passwords:** ~74 bits, expire after 72 h, must be changed before anything else.
* **Web:** Content-Security-Policy, HSTS + HTTPS redirect, no API docs in production, report text escaped.
* **Denial of service:** request size limits; per-IP and per-user rate limits; live sessions capped (origin, 2 at a
  time, 200 messages/s, 30 min, validated frames).
* **Recovery:** keys from the environment, rotation (`tools/rotate_key.py`), encrypted verified backups
  (`tools/backup.py`, `tools/restore.py`).
* **Monitoring:** an audit log with address and device; `security.log` for alerts; users see their devices and
  recent security activity.

## Data protection (DPDP Act 2023)

Designed to align with India's Digital Personal Data Protection Act and Rules - see
[docs/DATA_PROTECTION.md](docs/DATA_PROTECTION.md) for each rule, the code behind it and what the clinic must still do.
* **Consent:** a privacy notice in English, Hindi and Tamil at the first sign-in; nothing works without it; adults only.
* **My data:** patients download everything, see who opened their record, ask for corrections or erasure, name a
  nominee, complain, and withdraw consent (which closes the record to their doctor).
* **Encryption:** names, conditions, birth years, notes, scores and measurements.
* **Access log:** every view of patient data.
* **Retention:** deleted data disappears at once and is erased after a year.
* **Administrator:** answers requests, sends breach notices, reads the access log; cannot open health records. Create
  one with `python -P tools/create_admin.py --username admin --name "Your Name"`.

## What it does

| Who | Feature |
|---|---|
| Patient | today's exercises with demo video and instructions; live session: skeleton overlay, repetition counter, movement gauge, score per repetition, spoken corrections, camera-position and framing checks; session summary; progress chart; PDF report |
| Doctor | patients list with last score and weekly adherence; create patients (temporary password); exercise library with demos; prescribe exercises (side, sets, reps, sessions/week, notes); per-patient overview (score trends, range-of-motion trend, adherence); session detail (per-repetition scores, joint-angle traces, feedback given); personal baseline from a supervised session; PDF report |
| Security | bcrypt passwords, forced change of temporary passwords, lock-out after 5 failed logins, two-factor login (TOTP authenticator apps), signed expiring tokens, session data encrypted at rest (Fernet/AES), audit log of logins and record access, security headers; video never leaves the device — only body landmarks are sent |
| Demo / testing | any exercise can be run on a video file instead of the camera (frame-by-frame analysis); three REHAB24-6 demo videos are built in |

## How it works

```
browser: camera -> MediaPipe BlazePose (WASM/GPU) -> 33 3-D landmarks --WebSocket--> server
server : One-Euro smoothing -> joint angles (10 Hz) -> repetition counter -> DTW + NCC + stability scoring
         vs correct reference repetitions -> feedback messages -> encrypted session record
```

Exercise library: arm abduction, arm V-W raise, push-up against a table, leg abduction, lunge, squat
(references from REHAB24-6, both sides).

## Results (all on people the system never saw)

| Part | Result | Report |
|---|---|---|
| Pose detection | > 99.9 % of 84,532 frames | M1 |
| Joint angles vs OptiTrack | 14.8° mean error; range of motion per repetition r = 0.81 | M1 |
| Repetition counter | 92 % of reps found, 95 % precision; ±1 per 16-rep set (front/45°) | M2 |
| Correct vs incorrect (physiotherapist labels) | AUC 0.71 (annotated reps), 0.68 live pipeline | M2, M3 |
| Correct vs incorrect, **scoring v2** (live pipeline) | AUC **0.77** (was 0.68); incorrect reps corrected **65 %** (was 45 %); correct reps called good 73 % (was 68 %) | M6 |
| UI-PRMD / KIMORE agreement | Spearman 0.64 / 0.34 | M2 |
| Personal baseline | combined references AUC 0.705 vs 0.701 general | M4 |
| Robustness (full model) | blur 13.5°, partly hidden 14.9°, far away 71 % detected / 23°, dark 12 % detected (app now warns "too dark") | M5 |
| Speed | lite model 46 ms/frame on a 2-core laptop CPU; server 0.4 ms/frame | M1/M5 |

## Scoring v2 (Milestone 6)

The v1 score reduced each repetition to six global factors (DTW, NCC, range of motion, trunk stability, tempo,
symmetry); on REHAB24-6 only 42 % of incorrect repetitions received a correction. v2 (`rehabnet/core/quality.py`):

* **Body-frame posture signals** (`rehabnet/core/geometry.py`): arm plane (sideways vs forwards), wrist/elbow/knee/
  ankle positions relative to the body, knee-over-toe, knee width, heel lift, forward / sideways trunk lean, hip and
  shoulder tilt - measured in a frame attached to the body, so independent of where the camera stands.
* Per-exercise **classifier trained on the physiotherapist's correct/incorrect labels** (L2 logistic regression on
  rest/peak/range/curve-deviation features of the exercise's body region), blended with the v1 score.
* Thresholds and a **range guard** on key measures (movement range, trunk lean) are calibrated on held-out people.
* **Feedback** names the signal that makes the repetition look incorrect ("Raise your arm out to the side, not
  forwards", "Keep your chest up", "Keep your standing leg straight and still", ...).

Validation = the live pipeline, leave-one-person-out (`scripts/m6_quality_eval.py`, results in `results/m6/`):

| Exercise | AUC v1 → v2 | Incorrect corrected v1 → v2 | Correct called good v1 → v2 |
|---|---|---|---|
| Arm abduction | 0.65 → 0.76 | 35 % → 69 % | 80 % → 71 % |
| Arm V-W raise | 0.62 → 0.78 | 29 % → 64 % | 71 % → 72 % |
| Push-up (table) | 0.80 → 0.82 | 57 % → 77 % | 66 % → 72 % |
| Leg abduction | 0.73 → 0.82 | 54 % → 77 % | 72 % → 73 % |
| Lunge | 0.57 → 0.70 | 56 % → 51 % | 52 % → 76 % |
| Squat | 0.68 → 0.76 | 50 % → 57 % | 67 % → 72 % |
| **All** | **0.68 → 0.77** | **45 % → 65 %** | **68 % → 73 %** |

Rebuild: `scripts/m1_extract_rehab24.py --every 3`, `scripts/m2_build_reps.py`, `scripts/m6_build_signals.py`,
`scripts/m6_quality_eval.py`, then `app/build_quality.py` (models in `app/data/references/quality_*.pkl`).
Limits: model settings were chosen on the same 9 people (`scripts/m6_quality_explore.py`), so the numbers may be
slightly optimistic; mistakes that REHAB24-6 does not contain (e.g. too-shallow squats - its correct squats vary
widely in depth) are not learned and only get the v1 range-of-motion hint.

## Live repetition counting (Milestone 7)

Recorded videos counted well, but live sessions missed good repetitions. Causes found
(`scripts/m7_counter_stress.py` replays every REHAB24-6 recording through the live engine under live conditions):

* **Slow devices**: a live camera gives as many poses per second as the device manages; the engine dropped the
  timing after 0.5 s gaps, so at 1.5 poses/s more than half of the repetitions were lost. Gaps up to 1.5 s are now
  interpolated, and the browser switches to the faster "lite" pose model when it gets fewer than 12 poses/s.
* **Fixed thresholds + heavy smoothing**: a repetition needed 25 % of the *reference* movement after a 0.8 s
  smoothing that halves brisk repetitions. The counter now adapts to the patient's own recent movement
  (`AdaptiveRepCounter`, 0.4 s smoothing), never below 15 % of the reference movement (jitter and fidgeting), and
  ignores wobbles smaller than 40 % of the patient's typical repetition.
* **Leg abduction** is counted on the angle between the two thighs (more reliable from one camera than hip abduction).
* **"Try it" assumed the right side**: left-side arm/leg abduction or lunges counted nothing. One-sided exercises
  without a prescribed side now count on the more-moving side and detect the side from the first repetitions
  (moving shoulder / lifted foot / front foot).

Repetitions found (share of annotated repetitions, people never seen by the counter thresholds):

| Condition | Before | After |
|---|---|---|
| As recorded | 92.7 % | 94.8 % |
| 1.5x faster / 2x faster | 88.7 % / 82.9 % | 91.7 % / 84.9 % |
| 60 % / 40 % of the movement range | 86.1 % / 66.7 % | 91.2 % / 84.0 % |
| 3 poses/s / 1.5 poses/s (slow laptop) | 92.1 % / 45.5 % | 94.4 % / 92.8 % |
| Live combination (1.5x faster, 60 % range, 5 poses/s, jitter) | 77.8 % | 86.9 % |
| False counts: standing still with jitter / real getting-ready periods | 0 / 2.2 per min | 0.01 / 3.6 per min |

Arm abduction filmed side-on stays at 66 % (front / 45 deg: 100 %): the camera cannot see a sideways arm raise -
the app asks the patient to face the camera.

## Personal baseline with scoring v2 (Milestone 9)

The personal baseline (Milestone 4) lets a doctor accept a patient's own movement, e.g. a limited range of motion.
After scoring v2 it no longer did that: the shown score came from the general v2 model, so an accepted smaller range
was still reported ("Squat a little deeper - aim for about 70 deg") on most repetitions. The general score also
decided which repetitions became the baseline (>= 50; 5 needed). Now:

* **The doctor approves the repetitions** (tick boxes in the session view; outliers unticked by default). The score
  no longer decides; at least 5 are needed, and a new baseline replaces the old one.
* **v2 follows the baseline for the size of the movement** (`QualityModel.personalise`, mode `count`). The counting
  movement and duration are judged against the nearer of two references: the patient's approved baseline or the
  typical correct repetition. An accepted, smaller range is not a mistake, moving further towards normal is never
  penalised, and moving less than at baseline still is. Posture (trunk lean, knee alignment, arm path ...) is still
  judged against the physiotherapist-labelled references.
* Baseline repetitions are stored with all posture signals; personal counter limits use the live smoothing.
* **Doctor screens:** a "Personal baselines" card (since when, repetitions, baseline range, recent range, Clear).
  Progress and the PDF report show the range of motion in degrees against the baseline.

Simulated patients (`scripts/m9_baseline_eval.py`, leave-one-person-out, live counter; every REHAB24-6 repetition
scaled to 40 % of its range; baseline = a supervised session with 8 correct repetitions):

| 40 % range | No baseline | Old baseline | New baseline |
|---|---|---|---|
| Correct reps told to move further | 53 % | 22 % | 6 % |
| Correct reps called good | 88 % | 88 % | 91 % |
| Incorrect reps corrected | 32 % | 24 % | 27 % |
| Repetitions counted (recall) | 88.7 % | 92.3 % | 93.3 % |
| Baseline could be set | - | 92 % | 96 % |

At the full range a baseline changes almost nothing (incorrect corrected 66.5 % -> 66.7 %). Shrinking whole
repetitions also shrinks their mistakes, so this simulation underrates error detection for limited-range patients.
On a real squat recording at half range (`app/tests/test_baseline.py`), flagged correct repetitions drop from 58 % to
8 %, while a 30 deg forward lean is still flagged on every repetition.

### Updating the baseline as the patient improves (Milestone 12, `scripts/m12_baseline_update_eval.py`)

A baseline is a snapshot of one session. A patient whose range grows from 40 % to full range would keep being judged
against the old, smaller range until the doctor set a new baseline by hand. Now the app suggests the update:

* **Rule** (`app/server/baseline.py: update_due`): the patient's last **3** sessions of that exercise and side since
  the baseline (each with at least 5 repetitions) all moved at least **30 % and 8 deg** more than the baseline range.
  Only improvements - a smaller range is never adopted automatically.
* **Doctor screens:** "Needs attention" on the home page ("Squat: range +21 deg over 3 sessions - update the
  baseline?"), a notice on the patient's overview and the suggestion in the Baselines tab with links to the three
  sessions. **Update baseline** first shows exactly what would be saved (repetitions, new range); the new baseline
  comes from those sessions' repetitions - each session's default choice (outliers left out), half repetitions and
  repetitions the doctor marked incorrect left out, every session contributing equally (at most 15). **Not now**
  hides it until three newer sessions are again clearly beyond the baseline. Nothing changes until the doctor accepts;
  each update is in the audit log and the card shows "Updated from 22 deg ...".

**Choosing the rule (part A).** 55 simulated patients (every REHAB24-6 person, exercise and side; counter from other
people), 20 repeats each. A session at range level R is one of the person's recordings, every repetition scaled to
R x a day-to-day factor (sd 7 %, or 12 % as a stress test) x a repetition factor (sd 5 %), counted by the live
counter, the same camera in every session of a patient. 14,590 simulated patient histories:

| 3 sessions, 30 % and 8 deg (chosen) | |
|---|---|
| Patient does not change (40 / 60 / 100 % range, or one good day): suggested anyway | 4.6 % on average (2-3 % at 7 % day-to-day variation, 5-8 % at 12 %) |
| Range 40 % -> 60 % / 80 % / 100 %: suggested within 8 sessions | 72 % / 91 % / 97 % |
| Range 60 % -> 100 % | 88 % |
| Range rising steadily from 40 % to 100 % | 96 %, when the patient is at about 65 % |
| Suggested before the improvement happened | 1 % |

A suggestion comes 3 sessions after the improvement (the minimum). 20 % instead of 30 % caught the same improvements
with more false suggestions (6.4 %, at worst 12 %); 4 sessions instead of 3 halved them (2.4 %) at the cost of a
session's delay and fewer detections. Results are similar for front, 45 deg and side-on cameras (false 4.2 / 4.8 /
4.9 %); arm V-W (10 %) and arm abduction (7 %) vary most from day to day. Full grid: `results/m12/update_rule_grid.csv`.

**Does updating help (part B, as Milestone 9).** Baseline set at 40 % range, the patient now moves through the full
range; scored with the old baseline vs the updated one (built as the app suggests it):

| Baseline at 40 % range, patient now at full range | No baseline | Old baseline | Updated |
|---|---|---|---|
| Correct full-range reps flagged | 27.7 % | 31.4 % | 27.4 % |
| Median score of correct full-range reps | 90.1 | 85.2 | 90.0 |
| Incorrect full-range reps flagged | 68.5 % | 71.7 % | 68.0 % |
| Patient falls back to the old 40 % range: told to move further | 54 % | 2 % | 6 % |

The old baseline costs a patient who improved about 5 points per correct repetition; the update removes that. It
only partly restores "move further" feedback for a patient who slips back to the old range (2 % -> 6 %) - the in-session
half-repetition check (below) covers slipping within a session. Counting is the same with either baseline (recall 98 %).
The simulation scales whole repetitions and has no real day-to-day data, so the false-suggestion rate is an estimate;
the doctor confirms every update.

### KIMORE RGB videos as doctor-created exercises (Milestone 14, `scripts/m14_kimore_custom_eval.py`)

Six correct KIMORE videos (experts with the top clinical score; no training on KIMORE) were uploaded through the API
exactly as a doctor's recording from a video file, built, published and prescribed; another expert's video of the
same exercise was then played into a patient's live session over the WebSocket. Rep counts were read by hand from
movement plots (KIMORE does not annotate repetitions; a lateral tilt counts each tilt).

| Exercise (doctor) | Found / stated | Self-check | Other expert as patient: counted / true, mean score |
|---|---|---|---|
| Lifting of the arms (E_ID11) | 6 / 6 | 6 of 6, published | 6 / 6, 91 |
| Lifting of the arms (E_ID12) | 5 / 5 | 5 of 5, published | 5 / 6, 93 |
| Lateral tilt of the trunk (E_ID12) | 10 / 10 | 11 of 10 - not published | - |
| Trunk rotation (E_ID12) | 7 / 7 | 7 of 7, published | 6 / about 5, 76 |
| Pelvis rotation (E_ID1) | 10 / 10 | 10 of 10, published | 11 / about 11, 81 |
| Squat (E_ID1) | 6 / 6 | 6 of 6, published | 6 / 6, **20** |
| Squat, upper-body posture and "joints kept still" switched off | 6 / 6 | 6 of 6, published | 6 / 6, 57 |

What the test found, and what changed:

* **Side bends and twists** could not be recorded: the trunk region offered only forward lean and hip angles, so
  KIMORE's were counted on a hip angle. A twist signal (shoulders against hips, `trunk_rot`, appended to the posture
  signals so stored rows keep their columns) was added, and a trunk exercise may now count on the sideways bend,
  twist or forward bend. Trunk rotation now counts on the twist (7 of 7); the side tilt finds all 10 tilts but the
  self-check replay counts 11, so it is still not published.
* **One demonstration defines "correct" narrowly:** the doctor squatted shallowly (knee 100°) and upright (3° lean)
  holding a bar; the other expert squatted deeper (62°) with a normal 45° lean and every repetition was flagged.
  The doctor can now switch off what may differ (movement size, upper-body posture, joints kept still, pace, both
  sides even, movement path); with posture and "kept still" off the same repetitions score 57 (still flagged: a
  much deeper squat, slower, arms moving differently - those switches decide that too).
* **Another exercise was counted** (scored low, but counted). Each repetition of a doctor-created exercise is now
  compared with the doctor's: a joint the doctor kept still moving > 50° more, or a movement profile unlike theirs
  (cosine < 0.6). Three such repetitions in a row are taken back and the patient hears "That doesn't look like
  <exercise>". `scripts/m14_wrong_exercise_eval.py` (one front recording per REHAB24-6 exercise and the KIMORE
  videos as doctors; every other recording replayed): **0 of 898 repetitions of other people doing the same
  exercise taken back**, 45 % (REHAB24-6) and 29 % (KIMORE) of other exercises' repetitions taken back; the rest
  are exercises moving the same joints (they still score low). The thresholds were chosen on this data.
* **A wrong stated number** steered the analysis: the counting movement is chosen to match it (26 instead of 27
  switched from the left knee to the right hip). The doctor can now change the number of a draft's recording (it is
  analysed again), and a clearly different count of the biggest movement (2 or more, another joint) is pointed out.
* **Movement path, shape and range of motion showed 0** for doctor-created exercises: these rows score a repetition
  against the spread of the references, and one doctor's repetitions are 10-60 x more alike than the built-in
  references (many people). They are now shown against a spread that lets the median correct repetition of another
  person score 75 (`scripts/m14_reference_spread_eval.py`); the form check, which gives the score, is unchanged.
  Sessions recorded before keep the values they were saved with.
* **Range of motion in the live feedback:** a patient raising the arm a fifth of the doctor's range heard "Good
  repetition" with 90+ (the form check lets people's ranges differ widely). Now a doctor-created exercise calls a
  repetition below half the demonstrated range a mistake ("Raise your arm higher (moved 30°, aim for about 95°)",
  score below 60; fewer than 1 in 12 repetitions of other people doing it fall there), and a built-in exercise caps
  such a repetition at 79 with the same message (10 % of physiotherapist-correct REHAB24-6 repetitions fall there, so
  it is not called wrong); below three quarters gives a "next time" tip. Not with a personal baseline.
* **Feedback:** a good repetition says something about it (full range with the degrees, a steady pace, "3 more to go",
  halfway) and never repeats the same words twice in a row; the end of each set is announced.
* **Demonstration:** the animated figure plays the doctor's whole set in real time instead of looping one repetition.
* **Prescriptions** can be edited (sets, repetitions, sessions per week, side, notes); changes are audit-logged.
* **Passwords:** hold the eye in a password field to see it.
* **PDF report** reads like a clinical progress report: patient and clinician details, a written summary with key
  figures, the programme, progress per exercise (score and range-of-motion chart, corrections), adherence chart,
  session log, observations generated from the data for the clinician to confirm, and a notes / plan / signature
  section.
* **Recording alone:** the start button was locked until the camera saw the doctor - impossible when the doctor is
  the one at the laptop. Start can always be clicked; recording then starts by itself once the camera sees the body
  part (spoken 5-4-3-2-1) and stops by itself when the doctor walks back to the laptop (the walk is cut off).
* **Full-HD video files were analysed at 1/12 of real time** (seeking to every frame). The video now plays and a
  pose is taken every 1/15 s as it is shown, slowed down only when the device cannot keep up; redrawing the
  skeleton over a playing video stalled software-rendered browsers, so it is drawn about 7 times a second and
  switched off if it stalls. The 173 s REHAB24-6 squat video: 27 of 27 repetitions found in about 3.5 minutes
  (before: about 35).

## Half repetitions and out-of-view joints

* **Half repetitions** (`scripts/m11_half_rep_eval.py`, models trained on other people): a half repetition used to score
  like a full one - the general model even rated them higher (median 91 vs 82), because people's normal range
  differs too much for a general range limit. Each repetition is now also compared with the patient's own recent
  full repetitions (median of the last 8; from the 4th repetition on). Below 60 % of it (leg abduction 50 %) the
  repetition is flagged, scored below 60, and the patient hears e.g. "Squat deeper - this one moved 38°, your others
  about 84°". The first 3 repetitions of a session still depend on the general model alone.

  | | Before | After |
  |---|---|---|
  | Half repetitions flagged | 23 % | 69 % |
  | Half repetitions scored 80 or more | 66 % | 26 % |
  | Correct repetitions flagged | 31.8 % | 34.3 % |
  | Physiotherapist-labelled incorrect repetitions flagged | 68.4 % | 69.8 % |

  Subtle mistakes (the physiotherapists' labels) are still judged by the v2 model, AUC 0.77: some incorrect
  repetitions still score high and some correct ones low.
* **Joints out of the picture:** MediaPipe still guesses joints it cannot see (the legs of someone sitting close to
  a laptop); the guesses wobble and were counted as repetitions (2-6 in 28 s of sitting still). The browser now
  sends how well each joint is seen; while the joints an exercise is counted on are not in the picture, nothing is
  counted or scored and the patient is told "Counting paused: I can't see your legs". On all 130 REHAB24-6
  recordings (front, 45°, side-on) no repetition was lost; at most 2 % of a recording's frames were paused.
* **Joints out of the picture when the doctor records an exercise** (Milestone 13,
  `scripts/m13_recording_visibility_eval.py`): the recording screen lacked the same check. A doctor sitting close to
  the laptop "recorded" 8 squats: the guessed hips moved 8.5° and were taken as the moving joints (the "too small"
  and "unsteady" warnings did not stop it). The browser now sends visibility with recordings too; joints outside
  the picture in more than 20 % of the poses cannot become the counting joints, and when none of the chosen body
  region is in the picture the recording is refused and nothing is saved ("I couldn't see your legs and hips..."). A
  mistake recording is refused the same way when the exercise's counting joints are out of view. Only "outside the
  picture" counts: excluding joints that are in the picture but hidden (the far arm in a side-on video) made
  counting slightly worse, while with this rule all 130 REHAB24-6 recordings, as doctor recordings, are analysed
  exactly as before (none refused, same repetitions, same joints). Recordings made before keep their old analysis.
* **Exercising the wrong arm** (Milestone 13, `scripts/m13_wrong_side_eval.py`): with an exercise prescribed for one
  side, only that side is counted; a patient raising the other arm saw nothing happen. A second counter now
  watches the other side; after two repetitions there with none on the prescribed side the patient sees and hears
  "I'm counting your right arm - please use your right arm" (at most every 6 s). Every one-sided REHAB24-6
  recording replayed with the side the person used and with the other side prescribed:

  | | Hint with the correct side (false alarm) | Hint with the other side prescribed |
  |---|---|---|
  | Arm abduction, front / 45° | 0 of 9 / 0 of 8 | 9 of 9 / 8 of 8 |
  | Arm abduction, side-on | 2 of 9 | 5 of 9 |
  | Leg abduction, lunge | 0 of 42 | 1 of 42 |

  In side-on videos the hidden arm's guessed angles follow the moving arm, so repetitions of the wrong arm are often
  counted anyway. Leg abduction and lunges are counted on either leg already (they move both hips / both knees).
* **Managing sessions and programs:** a patient can start a session over (nothing saved), do it again, or delete
  their own session for 24 hours; the doctor can delete any session of their patients and remove an exercise from a
  patient's program (sessions already done stay in the history). A doctor-created exercise can be deleted while no
  patient has done it (its prescriptions are removed with it); afterwards it can be archived. Every deletion is
  written to the audit log.

## Doctor-created exercises (Milestone 8)

Besides the six built-in exercises, a doctor can **create an exercise by performing it in front of the webcam**
(Exercise library -> Create an exercise). Design and analysis: [docs/custom_exercises_design.md](docs/custom_exercises_design.md).

1. **Describe it:** name, instructions, the body part it trains, one side or both (and which side you demonstrate),
   camera position.
2. **Record it:** do about 8 slow, correct repetitions. A video file can replace the webcam. As for patients, only
   body landmarks leave the browser, never video.
3. **Review it:** the system finds the repetitions and shows what it counts on (e.g. "right knee + left knee"). A graph
   of the movement shades each repetition, synced to your video: click a repetition to watch it, or play all the
   ticked ones. The video stays in your browser tab (a webcam recording can be saved to your computer and reopened
   later). Untick any repetition that should not be a reference.
4. **Optional extra recordings:** a "typical mistake" with the correction the patient
   should hear.
5. **Build:** your own recording is replayed through the live system as a self-check (repetitions counted, scored
   as good, mistakes recognised).
6. **Test and publish:** "Try it live", then publish. Published exercises are prescribed like the built-in ones and
   can be shared with colleagues. Patients see an animated figure of your movement as the demonstration.

A recorded exercise goes through the same live engine, counter, references, personal baseline, progress and reports
as the built-in ones. What is different:

* **Counting** uses a weighted combination of the chosen body part's joints. The weights are the dominant direction
  of the *average* repetition, so movements that do not repeat with every repetition (fidgeting, arm swing)
  average out. Asking for the body part matters: choosing "the most repetitive signal" by itself picked side effects
  (pelvis tilt, arm swing) that count the doctor but not the patients.
* **Form checks** compare each repetition with yours: range of motion, trunk/hip compensation, joints that should
  stay still, left-right symmetry, tempo, movement path.
  * Their tolerances are the typical person-to-person spread of correct repetitions, learned on REHAB24-6.
  * How much each check matters was learned from physiotherapist labels of *other* exercises. Only deviations that
    count against a repetition are used.
  * A check far beyond its tolerance always triggers its correction.
  * A recorded typical mistake names the problem in your words; it never flags a repetition on its own.
* **Learning stage.** Subtle mistakes need examples. When reviewing a patient's session you can mark repetitions
  correct or incorrect. With 40 judged repetitions (10 incorrect, 2+ patients), the same supervised model as the
  built-in exercises is trained for the exercise.

**How good is a recorded exercise?** Every built-in exercise was treated as new (`scripts/m8_custom_eval.py`):
* **Doctors:** 70 recordings of one person's correct repetitions, filmed from the front or at 45°.
* **Patients:** everyone else, counted under the Milestone 7 live conditions and scored against the
  physiotherapists' labels.
* **Tolerances:** learned without the exercise being evaluated.

| | Built-in | Recorded by the doctor |
|---|---|---|
| Repetitions found, as recorded / live combination / 1.5 poses/s | 94.8 / 86.9 / 92.8 % | 91.9 / 83.7 / 89.6 % |
| Precision of the count | 91.2 % | 90.5 % |
| False counts while getting ready / standing still | 3.6 / 0.01 per min | 3.5 / 0.15 per min |
| Mistakes put into correct repetitions and caught: 20° forward lean / 15° sideways lean / twice as fast / half range | 69 / 58 / 28 / 19 % | 71 / 57 / 36 / 15 % |
| Physiotherapist-labelled mistakes: AUC / incorrect corrected / correct called good | 0.77 / 66 % / 73 % | 0.63 / 41 % / 68 % |
| ... after the doctor judged repetitions of 2 / 4 / 6 patients (learning stage, AUC) | | 0.69 / 0.72 / 0.74 |

* The recording found the stated number of repetitions in 96 % of recordings.
* **Counting:** close to the built-in exercises.
* **Clear mistakes:** a lean, rushing, compensation are caught as well as by the built-in exercises.
* **Subtle mistakes:** the kind REHAB24-6's physiotherapists labelled are caught less often until the doctor has
  judged some patients' repetitions. Without examples no method we tried got beyond AUC 0.63 from one
  demonstration (design document, section 2.2).
* **Per exercise:** results vary. Arm abduction's labelled mistakes are not seen at all without examples, and
  lunges and squats are judged strictly; the strictness setting and the personal baseline adjust this.
* **Recorded mistakes:** a demonstrated forward lean gave 41 % of the caught leaning repetitions your own wording.
  It gave the wrong wording to 6 % of correct repetitions, and to 26 % in squats, where leaning forward is part of
  the movement.

### Does a second camera view help? (`scripts/m10_multiview_eval.py`)

REHAB24-6 filmed each session from the front and from the side at the same time. The doctor's front recording alone
was compared with front + side (what the former "Add a camera view" option did: all repetitions pooled), and with the side recording
used only for patients filmed side-on ("matched"). 42 doctors, everyone else as patients through the live engine:

| Patients from all angles | Front only | Front + side (pooled) | Matched to the patient's angle |
|---|---|---|---|
| AUC, correct vs incorrect (physiotherapist labels) | 0.659 | 0.660 | 0.661 |
| Correct repetitions called good | 75.6 % | 87.1 % | 76.6 % |
| Incorrect repetitions corrected | 38.1 % | 27.5 % | 40.2 % |
| Repetitions found, as recorded / live combination | 90.9 / 82.7 % | 91.3 / 83.2 % | 91.7 / 84.0 % |
| ... patients filmed side-on | 87.9 / 77.6 % | 88.9 / 79.0 % | 89.8 / 80.7 % |
| Precision of the count | 89.3 % | 88.8 % | 88.3 % |

* **Judging form does not improve** (AUC differences of 0.001-0.002; better for about half the doctors, p > 0.7).
* **Pooling only makes the form check more lenient:** the doctor's repetitions look more varied across two angles, so
  the tolerances widen. It catches 11 points fewer incorrect repetitions; "Lenient" strictness has the same effect.
* **Counting gains a little for side-on patients** (+1-2.4 points, p < 0.01), at a small cost in precision. Asking
  patients to face the camera or turn 45° gains more (side-on 87.9 % vs front 93.1 %).
* The front recording's counter could not cut 5 of 47 side recordings into repetitions.
* **Decision:** the "Add a camera view" option was removed; an exercise has one recording (front or 45°). Extra
  views recorded before are shown as "not used" and left out when the exercise is rebuilt.

## Milestones

| # | Content | Deliverables |
|---|---|---|
| 1 | Datasets, MediaPipe pipeline, normalisation, joint-angle validation | `deliverables/M1/` |
| 2 | Repetition counter, DTW + NCC scoring, multi-factor score, feedback | `deliverables/M2/` |
| 3 | Web platform: backend API, doctor portal, patient portal, live feedback, security | `deliverables/M3/` |
| 4 | Personal baselines, progress tracking, PDF reports | `deliverables/M4/` |
| 5 | Testing, robustness, speed, deployment, documentation | `deliverables/M5/` (+ `RehabNet_User_Guide`) |
| 6 | Scoring v2: posture signals + classifier from physiotherapist labels | this README, `results/m6/` |
| 7 | Live repetition counting (slow devices, adaptive counter, side detection) | this README, `results/m7/` |
| 8 | Doctor-created exercises (record, review, publish, learning stage) | this README, `docs/custom_exercises_design.md`, `results/m8/` |
| 9 | Personal baseline reworked for scoring v2 | this README, `results/m9/` |
| 10 | Recording review synced to video; second camera view evaluated (removed) | this README, `results/m10/` |
| 11 | Half repetitions, out-of-view joints, session and program management | this README, `results/m11/` |
| 12 | Baseline update suggestions as the patient improves | this README, `results/m12/` |
| 13 | Recording needs the joints in view; wrong-arm hint | this README, `results/m13/` |
| 14 | KIMORE RGB videos as doctor-created exercises; trunk twists and side bends, check switches, other exercises not counted, faster video files | this README, `results/m14/` |
| 15 | Data protection for the DPDP Act: consent, My data, encryption of all health fields, access log, retention, administrator | `docs/DATA_PROTECTION.md` |

All five milestones are done; each folder holds the report and slides as .docx/.pptx and .pdf.
`deliverables/Final/` holds a 12-slide final-review deck (HTML + PDF; also imported into Adobe Express).
Rebuild documents with `scripts/m*_deliverables.py`, then `tools/to_pdf.ps1 -Folders deliverables\M<n>` (needs Word/PowerPoint).

## Layout

```
app/server/      FastAPI app: main.py (API + WebSocket), engine.py (live session), security.py, db.py,
                 baseline.py, progress.py, reports.py, privacy.py + privacy_notice.py (data protection)
app/web/         single-page web app (no build step) + vendored MediaPipe for offline use + demo media
app/tests/       API / end-to-end tests  ->  .venv\Scripts\python -m pytest app/tests -q
app/build_references.py, app/seed.py
rehabnet/core/   pose, normalisation, angles, exercises, repetition counter, scoring, feedback
scripts/         experiments for each milestone (m1_* … m5_*) and Kaggle jobs
tools/           report/slide builder, Kaggle job packer, HTTPS certificate tool
```

## Deployment

The server is a standard ASGI app with a `Dockerfile` (no MediaPipe needed server-side):

```powershell
docker build -t rehabnet .
docker run -p 8000:8000 -v rehabnet-data:/data -e REHABNET_JWT_SECRET=<random> -e REHABNET_DATA_KEY=<fernet key> rehabnet
```

Run it behind HTTPS (cloud load balancer such as Google Cloud Run / AWS App Runner, or a reverse proxy with a real
certificate). Set `REHABNET_DB_URL` to a PostgreSQL URL for a managed database; SQLite is used otherwise.
The data key can be created with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.

## Data and licences

* REHAB24-6 — Černek, Sedmidubsky, Budikova, SISAP 2024, doi:10.5281/zenodo.13305826, CC BY-NC 4.0 (non-commercial).
  Downloaded to `data/rehab24_6/` by the Milestone 1 scripts; the demo videos in `app/web/media/samples/` come from it.
* KIMORE and UI-PRMD skeletons — Rehab-Pile release (Ismail-Fawaz et al., arXiv:2507.21018).
* MediaPipe Tasks (Apache 2.0) is vendored in `app/web/vendor/mediapipe/`.

RehabNet supports, but does not replace, clinical judgement.
