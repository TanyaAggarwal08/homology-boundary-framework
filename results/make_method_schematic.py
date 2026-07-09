"""
results/make_method_schematic.py — one clean method-flow figure for the paper.

Renders the frontage-based boundary pipeline as a single left-to-right schematic:
    parcels → frontage assignment → per-street dissimilarity → block graph
    → H0 forest filtration → sharp/bypassable/interior classification → crime

Outputs (vector + raster) into results/:
    method_schematic.pdf   (vector — use this in the paper)
    method_schematic.svg
    method_schematic.png   (300 dpi preview)

Run:  /opt/anaconda3/bin/python results/make_method_schematic.py
"""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

OUT = Path(__file__).resolve().parent

# palette
INK   = "#1f2530"
MUTED = "#5b6472"
EDGE  = "#c2c9d6"
FILL  = "#f4f6fa"
HEAD  = "#2b6cb0"          # stage header accent
WALL  = "#d62728"         # regional wall
BYP   = "#ff7f0e"         # bypassable
INT   = "#4a7fb5"         # interior

# (title, detail lines, header-accent)
STAGES = [
    ("1 · Parcels (2020)",
     ["2020 tax roll ⋈ parcel", "polygons  (LAND_COORD)", "value · age · zoning /parcel"], HEAD),
    ("2 · Frontage assignment",
     ["parcels facing each street", "length-weighted per side", "corner lot → two frontages"], HEAD),
    ("3 · Per-street dissimilarity",
     [r"value/age: $|x_A-x_B|/\max$", r"zoning: $\frac{1}{2}\sum_c|z_c^A-z_c^B|$", r"$d_{all}=$ mean$(d_v,d_a,d_z)$"], HEAD),
    ("4 · Block graph",
     ["blocks = nodes", "shared street = edge", r"edge weight $= d\in[0,1]$"], HEAD),
    ("5 · H0 forest filtration",
     ["Kruskal MST over $d$", "single largest gap", r"$\Rightarrow\ \tau$ (parameter-free)"], HEAD),
    ("6 · Classification  (at $\\tau$)",
     ["sharp $d\\geq\\tau$:", "  walls · bypassable", "interior $d<\\tau$"], HEAD),
    ("7 · Crime",
     ["B&E per segment", "by land-use transition", "regionless test"], HEAD),
]

N = len(STAGES)
BW, BH = 2.55, 2.15          # box width / height
GAP = 0.72                    # gap between boxes
x0 = 0.35
fig_w = x0 * 2 + N * BW + (N - 1) * GAP
fig_h = 3.5

fig, ax = plt.subplots(figsize=(fig_w, fig_h))
ax.set_xlim(0, fig_w); ax.set_ylim(0, fig_h); ax.axis("off")
y = fig_h / 2 - BH / 2

def box(x, title, lines, accent):
    ax.add_patch(FancyBboxPatch((x, y), BW, BH,
                 boxstyle="round,pad=0.02,rounding_size=0.10",
                 linewidth=1.1, edgecolor=EDGE, facecolor=FILL, zorder=2))
    # header bar
    ax.add_patch(FancyBboxPatch((x, y + BH - 0.5), BW, 0.5,
                 boxstyle="round,pad=0.02,rounding_size=0.10",
                 linewidth=0, facecolor=accent, alpha=0.14, zorder=3))
    ax.text(x + BW / 2, y + BH - 0.25, title, ha="center", va="center",
            fontsize=9.3, fontweight="bold", color=INK, zorder=4)
    for i, ln in enumerate(lines):
        ax.text(x + BW / 2, y + BH - 0.85 - i * 0.42, ln, ha="center", va="center",
                fontsize=8.1, color=MUTED, zorder=4)

xs = [x0 + k * (BW + GAP) for k in range(N)]
for x, (t, ls, a) in zip(xs, STAGES):
    box(x, t, ls, a)

# arrows between boxes
for k in range(N - 1):
    a = FancyArrowPatch((xs[k] + BW, y + BH / 2), (xs[k + 1], y + BH / 2),
                        arrowstyle="-|>", mutation_scale=13, linewidth=1.4,
                        color=MUTED, zorder=1)
    ax.add_patch(a)

# colour chips under the classification box (stage 6)
cx = xs[5] + BW / 2
chip_y = y - 0.28
for dx, col, lab in [(-0.78, WALL, "wall"), (0.0, BYP, "bypass"), (0.78, INT, "interior")]:
    ax.add_patch(plt.Rectangle((cx + dx - 0.12, chip_y - 0.06), 0.24, 0.12,
                 color=col, zorder=4))
    ax.text(cx + dx, chip_y - 0.28, lab, ha="center", va="center", fontsize=7.2, color=MUTED)

ax.text(x0, fig_h - 0.28, "Frontage-based boundary pipeline  ·  Vancouver 2020",
        ha="left", va="center", fontsize=11, fontweight="bold", color=INK)

fig.tight_layout(pad=0.4)
for ext in ("pdf", "svg", "png"):
    fig.savefig(OUT / f"method_schematic.{ext}", dpi=300, bbox_inches="tight")
print("wrote", ", ".join(f"method_schematic.{e}" for e in ("pdf", "svg", "png")), "to", OUT)
