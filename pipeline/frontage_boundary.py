"""
pipeline/frontage_boundary.py — Stage 5 (frontage-based boundary network).

Drop-in replacement for the centroid-based stage5_boundary_network. The
boundary dissimilarities now come from the parcels that actually FACE each
street (the frontage method, frontage_edges.py) instead of block-centroid
averages, but the output schema is identical to the old boundary_network.csv:

    block_a, block_b, d_value, d_age, d_zoning, d_all, boundary_strength, attribute

so every downstream consumer (Stage 6/7, all dashboard views, the crime panel)
works unchanged — they just read frontage-derived values.

frontage_edges is per street SEGMENT; this collapses it to one row per adjacent
block PAIR (the graph edge the filtration needs). 96.6 % of pairs share a single
segment (so pair = segment, no loss); the ~3 % that share several are combined
by a **frontage-length-weighted mean** of the segments' dissimilarities.

Prerequisites (built once, cached): parcels_2020.geojson (2020 tax roll joined
to parcel polygons) and frontage_edges.csv. Both are independent of the run's
attribute/weights, so they are only rebuilt when missing or stale.

Output:
    data/processed/boundary_network.csv
    data/processed/stage5_stats.json
"""

import json
import logging

import numpy as np
import pandas as pd

from pipeline.config import PROCESSED_DIR, DERIVED_DIR
from pipeline import parcels_2020, frontage_edges

log = logging.getLogger(__name__)

_D_COLS = ["d_value", "d_age", "d_zoning", "d_all"]


def _ensure_inputs() -> "pd.Path":
    """Build parcels_2020 + frontage_edges if missing/stale; return the edges path."""
    pj = DERIVED_DIR / "parcels_2020.geojson"
    if not pj.exists():
        log.info("parcels_2020.geojson missing → building it (2020 tax ⋈ parcel polygons)…")
        parcels_2020.run()
    fe = PROCESSED_DIR / "frontage_edges.csv"
    if not fe.exists() or fe.stat().st_mtime < pj.stat().st_mtime:
        log.info("frontage_edges.csv missing/stale → building it…")
        frontage_edges.run()
    return fe


def run(attribute: str = "all", value_transform: str = None) -> dict:
    """Build the per-pair frontage boundary network for the selected attribute.

    ``value_transform`` is accepted for signature compatibility with the old
    Stage 5 but is unused (the frontage value contrast is already |Δ|/max).
    """
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    fe_path = _ensure_inputs()

    fe = pd.read_csv(fe_path)
    fe["block_a"] = fe["block_a"].astype(str)
    fe["block_b"] = fe["block_b"].astype(str)
    # canonical unordered pair
    ca = np.minimum(fe["block_a"], fe["block_b"])
    cb = np.maximum(fe["block_a"], fe["block_b"])
    fe["_a"], fe["_b"] = ca, cb
    # per-segment weight = total frontage metres on that segment
    fe["_w"] = fe["frontlen_a"].fillna(0.0) + fe["frontlen_b"].fillna(0.0)

    rows = []
    for (a, b), g in fe.groupby(["_a", "_b"], sort=False):
        rec = {"block_a": a, "block_b": b}
        w = g["_w"].to_numpy(dtype=float)
        for dc in _D_COLS:
            v = g[dc].to_numpy(dtype=float)
            m = np.isfinite(v) & (w > 0)
            if m.any():
                rec[dc] = float(np.average(v[m], weights=w[m]))
            else:                                   # no frontage weight → plain mean of any finite d
                fm = np.isfinite(v)
                rec[dc] = float(np.mean(v[fm])) if fm.any() else np.nan
        rows.append(rec)

    bn = pd.DataFrame(rows, columns=["block_a", "block_b", *_D_COLS])
    strength_col = "d_all" if attribute == "all" else f"d_{attribute}"
    if strength_col not in bn.columns:
        raise ValueError(f"attribute must be one of value/age/zoning/all, got {attribute!r}")
    bn = bn.dropna(subset=[strength_col]).reset_index(drop=True)
    bn["boundary_strength"] = bn[strength_col]
    bn["attribute"] = attribute

    bn.to_csv(PROCESSED_DIR / "boundary_network.csv", index=False)

    s = bn["boundary_strength"]
    stats = {
        "attribute": attribute,
        "source": "frontage",
        "n_segments": int(len(fe)),
        "n_edges": int(len(bn)),
        "boundary_strength_min": float(s.min()) if len(s) else None,
        "boundary_strength_mean": float(s.mean()) if len(s) else None,
        "boundary_strength_median": float(s.median()) if len(s) else None,
        "boundary_strength_max": float(s.max()) if len(s) else None,
    }
    (PROCESSED_DIR / "stage5_stats.json").write_text(json.dumps(stats, indent=2))
    print(f"Stage 5 (frontage) [{attribute}]: {len(bn)} pair edges from {len(fe)} frontage "
          f"segments; strength median "
          f"{stats['boundary_strength_median']:.3f}, max {stats['boundary_strength_max']:.3f}.")
    return stats


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-7s  %(message)s",
                        datefmt="%H:%M:%S")
    run()
