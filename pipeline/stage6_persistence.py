"""
pipeline/stage6_persistence.py
Stage 6 — Forest Filtration & Branch-Terminal Persistence

Implements the construction from Brantingham's working notes (Steps 3–5):
turn the weighted boundary network (Stage 5) into a partition of the city
into regions plus a record of boundary strength, using a *forest
filtration* in which persistence events fire only at branch terminations
— not at every individual merge as standard persistent homology does.

Why not standard H0?
--------------------
Standard H0 adds one 1-cell at a time and records a death at every merge,
burying the boundary signal under thousands of interior merges (a smooth,
unreadable barcode). The forest filtration groups merges into BRANCHES,
defined by natural breaks in the sorted dissimilarity sequence, and fires
exactly one death per branch — at its terminal (highest-dissimilarity)
edge. Branch k holds the sharpest boundaries.

Steps implemented here
----------------------
Step 3 (natural breaks): the reference uses RecursiveJenks; here we use a
  HEURISTIC — the largest relative gaps in the sorted sequence S of all
  shared-1-cell dissimilarities (a MaximumBreaks-style rule with an
  automatic significance stop). Number of breaks is discovered from the
  data, not fixed.
Step 4 (forest filtration): Kruskal/union-find over edges in increasing d
  gives the unique MST merge tree (edge identity retained). Merges are
  assigned to branches by their d-interval; interior merges are silent;
  each branch's terminal death = the highest-d merge in its interval.
Step 5 (branch-terminal persistence with location): per branch we record
  (birth = branch opening level, death = terminal d, location = the
  terminal edge's two blocks + coordinates) — a spatially embedded
  persistence diagram.

Symmetry note: d is symmetric (Stage 5), so the MST — and hence the forest
— is canonical *under distinct edge weights*. Heavily-tied attributes
(e.g. zoning, with many 0.0 / 1.0 values) break strict uniqueness; we
union edges in a stable (d, block_a, block_b) order so the forest is at
least deterministic.

Input:
    data/processed/boundary_network.csv   (block_a, block_b, boundary_strength, …)
    data/derived/block_centroids.csv       (block_id, lat, lon)  — for location

Outputs:
    data/processed/persistence_forest.csv  (one row per branch: birth, death, location)
    data/processed/persistence_h0.csv      (standard barcode, kept for contrast)
    data/processed/boundary_classified.csv (boundary network + branch + is_sharp)
    data/processed/stage6_stats.json
"""

import json
import logging

import numpy as np
import pandas as pd

from pipeline import config as cfg
from pipeline.config import PROCESSED_DIR, DERIVED_DIR

log = logging.getLogger(__name__)


# ── Step 3: natural breaks (heuristic, replaces RecursiveJenks) ─────────

def natural_breaks(
    merge_deaths: np.ndarray,
    noise_floor_pct: float = 10.0,
    break_dominance: float = 2.0,
    max_breaks: int = 6,
    min_segment: int = 10,
) -> dict:
    """Find natural breaks via a recursive dominant-gap heuristic.

    This is the heuristic stand-in for RecursiveJenks. It operates on the
    **merge (MST) subsequence** — the dissimilarities at which connected
    components actually merge — rather than the full sequence S of all
    1-cells, because a raw-gap search on the dense full S is biased toward
    the sparse high-d tail (the "MaximumBreaks imposing structure" failure
    the notes warn about). The merge subsequence is where H0 events occur
    and is sparse enough for genuine gaps to stand out.

    Procedure (mirrors RecursiveJenks's split-test-recurse with a gap
    dominance test playing the role of the GVF-gain threshold θ):
      1. Ignore values below ``noise_floor_pct`` percentile.
      2. In the current segment, find the largest gap above the floor.
      3. Accept it as a break only if it is at least ``break_dominance``×
         the second-largest gap (a genuinely dominant discontinuity, not a
         gradual ramp). Otherwise stop — no genuine break here.
      4. Recurse on the upper partition. Cap at ``max_breaks``.
    """
    s = np.sort(np.asarray(merge_deaths, dtype=float))
    if s.size < max(4, 2 * min_segment):
        return {"breaks": [], "noise_floor": float(s[0]) if s.size else 0.0,
                "dominant_gaps": [], "top_gaps": []}

    floor = float(np.percentile(s, noise_floor_pct))
    breaks: list[float] = []
    dominant_gaps: list[float] = []

    def _recurse(arr: np.ndarray):
        if len(breaks) >= max_breaks or arr.size < 2 * min_segment:
            return
        gaps = sorted(
            ((float(arr[i + 1] - arr[i]), i) for i in range(arr.size - 1) if arr[i] >= floor),
            reverse=True,
        )
        if not gaps or gaps[0][0] <= 0:
            return
        largest, idx = gaps[0]
        second = gaps[1][0] if len(gaps) > 1 else 0.0
        if second > 0 and (largest / second) < break_dominance:
            return  # gap not dominant → gradual ramp, stop (the θ test)
        breaks.append(float((arr[idx] + arr[idx + 1]) / 2.0))
        dominant_gaps.append(round(largest, 5))
        _recurse(arr[idx + 1:])

    _recurse(s)

    all_gaps = np.diff(s[s >= floor]) if (s >= floor).sum() > 1 else np.array([0.0])
    return {
        "breaks": sorted(breaks),
        "noise_floor": floor,
        "dominant_gaps": dominant_gaps,
        "top_gaps": [round(float(g), 5) for g in np.sort(all_gaps)[::-1][:max_breaks]],
    }


