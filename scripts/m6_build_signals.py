"""Milestone 6 - per-stream posture signals (joint angles + body-frame geometry) for REHAB24-6.

Same input as m2_build_reps.py (MediaPipe world landmarks, 10 fps), processed exactly like the live engine:
One-Euro smoothing of all 33 landmarks, then joint angles (angles.py) and body-frame signals (geometry.py).
Output: data/processed/rehab24_signals.pkl  {(video, cam): (T, len(SIGNAL_NAMES)) float32}
"""
import glob
import os
import pickle
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from rehabnet.core.angles import angle_matrix, to_common  # noqa: E402
from rehabnet.core.geometry import SIGNAL_NAMES, extra_signals  # noqa: E402
from rehabnet.core.normalize import one_euro_sequence  # noqa: E402
from rehabnet.core.scoring import fill_nan  # noqa: E402

MP = os.path.join(ROOT, "data", "mp_rehab24", "full_every3")


def signals_from_world(w, fps):
    w = fill_nan(np.asarray(w, float))
    sm = one_euro_sequence(w, fps, 1.5, 0.01)
    ang = angle_matrix(to_common(sm, "mediapipe"), up=np.array([0, -1.0, 0]))
    return np.concatenate([ang, extra_signals(sm)], 1).astype(np.float32)


def main():
    out = {}
    for f in sorted(glob.glob(os.path.join(MP, "Ex*", "*.npz"))):
        z = np.load(f)
        F = z["frame"]
        fps = 30.0 / int(F[1] - F[0])
        vid, cam = os.path.basename(f)[:-4].split("_c")
        out[(vid, "c" + cam)] = signals_from_world(z["world"], fps)
    pickle.dump(dict(names=SIGNAL_NAMES, streams=out), open(os.path.join(ROOT, "data", "processed", "rehab24_signals.pkl"), "wb"))
    print("streams", len(out), "signals", len(SIGNAL_NAMES))


if __name__ == "__main__":
    main()
