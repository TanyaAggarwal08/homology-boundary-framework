"""
pipeline/frontage_edges.py  —  per-segment "frontage" boundary values.

Instead of collapsing a whole block to one centre-point attribute (Stage 5),
this represents each STREET SEGMENT by the parcels that actually *face* it on
each side, and scores the edge as the contrast between the two facing sets.
Each side is **length-weighted**: a parcel counts in proportion to how many
metres of its boundary front that particular street (its frontage length),
not its area — because a boundary is about street frontiers, and a corner
parcel's long face and short face must count differently on their two streets.

Method
------
1. Assign every 2020 parcel (parcels_2020.geojson) to a block by
   point-in-polygon (its representative interior point ∈ blocks.geojson).
2. For each block, its bounding segments = the street segments that list it
   as block_a or block_b (street_segments_mapped.csv). A parcel FRONTS a
   bounding segment S if its boundary runs within FRONT_BUFFER_M of S; the
   **frontage length** is how many metres of the parcel's boundary lie along
   S (its boundary ∩ a thin buffer of S, projected onto S). A mid-block lot
   fronts one street; a corner lot fronts two (long face + short face,
   measured separately); a whole-block parcel fronts all its streets — each
   with its own length. Guards: drop frontages below MIN_FRONT_M (corner
   clips); keep the nearest segment as a floor so no parcel is orphaned.
3. For a segment S separating blocks A|B:
       side_A = parcels fronting S in block A, weighted by their frontage len
       side_B = parcels fronting S in block B, weighted by their frontage len
   Aggregate each side over its facing parcels (length-weighted):
       value / age : Σ(xᵢ·lenᵢ) / Σ(lenᵢ)   (length-weighted mean)
       zoning      : composition vector, fraction of the side's frontage
                     LENGTH in each config land-use category (residential,
                     commercial, industrial, mixed, institutional, other)
4. Edge value = contrast between the two sides:
       d_value = |value_A − value_B| / max(value_A, value_B)      ∈ [0,1]
       d_age   = |age_A   − age_B|   / max(age_A, age_B)          ∈ [0,1]
       d_zoning= ½ Σ_c |z_c(A) − z_c(B)|   (total-variation)      ∈ [0,1]
       d_all   = mean of the available components
   saved as one row per segment.

Adjacency is preserved (a segment carries its own block_a/block_b pair), so
this is a drop-in, honest, per-edge alternative to boundary_network.csv.

Input:
    data/derived/parcels_2020.geojson
    data/derived/blocks.geojson
    data/derived/street_segments_mapped.csv
Output:
    data/processed/frontage_edges.csv
    data/processed/frontage_edges_stats.json
"""

import json
import logging
from collections import defaultdict

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString, Point

from pipeline.config import (DERIVED_DIR, PROCESSED_DIR, GEOGRAPHIC_CRS, PROJECTED_CRS,
                             ZONING_CATEGORIES)

log = logging.getLogger(__name__)
ZKEYS = list(ZONING_CATEGORIES)                # config land-use categories, fixed order

# A parcel fronts a bounding segment if its boundary runs within this many
# metres of it (≈ Vancouver street half-width + setback: catches local ~10 m
# and arterial ~15 m frontages, stays under block depth ~37 m).
FRONT_BUFFER_M = 16.0
# A frontage shorter than this is a corner clip, not real frontage → dropped.
MIN_FRONT_M = 3.0
# A side whose parcels total less frontage than this is too thin to trust.
MIN_SIDE_LEN_M = 3.0
# Adaptive recovery: when a segment side catches NO parcel at FRONT_BUFFER_M
# (wide arterial + set-back development: buildings behind parking/plaza), widen
# the buffer for that side only, in steps, up to this max (≈ block depth) so the
# boundary is not silently dropped from the network.
FRONT_BUFFER_STEP_M = 8.0
FRONT_BUFFER_MAX_M = 40.0


