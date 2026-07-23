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


# ── Paper-ready charts: force every Plotly figure to a WHITE background with
# BLACK text (so downloaded PNGs look good in the paper), bypassing Streamlit's
# dark theme. One wrapper covers all st.plotly_chart calls.
import plotly.io as pio

pio.templates.default = "plotly_white"
_orig_plotly_chart = st.plotly_chart


def _white_plotly_chart(fig, *args, **kwargs):
    kwargs.setdefault("theme", None)          # use the figure's own (white) styling
    try:
        fig.update_layout(paper_bgcolor="white", plot_bgcolor="white",
                          font_color="#1a1a1a")
    except Exception:
        pass
    return _orig_plotly_chart(fig, *args, **kwargs)


st.plotly_chart = _white_plotly_chart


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
        "pipeline.frontage_boundary",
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
            "Stage 5: Boundary network (frontage)",
            "pipeline.frontage_boundary",
            lambda mod: mod.run(
                attribute=params.get("boundary_attribute", "all"),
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
                jenks_theta=params.get("jenks_theta"),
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

@st.cache_data(show_spinner=False)
def _zoning_transitions_df(seg_name: str, mtime: float):
    """Cached transition table for a given crime file (keyed on file + mtime,
    so it follows the sidebar's crime type without recomputing every rerun)."""
    from pipeline import zoning_transitions as zt
    return zt.run(crime_file=seg_name)


def draw_zoning_transitions(paths: dict, active_params: dict):
    """SHARP zoning boundaries only: how many are of each land-use transition
    type, and which transition has the most crime per segment. Follows the
    sidebar's crime type."""
    st.subheader("Sharp zoning boundaries — crime by transition type")
    attr = active_params.get("boundary_attribute", "value")
    if attr != "zoning":
        st.info("This view analyses the **zoning** sharp boundaries. Set Attribute = Zoning in "
                "the sidebar and RUN PIPELINE, then reopen this tab.")
        return
    crime_type = str(active_params.get("crime_type", cfg.CRIME_TYPE_DEFAULT))
    seg = paths.get("segment_counts")
    if not seg or not seg.exists():
        st.info(f"No crime-mapped segments for **{crime_type}** yet — RUN PIPELINE first.")
        return
    st.caption(
        f"Crime type: **{crime_type}** (follows the sidebar). Only the **sharp** zoning "
        "boundaries. Each side's land use is read from the **frontage** — the parcels that "
        "face that street (the data that made the edge sharp), not the block's overall mix. "
        "Bars rank transitions by **crime per segment**; types with < 20 segments are a small "
        "sample and are shown in the table only, not the chart."
    )
    if st.button("Run / refresh", type="primary"):
        _zoning_transitions_df.clear()
    try:
        df = _zoning_transitions_df(seg.name, seg.stat().st_mtime)
    except FileNotFoundError:
        st.warning("Zoning sharp edges missing — RUN PIPELINE (Attribute = Zoning) first.")
        return

    # bar chart: RELIABLE (≥20-segment) types only, ranked by crime/segment, so a
    # 2-segment fluke can't out-length a real transition. Noisy types → table only.
    rel = df[df["reliable"]].sort_values("crime_per_segment")   # asc → highest at top
    if not rel.empty:
        fig = go.Figure(go.Bar(
            x=rel["crime_per_segment"], y=rel["transition"], orientation="h",
            marker_color="#d62728",
            text=[f"{n} segs · {c} crimes" for n, c in zip(rel["n_segments"], rel["crimes"])],
            textposition="auto"))
        fig.update_layout(xaxis_title=f"{crime_type} per segment",
                          height=360, margin=dict(t=20, l=10))
        st.plotly_chart(fig, use_container_width=True)
        st.caption("Chart shows only reliable types (≥ 20 sharp segments). Bar length = crime "
                   "**per segment** (a rate), not total crime.")

    st.dataframe(
        df.rename(columns={"n_segments": "segments", "share_of_sharp_pct": "% of sharp",
                           "crime_per_segment": "crime / segment"}),
        hide_index=True, use_container_width=True)

    if not rel.empty:
        top = rel.iloc[-1]                       # highest crime/segment (asc-sorted)
        big = df.loc[df["n_segments"].idxmax()]
        noisy = df[~df["reliable"]]
        note = ""
        if not noisy.empty:
            hi = noisy.loc[noisy["crime_per_segment"].idxmax()]
            note = (f" (A few < 20-segment types show higher *rates* — e.g. "
                    f"**{hi['transition']}** at {hi['crime_per_segment']:.1f}/seg on only "
                    f"{int(hi['n_segments'])} segments — but that's small-sample noise, which is "
                    f"why they're kept out of the chart.)")
        st.markdown(
            f"**Most significant transition ({crime_type}):** **{top['transition']}** — "
            f"{int(top['n_segments'])} sharp segments ({top['share_of_sharp_pct']:.0f}% of all "
            f"sharp), **{top['crime_per_segment']:.2f} per segment** ({top['crimes']} crimes), the "
            f"highest among reliable types. The most *common* transition is **{big['transition']}** "
            f"({big['n_segments']} segments, {big['share_of_sharp_pct']:.0f}%) but only "
            f"{big['crime_per_segment']:.2f}/segment — frequent, not crimey." + note)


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
            "bgcolor": "rgba(255,255,255,0.85)",
            "font": {"color": "#111"},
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


# def _property_nodes_traces(df: pd.DataFrame) -> list:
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
            "bgcolor": "rgba(255,255,255,0.85)", "font": {"color": "#111"}, "bordercolor": "rgba(0,0,0,0.2)", "borderwidth": 1,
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


def _paper_theme(fig):
    """White background + black text + light gridlines, so the two threshold
    figures export cleanly for the paper (the dashboard's dark template gives
    white text on transparent, which is invisible when saved onto white)."""
    fig.update_layout(paper_bgcolor="white", plot_bgcolor="white",
                      font={"color": "#111111"}, title_font_color="#111111",
                      legend_font_color="#111111")
    axis = dict(gridcolor="#e9e9e9", zerolinecolor="#cccccc", linecolor="#333333",
                tickcolor="#333333", title_font_color="#111111", tickfont_color="#111111")
    fig.update_xaxes(**axis)
    fig.update_yaxes(**axis)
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

    ratio = (g[0] / g[1]) if len(g) > 1 and g[1] > 0 else float("inf")
    colors = ["#d62728"] + ["#4C78A8"] * (len(g) - 1)      # the cut (biggest jump) in red
    # Label only the top few bars (clutter-free); every label is Δd = the bar
    # height, ONE consistent quantity. The chosen cut τ is shown as an arrow, not
    # an on-bar number, so nothing on a bar carries two different meanings.
    bar_text = [f"Δd={g[i]:.4f}" if i < 5 else "" for i in range(len(g))]
    fig = go.Figure(go.Bar(
        x=list(range(1, len(g) + 1)), y=g, marker_color=colors,
        text=bar_text, textposition="outside", textfont={"size": 11, "color": "#111111"},
        customdata=np.stack([cand_thr, s[order], s[order + 1]], axis=-1),
        hovertemplate=("jump #%{x}: Δd = %{y:.4f}<br>between d=%{customdata[1]:.3f} and "
                       "d=%{customdata[2]:.3f}<br>→ would cut at τ=%{customdata[0]:.3f}<extra></extra>"),
        name="jump size",
    ))
    if len(g):
        fig.add_annotation(x=1, y=g[0], ax=38, ay=-42, showarrow=True, arrowhead=2,
                           arrowcolor="#d62728", font={"color": "#d62728", "size": 12},
                           text=f"the cut · τ = {cand_thr[0]:.3f}")
    # The 2×-dominance reference line only means something in the legacy 'gap' mode.
    if stats.get("threshold_mode") == "gap" and len(g) > 1 and g[1] > 0:
        fig.add_hline(
            y=bd * g[1], line_dash="dot", line_color="orange", line_width=2,
            annotation_text=f"dominance line = {bd:g} × 2nd jump "
                            f"({'cleared → break' if g[0] >= bd * g[1] else 'not cleared'})",
            annotation_position="top right")
    verdict = ("a clean, dominant jump ✓" if (ratio != float("inf") and ratio >= 1.5)
               else "no dominant jump → a smooth gradient")
    rtxt = "∞" if ratio == float("inf") else f"{ratio:.2f}×"
    fig.update_layout(
        title=f"How big is the biggest jump vs the rest?  Bar #1 is {rtxt} bar #2 — {verdict}",
        xaxis_title="jump rank (1 = biggest) · labels = jump size Δd",
        yaxis_title="jump size  Δd", height=520, margin={"t": 50, "b": 0},
        showlegend=False,
    )
    _paper_theme(fig)
    return fig, cand


def _elbow_fig(values, stats, window: int = 26):
    """Zoomed staircase AT the cut — the picture behind the gap rule.

    Sorts the boundary strengths and zooms to a window around the chosen cut, so
    τ is always on-screen (the earlier top-N version left τ floating off the
    bottom). Each step is one boundary; the RED riser is the widest jump (where τ
    sits, sharp above / gradual below). Red riser DWARFS the blue ones ⇒ clean
    split; red barely taller than its neighbours ⇒ marginal (a smooth gradient)."""
    asc = np.sort(np.asarray(values, dtype=float))
    n = asc.size
    if n < 4:
        return None
    floor = float(stats.get("noise_floor") or 0.0)
    gaps = np.diff(asc)
    elig = np.where(asc[:-1] >= floor)[0]
    if elig.size == 0:
        elig = np.arange(len(gaps))
    j = int(elig[np.argmax(gaps[elig])])          # asc index of the widest gap
    tau = float((asc[j] + asc[j + 1]) / 2.0)
    gap_sz = float(asc[j + 1] - asc[j])
    desc = asc[::-1]
    c = n - 2 - j                                  # desc index of the higher straddling point
    lo_i, hi_i = max(0, c - window), min(n, c + window + 2)
    xr = np.arange(lo_i + 1, hi_i + 1)
    yr = desc[lo_i:hi_i]
    ytop, ybot = float(yr.max()), float(yr.min())

    fig = go.Figure()
    # sharp (above τ) / gradual (below τ) bands
    fig.add_hrect(y0=tau, y1=ytop, fillcolor="rgba(214,39,40,0.06)", line_width=0, layer="below")
    fig.add_hrect(y0=ybot, y1=tau, fillcolor="rgba(120,130,145,0.09)", line_width=0, layer="below")
    fig.add_trace(go.Scatter(
        x=xr, y=yr, mode="lines+markers", line={"color": "#5B7FA6", "width": 1.5},
        marker={"size": 6, "color": "#5B7FA6"}, name="boundary strength",
        hovertemplate="rank %{x}: d = %{y:.3f}<extra></extra>"))
    # the widest-gap riser (the cut) in red
    r_hi, r_lo = c + 1, c + 2                       # 1-based ranks of the two straddling points
    fig.add_trace(go.Scatter(
        x=[r_lo, r_hi], y=[asc[j], asc[j + 1]], mode="lines+markers",
        line={"color": "#d62728", "width": 4}, marker={"size": 10, "color": "#d62728"},
        name="widest jump", hoverinfo="skip"))
    fig.add_hline(y=tau, line_dash="dash", line_color="#d62728", line_width=1.3,
                  annotation_text=f"cut τ = {tau:.3f}", annotation_position="right",
                  annotation_font_color="#d62728")
    fig.add_annotation(x=(r_lo + r_hi) / 2.0, y=(asc[j] + asc[j + 1]) / 2.0, ax=64, ay=-22,
                       showarrow=True, arrowhead=2, arrowcolor="#d62728",
                       font={"color": "#d62728", "size": 15}, text=f"widest jump Δd={gap_sz:.3f}")
    fig.add_annotation(x=xr[0], y=ytop, xanchor="left", yanchor="top", showarrow=False,
                       font={"color": "#b03030", "size": 14}, text="↑ sharp (above τ)")
    fig.add_annotation(x=xr[0], y=ybot, xanchor="left", yanchor="bottom", showarrow=False,
                       font={"color": "#5a6472", "size": 14}, text="↓ gradual (below τ)")
    fig.update_layout(
        title={"text": "Zoomed to the cut — red jump towers ⇒ clean split; barely taller ⇒ marginal",
               "font": {"size": 17}},
        xaxis_title="rank (1 = sharpest boundary)", yaxis_title="boundary strength d",
        font={"size": 15}, width=1150, height=520, margin={"t": 56, "b": 10},
        showlegend=False)
    fig.update_xaxes(title_font={"size": 16}, tickfont={"size": 14})
    fig.update_yaxes(title_font={"size": 16}, tickfont={"size": 14})
    _paper_theme(fig)
    return fig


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


def _mst_map_fig(paths: dict, map_style: str = "open-street-map"):
    """Draw the minimum spanning tree over block centroids.

    The MST has exactly n−1 edges — the only borders along which regions merge.
    Gradual MST edges (d ≤ τ) are thin blue; the **cut edges** (d > τ), whose
    removal splits the tree into the regions, are thick red. Every other city
    border is a loop-closing spare and is not part of the tree.
    """
    from pipeline.stage6_persistence import kruskal_merges

    bnet = paths["boundary_network"]
    cent_path = cfg.DERIVED_DIR / "block_centroids.csv"
    if not (bnet.exists() and cent_path.exists()):
        return None
    edges = pd.read_csv(bnet)
    cent = pd.read_csv(cent_path)
    cent["block_id"] = cent["block_id"].astype(str)
    coords = {str(r.block_id): (r.lat, r.lon) for r in cent.itertuples(index=False)}

    stats = load_json(paths["persistence_stats"]) or {}
    thr = stats.get("sharp_threshold")
    thr = float(thr) if thr not in (None, "None") else float("inf")

    grad_x, grad_y, cut_x, cut_y = [], [], [], []
    n_cut = 0
    for d, a, b in kruskal_merges(edges):
        ca, cb = coords.get(str(a)), coords.get(str(b))
        if not (ca and cb):
            continue
        if d > thr:
            cut_x += [ca[1], cb[1], None]; cut_y += [ca[0], cb[0], None]; n_cut += 1
        else:
            grad_x += [ca[1], cb[1], None]; grad_y += [ca[0], cb[0], None]

    fig = go.Figure()
    if grad_x:
        fig.add_trace(go.Scattermapbox(
            lat=grad_y, lon=grad_x, mode="lines",
            line={"color": "rgba(80,130,200,0.55)", "width": 1.3},
            name="MST edge (d ≤ τ — merges within a region)", hoverinfo="skip"))
    if cut_x:
        thr_txt = f"{thr:.3f}" if np.isfinite(thr) else "∞"
        fig.add_trace(go.Scattermapbox(
            lat=cut_y, lon=cut_x, mode="lines",
            line={"color": "#d62728", "width": 3.2},
            name=f"MST cut edge (d > τ = {thr_txt}) — {n_cut} cuts → regions", hoverinfo="skip"))
    fig.update_layout(
        mapbox={"style": map_style, "zoom": 11.4,
                "center": {"lat": float(cent["lat"].mean()), "lon": float(cent["lon"].mean())}},
        margin={"l": 0, "r": 0, "t": 0, "b": 0}, height=760,
        legend={"orientation": "h", "y": 0.99, "x": 0.01, "bgcolor": "rgba(255,255,255,0.85)", "font": {"color": "#111"},
                "bordercolor": "rgba(0,0,0,0.2)", "borderwidth": 1},
    )
    return fig


def _scale_test_map_fig(paths: dict, map_style: str = "open-street-map"):
    """Scale test on the map (Step 7b): **regional walls** (W_region — borders
    between two different regions) in red, vs **internal sharp edges**
    (W_local\\W_region — sharp borders that sit inside a single region, bypassable
    by a gentle detour) in orange. The orange set is the scale-test increment."""
    bnd_p = paths["region_boundaries"]
    cent_path = cfg.DERIVED_DIR / "block_centroids.csv"
    if not (bnd_p.exists() and cent_path.exists()):
        return None, (0, 0)
    bnd = _read_csv_or_empty(bnd_p)
    if bnd.empty or "wall_class" not in bnd.columns:
        return None, (0, 0)
    cent = pd.read_csv(cent_path)
    cent["block_id"] = cent["block_id"].astype(str)
    coords = {str(r.block_id): (r.lat, r.lon) for r in cent.itertuples(index=False)}

    def _lines(sub):
        xs, ys = [], []
        for r in sub.itertuples(index=False):
            ca, cb = coords.get(str(r.block_a)), coords.get(str(r.block_b))
            if ca and cb:
                ys += [ca[0], cb[0], None]; xs += [ca[1], cb[1], None]
        return xs, ys

    reg = bnd[bnd["wall_class"] == "regional_wall"]
    intn = bnd[bnd["wall_class"] == "internal_sharp"]
    fig = go.Figure()
    ix, iy = _lines(intn)
    if ix:
        fig.add_trace(go.Scattermapbox(
            lat=iy, lon=ix, mode="lines", line={"color": "#f58518", "width": 2.0},
            name=f"Internal sharp edge (micro) — {len(intn)}", hoverinfo="skip"))
    rx, ry = _lines(reg)
    if rx:
        fig.add_trace(go.Scattermapbox(
            lat=ry, lon=rx, mode="lines", line={"color": "#d62728", "width": 2.8},
            name=f"Regional wall (macro) — {len(reg)}", hoverinfo="skip"))
    fig.update_layout(
        mapbox={"style": map_style, "zoom": 11.4,
                "center": {"lat": float(cent["lat"].mean()), "lon": float(cent["lon"].mean())}},
        margin={"l": 0, "r": 0, "t": 0, "b": 0}, height=760,
        legend={"orientation": "h", "y": 0.99, "x": 0.01, "bgcolor": "rgba(255,255,255,0.85)", "font": {"color": "#111"},
                "bordercolor": "rgba(0,0,0,0.2)", "borderwidth": 1},
    )
    return fig, (len(reg), len(intn))


def draw_persistence_view(paths: dict, map_style: str = "open-street-map"):
    """Forest-filtration view: metrics + branch diagram / breaks / histogram / contrast barcode."""
    diag = pd.read_csv(paths["persistence_h0"]) if paths["persistence_h0"].exists() else None
    stats = load_json(paths["persistence_stats"])
    forest = pd.read_csv(paths["persistence_forest"]) if paths["persistence_forest"].exists() else None
    if diag is None or stats is None or forest is None:
        st.info("No persistence results yet — set the boundary attribute in the sidebar and press **RUN PIPELINE**.")
        return

    _persist_metrics_row(stats)
    mode = stats.get("threshold_mode", "single_gap")
    if stats.get("n_branches", 1) <= 1:
        if mode == "single_gap":
            st.caption(
                "⚠️ No gap in the merge heights above the noise floor → a single region "
                "(this attribute is essentially uniform across the city)."
            )
        else:
            st.caption(
                "⚠️ No **dominant** gap in the merge sequence → a single branch, no sharp-boundary scale. "
                "Lower *break dominance* in the sidebar to be less strict, or try a different attribute."
            )
    else:
        st.caption(
            f"Cut at **{stats['n_branches']-1} natural break(s)** → {stats['n_branches']} branches. "
            f"Sharpest boundaries d ≥ {stats['sharp_threshold']}. Dominant gap(s): {stats.get('dominant_gaps')}."
        )

    # How clean is the cut? (mode-aware)
    ratio = stats.get("gap_dominance_ratio")
    if mode == "single_gap":
        if ratio is not None:
            clean = ("a **clean, dominant** break" if ratio >= 1.5
                     else "a **weak, marginal** break — close to a smooth continuum, so read the "
                          "partition as gentle frontiers rather than hard walls")
            st.caption(
                f"🔎 **Single-largest-gap cut** (parameter-free): τ is the midpoint of the biggest jump in "
                f"the merge heights. That gap is **{ratio}×** the next-largest, so this is {clean}."
            )
    else:
        used_bd = (stats.get("params") or {}).get("break_dominance")
        if ratio is not None and used_bd is not None:
            if ratio >= used_bd:
                st.caption(
                    f"🔎 **Why the knobs may look 'stuck':** the largest merge gap is **{ratio}× "
                    f"the next-largest**, and your `break_dominance = {used_bd}`. Since {ratio} ≥ {used_bd}, "
                    f"the top break is accepted — it stays accepted for **every** `break_dominance ≤ {ratio}`, "
                    f"so push it **above {ratio}** (then re-run) to change the result."
                )
            else:
                st.caption(
                    f"🔎 The largest merge gap is **{ratio}×** the next-largest, below your "
                    f"`break_dominance = {used_bd}`, so the top break was **rejected**. Lower "
                    f"`break_dominance` below {ratio} (and re-run) to accept it."
                )

    plot = st.radio("Plot", ["Forest diagram", "Branch barcode", "Gap sizes (bar)", "MST on map",
                             "Merge tree", "Merge curve + breaks", "Branch histogram",
                             "Standard barcode (contrast)"], horizontal=True)
    if plot == "MST on map":
        fig = _mst_map_fig(paths, map_style=map_style)
        if fig is None:
            st.info("Boundary network or block centroids not available — run the pipeline.")
        else:
            st.plotly_chart(fig, use_container_width=True,
                            config={"scrollZoom": True, "displayModeBar": True, "displaylogo": False})
            st.caption(
                "The **minimum spanning tree** over block centroids — exactly n−1 edges, the only "
                "borders along which regions can merge. Thin blue = gradual merges (d ≤ τ); "
                "**red = the cut edges (d > τ)** whose removal splits the tree into the regions. "
                "Every other city border is a loop-closing spare and is not in the tree — which is "
                "why walls are inventoried separately (Pass 2), not read off the MST."
            )
    elif plot == "Forest diagram":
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
                "bgcolor": "rgba(255,255,255,0.85)", "font": {"color": "#111"}, "bordercolor": "rgba(0,0,0,0.2)", "borderwidth": 1},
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


