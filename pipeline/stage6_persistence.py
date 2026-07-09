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


def single_largest_gap(merge_deaths: np.ndarray, noise_floor_pct: float = 10.0) -> dict:
    """The revised-notes primary rule (Pass 1) — cut at the SINGLE largest gap.

    Sort the merge heights, take the gaps between consecutive values above the
    noise floor, and put the cut τ at the midpoint of the single biggest gap:

        j* = argmax_j (ℓ_{j+1} − ℓ_j) ,   τ = (ℓ_{j*} + ℓ_{j*+1}) / 2

    Parameter-free (no break_dominance): the number of regions falls out of the
    one biggest jump. Returns the same shape as ``natural_breaks`` so the two are
    interchangeable in ``run``.
    """
    s = np.sort(np.asarray(merge_deaths, dtype=float))
    empty = {"breaks": [], "noise_floor": float(s[0]) if s.size else 0.0,
             "dominant_gaps": [], "top_gaps": []}
    if s.size < 2:
        return empty
    floor = float(np.percentile(s, noise_floor_pct))
    top = s[s >= floor]
    if top.size < 2:
        return empty
    gaps = np.diff(top)
    j = int(np.argmax(gaps))
    brk = float((top[j] + top[j + 1]) / 2.0)
    return {
        "breaks": [brk],
        "noise_floor": floor,
        "dominant_gaps": [round(float(gaps[j]), 5)],
        "top_gaps": [round(float(g), 5) for g in np.sort(gaps)[::-1][:10]],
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


# ── Step 4b: bottleneck-bootstrap significance of the break ─────────────
#
# The single-largest-gap cut is parameter-free but can be "jumpy" when two gaps
# are close (the gap_dominance_ratio ≈ 1 case). Step 4b decides whether the cut
# is REAL by resampling the data's own sampling unit — the parcels inside each
# block — re-aggregating every block attribute exactly as Stages 1 & 5 do,
# recomputing the MST merge heights, and measuring how far each resampled H0
# diagram sits from the observed one in the bottleneck metric. The break is
# accepted iff the observed gap exceeds 2× the (1−α) quantile of those
# distances (the AuToMATo / bottleneck-bootstrap rule). This replaces the free
# `break_dominance` with a data-driven significance statement.

def _trim_mean(vals: np.ndarray, sd_trim: float) -> float:
    """Mean after dropping values > sd_trim SD from the mean — mirrors
    stage1._trim_series (keep-all fallback when trimming would empty the set)."""
    v = vals[~np.isnan(vals)]
    if v.size == 0:
        return np.nan
    if sd_trim <= 0:
        return float(v.mean())
    mu, sd = float(v.mean()), float(v.std())
    if sd == 0:
        return mu
    kept = v[np.abs(v - mu) <= sd_trim * sd]
    return float(kept.mean()) if kept.size else mu


def _prepare_block_parcels(parcels: pd.DataFrame, block2idx: dict, attribute: str,
                           cats: list, has_area: bool) -> dict:
    """block-index → per-attribute parcel arrays, for fast resampling.

    Only the arrays the active ``attribute`` needs are materialised (value → v;
    age → a; zoning → category index + area; all → everything)."""
    need_v = attribute in ("value", "all")
    need_a = attribute in ("age", "all")
    need_z = attribute in ("zoning", "all")
    cat2i = {c: i for i, c in enumerate(cats)}
    out = {}
    for bid, grp in parcels.groupby("block_id"):
        bidx = block2idx.get(str(bid))
        if bidx is None:
            continue
        rec = {"n": len(grp)}
        if need_v:
            rec["v"] = grp["assessed_value"].to_numpy(dtype=float)
        if need_a:
            rec["a"] = grp["age"].to_numpy(dtype=float)
        if need_z:
            rec["cat"] = grp["zoning_category"].map(cat2i).to_numpy(dtype=float)
            rec["area"] = (grp["parcel_area_m2"].to_numpy(dtype=float)
                           if has_area else None)
        out[bidx] = rec
    return out


def _aggregate_blocks(block_parcels: dict, n_nodes: int, attribute: str, cats: list,
                      has_area: bool, sd_trim: float, rng=None):
    """Re-aggregate every block's attribute vector. If ``rng`` is given, resample
    each block's parcels with replacement first (the bootstrap); otherwise use
    all parcels (the observed recompute). Returns (v, a, Z) with unused ones None."""
    need_v = attribute in ("value", "all")
    need_a = attribute in ("age", "all")
    need_z = attribute in ("zoning", "all")
    v = np.full(n_nodes, np.nan) if need_v else None
    a = np.full(n_nodes, np.nan) if need_a else None
    Z = np.zeros((n_nodes, len(cats))) if need_z else None
    for bidx, rec in block_parcels.items():
        m = rec["n"]
        sel = rng.integers(0, m, m) if rng is not None else slice(None)
        if need_v:
            v[bidx] = _trim_mean(rec["v"][sel], sd_trim)
        if need_a:
            a[bidx] = _trim_mean(rec["a"][sel], sd_trim)
        if need_z:
            ci_sel = rec["cat"][sel]
            if has_area and rec["area"] is not None:
                # Area-weighted fractions; NaN areas are ignored, matching pandas .sum().
                aw = rec["area"][sel]
                good = ~np.isnan(aw) & ~np.isnan(ci_sel)
                cig, awg = ci_sel[good].astype(int), aw[good]
                if awg.sum() > 0:
                    np.add.at(Z[bidx], cig, awg)
                    Z[bidx] /= Z[bidx].sum()
            else:
                ci = ci_sel[~np.isnan(ci_sel)].astype(int)
                if ci.size:
                    counts = np.bincount(ci, minlength=len(cats)).astype(float)
                    Z[bidx] = counts / counts.sum()
    return v, a, Z


def _edge_dissim(attribute: str, transform: str, v, a, Z, ai: np.ndarray, bi: np.ndarray) -> np.ndarray:
    """Vectorised per-edge dissimilarity for the active attribute — mirrors
    stage5 (winsor/log/raw for value, |Δ|/max for age, ½·Σ|Δ| for zoning)."""
    def scalar(x):
        xa, xb = x[ai], x[bi]
        denom = np.maximum(np.abs(xa), np.abs(xb))
        return np.where(denom > 0, np.abs(xa - xb) / denom, 0.0)

    dv = da = dz = None
    if attribute in ("value", "all"):
        if transform == "winsor":
            good = v[np.isfinite(v) & (v > 0)]
            lo, hi = np.percentile(good, 1.0), np.percentile(good, cfg.WINSOR_PCT)
            vc = np.clip(v, lo, hi)
            va, vb = vc[ai], vc[bi]
            denom = np.maximum(va, vb)
            dv = np.where(denom > 0, np.abs(va - vb) / denom, 0.0)
        elif transform == "log":
            pos = v[v > 0]
            lmin, lmax = np.log(pos.min()), np.log(pos.max())
            span = (lmax - lmin) or 1.0
            lv = np.where(v > 0, np.log(np.where(v > 0, v, 1.0)), np.nan)
            dv = np.abs(lv[ai] - lv[bi]) / span
            dv = np.where(np.isfinite(dv), dv, 0.0)
        else:
            dv = scalar(v)
    if attribute in ("age", "all"):
        da = scalar(a)
    if attribute in ("zoning", "all"):
        dz = 0.5 * np.sum(np.abs(Z[ai] - Z[bi]), axis=1)
    if attribute == "value":
        return dv
    if attribute == "age":
        return da
    if attribute == "zoning":
        return dz
    return (dv + da + dz) / 3.0


def _kruskal_deaths(weight: np.ndarray, ai: np.ndarray, bi: np.ndarray, n_nodes: int) -> np.ndarray:
    """Union-find MST over precomputed edge arrays → sorted merge heights."""
    order = np.argsort(weight, kind="stable")
    parent = np.arange(n_nodes)

    def find(x):
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    deaths = []
    for k in order:
        ra, rb = find(int(ai[k])), find(int(bi[k]))
        if ra != rb:
            parent[ra] = rb
            deaths.append(weight[k])
    return np.sort(np.asarray(deaths, dtype=float))


def _largest_gap(deaths: np.ndarray, noise_floor_pct: float) -> tuple[float, float]:
    """(gap, τ) of the single largest gap above the noise floor — mirrors
    single_largest_gap so the bootstrap tests the same statistic run() reports."""
    s = np.sort(deaths)
    floor = float(np.percentile(s, noise_floor_pct))
    top = s[s >= floor]
    if top.size < 2:
        return 0.0, float("inf")
    g = np.diff(top)
    j = int(np.argmax(g))
    return float(g[j]), float((top[j] + top[j + 1]) / 2.0)


def bootstrap_break_significance(
    attribute: str,
    value_transform: str = None,
    outlier_sd_trim: float = None,
    observed_deaths=None,
    n_bootstrap: int = None,
    alpha: float = None,
    noise_floor_pct: float = 10.0,
    seed: int = None,
) -> dict:
    """Step 4b — bottleneck-bootstrap significance of the single-largest-gap break.

    Returns a dict with the observed gap, the (1−α) bootstrap band 2·q, the
    verdict, and a bootstrap p-value P(2·W ≥ gap). Everything is recomputed on the
    SAME code path (observed = no-resample; bootstrap = resample), so the band
    reflects pure parcel-sampling variability. ``recompute_max_abs_diff`` is a
    self-check that the no-resample recompute reproduces the pipeline diagram.
    """
    import gudhi

    if value_transform is None:
        value_transform = cfg.VALUE_TRANSFORM_DEFAULT
    if outlier_sd_trim is None:
        outlier_sd_trim = cfg.OUTLIER_SD_TRIM_DEFAULT
    if n_bootstrap is None:
        n_bootstrap = cfg.N_BOOTSTRAP_DEFAULT
    if alpha is None:
        alpha = cfg.BOOTSTRAP_ALPHA
    if seed is None:
        seed = cfg.BOOTSTRAP_SEED

    edges = pd.read_csv(PROCESSED_DIR / "boundary_network.csv")
    edges["block_a"] = edges["block_a"].astype(str)
    edges["block_b"] = edges["block_b"].astype(str)
    nodes = list(pd.unique(pd.concat([edges["block_a"], edges["block_b"]], ignore_index=True)))
    block2idx = {b: i for i, b in enumerate(nodes)}
    n_nodes = len(nodes)
    ai = edges["block_a"].map(block2idx).to_numpy()
    bi = edges["block_b"].map(block2idx).to_numpy()

    # Parcels + Stage-1 derived quantities (age, zoning categories, area handling).
    parcels = pd.read_csv(DERIVED_DIR / "parcels.csv")
    survey_year = int(parcels["year_built"].dropna().max())
    parcels["age"] = (survey_year - parcels["year_built"]).clip(lower=0)
    cats = sorted(parcels["zoning_category"].dropna().unique().tolist())
    has_area = "parcel_area_m2" in parcels.columns and parcels["parcel_area_m2"].notna().any()

    block_parcels = _prepare_block_parcels(parcels, block2idx, attribute, cats, has_area)

    # Observed diagram, recomputed on the bootstrap code path (no resample).
    v0, a0, Z0 = _aggregate_blocks(block_parcels, n_nodes, attribute, cats, has_area,
                                   outlier_sd_trim, rng=None)
    d0 = _edge_dissim(attribute, value_transform, v0, a0, Z0, ai, bi)
    D0 = _kruskal_deaths(d0, ai, bi, n_nodes)
    obs_gap, obs_tau = _largest_gap(D0, noise_floor_pct)

    recompute_diff = None
    if observed_deaths is not None:
        od = np.sort(np.asarray(observed_deaths, dtype=float))
        n = min(od.size, D0.size)
        recompute_diff = float(np.max(np.abs(od[-n:] - D0[-n:]))) if n else None

    D0_dgm = np.column_stack([np.zeros(D0.size), D0])
    rng = np.random.default_rng(seed)
    W = np.empty(n_bootstrap)
    for b in range(n_bootstrap):
        vb, ab, Zb = _aggregate_blocks(block_parcels, n_nodes, attribute, cats, has_area,
                                       outlier_sd_trim, rng=rng)
        db = _edge_dissim(attribute, value_transform, vb, ab, Zb, ai, bi)
        Db = _kruskal_deaths(db, ai, bi, n_nodes)
        Db_dgm = np.column_stack([np.zeros(Db.size), Db])
        W[b] = gudhi.bottleneck_distance(D0_dgm, Db_dgm)

    q = float(np.quantile(W, 1.0 - alpha))
    band = 2.0 * q
    p_value = float(np.mean(2.0 * W >= obs_gap))
    return {
        "method": "parcel_bootstrap_bottleneck",
        "attribute": attribute,
        "n_bootstrap": int(n_bootstrap),
        "alpha": float(alpha),
        "observed_gap": round(obs_gap, 6),
        "observed_tau": round(obs_tau, 6),
        "band_q": round(q, 6),
        "band_2q": round(band, 6),
        "effect_ratio": round(obs_gap / band, 3) if band > 0 else None,
        "significant": bool(obs_gap > band),
        "p_value": round(p_value, 4),
        "bottleneck_mean": round(float(W.mean()), 6),
        "bottleneck_max": round(float(W.max()), 6),
        "recompute_max_abs_diff": recompute_diff,
    }


# ── Orchestrator ───────────────────────────────────────────────────────

def run(
    noise_floor_pct: float = 10.0,
    break_dominance: float = 2.0,
    max_branches: int = 6,
    threshold_mode: str = None,
    sharp_percentile: float = None,
    jenks_theta: float = None,
    bootstrap: bool = None,
    n_bootstrap: int = None,
    bootstrap_alpha: float = None,
    outlier_sd_trim: float = None,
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
    if jenks_theta is None:
        jenks_theta = getattr(cfg, "JENKS_THETA_DEFAULT", 0.8)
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

    # Step 3 — natural break(s) on the merge subsequence.
    #   single_gap → the parameter-free single-largest-gap cut (Pass 1 default);
    #   gap        → the recursive dominant-gap heuristic (break_dominance);
    #   percentile → still computes recursive breaks for the branch structure.
    if threshold_mode == "single_gap":
        nb = single_largest_gap(np.asarray(merge_deaths, dtype=float),
                                noise_floor_pct=noise_floor_pct)
    else:
        nb = natural_breaks(
            np.asarray(merge_deaths, dtype=float),
            noise_floor_pct=noise_floor_pct,
            break_dominance=break_dominance,
            max_breaks=max_branches - 1,
        )
    breaks = nb["breaks"]

    # RecursiveJenks (TOPO Step 3): breaks come from a k=2 Jenks recursion over
    # ALL shared 1-cells (not the MST merge subsequence). Override `breaks` so the
    # forest branches AND the sharp cut both use the RecursiveJenks partition.
    if threshold_mode == "recursive_jenks":
        from pipeline import recursive_jenks as _rjk
        _recs = _rjk.recursive_jenks(edges["boundary_strength"].to_numpy(dtype=float),
                                     theta=float(jenks_theta))
        breaks = _rjk.accepted_breaks(_recs)          # [] when no split clears θ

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
    threshold_out = (None if (threshold_mode in ("gap", "single_gap") and not breaks)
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
    # Step 4b — optional bottleneck-bootstrap significance of the break.
    if bootstrap is None:
        bootstrap = cfg.BOOTSTRAP_SIGNIFICANCE_DEFAULT
    if bootstrap and breaks and threshold_mode in ("single_gap", "gap"):
        try:
            s5 = json.loads((PROCESSED_DIR / "stage5_stats.json").read_text())
            value_transform = s5.get("value_transform", cfg.VALUE_TRANSFORM_DEFAULT)
        except (FileNotFoundError, json.JSONDecodeError):
            value_transform = cfg.VALUE_TRANSFORM_DEFAULT
        stats["bootstrap_significance"] = bootstrap_break_significance(
            attribute=attribute, value_transform=value_transform,
            outlier_sd_trim=outlier_sd_trim, observed_deaths=merge_deaths,
            n_bootstrap=n_bootstrap, alpha=bootstrap_alpha, noise_floor_pct=noise_floor_pct)

    (PROCESSED_DIR / "stage6_stats.json").write_text(json.dumps(stats, indent=2, default=str), encoding="utf-8")

    if "bootstrap_significance" in stats:
        bs = stats["bootstrap_significance"]
        print(f"Stage 6 [Step 4b bootstrap]: gap={bs['observed_gap']} vs band 2q={bs['band_2q']} "
              f"→ break {'SIGNIFICANT' if bs['significant'] else 'NOT significant'} "
              f"(p={bs['p_value']}, B={bs['n_bootstrap']}).")

    print(
        f"Stage 6 [forest, {attribute}]: {len(breaks)} break(s) → {len(breaks)+1} branches; "
        f"sharp_threshold={stats['sharp_threshold']}; {n_sharp}/{n_total} edges sharp "
        f"({stats['pct_sharp']}%); {len(merge_deaths)} merges."
    )
    return stats


if __name__ == "__main__":
    run()
