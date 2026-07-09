"""
results/recursive_jenks_compare.py — RecursiveJenks (TOPO Step 3) vs MaximumBreaks.

Runs the additive RecursiveJenks break selector on S = all shared 1-cells sorted
by d, reports it alongside the MaximumBreaks diagnostic (the existing largest-gap
logic), states agreement/divergence per the note's rule, then re-classifies the
sharp edges at the RecursiveJenks cut and regenerates the sharp-boundary map, the
distance-decay crime profile, and the transition-type crime bar chart with a
_rjenks suffix — comparing to the current τ=0.837 outputs.

Does not touch the value/distance assignment or the existing threshold code, and
does not re-tune θ. Reports whatever RecursiveJenks finds.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent
PROC = ROOT / "data" / "processed"
DERIV = ROOT / "data" / "derived"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(OUT))

from pipeline import recursive_jenks as rj          # noqa: E402

THETA = 0.8                 # exposed parameter; NOT re-tuned to force a break
CUR_TAU = 0.837             # current pipeline cut (single_gap on MST merges)
MATCH_TOL = 0.01            # |Δd| under which an RJ break and an MB gap agree


def _canon(a, b):
    a, b = str(a), str(b)
    return (a, b) if a <= b else (b, a)


# ── 1. Report: RecursiveJenks + MaximumBreaks + agreement ────────────────────
def report():
    bn = pd.read_csv(PROC / "boundary_network.csv")
    S = bn["boundary_strength"].to_numpy(float)
    print(f"S = {len(S):,} shared 1-cells (zoning). d: min {S.min():.3f} "
          f"median {np.median(S):.3f} max {S.max():.3f}; {100*(S==0).mean():.1f}% are 0.\n")

    rec = rj.recursive_jenks(S, theta=THETA)
    print(f"=== RecursiveJenks (θ = {THETA}) — k=2 Jenks split, recurse on upper partition ===")
    for r in rec:
        tag = "PASS (> θ) → recurse up" if r["passes"] else "STOP (≤ θ): no genuine gap"
        print(f"  level {r['level']}: break d = {r['break_value']:.4f}   "
              f"GVF = {r['gvf']:.4f}  vs θ={THETA}  → {tag}   (n={r['n']}, upper={r['n_upper']})")
    acc = rj.accepted_breaks(rec)
    if acc:
        print(f"  accepted breaks (low→high): {[round(b, 4) for b in acc]}")
        tau = max(acc)
        print(f"  τ_rjenks = topmost accepted break = {tau:.4f}  (sharpest-branch opening)\n")
    else:
        tau = None
        print("  NO break above θ — RecursiveJenks reports no genuine discontinuity.\n")

    mb = rj.maximum_breaks(S, 5)
    print("=== MaximumBreaks diagnostic — top-5 raw gaps in S (with d-positions) ===")
    for g in mb:
        print(f"  gap #{g['gap_rank']}: Δd = {g['gap']:.4f}  sits between d={g['d_lo']:.4f} "
              f"and d={g['d_hi']:.4f}  (midpoint {g['d_mid']:.4f})")
    print(f"\n  (current pipeline cut τ = {CUR_TAU} comes from single_gap on the MST merge "
          f"heights — MaximumBreaks gap #3 here at d≈{mb[2]['d_mid']:.3f} is its all-edge analog.)\n")

    # agreement / divergence per the note
    mb_mids = [g["d_mid"] for g in mb]
    print("=== Agreement / divergence (note's rule) ===")
    for b in acc:
        near = min(mb_mids, key=lambda m: abs(m - b))
        if abs(near - b) <= MATCH_TOL:
            print(f"  RJ break {b:.4f}  ≈  MaximumBreaks gap at {near:.4f}  → AGREE "
                  f"(genuine topological discontinuity)")
        else:
            print(f"  RJ break {b:.4f}  has no MB gap within {MATCH_TOL}  → DIVERGE "
                  f"(gradual ramp; break placement arbitrary)")
    return S, rec, acc, mb, tau


# ── 2. Re-classify sharp edges at the RecursiveJenks cut ─────────────────────
def write_classified(tau):
    bc = pd.read_csv(PROC / "boundary_classified.csv").copy()
    bc["is_sharp"] = bc["boundary_strength"] >= tau
    bc["threshold"] = tau
    path = PROC / "boundary_classified_rjenks.csv"
    bc.to_csv(path, index=False)
    return int(bc["is_sharp"].sum()), path.name


# ── 3a. Sharp-boundary map ───────────────────────────────────────────────────
def sharp_map(classified_csv, out_stem, title):
    bc = pd.read_csv(PROC / classified_csv)
    sharp = {_canon(a, b) for a, b, s in zip(bc.block_a, bc.block_b, bc.is_sharp) if s}
    ssm = pd.read_csv(DERIV / "street_segments_mapped.csv")
    base, hot = [], []
    for r in ssm.itertuples(index=False):
        seg = [(r.lon1, r.lat1), (r.lon2, r.lat2)]
        (hot if _canon(r.block_a, r.block_b) in sharp else base).append(seg)
    fig, ax = plt.subplots(figsize=(8, 8))
    ax.add_collection(LineCollection(base, colors="#d9dde3", linewidths=0.35, zorder=1))
    ax.add_collection(LineCollection(hot, colors="#d62728", linewidths=1.5, zorder=2))
    ax.autoscale(); ax.set_aspect(1.4); ax.axis("off")
    ax.set_title(title, fontsize=12, fontweight="bold")
    for ext in ("png", "svg"):
        fig.savefig(OUT / f"{out_stem}.{ext}", dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return len(hot)


# ── 3b. Transition-type crime bar chart ──────────────────────────────────────
def transitions_bar(classified_csv, suffix, title):
    from pipeline import zoning_transitions as zt
    df = zt.run(classified_csv=classified_csv, out_csv=PROC / f"zoning_transitions{suffix}.csv")
    rel = df[df["reliable"]].sort_values("crime_per_segment")
    fig, ax = plt.subplots(figsize=(8, 4.2))
    ax.barh(rel["transition"], rel["crime_per_segment"], color="#d62728")
    for y, (n, c, r) in enumerate(zip(rel["n_segments"], rel["crimes"], rel["crime_per_segment"])):
        ax.text(r, y, f" {int(n)} segs · {int(c)} crimes", va="center", fontsize=8, color="#333")
    ax.set_xlabel("Break-and-Enter per segment"); ax.set_title(title, fontsize=11, fontweight="bold")
    fig.savefig(OUT / f"zoning_transitions{suffix}.png", dpi=200, bbox_inches="tight", facecolor="white")
    fig.savefig(OUT / f"zoning_transitions{suffix}.svg", bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return df


def main():
    S, rec, acc, mb, tau = report()
    if tau is None:
        print("No RecursiveJenks break → nothing to wire. Done.")
        return

    n_sharp, cls = write_classified(tau)
    n_cur = int((S >= CUR_TAU).sum())
    inter = int(((S >= tau) & (S >= CUR_TAU)).sum())
    print(f"\n=== Sharp set: RecursiveJenks (τ={tau:.4f}) vs current (τ={CUR_TAU}) ===")
    print(f"  sharp@rjenks = {n_sharp} · sharp@0.837 = {n_cur} · shared = {inter} · "
          f"demoted to gradual = {n_cur - inter} · added = {n_sharp - inter}")

    print("\n=== Regenerating _rjenks figures ===")
    import importlib
    dp = importlib.import_module("distance_profile")
    # current (0.837) baseline figures already exist as distance_profile.* / zoning_transitions.csv
    sharp_map("boundary_classified.csv", "sharp_boundary_map",
              f"Sharp zoning boundaries — current cut (τ=0.837, n={n_cur})")
    sharp_map(cls, "sharp_boundary_map_rjenks",
              f"Sharp zoning boundaries — RecursiveJenks (τ={tau:.3f}, n={n_sharp})")
    transitions_bar("boundary_classified.csv", "", "Crime by transition — current cut (τ=0.837)")
    tr_rj = transitions_bar(cls, "_rjenks", f"Crime by transition — RecursiveJenks (τ={tau:.3f})")
    dp.main(classified_csv=cls, suffix="_rjenks", title_tag=f"  (RecursiveJenks τ={tau:.3f})")

    print("\nWrote: sharp_boundary_map_rjenks.{png,svg}, zoning_transitions_rjenks.{png,svg}, "
          "distance_profile_rjenks.{png,svg,csv}, landuse_by_distance_rjenks.csv, "
          "boundary_classified_rjenks.csv")
    print("\nTop transition (rjenks):")
    print(tr_rj[tr_rj["reliable"]].sort_values("crime_per_segment", ascending=False)
          .head(3)[["transition", "n_segments", "crime_per_segment"]].to_string(index=False))


if __name__ == "__main__":
    main()
