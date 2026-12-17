"""Wrong-side hint: every one-sided REHAB24-6 recording replayed through the live engine, once with the side the
person actually exercised (hints = false alarms) and once with the other side prescribed (hints = caught).
Run: .venv\Scripts\python scripts\m13_wrong_side_eval.py results\m13\wrong_side.csv"""
import os, sys, pickle
import numpy as np, pandas as pd
sys.path.insert(0, os.getcwd())
os.environ.setdefault("REHABNET_ENV", "development")
from app.server.engine import LiveSession
from rehabnet.core.exercises import EXERCISES
MP = "data/mp_rehab24/full_every3"
d = pickle.load(open("data/processed/rehab24_reps.pkl", "rb"))
rows = []
for st in d["streams"]:
    if not EXERCISES[st["exercise"]].sided or st["side"] not in ("l", "r"):
        continue
    z = np.load(os.path.join(MP, f"Ex{st['ex']}", f"{st['video']}_{st['cam']}.npz"))
    F, W, I, hw = z["frame"], z["world"].astype(float), z["img"].astype(float), z["hw"]
    h, w = float(hw[0]), float(hw[1])
    for which, side in (("right side", st["side"]), ("wrong side", "l" if st["side"] == "r" else "r")):
        live = LiveSession(st["exercise"], side, 100)
        ev = []
        for f, wo, im in zip(F, W, I):
            t = f * 1000.0 / 30
            if not np.isfinite(wo).all():
                ev += live.add_frame(t, None); continue
            x, y = im[:, 0] / w, im[:, 1] / h
            inside = (x >= -0.01) & (x <= 1.01) & (y >= -0.01) & (y <= 1.01)
            ev += live.add_frame(t, wo.tolist(), np.where(inside, im[:, 3], 0.0).tolist())
        res = live.finish()
        first = next((e for e in ev if e["type"] == "wrong_side"), None)
        rows.append(dict(exercise=st["exercise"], view=st["view"], video=st["video"], cam=st["cam"], prescribed=which,
                         counted=len(res["reps"]), hints=live.wrong_side_hints, limb=first and first["limb"]))
R = pd.DataFrame(rows)
R.to_csv(sys.argv[1], index=False)
g = R.groupby(["prescribed", "exercise"]).agg(n=("hints", "size"), with_hint=("hints", lambda s: (s > 0).mean()),
                                             hints=("hints", "mean"), counted=("counted", "mean"))
print(g.round(2).to_string())
print(R.groupby(["prescribed", "view"]).hints.apply(lambda s: (s > 0).mean()).round(2).to_string())
print(R[R.prescribed == "right side"].query("hints > 0")[["exercise", "view", "video", "cam", "counted", "hints"]].to_string(index=False))
