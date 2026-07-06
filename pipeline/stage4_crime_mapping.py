"""
pipeline/stage4_crime_mapping.py
Stage 4 — Crime-to-segment mapping and edge-count join.

This is the final *pre-topology* stage.  It maps each crime of the
selected type to a street segment, then aggregates crime counts onto the
spatial-graph edges produced by Stage 3.

It is adapted from the reference implementation's Stage 8.  The reference
joined crime counts onto the *classified* boundary/interior segment file
emitted by the Persistent-Homology classification stage (which carried
``label``, ``persistent_cluster_id`` and ``cluster_persistence``
columns).  Those fields are products of the TDA workflow and are
intentionally NOT produced here.  Instead crime counts are joined onto
the Stage-3 sharpness graph, so the resulting tables expose
``sharpness_weight`` and segment geometry — everything a downstream
methodology needs, with no topological assumptions baked in.

Input:
    data/derived/vpd_crime.csv
    data/derived/street_segments_mapped.csv
    data/processed/graph_{weight_config}.csv

Outputs:
    data/processed/crimes_mapped_{config}_{crime}.csv
    data/processed/segment_crime_counts_{config}_{crime}.csv
    data/processed/stage4_stats_{config}_{crime}.json
"""

import json
import logging
import re

import numpy as np
import pandas as pd

from pipeline.config import DERIVED_DIR, MATCH_RATE_WARNING_THRESHOLD, PROCESSED_DIR

log = logging.getLogger(__name__)


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(name)).strip("_")


def _crime_tag(crime_type: str) -> str:
    return _safe_name(crime_type)


