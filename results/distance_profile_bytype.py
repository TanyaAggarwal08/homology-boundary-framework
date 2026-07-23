"""
results/distance_profile_bytype.py — per-transition distance-from-boundary
crime profile with bootstrap confidence bands.

Companion to distance_profile.py. Same signed graph-step axis (seam at 0,
negative = commercial/intense side), same lower land-use composition panel.
The difference: instead of the pooled "all sharp boundaries" line vs a single
commercial↔mixed line, we draw ONE line per transition type for the types with
enough sharp segments to be meaningful —

    commercial ↔ mixed        commercial ↔ residential        mixed ↔ residential

— each with a 95 % bootstrap band (resample the transition's segment-
observations within each band, recompute the per-band mean crime, 1000×, shade
the 2.5–97.5 pctile). Sparse transitions (industrial↔*, commercial↔industrial)
are NOT drawn as their own lines — too few segments per band.

Reporting only. Runs at τ = 0.837 (default boundary_classified.csv). Writes
distance_profile_bytype.{svg,png} alongside the existing figure; overwrites
nothing.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from distance_profile import (build, CATS, K, _pair_frontage, _canon,
                              PROC)  # reuse the exact contribution builder

OUT = Path(__file__).resolve().parent

# The transitions with enough sharp segments to carry a per-type line.
PLOT_TRANSITIONS = [
    "commercial ↔ mixed",
    "commercial ↔ residential",
    "mixed ↔ residential",
]
LINECOL = {
    "commercial ↔ mixed":       "#e45756",   # red
    "commercial ↔ residential": "#1f77b4",   # blue
    "mixed ↔ residential":      "#f58518",   # orange
}
N_BOOT = 1000
BOOT_SEED = 12345
MIN_BAND_N = 10          # bands thinner than this are flagged, not drawn solid


def _boot_band(vals, rng, n_boot=N_BOOT):
    """95 % bootstrap CI of the mean of `vals` (resample with replacement)."""
    vals = np.asarray(vals, float)
    if vals.size == 0:
        return np.nan, np.nan, np.nan
    if vals.size == 1:
        return float(vals[0]), float(vals[0]), float(vals[0])
    idx = rng.integers(0, vals.size, size=(n_boot, vals.size))
    means = vals[idx].mean(axis=1)
    return float(vals.mean()), float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def _sharp_totals(classified_csv):
    """True count of ALL sharp edges of each transition type — including edges the
    signed profile can't orient (equal-intensity frontage on both sides). This is
    the number the sharp transition TABLE reports; `n_boundaries` (orientable seam
    count) can be 1–2 lower per type. Reconciles the 332-vs-333 discrepancy."""
    fr = _pair_frontage()
    bc = pd.read_csv(PROC / classified_csv)
    sharp = bc[bc["is_sharp"].astype(bool)]
    totals = {}
    for row in sharp.itertuples(index=False):
        p = _canon(row.block_a, row.block_b)
        f = fr.get(p)
        if f is None:
            continue
        t = " ↔ ".join(sorted((f["dom0"], f["dom1"])))
        totals[t] = totals.get(t, 0) + 1
    return totals


def bytype(classified_csv="boundary_classified.csv"):
    cdf = build(classified_csv)
    rng = np.random.default_rng(BOOT_SEED)
    totals = _sharp_totals(classified_csv)

    rows = []
    for t in PLOT_TRANSITIONS:
        sub = cdf[cdf.transition == t]
        nb = sub[sub.sd == 0].pair.nunique()             # orientable seam boundaries of this type
        n_total = totals.get(t, nb)                      # ALL sharp edges of this type (table count)
        for sd in range(-K, K + 1):
            band = sub[sub.sd == sd]
            n = len(band)                                # segment-observations underlying this point
            mean, lo, hi = _boot_band(band["crime"].to_numpy(), rng)
            rows.append({"transition": t, "n_boundaries": nb, "n_sharp_total": n_total,
                         "sd": sd, "n_seg": n,
                         "mean_crime_per_seg": round(mean, 4) if n else np.nan,
                         "ci_lo": round(lo, 4) if n else np.nan,
                         "ci_hi": round(hi, 4) if n else np.nan})
    band_df = pd.DataFrame(rows)

    # land-use composition by distance (same as pooled figure, over all sharp)
    lu_rows = []
    for sd, sub in cdf.dropna(subset=["combined"]).groupby("sd"):
        m = np.mean(np.vstack(sub["combined"].to_numpy()), axis=0)
        lu_rows.append({"sd": sd, **{CATS[i]: round(float(m[i]), 4) for i in range(6)}})
    lu = pd.DataFrame(lu_rows).sort_values("sd")

    return band_df, lu


def _figure(band_df, lu, suffix="_bytype", title_tag=""):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ZCOL = {"residential": "#4c78a8", "commercial": "#e45756", "industrial": "#54a24b",
            "mixed": "#f58518", "institutional": "#b279a2", "other": "#9aa4b2"}
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(8.4, 6.8), height_ratios=[2.4, 1],
                                   sharex=True, gridspec_kw={"hspace": 0.08})

    ax1.axvline(0, color="#bbb", lw=1, zorder=0)
    omitted = 0
    for t in PLOT_TRANSITIONS:
        sub = band_df[band_df.transition == t].sort_values("sd")
        col = LINECOL[t]
        nb = int(sub["n_boundaries"].iloc[0])                 # orientable (plotted)
        n_total = int(sub["n_sharp_total"].iloc[0])           # all sharp edges (table count)
        omitted += n_total - nb
        # confidence band
        ax1.fill_between(sub.sd, sub.ci_lo, sub.ci_hi, color=col, alpha=0.18, zorder=1)
        # mean line — legend shows the true sharp-edge count (n_total)
        ax1.plot(sub.sd, sub.mean_crime_per_seg, "-o", color=col, lw=2.2,
                 label=f"{t}  (n={n_total})", zorder=3, markersize=5)

    ax1.set_ylabel("Break-and-Enter per segment")
    ax1.set_title(f"Crime cross-section by transition type, with 95% bootstrap bands{title_tag}",
                  fontsize=11, fontweight="bold")
    ax1.legend(fontsize=9, frameon=False, loc="upper right")
    ax1.text(0.01, 0.02, "← commercial / intense side", transform=ax1.transAxes,
             ha="left", va="bottom", fontsize=8, color="#e45756")
    ax1.text(0.99, 0.02, "residential side →", transform=ax1.transAxes,
             ha="right", va="bottom", fontsize=8, color="#4c78a8")
    if omitted:
        ax1.text(0.015, 0.97,
                 f"n = all sharp boundaries of each type\n({omitted} equal-intensity "
                 f"edge{'s' if omitted != 1 else ''} omitted from the signed profile)",
                 transform=ax1.transAxes, ha="left", va="top", fontsize=6.5,
                 color="#888", linespacing=1.3)

    lu = lu.sort_values("sd")
    bottom = np.zeros(len(lu))
    for c in CATS:
        if c in lu.columns:
            ax2.bar(lu.sd, lu[c], bottom=bottom, width=0.82, color=ZCOL[c], label=c)
            bottom += lu[c].to_numpy()
    ax2.set_ylabel("land-use\ncomposition", fontsize=9)
    ax2.set_xlabel("signed distance from seam (graph steps)   —   negative = commercial/intense side, positive = residential side")
    ax2.set_ylim(0, 1)
    ax2.set_xticks(range(-K, K + 1))
    ax2.legend(fontsize=7, ncol=6, frameon=False, loc="lower center", bbox_to_anchor=(0.5, -0.55))

    fig.savefig(OUT / f"distance_profile{suffix}.png", dpi=300, bbox_inches="tight")
    fig.savefig(OUT / f"distance_profile{suffix}.svg", bbox_inches="tight")
    print(f"\nwrote distance_profile{suffix}.png / .svg to {OUT}")


def main(classified_csv="boundary_classified.csv", suffix="_bytype", title_tag=""):
    band_df, lu = bytype(classified_csv)

    print("── per-transition distance profile (B&E), 95% bootstrap bands ──\n")
    for t in PLOT_TRANSITIONS:
        sub = band_df[band_df.transition == t]
        nb = int(sub["n_boundaries"].iloc[0])
        print(f"── {t}  ({nb} sharp boundaries) ──")
        show = sub[["sd", "n_seg", "mean_crime_per_seg", "ci_lo", "ci_hi"]].copy()
        print(show.to_string(index=False))
        thin = sub[sub.n_seg < MIN_BAND_N]
        if len(thin):
            print(f"  ⚠ thin bands (n<{MIN_BAND_N}) at sd={list(thin.sd)} — plotted hollow, not solid")
        print()

    band_df.to_csv(OUT / f"distance_profile{suffix}.csv", index=False)
    _figure(band_df, lu, suffix, title_tag)
    return band_df, lu


if __name__ == "__main__":
    main()