def _assign_parcels_to_blocks(parcels: gpd.GeoDataFrame, blocks: gpd.GeoDataFrame) -> np.ndarray:
    """Point-in-polygon on each parcel's interior point; nearest-block fallback."""
    reps = parcels.geometry.representative_point()
    pts = gpd.GeoDataFrame(geometry=reps, crs=parcels.crs)
    within = gpd.sjoin(pts, blocks[["block_id", "geometry"]], how="left", predicate="within")
    within = within[~within.index.duplicated(keep="first")].reindex(parcels.index)
    block_id = within["block_id"].to_numpy(dtype=object)
    miss = pd.isna(block_id)
    if miss.any():
        near = gpd.sjoin_nearest(pts[miss.tolist()], blocks[["block_id", "geometry"]], how="left")
        near = near[~near.index.duplicated(keep="first")]
        block_id[miss] = near["block_id"].reindex(pts.index[miss]).to_numpy(dtype=object)
    return block_id


def _frontage_length(boundary, seg_line: LineString, seg_buf) -> float:
    """Metres of the parcel boundary running along S: boundary ∩ buffer(S),
    projected onto S, extent taken (the street span the parcel covers)."""
    piece = boundary.intersection(seg_buf)
    if piece.is_empty:
        return 0.0
    coords = []

    def _collect(g):
        gt = g.geom_type
        if gt == "LineString":
            coords.extend(g.coords)
        elif gt == "Point":
            coords.append((g.x, g.y))
        elif gt in ("MultiLineString", "MultiPoint", "GeometryCollection"):
            for gg in g.geoms:
                _collect(gg)

    _collect(piece)
    if len(coords) < 2:
        return 0.0
    ts = [seg_line.project(Point(c)) for c in coords]
    return float(max(ts) - min(ts))


def _frontage_pairs(parcels: gpd.GeoDataFrame, segs: gpd.GeoDataFrame) -> list:
    """(parcel_position, seg_idx, frontage_len_m) for every street a parcel
    fronts: all bounding segments within FRONT_BUFFER_M whose measured frontage
    ≥ MIN_FRONT_M, plus a nearest-segment floor so no parcel is orphaned."""
    block_segs = defaultdict(list)
    for i, (a, b) in enumerate(zip(segs["block_a"], segs["block_b"])):
        if a:
            block_segs[a].append(i)
        if b:
            block_segs[b].append(i)

    seg_geom = segs.geometry.to_numpy()
    seg_buf = [g.buffer(FRONT_BUFFER_M) for g in seg_geom]      # precompute once
    pgeom = parcels.geometry.to_numpy()
    pblock = parcels["block_id"].to_numpy(dtype=object)

    triples = []
    for pi in range(len(parcels)):
        cand = block_segs.get(pblock[pi])
        if not cand:
            continue
        g = pgeom[pi]
        bnd = g.boundary
        dists = [(si, g.distance(seg_geom[si])) for si in cand]
        near_si = min(dists, key=lambda t: t[1])[0]
        within = {si for si, d in dists if d <= FRONT_BUFFER_M}
        within.add(near_si)                                     # floor
        measured = [(si, _frontage_length(bnd, seg_geom[si], seg_buf[si])) for si in within]
        kept = [(si, fl) for si, fl in measured if fl >= MIN_FRONT_M]
        if not kept:                                            # orphan → nearest gets a floor weight
            nf = next((fl for si, fl in measured if si == near_si), 0.0)
            kept = [(near_si, max(nf, MIN_FRONT_M))]
        for si, fl in kept:
            triples.append((pi, si, fl))
    return triples


def _recover_missing_sides(segs, parcels, side, p_val, p_age, p_z, p_blk) -> int:
    """Adaptive-buffer recovery (fix a). For every adjacency-segment SIDE that
    caught zero parcels at FRONT_BUFFER_M — but whose block *does* have parcels —
    widen the buffer for that (segment, block) in FRONT_BUFFER_STEP_M steps up to
    FRONT_BUFFER_MAX_M until the block's set-back parcels are found, then add them
    to that side. Recovers boundaries on wide arterials / set-back developments
    (mixed frontages behind parking) that the fixed 16 m buffer silently dropped.
    Sides whose block genuinely has no parcels (parks, rail) stay empty."""
    seg_geom = segs.geometry.to_numpy()
    pgeom = parcels.geometry.to_numpy()
    block_parcels = defaultdict(list)
    for pi in range(len(p_blk)):
        block_parcels[p_blk[pi]].append(pi)

    todo = []
    for i, (a, b) in enumerate(zip(segs["block_a"], segs["block_b"])):
        if not a or not b or a == b:
            continue
        for blk in (a, b):
            if (i, blk) not in side and block_parcels.get(blk):
                todo.append((i, blk))

    n_recovered = 0
    for i, blk in todo:
        g = seg_geom[i]
        cand = block_parcels[blk]
        buf = FRONT_BUFFER_M
        while buf < FRONT_BUFFER_MAX_M - 1e-9:
            buf = min(buf + FRONT_BUFFER_STEP_M, FRONT_BUFFER_MAX_M)
            seg_buf = g.buffer(buf)
            found = []
            for pi in cand:
                pg = pgeom[pi]
                if pg.distance(g) <= buf:
                    fl = _frontage_length(pg.boundary, g, seg_buf)
                    if fl >= MIN_FRONT_M:
                        found.append((pi, fl))
            if found:
                s = side[(i, blk)]
                for pi, fl in found:
                    s["len"].append(fl)
                    s["value"].append(p_val[pi])
                    s["age"].append(p_age[pi] if pd.notna(p_age[pi]) else np.nan)
                    s["z"].append(p_z[pi])
                n_recovered += 1
                break
    return n_recovered


