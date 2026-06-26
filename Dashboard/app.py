"""
Crime Pattern Dashboard — pre-topology data + mapping pipeline.

This dashboard recreates the data-processing, cleaning, transformation,
crime-mapping and map-visualisation/interaction functionality of the
reference implementation, up to (but not including) the Persistent-
Homology / TDA workflow.

It runs Stages 0–4 (data prep → attributes → sharpness → spatial graph →
crime mapping), persists each run, and renders:
  • a sharpness-distribution histogram,
  • a crime-incidence vs. sharpness scatter with trend/CI controls,
  • a crime-matching funnel,
  • an interactive OpenStreetMap (pan / zoom / layer toggles), and
  • an exportable standalone Leaflet map (base-layer switching, layer
    controls, legend).

The Persistent-Homology panels of the reference dashboard (Betti curve,
persistence-gap spectrum, eps2 / threshold derivation, H1 loop overlays,
crime-concentration ratio R, permutation / null-model distributions, and
the sensitivity Tables II–VI) are intentionally omitted.
"""

import sys
from pathlib import Path

# Add project root to Python path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import importlib
import json
import re
import socket
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from pipeline import run_store
from pipeline import config as cfg


st.set_page_config(page_title="Crime Pattern Dashboard", layout="wide")


_MAP_SERVER_LOCK = threading.Lock()
_MAP_SERVER = {
    "httpd": None,
    "thread": None,
    "port": None,
    "directory": None,
}


def _is_port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _ensure_map_http_server(directory: Path, preferred_port: int = 8010) -> int:
    with _MAP_SERVER_LOCK:
        running = _MAP_SERVER.get("httpd") is not None and _MAP_SERVER.get("thread") is not None
        same_dir = _MAP_SERVER.get("directory") == str(directory.resolve())
        if running and same_dir:
            return int(_MAP_SERVER["port"])

        if running and _MAP_SERVER.get("httpd") is not None:
            try:
                _MAP_SERVER["httpd"].shutdown()
                _MAP_SERVER["httpd"].server_close()
            except Exception:
                pass

        port = int(preferred_port)
        while not _is_port_free(port):
            port += 1

        handler = partial(SimpleHTTPRequestHandler, directory=str(directory.resolve()))
        httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        _MAP_SERVER["httpd"] = httpd
        _MAP_SERVER["thread"] = thread
        _MAP_SERVER["port"] = port
        _MAP_SERVER["directory"] = str(directory.resolve())

        return port


def get_external_map_http_url(map_path: Path) -> str:
    port = _ensure_map_http_server(map_path.parent)
    return f"http://127.0.0.1:{port}/{quote(map_path.name)}"


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(name)).strip("_")


def crime_tag(crime_type: str) -> str:
    return safe_name(crime_type)


def csv_download_button(path: Path, label: str, key: str):
    if path.exists():
        st.download_button(
            label=label,
            data=path.read_bytes(),
            file_name=path.name,
            mime="text/csv",
            key=key,
        )
    else:
        st.button(label, disabled=True, key=key)


def inline_data_table(path: Path, max_rows: int = 500):
    """Render a CSV inline as a scrollable table (no download needed)."""
    if not path.exists():
        st.info(f"{path.name} not available yet — run the pipeline.")
        return
    df = pd.read_csv(path)
    c1, c2 = st.columns([3, 1])
    c1.caption(f"**{path.name}** — {len(df):,} rows × {len(df.columns)} columns")
    c2.download_button(
        "Download CSV", data=path.read_bytes(), file_name=path.name,
        mime="text/csv", key=f"dl_{path.stem}", use_container_width=True,
    )
    st.dataframe(
        df.head(max_rows), use_container_width=True, hide_index=True, height=420,
    )
    if len(df) > max_rows:
        st.caption(f"Showing the first {max_rows:,} of {len(df):,} rows (download for the full table).")


def get_all_runs() -> list[dict]:
    try:
        return run_store.load_all_runs()
    except Exception:
        return []


def module_exists(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False


def import_stage(module_name: str):
    return importlib.import_module(module_name)


def preflight_required_stages() -> list[str]:
    required = [
        "pipeline.stage0_data_prep",
        "pipeline.stage1_attributes",
        "pipeline.stage2_sharpness",
        "pipeline.stage3_graph",
        "pipeline.stage4_crime_mapping",
        "pipeline.stage5_boundary_network",
        "pipeline.stage6_persistence",
    ]
    missing = [m for m in required if not module_exists(m)]
    return missing


def load_json(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def get_info_texts() -> dict[str, str]:
    return {
        "weights": (
            "alpha = property value weight, beta = building age weight, gamma = zoning composition weight. "
            "Weights must sum to 1."
        ),
        "outlier_sd_trim": (
            "Removes within-block parcels more than this many standard deviations from the "
            "block mean before computing value/age attributes. 3.0 effectively disables trimming."
        ),
    }


def get_crime_types() -> list[str]:
    path = cfg.DERIVED_DIR / "vpd_crime.csv"
    if not path.exists():
        return [cfg.CRIME_TYPE_DEFAULT]
    try:
        df = pd.read_csv(path, usecols=["type"])
        vals = sorted(x for x in df["type"].dropna().astype(str).unique().tolist() if x)
        if not vals:
            return [cfg.CRIME_TYPE_DEFAULT]

        break_mask = ["break and enter" in v.lower() for v in vals]
        has_break = any(break_mask)
        filtered = [v for v, is_break in zip(vals, break_mask) if not is_break]
        if has_break:
            filtered.append("Break and Enter")

        deduped_sorted = sorted(dict.fromkeys(filtered))
        return deduped_sorted if deduped_sorted else [cfg.CRIME_TYPE_DEFAULT]
    except Exception:
        return [cfg.CRIME_TYPE_DEFAULT]


def map_crime_filter_query(selected_crime_type: str) -> str:
    if str(selected_crime_type).strip().lower() == "break and enter":
        return "Break and Enter"
    return str(selected_crime_type)


def stage0_already_done() -> bool:
    return (cfg.DERIVED_DIR / "stage0_stats.json").exists()


def run_pipeline(params: dict) -> tuple[str, dict]:
    missing = preflight_required_stages()
    if missing:
        raise RuntimeError(
            "RUN FULL PIPELINE hard-failed because required stage modules are missing:\n"
            + "\n".join(f"- {m}" for m in missing)
        )

    progress = st.progress(0)
    status = st.empty()

    results = {}

    stages = [
        ("Stage 0: Data preparation", "pipeline.stage0_data_prep", lambda mod: mod.run(), "stage0"),
        ("Stage 1: Block attributes", "pipeline.stage1_attributes", lambda mod: mod.run(params["outlier_sd_trim"]), "stage1"),
        (
            "Stage 2: Sharpness weights",
            "pipeline.stage2_sharpness",
            lambda mod: mod.run(
                weight_config_name=params["weight_config_name"],
                alpha=params.get("alpha"),
                beta=params.get("beta"),
                gamma=params.get("gamma"),
            ),
            "stage2",
        ),
        (
            "Stage 3: Spatial graph",
            "pipeline.stage3_graph",
            lambda mod: mod.run(weight_config_name=params["weight_config_name"]),
            "stage3",
        ),
        (
            "Stage 4: Crime mapping",
            "pipeline.stage4_crime_mapping",
            lambda mod: mod.run(
                weight_config_name=params["weight_config_name"],
                crime_type=params["crime_type"],
                use_fallback_matches=params["use_fallback_matches"],
            ),
            "stage4",
        ),
        (
            "Stage 5: Boundary network",
            "pipeline.stage5_boundary_network",
            lambda mod: mod.run(
                attribute=params.get("boundary_attribute", "all"),
                value_transform=params.get("value_transform", cfg.VALUE_TRANSFORM_DEFAULT),
            ),
            "stage5",
        ),
        (
            "Stage 6: Forest filtration + branches",
            "pipeline.stage6_persistence",
            lambda mod: mod.run(
                noise_floor_pct=params.get("noise_floor_pct", 10.0),
                break_dominance=params.get("break_dominance", 2.0),
                max_branches=params.get("max_branches", 6),
                threshold_mode=params.get("threshold_mode", cfg.THRESHOLD_MODE_DEFAULT),
                sharp_percentile=params.get("sharp_percentile", cfg.SHARP_PERCENTILE),
            ),
            "stage6",
        ),
        (
            "Stage 7: Regions + gradients",
            "pipeline.stage7_regions",
            lambda mod: mod.run(),
            "stage7",
        ),
    ]

    n = len(stages)
    for i, (title, mod_name, runner, key) in enumerate(stages, start=1):
        status.write(f"{title}...")
        if key == "stage0" and stage0_already_done():
            results[key] = {"skipped": True}
            status.write(f"{title}... ✓ (skipped)")
            progress.progress(i / n)
            continue
        mod = import_stage(mod_name)
        results[key] = runner(mod)
        status.write(f"{title}... ✓")
        progress.progress(i / n)

    # Persist one canonical run payload and force all display data to read only from it.
    run_id = run_store.save_run(params=params, results=results)
    return run_id, results


def build_output_paths(params: dict) -> dict:
    config = safe_name(params["weight_config_name"])
    ctag = crime_tag(params["crime_type"])
    return {
        "sharpness_stats": cfg.PROCESSED_DIR / f"stage2_stats_{config}.json",
        "sharpness_csv": cfg.PROCESSED_DIR / f"sharpness_{params['weight_config_name']}.csv",
        "graph_csv": cfg.PROCESSED_DIR / f"graph_{config}.csv",
        "graph_stats": cfg.PROCESSED_DIR / f"stage3_stats_{config}.json",
        "segment_counts": cfg.PROCESSED_DIR / f"segment_crime_counts_{config}_{ctag}.csv",
        "crime_mapped": cfg.PROCESSED_DIR / f"crimes_mapped_{config}_{ctag}.csv",
        "stage4_stats": cfg.PROCESSED_DIR / f"stage4_stats_{config}_{ctag}.json",
        "boundary_network": cfg.PROCESSED_DIR / "boundary_network.csv",
        "boundary_stats": cfg.PROCESSED_DIR / "stage5_stats.json",
        "persistence_h0": cfg.PROCESSED_DIR / "persistence_h0.csv",
        "persistence_forest": cfg.PROCESSED_DIR / "persistence_forest.csv",
        "boundary_classified": cfg.PROCESSED_DIR / "boundary_classified.csv",
        "persistence_stats": cfg.PROCESSED_DIR / "stage6_stats.json",
        "region_assignments": cfg.PROCESSED_DIR / "region_assignments.csv",
        "region_summary": cfg.PROCESSED_DIR / "region_summary.csv",
        "region_boundaries": cfg.PROCESSED_DIR / "region_boundaries.csv",
        "region_stats": cfg.PROCESSED_DIR / "stage7_stats.json",
    }


def init_state():
    st.session_state.setdefault("active_run_id", None)
    st.session_state.setdefault("active_run_record", None)
    st.session_state.setdefault("run_in_progress", False)


def load_active_run(run_id: str | None):
    if not run_id:
        return None
    try:
        return run_store.load_run(run_id)
    except Exception:
        return None


# ── Non-topology charts ────────────────────────────────────────────

def draw_sharpness_hist(paths: dict):
    st.subheader("Sharpness distribution")
    p = paths["sharpness_csv"]
    if not p.exists():
        st.info("Sharpness CSV not available for active run.")
        return
    df = pd.read_csv(p)
    if "sharpness_weight" not in df.columns:
        st.info("sharpness_weight column missing.")
        return
    fig = px.histogram(df, x="sharpness_weight", nbins=60)
    fig.update_xaxes(title_text="Sharpness weight w(A,B)")
    st.plotly_chart(fig, use_container_width=True)


def draw_crime_vs_sharpness(paths: dict, active_params: dict):
    st.subheader("Crime incidence vs. edge sharpness")
    seg_path = paths.get("segment_counts")
    crime_type = str(active_params.get("crime_type", "Unknown"))
    st.caption(f"Crime type: {crime_type}")

    if not seg_path or not seg_path.exists():
        st.info("Segment crime-count file not available for active run.")
        return

    df = pd.read_csv(seg_path)
    required = {"sharpness_weight", "crime_count"}
    if required - set(df.columns):
        st.info("Required columns missing: sharpness_weight and/or crime_count.")
        return

    plot_df = df[["sharpness_weight", "crime_count"]].copy()
    plot_df["sharpness_weight"] = pd.to_numeric(plot_df["sharpness_weight"], errors="coerce")
    plot_df["crime_count"] = pd.to_numeric(plot_df["crime_count"], errors="coerce")
    plot_df = plot_df.dropna(subset=["sharpness_weight", "crime_count"])
    plot_df = plot_df[plot_df["crime_count"] >= 0]
    plot_df = plot_df[plot_df["sharpness_weight"] >= 0]
    if plot_df.empty:
        st.info("No valid points available for crime vs sharpness chart.")
        return

    c1, c2, c3 = st.columns(3)
    with c1:
        show_linear = st.toggle("Show linear trend", value=True)
        show_binned = st.toggle("Show binned mean trend", value=True)
    with c2:
        show_ci = st.toggle("Show 95% CI band", value=True)
        use_log_y = st.toggle("Use log-like crime axis", value=False)
    with c3:
        n_bins = int(st.slider("Sharpness bins", min_value=8, max_value=40, value=20, step=1))

    x = plot_df["sharpness_weight"].to_numpy(dtype=float)
    y_raw = plot_df["crime_count"].to_numpy(dtype=float)
    y = np.log1p(y_raw) if use_log_y else y_raw
    y_label = "log1p(Crime Count)" if use_log_y else "Crime Count"

    rank_x = plot_df["sharpness_weight"].rank(method="average")
    rank_y = plot_df["crime_count"].rank(method="average")
    spearman = float(rank_x.corr(rank_y, method="pearson"))
    pearson = float(plot_df["sharpness_weight"].corr(plot_df["crime_count"], method="pearson"))
    spearman_display = 0.0 if pd.isna(spearman) else spearman
    pearson_display = 0.0 if pd.isna(pearson) else pearson
    st.caption(
        "Point color encodes sharpness (x), not crime count (y). "
        f"Spearman rho={spearman_display:.3f}, Pearson r={pearson_display:.3f}."
    )

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=x,
            y=y,
            mode="markers",
            name="Segments",
            marker={
                "size": 7,
                "opacity": 0.55,
                "color": x,
                "colorscale": "Viridis",
                "showscale": False,
                "line": {"width": 0.5, "color": "rgba(40,40,40,0.25)"},
            },
            hovertemplate="Sharpness: %{x:.3f}<br>Crime metric: %{y:.3f}<extra></extra>",
        )
    )

    if show_linear and len(plot_df) >= 2 and plot_df["sharpness_weight"].nunique() >= 2:
        m, b = np.polyfit(x, y, 1)
        x_line = np.linspace(float(x.min()), float(x.max()), 200)
        y_line = (m * x_line) + b
        y_hat = (m * x) + b
        ss_res = float(np.sum((y - y_hat) ** 2))
        ss_tot = float(np.sum((y - np.mean(y)) ** 2))
        r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 0 else 0.0
        fig.add_trace(
            go.Scatter(
                x=x_line,
                y=y_line,
                mode="lines",
                name="Overall trend",
                line={"color": "#F2B705", "width": 3, "dash": "dash"},
                hoverinfo="skip",
            )
        )
        fig.add_annotation(
            xref="paper",
            yref="paper",
            x=0.01,
            y=0.98,
            showarrow=False,
            align="left",
            text=f"Linear slope={m:.3f}<br>R²={r2:.3f}",
        )

    if show_binned and plot_df["sharpness_weight"].nunique() >= 2:
        x_min = float(np.min(x))
        x_max = float(np.max(x))
        if x_max > x_min:
            edges = np.linspace(x_min, x_max, n_bins + 1)
            binned_df = pd.DataFrame({"x": x, "y": y})
            binned_df["bin"] = pd.cut(binned_df["x"], bins=edges, include_lowest=True)
            grouped = binned_df.groupby("bin", observed=False)
            summary = grouped["y"].agg(["mean", "std", "count"]).reset_index()
            summary = summary[summary["count"] > 0].copy()

            if not summary.empty:
                summary["x_center"] = [float(iv.mid) for iv in summary["bin"]]
                summary = summary.sort_values("x_center")
                fig.add_trace(
                    go.Scatter(
                        x=summary["x_center"],
                        y=summary["mean"],
                        mode="lines+markers",
                        name="Average crime by sharpness bin",
                        line={"color": "#FFFFFF", "width": 2},
                        marker={"size": 6, "color": "#FFFFFF"},
                    )
                )

                if show_ci:
                    ci_df = summary[summary["count"] >= 2].copy()
                    if not ci_df.empty:
                        se = ci_df["std"] / np.sqrt(ci_df["count"])
                        ci_df["lower"] = ci_df["mean"] - (1.96 * se)
                        ci_df["upper"] = ci_df["mean"] + (1.96 * se)
                        fig.add_trace(
                            go.Scatter(
                                x=ci_df["x_center"],
                                y=ci_df["upper"],
                                mode="lines",
                                line={"width": 0},
                                hoverinfo="skip",
                                showlegend=False,
                            )
                        )
                        fig.add_trace(
                            go.Scatter(
                                x=ci_df["x_center"],
                                y=ci_df["lower"],
                                mode="lines",
                                line={"width": 0},
                                fill="tonexty",
                                fillcolor="rgba(255,255,255,0.16)",
                                name="95% CI (binned mean)",
                                hoverinfo="skip",
                            )
                        )

    fig.update_layout(
        title="Crime Incidence vs. Edge Sharpness",
        xaxis_title="Edge Sharpness w(A,B)",
        yaxis_title=y_label,
    )
    st.plotly_chart(fig, use_container_width=True)


