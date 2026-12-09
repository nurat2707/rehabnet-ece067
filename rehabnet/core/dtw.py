"""Multi-dimensional dynamic time warping in pure NumPy.

Same definition as dtaidistance's ``dtw_ndim.distance`` with default settings (squared Euclidean step cost,
optional Sakoe-Chiba window, result = square root of the accumulated cost), so scores are unchanged
(checked equal on random sequences of different lengths, dimensions and windows).

Why our own: dtaidistance's fast path is a compiled C extension. On Windows 11 with Smart App Control the
extension can be blocked ("An Application Control policy has blocked this file"); dtaidistance then silently
falls back to pure Python, which is much slower and made live scoring lag. This version needs no compiled
files: it fills the cost matrix one anti-diagonal at a time, each diagonal as one vectorised NumPy step, with
the index arrays for each (length, length, window) cached.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np


@lru_cache(maxsize=4096)
def _plan(r: int, c: int, w: int):
    """Flat indices of each anti-diagonal of the (r+1) x (c+1) accumulator, and the band mask of the cost matrix."""
    ii = np.arange(r)[:, None]
    jj = np.arange(c)[None, :]
    band = (jj >= ii - max(0, r - c) - w + 1) & (jj < ii + max(0, c - r) + w)
    width = c + 1
    diags = []
    for k in range(2, r + c + 1):
        i = np.arange(max(1, k - c), min(r, k - 1) + 1)
        j = k - i
        flat = i * width + j
        diags.append((flat, (i - 1) * c + (j - 1)))
    return band, diags, width


def dtw_ndim_distance(s1, s2, window: int | None = None) -> float:
    a = np.asarray(s1, dtype=np.double)
    b = np.asarray(s2, dtype=np.double)
    if a.ndim == 1:
        a = a[:, None]
    if b.ndim == 1:
        b = b[:, None]
    r, c = len(a), len(b)
    if r == 0 or c == 0:
        return float("inf")
    w = max(r, c) if window is None else int(window)
    band, diags, width = _plan(r, c, w)
    cost = ((a[:, None, :] - b[None, :, :]) ** 2).sum(-1)
    cost = np.where(band, cost, np.inf).ravel()
    acc = np.full((r + 1) * width, np.inf)
    acc[0] = 0.0
    up, left, diag = width, 1, width + 1
    for flat, cidx in diags:
        acc[flat] = cost[cidx] + np.minimum(np.minimum(acc[flat - diag], acc[flat - up]), acc[flat - left])
    return float(np.sqrt(acc[-1]))
