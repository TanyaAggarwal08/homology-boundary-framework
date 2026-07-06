"""
pipeline/boundary_edges.py — boundary-edge classification helpers.

Small, read-only utilities that join boundary sharpness (d) to per-segment
crime and label every boundary edge, at a single threshold τ, as one of:

  • WALL              — d > τ and the two sides sit in DIFFERENT regions
                        (a real wall at this scale).
  • SHARP-BUT-BYPASSED— d > τ but the two sides are already in the SAME region
                        (reachable by a gentler back route).
  • GENTLE            — d ≤ τ, already dissolved (interior fabric).

Region membership at τ is the single-linkage / H0 filtration (union-find over
edges with d ≤ τ) — the same structure the rest of the pipeline uses.

Consumed by the Dashboard's per-run "Boundary × crime" summary panel
(``draw_boundary_crime_summary``). Read-only: consumes boundary_network.csv
(sharpness) + segment_crime_counts (crime).
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _canon_key(a: str, b: str) -> tuple:
    return (a, b) if a <= b else (b, a)


def load_edges(bn_path, seg_path, attribute: str) -> pd.DataFrame:
    """Join boundary sharpness (d) to per-segment crime on an unordered block pair.

    d comes from boundary_network's active ``boundary_strength`` (falls back to
    ``d_<attribute>``); crime + midpoint come from segment_crime_counts."""
    bn = pd.read_csv(bn_path)
    seg = pd.read_csv(seg_path)
    for df in (bn, seg):
        df["block_a"] = df["block_a"].astype(str)
        df["block_b"] = df["block_b"].astype(str)
    d_col = "boundary_strength" if "boundary_strength" in bn.columns else f"d_{attribute}"
    bn = bn.assign(key=[_canon_key(a, b) for a, b in zip(bn.block_a, bn.block_b)])
    seg = seg.assign(key=[_canon_key(a, b) for a, b in zip(seg.block_a, seg.block_b)])
    m = (bn[["key", d_col]].rename(columns={d_col: "d"})
         .merge(seg[["key", "crime_count", "segment_midpoint_lat", "segment_midpoint_lon"]],
                on="key", how="inner"))
    m["block_a"] = [k[0] for k in m.key]
    m["block_b"] = [k[1] for k in m.key]
    m = m.rename(columns={"segment_midpoint_lat": "lat", "segment_midpoint_lon": "lon"})
    return m.drop(columns=["key"]).reset_index(drop=True)


def _same_component_per_tau(ai, bi, d, taus, nb):
    """For each τ (ascending), return a boolean array: are the two sides of each
    edge in the SAME region?  Incremental union-find (edges added as d crosses τ)."""
    parent = np.arange(nb)

    def find(x):
        r = x
        while parent[r] != r:
            r = parent[r]
        while parent[x] != r:
            parent[x], x = r, parent[x]
        return r

    order = np.argsort(d, kind="stable")
    ptr = 0
    out = []
    for tau in taus:
        while ptr < order.size and d[order[ptr]] <= tau:
            e = order[ptr]
            ra, rb = find(ai[e]), find(bi[e])
            if ra != rb:
                parent[ra] = rb
            ptr += 1
        roots = np.array([find(i) for i in range(nb)])
        out.append(roots[ai] == roots[bi])
    return out


def classify_edges(edges: pd.DataFrame, tau: float) -> np.ndarray:
    """Class of every edge at a single τ: 'wall' / 'bypassed' / 'gentle'."""
    blocks = pd.unique(pd.concat([edges.block_a, edges.block_b], ignore_index=True))
    idx = {b: i for i, b in enumerate(blocks)}
    ai = edges.block_a.map(idx).to_numpy()
    bi = edges.block_b.map(idx).to_numpy()
    d = edges.d.to_numpy(dtype=float)
    same = _same_component_per_tau(ai, bi, d, [float(tau)], len(blocks))[0]
    return np.where(d <= tau, "gentle", np.where(same, "bypassed", "wall"))