def draw_match_funnel(paths: dict):
    st.subheader("Crime matching funnel")
    s = load_json(paths["stage4_stats"])
    if not s:
        st.info("Stage 4 stats unavailable.")
        return
    total = int(s.get("total_input_crimes", 0))
    direct = int(s.get("direct_matches", 0))
    tie = int(s.get("proximity_tiebreak", 0))
    fallback = int(s.get("fallback_spatial", 0))
    unmatched = int(s.get("unmatched", 0))

    df = pd.DataFrame({
        "stage": ["Total", "Direct", "Tie", "Fallback", "Unmatched"],
        "count": [total, direct, tie, fallback, unmatched],
    })
    fig = px.bar(df, y="stage", x="count", orientation="h")
    st.plotly_chart(fig, use_container_width=True)


# ── Map building ───────────────────────────────────────────────────

def _make_line_trace(
    df: pd.DataFrame,
    coords: dict,
    color: str,
    width: float,
    name: str,
    showlegend: bool,
):
    lats = []
    lons = []
    for row in df.itertuples(index=False):
        a = str(row.block_a)
        b = str(row.block_b)
        if a not in coords or b not in coords:
            continue
        lat_a, lon_a = coords[a]
        lat_b, lon_b = coords[b]
        lats.extend([lat_a, lat_b, None])
        lons.extend([lon_a, lon_b, None])

    return go.Scattermapbox(
        lat=lats,
        lon=lons,
        mode="lines",
        line={"width": width, "color": color},
        name=name,
        hoverinfo="skip",
        showlegend=showlegend,
    )


def _line_rows_from_df(df: pd.DataFrame, coords: dict[str, tuple[float, float]]) -> list[list[float]]:
    rows = []
    for row in df.itertuples(index=False):
        a = str(row.block_a)
        b = str(row.block_b)
        if a not in coords or b not in coords:
            continue
        lat_a, lon_a = coords[a]
        lat_b, lon_b = coords[b]
        rows.append([float(lat_a), float(lon_a), float(lat_b), float(lon_b)])
    return rows


def generate_external_osm_map(
    paths: dict,
    active_params: dict,
    run_id: str | None,
) -> Path | None:
    seg_path = paths["segment_counts"]
    centroids_path = cfg.DERIVED_DIR / "block_centroids.csv"

    streets = _load_street_network()
    if streets is None or not centroids_path.exists():
        return None

    cent = pd.read_csv(centroids_path)
    if streets.empty or cent.empty:
        return None

    # Join crime counts (per block-pair) onto every street segment.
    crime_by_pair: dict = {}
    if seg_path.exists():
        counts = pd.read_csv(seg_path)
        if {"block_a", "block_b", "crime_count"}.issubset(counts.columns):
            for r in counts.itertuples(index=False):
                crime_by_pair[_pair_key(r.block_a, r.block_b)] = int(r.crime_count)
    streets = streets.copy()
    streets["crime_count"] = [
        crime_by_pair.get(_pair_key(a, b), 0)
        for a, b in zip(streets["block_a"], streets["block_b"])
    ]

    def _geom_rows(df: pd.DataFrame) -> list[list[float]]:
        return [
            [float(r.lat1), float(r.lon1), float(r.lat2), float(r.lon2)]
            for r in df.itertuples(index=False)
        ]

    bins = [
        (1, 1, "#4ADE80", 2.0, "1 crime"),
        (2, 3, "#FACC15", 3.0, "2-3 crimes"),
        (4, 6, "#FB923C", 3.8, "4-6 crimes"),
        (7, 10_000_000, "#F43F5E", 4.8, "7+ crimes"),
    ]
    crime_layers = []
    for lo, hi, color, width, label in bins:
        part = streets[(streets["crime_count"] >= lo) & (streets["crime_count"] <= hi)]
        rows = _geom_rows(part)
        if rows:
            crime_layers.append(
                {"label": label, "color": color, "width": width, "segments": rows}
            )

    # Full street network — every segment, even with 0 crimes.
    all_street_rows = _geom_rows(streets)

    # Block nodes coloured by average (trimmed-mean) property value.
    value_nodes = []
    attrs_path = cfg.PROCESSED_DIR / "block_attributes.csv"
    if attrs_path.exists():
        attrs = pd.read_csv(attrs_path)
        keep = [c for c in ("block_id", "v_raw", "v_hat") if c in attrs.columns]
        nodes = cent.merge(attrs[keep], on="block_id", how="inner").dropna(subset=["lat", "lon"])
        if not nodes.empty and "v_hat" in nodes.columns:
            for r in nodes.itertuples(index=False):
                vh = float(r.v_hat) if pd.notna(r.v_hat) else 0.0
                vr = float(getattr(r, "v_raw", float("nan")))
                value_nodes.append([float(r.lat), float(r.lon), vh, vr])

    center_lat = float(cent["lat"].mean())
    center_lon = float(cent["lon"].mean())

    map_payload = {
        "center": [center_lat, center_lon],
        "streets": all_street_rows,
        "crime_layers": crime_layers,
        "value_nodes": value_nodes,
    }

    payload_json = json.dumps(map_payload, separators=(",", ":"))

    html = f"""<!doctype html>
<html>
<head>
    <meta charset=\"utf-8\" />
    <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />
    <title>External OSM Map - {run_id or 'latest'}</title>
    <link rel=\"stylesheet\" href=\"https://unpkg.com/leaflet@1.9.4/dist/leaflet.css\" crossorigin=\"\"/>
    <script src=\"https://unpkg.com/leaflet@1.9.4/dist/leaflet.js\" crossorigin=\"\"></script>
    <style>
        html, body, #map {{ height: 100%; margin: 0; }}
        .leaflet-container {{ background: #0a0f1a; }}
        #legend {{
            background: white;
            padding: 12px 15px;
            border-radius: 5px;
            box-shadow: 0 0 15px rgba(0,0,0,0.2);
            font-family: Arial, sans-serif;
            font-size: 13px;
            line-height: 1.8;
        }}
        .legend-item {{
            display: flex;
            align-items: center;
            margin: 4px 0;
        }}
        .legend-color {{
            width: 18px;
            height: 18px;
            margin-right: 8px;
            border-radius: 2px;
            border: 1px solid #333;
        }}
        .legend-title {{
            font-weight: bold;
            margin-bottom: 8px;
            border-bottom: 1px solid #ccc;
            padding-bottom: 4px;
        }}
    </style>
</head>
<body>
    <div id=\"map\"></div>
    <script>
        const data = {payload_json};
        const map = L.map('map', {{ preferCanvas: true }}).setView(data.center, 12);
        const standard = L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
            maxZoom: 20,
            attribution: '&copy; OpenStreetMap contributors'
        }});

        const dark = L.tileLayer('https://{{s}}.basemaps.cartocdn.com/dark_all/{{z}}/{{x}}/{{y}}{{r}}.png', {{
            maxZoom: 20,
            attribution: '&copy; OpenStreetMap contributors &copy; CARTO'
        }});

        const light = L.tileLayer('https://{{s}}.basemaps.cartocdn.com/light_all/{{z}}/{{x}}/{{y}}{{r}}.png', {{
            maxZoom: 20,
            attribution: '&copy; OpenStreetMap contributors &copy; CARTO'
        }});

        standard.addTo(map);

        const baseLayers = {{
            'Standard (OSM)': standard,
            'Dark Mode': dark,
            'Light Mode': light,
        }};

        function drawLines(rows, style) {{
            const group = L.layerGroup();
            for (const r of rows) {{
                L.polyline([[r[0], r[1]], [r[2], r[3]]], style).addTo(group);
            }}
            return group;
        }}

        const overlays = {{}};

        // Full street network — every segment, even with 0 crimes.
        if (data.streets.length) {{
            overlays['All streets (0 crimes)'] = drawLines(data.streets, {{ color: '#7C8291', weight: 1, opacity: 0.45 }});
            overlays['All streets (0 crimes)'].addTo(map);
        }}

        for (const layer of data.crime_layers) {{
            const g = drawLines(layer.segments, {{ color: layer.color, weight: layer.width, opacity: 0.90 }});
            overlays[layer.label] = g;
            g.addTo(map);
        }}

        // Block value nodes coloured by normalised average property value.
        function valueColor(t) {{
            // simple blue→yellow→red ramp
            t = Math.max(0, Math.min(1, t));
            const r = Math.round(255 * Math.min(1, t * 2));
            const g = Math.round(255 * Math.min(1, 2 - t * 2));
            const b = Math.round(80 * (1 - t));
            return 'rgb(' + r + ',' + g + ',' + b + ')';
        }}
        if (data.value_nodes.length) {{
            const vg = L.layerGroup();
            for (const p of data.value_nodes) {{
                const popup = 'Avg value (norm): ' + p[2].toFixed(3) +
                    (isFinite(p[3]) ? '<br>Avg value: $' + Math.round(p[3]).toLocaleString() : '');
                L.circleMarker([p[0], p[1]], {{
                    radius: 4, color: '#222', weight: 0.5,
                    fillColor: valueColor(p[2]), fillOpacity: 0.85
                }}).bindPopup(popup).addTo(vg);
            }}
            overlays['Block value nodes'] = vg;
            vg.addTo(map);
        }}

        L.control.layers(baseLayers, overlays, {{ collapsed: false }}).addTo(map);

        // Custom colored legend
        const legend = L.control({{ position: 'topright' }});
        legend.onAdd = function(map) {{
            const div = L.DomUtil.create('div', 'legend');
            div.id = 'legend';
            let html = '<div class="legend-title">Crime Count by Segment</div>';

            const crimeColors = [
                {{ color: '#7C8291', label: '0 crimes' }},
                {{ color: '#4ADE80', label: '1 crime' }},
                {{ color: '#FACC15', label: '2-3 crimes' }},
                {{ color: '#FB923C', label: '4-6 crimes' }},
                {{ color: '#F43F5E', label: '7+ crimes' }}
            ];

            crimeColors.forEach(item => {{
                html += '<div class="legend-item">' +
                    '<div class="legend-color" style="background-color: ' + item.color + ';"></div>' +
                    '<span>' + item.label + '</span>' +
                    '</div>';
            }});
            html += '<div class="legend-title" style="margin-top:8px;">Block value node</div>' +
                '<div class="legend-item"><span>low</span>' +
                '<div style="flex:1;height:12px;margin:0 6px;background:linear-gradient(to right, rgb(0,255,80), rgb(255,255,0), rgb(255,0,0));"></div>' +
                '<span>high</span></div>';

            div.innerHTML = html;
            return div;
        }};
        legend.addTo(map);
    </script>
</body>
</html>
"""

    out_dir = cfg.PROCESSED_DIR / "external_maps"
    out_dir.mkdir(parents=True, exist_ok=True)
    file_stem = f"osm_map_{safe_name(run_id) if run_id else 'latest'}"
    out_path = out_dir / f"{file_stem}.html"
    out_path.write_text(html, encoding="utf-8")
    return out_path


