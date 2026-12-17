"""Milestone 14 sample: 6 correct KIMORE RGB videos (experts with the top clinical score) used as doctor recordings,
and per exercise another expert's video as a patient session. Poses as the browser takes them from a video file."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.m14_kimore_extract import job

ROOT = "F:/KIMORE_FYP/Kimore_rgb/KiMoRe_rgb/CG/Expert"
OUT = "data/mp_kimore_rgb"
DOCTOR = [("Es1", "E_ID11"), ("Es1", "E_ID12"), ("Es2", "E_ID12"), ("Es3", "E_ID12"), ("Es4", "E_ID1"), ("Es5", "E_ID1")]
PATIENT = [("Es1", "E_ID7"), ("Es2", "E_ID7"), ("Es3", "E_ID9"), ("Es4", "E_ID2"), ("Es5", "E_ID5")]


def path(es, sid):
    d = os.path.join(ROOT, sid, es, "rgb")
    return os.path.join(d, [f for f in os.listdir(d) if f.endswith(".mp4")][0])


def npz(es, sid):
    return os.path.join(OUT, f"Expert__{sid}__{es}.npz")


if __name__ == "__main__":
    from multiprocessing import Pool
    jobs = [(path(es, sid), npz(es, sid)) for es, sid in DOCTOR + PATIENT]
    with Pool(6) as p:
        for dst, msg in p.imap_unordered(job, jobs):
            print(os.path.basename(dst), msg, flush=True)
