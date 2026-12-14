# Doctor-created exercises - design (Milestone 8)

Goal: besides the six built-in exercises, a doctor can create an exercise by performing it in front of the webcam.
The recorded repetitions become the reference that counts and scores the patients it is prescribed to, and it should
work as close to the built-in exercises as the data allows. This document records the analysis done before writing
the feature, the design that follows from it, and how it is validated.

## 1. What a built-in exercise has and a recorded one does not

| | Built-in (REHAB24-6) | Recorded by the doctor |
|---|---|---|
| Definition (counting joint, key / still joints, side) | hand-written | must be derived automatically |
| Reference repetitions | ~80, 9 people, front/45/side views | ~5-15, 1 person, 1 view |
| Correct / incorrect labels | physiotherapist labels for every rep | none (at first) |
| Scoring | v1 (DTW) + v2 classifier trained on labels | must work without labels |
| Demonstration | video clip | must be produced from the recording |

## 2. Analysis (feasibility checks on REHAB24-6, before any feature code)

Each built-in exercise was treated as if it were new: one person's run of correct repetitions in one camera
stream (120 such "doctor recordings") is the only input, and everyone else's recordings are counted/scored with
what is built from it. Scripts: `scripts/m8_custom_eval.py` (final), first checks in the session scratchpad.

### 2.1 Counting - which signal?

| Choice of counting signal (built from one recording) | Reps found | Precision |
|---|---|---|
| Built-in exercises (hand-picked joint, 8 people's thresholds) | 94.4 % | 91.3 % |
| Cleanest repetitive signal of all 46 signals | 85.1 % | 85.2 % |
| Biggest joint angle (both sides if both move) | 86.6 % | 86.7 % |
| Principal movement of all joint angles | 87.9 % | 88.9 % |
| **Doctor names the body region; rep-locked principal movement of that region's joints** | **90.7 %** | **90.6 %** |
| same, doctor filmed from the front | 91.7 % | 92.1 % |

Findings:
* Choosing the "best" signal from one recording picks side effects (pelvis tilt in push-ups, arm swing in squats and
  leg abduction): they repeat with every rep in the doctor's recording but not in other people's.
* Some people really do move their arms with every leg-abduction rep - no algorithm can tell from one recording
  which is "the exercise". One question to the doctor (arms / legs / trunk / whole body) removes it.
* Counting on a weighted combination of the region's joints (weights = dominant direction of the AVERAGE repetition,
  so fidgeting averages out) beats any single joint: a joint measured badly from the patient's camera angle is
  compensated by the others.
* The doctor states the number of repetitions performed; candidates that do not reproduce it are rejected.
* Profile (side-on) recordings are a little weaker -> the doctor is asked to record facing the camera or at 45 deg.

### 2.2 Scoring - what a single recording can and cannot do

AUC of the score for correct vs incorrect repetitions of NEW people (REHAB24-6 physiotherapist labels):