def _read_csv_or_empty(path) -> pd.DataFrame:
    """Read a CSV, returning an empty DataFrame for a missing or *contentless*
    file (e.g. region_boundaries.csv with no rows when a run has no inter-region
    boundaries) instead of raising pandas EmptyDataError."""
    try:
        if path is None or not Path(path).exists() or Path(path).stat().st_size <= 1:
            return pd.DataFrame()
        return pd.read_csv(path)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


# Professional, well-separated qualitative palette for region enclaves (Carto
# Bold + Vivid + Safe = 33 hues). Enclaves are spatially scattered, so cycling
# these reads cleanly and looks far more polished than a continuous "Turbo" ramp.
_REGION_PALETTE = (px.colors.qualitative.Bold + px.colors.qualitative.Vivid
                   + px.colors.qualitative.Safe)


def draw_regions_view(paths: dict, map_style: str = "open-street-map"):
    """Step 6 — regions derived from the forest filtration, their boundaries
    (the spatially-located sharp terminal 1-cells), and per-region gradient."""
    ra_p, sum_p = paths["region_assignments"], paths["region_summary"]
    bnd_p, st_p = paths["region_boundaries"], paths["region_stats"]
    if not (ra_p.exists() and sum_p.exists() and st_p.exists()):
        st.info("No regions yet — press **RUN PIPELINE** (regions derive from Stage 6).")
        return

    ra = _read_csv_or_empty(ra_p)
    summary = _read_csv_or_empty(sum_p)
    stats = load_json(st_p) or {}
    bnd = _read_csv_or_empty(bnd_p)
    if {"lat", "lon"}.issubset(ra.columns):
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
            f"not an imposed grid. Use the colour selector below; red lines are the region walls "
            f"(the sharp terminal 1-cells that certify each boundary)."
        )

    center_lat, center_lon = float(ra["lat"].mean()), float(ra["lon"].mean())
    coords = {str(r.block_id): (r.lat, r.lon) for r in ra.itertuples(index=False)}

    geo_path = cfg.DERIVED_DIR / "blocks.geojson"
    if not geo_path.exists():
        st.info("Block polygons (blocks.geojson) not found — run Stage 0 to draw filled regions.")
        return
    geo = _blocks_geojson(str(geo_path), geo_path.stat().st_mtime)
    geo_ids = [str(f["properties"]["block_id"]) for f in geo["features"]]

    colour_by = st.radio(
        "Colour blocks by", ["Region", "Property value", "Building age"],
        horizontal=True, key="regions_colour_mode",
        help="Region — one distinct colour per region (grey = the big background region). "
             "Property value / Building age — a smooth gradient of the block attribute, with "
             "the region walls drawn on top so you can see how that field gets cut into regions.")

    reg_of = dict(zip(ra["block_id"].astype(str), ra["region_id"]))
    region_n = summary.set_index("region_id")["n_blocks"].to_dict()
    dom_id = int(summary.sort_values("n_blocks", ascending=False)["region_id"].iloc[0])
    _fig_kw = dict(geojson=geo, locations="block_id", featureidkey="properties.block_id",
                   mapbox_style=map_style, zoom=11.4, opacity=0.88,
                   center={"lat": center_lat, "lon": center_lon})

    if colour_by == "Region":
        # A distinct hue per enclave; the big background region and lone blocks stay
        # neutral so the real enclaves pop.
        enclaves = sorted([r for r, n in region_n.items() if n > 1 and r != dom_id],
                          key=lambda r: -region_n[r])
        rank = {r: i for i, r in enumerate(enclaves)}

        def _grp(bid):
            r = reg_of.get(bid)
            if r is None:
                return "no data"
            if r == dom_id:
                return "Background region"
            return f"Enclave {rank[r] + 1}" if r in rank else "Lone block"

        dfp = pd.DataFrame({"block_id": geo_ids})
        dfp["group"] = dfp["block_id"].map(_grp)
        dfp["region_id"] = dfp["block_id"].map(lambda b: reg_of.get(b))
        dfp["region_size"] = dfp["region_id"].map(region_n).fillna(1).astype(int)
        cmap = {"Background region": "#d9dde3", "Lone block": "#edf0f4", "no data": "#f6f7f9"}
        for r, i in rank.items():
            cmap[f"Enclave {i + 1}"] = _REGION_PALETTE[i % len(_REGION_PALETTE)]
        order = (["Background region"] + [f"Enclave {i + 1}" for i in range(len(enclaves))]
                 + ["Lone block", "no data"])
        fig = px.choropleth_mapbox(
            dfp, color="group", color_discrete_map=cmap, category_orders={"group": order},
            hover_data={"region_id": True, "region_size": True, "group": False, "block_id": False},
            **_fig_kw)
        fig.update_traces(marker_line_width=0.3, marker_line_color="rgba(255,255,255,0.55)")
        cap = (f"**{len(enclaves)} enclaves** (each a distinct colour) carved out of the grey "
               f"**background region** ({region_n.get(dom_id, 0):,} blocks). Red lines are the "
               "region walls; hover any block for its region id and size.")
    else:
        attrs = pd.read_csv(cfg.PROCESSED_DIR / "block_attributes.csv")
        attrs["block_id"] = attrs["block_id"].astype(str)
        col, scale, cbar, raw = (("v_hat", "Viridis", "property value (norm.)", "v_raw")
                                 if colour_by == "Property value"
                                 else ("a_hat", "Cividis", "building age (norm.)", "a_raw"))
        dfp = pd.DataFrame({"block_id": geo_ids}).merge(
            attrs[["block_id", col, raw]], on="block_id", how="left")
        dfp["region_id"] = dfp["block_id"].map(lambda b: reg_of.get(b))
        fig = px.choropleth_mapbox(
            dfp, color=col, color_continuous_scale=scale, range_color=(0, 1),
            hover_data={col: ":.2f", raw: ":,.0f", "region_id": True, "block_id": False},
            **_fig_kw)
        fig.update_traces(marker_line_width=0.2, marker_line_color="rgba(255,255,255,0.35)")
        fig.update_coloraxes(colorbar_title_text=cbar)
        cap = (f"Every block shaded by its **{colour_by.lower()}** (smooth gradient); **red lines** "
               "are the current run's region walls. When the gradient is the same attribute you "
               "regionalised on, the walls fall exactly where the shade jumps.")

    # Region walls (certificates) on top, in either mode.
    if not bnd.empty:
        inter = bnd[bnd["inter_region"].astype(bool)] if "inter_region" in bnd.columns else bnd
        bx, by = [], []
        for r in inter.itertuples(index=False):
            ca, cb = coords.get(str(r.block_a)), coords.get(str(r.block_b))
            if ca and cb:
                by.extend([ca[0], cb[0], None]); bx.extend([ca[1], cb[1], None])
        if bx:
            fig.add_trace(go.Scattermapbox(
                lat=by, lon=bx, mode="lines", line={"color": "#d1193e", "width": 1.5},
                name="Region wall", hoverinfo="skip"))

    fig.update_layout(margin={"l": 0, "r": 0, "t": 0, "b": 0}, height=760, showlegend=False)
    st.plotly_chart(fig, use_container_width=True,
                    config={"scrollZoom": True, "displayModeBar": True, "displaylogo": False})
    st.caption(cap)

    with st.expander("🔬 Scale test — regional walls vs. internal sharp edges (Step 7b)"):
        fig_st, (n_reg, n_int) = _scale_test_map_fig(paths, map_style=map_style)
        if fig_st is None:
            st.info("No walls to show yet — run the pipeline.")
        else:
            st.plotly_chart(fig_st, use_container_width=True,
                            config={"scrollZoom": True, "displaylogo": False})
            st.caption(
                f"**Red = regional walls** (macro, {n_reg}): borders between two different regions. "
                f"**Orange = internal sharp edges** (micro, {n_int}): equally sharp borders that sit "
                "*inside* one region, bypassable by a gentle detour (the 'Larch Street' case). The two "
                "sets are nested — `W_region ⊆ W_local` — and the orange set is exactly their "
                "difference. Running the crime test on red-only vs. red+orange is a **scale test**: "
                "does crime track region-dividing walls, or every locally sharp street?"
            )

    st.markdown("**Region gradient profile** — internal dissimilarity per region "
                "(homogeneous = weak interior; graded/heterogeneous = stronger inner gradients).")
    st.dataframe(
        summary.sort_values("n_blocks", ascending=False),
        use_container_width=True, hide_index=True, height=320,
    )
    if stats.get("gradient_breakdown"):
        st.caption(f"Gradient breakdown: {stats['gradient_breakdown']}")