# ── Step 4: forest filtration via Kruskal / union-find ──────────────────

class _UnionFind:
    def __init__(self, items):
        self.parent = {x: x for x in items}

    def find(self, x):
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:      # path compression
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a, b) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        self.parent[ra] = rb
        return True


def _branch_of(d: float, breaks: list[float]) -> int:
    """Branch index (1..k) for a dissimilarity value given the break levels."""
    i = 0
    while i < len(breaks) and d > breaks[i]:
        i += 1
    return i + 1


def kruskal_merges(edges: pd.DataFrame) -> list[tuple]:
    """Kruskal sweep over edges in increasing d → the MST merge events.

    Returns the list of merges (d, block_a, block_b) in filtration order;
    these are the only 1-cells that create H0 events (the rest close
    cycles). Stable (d, block_a, block_b) ordering makes the forest
    deterministic even under tied weights.
    """
    nodes = pd.unique(pd.concat([edges["block_a"], edges["block_b"]], ignore_index=True))
    uf = _UnionFind(list(nodes))
    ordered = edges.sort_values(["boundary_strength", "block_a", "block_b"], kind="stable")
    merges = []
    for r in ordered.itertuples(index=False):
        if uf.union(r.block_a, r.block_b):
            merges.append((float(r.boundary_strength), str(r.block_a), str(r.block_b)))
    return merges


def branch_terminals(merges: list[tuple], breaks: list[float]) -> list[dict]:
    """One record per branch: interior merges silent, death at the
    highest-dissimilarity merge in the branch's d-interval."""
    n_branches = len(breaks) + 1
    lower_levels = [0.0] + list(breaks)
    records = []
    for bi in range(1, n_branches + 1):
        in_branch = [m for m in merges if _branch_of(m[0], breaks) == bi]
        birth = lower_levels[bi - 1]
        if not in_branch:
            records.append({"branch": bi, "birth": birth, "death": birth, "persistence": 0.0,
                            "n_merges": 0, "terminal_block_a": None, "terminal_block_b": None})
            continue
        terminal = max(in_branch, key=lambda m: m[0])
        records.append({"branch": bi, "birth": birth, "death": terminal[0],
                        "persistence": terminal[0] - birth, "n_merges": len(in_branch),
                        "terminal_block_a": terminal[1], "terminal_block_b": terminal[2]})
    return records


# ── Orchestrator ───────────────────────────────────────────────────────