# Token-free base-map styles selectable in the dashboard.
MAP_STYLES = {
    "OpenStreetMap": "open-street-map",
    "Light": "carto-positron",
    "Dark": "carto-darkmatter",
}


def _seg_geom_trace(df: pd.DataFrame, color: str, width: float, name: str, showlegend: bool):
    """Build one polyline trace from segment endpoint geometry (lat1/lon1→lat2/lon2)."""
    lats: list = []
    lons: list = []
    for r in df.itertuples(index=False):
        lats.extend([float(r.lat1), float(r.lat2), None])
        lons.extend([float(r.lon1), float(r.lon2), None])
    return go.Scattermapbox(
        lat=lats,
        lon=lons,
        mode="lines",
        line={"width": width, "color": color},
        name=name,
        hoverinfo="skip",
        showlegend=showlegend,
    )


def _pair_key(a, b):
    a, b = str(a), str(b)
    return (a, b) if a <= b else (b, a)


def _load_street_network() -> pd.DataFrame | None:
    """Full street network with real geometry (all segments, all blocks)."""
    p = cfg.DERIVED_DIR / "street_segments_mapped.csv"
    if not p.exists():
        return None
    df = pd.read_csv(p)
    needed = {"block_a", "block_b", "lat1", "lon1", "lat2", "lon2"}
    if needed - set(df.columns):
        return None
    for c in ("lat1", "lon1", "lat2", "lon2"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=["lat1", "lon1", "lat2", "lon2"]).copy()


def draw_map(
    paths: dict,
    active_params: dict,
    show_crime_hotspots: bool,
    show_value_nodes: bool,
    show_street_network: bool,
    map_style: str = "open-street-map",
):
    centroids_path = cfg.DERIVED_DIR / "block_centroids.csv"
    streets = _load_street_network()
    if streets is None or not centroids_path.exists():
        st.info("No mapped data yet — set parameters in the sidebar and press RUN PIPELINE.")
        return

    cent = pd.read_csv(centroids_path)
    cent_req = {"block_id", "lat", "lon"}
    if cent_req - set(cent.columns):
        st.info("block_centroids.csv is missing required columns.")
        return

    # Join crime counts (per block-pair) onto every street segment.
    crime_by_pair: dict = {}
    seg_path = paths["segment_counts"]
    if seg_path.exists():
        counts = pd.read_csv(seg_path)
        if {"block_a", "block_b", "crime_count"}.issubset(counts.columns):
            for r in counts.itertuples(index=False):
                crime_by_pair[_pair_key(r.block_a, r.block_b)] = int(r.crime_count)
    streets["crime_count"] = [
        crime_by_pair.get(_pair_key(a, b), 0)
        for a, b in zip(streets["block_a"], streets["block_b"])
    ]

    fig = go.Figure()

    # 1) FULL street network — every segment, even with 0 crimes.
    if show_street_network:
        fig.add_trace(
            _seg_geom_trace(
                streets,
                color="rgba(120, 130, 145, 0.45)",
                width=1.0,
                name="All streets (0 crimes)",
                showlegend=True,
            )
        )

    # 2) Crime-intensity street highlighting on top of the full network.
    bins = [
        (1, 1, "#4ADE80", 2.0, "1 crime"),
        (2, 3, "#FACC15", 3.0, "2-3 crimes"),
        (4, 6, "#FB923C", 3.8, "4-6 crimes"),
        (7, 10_000_000, "#F43F5E", 4.8, "7+ crimes"),
    ]
    for lo, hi, color, width, label in bins:
        part = streets[(streets["crime_count"] >= lo) & (streets["crime_count"] <= hi)]
        if part.empty:
            continue
        fig.add_trace(_seg_geom_trace(part, color=color, width=width, name=label, showlegend=True))

    # 3) Crime hotspot markers at segment midpoints.
    if show_crime_hotspots and {"midpoint_lat", "midpoint_lon"}.issubset(streets.columns):
        hot = streets[streets["crime_count"] > 0].copy()
        if not hot.empty:
            hot["hover"] = (
                "Crimes: " + hot["crime_count"].astype(str)
                + "<br>Street: " + hot.get("street_name", pd.Series([""] * len(hot))).astype(str)
            )
            fig.add_trace(
                go.Scattermapbox(
                    lat=hot["midpoint_lat"],
                    lon=hot["midpoint_lon"],
                    mode="markers",
                    marker={
                        "size": (4 + hot["crime_count"].clip(upper=12)).astype(float),
                        "color": "rgba(255, 90, 95, 0.45)",
                    },
                    text=hot["hover"],
                    hovertemplate="%{text}<extra></extra>",
                    name="Crime hotspots",
                    showlegend=False,
                )
            )

    # 4) Block nodes coloured by the SELECTED attribute (value / age / zoning),
    #    not always value — so the colour matches what's chosen in the sidebar.
    if show_value_nodes:
        blocks = _load_block_overlay()
        if blocks is not None and not blocks.empty:
            attr_code = active_params.get("boundary_attribute", "all")
            for t in _attribute_nodes_traces(blocks, attr_code):
                fig.add_trace(t)
        else:
            st.caption("Block attribute nodes need block_attributes.csv — run the pipeline first.")

    center_lat = float(cent["lat"].mean())
    center_lon = float(cent["lon"].mean())

    fig.update_layout(
        mapbox={
            "style": map_style,
            "zoom": 11.4,
            "center": {"lat": center_lat, "lon": center_lon},
        },
        margin={"l": 0, "r": 0, "t": 0, "b": 0},
        height=840,
        legend={
            "orientation": "h",
            "y": 0.99,
            "x": 0.01,
            "bgcolor": "rgba(255,255,255,0.75)",
            "bordercolor": "rgba(0,0,0,0.2)",
            "borderwidth": 1,
        },
    )

    st.plotly_chart(
        fig,
        use_container_width=True,
        config={"scrollZoom": True, "displayModeBar": True, "displaylogo": False},
    )


# ── Boundary-difference map ─────────────────────────────────────────────
#
# A separate view from the crime map: each shared block boundary (street
# segment) is coloured by how different its two flanking blocks are, for a
# chosen metric:
#   • Value ($)        — raw |v_raw(A) − v_raw(B)|, dollars
#   • Age (yr)         — raw |a_raw(A) − a_raw(B)|, years
#   • Zoning (L2)      — Euclidean distance between the two zoning vectors
#   • Sharpness        — the normalised TOPO measure
#                        sqrt(α·Δv_hat² + β·Δa_hat² + γ·‖Δz‖²)
# The first three are RAW differences; only the last is normalised.

# Shared cool→warm ramp (blue = small difference, red = large) + line
# widths, applied to whatever per-metric thresholds are passed in.
_DIFF_RAMP = ["#2c7bb6", "#5aa7d8", "#66c2a5", "#a6d96a", "#fdd34c", "#fb9a29", "#f1622e", "#a50f15"]
_DIFF_WIDTHS = [1.4, 1.7, 2.0, 2.3, 2.6, 3.0, 3.4, 3.8]


def _fmt_dec(x: float) -> str:
    return f"{x:.2f}" if pd.notna(x) else "n/a"


def _diff_bins(edges: list[float], fmt) -> list[tuple]:
    """Turn 9 threshold edges into 8 (lo, hi, color, width, label) classes."""
    bins = []
    for i in range(len(edges) - 1):
        lo, hi = edges[i], edges[i + 1]
        if i == 0:
            label = f"< {fmt(hi)}"
        elif hi == float("inf"):
            label = f"≥ {fmt(lo)}"
        else:
            label = f"{fmt(lo)} – {fmt(hi)}"
        bins.append((lo, hi, _DIFF_RAMP[i], _DIFF_WIDTHS[i], label))
    return bins


# Normalized boundary dissimilarity is in [0, 1]; fixed classes on that scale.
_BND_EDGES = [0, 0.05, 0.1, 0.2, 0.35, 0.5, 0.65, 0.8, float("inf")]

# Friendly attribute label → column in boundary_network.csv (map view).
BND_ATTRIBUTES = {
    "Property value": "d_value",
    "Building age": "d_age",
    "Zoning": "d_zoning",
    "All": "d_all",
}

# Sidebar label → Stage-5 attribute key (pipeline control).
_BOUNDARY_ATTR_OPTIONS = {
    "Property value": "value",
    "Building age": "age",
    "Zoning": "zoning",
    "All attributes": "all",
}

# A single attribute choice drives BOTH the Stage-2 sharpness weight and the
# Stage-5 boundary dissimilarity — they operate on the same block attributes,
# so keeping them in lockstep avoids an inconsistent pipeline.
_ATTR_TO_WEIGHT_CONFIG = {
    "value": "Value Only",
    "age": "Age Only",
    "zoning": "Zone Only",
    "all": "Equal",
}


def _load_boundary_network() -> pd.DataFrame | None:
    """The persisted normalized boundary-dissimilarity network (Stage 5)."""
    p = cfg.PROCESSED_DIR / "boundary_network.csv"
    if not p.exists():
        return None
    df = pd.read_csv(p)
    if {"block_a", "block_b", "d_value", "d_age", "d_zoning", "d_all"} - set(df.columns):
        return None
    return df


def _join_boundary_to_streets(streets: pd.DataFrame, bnet: pd.DataFrame) -> pd.DataFrame:
    """Attach each boundary edge's dissimilarities to its street segment(s).

    Joins by the unordered block pair, so a segment inherits the strength
    of the boundary it sits on. Park / parcel-less edges (absent from the
    network) drop out via the inner-style dropna.
    """
    d_cols = ["d_value", "d_age", "d_zoning", "d_all"]
    bmap = bnet.copy()
    bmap["_key"] = [_pair_key(a, b) for a, b in zip(bmap["block_a"], bmap["block_b"])]
    bmap = bmap.set_index("_key")[d_cols]

    s = streets.copy()
    s["_key"] = [_pair_key(a, b) for a, b in zip(s["block_a"].astype(str), s["block_b"].astype(str))]
    s = s[s["block_a"].astype(str) != s["block_b"].astype(str)]
    return s.join(bmap, on="_key").dropna(subset=d_cols)


def _load_crime_points(crime_type: str) -> pd.DataFrame:
    """Geocoded crime points of the selected type (lat/lon), for a heatmap."""
    p = cfg.DERIVED_DIR / "vpd_crime.csv"
    if not p.exists():
        return pd.DataFrame(columns=["lat", "lon"])
    df = pd.read_csv(p, usecols=["type", "lat", "lon"])
    mask = df["type"].astype(str).str.contains(str(crime_type), case=False, regex=False)
    return df.loc[mask, ["lat", "lon"]].dropna()


# Cool→hot density ramp that is FULLY TRANSPARENT at low density, so empty
# areas show nothing and only genuine hotspots get colour (no city-wide wash).
_CRIME_DENSITY_COLORSCALE = [
    [0.00, "rgba(0,0,255,0.00)"],
    [0.12, "rgba(0,80,255,0.25)"],
    [0.30, "rgba(0,200,255,0.50)"],
    [0.50, "rgba(40,230,40,0.65)"],
    [0.70, "rgba(255,230,0,0.85)"],
    [1.00, "rgba(220,0,0,0.95)"],
]


def _crime_density_trace(crimes: pd.DataFrame, radius: int = 8):
    """Sharp, transparent-at-low-density crime heatmap layer."""
    return go.Densitymapbox(
        lat=crimes["lat"],
        lon=crimes["lon"],
        radius=radius,
        colorscale=_CRIME_DENSITY_COLORSCALE,
        opacity=0.9,
        showscale=True,
        colorbar={"title": "Crime<br>density", "x": 0.99, "len": 0.4, "y": 0.22},
        hoverinfo="skip",
        name="Crime density",
    )