def draw_walkthrough_view(paths: dict, active_params: dict, map_style: str = "open-street-map"):
    """A narrated, top-to-bottom walkthrough of the whole method — graph → MST →
    merge heights → biggest gap → threshold τ → regions (Pass 1) → walls (Pass 2)
    → the scale test. Each step reuses the same plots as the detailed views, but
    in order and with plain-language captions, so the method reads as one story."""
    from collections import Counter
    from pipeline.stage6_persistence import kruskal_merges

    s6 = load_json(paths["persistence_stats"]) or {}
    s7 = load_json(paths["region_stats"]) or {}
    diag = pd.read_csv(paths["persistence_h0"]) if paths["persistence_h0"].exists() else None
    if not s6 or diag is None:
        st.info("Run the pipeline first — the walkthrough reads the completed H0 / region outputs.")
        return

    thr = s6.get("sharp_threshold")
    thr_f = float(thr) if thr not in (None, "None") else None
    ratio = s6.get("gap_dominance_ratio")
    attr = s6.get("attribute", "?")

    st.markdown(f"### The method in six steps · attribute = **{attr}**")
    st.caption("Scroll top-to-bottom: how a pile of block-to-block dissimilarities becomes regions "
               "and walls. Change the attribute or any slider in the sidebar and every step updates.")

    # ── 1 · Graph → MST ──
    st.markdown("#### 1 · Build the adjacency graph, take its minimum spanning tree")
    st.markdown(
        "Every pair of adjacent blocks carries a dissimilarity **d ∈ [0,1]** (the *boundary "
        "strength*). Blocks are nodes, shared streets are edges. The **minimum spanning tree** keeps "
        "the n−1 edges along which regions can merge — every other border is a loop-closing spare.")
    fig1 = _mst_map_fig(paths, map_style)
    if fig1:
        st.plotly_chart(fig1, use_container_width=True, config={"scrollZoom": True, "displaylogo": False})

    # ── 2 · Merge heights → barcode ──
    st.markdown("#### 2 · Read the merge heights (the H0 persistence barcode)")
    st.markdown(
        "Sweep a threshold up from 0. Each MST edge, when crossed, **merges** two pieces — an H0 "
        "death. The sorted death values are the **merge heights**. Long bars = pieces that held out "
        "to a high dissimilarity (sharp separations); short bars = gentle interior merges.")
    st.plotly_chart(_persist_barcode_fig(diag, 200), use_container_width=True)

    # ── 3 · Biggest gap → τ ──
    st.markdown("#### 3 · Find the single biggest gap → the threshold τ")
    st.markdown(
        "Sort the merge heights and look at the jumps between consecutive values. **Cut at the single "
        "largest jump** — this is parameter-free: the number of regions falls out of the one biggest gap.")
    vals = diag.loc[~diag["infinite"], "death"].to_numpy()
    figg, _cand = _gap_bar_fig(vals, s6, top_n=20)
    st.plotly_chart(figg, use_container_width=True, config={"displaylogo": False})
    clean = ("a **clean, dominant** break" if (ratio or 0) >= 1.5
             else "a **weak, marginal** break — the field is close to a smooth continuum")
    st.caption(f"Threshold **τ = {thr}**. The biggest gap is **{ratio}×** the next-largest, so this is "
               f"{clean}. The gap-ratio is a rule of thumb for how cleanly the field splits.")

    # Elbow / scree view — SHOWS why that peak was chosen (and whether it stands out).
    _elbow = _elbow_fig(vals, s6)
    if _elbow is not None:
        st.plotly_chart(_elbow, use_container_width=False, config={"displaylogo": False})
        st.caption(
            "Zoomed to the neighbourhood of the cut: each step is one boundary, and the **red riser** is "
            "the widest jump — where τ sits (**red band = sharp**, above; grey = gradual, below). If the "
            "red riser **towered** over the blue ones you'd have a clean split (the textbook "
            "`[…0.83, 0.2…]` case). Here it's **barely taller** than its neighbours — a smooth gradient, "
            "so read the resulting partition as gentle frontiers rather than hard walls.")

    # ── 4 · Cut at τ → the regions (Pass 1) ──
    st.markdown("#### 4 · Cut at τ → the regions (Pass 1)")
    st.markdown(
        "Remove every MST edge above τ. The tree falls into a **forest**; its connected components are "
        "the regions. This decides *how many* regions and *where* — on the clean merge heights only.")
    geo_path = cfg.DERIVED_DIR / "blocks.geojson"
    bn_path = paths["boundary_network"]
    if geo_path.exists() and bn_path.exists() and thr_f is not None:
        geo = _blocks_geojson(str(geo_path), geo_path.stat().st_mtime)
        all_blocks = [f["properties"]["block_id"] for f in geo["features"]]
        edges_bn = pd.read_csv(bn_path)
        roots = _filtration_components(edges_bn, all_blocks, thr_f)
        size = Counter(roots.values())
        big = [r for r, _ in size.most_common() if size[r] > 1][:12]
        rank = {r: i + 1 for i, r in enumerate(big)}

        def _rlab(b):
            r = roots[b]
            if size[r] == 1:
                return "single block"
            return f"Region {rank[r]}" if r in rank else "smaller region"

        dfp = pd.DataFrame({"block_id": all_blocks, "region": [_rlab(b) for b in all_blocks]})
        cats = [f"Region {i}" for i in range(1, len(big) + 1)] + ["smaller region", "single block"]
        palette = (px.colors.qualitative.Light24 + px.colors.qualitative.Set3)[:len(big)]
        cmap = dict(zip(cats, list(palette) + ["#9aa4b2", "#edf0f3"]))
        cent = pd.read_csv(cfg.DERIVED_DIR / "block_centroids.csv")
        rfig = px.choropleth_mapbox(
            dfp, geojson=geo, locations="block_id", featureidkey="properties.block_id",
            color="region", category_orders={"region": cats}, color_discrete_map=cmap,
            mapbox_style=map_style, zoom=11.2, opacity=0.75,
            center={"lat": float(cent["lat"].mean()), "lon": float(cent["lon"].mean())})
        rfig.update_layout(height=620, margin={"l": 0, "r": 0, "t": 0, "b": 0}, showlegend=False)
        st.plotly_chart(rfig, use_container_width=True, config={"scrollZoom": True, "displaylogo": False})
    st.caption(f"→ **{s7.get('n_regions', '?')} regions** "
               f"({s7.get('n_regions_multi_block', '?')} multi-block, "
               f"{s7.get('n_singleton_regions', '?')} single blocks). "
               "Drag τ yourself in the **Map → Filtration patches** layer to watch this form.")

    # ── 5 · Walls from ALL borders (Pass 2) ──
    st.markdown("#### 5 · Inventory the walls from *all* borders (Pass 2)")
    st.markdown(
        "The MST cut only a few edges, but the actual walls between regions are more: **every border "
        "whose two sides landed in different regions**. Pass 2 recovers the sharp walls the MST dropped "
        "as loop-closing spares — the crucial completeness fix.")
    mst_cuts = sum(1 for d, _, _ in kruskal_merges(edges_bn) if thr_f is not None and d > thr_f) \
        if (bn_path.exists() and thr_f is not None) else 0
    n_walls = s7.get("n_regional_walls", 0)
    m = st.columns(3)
    m[0].metric("MST cut edges", f"{mst_cuts:,}")
    m[1].metric("Regional walls (Pass 2)", f"{n_walls:,}")
    m[2].metric("Recovered by Pass 2", f"{max(n_walls - mst_cuts, 0):,}",
                help="Between-region borders the MST discarded and Pass 2 restored.")

    # ── 6 · Two scales of wall (Step 7b) ──
    st.markdown("#### 6 · Two scales of wall — the scale test (Step 7b)")
    st.markdown(
        "Some sharp borders divide two regions (**macro** walls); others are equally sharp but sit "
        "*inside* one region, bypassable by a detour (**micro**, internal sharp edges). The crime test "
        "runs on macro-only vs. macro+micro — a **scale test** of how boundaries channel crime.")
    figs, (nreg, nint) = _scale_test_map_fig(paths, map_style)
    if figs:
        st.plotly_chart(figs, use_container_width=True, config={"scrollZoom": True, "displaylogo": False})
        st.caption(f"Red = **regional walls** (macro, {nreg}); orange = **internal sharp edges** "
                   f"(micro, {nint}). `W_region ⊆ W_local`; the orange set is exactly their difference.")

    st.divider()
    st.caption("Detailed, interactive versions of every step live in the other views: **Persistence** "
               "(MST-on-map, barcode, gap chart, merge tree), **Map → Filtration patches** (drag τ), and "
               "**Regions** (the scale test).")