def _pair_key(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a <= b else (b, a)


def _normalize_street_name(name: str) -> str:
    if not isinstance(name, str):
        return ""
    s = name.upper().strip()
    s = re.sub(r"[.,]", "", s)
    s = re.sub(r"\s+", " ", s)

    token_map = {
        "STREET": "ST", "ST": "ST",
        "AVENUE": "AVE", "AVE": "AVE", "AV": "AVE",
        "DRIVE": "DR", "DR": "DR",
        "BOULEVARD": "BLVD", "BLVD": "BLVD",
        "ROAD": "RD", "RD": "RD",
        "COURT": "CT", "CRT": "CT", "CT": "CT",
        "PLACE": "PL", "PL": "PL",
        "LANE": "LN", "LN": "LN",
    }

    parts = []
    for tok in s.split():
        parts.append(token_map.get(tok, tok))
    return " ".join(parts)


def _parse_crime_hundred_block(raw: str) -> tuple[int | None, str]:
    if not isinstance(raw, str):
        return None, ""
    s = raw.upper().strip()
    # "OFFSET TO PROTECT PRIVACY" = redacted; "X NK_LOC …" = unknown location.
    if not s or "OFFSET TO PROTECT PRIVACY" in s or "NK_LOC" in s:
        return None, ""
    s = s.replace(" BLOCK", "")
    # VPD masks the last two digits with X: "10XX GRANVILLE ST" (1000-1099),
    # "1XX WATER ST" (100-199).  Accept that wildcard form AND a plain "<num> <street>".
    m = re.match(r"(\d+)(X*)\s+(.+)", s)
    if not m:
        return None, ""
    digits, xs = m.group(1), m.group(2)
    hundred_prefix = int(digits) * 100 if xs else (int(digits) // 100) * 100
    street = _normalize_street_name(m.group(3))
    return hundred_prefix, street


def _nearest_segment(lat: float, lon: float, seg_lat: np.ndarray, seg_lon: np.ndarray) -> int:
    d2 = (seg_lat - lat) ** 2 + (seg_lon - lon) ** 2
    return int(np.argmin(d2))


def run(weight_config_name: str, crime_type: str, use_fallback_matches: bool = True) -> dict:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    config = _safe_name(weight_config_name)
    ctag = _crime_tag(crime_type)

    crime_path = DERIVED_DIR / "vpd_crime.csv"
    mapped_path = DERIVED_DIR / "street_segments_mapped.csv"
    graph_path = PROCESSED_DIR / f"graph_{config}.csv"

    crimes = pd.read_csv(crime_path)
    mapped = pd.read_csv(mapped_path)
    graph = pd.read_csv(graph_path)

    req_crimes = {"crime_id", "type", "hundred_block", "lat", "lon"}
    req_mapped = {"segment_id", "street_name", "block_a", "block_b", "midpoint_lat", "midpoint_lon"}
    req_graph = {"block_a", "block_b", "sharpness_weight", "segment_midpoint_lat", "segment_midpoint_lon"}
    if req_crimes - set(crimes.columns):
        raise ValueError(f"Missing columns in {crime_path.name}: {sorted(req_crimes - set(crimes.columns))}")
    if req_mapped - set(mapped.columns):
        raise ValueError(f"Missing columns in {mapped_path.name}: {sorted(req_mapped - set(mapped.columns))}")
    if req_graph - set(graph.columns):
        raise ValueError(f"Missing columns in {graph_path.name}: {sorted(req_graph - set(graph.columns))}")

    # crime_type filter by case-insensitive substring.
    mask = crimes["type"].astype(str).str.contains(str(crime_type), case=False, regex=False)
    crimes_f = crimes.loc[mask].copy()

    mapped["street_norm"] = mapped["street_name"].astype(str).map(_normalize_street_name)
    street_to_indices = {}
    for i, sname in enumerate(mapped["street_norm"]):
        street_to_indices.setdefault(sname, []).append(i)

    # Spatial-graph edges keyed by ordered block pair.
    graph_pair_to_meta = {}
    for row in graph.itertuples(index=False):
        key = _pair_key(str(row.block_a), str(row.block_b))
        graph_pair_to_meta[key] = {
            "sharpness_weight": float(row.sharpness_weight),
            "segment_midpoint_lat": float(row.segment_midpoint_lat),
            "segment_midpoint_lon": float(row.segment_midpoint_lon),
        }

    seg_lat = pd.to_numeric(mapped["midpoint_lat"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    seg_lon = pd.to_numeric(mapped["midpoint_lon"], errors="coerce").fillna(0.0).to_numpy(dtype=float)

    mapped_rows = []
    direct = tie = fallback = unmatched = 0

    for row in crimes_f.itertuples(index=False):
        crime_id = int(row.crime_id)
        hb = str(row.hundred_block) if isinstance(row.hundred_block, str) else ""
        lat = float(row.lat) if pd.notna(row.lat) else np.nan
        lon = float(row.lon) if pd.notna(row.lon) else np.nan

        _, street_norm = _parse_crime_hundred_block(hb)
        candidates = street_to_indices.get(street_norm, []) if street_norm else []

        chosen_idx = None
        method = None

        if len(candidates) == 1:
            chosen_idx = candidates[0]
            method = "direct"
            direct += 1
        elif len(candidates) > 1:
            if np.isfinite(lat) and np.isfinite(lon):
                local_lat = seg_lat[candidates]
                local_lon = seg_lon[candidates]
                local_best = int(np.argmin((local_lat - lat) ** 2 + (local_lon - lon) ** 2))
                chosen_idx = candidates[local_best]
                method = "proximity_tiebreak"
                tie += 1
            else:
                method = "unmatched"
        else:
            if use_fallback_matches and np.isfinite(lat) and np.isfinite(lon):
                chosen_idx = _nearest_segment(lat, lon, seg_lat, seg_lon)
                method = "fallback_spatial"
                fallback += 1
            else:
                method = "unmatched"

        if chosen_idx is None:
            unmatched += 1
            mapped_rows.append({
                "crime_id": crime_id,
                "segment_id": None,
                "block_a": None,
                "block_b": None,
                "match_method": "unmatched",
                "sharpness_weight": None,
            })
            continue

        srow = mapped.iloc[chosen_idx]
        a = str(srow["block_a"]) if pd.notna(srow["block_a"]) else ""
        b = str(srow["block_b"]) if pd.notna(srow["block_b"]) else ""
        key = _pair_key(a, b)
        meta = graph_pair_to_meta.get(key)

        mapped_rows.append({
            "crime_id": crime_id,
            "segment_id": int(srow["segment_id"]),
            "block_a": a,
            "block_b": b,
            "match_method": method,
            "sharpness_weight": float(meta["sharpness_weight"]) if meta else None,
        })

    mapped_df = pd.DataFrame(mapped_rows)
    mapped_out = PROCESSED_DIR / f"crimes_mapped_{config}_{ctag}.csv"
    mapped_df.to_csv(mapped_out, index=False)

    counts = mapped_df.dropna(subset=["block_a", "block_b"]).groupby(["block_a", "block_b"], as_index=False).size()
    counts = counts.rename(columns={"size": "crime_count"})

    graph2 = graph.copy()
    graph2["_key"] = graph2.apply(lambda r: _pair_key(str(r["block_a"]), str(r["block_b"])), axis=1)
    counts["_key"] = counts.apply(lambda r: _pair_key(str(r["block_a"]), str(r["block_b"])), axis=1)

    joined = graph2.merge(counts[["_key", "crime_count"]], on="_key", how="left")
    joined["crime_count"] = joined["crime_count"].fillna(0).astype(int)

    out_counts = joined[[
        "block_a", "block_b", "crime_count", "sharpness_weight",
        "segment_midpoint_lat", "segment_midpoint_lon",
    ]]

    counts_out = PROCESSED_DIR / f"segment_crime_counts_{config}_{ctag}.csv"
    out_counts.to_csv(counts_out, index=False)

    total_input = int(len(crimes_f))
    total_matched = int((mapped_df["match_method"] != "unmatched").sum())
    direct_rate = (100.0 * direct / total_input) if total_input else 0.0
    total_crimes_on_edges = int(out_counts["crime_count"].sum())

    stats = {
        "crime_type": str(crime_type),
        "total_input_crimes": total_input,
        "direct_matches": int(direct),
        "proximity_tiebreak": int(tie),
        "fallback_spatial": int(fallback),
        "unmatched": int(unmatched),
        "direct_match_rate_pct": float(direct_rate),
        "total_matched": int(total_matched),
        "n_graph_edges": int(len(out_counts)),
        "total_crimes_on_edges": total_crimes_on_edges,
    }

    stats_out = PROCESSED_DIR / f"stage4_stats_{config}_{ctag}.json"
    stats_out.write_text(json.dumps(stats, indent=2), encoding="utf-8")

    if (direct_rate / 100.0) < MATCH_RATE_WARNING_THRESHOLD:
        print(
            f"WARNING: Direct match rate {direct_rate:.1f}% is below threshold "
            f"{MATCH_RATE_WARNING_THRESHOLD * 100:.1f}%. This may reflect privacy-offset "
            "crime points or sparse canonical hundred-block matches."
        )

    return stats


if __name__ == "__main__":
    run("Equal", "Break and Enter")