def _load_block_overlay() -> pd.DataFrame | None:
    """Every block's centroid + actual attribute values + parcel count.

    Blocks absent from block_attributes (no parcels — parks/parcel-less)
    are kept with n_parcels = 0, so the 'Properties' overlay can flag them.
    """
    cpath = cfg.DERIVED_DIR / "block_centroids.csv"
    apath = cfg.PROCESSED_DIR / "block_attributes.csv"
    if not cpath.exists():
        return None
    cent = pd.read_csv(cpath)
    cent["block_id"] = cent["block_id"].astype(str)
    if apath.exists():
        attrs = pd.read_csv(apath)
        attrs["block_id"] = attrs["block_id"].astype(str)
        keep = [c for c in ["block_id", "v_raw", "a_raw", "z_vec", "zoning_categories", "n_parcels_raw"]
                if c in attrs.columns]
        cent = cent.merge(attrs[keep], on="block_id", how="left")
    cent["n_parcels"] = (cent["n_parcels_raw"].fillna(0).astype(int)
                         if "n_parcels_raw" in cent.columns else 0)
    return cent.dropna(subset=["lat", "lon"])


def _dominant_zoning(z_vec, cats) -> str:
    try:
        z = json.loads(z_vec); c = json.loads(cats)
        return str(c[int(np.argmax(z))])
    except Exception:
        return "—"


# Fixed colours for the dominant-zoning node overlay (matches config categories).
_ZONING_COLORS = {
    "residential":   "#4C78A8",
    "commercial":    "#E45756",
    "industrial":    "#54A24B",
    "mixed":         "#F58518",
    "institutional": "#B279A2",
    "other":         "#9aa4b2",
}


def _attribute_nodes_traces(df: pd.DataFrame, attr_code: str) -> list:
    """Block-centroid markers coloured by the SELECTED attribute.

    value / all → colour by property value (Viridis); age → by building age;
    zoning → one trace per dominant land-use category, so the colour key is the
    zoning legend rather than a meaningless "Avg value" ramp. The hover always
    carries value, age, dominant zoning and parcel count.
    """
    d = df[df["v_raw"].notna()].copy() if "v_raw" in df.columns else df.copy()
    if d.empty:
        return []
    d["zoning_dom"] = [
        _dominant_zoning(zv, cats)
        for zv, cats in zip(d.get("z_vec", ""), d.get("zoning_categories", ""))
    ]
    ht = ("Property value: $%{customdata[0]:,.0f}<br>"
          "Avg building age: %{customdata[1]:.0f} yrs<br>"
          "Dominant zoning: %{customdata[2]}<br>"
          "Properties: %{customdata[3]}<extra></extra>")

    def _custom(x):
        return np.stack([x["v_raw"].to_numpy(), x["a_raw"].to_numpy(),
                         x["zoning_dom"].to_numpy(), x["n_parcels"].to_numpy()], axis=-1)

    # Zoning is categorical → split by dominant category so each gets a legend swatch.
    if attr_code == "zoning":
        traces = []
        for cat, color in _ZONING_COLORS.items():
            sub = d[d["zoning_dom"] == cat]
            if sub.empty:
                continue
            traces.append(go.Scattermapbox(
                lat=sub["lat"], lon=sub["lon"], mode="markers",
                marker={"size": 8, "color": color, "opacity": 0.85},
                customdata=_custom(sub), hovertemplate=ht, name=f"Zoning: {cat}",
            ))
        return traces

    # value / age / all → scalar colour ramp.
    if attr_code == "age":
        color, cbar = d["a_raw"], "age (yrs)"
    else:
        color, cbar = d["v_raw"], "value $"
    return [go.Scattermapbox(
        lat=d["lat"], lon=d["lon"], mode="markers",
        marker={"size": 8, "color": color, "colorscale": "Viridis", "opacity": 0.85,
                "showscale": True, "colorbar": {"title": cbar, "x": 0.99, "len": 0.4, "y": 0.78}},
        customdata=_custom(d), hovertemplate=ht, name="Block attribute value",
    )]


def _property_nodes_traces(df: pd.DataFrame) -> list:
    """Two layers: blocks WITH properties (sized/coloured by count) and the
    zero-property blocks (red) so the user can see which blocks are empty."""
    traces = []
    nz = df[df["n_parcels"] > 0]
    zero = df[df["n_parcels"] == 0]
    if not nz.empty:
        sizes = 6 + 14 * (nz["n_parcels"] / max(int(nz["n_parcels"].max()), 1))
        traces.append(go.Scattermapbox(
            lat=nz["lat"], lon=nz["lon"], mode="markers",
            marker={"size": sizes, "color": nz["n_parcels"], "colorscale": "Plasma",
                    "opacity": 0.85, "showscale": True,
                    "colorbar": {"title": "properties", "x": 0.99, "len": 0.4, "y": 0.30}},
            customdata=nz["n_parcels"].to_numpy(),
            hovertemplate="Properties: %{customdata}<extra></extra>",
            name="Properties per block",
        ))
    if not zero.empty:
        traces.append(go.Scattermapbox(
            lat=zero["lat"], lon=zero["lon"], mode="markers",
            marker={"size": 9, "color": "#d62728", "opacity": 0.9},
            hovertemplate="0 properties (park / parcel-less block)<extra></extra>",
            name=f"Zero-property blocks ({len(zero)})",
        ))
    return traces


def draw_boundary_diff_map(
    active_params: dict,
    attribute_label: str,
    map_style: str = "open-street-map",
    show_crime_gradient: bool = False,
    crime_radius: int = 8,
    show_boundary_hover: bool = True,
    show_value_nodes: bool = False,
    show_property_nodes: bool = False,
):
    streets = _load_street_network()
    bnet = _load_boundary_network()
    centroids_path = cfg.DERIVED_DIR / "block_centroids.csv"

    if streets is None or bnet is None or not centroids_path.exists():
        st.info("No boundary network yet — press RUN PIPELINE (it builds the boundary network).")
        return

    segs = _join_boundary_to_streets(streets, bnet)
    if segs.empty:
        st.info("No boundary segments could be matched to the network.")
        return

    col = BND_ATTRIBUTES[attribute_label]
    cent = pd.read_csv(centroids_path)
    center_lat, center_lon = float(cent["lat"].mean()), float(cent["lon"].mean())

    # One colored line layer per class (low → high, so warm/red draws on top).
    fig = go.Figure()
    for lo, hi, color, width, label in _diff_bins(_BND_EDGES, _fmt_dec):
        part = segs[(segs[col] >= lo) & (segs[col] < hi)]
        if part.empty:
            continue
        fig.add_trace(_seg_geom_trace(part, color, width, label, True))

    # Optional crime-density gradient on top of the boundaries.
    if show_crime_gradient:
        crimes = _load_crime_points(active_params.get("crime_type", cfg.CRIME_TYPE_DEFAULT))
        if not crimes.empty:
            fig.add_trace(_crime_density_trace(crimes, crime_radius))

    # Overlay: invisible midpoint markers carrying the per-boundary hover.
    if show_boundary_hover and {"midpoint_lat", "midpoint_lon"}.issubset(segs.columns):
        custom = np.stack([segs["d_value"], segs["d_age"], segs["d_zoning"], segs["d_all"]], axis=-1)
        fig.add_trace(
            go.Scattermapbox(
                lat=segs["midpoint_lat"],
                lon=segs["midpoint_lon"],
                mode="markers",
                marker={"size": 8, "color": "rgba(0,0,0,0)"},
                customdata=custom,
                hovertemplate=(
                    "<b>Boundary dissimilarity</b><br>"
                    "Value: %{customdata[0]:.2f}<br>"
                    "Age: %{customdata[1]:.2f}<br>"
                    "Zoning: %{customdata[2]:.2f}<br>"
                    "All: %{customdata[3]:.2f}<extra></extra>"
                ),
                name="boundary detail",
                showlegend=False,
            )
        )

    # Overlay: block-centroid markers with the actual attribute value on hover.
    if show_value_nodes:
        blocks = _load_block_overlay()
        if blocks is not None:
            for t in _attribute_nodes_traces(blocks, BND_ATTRIBUTES[attribute_label].replace("d_", "")):
                fig.add_trace(t)

    # Overlay: properties-per-block (count + zero-property blocks flagged).
    if show_property_nodes:
        blocks = _load_block_overlay()
        if blocks is not None:
            for t in _property_nodes_traces(blocks):
                fig.add_trace(t)

    fig.update_layout(
        mapbox={"style": map_style, "zoom": 11.4, "center": {"lat": center_lat, "lon": center_lon}},
        margin={"l": 0, "r": 0, "t": 0, "b": 0},
        height=840,
        legend={
            "orientation": "h", "y": 0.99, "x": 0.01,
            "title": {"text": f"Normalized boundary dissimilarity — {attribute_label}"},
            "bgcolor": "rgba(255,255,255,0.8)", "bordercolor": "rgba(0,0,0,0.2)", "borderwidth": 1,
        },
    )
    st.plotly_chart(
        fig,
        use_container_width=True,
        config={"scrollZoom": True, "displayModeBar": True, "displaylogo": False},
    )

    s = segs[col]
    st.caption(
        f"{len(segs):,} boundary segments · attribute: **{attribute_label}** · "
        f"d ∈ [0, 1] · median {s.median():.3f} · max {s.max():.3f} · "
        "blue = similar neighbours, red = sharp boundary. Hover for all four metrics. "
        "Tip: the **Light** base map gives the clearest view."
    )
    st.download_button(
        "Download boundary network (CSV)",
        data=bnet.to_csv(index=False).encode(),
        file_name="boundary_network.csv",
        mime="text/csv",
    )


# ── H0 persistence visualization + sharp-boundary classification ────────

def _load_boundary_classified() -> pd.DataFrame | None:
    """Boundary edges labelled sharp/gradual by the Stage-6 threshold."""
    p = cfg.PROCESSED_DIR / "boundary_classified.csv"
    if not p.exists():
        return None
    df = pd.read_csv(p)
    if {"block_a", "block_b", "boundary_strength", "is_sharp"} - set(df.columns):
        return None
    return df


def _persist_metrics_row(stats: dict):
    thr = stats.get("sharp_threshold")
    thr_txt = f"{float(thr):.3f}" if thr not in (None, "None") else "none"
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Branches (k)", stats.get("n_branches", "—"))
    c2.metric("Sharp threshold", thr_txt)
    c3.metric("Sharp boundaries", f"{stats.get('n_sharp', 0):,}", f"{stats.get('pct_sharp', 0)}%")
    c4.metric("MST merges", f"{stats.get('n_merges', 0):,}")


def _persist_forest_fig(forest: pd.DataFrame) -> go.Figure:
    """Forest diagram: one (birth, death) point per branch (the branch-terminal
    persistence), sized by how many merges the branch absorbed."""
    f = forest[forest["n_merges"] > 0].copy()
    fig = go.Figure()
    hi = float(forest["death"].max()) if len(forest) else 1.0
    fig.add_trace(go.Scatter(x=[0, hi], y=[0, hi], mode="lines",
                             line={"color": "grey", "dash": "dot"}, name="y = x", hoverinfo="skip"))
    if not f.empty:
        sizes = 8 + 22 * (f["n_merges"] / f["n_merges"].max())
        fig.add_trace(go.Scatter(
            x=f["birth"], y=f["death"], mode="markers+text",
            text=[f"B{int(b)}" for b in f["branch"]], textposition="top center",
            marker={"size": sizes, "color": f["persistence"], "colorscale": "YlOrRd",
                    "showscale": True, "colorbar": {"title": "persistence"}, "line": {"width": 1, "color": "#333"}},
            customdata=f[["branch", "persistence", "n_merges"]].to_numpy(),
            hovertemplate=("Branch %{customdata[0]}<br>birth %{x:.3f} → death %{y:.3f}"
                           "<br>persistence %{customdata[1]:.3f}<br>%{customdata[2]} merges<extra></extra>"),
            name="branch terminal",
        ))
    fig.update_layout(
        title="Forest diagram — one death per branch (branch-terminal persistence)",
        xaxis_title="birth (branch opening dissimilarity)", yaxis_title="death (terminal dissimilarity)",
        height=560, margin={"t": 50, "b": 0},
    )
    return fig


def _branch_barcode_fig(forest: pd.DataFrame, stats: dict) -> go.Figure:
    """Branch-level persistence barcode: one horizontal bar per branch, drawn
    from birth → death (bar length = persistence). The clean, few-bar analogue
    of the standard H0 barcode — read each branch's birth and death straight off
    the x-axis instead of opening a table."""
    f = forest[forest["n_merges"] > 0].copy()
    if f.empty:
        f = forest.copy()
    f = f.sort_values("branch").reset_index(drop=True)
    labels = [f"B{int(b)}" for b in f["branch"]]

    fig = go.Figure()
    fig.add_trace(go.Bar(
        y=labels, x=(f["death"] - f["birth"]), base=f["birth"], orientation="h",
        marker={"color": f["persistence"], "colorscale": "YlOrRd",
                "showscale": True, "colorbar": {"title": "persistence"},
                "line": {"width": 1, "color": "#333"}},
        customdata=f[["branch", "birth", "death", "persistence", "n_merges"]].to_numpy(),
        text=[f"death {d:.3f}" for d in f["death"]], textposition="outside",
        hovertemplate=("Branch %{customdata[0]}<br>birth %{customdata[1]:.3f} → "
                       "death %{customdata[2]:.3f}<br>persistence %{customdata[3]:.3f}"
                       "<br>%{customdata[4]} merges<extra></extra>"),
        name="branch",
    ))
    # Birth ticks (left end of each bar) so birth is readable even at d≈0.
    fig.add_trace(go.Scatter(
        y=labels, x=f["birth"], mode="markers",
        marker={"symbol": "line-ns", "size": 16, "color": "#444", "line": {"width": 2}},
        hoverinfo="skip", showlegend=False,
    ))
    thr = stats.get("sharp_threshold")
    if thr:
        fig.add_vline(x=float(thr), line_dash="dash", line_color="#d62728",
                      annotation_text=f"sharp threshold d={float(thr):.3f}",
                      annotation_position="top")
    fig.update_layout(
        title="Branch barcode — birth → death per branch (bar length = persistence)",
        xaxis_title="boundary dissimilarity d  (bar spans birth → death)",
        yaxis_title="branch", height=max(280, 90 * len(f) + 120),
        margin={"t": 50, "b": 0}, showlegend=False, bargap=0.5,
    )
    return fig


