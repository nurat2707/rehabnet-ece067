"""Doctor recordings: does refusing out-of-view joints reject genuine recordings? Every REHAB24-6 stream as a
doctor's recording (region and stated count from the dataset), analysed without and with visibility.
Run: .venv\Scripts\python scripts\m13_recording_visibility_eval.py results\m13\recording_visibility.csv"""
import os, sys, pickle
import numpy as np, pandas as pd
sys.path.insert(0, os.getcwd())
os.environ.setdefault("REHABNET_ENV", "development")
from app.server.custom import seen_angles, _swap
from app.server.engine import signals_from_frames
from rehabnet.core import custom as cc
from rehabnet.core.exercises import EXERCISES
REGION_OF = {"arm_abduction": "arms", "arm_vw": "arms", "pushup_table": "arms", "leg_abduction": "legs", "lunge": "legs", "squat": "legs"}
MP = "data/mp_rehab24/full_every3"
d = pickle.load(open("data/processed/rehab24_reps.pkl", "rb"))
segcsv = pd.read_csv("data/rehab24_6/Segmentation.csv", sep=";")
rows = []
for st in d["streams"]:
    z = np.load(os.path.join(MP, f"Ex{st['ex']}", f"{st['video']}_{st['cam']}.npz"))
    F, W, I, hw = z["frame"], z["world"].astype(float), z["img"].astype(float), z["hw"]
    h, w = float(hw[0]), float(hw[1])
    frames, vis = [], []
    for f, wo, im in zip(F, W, I):
        t = f * 1000.0 / 30
        if not np.isfinite(wo).all():
            frames.append((t, None)); vis.append(None); continue
        x, y = im[:, 0] / w, im[:, 1] / h
        inside = (x >= -0.01) & (x <= 1.01) & (y >= -0.01) & (y <= 1.01)
        frames.append((t, wo.tolist())); vis.append(np.where(inside, im[:, 3], 0.0).tolist())
    gt = int((segcsv.video_id == st["video"]).sum())
    exn = st["exercise"]; ex = EXERCISES[exn]; sided = ex.sided; side = st["side"] if sided else None
    region = REGION_OF[exn]
    S = signals_from_frames(frames)
    seen = seen_angles(vis)
    if sided and side == "l":
        seen = {_swap(n) for n in seen}
    usable = cc.region_angles(region, seen)
    a = cc.analyse(S, gt, region, sided, side)
    b = cc.analyse(S, gt, region, sided, side, seen=seen) if usable else None
    rows.append(dict(exercise=exn, view=st["view"], video=st["video"], cam=st["cam"], gt=gt, refused=not usable,
                     n_before=a["n_found"], n_after=None if b is None else b["n_found"],
                     main_before="+".join(a["main"]), main_after=None if b is None else "+".join(b["main"]),
                     gates_before=",".join(g["code"] for g in a["gates"] if not g["ok"]),
                     gates_after=None if b is None else ",".join(g["code"] for g in b["gates"] if not g["ok"]),
                     amp=a["amplitude"], n_seen=len(seen), unseen_region=",".join(sorted(set(cc.region_angles(region)) - set(usable)))))
R = pd.DataFrame(rows)
R.to_csv(sys.argv[1], index=False)
print("streams", len(R), "| refused", int(R.refused.sum()))
print(R[R.refused][["exercise", "view", "video", "cam", "unseen_region"]].to_string(index=False))
ok = R[~R.refused]
print("count = stated before / after:", round((R.n_before == R["gt"]).mean(), 3), "/", round((ok.n_after == ok["gt"]).mean(), 3),
      "| main joint changed:", int((ok.main_before != ok.main_after).sum()))
print(ok[ok.main_before != ok.main_after][["exercise", "view", "video", "cam", "gt", "n_before", "n_after", "main_before", "main_after"]].to_string(index=False))
print("by view:"); print(R.groupby("view").agg(n=("gt", "size"), refused=("refused", "sum"),
      ok_before=("n_before", lambda s: (s == R.loc[s.index, "gt"]).mean())).round(3).to_string())
print("failed gates (before):"); print(R.gates_before.str.split(",").explode().value_counts().to_string())
print("amplitude min / 5th pct:", R.amp.min(), np.percentile(R.amp, 5))
