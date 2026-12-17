"""Exercise library: which joint angles matter for each exercise and how repetitions are counted.

Angle names use 'S' for the side the patient is exercising and 'O' for the other side; they are resolved with
`resolve(ex, side)`. Bilateral exercises use plain names. These definitions drive the repetition counter, the
scoring engine and the feedback messages, both for the datasets and for the app's exercise library.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .angles import ANGLE_NAMES


@dataclass
class Exercise:
    key: str
    name: str
    key_angles: list[str]            # angles that should move / be controlled (S/O placeholders allowed)
    count_angle: list[str]           # angle(s) averaged to make the repetition signal
    stability_angles: list[str] = field(default_factory=lambda: ["trunk_lean"])  # should stay still
    symmetric_pairs: list[tuple[str, str]] = field(default_factory=list)          # for symmetry checks
    sided: bool = False
    instructions: str = ""
    cues: dict[str, str] = field(default_factory=dict)  # angle -> plain-language body part for feedback
    # Doctor-created exercises (Milestone 8, rehabnet/core/custom.py). The counting signal is a weighted combination
    # of the joint angles (ANGLE_NAMES order, canonical side 'r' = the exercising side) instead of the mean of
    # count_angle; count_angle then names the main joints (messages, range check).
    count_weights: list | None = None
    count_center: list | None = None
    side_cue: tuple | None = None        # (signal with {s}, 'range' | 'mean') for automatic side detection
    region: str | None = None            # 'arms' | 'legs' | 'trunk' | 'whole'
    custom: bool = False
    view: str = "front"                  # recommended camera view


SIDE_ANGLE = {"shoulder": "{}_shoulder", "elbow": "{}_elbow", "hip": "{}_hip", "knee": "{}_knee"}

EXERCISES: dict[str, Exercise] = {
    "arm_abduction": Exercise(
        "arm_abduction", "Arm abduction", key_angles=["S_shoulder", "S_elbow", "trunk_lean"], count_angle=["S_shoulder"],
        stability_angles=["trunk_lean"], sided=True,
        instructions="Stand facing the camera. Raise your straight arm sideways up to shoulder height or above, then lower it slowly.",
        cues={"S_shoulder": "arm", "S_elbow": "elbow (keep it straight)", "trunk_lean": "upper body (keep it upright)"}),
    "arm_vw": Exercise(
        "arm_vw", "Arm V-W raise", key_angles=["l_shoulder", "r_shoulder", "l_elbow", "r_elbow"],
        count_angle=["l_elbow", "r_elbow"], symmetric_pairs=[("l_shoulder", "r_shoulder"), ("l_elbow", "r_elbow")],
        instructions="Arms straight up in a V, then pull elbows down into a W with hands up. Move both arms together.",
        cues={"l_shoulder": "left arm", "r_shoulder": "right arm", "l_elbow": "left elbow", "r_elbow": "right elbow"}),
    "pushup_table": Exercise(
        "pushup_table", "Push-up against a table", key_angles=["l_elbow", "r_elbow", "l_hip", "r_hip"],
        count_angle=["l_elbow", "r_elbow"], stability_angles=["l_hip", "r_hip"],
        symmetric_pairs=[("l_elbow", "r_elbow")],
        instructions="Hands on the table, body straight. Bend the elbows to lower your chest, then push back up.",
        cues={"l_elbow": "left elbow", "r_elbow": "right elbow", "l_hip": "hips (keep body straight)", "r_hip": "hips (keep body straight)"}),
    "leg_abduction": Exercise(
        "leg_abduction", "Leg abduction", key_angles=["hip_abd_S", "S_knee", "trunk_lean"], count_angle=["thigh_spread"],
        stability_angles=["trunk_lean", "O_knee"], sided=True,
        instructions="Stand tall. Lift your straight leg out to the side, then lower it slowly. Do not lean your body.",
        cues={"hip_abd_S": "leg", "S_knee": "knee (keep it straight)", "trunk_lean": "upper body (keep it upright)",
              "O_knee": "standing knee"}),
    "lunge": Exercise(
        "lunge", "Lunge", key_angles=["S_knee", "O_knee", "S_hip", "trunk_lean"], count_angle=["S_knee", "O_knee"],
        stability_angles=["trunk_lean"], sided=True,
        instructions="Step forward. Lower the back knee towards the floor while the front knee stays at a right angle.",
        cues={"S_knee": "front knee", "O_knee": "back knee", "S_hip": "front hip", "trunk_lean": "upper body (keep it upright)"}),
    "squat": Exercise(
        "squat", "Squat", key_angles=["l_knee", "r_knee", "l_hip", "r_hip", "trunk_lean"], count_angle=["l_knee", "r_knee"],
        stability_angles=["trunk_lean"], symmetric_pairs=[("l_knee", "r_knee")],
        instructions="Feet shoulder-width apart. Bend knees and hips to sit back, keep your chest up, then stand up.",
        cues={"l_knee": "left knee", "r_knee": "right knee", "l_hip": "hips", "r_hip": "hips", "trunk_lean": "chest (keep it up)"}),
}

# for one-sided exercises without a prescribed side: (signal, statistic) over the first repetition that is larger on the
# exercising side - the moving shoulder, the lifted foot, the front foot. Chosen on REHAB24-6 (23/26, 23/24, 18/18
# recordings correct; scripts/m7_counter_stress.py). "{s}" = side; signals from geometry.SIGNAL_NAMES.
SIDE_CUE = {"arm_abduction": ("{s}_shoulder", "range"), "leg_abduction": ("{s}_foot_up", "range"),
            "lunge": ("{s}_ankle_fwd", "mean")}

# REHAB24-6 exercise id -> library key, and its subtype text -> side
REHAB24 = {1: "arm_abduction", 2: "arm_vw", 3: "pushup_table", 4: "leg_abduction", 5: "lunge", 6: "squat"}


def side_from_subtype(subtype) -> str | None:
    if not isinstance(subtype, str):
        return None
    return "l" if "left" in subtype else ("r" if "right" in subtype else None)


def resolve(name: str, side: str | None) -> str:
    """'S_knee' -> 'l_knee' for side 'l'; 'hip_abd_S' -> 'hip_abd_l'; plain names unchanged."""
    s = side or "r"
    o = "l" if s == "r" else "r"
    if name.startswith("S_"):
        return f"{s}_{name[2:]}"
    if name.startswith("O_"):
        return f"{o}_{name[2:]}"
    if name.endswith("_S"):
        return name[:-1] + s
    if name.endswith("_O"):
        return name[:-1] + o
    return name


def angle_index(names, side):
    return [ANGLE_NAMES.index(resolve(n, side)) for n in names]


# ------------------------------------------------------------------ registry (built-in + doctor-created exercises)
CUSTOM: dict[str, Exercise] = {}


def get_exercise(key: str) -> Exercise:
    """A built-in exercise or a registered doctor-created one (KeyError if unknown)."""
    if key in EXERCISES:
        return EXERCISES[key]
    return CUSTOM[key]


def ex_of(exercise) -> Exercise:
    return exercise if isinstance(exercise, Exercise) else get_exercise(exercise)


def register_custom(ex: Exercise) -> None:
    CUSTOM[ex.key] = ex


def unregister_custom(key: str) -> None:
    CUSTOM.pop(key, None)


def is_known(key: str) -> bool:
    return key in EXERCISES or key in CUSTOM


# side-swapping of angle columns (left <-> right), used to mirror counting weights
def _swap(n: str) -> str:
    if n.startswith("l_"):
        return "r_" + n[2:]
    if n.startswith("r_"):
        return "l_" + n[2:]
    if n.endswith("_l"):
        return n[:-1] + "r"
    if n.endswith("_r"):
        return n[:-1] + "l"
    return n


ANGLE_MIRROR = [ANGLE_NAMES.index(_swap(n)) for n in ANGLE_NAMES]
NA = len(ANGLE_NAMES)


def count_weights(ex: Exercise, side):
    """(weights, centre) of a weighted counting signal for the given side, or None for the built-in mean of
    count_angle. Weights are stored for the canonical side 'r'; the left side uses them mirrored."""
    if ex.count_weights is None:
        return None
    w, c = np.asarray(ex.count_weights, float), np.asarray(ex.count_center, float)
    if ex.sided and side == "l":
        if len(w) > NA:        # weights over joint angles AND posture signals (doctor-created trunk exercises)
            from .geometry import MIRROR_IDX, MIRROR_SIGN
            n = len(w)
            w, c = w[MIRROR_IDX[:n]] * MIRROR_SIGN[:n], c[MIRROR_IDX[:n]] * MIRROR_SIGN[:n]
        else:
            w, c = w[ANGLE_MIRROR], c[ANGLE_MIRROR]
    return w, c


def count_series(exercise, A, side) -> np.ndarray:
    """The repetition-counting signal of a (T, >= len(ANGLE_NAMES)) array whose first columns are ANGLE_NAMES."""
    ex = ex_of(exercise)
    A = np.asarray(A, float)
    wc = count_weights(ex, side)
    if wc is None:
        return np.nanmean(A[:, angle_index(ex.count_angle, side)], 1)
    w, c = wc
    n = len(w)
    if A.shape[1] < n:         # rows stored before a posture signal was appended: unknown = the centre
        A = np.hstack([A, np.full((A.shape[0], n - A.shape[1]), np.nan)])
    X = A[:, :n]
    return (np.where(np.isfinite(X), X, c) - c) @ w


def count_value(exercise, a, side) -> float:
    """count_series for one sample (a: one 10 Hz row - joint angles, then the posture signals)."""
    return float(count_series(exercise, np.asarray(a, float)[None, :], side)[0])


def exercise_name(key: str) -> str:
    """Display name; an unknown key (e.g. a deleted custom exercise) shows as 'Custom exercise'."""
    try:
        return get_exercise(key).name
    except KeyError:
        return "Custom exercise"


def side_cue(exercise):
    ex = ex_of(exercise)
    return ex.side_cue if ex.side_cue else SIDE_CUE.get(ex.key)
