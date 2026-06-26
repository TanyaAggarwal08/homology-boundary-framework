"""
pipeline/stage5_boundary_network.py
Stage 5 — Normalized Boundary-Dissimilarity Network

Turns the polygon-based block attributes into a **weighted boundary
network**: for every pair of adjacent blocks (A, B) it computes a
normalized dissimilarity in [0, 1] and assigns it to their shared
boundary (the street segment separating them).

Normalized dissimilarity (scalar attributes — value, age):

        d(A, B) = |x_A - x_B| / max(x_A, x_B)        ∈ [0, 1]

This scales the raw difference by the local magnitude, so a $20 vs $80
boundary (d = 0.75) is treated as sharper than $1.00M vs $1.06M
(d ≈ 0.06) even though the second has the larger absolute gap.

Zoning is a composition vector, not a scalar, so its normalized
dissimilarity uses the **total-variation distance**:

        d_zoning(A, B) = 0.5 * Σ_c |z_c(A) - z_c(B)|  ∈ [0, 1]

(the fraction of land-use mix that differs between the two blocks).

The combined "all" strength is the mean of the three component
dissimilarities (each already in [0, 1], so the mean is too).

The output edge list (block_a, block_b, d_value, d_age, d_zoning, d_all,
boundary_strength) is the input that the downstream persistent-homology
analysis filters over.

Input:
    data/processed/block_attributes.csv   (v_raw, a_raw, z_vec)
    data/derived/block_adjacency.csv       (adjacent block pairs)

Outputs:
    data/processed/boundary_network.csv
    data/processed/stage5_stats.json
"""

import json
import logging

import numpy as np
import pandas as pd

from pipeline import config as cfg
from pipeline.config import DERIVED_DIR, PROCESSED_DIR

log = logging.getLogger(__name__)

# Attribute keys the user can select. "all" = mean of the three.
ATTRIBUTES = ("value", "age", "zoning", "all")


def _norm_diff_scalar(x: float, y: float) -> float:
    """|x - y| / max(x, y), guarded against the all-zero case → 0.0."""
    denom = max(abs(x), abs(y))
    return abs(x - y) / denom if denom > 0 else 0.0


def _value_transformer(values: np.ndarray, transform: str):
    """Return a function d(x, y) → [0, 1] for the chosen value transform.

    Heavy-tailed property value (a few $0.3-1 B commercial mega-blocks) makes
    the raw |x-y|/max saturate; ``winsor`` clips the tail, ``log`` works on
    the log scale. Bounds/range are computed once over the whole value array.
    """
    v = np.asarray([x for x in values if x is not None and not np.isnan(x) and x > 0], dtype=float)
    if transform == "winsor" and v.size:
        lo, hi = np.percentile(v, 1.0), np.percentile(v, cfg.WINSOR_PCT)

        def d(x, y):
            xc, yc = min(max(x, lo), hi), min(max(y, lo), hi)
            denom = max(xc, yc)
            return abs(xc - yc) / denom if denom > 0 else 0.0
        return d

    if transform == "log" and v.size:
        lmin, lmax = np.log(v.min()), np.log(v.max())
        span = (lmax - lmin) or 1.0

        def d(x, y):
            if x <= 0 or y <= 0:
                return 0.0
            return abs(np.log(x) - np.log(y)) / span
        return d

    return _norm_diff_scalar  # "raw" (and the empty-array fallback)


def _zoning_tv_distance(z_a: np.ndarray, z_b: np.ndarray) -> float:
    """Total-variation distance between two zoning composition vectors ∈ [0,1]."""
    return 0.5 * float(np.sum(np.abs(z_a - z_b)))