@st.cache_data(show_spinner=False)
def _boundary_crime_summary(bn_mtime, seg_mtime, bn_path, seg_path, tau, attr, crime_type):
    """Sharp-vs-interior B&E counts at the run's τ, split into regional walls,
    internal-sharp (bypassable) and gentle interior. Cached on the input mtimes."""
    from pipeline import boundary_edges as css
    edges = css.load_edges(bn_path, seg_path, attr)
    if edges.empty:
        return None
    edges = edges.assign(cls=css.classify_edges(edges, tau))

    def agg(mask):
        n = int(mask.sum())
        cc = edges.loc[mask, "crime_count"]
        c = int(cc.sum())
        n_with = int((cc > 0).sum())
        return {"n": n, "crimes": c, "rate": (c / n if n else 0.0),
                "n_with": n_with, "n_zero": n - n_with}

    sharp = edges.cls.isin(["wall", "bypassed"])
    return {"attribute": attr, "tau": float(tau), "crime_type": crime_type,
            "total_crimes": int(edges.crime_count.sum()), "total_segs": int(len(edges)),
            "sharp": agg(sharp), "wall": agg(edges.cls == "wall"),
            "bypassed": agg(edges.cls == "bypassed"), "interior": agg(edges.cls == "gentle")}


def draw_boundary_crime_summary(paths: dict, active_params: dict):
    """Per-run headline panel: crimes / segments on sharp boundaries vs interior,
    the raw rate ratio, and the walls / bypassable / interior breakdown."""
    bn = paths["boundary_network"]
    seg = paths.get("segment_counts")
    s6 = load_json(paths["persistence_stats"]) or {}
    thr = s6.get("sharp_threshold")
    attr = active_params.get("boundary_attribute", "value")
    crime = str(active_params.get("crime_type", "?"))
    if not (bn.exists() and seg and seg.exists()) or thr in (None, "None"):
        return
    s = _boundary_crime_summary(bn.stat().st_mtime, seg.stat().st_mtime, str(bn), str(seg),
                                float(thr), attr, crime)
    if s is None:
        return
    sh, it = s["sharp"], s["interior"]
    ratio = (sh["rate"] / it["rate"]) if it["rate"] else float("nan")
    with st.expander(f"📊 Boundary × crime — this run (attribute = {attr} · crime = {crime} · τ = {s['tau']:.3f})",
                     expanded=True):
        c = st.columns(3)
        c[0].metric("Sharp‑boundary segments", f"{sh['n']:,}", f"{sh['crimes']:,} crimes", delta_color="off")
        c[1].metric("Interior segments", f"{it['n']:,}", f"{it['crimes']:,} crimes", delta_color="off")
        c[2].metric("Crime / segment (raw)", f"{sh['rate']:.3f} vs {it['rate']:.3f}",
                    f"{100 * (ratio - 1):+.0f}% on sharp", delta_color="off")

        # segments WITH crime vs WITH NONE, for sharp and interior
        def _pct(part, whole):
            return f"{(100 * part / whole):.0f}%" if whole else "—"
        c2 = st.columns(2)
        c2[0].metric("Sharp: segments with crime", f"{sh['n_with']:,}",
                     f"{sh['n_zero']:,} with none · {_pct(sh['n_with'], sh['n'])} have crime",
                     delta_color="off")
        c2[1].metric("Interior: segments with crime", f"{it['n_with']:,}",
                     f"{it['n_zero']:,} with none · {_pct(it['n_with'], it['n'])} have crime",
                     delta_color="off")

        df = pd.DataFrame([
            {"class": "SHARP boundaries (walls + bypassable)", "segments": sh['n'], "with crime": sh['n_with'], "no crime": sh['n_zero'], "crimes": sh['crimes'], "per seg": round(sh['rate'], 3)},
            {"class": "    ├─ regional walls", "segments": s['wall']['n'], "with crime": s['wall']['n_with'], "no crime": s['wall']['n_zero'], "crimes": s['wall']['crimes'], "per seg": round(s['wall']['rate'], 3)},
            {"class": "    └─ internal (bypassable)", "segments": s['bypassed']['n'], "with crime": s['bypassed']['n_with'], "no crime": s['bypassed']['n_zero'], "crimes": s['bypassed']['crimes'], "per seg": round(s['bypassed']['rate'], 3)},
            {"class": "INTERIOR (gentle)", "segments": it['n'], "with crime": it['n_with'], "no crime": it['n_zero'], "crimes": it['crimes'], "per seg": round(it['rate'], 3)},
            {"class": "TOTAL", "segments": s['total_segs'], "with crime": sh['n_with'] + it['n_with'], "no crime": sh['n_zero'] + it['n_zero'], "crimes": s['total_crimes'],
             "per seg": round(s['total_crimes'] / s['total_segs'], 3) if s['total_segs'] else 0.0},
        ])
        st.dataframe(df, hide_index=True, use_container_width=True)
        st.caption(
            f"**How the {100 * (ratio - 1):+.0f}% is computed:** *sharp* = walls **+** bypassable combined "
            f"({sh['n']:,} segs, {sh['crimes']:,} crimes = **{sh['rate']:.3f}**/seg); interior = **{it['rate']:.3f}**/seg. "
            f"Ratio **{sh['rate']:.3f} ÷ {it['rate']:.3f} = {ratio:.2f}× → {100 * (ratio - 1):+.0f}%**.")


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

    # Headline per-run numbers: crimes/segments on sharp boundaries vs interior.
    draw_boundary_crime_summary(paths, active_params)

    ctrl, mapc = st.columns([1, 3.2], gap="medium")

    # ── Left side panel: attribute + layer toggles + (conditional) τ slider ──
    with ctrl:
        # The map is locked to the LAST RUN's attribute — every layer (patches,
        # regions, sharp boundaries, nodes, strength) reflects that one attribute,
        # so nothing here can silently disagree with the regionalization. To analyse
        # a different attribute, change it in the sidebar and press RUN PIPELINE.
        active_attr = active_params.get("boundary_attribute", "all")
        attribute_label = next((lab for lab, c in BND_ATTRIBUTES.items() if c == f"d_{active_attr}"), "All")
        st.caption(f"Attribute: **{attribute_label}** · from the last run. "
                   "Change it in the sidebar → RUN PIPELINE to re-regionalise.")
        st.markdown("**Layers**")
        show_streets  = st.checkbox("Streets", value=True, key="uni_streets")
        show_strength = st.checkbox("Boundary strength", value=False, key="uni_strength")
        show_sharp    = st.checkbox("Sharp boundaries", value=True, key="uni_sharp")
        show_filt     = st.checkbox("Filtration patches", value=False, key="uni_filt")
        show_regions  = st.checkbox("Regions", value=False, key="uni_regions")
        show_crime    = st.checkbox("Crime density", value=False, key="uni_crime")
        show_crime_pts = st.checkbox("Crime points", value=False, key="uni_crime_pts")
        show_nodes    = st.checkbox("Attribute nodes", value=False, key="uni_nodes")
        show_hover    = st.checkbox("Boundary hover", value=False, key="uni_hover")

        # Parcels (2020) as a native mapbox fill layer, UNDER the boundary/region
        # traces — the exact parcels we build in pipeline.parcels_2020.
        show_parcels  = st.checkbox("Parcels (2020)", value=False, key="uni_parcels")
        parcel_layers = []
        if show_parcels:
            parcel_mode = st.radio("colour parcels by",
                                   ["Zoning", "Property value", "Building age"],
                                   horizontal=True, key="uni_parcel_mode",
                                   label_visibility="collapsed")
            pg = cfg.DERIVED_DIR / "parcels_2020.geojson"
            if pg.exists():
                parcel_layers = _parcel_overlay_layers(pg.stat().st_mtime, parcel_mode)
                if parcel_mode == "Zoning":
                    chips = "".join(
                        f"<span style='display:inline-block;width:11px;height:11px;"
                        f"background:rgb({r},{g},{b});margin:0 3px -1px 0'></span>{lab}&nbsp;&nbsp;"
                        for _k, lab, (r, g, b) in _PARCEL_ZONING)
                    st.markdown(f"<div style='font-size:11px;line-height:1.8'>{chips}</div>",
                                unsafe_allow_html=True)
                else:
                    cmap = "plasma" if parcel_mode == "Property value" else "viridis"
                    st.markdown(
                        f"<div style='height:10px;border-radius:2px;background:{_gradient_css(cmap)}'></div>"
                        f"<div style='font-size:11px;color:#888'>low&nbsp;→&nbsp;high · grey = no data</div>",
                        unsafe_allow_html=True)
            else:
                st.caption("No parcel file — run `python -m pipeline.parcels_2020`.")

        # Filtration prerequisites + τ slider live in the panel (only when ticked).
        filt_ready = False
        tau = topn = geo = all_blocks = merges_d = edges = heur_thr = None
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
                hi = round(dmax, 2)

                # The heuristic's natural-break threshold (Stage 6). Snapping τ here
                # turns the filtration patches INTO the Stage-7 region partition.
                pstats = load_json(paths["persistence_stats"]) or {}
                _ht = pstats.get("sharp_threshold")
                try:
                    heur_thr = float(_ht) if _ht not in (None, "None") else None
                except (TypeError, ValueError):
                    heur_thr = None
                if heur_thr is not None:
                    heur_thr = max(0.0, min(round(heur_thr, 2), hi))

                # Keep τ inside the current attribute's range across reruns.
                if "uni_tau" not in st.session_state:
                    st.session_state["uni_tau"] = round(float(np.median(merges_d)), 2)
                st.session_state["uni_tau"] = float(min(max(st.session_state["uni_tau"], 0.0), hi))

                st.markdown("*filtration*")
                snap = st.button(
                    (f"Snap τ to heuristic threshold (d = {heur_thr:.2f})"
                     if heur_thr is not None else "Snap τ to heuristic threshold"),
                    disabled=(heur_thr is None), use_container_width=True,
                    help="Jump τ to the natural break the heuristic chose. At that τ the "
                         "filtration patches ARE the regions — one big patch plus the enclaves "
                         "carved out by sharp boundaries.")
                if snap and heur_thr is not None:
                    st.session_state["uni_tau"] = float(heur_thr)

                tau = st.slider("τ  (glue blocks with d ≤ τ)", 0.0, hi, step=0.01, key="uni_tau")
                topn = st.slider("Patches to colour", 5, 30, 12, 1, key="uni_topn")
                if heur_thr is None:
                    st.caption("No dominant gap for this attribute → no heuristic threshold "
                               "(the whole network is one region).")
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
        if heur_thr is not None and abs(float(tau) - float(heur_thr)) < 1e-9:
            notes.append("**= the region partition** (τ at the heuristic threshold)")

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
        ra = _read_csv_or_empty(ra_p)
        summary = _read_csv_or_empty(sum_p)
        bnd = _read_csv_or_empty(bnd_p)
        if {"lat", "lon"}.issubset(ra.columns):
            ra = ra.dropna(subset=["lat", "lon"])
        if not ra.empty and not summary.empty and "region_id" in summary.columns:
            big_id = int(summary.sort_values("n_blocks", ascending=False)["region_id"].iloc[0])
            small = ra[ra["region_id"] != big_id]
            if small.empty and bnd.empty:
                notes.append("Regions: 1 region — no enclaves for this attribute")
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

    # ── 6b) Crime points (exact lat/lon of each incident) ──
    if show_crime_pts:
        ct = str(active_params.get("crime_type", cfg.CRIME_TYPE_DEFAULT))
        cpts = _load_crime_points(ct)
        if not cpts.empty:
            # white halo underneath, then a bold dot on top → visible on any basemap
            fig.add_trace(go.Scattermapbox(
                lat=cpts["lat"], lon=cpts["lon"], mode="markers",
                marker={"size": 14, "color": "white", "opacity": 0.9},
                hoverinfo="skip", showlegend=False))
            fig.add_trace(go.Scattermapbox(
                lat=cpts["lat"], lon=cpts["lon"], mode="markers",
                marker={"size": 9, "color": "#0033cc", "opacity": 0.95},
                name=f"{ct} points ({len(cpts):,})", hoverinfo="text",
                text=[ct] * len(cpts)))
        else:
            notes.append(f"No geocoded points for {ct}")

    # ── 7) Attribute nodes (value / age / zoning-aware) ──
    if show_nodes:
        blocks = _load_block_overlay()
        if blocks is not None:
            for t in _attribute_nodes_traces(blocks, attr_code):
                fig.add_trace(t)

    # # ── 8) Properties-per-block (count + zero-property blocks) ──
    # if show_props:
    #     blocks = _load_block_overlay()
    #     if blocks is not None:
    #         for t in _property_nodes_traces(blocks):
    #             fig.add_trace(t)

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

    _mapbox = {"style": map_style, "zoom": 11.4, "center": {"lat": center_lat, "lon": center_lon}}
    if parcel_layers:                       # parcels render beneath all traces
        _mapbox["layers"] = parcel_layers
    fig.update_layout(
        mapbox=_mapbox,
        margin={"l": 0, "r": 0, "t": 0, "b": 0}, height=820,
        legend={"orientation": "h", "y": 0.99, "x": 0.01, "bgcolor": "rgba(255,255,255,0.85)", "font": {"color": "#111"},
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
            help="Block attribute analysed. It selects the frontage boundary "
                 "dissimilarity (Stage 5) that the forest filtration filters over, "
                 "and the Stage-2 sharpness weight used for the crime-vs-sharpness "
                 "diagnostic.",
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

        # Boundary threshold (Stage 6) — the method that separates sharp from
        # gradual. single_gap is primary & parameter-free; the mode-specific knobs
        # appear ONLY for the mode that actually uses them.
        with st.expander("Boundary threshold (Stage 6)"):
            threshold_mode = st.radio(
                "Method", list(cfg.THRESHOLD_MODE_CHOICES),
                index=list(cfg.THRESHOLD_MODE_CHOICES).index(cfg.THRESHOLD_MODE_DEFAULT),
                horizontal=True,
                help="single_gap = current, parameter-free: cut at the single largest gap in the merge "
                     "heights. gap = legacy dominant-gap heuristic (uses break_dominance). "
                     "percentile = flag the top tail of edges.",
            )
            noise_floor_pct = st.slider(
                "noise_floor_pct", 1.0, 25.0, 10.0, 1.0,
                help="Ignore gaps among the lowest merge dissimilarities (interior noise).")
            # defaults (each mode overrides what it needs)
            break_dominance, max_branches = 2.0, 6
            sharp_percentile = float(cfg.SHARP_PERCENTILE)
            jenks_theta = float(getattr(cfg, "JENKS_THETA_DEFAULT", 0.8))
            if threshold_mode == "single_gap":
                st.caption("✓ **Parameter-free.** The cut is the single largest gap — no break_dominance. "
                           "(Persistent-homology cut, τ≈0.837.)")
            elif threshold_mode == "gap":
                st.caption("⚠️ **Legacy heuristic** — superseded by the parameter-free single_gap; kept for comparison.")
                break_dominance = st.slider(
                    "break_dominance", 1.0, 10.0, 2.0, 0.25,
                    help="A gap counts as a break only if it is ≥ this × the next-largest gap. "
                         "Higher = stricter (fewer branches).")
                max_branches = st.slider(
                    "max_branches", 2, 20, 6, 1,
                    help="Safety cap on the number of branches; the data usually stops first.")
            elif threshold_mode == "recursive_jenks":
                st.caption("RecursiveJenks (TOPO Step 3): k=2 Jenks split over **all** shared 1-cells, "
                           "recurse on the upper partition while GVF > θ; τ = topmost accepted break "
                           "(≈0.99 for zoning). No split clears θ → nothing sharp.")
                jenks_theta = st.slider(
                    "jenks_theta (θ)", 0.50, 0.99, float(getattr(cfg, "JENKS_THETA_DEFAULT", 0.8)), 0.01,
                    help="GVF-gain threshold. A 2-class split of any sorted tail explains a lot of "
                         "variance, so a HIGHER θ finds fewer/higher breaks.")
            else:  # percentile
                st.caption("Flags the top tail of edges as boundaries (smooth-continuum fallback).")
                sharp_percentile = st.slider(
                    "sharp_percentile", 80.0, 99.0, float(cfg.SHARP_PERCENTILE), 1.0,
                    help="Edges above this percentile of dissimilarity are boundaries (95 → top 5%).")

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
            "threshold_mode": threshold_mode,
            "sharp_percentile": float(sharp_percentile),
            "jenks_theta": float(jenks_theta),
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


# ── Parcel-polygon map (2020 valuation / age / zoning) ──────────────────────

# Config land-use categories → (label, RGB), matching the dashboard's block
# zoning overlay (_ZONING_COLORS) so the parcel map lines up with the boundary
# / region views for comparing sharp frontiers against land use.
_PARCEL_ZONING = [
    ("residential",   "Residential",   [76, 120, 168]),
    ("commercial",    "Commercial",    [228, 87, 86]),
    ("industrial",    "Industrial",    [84, 162, 75]),
    ("mixed",         "Mixed",         [245, 133, 24]),
    ("institutional", "Institutional", [178, 121, 162]),
    ("other",         "Other",         [154, 164, 178]),
]


@st.cache_data(show_spinner="Loading 2020 parcel polygons…")
@st.cache_data(show_spinner="Loading parcel polygons…")
def _parcel_overlay_layers(geojson_mtime: float, mode: str):
    """Native mapbox FILL layers for the ~92k 2020 parcels, grouped by colour so
    the plotly Map view can show the EXACT parcels beneath the boundary/region
    traces. Geometry-only (props stripped) to keep the payload down; mapbox fill
    is one colour per layer, so value/age are quantile-binned (8 bins) and zoning
    uses the 6 config land-use categories (same scheme the boundaries use)."""
    import json as _json
    import matplotlib

    path = cfg.DERIVED_DIR / "parcels_2020.geojson"
    with open(path) as f:
        gj = _json.load(f)
    feats = gj["features"]
    geoms = [ft["geometry"] for ft in feats]
    props = [ft["properties"] for ft in feats]

    def _fc(idx):
        return {"type": "FeatureCollection",
                "features": [{"type": "Feature", "geometry": geoms[i], "properties": {}}
                             for i in idx]}

    def _layer(idx, rgb, opacity=0.55):
        return {"sourcetype": "geojson", "source": _fc(idx), "type": "fill",
                "color": f"rgb({int(rgb[0])},{int(rgb[1])},{int(rgb[2])})", "opacity": opacity}

    def _num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return np.nan

    layers = []
    if mode == "Zoning":
        groups = {}
        for i, pr in enumerate(props):
            groups.setdefault(str(pr.get("zoning_category") or "other"), []).append(i)
        for key, _label, rgb in _PARCEL_ZONING:
            idx = groups.get(key)
            if idx:
                layers.append(_layer(idx, rgb))
    else:
        is_val = (mode == "Property value")
        key = "value_total" if is_val else "age_2020"
        raw = np.array([_num(pr.get(key)) for pr in props])
        x = np.where(raw > 0, np.log10(np.where(raw > 0, raw, 1.0)), np.nan) if is_val else raw.astype(float)
        finite = np.isfinite(x)
        cmap = matplotlib.colormaps["plasma" if is_val else "viridis"]
        NB = 8
        if finite.sum():
            edges = np.unique(np.nanpercentile(x[finite], np.linspace(2, 98, NB + 1)))
            nb = max(len(edges) - 1, 1)
            bin_of = np.clip(np.digitize(x, edges) - 1, 0, nb - 1)
            for b in range(nb):
                idx = np.where(finite & (bin_of == b))[0].tolist()
                if idx:
                    r, g, bl, _ = cmap((b + 0.5) / nb)
                    layers.append(_layer(idx, (r * 255, g * 255, bl * 255)))
        na = np.where(~finite)[0].tolist()
        if na:
            layers.append(_layer(na, (205, 205, 205), opacity=0.35))
    return layers


def _gradient_css(cmap_name: str, n: int = 10) -> str:
    import matplotlib
    cm = matplotlib.colormaps[cmap_name]
    stops = [f"rgb({int(r*255)},{int(g*255)},{int(b*255)})"
             for r, g, b, _ in (cm(i / (n - 1)) for i in range(n))]
    return "linear-gradient(to right, " + ", ".join(stops) + ")"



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
    VIEWS = ["How it works", "Map", "Sharp boundaries", "Boundary strength", "Persistence", "Filtration", "Regions", "Crime map", "Zoning transitions", "Statistics & data"]
    nav_l, nav_r = st.columns([3, 1])
    with nav_l:
        view = st.radio("View", VIEWS, horizontal=True, label_visibility="collapsed")
    with nav_r:
        base_label = st.radio("Base map", list(MAP_STYLES.keys()), horizontal=True, label_visibility="collapsed")
    map_style = MAP_STYLES[base_label]
    st.divider()

    # ── View: How it works (narrated method walkthrough) ────────────────
    if view == "How it works":
        draw_walkthrough_view(paths, active_params, map_style=map_style)

    # ── View: Map (all layers on one canvas, controls in a left panel) ──
    elif view == "Map":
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
        draw_persistence_view(paths, map_style=map_style)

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

    # ── View: Zoning transitions ────────────────────────────────────────
    elif view == "Zoning transitions":
        draw_zoning_transitions(paths, active_params)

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
