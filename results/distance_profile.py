"""
results/distance_profile.py — pooled distance-from-boundary crime profile.

Aligns every sharp zoning boundary at a common origin, measures crime as a SIGNED
graph-step distance from the seam (negative = toward the higher-intensity /
commercial side, positive = toward the residential side), pools across all
boundaries, and reads the averaged crime cross-section against the land-use
gradient.

Core question: does crime peak AT the seam (0), one step OFF it (±1, and which
side), or is it flat (ambient location crime)?

FROZEN PROTOCOL (fixed before running):
  • K = 3 graph steps.
  • intensity ordering residential < mixed < commercial < industrial
    (institutional ranked with commercial, other with mixed); the higher-intensity
    side of each boundary is the NEGATIVE axis direction.
  • distance metric = graph steps over the block-adjacency graph.
  • statistic = mean crime per segment in each signed-distance band.
  Run once; report the whole profile including a flat result.

Unit = adjacency block-pair ("segment"); crime = Break-and-Enter per pair.

Outputs (results/):
  distance_profile.csv     signed_distance | group | n_segments | total_crimes | mean_crime_per_seg
  landuse_by_distance.csv  signed_distance | mean fraction of each land-use class
  distance_profile.{svg,png}  two-panel cross-section
"""

import ast
import json
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
PROC = ROOT / "data" / "processed"
DERIV = ROOT / "data" / "derived"
OUT = Path(__file__).resolve().parent

CATS = ["residential", "commercial", "industrial", "mixed", "institutional", "other"]
INTENSITY = {"residential": 0, "mixed": 1, "other": 1, "commercial": 2,
             "institutional": 2, "industrial": 3}
K = 3
CRIME_FILE = "segment_crime_counts_Equal_Break_and_Enter.csv"
MIN_BOUNDARIES = 15          # reliability floor for a transition-type profile
MIN_TOTAL_CRIMES = 20


def _canon(a, b):
    a, b = str(a), str(b)
    return (a, b) if a <= b else (b, a)


def _pair_frontage():
    """canonical pair → {block: side frontage vec (6), combined vec, dom_a, dom_b}."""
    fe = pd.read_csv(PROC / "frontage_edges.csv")
    fe["block_a"] = fe["block_a"].astype(str); fe["block_b"] = fe["block_b"].astype(str)
    w = fe["frontlen_a"].fillna(0) + fe["frontlen_b"].fillna(0)
    acc = defaultdict(lambda: {"va": np.zeros(6), "vb": np.zeros(6), "w": 0.0, "blk0": None})
    for r, wt in zip(fe.itertuples(index=False), w):
        try:
            va = np.array(ast.literal_eval(r.zoning_a), float)
            vb = np.array(ast.literal_eval(r.zoning_b), float)
        except (ValueError, SyntaxError, TypeError):
            continue
        p = _canon(r.block_a, r.block_b); wt = wt if wt > 0 else 1.0
        d = acc[p]; d["blk0"] = p[0]
        if r.block_a == p[0]:
            d["va"] += wt * va; d["vb"] += wt * vb
        else:
            d["va"] += wt * vb; d["vb"] += wt * va
        d["w"] += wt
    out = {}
    for p, d in acc.items():
        if d["w"] <= 0 or d["va"].sum() == 0 or d["vb"].sum() == 0:
            continue
        va = d["va"] / d["va"].sum(); vb = d["vb"] / d["vb"].sum()
        out[p] = {p[0]: va, p[1]: vb, "combined": (va + vb) / 2,
                  "dom0": CATS[int(np.argmax(va))], "dom1": CATS[int(np.argmax(vb))]}
    return out


def _score(vec):
    return float(sum(vec[i] * INTENSITY[CATS[i]] for i in range(6)))


def build(classified_csv="boundary_classified.csv"):
    # ── graph, crime, sharp set, frontage ──
    adj = pd.read_csv(DERIV / "block_adjacency.csv")
    G = defaultdict(set)
    for a, b in zip(adj["block_a"].astype(str), adj["block_b"].astype(str)):
        G[a].add(b); G[b].add(a)
    incident = defaultdict(set)               # block → set of canonical edge pairs
    for a in G:
        for b in G[a]:
            incident[a].add(_canon(a, b))

    cc = pd.read_csv(PROC / CRIME_FILE)
    cc["_p"] = [_canon(a, b) for a, b in zip(cc["block_a"], cc["block_b"])]
    crime = cc.groupby("_p")["crime_count"].sum().to_dict()

    bc = pd.read_csv(PROC / classified_csv)
    bc["_p"] = [_canon(a, b) for a, b in zip(bc["block_a"], bc["block_b"])]
    sharp = bc[bc["is_sharp"].astype(bool)]

    fr = _pair_frontage()

    contrib = []            # (signed_distance, crime, transition, pair, combined_vec)
    for row in sharp.itertuples(index=False):
        p = _canon(row.block_a, row.block_b)
        f = fr.get(p)
        if f is None:
            continue
        x, y = p                                   # x,y the two blocks
        # orient: higher-intensity side = A (negative), lower = B (positive)
        sx, sy = _score(f[x]), _score(f[y])
        if sx == sy:
            continue                               # no gradient to orient on
        A, B = (x, y) if sx > sy else (y, x)       # A intense (neg), B residential (pos)
        transition = " ↔ ".join(sorted((f["dom0"], f["dom1"])))

        # BFS block depths from each anchor (cap K)
        def bfs(src):
            dist = {src: 0}; q = deque([src])
            while q:
                u = q.popleft()
                if dist[u] >= K:
                    continue
                for v in G[u]:
                    if v not in dist:
                        dist[v] = dist[u] + 1; q.append(v)
            return dist
        dA, dB = bfs(A), bfs(B)

        signed_block = {}
        for blk in set(dA) | set(dB):
            da, db = dA.get(blk, 99), dB.get(blk, 99)
            if da < db and da <= K - 1:
                signed_block[blk] = -(da + 1)      # A→-1, ring→-2, -3
            elif db < da and db <= K - 1:
                signed_block[blk] = +(db + 1)      # B→+1, +2, +3

        # edges (segments) near this boundary
        near_edges = set()
        for blk in list(signed_block) + [A, B]:
            near_edges |= incident.get(blk, set())
        for e in near_edges:
            if e == p:
                sd = 0
            else:
                u, v = e
                cand = [signed_block[b] for b in (u, v) if b in signed_block]
                if not cand:
                    continue
                # opposite-sign straddle (a different seam) → skip
                if len(cand) == 2 and cand[0] == -cand[1]:
                    continue
                sd = min(cand, key=abs)
            if abs(sd) > K:
                continue
            ef = fr.get(e)
            comb = ef["combined"] if ef else None
            contrib.append((sd, float(crime.get(e, 0.0)), transition, e, comb))

    cdf = pd.DataFrame(contrib, columns=["sd", "crime", "transition", "pair", "combined"])
    return cdf


