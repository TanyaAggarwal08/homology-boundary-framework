"""
pipeline/stage7_regions.py
Stage 7 — Read Off the Regions and Their Gradients (Brantingham Step 6)

The forest filtration (Stage 6) gives a partition of the boundary network
into branches plus a sharp threshold. Step 6 turns that into an explicit,
spatially located **regionalization** with a per-region gradient profile.

Construction
------------
1. Regions of F = connected components of the subcomplex at the filtration
   step *just before* the highest-persistence branch-terminal death — i.e.
   keep only the 1-cells whose dissimilarity is **below the final branch's
   terminal threshold** (the sharp break) and read off connected
   components. Each region is therefore a maximal connected set of blocks
   none of whose internal boundaries is sharp.

2. Boundaries between regions = the spatially located **terminal 1-cells**
   (the sharp edges, d ≥ threshold). Each carries its dissimilarity as a
   boundary-strength / persistence value and a midpoint location.

3. Gradient structure of each region = its internal dissimilarity profile.
   With lower breaks present (k > 2 branches), a region whose interior
   contains lower-branch terminal levels is internally heterogeneous (weak
   inner gradients); a region whose internal edges never cross a lower
   break is homogeneous. With a single break the gradient is read
   continuously from the region's internal-d distribution (max / mean).

The regions are **derived**, not imposed: every region boundary carries a
topological certificate (the branch-terminal persistence of the sharp edge
that separates it), which is what distinguishes this from k-means or an
administrative carve-up.

Input:
    data/processed/boundary_classified.csv  (Stage 6: + is_sharp, branch)
    data/processed/stage6_stats.json        (breaks, sharp_threshold)
    data/derived/block_centroids.csv         (block_id, lat, lon)

Outputs:
    data/processed/region_assignments.csv    (block_id, region_id, lat, lon)
    data/processed/region_summary.csv         (per-region size + gradient)
    data/processed/region_boundaries.csv      (sharp inter-region edges + location)
    data/processed/stage7_stats.json
"""

import json
import logging
from collections import Counter

import numpy as np
import pandas as pd

from pipeline.config import PROCESSED_DIR, DERIVED_DIR

log = logging.getLogger(__name__)


class _UnionFind:
    def __init__(self, items):
        self.parent = {x: x for x in items}

    def find(self, x):
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def _gradient_label(internal_max: float, lower_breaks: list[float], noise_floor: float) -> str:
    """Classify a region's internal gradient.

    With lower breaks, a region whose strongest internal edge crosses a
    lower break is internally heterogeneous. With no lower breaks, fall
    back to the noise floor: max internal d below it ⇒ homogeneous.
    """
    if np.isnan(internal_max):
        return "isolated"          # singleton region, no internal edges
    if lower_breaks:
        crossed = sum(1 for b in lower_breaks if internal_max >= b)
        if crossed == 0:
            return "homogeneous"
        return f"heterogeneous (crosses {crossed} lower break(s))"
    return "homogeneous" if internal_max <= noise_floor else "graded"


