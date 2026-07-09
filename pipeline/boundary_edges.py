"""
pipeline/boundary_edges.py — boundary-edge classification helpers.

Slim helpers for the Map view's per-run crime-on-boundary panel. They load the
boundary network joined with segment B&E crime counts and region labels, then
classify every edge at the run's threshold τ into:

    wall     — sharp (d ≥ τ) AND its two blocks fell in different regions
    bypassed — sharp (d ≥ τ) but both blocks in the SAME region (a detour exists)
    gentle   — not sharp (d < τ): an interior edge
"""

import numpy as np
import pandas as pd

from pipeline.config import PROCESSED_DIR


def _canon(a, b):
    a, b = str(a), str(b)
    return (a, b) if a <= b else (b, a)


def load_edges(bn_path, seg_path, attr):
    """Boundary network (one row per adjacent block pair) with the selected
    attribute's dissimilarity ``d``, the pair's B&E ``crime_count`` and both
    endpoints' region ids attached. Returns an empty frame if the network is."""
    bn = pd.read_csv(bn_path)
    if bn.empty:
        return bn
    bn["block_a"] = bn["block_a"].astype(str)
    bn["block_b"] = bn["block_b"].astype(str)

    dcol = "d_all" if attr == "all" else f"d_{attr}"
    bn["d"] = bn[dcol] if dcol in bn.columns else bn["boundary_strength"]

    # crime counts per canonical pair
    seg = pd.read_csv(seg_path)
    seg["_pair"] = [_canon(a, b) for a, b in zip(seg["block_a"], seg["block_b"])]
    crime = seg.groupby("_pair")["crime_count"].sum()
    bn["_pair"] = [_canon(a, b) for a, b in zip(bn["block_a"], bn["block_b"])]
    bn["crime_count"] = bn["_pair"].map(crime).fillna(0.0)

    # region labels for both endpoints (present after Stage 7)
    ra_path = PROCESSED_DIR / "region_assignments.csv"
    if ra_path.exists():
        ra = pd.read_csv(ra_path)
        rmap = dict(zip(ra["block_id"].astype(str), ra["region_id"]))
        bn["region_a"] = bn["block_a"].map(rmap)
        bn["region_b"] = bn["block_b"].map(rmap)
    else:
        bn["region_a"] = np.nan
        bn["region_b"] = np.nan
    return bn


def classify_edges(edges, tau):
    """Label each edge wall / bypassed / gentle at threshold ``tau``."""
    d = edges["d"].to_numpy(dtype=float)
    sharp = d >= float(tau)
    same_region = ((edges["region_a"] == edges["region_b"])
                   & edges["region_a"].notna()).to_numpy()
    cls = np.where(~sharp, "gentle", np.where(same_region, "bypassed", "wall"))
    return pd.Series(cls, index=edges.index)
