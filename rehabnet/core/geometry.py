"""Body-frame posture signals from MediaPipe world landmarks (used by the v2 quality model).

Joint angles (angles.py) do not see several typical exercise mistakes: raising the arm forwards instead of
sideways, knees caving in, the knee travelling past the toes, heels lifting, leaning sideways vs forwards. These
signals measure them in a coordinate frame attached to the body, so they do not depend on where the camera stands:

  x  : from the right hip to the left hip
  up : the trunk axis (pelvis -> neck), made perpendicular to x
  fwd: x cross up, oriented so the nose is in front
Distances are divided by the trunk length. Per side ('l'/'r') lateral quantities are measured OUTWARDS, so left and
right signals mirror into each other by swapping names; the few signed lateral signals are negated when mirrored.
Gravity: MediaPipe world y points down (camera held upright), used for the lean / tilt signals.
"""
from __future__ import annotations

import numpy as np

from .angles import ANGLE_NAMES

LM = dict(nose=0, l_shoulder=11, r_shoulder=12, l_elbow=13, r_elbow=14, l_wrist=15, r_wrist=16, l_hip=23, r_hip=24,
          l_knee=25, r_knee=26, l_ankle=27, r_ankle=28, l_heel=29, r_heel=30, l_foot=31, r_foot=32)

EXTRA_NAMES = []
for _s in ("l", "r"):
    EXTRA_NAMES += [f"{_s}_wrist_out", f"{_s}_wrist_fwd", f"{_s}_wrist_up", f"{_s}_elbow_out", f"{_s}_elbow_fwd",
                    f"{_s}_elbow_up", f"{_s}_arm_plane", f"{_s}_knee_out", f"{_s}_knee_fwd", f"{_s}_ankle_out",
                    f"{_s}_ankle_fwd", f"{_s}_knee_over_toe", f"{_s}_heel_lift", f"{_s}_foot_up"]
EXTRA_NAMES += ["knee_width_ratio", "trunk_fwd", "trunk_side", "pelvis_tilt", "shoulder_tilt", "head_fwd"]
M9_WIDTH = len(ANGLE_NAMES) + len(EXTRA_NAMES)     # rows stored from Milestone 9 to 13 have this many columns
# Milestone 14: twist of the shoulders against the hips (degrees, + = left shoulder forward), so a doctor can record
# a trunk rotation; appended last, so older stored rows keep their columns (pad_signals)
EXTRA_NAMES += ["trunk_rot"]
SIGNAL_NAMES = ANGLE_NAMES + EXTRA_NAMES
NEGATE_ON_MIRROR = {"trunk_side", "pelvis_tilt", "shoulder_tilt", "trunk_rot"}


def pad_signals(A) -> np.ndarray:
    """Rows stored before a signal was appended: missing columns as NaN (unknown)."""
    A = np.asarray(A, float)
    if A.ndim == 2 and A.shape[1] < len(SIGNAL_NAMES):
        A = np.hstack([A, np.full((A.shape[0], len(SIGNAL_NAMES) - A.shape[1]), np.nan)])
    return A


def _swap(n):
    if n.startswith("l_"):
        return "r_" + n[2:]
    if n.startswith("r_"):
        return "l_" + n[2:]
    if n.endswith("_l"):
        return n[:-1] + "r"
    if n.endswith("_r"):
        return n[:-1] + "l"
    return n


MIRROR_IDX = [SIGNAL_NAMES.index(_swap(n)) for n in SIGNAL_NAMES]
MIRROR_SIGN = np.array([-1.0 if n in NEGATE_ON_MIRROR else 1.0 for n in SIGNAL_NAMES])


def mirror_signals(S: np.ndarray) -> np.ndarray:
    S = np.asarray(S)
    n = S.shape[-1]
    idx = MIRROR_IDX[:n]
    if n > len(ANGLE_NAMES) and max(idx) < n:     # today's rows, or rows stored before a signal was appended
        return S[..., idx] * MIRROR_SIGN[:n]
    return S[..., idx]


def _unit(v):
    return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-9)


def extra_signals(w: np.ndarray) -> np.ndarray:
    """w: (T, 33, 3) MediaPipe world landmarks (metres, y down). Returns (T, len(EXTRA_NAMES))."""
    w = np.asarray(w, float)
    P = {k: w[:, i] for k, i in LM.items()}
    pelvis = 0.5 * (P["l_hip"] + P["r_hip"])
    neck = 0.5 * (P["l_shoulder"] + P["r_shoulder"])
    trunk = neck - pelvis
    L = np.linalg.norm(trunk, axis=-1, keepdims=True) + 1e-9
    x = _unit(P["l_hip"] - P["r_hip"])
    up = _unit(trunk - np.sum(trunk * x, -1, keepdims=True) * x)
    fwd = _unit(np.cross(x, up))
    flip = np.sign(np.sum((P["nose"] - neck) * fwd, -1, keepdims=True))
    flip[flip == 0] = 1
    fwd = fwd * flip

    def comp(v, axis):
        return np.sum(v * axis, -1) / L[:, 0]

    cols = []
    for s, o in (("l", 1.0), ("r", -1.0)):
        sh, el, wr = P[f"{s}_shoulder"], P[f"{s}_elbow"], P[f"{s}_wrist"]
        hip, kn, an = P[f"{s}_hip"], P[f"{s}_knee"], P[f"{s}_ankle"]
        he, ft = P[f"{s}_heel"], P[f"{s}_foot"]
        arm = el - sh
        cols += [o * comp(wr - sh, x), comp(wr - sh, fwd), comp(wr - sh, up),
                 o * comp(arm, x), comp(arm, fwd), comp(arm, up),
                 np.degrees(np.arctan2(np.sum(arm * fwd, -1), np.abs(np.sum(arm * x, -1)) + 1e-9)),
                 o * comp(kn - hip, x), comp(kn - hip, fwd), o * comp(an - hip, x), comp(an - hip, fwd),
                 comp(kn - an, fwd), comp(he - ft, up), comp(ft - pelvis, up)]
    kw = np.abs(np.sum((P["l_knee"] - P["r_knee"]) * x, -1))
    aw = np.abs(np.sum((P["l_ankle"] - P["r_ankle"]) * x, -1))
    cols.append(kw / (aw + 0.05 * L[:, 0]))
    g = np.array([0.0, -1.0, 0.0])                       # gravity 'up' in MediaPipe world coordinates
    hf = _unit(fwd - np.sum(fwd * g, -1, keepdims=True) * g)
    hx = _unit(x - np.sum(x * g, -1, keepdims=True) * g)
    tg = np.sum(trunk * g, -1)
    cols.append(np.degrees(np.arctan2(np.sum(trunk * hf, -1), tg)))
    cols.append(np.degrees(np.arctan2(np.sum(trunk * hx, -1), tg)))
    hip_axis = P["l_hip"] - P["r_hip"]
    sh_axis = P["l_shoulder"] - P["r_shoulder"]
    cols.append(np.degrees(np.arctan2(np.sum(hip_axis * g, -1), np.linalg.norm(hip_axis, axis=-1))))
    cols.append(np.degrees(np.arctan2(np.sum(sh_axis * g, -1), np.linalg.norm(sh_axis, axis=-1))))
    cols.append(comp(P["nose"] - neck, fwd))
    cols.append(np.degrees(np.arctan2(np.sum(sh_axis * fwd, -1), np.sum(sh_axis * x, -1))))
    return np.stack(cols, -1).astype(np.float32)
