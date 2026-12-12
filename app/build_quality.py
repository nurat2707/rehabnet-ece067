"""Train the v2 repetition-quality models used by the live app (run once; output app/data/references/quality_*.pkl).

Training data = every REHAB24-6 camera repetition as cut by the live counter, with its physiotherapist label, its
posture signals and its v1 score (all from scripts/m6_quality_eval.py's cache, i.e. v1 scored against other people,
as for a new patient). Validation of exactly this procedure on unseen people: scripts/m6_quality_eval.py.
Run after:  scripts/m2_build_reps.py, scripts/m6_build_signals.py, scripts/m6_quality_eval.py
"""
import os
import pickle
import sys
import warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from rehabnet.core.exercises import EXERCISES  # noqa: E402
from rehabnet.core.quality import QualityModel  # noqa: E402

warnings.filterwarnings("ignore")
OUT = os.path.join(ROOT, "app", "data", "references")


def main():
    rows = pickle.load(open(os.path.join(ROOT, "data", "processed", "m6_segments_v1.pkl"), "rb"))
    sig = pickle.load(open(os.path.join(ROOT, "data", "processed", "rehab24_signals.pkl"), "rb"))["streams"]
    os.makedirs(OUT, exist_ok=True)
    for exn in EXERCISES:
        reps = [(sig[(r["video"], r["cam"])][r["start"]: r["end"] + 1], r["side"], int(r["label"]), r["person"], r["v1_score"])
                for r in rows if r["exercise"] == exn and r["label"] is not None]
        m = QualityModel.fit(exn, reps)
        pickle.dump(m, open(os.path.join(OUT, f"quality_{exn}.pkl"), "wb"))
        print(f"{exn:14s} reps {len(reps):4d}  correct {sum(r[2] for r in reps):4d}  threshold {m.threshold:.3f}")


if __name__ == "__main__":
    main()