def run() -> dict:
    """Derive regions, boundaries, and per-region gradients from Stage 6."""
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    bc_path = PROCESSED_DIR / "boundary_classified.csv"
    if not bc_path.exists():
        raise FileNotFoundError("boundary_classified.csv missing — run Stage 6 first.")
    edges = pd.read_csv(bc_path)
    for col in ("block_a", "block_b", "boundary_strength", "is_sharp"):
        if col not in edges.columns:
            raise ValueError(f"boundary_classified.csv missing column {col!r}")
    edges["block_a"] = edges["block_a"].astype(str)
    edges["block_b"] = edges["block_b"].astype(str)

    stats6 = json.loads((PROCESSED_DIR / "stage6_stats.json").read_text())
    attribute = stats6.get("attribute", "unknown")
    breaks = list(stats6.get("breaks", []))
    sharp_threshold = stats6.get("sharp_threshold")
    noise_floor = float(stats6.get("noise_floor", 0.0))
    lower_breaks = breaks[:-1] if breaks else []   # all but the region-cut break

    # Block centroids for region/boundary locations.
    coords = {}
    cpath = DERIVED_DIR / "block_centroids.csv"
    if cpath.exists():
        cdf = pd.read_csv(cpath)
        coords = {str(r.block_id): (float(r.lat), float(r.lon))
                  for r in cdf.itertuples(index=False)}

    # ── Step 6a: regions = components of the sub-threshold (gradual) complex ──
    all_blocks = pd.unique(pd.concat([edges["block_a"], edges["block_b"]], ignore_index=True))
    uf = _UnionFind(list(all_blocks))
    gradual = edges[~edges["is_sharp"].astype(bool)]
    for a, b in zip(gradual["block_a"], gradual["block_b"]):
        uf.union(a, b)

    root_of = {b: uf.find(b) for b in all_blocks}
    # Stable, size-ordered region ids (1 = largest).
    sizes = Counter(root_of.values())
    ordered_roots = [r for r, _ in sorted(sizes.items(), key=lambda kv: (-kv[1], kv[0]))]
    region_id = {r: i + 1 for i, r in enumerate(ordered_roots)}
    block_region = {b: region_id[root_of[b]] for b in all_blocks}

    assign_rows = []
    for b in all_blocks:
        lat, lon = coords.get(b, (None, None))
        assign_rows.append({"block_id": b, "region_id": block_region[b],
                            "region_size": sizes[root_of[b]], "lat": lat, "lon": lon})
    assign_df = pd.DataFrame(assign_rows).sort_values(["region_id", "block_id"])
    assign_df.to_csv(PROCESSED_DIR / "region_assignments.csv", index=False)

    # ── Step 6b: boundaries = sharp inter-region 1-cells, with location ──
    sharp = edges[edges["is_sharp"].astype(bool)].copy()
    bnd_rows = []
    for r in sharp.itertuples(index=False):
        ra, rb = block_region[r.block_a], block_region[r.block_b]
        la = coords.get(r.block_a); lb = coords.get(r.block_b)
        lat = (la[0] + lb[0]) / 2 if la and lb else None
        lon = (la[1] + lb[1]) / 2 if la and lb else None
        bnd_rows.append({"block_a": r.block_a, "block_b": r.block_b,
                         "region_a": ra, "region_b": rb,
                         "boundary_strength": float(r.boundary_strength),
                         "inter_region": ra != rb,
                         # Scale-test class: a between-region border is a REGIONAL WALL
                         # (W_region); a sharp border inside one region is an INTERNAL
                         # SHARP edge (W_local \ W_region) — the scale-test increment.
                         "wall_class": "regional_wall" if ra != rb else "internal_sharp",
                         "lat": lat, "lon": lon})
    bnd_df = pd.DataFrame(bnd_rows)
    bnd_df.to_csv(PROCESSED_DIR / "region_boundaries.csv", index=False)

    # ── Step 6c: per-region gradient profile from internal-edge dissimilarity ──
    internal = gradual.copy()
    internal["region"] = internal["block_a"].map(block_region)
    grp = internal.groupby("region")["boundary_strength"]
    region_summary = []
    for rid in range(1, len(ordered_roots) + 1):
        members = [b for b in all_blocks if block_region[b] == rid]
        if rid in grp.groups:
            s = grp.get_group(rid)
            i_mean, i_med, i_max, n_int = float(s.mean()), float(s.median()), float(s.max()), int(s.size)
        else:
            i_mean = i_med = i_max = float("nan"); n_int = 0
        clat = np.nanmean([coords[b][0] for b in members if b in coords]) if members else np.nan
        clon = np.nanmean([coords[b][1] for b in members if b in coords]) if members else np.nan
        region_summary.append({
            "region_id": rid, "n_blocks": len(members), "n_internal_edges": n_int,
            "internal_d_mean": round(i_mean, 5) if not np.isnan(i_mean) else None,
            "internal_d_median": round(i_med, 5) if not np.isnan(i_med) else None,
            "internal_d_max": round(i_max, 5) if not np.isnan(i_max) else None,
            "gradient": _gradient_label(i_max, lower_breaks, noise_floor),
            "lat": round(float(clat), 6) if not np.isnan(clat) else None,
            "lon": round(float(clon), 6) if not np.isnan(clon) else None,
        })
    summary_df = pd.DataFrame(region_summary)
    summary_df.to_csv(PROCESSED_DIR / "region_summary.csv", index=False)

    # ── stats ──
    n_inter = int(bnd_df["inter_region"].sum()) if len(bnd_df) else 0
    n_local_sharp = int(len(sharp))                 # W_local  = every sharp border (d ≥ τ)
    n_internal_sharp = n_local_sharp - n_inter      # W_local \ W_region (scale-test increment)
    multi = summary_df[summary_df["n_blocks"] > 1]
    stats = {
        "attribute": attribute,
        "derived_from": "forest_filtration_step6",
        "sharp_threshold": sharp_threshold,
        "lower_breaks": lower_breaks,
        "n_regions": int(len(summary_df)),
        "n_regions_multi_block": int(len(multi)),
        "n_singleton_regions": int((summary_df["n_blocks"] == 1).sum()),
        "largest_region_blocks": int(summary_df["n_blocks"].max()) if len(summary_df) else 0,
        "n_blocks": int(len(all_blocks)),
        "n_sharp_edges": int(len(sharp)),
        "n_inter_region_boundaries": n_inter,
        # Scale-test sets (Step 7b): W_region ⊆ W_local, difference = internal sharp edges.
        "n_regional_walls": n_inter,                # W_region  (r(A) ≠ r(B))
        "n_local_sharp": n_local_sharp,             # W_local   (all d ≥ τ)
        "n_internal_sharp": n_internal_sharp,       # W_local \ W_region
        "n_homogeneous_regions": int((summary_df["gradient"] == "homogeneous").sum()),
        "gradient_breakdown": dict(Counter(summary_df["gradient"])),
    }
    (PROCESSED_DIR / "stage7_stats.json").write_text(json.dumps(stats, indent=2, default=str), encoding="utf-8")

    if sharp_threshold is None:
        print(
            f"Stage 7 [regions, {attribute}]: no sharp break → a single region "
            f"({len(all_blocks)} blocks); transitions are gradual, no partition derived."
        )
    else:
        print(
            f"Stage 7 [regions, {attribute}]: {stats['n_regions']} regions "
            f"({stats['n_regions_multi_block']} multi-block, {stats['n_singleton_regions']} singletons); "
            f"largest {stats['largest_region_blocks']} blocks; "
            f"{n_inter} inter-region boundaries; "
            f"{stats['n_homogeneous_regions']} homogeneous."
        )
    return stats


if __name__ == "__main__":
    run()
