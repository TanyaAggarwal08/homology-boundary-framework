"""
pipeline/recursive_jenks.py — RecursiveJenks break selector (TOPO Step 3).

Additive break-finder specified in the Brantingham TOPO note (V2, Step 3). It
does NOT replace the existing largest-gap / break_dominance code in
`stage6_persistence.py` (that stays as the **MaximumBreaks** diagnostic); this is
run alongside it.

RecursiveJenks (per the note):
  1. Sort all shared 1-cells by dissimilarity → S = (d_1 … d_m).
  2. Apply a k=2 Jenks split to S; compute the Goodness-of-Variance-Fit (GVF).
  3. If the GVF gain exceeds threshold θ, record the break; then recurse on the
     UPPER partition (the higher-dissimilarity class).
  4. Stop when no split clears θ.
The topmost recorded break (highest d) is the sharp-boundary threshold τ.

GVF for a 1-D sorted sequence x with a 2-class split:
    SDAM = Σ (x − mean(x))²                          (total sum of sq. deviations)
    SDCM = SSD(lower class) + SSD(upper class)       (min over split points)
    GVF  = 1 − SDCM / SDAM ∈ [0, 1]                  (1 = a perfectly clean split)

MaximumBreaks diagnostic: the k largest raw gaps in S with their d-positions.
"""

import numpy as np


# ── Jenks k=2 on a sorted 1-D sequence (prefix-sum SSD, O(n)) ──────────────────
def _prefix(x):
    p1 = np.concatenate([[0.0], np.cumsum(x)])
    p2 = np.concatenate([[0.0], np.cumsum(x * x)])
    return p1, p2


def _ssd(p1, p2, a, b):
    """Sum of squared deviations of the sorted slice x[a:b] from its own mean."""
    n = b - a
    if n <= 0:
        return 0.0
    s = p1[b] - p1[a]
    s2 = p2[b] - p2[a]
    return float(s2 - s * s / n)


def jenks_2class(x):
    """Best 2-class Jenks split of the sorted array x.
    Returns (split_index, break_value, gvf). break_value = midpoint of the gap at
    the split (so `sharp = d ≥ break_value` sits between the two classes)."""
    x = np.asarray(x, float)
    n = len(x)
    if n < 2:
        return None, None, 0.0
    p1, p2 = _prefix(x)
    sdam = _ssd(p1, p2, 0, n)
    if sdam <= 0:                                   # all equal → no split
        return None, None, 0.0
    best_i, best_sdcm = None, np.inf
    for i in range(1, n):                           # lower = x[:i], upper = x[i:]
        sdcm = _ssd(p1, p2, 0, i) + _ssd(p1, p2, i, n)
        if sdcm < best_sdcm:
            best_sdcm, best_i = sdcm, i
    gvf = 1.0 - best_sdcm / sdam
    brk = float((x[best_i - 1] + x[best_i]) / 2.0)
    return best_i, brk, float(gvf)


def recursive_jenks(S, theta=0.8, min_size=4, max_depth=12):
    """RecursiveJenks (TOPO Step 3). S = full sorted dissimilarity sequence.
    Returns a list of candidate records, one per recursion level:
        {level, break_value, gvf, passes, n, n_upper}
    Only records with passes=True are accepted breaks; recursion continues into
    the upper partition after an accepted break. The topmost accepted break is τ."""
    x = np.sort(np.asarray(S, float))
    out = []
    lo = 0                                          # current partition = x[lo:]
    for level in range(1, max_depth + 1):
        seg = x[lo:]
        if len(seg) < min_size:
            break
        i, brk, gvf = jenks_2class(seg)
        if i is None:
            break
        passes = gvf > theta
        out.append({"level": level, "break_value": brk, "gvf": gvf,
                    "passes": bool(passes), "n": int(len(seg)),
                    "n_upper": int(len(seg) - i)})
        if not passes:
            break                                   # no genuine gap here → stop
        lo = lo + i                                 # recurse on the UPPER partition
    return out


def accepted_breaks(records):
    """d-values of the accepted breaks (passes=True), low→high."""
    return [r["break_value"] for r in records if r["passes"]]


# ── MaximumBreaks diagnostic: top-k raw gaps with their d-positions ───────────
def maximum_breaks(S, k=5):
    """The k largest consecutive gaps in the sorted sequence S, each with the
    dissimilarity value where it sits (d_lo, d_hi, midpoint) — not just a rank."""
    x = np.sort(np.asarray(S, float))
    gaps = np.diff(x)
    if len(gaps) == 0:
        return []
    order = np.argsort(gaps)[::-1][:k]
    rows = []
    for r, idx in enumerate(order, 1):
        d_lo, d_hi = float(x[idx]), float(x[idx + 1])
        rows.append({"gap_rank": r, "gap": float(gaps[idx]),
                     "d_lo": d_lo, "d_hi": d_hi, "d_mid": (d_lo + d_hi) / 2.0})
    return rows