def _persist_breaks_fig(diag: pd.DataFrame, stats: dict) -> go.Figure:
    """Sorted MST merge values with the natural break levels drawn in."""
    finite = diag[~diag["infinite"]].sort_values("death").reset_index(drop=True)
    fig = go.Figure()
    fig.add_trace(go.Scatter(y=finite["death"], x=list(range(1, len(finite) + 1)),
                             mode="lines", line={"color": "#4C78A8"}, name="merge dissimilarity"))
    for b in stats.get("breaks", []):
        fig.add_hline(y=float(b), line_dash="dash", line_color="#d62728")
    if stats.get("noise_floor") is not None:
        fig.add_hline(y=float(stats["noise_floor"]), line_dash="dot", line_color="grey",
                      annotation_text="noise floor")
    fig.update_layout(
        title="MST merge values, sorted — red lines = natural breaks (branch boundaries)",
        xaxis_title="merge rank", yaxis_title="dissimilarity at merge",
        height=560, margin={"t": 50, "b": 0},
    )
    return fig


def _gap_bar_fig(values, stats: dict, top_n: int = 20):
    """Bar chart of the gap sizes between consecutive sorted boundary values.

    Each bar is one consecutive jump Δd; bars are sorted largest-first so the
    biggest jumps are obvious. The orange dotted line is the height the #1 bar
    must clear to be a *dominant* break (= break_dominance × the #2 bar) — so
    you can see the heuristic's decision directly. Returns (fig, candidates_df).
    """
    s = np.sort(np.asarray(values, dtype=float))
    floor = float(stats.get("noise_floor") or 0.0)
    gaps = np.diff(s)
    elig = np.where(s[:-1] >= floor)[0]
    if elig.size == 0:
        elig = np.arange(len(gaps))
    order = elig[np.argsort(gaps[elig])[::-1]][:top_n]      # largest gaps first
    g = gaps[order]
    cand_thr = (s[order] + s[order + 1]) / 2.0
    bd = float((stats.get("params") or {}).get("break_dominance", 2.0))

    cand = pd.DataFrame({
        "gap_rank": np.arange(1, len(g) + 1),
        "below": s[order], "above": s[order + 1],
        "gap": g, "candidate_threshold": cand_thr,
    })

    colors = ["#d62728"] + ["#4C78A8"] * (len(g) - 1)      # biggest in red
    fig = go.Figure(go.Bar(
        x=list(range(1, len(g) + 1)), y=g, marker_color=colors,
        text=[f"{c:.3f}" for c in cand_thr], textposition="outside",
        customdata=np.stack([cand_thr, s[order], s[order + 1]], axis=-1),
        hovertemplate=("gap #%{x}: Δd = %{y:.4f}<br>between %{customdata[1]:.3f} and "
                       "%{customdata[2]:.3f}<br>→ candidate threshold %{customdata[0]:.3f}<extra></extra>"),
        name="gap size",
    ))
    # Dominance bar: #1 must exceed break_dominance × #2 to count as a real break.
    if len(g) > 1 and g[1] > 0:
        fig.add_hline(
            y=bd * g[1], line_dash="dot", line_color="orange", line_width=2,
            annotation_text=f"dominance line = {bd:g} × 2nd gap "
                            f"({'cleared → break' if g[0] >= bd * g[1] else 'not cleared → gradual'})",
            annotation_position="top right",
        )
    ratio = (g[0] / g[1]) if len(g) > 1 and g[1] > 0 else float("inf")
    fig.update_layout(
        title=f"Gap sizes between consecutive sorted values (largest first) — "
              f"biggest is {ratio:.2f}× the next",
        xaxis_title="gap rank (1 = biggest) · label = candidate threshold d",
        yaxis_title="gap size  Δd", height=560, margin={"t": 50, "b": 0},
        showlegend=False,
    )
    return fig, cand


def _persist_branch_hist_fig(bc: pd.DataFrame) -> go.Figure:
    """Histogram of boundary strengths coloured by the branch each edge lands in."""
    df = bc.copy()
    df["branch"] = df["branch"].astype(str)
    fig = px.histogram(df, x="boundary_strength", color="branch", nbins=60)
    fig.update_layout(
        title="Boundary strengths coloured by branch",
        xaxis_title="boundary_strength d", yaxis_title="count",
        height=560, margin={"t": 50, "b": 0}, legend_title_text="branch",
    )
    return fig


def _persist_barcode_fig(diag: pd.DataFrame, n: int | None = None) -> go.Figure:
    """Standard H0 barcode (one bar per merge) — kept to show the contrast:
    the boundary signal is buried under thousands of interior merges."""
    finite = diag[~diag["infinite"]].sort_values("death", ascending=False).reset_index(drop=True)
    total = len(finite)
    if n is not None:
        finite = finite.head(n).reset_index(drop=True)
    width = 2.0 if len(finite) <= 200 else (1.0 if len(finite) <= 1500 else 0.5)
    xs, ys = [], []
    for i, row in finite.iterrows():
        xs.extend([float(row["birth"]), float(row["death"]), None])
        ys.extend([i, i, None])
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line={"color": "#9aa4b2", "width": width}, name="H0 bar"))
    shown = "all" if (n is None or n >= total) else f"top {len(finite)} of"
    fig.update_layout(
        title=f"Standard H0 barcode for contrast ({shown} {total} merges — signal buried)",
        xaxis_title="filtration (boundary dissimilarity)", yaxis_title="component (sorted by lifespan)",
        height=560, margin={"t": 50, "b": 0},
    )
    return fig