def _load_block_attributes() -> dict[str, tuple[float, float, np.ndarray]]:
    """block_id → (v_raw, a_raw, z_vec). Blocks without attributes are absent."""
    df = pd.read_csv(PROCESSED_DIR / "block_attributes.csv")
    required = {"block_id", "v_raw", "a_raw", "z_vec"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"block_attributes.csv missing columns: {sorted(missing)}")

    lookup: dict[str, tuple[float, float, np.ndarray]] = {}
    for row in df.itertuples(index=False):
        if pd.isna(row.v_raw) or pd.isna(row.a_raw):
            continue
        try:
            z = np.asarray(json.loads(row.z_vec), dtype=float)
        except (json.JSONDecodeError, TypeError):
            continue
        lookup[str(row.block_id)] = (float(row.v_raw), float(row.a_raw), z)
    return lookup


def run(attribute: str = "all", value_transform: str = None) -> dict:
    """Compute the normalized boundary-dissimilarity network.

    Parameters
    ----------
    attribute : one of {"value", "age", "zoning", "all"}.
        Selects which dissimilarity becomes the active ``boundary_strength``
        column (the weight the persistent-homology filtration will sweep).
        All four are always computed and stored.
    value_transform : one of {"raw", "winsor", "log"} (default: config).
        Robust scaling of the heavy-tailed property value before computing
        d_value (see config.VALUE_TRANSFORM_DEFAULT).
    """
    if attribute not in ATTRIBUTES:
        raise ValueError(f"attribute must be one of {ATTRIBUTES}, got {attribute!r}")
    if value_transform is None:
        value_transform = cfg.VALUE_TRANSFORM_DEFAULT
    if value_transform not in cfg.VALUE_TRANSFORM_CHOICES:
        raise ValueError(f"value_transform must be one of {cfg.VALUE_TRANSFORM_CHOICES}")

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    attrs = _load_block_attributes()
    adjacency = pd.read_csv(DERIVED_DIR / "block_adjacency.csv")
    if {"block_a", "block_b"} - set(adjacency.columns):
        raise ValueError("block_adjacency.csv must have columns block_a, block_b")

    # Build the value dissimilarity function once (needs the global value array).
    d_value_fn = _value_transformer(np.array([v for v, _, _ in attrs.values()]), value_transform)

    rows = []
    skipped = 0
    for edge in adjacency.itertuples(index=False):
        a_id, b_id = str(edge.block_a), str(edge.block_b)
        if a_id not in attrs or b_id not in attrs:
            skipped += 1
            continue

        v_a, age_a, z_a = attrs[a_id]
        v_b, age_b, z_b = attrs[b_id]

        d_value = d_value_fn(v_a, v_b)
        d_age = _norm_diff_scalar(age_a, age_b)
        d_zoning = _zoning_tv_distance(z_a, z_b)
        d_all = (d_value + d_age + d_zoning) / 3.0

        rows.append((a_id, b_id, d_value, d_age, d_zoning, d_all))

    df = pd.DataFrame(
        rows,
        columns=["block_a", "block_b", "d_value", "d_age", "d_zoning", "d_all"],
    )

    # The selected attribute becomes the active boundary weight.
    strength_col = "d_all" if attribute == "all" else f"d_{attribute}"
    df["boundary_strength"] = df[strength_col]
    df["attribute"] = attribute

    out_path = PROCESSED_DIR / "boundary_network.csv"
    df.to_csv(out_path, index=False)

    s = df["boundary_strength"]
    stats = {
        "attribute": attribute,
        "value_transform": value_transform,
        "n_edges": int(len(df)),
        "n_skipped_missing_attrs": int(skipped),
        "boundary_strength_min": float(s.min()) if len(s) else None,
        "boundary_strength_mean": float(s.mean()) if len(s) else None,
        "boundary_strength_median": float(s.median()) if len(s) else None,
        "boundary_strength_max": float(s.max()) if len(s) else None,
    }
    (PROCESSED_DIR / "stage5_stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")

    print(
        f"Stage 5 complete [{attribute}]: {len(df)} boundary edges "
        f"({skipped} skipped for missing attributes). "
        f"strength median {stats['boundary_strength_median']:.3f}, "
        f"max {stats['boundary_strength_max']:.3f}."
    )
    return stats


if __name__ == "__main__":
    run("all")
