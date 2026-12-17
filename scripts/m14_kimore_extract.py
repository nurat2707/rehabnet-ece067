"""Milestone 14: MediaPipe poses of the KIMORE RGB videos, exactly as the browser takes them from a video file
(full model, one pose every 1/15 s, landmark visibility 0 outside the picture). No training: these are the inputs
of scripts/m14_kimore_custom_eval.py, which uses the videos as doctor recordings and patient sessions.
Run: .venv\\Scripts\\python scripts\\m14_kimore_extract.py F:\\KIMORE_FYP\\Kimore_rgb\\KiMoRe_rgb data\\mp_kimore_rgb"""
import os, sys, glob
import numpy as np
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STEP_MS = 1000.0 / 15


def job(args):
    src, dst = args
    if os.path.exists(dst):
        return dst, "cached"
    import cv2
    from rehabnet.core.pose import PoseExtractor
    cap = cv2.VideoCapture(src)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    T, W, V, ok_n = [], [], [], 0
    nxt, i = 0.0, 0
    with PoseExtractor("full") as pe:
        while True:
            ok, fr = cap.read()
            if not ok:
                break
            t = i * 1000.0 / fps
            i += 1
            if t + 1e-6 < nxt:
                continue
            nxt += STEP_MS
            h, w = fr.shape[:2]
            if max(h, w) > 960:
                s = 960 / max(h, w)
                fr = cv2.resize(fr, (int(w * s), int(h * s)))
                h, w = fr.shape[:2]
            p = pe.process(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB), int(t))
            T.append(t)
            if p.ok:
                x, y = p.img[:, 0] / w, p.img[:, 1] / h
                inside = (x >= -0.01) & (x <= 1.01) & (y >= -0.01) & (y <= 1.01)
                W.append(p.world)
                V.append(np.where(inside, np.clip(p.img[:, 3], 0, 1), 0.0))
                ok_n += 1
            else:
                W.append(np.full((33, 3), np.nan, np.float32))
                V.append(np.full(33, np.nan, np.float32))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    np.savez_compressed(dst, t=np.array(T), world=np.array(W, np.float32), vis=np.array(V, np.float32),
                        fps=fps, size=np.array([w, h]))
    return dst, f"{ok_n}/{len(T)} poses"


def main(root, out):
    jobs = []
    for p in sorted(glob.glob(os.path.join(root, "**", "*.mp4"), recursive=True)):
        parts = os.path.relpath(p, root).split(os.sep)       # CG/Expert/E_ID1/Es1/rgb/Blur_rgb....mp4
        grp, sub, es = parts[1], parts[2], parts[3]
        jobs.append((p, os.path.join(out, f"{grp}__{sub}__{es}.npz")))
    print(len(jobs), "videos")
    with Pool(int(os.environ.get("WORKERS", "6"))) as pool:
        for k, (dst, msg) in enumerate(pool.imap_unordered(job, jobs), 1):
            print(f"{k}/{len(jobs)} {os.path.basename(dst)} {msg}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