def _merge_tree_linkage(edges: pd.DataFrame):
    """Build a SciPy single-linkage matrix from the Kruskal merge tree of the
    largest connected component — the actual filtration the forest is built on.

    Single-linkage == the MST, so the Kruskal merge order *is* the dendrogram:
    each merge joins the two current clusters at height d. We restrict to the
    largest component so the result is one genuine tree (no artificial joins).

    Returns (Z, n_leaves) or (None, 0) if too small.
    """
    from pipeline.stage6_persistence import kruskal_merges

    # Largest connected component via union-find over all edges.
    nodes = pd.unique(pd.concat([edges["block_a"], edges["block_b"]], ignore_index=True))
    parent = {str(x): str(x) for x in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in zip(edges["block_a"].astype(str), edges["block_b"].astype(str)):
        parent[find(a)] = find(b)
    from collections import Counter
    comp = Counter(find(str(x)) for x in nodes)
    big_root = comp.most_common(1)[0][0]
    in_big = {str(x) for x in nodes if find(str(x)) == big_root}

    merges = [m for m in kruskal_merges(edges) if str(m[1]) in in_big]
    blocks = sorted(in_big)
    m = len(blocks)
    if m < 3 or len(merges) != m - 1:
        return None, 0

    idx = {b: i for i, b in enumerate(blocks)}
    p2 = {b: b for b in blocks}

    def find2(x):
        while p2[x] != x:
            p2[x] = p2[p2[x]]
            x = p2[x]
        return x

    cid = {b: idx[b] for b in blocks}   # scipy cluster id whose root is b
    size = {b: 1 for b in blocks}
    Z, nid = [], m
    for d, a, b in merges:
        a, b = str(a), str(b)
        ra, rb = find2(a), find2(b)
        Z.append([cid[ra], cid[rb], float(d), size[ra] + size[rb]])
        p2[ra] = rb
        size[rb] = size[ra] + size[rb]
        cid[rb] = nid
        nid += 1
    return np.asarray(Z, dtype=float), m


def _merge_tree_fig(edges: pd.DataFrame, stats: dict, p_leaves: int = 30):
    """Truncated dendrogram of the merge tree, break level overlaid."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import scipy.cluster.hierarchy as sch

    Z, m = _merge_tree_linkage(edges)
    if Z is None:
        return None, 0

    thr = stats.get("sharp_threshold")
    fig, ax = plt.subplots(figsize=(11, 5.2))
    sch.dendrogram(
        Z, truncate_mode="lastp", p=p_leaves, ax=ax, no_labels=True,
        color_threshold=(float(thr) if thr else 0),
        above_threshold_color="#9aa4b2",
    )
    if thr:
        ax.axhline(float(thr), color="#d62728", ls="--", lw=1.4,
                   label=f"sharp threshold d={float(thr):.3f}")
        ax.legend(loc="upper right", fontsize=9)
    for b in stats.get("breaks", []):
        ax.axhline(float(b), color="#d62728", ls=":", lw=0.8)
    ax.set_ylabel("dissimilarity at merge (d)")
    ax.set_xlabel(f"clusters (largest component, {m:,} blocks — top {p_leaves} groups shown)")
    ax.set_title("Merge tree — how components join as d increases (single-linkage / MST)")
    fig.tight_layout()
    return fig, m


def draw_persistence_view(paths: dict):
    """Forest-filtration view: metrics + branch diagram / breaks / histogram / contrast barcode."""
    diag = pd.read_csv(paths["persistence_h0"]) if paths["persistence_h0"].exists() else None
    stats = load_json(paths["persistence_stats"])
    forest = pd.read_csv(paths["persistence_forest"]) if paths["persistence_forest"].exists() else None
    if diag is None or stats is None or forest is None:
        st.info("No persistence results yet — set the boundary attribute in the sidebar and press **RUN PIPELINE**.")
        return

    _persist_metrics_row(stats)
    if stats.get("n_branches", 1) <= 1:
        st.caption(
            "⚠️ No **dominant** gap in the merge sequence → a single branch, no sharp-boundary scale. "
            "For this attribute the transitions are gradual (the dominance test found no genuine break). "
            "Lower *break dominance* in the sidebar to be less strict, or try a different attribute."
        )
    else:
        st.caption(
            f"Forest filtration found **{stats['n_branches']-1} natural break(s)** → "
            f"{stats['n_branches']} branches. Branch k holds the sharpest boundaries "
            f"(d ≥ {stats['sharp_threshold']}). Dominant gaps: {stats.get('dominant_gaps')}."
        )

    # Parameter-sensitivity readout — makes the effect of break_dominance legible.
    ratio = stats.get("gap_dominance_ratio")
    used_bd = (stats.get("params") or {}).get("break_dominance")
    if ratio is not None and used_bd is not None:
        if ratio >= used_bd:
            st.caption(
                f"🔎 **Why the knobs may look 'stuck':** the largest merge gap is **{ratio}× "
                f"the next-largest**, and your `break_dominance = {used_bd}`. Since "
                f"{ratio} ≥ {used_bd}, the top break is accepted — and it stays accepted for "
                f"**every** `break_dominance ≤ {ratio}`, so the result won't change until you push "
                f"`break_dominance` **above {ratio}** (then re-run). This attribute simply has one "
                f"very dominant gap."
            )
        else:
            st.caption(
                f"🔎 The largest merge gap is **{ratio}×** the next-largest, below your "
                f"`break_dominance = {used_bd}`, so the top break was **rejected**. Lower "
                f"`break_dominance` below {ratio} (and re-run) to accept it."
            )

    plot = st.radio("Plot", ["Forest diagram", "Branch barcode", "Gap sizes (bar)", "Merge tree",
                             "Merge curve + breaks", "Branch histogram",
                             "Standard barcode (contrast)"], horizontal=True)
    if plot == "Forest diagram":
        st.plotly_chart(_persist_forest_fig(forest), use_container_width=True)
        st.dataframe(forest, use_container_width=True, hide_index=True)
    elif plot == "Branch barcode":
        st.plotly_chart(_branch_barcode_fig(forest, stats), use_container_width=True)
        st.caption(
            "Each horizontal bar is **one branch**: it starts at its **birth** (the dissimilarity "
            "where the branch opens) and ends at its **death** (its sharpest / terminal merge). Bar "
            "length = **persistence** (death − birth); colour encodes the same. The **red dashed line** "
            "is the sharp threshold — the top branch (Bk) is the one whose bar reaches past it. This is "
            "the few-bar, branch-level version of the standard H0 barcode: read birth and death straight "
            "off the x-axis."
        )
        _cols = [c for c in ["branch", "birth", "death", "persistence", "n_merges",
                             "terminal_block_a", "terminal_block_b"] if c in forest.columns]
        st.dataframe(forest[_cols].round(4), use_container_width=True, hide_index=True)
    elif plot == "Gap sizes (bar)":
        src = st.radio("Values to plot", ["MST merges (what the heuristic uses)", "All boundary edges"],
                       horizontal=True)
        ng = st.slider("Number of largest gaps to show", 5, 50, 20, 5)
        if src.startswith("MST"):
            vals = diag.loc[~diag["infinite"], "death"].to_numpy()
        else:
            bnet = paths["boundary_network"]
            vals = pd.read_csv(bnet)["boundary_strength"].to_numpy() if bnet.exists() else diag.loc[~diag["infinite"], "death"].to_numpy()
        fig, cand = _gap_bar_fig(vals, stats, top_n=ng)
        st.plotly_chart(fig, use_container_width=True, config={"displaylogo": False})
        st.caption(
            "Each bar is one jump Δd between consecutive sorted values, **largest first** — so big "
            "jumps are easy to compare even though they're invisible on the steep sorted curve. The "
            "**red** bar is the biggest gap (the candidate threshold on its label). The **orange dotted "
            "line** is what that bar must clear to be a *dominant* break (`break_dominance` × the 2nd "
            "bar): if the red bar tops it, there's a real boundary scale; if not, the transitions are "
            "gradual. Gaps are measured above the noise floor."
        )
        st.markdown("**Candidate thresholds from the largest gaps:**")
        st.dataframe(cand.round(4), use_container_width=True, hide_index=True)
    elif plot == "Merge tree":
        bnet = paths["boundary_network"]
        if not bnet.exists():
            st.info("Boundary network not available.")
        else:
            p_leaves = st.slider("Groups to show (tree width)", 10, 60, 30, 5,
                                 help="Top N clusters of the merge tree; interior merges are collapsed.")
            edges = pd.read_csv(bnet)
            fig, m = _merge_tree_fig(edges, stats, p_leaves=p_leaves)
            if fig is None:
                st.info("Component too small to draw a merge tree.")
            else:
                st.pyplot(fig, use_container_width=True)
                st.caption(
                    "Single-linkage dendrogram of the **largest connected component**. Leaves at the "
                    "bottom are blocks/clusters; each join happens at the dissimilarity *d* where those "
                    "components first merge in the Kruskal sweep. The red dashed line is the sharp "
                    "threshold — links **above** it (grey) are the sharp branch; everything below (the "
                    "interior merges) is silent in the forest filtration."
                )
    elif plot == "Merge curve + breaks":
        st.plotly_chart(_persist_breaks_fig(diag, stats), use_container_width=True)
    elif plot == "Branch histogram":
        bc = _load_boundary_classified()
        if bc is None or "branch" not in bc.columns:
            st.info("Classified boundaries not available.")
        else:
            st.plotly_chart(_persist_branch_hist_fig(bc), use_container_width=True)
    else:
        n_finite = int((~diag["infinite"]).sum())
        show_all = st.toggle("Show all bars", value=True,
                             help=f"All {n_finite:,} merges, or the longest-lived N.")
        n = None if show_all else st.slider("Bars to show", 10, n_finite, min(60, n_finite), 10)
        st.plotly_chart(_persist_barcode_fig(diag, n), use_container_width=True)


def _join_classified_to_streets(streets: pd.DataFrame, bc: pd.DataFrame) -> pd.DataFrame:
    """Attach is_sharp / boundary_strength to street segments by block pair."""
    bmap = bc.copy()
    bmap["_key"] = [_pair_key(a, b) for a, b in zip(bmap["block_a"], bmap["block_b"])]
    bmap = bmap.set_index("_key")[["boundary_strength", "is_sharp"]]
    s = streets.copy()
    s["_key"] = [_pair_key(a, b) for a, b in zip(s["block_a"].astype(str), s["block_b"].astype(str))]
    s = s[s["block_a"].astype(str) != s["block_b"].astype(str)]
    return s.join(bmap, on="_key").dropna(subset=["is_sharp"])


def draw_sharp_boundary_map(
    active_params: dict,
    map_style: str = "open-street-map",
    show_crime_gradient: bool = False,
    crime_radius: int = 8,
):
    streets = _load_street_network()
    bc = _load_boundary_classified()
    centroids_path = cfg.DERIVED_DIR / "block_centroids.csv"
    if streets is None or bc is None or not centroids_path.exists():
        st.info("No classified boundaries yet — press RUN PIPELINE.")
        return

    segs = _join_classified_to_streets(streets, bc)
    if segs.empty:
        st.info("No boundary segments could be matched.")
        return

    cent = pd.read_csv(centroids_path)
    center_lat, center_lon = float(cent["lat"].mean()), float(cent["lon"].mean())

    gradual = segs[~segs["is_sharp"].astype(bool)]
    sharp = segs[segs["is_sharp"].astype(bool)]

    fig = go.Figure()
    if not gradual.empty:
        fig.add_trace(_seg_geom_trace(gradual, "rgba(120,130,145,0.45)", 1.0, "Gradual transition", True))
    if not sharp.empty:
        fig.add_trace(_seg_geom_trace(sharp, "#d62728", 3.0, "Sharp boundary", True))

    if show_crime_gradient:
        crimes = _load_crime_points(active_params.get("crime_type", cfg.CRIME_TYPE_DEFAULT))
        if not crimes.empty:
            fig.add_trace(_crime_density_trace(crimes, crime_radius))

    fig.update_layout(
        mapbox={"style": map_style, "zoom": 11.4, "center": {"lat": center_lat, "lon": center_lon}},
        margin={"l": 0, "r": 0, "t": 0, "b": 0},
        height=840,
        legend={"orientation": "h", "y": 0.99, "x": 0.01,
                "title": {"text": "H0-classified boundaries"},
                "bgcolor": "rgba(255,255,255,0.8)", "bordercolor": "rgba(0,0,0,0.2)", "borderwidth": 1},
    )
    st.plotly_chart(fig, use_container_width=True,
                    config={"scrollZoom": True, "displayModeBar": True, "displaylogo": False})

    st.download_button(
        "Download classified boundaries (CSV)",
        data=bc.to_csv(index=False).encode(),
        file_name="boundary_classified.csv",
        mime="text/csv",
    )


@st.cache_data(show_spinner=False)
def _blocks_geojson(path_str: str, mtime: float):
    """Block polygons as a GeoJSON dict (cached; keyed on file mtime)."""
    return json.loads(Path(path_str).read_text())


@st.cache_data(show_spinner=False)
def _filtration_merge_levels(path_str: str, mtime: float):
    """Sorted MST merge levels — n_components(τ) = n_blocks − searchsorted(τ)."""
    from pipeline.stage6_persistence import kruskal_merges
    e = pd.read_csv(path_str)
    return np.sort(np.array([m[0] for m in kruskal_merges(e)], dtype=float))


def _filtration_components(edges: pd.DataFrame, all_blocks: list, tau: float) -> dict:
    """Union-find over edges with d ≤ τ → {block_id: component-root}."""
    parent = {b: b for b in all_blocks}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    sub = edges[edges["boundary_strength"] <= tau]
    for a, b in zip(sub["block_a"].astype(str), sub["block_b"].astype(str)):
        if a in parent and b in parent:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb
    return {b: find(b) for b in all_blocks}


def draw_filtration_view(paths: dict, map_style: str = "open-street-map"):
    """Interactive H0 filtration: slide the difference level τ and watch blocks
    merge into coloured patches (connected components of edges with d ≤ τ)."""
    from collections import Counter

    bnet = paths["boundary_network"]
    geo_path = cfg.DERIVED_DIR / "blocks.geojson"
    cent_path = cfg.DERIVED_DIR / "block_centroids.csv"
    if not (bnet.exists() and geo_path.exists() and cent_path.exists()):
        st.info("No boundary network / block polygons yet — press **RUN PIPELINE**.")
        return

    edges = pd.read_csv(bnet)
    geo = _blocks_geojson(str(geo_path), geo_path.stat().st_mtime)
    all_blocks = [f["properties"]["block_id"] for f in geo["features"]]
    n_blocks = len(all_blocks)
    merges_d = _filtration_merge_levels(str(bnet), bnet.stat().st_mtime)
    dmax = float(edges["boundary_strength"].max())

    st.markdown("**Raise the difference level τ and watch blocks merge into patches — this *is* the H0 filtration.**")
    c1, c2 = st.columns([3, 1])
    with c1:
        tau = st.slider("Difference level  τ  (glue blocks whose boundary d ≤ τ)",
                        0.0, round(dmax, 2), round(float(np.median(merges_d)), 2), 0.01, key="filt_tau")
    with c2:
        topn = st.slider("Patches to colour", 5, 30, 12, 1, key="filt_topn")

    roots = _filtration_components(edges, all_blocks, tau)
    size = Counter(roots.values())
    n_comp = n_blocks - int(np.searchsorted(merges_d, tau, side="right"))
    big = [r for r, _ in size.most_common() if size[r] > 1][:topn]
    rank = {r: i + 1 for i, r in enumerate(big)}

    def lab(b):
        r = roots[b]
        if size[r] == 1:
            return "single block"
        return f"Patch {rank[r]}" if r in rank else "smaller patch"

    dfp = pd.DataFrame({"block_id": all_blocks, "patch": [lab(b) for b in all_blocks]})

    m = st.columns(4)
    m[0].metric("Threshold τ", f"{tau:.2f}")
    m[1].metric("Patches (components)", f"{n_comp:,}")
    m[2].metric("Largest patch", f"{max(size.values()):,} blocks")
    m[3].metric("Merges so far", f"{int(np.searchsorted(merges_d, tau)):,} / {len(merges_d):,}")

    cats = [f"Patch {i}" for i in range(1, len(big) + 1)] + ["smaller patch", "single block"]
    palette = (px.colors.qualitative.Light24 + px.colors.qualitative.Set3)[:len(big)]
    cmap = dict(zip(cats, list(palette) + ["#9aa4b2", "#edf0f3"]))
    cent = pd.read_csv(cent_path)
    fig = px.choropleth_mapbox(
        dfp, geojson=geo, locations="block_id", featureidkey="properties.block_id",
        color="patch", category_orders={"patch": cats}, color_discrete_map=cmap,
        mapbox_style=map_style, zoom=11.2, opacity=0.78,
        center={"lat": float(cent["lat"].mean()), "lon": float(cent["lon"].mean())},
    )
    fig.update_layout(height=720, margin={"l": 0, "r": 0, "t": 0, "b": 0}, showlegend=False)
    st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": True, "displaylogo": False})
    st.caption(
        "Each colour is one connected **patch** of blocks joined by boundaries with d ≤ τ. "
        "Light grey = blocks not yet merged with anyone. Slide τ up: similar (low-d) neighbours fuse "
        "first, patches grow and merge, until the whole city is one patch at τ = max. The links that "
        "hold out longest are the **sharp boundaries**."
    )

    taus = np.linspace(0, dmax, 80)
    ncurve = [n_blocks - int(np.searchsorted(merges_d, t, side="right")) for t in taus]
    curve = go.Figure()
    curve.add_trace(go.Scatter(x=taus, y=ncurve, mode="lines", line={"color": "#4C78A8"},
                               name="patches"))
    curve.add_vline(x=tau, line_dash="dash", line_color="#d62728",
                    annotation_text=f"τ = {tau:.2f}")
    curve.update_layout(
        title="Patches remaining as τ rises — the H0 filtration curve (every drop = one merge)",
        xaxis_title="difference level τ", yaxis_title="patches (components)",
        height=300, margin={"t": 40, "b": 0},
    )
    st.plotly_chart(curve, use_container_width=True)


def draw_regions_view(paths: dict, map_style: str = "open-street-map"):
    """Step 6 — regions derived from the forest filtration, their boundaries
    (the spatially-located sharp terminal 1-cells), and per-region gradient."""
    ra_p, sum_p = paths["region_assignments"], paths["region_summary"]
    bnd_p, st_p = paths["region_boundaries"], paths["region_stats"]
    if not (ra_p.exists() and sum_p.exists() and st_p.exists()):
        st.info("No regions yet — press **RUN PIPELINE** (regions derive from Stage 6).")
        return

    ra = pd.read_csv(ra_p)
    summary = pd.read_csv(sum_p)
    stats = load_json(st_p) or {}
    bnd = pd.read_csv(bnd_p) if bnd_p.exists() else pd.DataFrame()
    ra = ra.dropna(subset=["lat", "lon"])
    if ra.empty:
        st.info("No block centroids available for the region map.")
        return

    # ── headline metrics ──
    c = st.columns(4)
    c[0].metric("Regions", stats.get("n_regions", 0))
    c[1].metric("Multi-block", stats.get("n_regions_multi_block", 0))
    c[2].metric("Largest region (blocks)", stats.get("largest_region_blocks", 0))
    c[3].metric("Inter-region boundaries", stats.get("n_inter_region_boundaries", 0))

    if stats.get("sharp_threshold") is None:
        st.caption(
            "⚠️ This attribute has **no sharp break**, so the whole network is a single region — "
            "no partition is derived. Switch the boundary attribute (e.g. *Property value*) to get regions."
        )
    else:
        st.caption(
            f"Regions = connected components after cutting the **sharp** 1-cells "
            f"(d ≥ {stats['sharp_threshold']}). The largest region dominates because most "
            f"sharp edges are linear/dangling rather than enclosing — a real property of the data, "
            f"not an imposed grid. Coloured blocks are carved-out enclaves; red lines are the "
            f"boundary certificates (sharp terminal 1-cells)."
        )

    center_lat, center_lon = float(ra["lat"].mean()), float(ra["lon"].mean())
    coords = {str(r.block_id): (r.lat, r.lon) for r in ra.itertuples(index=False)}

    big_id = int(summary.sort_values("n_blocks", ascending=False)["region_id"].iloc[0])
    big = ra[ra["region_id"] == big_id]
    small = ra[ra["region_id"] != big_id]

    fig = go.Figure()
    # The dominant region (context) in muted grey.
    fig.add_trace(go.Scattermapbox(
        lat=big["lat"], lon=big["lon"], mode="markers",
        marker={"size": 5, "color": "rgba(150,160,175,0.55)"},
        name=f"Region {big_id} (largest, {len(big)} blocks)", hoverinfo="skip",
    ))
    # Carved-out enclaves coloured categorically.
    if not small.empty:
        fig.add_trace(go.Scattermapbox(
            lat=small["lat"], lon=small["lon"], mode="markers",
            marker={"size": 9, "color": small["region_id"], "colorscale": "Turbo",
                    "showscale": False},
            text=[f"region {r}" for r in small["region_id"]],
            hoverinfo="text", name="Carved-out regions",
        ))
    # Inter-region boundaries: lines between the two terminal-edge block centroids.
    if not bnd.empty:
        inter = bnd[bnd["inter_region"].astype(bool)] if "inter_region" in bnd.columns else bnd
        bx, by = [], []
        for r in inter.itertuples(index=False):
            ca, cb = coords.get(str(r.block_a)), coords.get(str(r.block_b))
            if ca and cb:
                by.extend([ca[0], cb[0], None]); bx.extend([ca[1], cb[1], None])
        if bx:
            fig.add_trace(go.Scattermapbox(
                lat=by, lon=bx, mode="lines",
                line={"color": "#d62728", "width": 2.5},
                name="Region boundary (certificate)", hoverinfo="skip",
            ))

    fig.update_layout(
        mapbox={"style": map_style, "zoom": 11.4, "center": {"lat": center_lat, "lon": center_lon}},
        margin={"l": 0, "r": 0, "t": 0, "b": 0}, height=760,
        legend={"orientation": "h", "y": 0.99, "x": 0.01,
                "bgcolor": "rgba(255,255,255,0.8)", "bordercolor": "rgba(0,0,0,0.2)", "borderwidth": 1},
    )
    st.plotly_chart(fig, use_container_width=True,
                    config={"scrollZoom": True, "displayModeBar": True, "displaylogo": False})

    st.markdown("**Region gradient profile** — internal dissimilarity per region "
                "(homogeneous = weak interior; graded/heterogeneous = stronger inner gradients).")
    st.dataframe(
        summary.sort_values("n_blocks", ascending=False),
        use_container_width=True, hide_index=True, height=320,
    )
    if stats.get("gradient_breakdown"):
        st.caption(f"Gradient breakdown: {stats['gradient_breakdown']}")


def draw_unified_map_view(paths: dict, active_params: dict, map_style: str = "open-street-map"):
    """One map, every layer as a toggle, with all controls in a LEFT side panel
    so the map stays in view without scrolling. Layers compose on the SAME figure:
    filtration patches, streets, boundary strength, sharp boundaries, regions,
    crime density, attribute nodes, property nodes."""
    from collections import Counter

    # Shared data up front (the τ slider range needs the merge levels too).
    streets = _load_street_network()
    bnet = _load_boundary_network()
    cent_path = cfg.DERIVED_DIR / "block_centroids.csv"
    if not cent_path.exists():
        st.info("No mapped data yet — press **RUN PIPELINE**.")
        return
    cent = pd.read_csv(cent_path)
    cent["block_id"] = cent["block_id"].astype(str)
    center_lat, center_lon = float(cent["lat"].mean()), float(cent["lon"].mean())
    coords = {str(r.block_id): (r.lat, r.lon) for r in cent.itertuples(index=False)}

    ctrl, mapc = st.columns([1, 3.2], gap="medium")

    # ── Left side panel: attribute + layer toggles + (conditional) τ slider ──
    with ctrl:
        attr_labels = list(BND_ATTRIBUTES.keys())
        active_attr = active_params.get("boundary_attribute", "all")
        default_label = next((lab for lab, c in BND_ATTRIBUTES.items() if c == f"d_{active_attr}"), "All")
        attribute_label = st.radio("Attribute", attr_labels,
                                   index=attr_labels.index(default_label), key="uni_attr",
                                   help="Drives boundary-strength colouring and node colour.")
        st.markdown("**Layers**")
        show_streets  = st.checkbox("Streets", value=True, key="uni_streets")
        show_strength = st.checkbox("Boundary strength", value=False, key="uni_strength")
        show_sharp    = st.checkbox("Sharp boundaries", value=True, key="uni_sharp")
        show_filt     = st.checkbox("Filtration patches", value=False, key="uni_filt")
        show_regions  = st.checkbox("Regions", value=False, key="uni_regions")
        show_crime    = st.checkbox("Crime density", value=False, key="uni_crime")
        show_nodes    = st.checkbox("Attribute nodes", value=False, key="uni_nodes")
        show_props    = st.checkbox("Properties / empty", value=False, key="uni_props")
        show_hover    = st.checkbox("Boundary hover", value=False, key="uni_hover")

        # Filtration prerequisites + τ slider live in the panel (only when ticked).
        filt_ready = False
        tau = topn = geo = all_blocks = merges_d = edges = None
        n_blocks = 0
        if show_filt:
            geo_path = cfg.DERIVED_DIR / "blocks.geojson"
            bn_path = paths["boundary_network"]
            if bnet is not None and geo_path.exists() and bn_path.exists():
                geo = _blocks_geojson(str(geo_path), geo_path.stat().st_mtime)
                all_blocks = [f["properties"]["block_id"] for f in geo["features"]]
                n_blocks = len(all_blocks)
                merges_d = _filtration_merge_levels(str(bn_path), bn_path.stat().st_mtime)
                edges = bnet.copy()
                if "boundary_strength" not in edges.columns:
                    edges["boundary_strength"] = edges["d_all"]
                dmax = float(edges["boundary_strength"].max())
                st.markdown("*filtration*")
                tau = st.slider("τ  (glue blocks with d ≤ τ)", 0.0, round(dmax, 2),
                                round(float(np.median(merges_d)), 2), 0.01, key="uni_tau")
                topn = st.slider("Patches to colour", 5, 30, 12, 1, key="uni_topn")
                filt_ready = True
            else:
                st.caption("Filtration needs the boundary network + blocks.geojson.")

    attr_code = BND_ATTRIBUTES[attribute_label].replace("d_", "")
    fig = go.Figure()
    notes = []

    # ── 1) Filtration patches (bottom-most fill) ──
    if filt_ready:
        roots = _filtration_components(edges, all_blocks, tau)
        size = Counter(roots.values())
        big = [r for r, _ in size.most_common() if size[r] > 1][:topn]
        rank = {r: i + 1 for i, r in enumerate(big)}

        def _lab(b):
            r = roots[b]
            if size[r] == 1:
                return "single block"
            return f"Patch {rank[r]}" if r in rank else "smaller patch"

        dfp = pd.DataFrame({"block_id": all_blocks, "patch": [_lab(b) for b in all_blocks]})
        cats = [f"Patch {i}" for i in range(1, len(big) + 1)] + ["smaller patch", "single block"]
        palette = (px.colors.qualitative.Light24 + px.colors.qualitative.Set3)[:len(big)]
        cmap = dict(zip(cats, list(palette) + ["#9aa4b2", "#edf0f3"]))
        px_fig = px.choropleth_mapbox(
            dfp, geojson=geo, locations="block_id", featureidkey="properties.block_id",
            color="patch", category_orders={"patch": cats}, color_discrete_map=cmap, opacity=0.65)
        for tr in px_fig.data:
            tr.showlegend = False
            fig.add_trace(tr)
        n_comp = n_blocks - int(np.searchsorted(merges_d, tau, side="right"))
        notes.append(f"τ={tau:.2f} → {n_comp:,} patches")

    # ── 2) Streets (base) ──
    if show_streets and streets is not None:
        fig.add_trace(_seg_geom_trace(streets, "rgba(120,130,145,0.40)", 1.0, "Streets", True))

    # ── 3) Boundary strength (edges coloured by d for the chosen attribute) ──
    if show_strength and streets is not None and bnet is not None:
        segs = _join_boundary_to_streets(streets, bnet)
        col = BND_ATTRIBUTES[attribute_label]
        if not segs.empty:
            for lo, hi, color, width, label in _diff_bins(_BND_EDGES, _fmt_dec):
                part = segs[(segs[col] >= lo) & (segs[col] < hi)]
                if not part.empty:
                    fig.add_trace(_seg_geom_trace(part, color, width, f"d {label}", True))

    # ── 4) Sharp boundaries (red) ──
    if show_sharp and streets is not None:
        bc = _load_boundary_classified()
        if bc is not None:
            ssegs = _join_classified_to_streets(streets, bc)
            if not ssegs.empty:
                sharp = ssegs[ssegs["is_sharp"].astype(bool)]
                if not sharp.empty:
                    fig.add_trace(_seg_geom_trace(sharp, "#d62728", 3.0, "Sharp boundary", True))

    # ── 5) Regions (carved-out enclaves + red certificate lines) ──
    if show_regions:
        ra_p, sum_p, bnd_p = paths["region_assignments"], paths["region_summary"], paths["region_boundaries"]
        if ra_p.exists() and sum_p.exists():
            ra = pd.read_csv(ra_p).dropna(subset=["lat", "lon"])
            summary = pd.read_csv(sum_p)
            bnd = pd.read_csv(bnd_p) if bnd_p.exists() else pd.DataFrame()
            if not ra.empty and not summary.empty:
                big_id = int(summary.sort_values("n_blocks", ascending=False)["region_id"].iloc[0])
                small = ra[ra["region_id"] != big_id]
                if not bnd.empty:
                    inter = bnd[bnd["inter_region"].astype(bool)] if "inter_region" in bnd.columns else bnd
                    bx, by = [], []
                    for r in inter.itertuples(index=False):
                        ca, cb = coords.get(str(r.block_a)), coords.get(str(r.block_b))
                        if ca and cb:
                            by.extend([ca[0], cb[0], None]); bx.extend([ca[1], cb[1], None])
                    if bx:
                        fig.add_trace(go.Scattermapbox(
                            lat=by, lon=bx, mode="lines", line={"color": "#d62728", "width": 2.5},
                            name="Region boundary (certificate)", hoverinfo="skip"))
                if not small.empty:
                    fig.add_trace(go.Scattermapbox(
                        lat=small["lat"], lon=small["lon"], mode="markers",
                        marker={"size": 9, "color": small["region_id"], "colorscale": "Turbo",
                                "showscale": False},
                        text=[f"region {r}" for r in small["region_id"]], hoverinfo="text",
                        name="Carved-out regions"))
        else:
            st.caption("Regions layer needs a completed run (region_assignments.csv).")

    # ── 6) Crime density ──
    if show_crime:
        crimes = _load_crime_points(active_params.get("crime_type", cfg.CRIME_TYPE_DEFAULT))
        if not crimes.empty:
            fig.add_trace(_crime_density_trace(crimes, 8))

    # ── 7) Attribute nodes (value / age / zoning-aware) ──
    if show_nodes:
        blocks = _load_block_overlay()
        if blocks is not None:
            for t in _attribute_nodes_traces(blocks, attr_code):
                fig.add_trace(t)

    # ── 8) Properties-per-block (count + zero-property blocks) ──
    if show_props:
        blocks = _load_block_overlay()
        if blocks is not None:
            for t in _property_nodes_traces(blocks):
                fig.add_trace(t)

    # ── 9) Boundary hover (invisible midpoint markers) ──
    if show_hover and streets is not None and bnet is not None:
        segs = _join_boundary_to_streets(streets, bnet)
        if not segs.empty and {"midpoint_lat", "midpoint_lon"}.issubset(segs.columns):
            custom = np.stack([segs["d_value"], segs["d_age"], segs["d_zoning"], segs["d_all"]], axis=-1)
            fig.add_trace(go.Scattermapbox(
                lat=segs["midpoint_lat"], lon=segs["midpoint_lon"], mode="markers",
                marker={"size": 8, "color": "rgba(0,0,0,0)"}, customdata=custom,
                hovertemplate=("<b>Boundary dissimilarity</b><br>Value %{customdata[0]:.2f}<br>"
                               "Age %{customdata[1]:.2f}<br>Zoning %{customdata[2]:.2f}<br>"
                               "All %{customdata[3]:.2f}<extra></extra>"),
                name="boundary detail", showlegend=False))

    fig.update_layout(
        mapbox={"style": map_style, "zoom": 11.4, "center": {"lat": center_lat, "lon": center_lon}},
        margin={"l": 0, "r": 0, "t": 0, "b": 0}, height=820,
        legend={"orientation": "h", "y": 0.99, "x": 0.01, "bgcolor": "rgba(255,255,255,0.8)",
                "bordercolor": "rgba(0,0,0,0.2)", "borderwidth": 1},
    )
    with mapc:
        st.plotly_chart(fig, use_container_width=True,
                        config={"scrollZoom": True, "displayModeBar": True, "displaylogo": False})
        st.caption(
            "Every ticked layer shares this one map; the controls live in the left panel. "
            + (f"({' · '.join(notes)})" if notes else "")
        )


def data_summary_card(paths: dict, active_params: dict):
    st.subheader("Data summary")

    s0 = load_json(cfg.DERIVED_DIR / "stage0_stats.json") or {}
    g = load_json(paths["graph_stats"]) or {}
    s4 = load_json(paths["stage4_stats"]) or {}

    st.markdown(
        f"**region = {cfg.REGION_NAME} | "
        f"weights = {active_params.get('weight_config_name', cfg.WEIGHT_PRIMARY)} | "
        f"crime = {active_params.get('crime_type', cfg.CRIME_TYPE_DEFAULT)}**"
    )

    table_df = pd.DataFrame(
        {
            "Metric": [
                "Blocks polygonised",
                "Parcels matched",
                "Adjacency pairs",
                "Crime records geocoded",
                "Graph edges",
                "Graph components",
                "Crimes of type matched",
                "Crimes on graph edges",
            ],
            "Value": [
                s0.get("n_blocks", "—"),
                s0.get("n_parcels_matched", "—"),
                s0.get("n_adjacency_pairs", "—"),
                s0.get("n_crime_geocoded", "—"),
                g.get("n_edges", "—"),
                g.get("n_components", "—"),
                s4.get("total_matched", "—"),
                s4.get("total_crimes_on_edges", "—"),
            ],
        }
    )
    st.table(table_df)

    if g.get("mean_degree") is not None:
        st.caption(
            f"Graph: mean degree {g.get('mean_degree', 0):.2f}, "
            f"{g.get('n_isolated_nodes', 0)} isolated blocks."
        )


def sidebar_controls(all_runs: list[dict], info: dict) -> dict:
    """Render the control sidebar and return the chosen parameters."""
    with st.sidebar:
        st.header("Controls")
        st.caption(f"Region: {cfg.REGION_NAME}")

        # Attribute — a single choice driving BOTH the Stage-2 sharpness
        # weight and the Stage-5 boundary dissimilarity (they share the same
        # block attributes, so a single control keeps the pipeline consistent).
        attr_labels = list(_BOUNDARY_ATTR_OPTIONS.keys())
        attr_label = st.radio(
            "Attribute",
            attr_labels,
            index=attr_labels.index("Property value"),
            help="Block attribute analysed. It sets both the sharpness weight "
                 "(Stage 2) and the normalized boundary dissimilarity "
                 "d = |x_A − x_B| / max(x_A, x_B) (Stage 5) that the forest "
                 "filtration filters over.",
        )
        boundary_attribute = _BOUNDARY_ATTR_OPTIONS[attr_label]
        weight_config_name = _ATTR_TO_WEIGHT_CONFIG[boundary_attribute]
        alpha, beta, gamma = cfg.WEIGHT_CONFIGS[weight_config_name]
        st.caption(f"{attr_label} → weights α={alpha:.3f}, β={beta:.3f}, γ={gamma:.3f}")
        with st.expander("Why this parameter?"):
            st.write(info["weights"])

        # Attribute trimming
        outlier_sd_trim = st.slider(
            "outlier_sd_trim",
            float(cfg.OUTLIER_SD_TRIM_MIN),
            float(cfg.OUTLIER_SD_TRIM_MAX),
            float(cfg.OUTLIER_SD_TRIM_DEFAULT),
            float(cfg.OUTLIER_SD_TRIM_STEP),
        )
        with st.expander("Why this parameter?"):
            st.write(info["outlier_sd_trim"])

        # Boundary scaling + threshold (Stages 5–6).
        with st.expander("Boundary scaling & threshold"):
            value_transform = st.radio(
                "Value scaling", list(cfg.VALUE_TRANSFORM_CHOICES),
                index=list(cfg.VALUE_TRANSFORM_CHOICES).index(cfg.VALUE_TRANSFORM_DEFAULT),
                horizontal=True,
                help="Property value is extremely heavy-tailed (a few $0.3-1B commercial mega-blocks). "
                     "'raw' lets them saturate every neighbour; 'winsor' clips the tail; 'log' uses the log scale.",
            )
            threshold_mode = st.radio(
                "Boundary threshold", list(cfg.THRESHOLD_MODE_CHOICES),
                index=list(cfg.THRESHOLD_MODE_CHOICES).index(cfg.THRESHOLD_MODE_DEFAULT),
                horizontal=True,
                help="'gap' = dominant-gap heuristic (reports nothing when transitions are smooth). "
                     "'percentile' = flag the top tail of edges as boundaries (use when the data is a "
                     "smooth continuum but the high-dissimilarity tail is still meaningful).",
            )
            sharp_percentile = st.slider(
                "sharp_percentile (percentile mode)", 80.0, 99.0, float(cfg.SHARP_PERCENTILE), 1.0,
                help="In percentile mode, edges above this percentile of dissimilarity are boundaries "
                     "(95 → top 5%).",
            )

        # Forest filtration (Stage 6) — natural-break options.
        with st.expander("Forest filtration options"):
            noise_floor_pct = st.slider("noise_floor_pct", 1.0, 25.0, 10.0, 1.0,
                                        help="Ignore breaks among the lowest merge dissimilarities (interior noise).")
            break_dominance = st.slider("break_dominance", 1.0, 10.0, 2.0, 0.25,
                                        help="A gap is a natural break only if it is at least this many times the "
                                             "next-largest gap. Higher = stricter (fewer branches). For an attribute "
                                             "with a very dominant gap (e.g. 'All' ≈ 6.6×) you must exceed that ratio "
                                             "to remove the break — so the result is flat below it.")
            max_branches = st.slider("max_branches", 2, 20, 6, 1,
                                     help="Safety guardrail only — the number of branches is decided by the data "
                                          "(the dominant-gap test stops on its own). This cap rarely binds: for "
                                          "Vancouver the data yields ≤3 breaks even with the cap at 50. To get MORE "
                                          "branches, LOWER break_dominance (the significance threshold), not this.")

        # Analysis settings
        crime_types = get_crime_types()
        crime_type = st.selectbox("Crime type", crime_types, index=crime_types.index(cfg.CRIME_TYPE_DEFAULT) if cfg.CRIME_TYPE_DEFAULT in crime_types else 0)
        crime_query = map_crime_filter_query(str(crime_type))
        use_fallback_matches = st.toggle("Include fallback crime matches", value=True)

        params = {
            "outlier_sd_trim": float(outlier_sd_trim),
            "weight_config_name": weight_config_name,
            "alpha": None,
            "beta": None,
            "gamma": None,
            "boundary_attribute": boundary_attribute,
            "value_transform": value_transform,
            "threshold_mode": threshold_mode,
            "sharp_percentile": float(sharp_percentile),
            "noise_floor_pct": float(noise_floor_pct),
            "break_dominance": float(break_dominance),
            "max_branches": int(max_branches),
            "crime_type": crime_query,
            "use_fallback_matches": bool(use_fallback_matches),
        }

        run_clicked = st.button("RUN PIPELINE", type="primary", use_container_width=True)
        if run_clicked:
            try:
                run_id, _results = run_pipeline(params)
                st.session_state["active_run_id"] = run_id
                st.session_state["active_run_record"] = load_active_run(run_id)
                st.success(f"Run complete: {run_id}")
            except Exception as e:
                st.error(str(e))

        # Load a previous run
        if all_runs:
            st.markdown("---")
            run_ids = [r.get("run_id") for r in all_runs]
            selected_id = st.selectbox("Load previous run", options=run_ids, index=0)
            if st.button("Load run", use_container_width=True):
                st.session_state["active_run_id"] = selected_id
                st.session_state["active_run_record"] = load_active_run(selected_id)
                st.rerun()

    return params


def main():
    init_state()
    info = get_info_texts()
    all_runs = get_all_runs()

    # Active run defaults to latest available.
    if st.session_state["active_run_id"] is None and all_runs:
        st.session_state["active_run_id"] = all_runs[0].get("run_id")
    st.session_state["active_run_record"] = load_active_run(st.session_state["active_run_id"])
    active_run_id = st.session_state.get("active_run_id")

    params = sidebar_controls(all_runs, info)

    active_run = st.session_state.get("active_run_record")
    active_params = active_run.get("params", params) if active_run else params
    paths = build_output_paths(active_params)

    st.title(f"{cfg.REGION_NAME} — Urban Boundary & Crime Explorer")
    if not active_run:
        st.warning("No run loaded yet. Set parameters in the sidebar and press **RUN PIPELINE** to populate every view.")
    else:
        _attr_code = active_params.get("boundary_attribute", "all")
        _attr_label = next((lab for lab, c in _BOUNDARY_ATTR_OPTIONS.items() if c == _attr_code), _attr_code)
        st.caption(
            f"run `{active_run_id}` · attribute = **{_attr_label}** · "
            f"crime = {active_params.get('crime_type', cfg.CRIME_TYPE_DEFAULT)}"
        )

    # Top-level view switcher (buttons) — each renders large in the main area.
    VIEWS = ["Map", "Sharp boundaries", "Boundary strength", "Persistence", "Filtration", "Regions", "Crime map", "Statistics & data"]
    nav_l, nav_r = st.columns([3, 1])
    with nav_l:
        view = st.radio("View", VIEWS, horizontal=True, label_visibility="collapsed")
    with nav_r:
        base_label = st.radio("Base map", list(MAP_STYLES.keys()), horizontal=True, label_visibility="collapsed")
    map_style = MAP_STYLES[base_label]
    st.divider()

    # ── View: Map (all layers on one canvas, controls in a left panel) ──
    if view == "Map":
        draw_unified_map_view(paths, active_params, map_style=map_style)

    # ── View: Sharp boundaries (H0-classified) ──────────────────────────
    elif view == "Sharp boundaries":
        st.subheader("Streets classified as sharp boundaries vs gradual transitions")
        sg_l, sg_r = st.columns([1, 2])
        with sg_l:
            show_crime_gradient = st.toggle("Overlay crime gradient", value=False, key="sharp_grad")
        with sg_r:
            crime_radius = st.slider("Hotspot size", 4, 25, 8, 1, key="sharp_radius",
                                     help="Smaller = sharper, tighter hotspots; larger = smoother.") if show_crime_gradient else 8
        sstats = load_json(paths["persistence_stats"])
        if sstats:
            _persist_metrics_row(sstats)
        st.caption("Red = sharp boundary (d ≥ threshold), grey = gradual. Threshold is the H0 persistence cut (see Persistence view).")
        draw_sharp_boundary_map(active_params, map_style=map_style,
                                show_crime_gradient=show_crime_gradient, crime_radius=crime_radius)

    # ── View: Boundary strength (normalized dissimilarity) ──────────────
    elif view == "Boundary strength":
        st.subheader("Normalized boundary dissimilarity d ∈ [0, 1]")
        attr_labels = list(BND_ATTRIBUTES.keys())
        active_attr = active_params.get("boundary_attribute", "all")
        default_label = next((lab for lab, c in BND_ATTRIBUTES.items() if c == f"d_{active_attr}"), "All")
        attribute_label = st.radio("Attribute", attr_labels, index=attr_labels.index(default_label), horizontal=True)

        st.markdown("**Overlays**")
        o1, o2, o3, o4 = st.columns(4)
        with o1:
            show_crime_gradient = st.checkbox("Crime gradient", value=False, key="bnd_crime")
        with o2:
            show_value_nodes = st.checkbox("Block attribute value", value=False, key="bnd_valnodes",
                                           help="Block centroids; hover shows the actual value / age / zoning / property count.")
        with o3:
            show_boundary_hover = st.checkbox("Boundary difference (hover)", value=True, key="bnd_bhover",
                                              help="Hover a boundary to see its dissimilarity for all four attributes.")
        with o4:
            show_property_nodes = st.checkbox("Properties per block", value=False, key="bnd_props",
                                              help="Count of properties per block; zero-property (park/parcel-less) blocks in red.")
        crime_radius = st.slider("Crime hotspot size", 4, 25, 8, 1, key="bnd_radius") if show_crime_gradient else 8

        draw_boundary_diff_map(active_params, attribute_label, map_style=map_style,
                               show_crime_gradient=show_crime_gradient, crime_radius=crime_radius,
                               show_boundary_hover=show_boundary_hover, show_value_nodes=show_value_nodes,
                               show_property_nodes=show_property_nodes)

    # ── View: Persistence (barcode / diagram / curve / histogram) ───────
    elif view == "Persistence":
        st.subheader("H0 persistent homology — how the natural threshold is chosen")
        draw_persistence_view(paths)

    # ── View: Regions (Step 6 — derived regionalization) ────────────────
    elif view == "Filtration":
        st.subheader("Watch the H0 filtration — blocks merging into patches as τ rises")
        draw_filtration_view(paths, map_style=map_style)

    elif view == "Regions":
        st.subheader("Regions derived from the forest filtration, with gradient profile")
        draw_regions_view(paths, map_style=map_style)

    # ── View: Crime map ─────────────────────────────────────────────────
    elif view == "Crime map":
        st.subheader("Crime intensity over the street network")
        c1, c2, c3 = st.columns(3)
        with c1:
            show_street_network = st.toggle("All streets", value=True)
        with c2:
            show_crime_hotspots = st.toggle("Crime hotspots", value=True)
        with c3:
            show_value_nodes = st.toggle("Block attribute nodes", value=True)
        draw_map(paths, active_params, show_crime_hotspots, show_value_nodes, show_street_network, map_style=map_style)

    # ── View: Statistics & data ─────────────────────────────────────────
    else:
        data_summary_card(paths, active_params)
        st.divider()
        chart = st.radio("Chart", ["Sharpness distribution", "Crime vs sharpness", "Crime match funnel"], horizontal=True)
        if chart == "Sharpness distribution":
            draw_sharpness_hist(paths)
        elif chart == "Crime vs sharpness":
            draw_crime_vs_sharpness(paths, active_params)
        else:
            draw_match_funnel(paths)

        st.divider()
        st.subheader("Run history")
        if all_runs:
            rows = [{
                "run_id": r.get("run_id"), "timestamp": r.get("timestamp"),
                "boundary_attr": r.get("params", {}).get("boundary_attribute"),
                "weight_config": r.get("params", {}).get("weight_config_name"),
                "crime_type": r.get("params", {}).get("crime_type"),
                "n_edges": (r.get("results", {}).get("stage3") or {}).get("n_edges"),
            } for r in all_runs]
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        else:
            st.info("No runs yet.")

        st.divider()
        st.subheader("Data tables")
        st.caption("Click a dataset to view it inline.")
        datasets = {
            "Boundary network": paths["boundary_network"],
            "Classified boundaries": paths["boundary_classified"],
            "H0 persistence": paths["persistence_h0"],
            "Segment crime counts": paths["segment_counts"],
            "Spatial graph": paths["graph_csv"],
            "Crime→segment map": paths["crime_mapped"],
        }
        available = {label: p for label, p in datasets.items() if p.exists()}
        if not available:
            st.info("No datasets yet — run the pipeline.")
        else:
            choice = st.radio(
                "Dataset", list(available.keys()), horizontal=True, key="data_table_choice"
            )
            inline_data_table(available[choice])


if __name__ == "__main__":
    main()