def _agg_side(length, value, age, zclass):
    """Length-weighted value/age + frontage-length zoning vector for one side."""
    L = float(length.sum())
    if L < MIN_SIDE_LEN_M or len(length) == 0:
        return None
    val = float(np.average(value, weights=length))
    am = np.isfinite(age)
    age_w = float(np.average(age[am], weights=length[am])) if am.any() else np.nan
    z = {k: 0.0 for k in ZKEYS}
    for c, l in zip(zclass, length):
        z[c] = z.get(c, 0.0) + l
    zvec = [z[k] / L for k in ZKEYS]
    return {"n": int(len(length)), "frontlen": L, "value": val, "age": age_w, "zvec": zvec}


def _scalar_d(xa, xb):
    if xa is None or xb is None or not np.isfinite(xa) or not np.isfinite(xb):
        return np.nan
    m = max(abs(xa), abs(xb))
    return abs(xa - xb) / m if m > 0 else 0.0


def _zoning_tv(za, zb):
    """Total-variation distance between the two zoning composition vectors ∈ [0, 1] —
    ½·Σ_c |z_c(A) − z_c(B)|, the share of the frontage land-use mix that differs."""
    return 0.5 * float(np.sum(np.abs(np.asarray(za) - np.asarray(zb))))


def run() -> dict:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s  %(levelname)-7s  %(message)s", datefmt="%H:%M:%S")
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    log.info("Loading parcels + blocks + segments …")
    parcels = gpd.read_file(DERIVED_DIR / "parcels_2020.geojson").to_crs(PROJECTED_CRS)
    parcels["zclass"] = parcels["zoning_category"].fillna("other")
    blocks = gpd.read_file(DERIVED_DIR / "blocks.geojson").to_crs(PROJECTED_CRS)
    blocks["block_id"] = blocks["block_id"].astype(str)

    seg = pd.read_csv(DERIVED_DIR / "street_segments_mapped.csv")
    for c in ("block_a", "block_b"):
        seg[c] = seg[c].fillna("").astype(str).replace({"nan": ""})
    seg_lines = [LineString([(r.lon1, r.lat1), (r.lon2, r.lat2)]) for r in seg.itertuples(index=False)]
    segs = gpd.GeoDataFrame(seg, geometry=seg_lines, crs=GEOGRAPHIC_CRS).to_crs(PROJECTED_CRS)

    log.info("Assigning %d parcels to blocks …", len(parcels))
    parcels["block_id"] = _assign_parcels_to_blocks(parcels, blocks)
    parcels = parcels[pd.notna(parcels["block_id"])].copy()
    parcels["block_id"] = parcels["block_id"].astype(str)

    log.info("Measuring parcel frontage length on each street it faces …")
    triples = _frontage_pairs(parcels, segs)

    p_val = parcels["value_total"].to_numpy()
    p_age = parcels["age_2020"].to_numpy()
    p_z = parcels["zclass"].to_numpy(dtype=object)
    p_blk = parcels["block_id"].to_numpy(dtype=object)
    side = defaultdict(lambda: {"len": [], "value": [], "age": [], "z": []})
    for pi, si, fl in triples:
        s = side[(si, p_blk[pi])]
        s["len"].append(fl)
        s["value"].append(p_val[pi])
        s["age"].append(p_age[pi] if pd.notna(p_age[pi]) else np.nan)
        s["z"].append(p_z[pi])

    log.info("Adaptive-buffer recovery for segment sides empty at %.0f m …", FRONT_BUFFER_M)
    n_recovered = _recover_missing_sides(segs, parcels, side, p_val, p_age, p_z, p_blk)
    log.info("  recovered %d set-back sides (widened up to %.0f m)", n_recovered, FRONT_BUFFER_MAX_M)

    def agg(seg_idx, block_id):
        s = side.get((seg_idx, block_id))
        if not s:
            return None
        return _agg_side(np.asarray(s["len"], float), np.asarray(s["value"], float),
                         np.asarray(s["age"], float), s["z"])

    log.info("Scoring %d segments by frontage contrast …", len(segs))
    rows, n_both = [], 0
    for i, r in enumerate(segs.itertuples(index=False)):
        a_id, b_id = r.block_a, r.block_b
        if not a_id or not b_id or a_id == b_id:
            continue                                    # city-edge / non-adjacency segment
        A, B = agg(i, a_id), agg(i, b_id)
        d_value = _scalar_d(A["value"], B["value"]) if A and B else np.nan
        d_age = _scalar_d(A["age"], B["age"]) if A and B else np.nan
        d_zoning = _zoning_tv(A["zvec"], B["zvec"]) if A and B else np.nan
        comps = [d for d in (d_value, d_age, d_zoning) if np.isfinite(d)]
        d_all = float(np.mean(comps)) if comps else np.nan
        if A and B:
            n_both += 1
        rows.append({
            "segment_id": r.segment_id, "street_name": r.street_name,
            "block_a": a_id, "block_b": b_id,
            "midpoint_lat": r.midpoint_lat, "midpoint_lon": r.midpoint_lon,
            "n_parcels_a": A["n"] if A else 0, "n_parcels_b": B["n"] if B else 0,
            "frontlen_a": round(A["frontlen"], 1) if A else 0.0,
            "frontlen_b": round(B["frontlen"], 1) if B else 0.0,
            "value_a": round(A["value"], 1) if A else np.nan,
            "value_b": round(B["value"], 1) if B else np.nan,
            "age_a": round(A["age"], 2) if A and np.isfinite(A["age"]) else np.nan,
            "age_b": round(B["age"], 2) if B and np.isfinite(B["age"]) else np.nan,
            "zoning_a": json.dumps([round(x, 4) for x in A["zvec"]]) if A else "",
            "zoning_b": json.dumps([round(x, 4) for x in B["zvec"]]) if B else "",
            "d_value": d_value, "d_age": d_age, "d_zoning": d_zoning, "d_all": d_all,
        })

    df = pd.DataFrame(rows)
    out = PROCESSED_DIR / "frontage_edges.csv"
    df.to_csv(out, index=False)

    def med(col):
        v = df[col].dropna()
        return round(float(v.median()), 4) if len(v) else None

    stats = {
        "zoning_classes": ZKEYS,
        "front_buffer_m": FRONT_BUFFER_M, "min_front_m": MIN_FRONT_M,
        "weighting": "frontage_length",
        "n_parcels_used": int(len(parcels)),
        "n_frontage_pairs": int(len(triples)),
        "n_segments_total": int(len(segs)),
        "n_adjacency_segments": int(len(df)),
        "n_both_sides_have_parcels": int(n_both),
        "pct_both_sides": round(100.0 * n_both / max(len(df), 1), 1),
        "n_sides_recovered_adaptive": int(n_recovered),
        "front_buffer_max_m": FRONT_BUFFER_MAX_M,
        "median_frontlen_per_side": round(float(pd.concat([df["frontlen_a"], df["frontlen_b"]]).replace(0, np.nan).median()), 1),
        "median_d_value": med("d_value"), "median_d_age": med("d_age"),
        "median_d_zoning": med("d_zoning"), "median_d_all": med("d_all"),
    }
    (PROCESSED_DIR / "frontage_edges_stats.json").write_text(json.dumps(stats, indent=2))
    log.info("Wrote %d segment rows → %s\n%s", len(df), out.name, json.dumps(stats, indent=2))
    return stats


if __name__ == "__main__":
    run()