def run(
    noise_floor_pct: float = 10.0,
    break_dominance: float = 2.0,
    max_branches: int = 6,
    threshold_mode: str = None,
    sharp_percentile: float = None,
) -> dict:
    """Forest filtration: natural breaks → branches → branch-terminal diagram.

    ``threshold_mode`` (config default): "gap" classifies an edge as sharp
    only when a dominant gap exists (the forest break); "percentile" instead
    flags the top (100 - ``sharp_percentile``)% of edges as boundaries — for
    smooth-continuum data whose high-dissimilarity *tail* is still meaningful.
    """
    if threshold_mode is None:
        threshold_mode = cfg.THRESHOLD_MODE_DEFAULT
    if threshold_mode not in cfg.THRESHOLD_MODE_CHOICES:
        raise ValueError(f"threshold_mode must be one of {cfg.THRESHOLD_MODE_CHOICES}")
    if sharp_percentile is None:
        sharp_percentile = cfg.SHARP_PERCENTILE
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    edges = pd.read_csv(PROCESSED_DIR / "boundary_network.csv")
    if {"block_a", "block_b", "boundary_strength"} - set(edges.columns):
        raise ValueError("boundary_network.csv must have block_a, block_b, boundary_strength")
    attribute = str(edges["attribute"].iloc[0]) if "attribute" in edges.columns else "unknown"

    # Block centroids for terminal-edge location.
    coords = {}
    cpath = DERIVED_DIR / "block_centroids.csv"
    if cpath.exists():
        cdf = pd.read_csv(cpath)
        coords = {str(r.block_id): (float(r.lat), float(r.lon)) for r in cdf.itertuples(index=False)}

    # Step 4a — Kruskal sweep → the MST merge events (filtration order).
    merges = kruskal_merges(edges)
    merge_deaths = [m[0] for m in merges]

    # Step 3 — natural breaks on the merge subsequence (heuristic, recursive).
    nb = natural_breaks(
        np.asarray(merge_deaths, dtype=float),
        noise_floor_pct=noise_floor_pct,
        break_dominance=break_dominance,
        max_breaks=max_branches - 1,
    )
    breaks = nb["breaks"]

    # Step 4b — branch terminals (interior merges silent).
    branch_records = branch_terminals(merges, breaks)

    # Step 5 — attach spatial location to each branch terminal.
    for rec in branch_records:
        a, b = rec["terminal_block_a"], rec["terminal_block_b"]
        if a in coords and b in coords:
            la, lo_a = coords[a]; lb, lo_b = coords[b]
            rec["lat"] = (la + lb) / 2.0
            rec["lon"] = (lo_a + lo_b) / 2.0
        else:
            rec["lat"] = None
            rec["lon"] = None

    forest_df = pd.DataFrame(branch_records)
    forest_df.to_csv(PROCESSED_DIR / "persistence_forest.csv", index=False)

    # Standard H0 barcode (one death per merge) — kept only for contrast.
    h0 = pd.DataFrame({
        "birth": 0.0,
        "death": merge_deaths,
        "persistence": merge_deaths,
        "infinite": False,
    })
    h0 = pd.concat([h0, pd.DataFrame([{"birth": 0.0, "death": np.inf, "persistence": np.inf, "infinite": True}])],
                   ignore_index=True)
    h0.sort_values("persistence", ascending=False, ignore_index=True).to_csv(
        PROCESSED_DIR / "persistence_h0.csv", index=False)

    # Classification threshold.
    #   gap mode  → sharp = above the highest dominant break (branch k);
    #               ∞ (no edges sharp) when no dominant gap was found.
    #   percentile→ sharp = top (100 - sharp_percentile)% of edges, i.e. the
    #               high-dissimilarity tail, regardless of whether a gap exists.
    if threshold_mode == "percentile":
        sharp_threshold = float(np.percentile(edges["boundary_strength"], sharp_percentile))
    else:
        sharp_threshold = breaks[-1] if breaks else float("inf")
    out = edges.copy()
    out["branch"] = out["boundary_strength"].map(lambda d: _branch_of(float(d), breaks))
    out["is_sharp"] = out["boundary_strength"] >= sharp_threshold
    out["threshold"] = sharp_threshold
    out.to_csv(PROCESSED_DIR / "boundary_classified.csv", index=False)

    n_sharp = int(out["is_sharp"].sum())
    n_total = int(len(out))
    # Gap-dominance ratio (largest / second-largest gap above the floor) —
    # this is exactly what break_dominance is tested against, so exposing it
    # makes the parameter's effect legible.
    tg = nb["top_gaps"]
    gap_ratio = (tg[0] / tg[1]) if len(tg) > 1 and tg[1] > 0 else None

    # In gap mode an infinite threshold means "no break ⇒ nothing sharp".
    threshold_out = (None if (threshold_mode == "gap" and not breaks)
                     else round(sharp_threshold, 5))

    stats = {
        "attribute": attribute,
        "method": "forest_filtration_heuristic_breaks",
        "threshold_mode": threshold_mode,
        "params": {
            "noise_floor_pct": noise_floor_pct,
            "break_dominance": break_dominance,
            "max_branches": max_branches,
            "sharp_percentile": sharp_percentile,
        },
        "gap_dominance_ratio": (round(gap_ratio, 3) if gap_ratio is not None else None),
        "n_branches": len(breaks) + 1,
        "breaks": [round(b, 5) for b in breaks],
        "sharp_threshold": threshold_out,
        "noise_floor": round(nb["noise_floor"], 5),
        "dominant_gaps": nb["dominant_gaps"],
        "top_gaps": nb["top_gaps"],
        "n_merges": len(merge_deaths),
        "n_edges": n_total,
        "n_sharp": n_sharp,
        "n_gradual": n_total - n_sharp,
        "pct_sharp": round(100.0 * n_sharp / n_total, 2) if n_total else 0.0,
        "branches": [
            {k: r[k] for k in ("branch", "birth", "death", "persistence", "n_merges",
                               "terminal_block_a", "terminal_block_b", "lat", "lon")}
            for r in branch_records
        ],
    }
    (PROCESSED_DIR / "stage6_stats.json").write_text(json.dumps(stats, indent=2, default=str), encoding="utf-8")

    print(
        f"Stage 6 [forest, {attribute}]: {len(breaks)} break(s) → {len(breaks)+1} branches; "
        f"sharp_threshold={stats['sharp_threshold']}; {n_sharp}/{n_total} edges sharp "
        f"({stats['pct_sharp']}%); {len(merge_deaths)} merges."
    )
    return stats


if __name__ == "__main__":
    run()
