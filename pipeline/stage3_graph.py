"""
pipeline/stage3_graph.py
Stage 3 — Spatial Graph Assembly

Assembles the block-adjacency sharpness edges (Stage 2) into a single
spatial graph, attaching each edge's endpoint centroids and midpoint and
recording graph-health diagnostics (node/edge counts, isolated nodes,
mean degree, connected components).

Edges come directly from physical block adjacency (shared street
segments, derived in Stage 0), so no distance threshold is applied — the
graph is the full adjacency graph weighted by socioeconomic sharpness.
Centroid distance is still recorded per edge as QA metadata.

Input:
    data/processed/sharpness_{weight_config}.csv
    data/derived/block_centroids.csv

Outputs:
    data/processed/graph_{weight_config}.csv
    data/processed/stage3_stats_{weight_config}.json
"""

import json
import logging
import math
import re
from collections import deque
from typing import Dict, Iterable, List, Set, Tuple

import pandas as pd

from pipeline.config import DERIVED_DIR, PROCESSED_DIR, WEIGHT_CONFIGS

log = logging.getLogger(__name__)

# Mean Earth radius (metres) for haversine distance.
_EARTH_RADIUS_M = 6_371_000.0


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(name)).strip("_")


def _haversine_m(lat_a: float, lon_a: float, lat_b: float, lon_b: float) -> float:
    """Great-circle distance in metres (region-independent)."""
    phi_a, phi_b = math.radians(lat_a), math.radians(lat_b)
    d_phi = math.radians(lat_b - lat_a)
    d_lambda = math.radians(lon_b - lon_a)
    h = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi_a) * math.cos(phi_b) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * _EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def _count_components(
    node_ids: Iterable[str],
    edge_pairs: Iterable[Tuple[str, str]],
) -> Tuple[int, bool]:
    adjacency: Dict[str, Set[str]] = {node_id: set() for node_id in node_ids}
    for a, b in edge_pairs:
        if a in adjacency and b in adjacency:
            adjacency[a].add(b)
            adjacency[b].add(a)

    visited: Set[str] = set()
    n_components = 0
    for start in adjacency:
        if start in visited:
            continue
        n_components += 1
        q = deque([start])
        visited.add(start)
        while q:
            cur = q.popleft()
            for nxt in adjacency[cur]:
                if nxt not in visited:
                    visited.add(nxt)
                    q.append(nxt)

    graph_connected = (n_components == 1) if adjacency else False
    return n_components, graph_connected


def _resolve_config_names(weight_config_name: str) -> List[str]:
    if weight_config_name == "all":
        return list(WEIGHT_CONFIGS.keys())
    return [weight_config_name]


def run(weight_config_name: str) -> dict:
    """Assemble the spatial graph for one (or all) weight configs.

    Returns the stats dict for a single config, or a
    {config_name: stats} mapping when weight_config_name == "all".
    """
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    centroids_path = DERIVED_DIR / "block_centroids.csv"
    centroids_df = pd.read_csv(centroids_path)

    centroid_required = {"block_id", "lat", "lon"}
    missing_centroid = centroid_required - set(centroids_df.columns)
    if missing_centroid:
        raise ValueError(
            f"Missing required columns in {centroids_path.name}: {sorted(missing_centroid)}"
        )

    centroid_lookup = {
        row.block_id: (float(row.lat), float(row.lon))
        for row in centroids_df.itertuples(index=False)
    }
    n_nodes = len(centroid_lookup)

    results = {}
    for config_name in _resolve_config_names(weight_config_name):
        sharpness_path = PROCESSED_DIR / f"sharpness_{config_name}.csv"
        sharp_df = pd.read_csv(sharpness_path)

        sharp_required = {"block_a", "block_b", "sharpness_weight"}
        missing_sharp = sharp_required - set(sharp_df.columns)
        if missing_sharp:
            raise ValueError(
                f"Missing required columns in {sharpness_path.name}: {sorted(missing_sharp)}"
            )

        rows = []
        missing_centroid_count = 0
        for edge in sharp_df.itertuples(index=False):
            block_a, block_b = edge.block_a, edge.block_b
            if block_a not in centroid_lookup or block_b not in centroid_lookup:
                missing_centroid_count += 1
                continue

            lat_a, lon_a = centroid_lookup[block_a]
            lat_b, lon_b = centroid_lookup[block_b]
            rows.append(
                {
                    "block_a": block_a,
                    "block_b": block_b,
                    "centroid_lat_a": lat_a,
                    "centroid_lon_a": lon_a,
                    "centroid_lat_b": lat_b,
                    "centroid_lon_b": lon_b,
                    "distance_m": _haversine_m(lat_a, lon_a, lat_b, lon_b),
                    "sharpness_weight": float(edge.sharpness_weight),
                    "segment_midpoint_lat": (lat_a + lat_b) / 2.0,
                    "segment_midpoint_lon": (lon_a + lon_b) / 2.0,
                }
            )

        if missing_centroid_count > 0:
            log.warning(
                "%s: skipped %d edges due to missing centroids.",
                config_name, missing_centroid_count,
            )

        out_df = pd.DataFrame(
            rows,
            columns=[
                "block_a", "block_b",
                "centroid_lat_a", "centroid_lon_a",
                "centroid_lat_b", "centroid_lon_b",
                "distance_m", "sharpness_weight",
                "segment_midpoint_lat", "segment_midpoint_lon",
            ],
        )

        n_edges = int(len(out_df))
        degree = {node_id: 0 for node_id in centroid_lookup}
        edge_pairs: List[Tuple[str, str]] = []
        for row in out_df.itertuples(index=False):
            degree[row.block_a] += 1
            degree[row.block_b] += 1
            edge_pairs.append((row.block_a, row.block_b))

        n_isolated_nodes = int(sum(1 for d in degree.values() if d == 0))
        mean_degree = (2.0 * n_edges / n_nodes) if n_nodes > 0 else 0.0
        n_components, graph_connected = _count_components(centroid_lookup.keys(), edge_pairs)

        config_safe = _safe_name(config_name)
        out_csv = PROCESSED_DIR / f"graph_{config_safe}.csv"
        out_df.to_csv(out_csv, index=False)

        stats = {
            "weight_config": config_name,
            "n_nodes": int(n_nodes),
            "n_edges": n_edges,
            "n_isolated_nodes": n_isolated_nodes,
            "mean_degree": float(mean_degree),
            "graph_connected": bool(graph_connected),
            "n_components": int(n_components),
        }
        stats_path = PROCESSED_DIR / f"stage3_stats_{config_safe}.json"
        stats_path.write_text(json.dumps(stats, indent=2), encoding="utf-8")

        print(
            f"Stage 3 complete [{config_name}]: "
            f"{n_nodes} nodes, {n_edges} edges, {n_components} components, "
            f"mean degree {mean_degree:.2f}."
        )
        results[config_name] = stats

    # Dashboard runs one config at a time; return the single stats dict.
    if len(results) == 1:
        return next(iter(results.values()))
    return results


if __name__ == "__main__":
    run("Equal")