def _profile(sub):
    g = (sub.groupby("sd")
         .agg(n_segments=("crime", "size"), total_crimes=("crime", "sum"))
         .reset_index())
    g["mean_crime_per_seg"] = (g["total_crimes"] / g["n_segments"]).round(4)
    g["total_crimes"] = g["total_crimes"].astype(int)
    return g.sort_values("sd")


def main(classified_csv="boundary_classified.csv", suffix="", title_tag=""):
    cdf = build(classified_csv)
    print(f"{len(cdf):,} (segment, boundary) contributions across {cdf.pair.nunique():,} "
          f"distinct segments\n")

    # ── overall profile ──
    overall = _profile(cdf).assign(group="overall")
    print("── OVERALL distance profile (B&E) ──")
    print(overall[["sd", "n_segments", "total_crimes", "mean_crime_per_seg"]].to_string(index=False))

    # ── per reliable transition type ──
    profiles = [overall]
    reliab = []
    for t, sub in cdf.groupby("transition"):
        nb = sub[sub.sd == 0].pair.nunique()          # #boundaries of this type
        if nb >= MIN_BOUNDARIES and sub.crime.sum() >= MIN_TOTAL_CRIMES:
            reliab.append(t)
            profiles.append(_profile(sub).assign(group=t))
    print(f"\nreliable transition types (≥{MIN_BOUNDARIES} boundaries, ≥{MIN_TOTAL_CRIMES} crimes): {reliab}")
    for t in reliab:
        print(f"\n── {t} ──")
        print(profiles[[p['group'].iloc[0] for p in profiles].index(t)]
              [["sd", "n_segments", "total_crimes", "mean_crime_per_seg"]].to_string(index=False))

    prof = pd.concat(profiles, ignore_index=True)[
        ["group", "sd", "n_segments", "total_crimes", "mean_crime_per_seg"]]
    prof.to_csv(OUT / f"distance_profile{suffix}.csv", index=False)

    # ── land-use by distance (overall) ──
    lu_rows = []
    for sd, sub in cdf.dropna(subset=["combined"]).groupby("sd"):
        m = np.mean(np.vstack(sub["combined"].to_numpy()), axis=0)
        lu_rows.append({"sd": sd, **{CATS[i]: round(float(m[i]), 4) for i in range(6)}})
    lu = pd.DataFrame(lu_rows).sort_values("sd")
    lu.to_csv(OUT / f"landuse_by_distance{suffix}.csv", index=False)
    print("\n── land-use composition by distance ──")
    print(lu.to_string(index=False))

    _figure(prof, lu, reliab, suffix, title_tag)
    return prof, lu


def _figure(prof, lu, reliab, suffix="", title_tag=""):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ZCOL = {"residential": "#4c78a8", "commercial": "#e45756", "industrial": "#54a24b",
            "mixed": "#f58518", "institutional": "#b279a2", "other": "#9aa4b2"}
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(8, 6.4), height_ratios=[2.2, 1],
                                   sharex=True, gridspec_kw={"hspace": 0.08})

    ov = prof[prof.group == "overall"].sort_values("sd")
    ax1.axvline(0, color="#bbb", lw=1, zorder=0)
    ax1.plot(ov.sd, ov.mean_crime_per_seg, "-o", color="#1f2530", lw=2.4,
             label="all sharp boundaries", zorder=3)
    for _, r in ov.iterrows():
        ax1.annotate(f"n={int(r.n_segments)}", (r.sd, r.mean_crime_per_seg),
                     textcoords="offset points", xytext=(0, 7), ha="center", fontsize=7, color="#666")
    cm = "commercial ↔ mixed"
    if cm in reliab:
        sub = prof[prof.group == cm].sort_values("sd")
        ax1.plot(sub.sd, sub.mean_crime_per_seg, "--s", color="#e45756", lw=2,
                 label="commercial ↔ mixed", zorder=2)
    ax1.set_ylabel("Break-and-Enter per segment")
    ax1.set_title(f"Pooled crime cross-section around sharp zoning boundaries{title_tag}", fontsize=11, fontweight="bold")
    ax1.legend(fontsize=9, frameon=False, loc="center right")
    ax1.text(0.01, 0.02, "← commercial / intense side", transform=ax1.transAxes,
             ha="left", va="bottom", fontsize=8, color="#e45756")
    ax1.text(0.99, 0.02, "residential side →", transform=ax1.transAxes,
             ha="right", va="bottom", fontsize=8, color="#4c78a8")

    # bottom: stacked land-use composition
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


if __name__ == "__main__":
    main()