| Reference / method | AUC |
|---|---|
| Built-in v2 (classifier trained on labels, 8 people) | 0.77 |
| Built-in v1 (DTW etc. against 8 people's correct reps) | 0.68 |
| v1 against ONE person's correct reps | 0.62 |
| Distance of posture features from one person's reps | 0.60 |
| Exercise-independent "deviation -> incorrect" model learned on the other 5 exercises | 0.62 |
| + 5 recorded mistake repetitions of the doctor | 0.63 |
| Patient's own approved repetitions as reference | 0.60 |

Findings:
* REHAB24-6's "incorrect" repetitions are mostly subtle and of many kinds; without labels no reference-based method
  gets near the trained model. Promising the built-in quality for subtle errors without labels would be dishonest.
* What a single recording CAN check reliably are explicit, explainable criteria relative to the doctor's
  demonstration: range of motion, trunk / pelvis compensation, joints that should stay still, left-right symmetry,
  tempo, movement path. Their tolerances can be calibrated on REHAB24-6 (how far correct repetitions of new people
  deviate from one person's), and they are validated by injecting known mistakes into other people's correct
  repetitions (Section 5).
* The only route to the built-in quality on subtle errors is labels. Hence a learning stage: while reviewing
  sessions the doctor can mark repetitions correct / incorrect; once there are enough labels, the same supervised
  v2 model as the built-ins is trained for the custom exercise (validated by simulating growing label sets).

## 3. Design

### 3.1 Same code path as the built-ins
A custom exercise is an `Exercise` like the built-ins (registered at run time), so the live engine, counter,
personal baseline, side detection, progress, reports and assignments work unchanged. Differences live in data:
* `count_weights` (+ centre): counting signal = weighted combination of joint angles (built-ins: mean of their
  counting angles). Mirrored for the other side.
* `count_angle` = the main joints (largest weights): used for messages ("raise your right arm higher (moved 60 deg,
  aim for about 85 deg)") and the range check.
* `key_angles` (joints that move > 15 deg), `stability_angles` (region joints + trunk that stay still),
  `symmetric_pairs` (both sides move), `cues` (plain-language body-part names), side cue for one-sided exercises.

### 3.2 Recording (doctor's browser)
* Same camera + MediaPipe code as live sessions; the full pose model (warning below 15 poses/s); whole body in view.
* Only landmarks leave the device (no video), as for patients. The demonstration shown to patients is an animated
  figure drawn from the doctor's recorded landmarks.
* The doctor states: name, instructions, body region, number of repetitions, one side or both (auto-detected,
  can be overridden), and records facing the camera or at 45 deg. A video file can replace the webcam.
* Optional extra recordings: "typical mistake" demonstrations with the correction text the patient should hear.
  (An extra camera view was offered at first; pooling it into the references made the form check more lenient
  without judging better, so it was removed - README, "Does a second camera view help?".)

### 3.3 Analysis and gates (server, `rehabnet/core/custom.py`)
1. Landmarks -> the live engine's own signal pipeline (resampling, One-Euro smoothing, angles, posture signals).
2. Counting signal (2.1); repetitions cut by the live counter + trim, exactly as the built-in references.
3. Gates shown to the doctor: repetitions found = repetitions stated; at least 5 usable; each 0.8-15 s; movement
   well above jitter; shape outliers (DTW to the most typical repetition beyond median + 3 MAD) suggested for removal.
4. Doctor reviews: plot of the counting signal with the repetitions, per-repetition include boxes, detected joints
   and side in plain words.

### 3.4 Scoring of a custom exercise
`CustomQuality` (same interface as the v2 `QualityModel`):
* Checks, each a deviation of the repetition from the doctor's repetitions in units that include the typical
  person-to-person spread, with a limit calibrated on REHAB24-6 so that correct repetitions of new people rarely
  exceed it:
  range of the main movement (too small / too large), trunk forward / sideways lean, pelvis tilt, shoulder tilt,
  movement of joints that should stay still, left-right difference (two-sided exercises), tempo, movement path
  (v1 score against the doctor's repetitions), and the doctor's "typical mistake" templates (nearest template).
* Score: worst check -> 0-100 on the built-in scale (typical correct ~90, correction threshold 60). Feedback names
  the failing check in plain words, or the doctor's own text for a recorded mistake.
* Doctor-adjustable strictness (lenient / normal / strict) scales the limits.
* Learning stage: repetition labels from session reviews; with >= 40 labelled repetitions incl. >= 10 incorrect
  from >= 2 patients the supervised v2 model is trained for the exercise (same `QualityModel.fit`) and used,
  blended with the checks as for the built-ins.

### 3.5 Storage and API
* `custom_exercises` (owner, definition, status draft/published/archived, shared flag), `custom_recordings`
  (landmarks Fernet-encrypted, kind correct/mistake, stated reps, included reps), `rep_labels`.
* Built models in `app/data/custom/<key>/`, always rebuildable from the recordings.
* Endpoints: create / edit / record (over the session WebSocket in "record" mode) / analyse / build / test /
  publish / archive; assignments accept published custom exercises; the doctor can test a draft live.

## 4. Order of work
1. Core builder + simulation (counting, scoring with real labels, injected mistakes, learning curve).
2. Registry refactor (engine, pipeline, quality, feedback, baseline use the shared counting-signal helper).
3. Database + API + tests.
4. Doctor wizard (record, review, test, publish), assignment, patient demo figure.
5. End-to-end check in the browser; README.

## 5. Validation (results in `results/m8/`)

Final results: see the README section "Doctor-created exercises". Decisions taken from the validation:

* **Combining the checks.** The checks are combined by weights learned on the other exercises (AUC 0.63), not by
  "worst check wins" (0.59).
  * Weights are restricted to deviations that count against a repetition. Unrestricted, the labels "taught" that
    a smaller or slower repetition than the demonstration is more often correct: a trait of REHAB24-6's incorrect
    repetitions, not a rule.
* **Recorded mistakes** only name the problem of a repetition the checks flagged.
  * As independent detectors they fired on 19 % of other people's correct repetitions, even with the
    person-to-person spread taken into account.
  * The matching thresholds were chosen from data: fire on at most 5 % of correct repetitions of new people.
* **Counter.** Its minimum swing is 10 % of the doctor's movement (built-in: 15 %): one person's amplitude is a
  less certain reference, and a missed good repetition costs more than a rare extra count.

* Counting under the Milestone 7 live conditions: custom vs built-in.
* Scoring with REHAB24-6 labels: AUC, correct reps called good, incorrect reps corrected - custom vs built-in.
* Injected mistakes into other people's correct repetitions (forward lean, sideways lean, half range, double speed):
  detection rate and false alarms - custom vs built-in.
* Learning stage: AUC as labelled repetitions accumulate.
