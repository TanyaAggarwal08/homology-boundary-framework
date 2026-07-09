# Results

Running log of analysis findings. Anything computed but **not fully shown on the
dashboard** is written here so the result isn't lost. Newest first.

**Figures** (in `results/`):
- `distance_profile.{svg,png}` — pooled crime cross-section around sharp boundaries
  (see the 2026-07-08 distance-profile entry). Regenerate: `python results/distance_profile.py`.
- `method_schematic.{pdf,svg,png}` — the pipeline/method flow diagram for the
  paper (parcels → frontage → per-street dissimilarity → block graph → H0
  filtration → sharp/bypassable/interior → crime). Regenerate with
  `python results/make_method_schematic.py`.

**Formulas in use.** Per-street dissimilarity, all ∈ [0, 1]:
- value / age (scalar): `d = |x_A − x_B| / max(x_A, x_B)`
- zoning (composition, total-variation): `d_zoning = ½ · Σ_c |z_c(A) − z_c(B)|`,
  where `z_c` = length-weighted frontage share of land-use category `c` per side.
- combined: `d_all = mean(d_value, d_age, d_zoning)`.
- sharp threshold τ: midpoint of the single largest gap in the MST merge heights
  (parameter-free); sharp = `d ≥ τ`.

---

## 2026-07-08 — RecursiveJenks break selector (TOPO Step 3) vs MaximumBreaks

**What.** Added RecursiveJenks (Brantingham TOPO note V2, Step 3) as an *additive*
break selector, run alongside the existing largest-gap logic (relabelled
**MaximumBreaks**). Existing threshold code untouched. Modules:
`pipeline/recursive_jenks.py`, `results/recursive_jenks_compare.py`. θ exposed,
default **0.8**, not re-tuned.

**RecursiveJenks** on S = all 9,102 shared 1-cells sorted by d (zoning). k=2 Jenks
split → GVF gain vs θ → recurse on the UPPER partition:

| level | break d | GVF | vs θ=0.8 |
|---|---:|---:|---|
| 1 | 0.4237 | 0.887 | pass |
| 2 | 0.7668 | 0.923 | pass |
| 3 | 0.9176 | 0.897 | pass |
| 4 | 0.9695 | 0.920 | pass |
| 5 | 0.9897 | 0.997 | pass |

Every level clears θ=0.8 (a 2-class split of any sorted tail explains >0.8 of its
variance even on a smooth ramp — GVF alone rarely falls below 0.8), so recursion
runs up to the near-1.0 cluster. **τ_rjenks = topmost break = 0.9897** (the d≈1.0
"perfectly-disjoint frontage" cliff).

**MaximumBreaks** (top-5 raw gaps in S, with d-positions): #1 Δd=0.021 @ d=0.990 ·
#2 Δd=0.015 @ d=0.970 · #3 Δd=0.014 @ **d=0.832** · #4 @ 0.868 · #5 @ 0.794.
(The current pipeline τ=0.837 is the MST-merge single_gap; its all-edge analog is
MaximumBreaks gap #3 at d≈0.832.)

**Agreement / divergence (note's rule).** The two **highest** RJ breaks agree
*exactly* with MaximumBreaks: 0.9897 (gap#1) and 0.9695 (gap#2) → **genuine
topological discontinuities** at the d≈1.0 / d≈0.97 clusters. The three lower RJ
breaks (0.42, 0.77, 0.92) have **no** matching raw gap → **divergence**: the mid
band is a gradual ramp where break placement is arbitrary (MaximumBreaks imposing
structure not in the variance). This matches the substance: zoning is a smooth
field with a real cliff only where frontages are perfectly disjoint.

**Downstream (wired at τ_rjenks=0.990, `_rjenks` figures).** The sharp set barely
moves: **696 sharp @0.990 vs 734 @0.837, a strict subset — only 38 edges demoted,
0 added.** So the crime findings are unchanged:
- distance profile: commercial↔mixed keeps its asymmetric plateau→decay
  (seam 1.45 vs 1.55; +3 1.14 vs 1.19); overall near-flat. Shape identical.
- transition ranking unchanged: commercial↔mixed top (1.45/seg vs 1.55), then
  industrial↔mixed, commercial↔residential, …
- sharp-boundary map: same linear/dangling boundaries.

**One-paragraph note.** RecursiveJenks (θ=0.8) and MaximumBreaks **agree on the
sharpest cut** (d≈0.99), and picking that stricter cut instead of the current
τ=0.837 changes the sharp-edge set by only 5% (38 of 734 edges, all demotions)
and moves no crime finding — commercial↔mixed remains the crime-carrying seam and
the distance-decay shape is preserved. The methods **diverge only in the mid-d
ramp**, confirming there is no genuine discontinuity there to disagree about. Net:
the results are **robust to the break-selection method**; the τ choice in the
0.83–0.99 range is immaterial because zoning dissimilarity is bimodal (a wall of
d≈1.0 edges, everything else gradual).

**Outputs.** `pipeline/recursive_jenks.py`, `results/recursive_jenks_compare.py`;
`data/processed/boundary_classified_rjenks.csv`; `results/`:
`distance_profile_rjenks.{png,svg,csv}`, `zoning_transitions_rjenks.{png,svg}`,
`sharp_boundary_map{,_rjenks}.{png,svg}`, `landuse_by_distance_rjenks.csv`.

---

## 2026-07-08 — Pooled distance-from-boundary crime profile

**Question.** Not "crime ON the seam vs interior" but "how crime is distributed
AROUND the seam." Align all sharp zoning boundaries at a common origin, measure
B&E as a SIGNED graph-step distance (negative = toward the higher-intensity /
commercial side, positive = toward residential), pool across all boundaries →
one averaged cross-section. Does crime peak at the seam (0), one step off (±1,
which side), or is it flat (ambient)?

**Frozen protocol.** K = 3 graph steps; intensity order residential < mixed <
commercial < industrial (institutional≈commercial, other≈mixed) sets the
orientation (higher-intensity side = negative); statistic = mean B&E per segment
(= adjacency block-pair) per signed-distance band. Reliability floor for a
per-transition profile: ≥15 boundaries and ≥20 crimes. Reproduce:
`python results/distance_profile.py`. Outputs: `distance_profile.csv`,
`landuse_by_distance.csv`, `distance_profile.{svg,png}`.

**Result (mean B&E per segment by signed distance):**

| sd | overall | commercial↔mixed | commercial↔residential | mixed↔residential |
|---:|---:|---:|---:|---:|
| −3 | 0.55 | 1.39 | 0.45 | 0.37 |
| −2 | 0.62 | 1.52 | 0.63 | 0.40 |
| −1 | **0.65** | 1.52 | **0.68** | 0.43 |
|  0 | 0.62 | **1.55** | 0.42 | 0.36 |
| +1 | 0.64 | 1.36 | 0.52 | 0.37 |
| +2 | 0.61 | 1.21 | 0.47 | 0.37 |
| +3 | 0.58 | 1.19 | 0.44 | 0.35 |

(negative = commercial/intense side, positive = residential side.)

**Plain reading.**
- **Overall: near-flat** (0.55–0.65, ~15% swing) with only a faint rise toward
  the seam on the intense side (peak 0.65 at −1). Pooling *all* types washes out
  structure because the dominant type is flat (below).
- **commercial↔mixed (primary): a real, ASYMMETRIC signature — not flat.** Crime
  is an elevated plateau on the commercial side and at the seam (−2..0 ≈
  1.52–1.55) and then **decays monotonically into the mixed side** (+1 1.36 → +3
  1.19). Crime sits on the seam and the commercial side and tapers off toward the
  less-intense side. Peak at 0, but really a commercial-side plateau.
- **commercial↔residential: peak ONE STEP OFF (−1 = 0.68) on the commercial
  side**, with a dip at the seam itself (0 = 0.42, n=118 so noisier) and decay
  into residential — the "pools near, not on, the boundary" signature.
- **mixed↔residential (47% of all sharp boundaries): FLAT** (0.35–0.43 every
  band) — no boundary organisation, pure ambient location crime. This flatness is
  the clean confound test, and it is what drags the overall curve flat.
- **Land-use coincidence:** the seam and −1 bands are exactly where mixed+
  commercial frontage peaks (`landuse_by_distance.csv`: sd=0 → 34% mixed / 19%
  commercial; ±3 → ~70% residential). The commercial↔mixed crime elevation tracks
  that land-use hump; the decay into the positive side tracks the handover to
  residential.

**Bottom line.** Once you separate transition types, crime *is* boundary-
organised for the commercial-facing seams: it plateaus on the commercial/intense
side and decays into the residential side (an asymmetric edge gradient), while
residential↔mixed seams are flat (ambient). Read the SHAPE not the height — the
absolute level differences (commercial ~1.5 vs residential ~0.4) are location;
the flat-vs-decaying *shape* is what location alone cannot produce.

**Caveats.** (3) A graph step ≈ 110 m median (p90 215 m), but 4.5% of segments
>250 m and max ~1 km — superblocks stretch some steps; distance axis is
approximate. (5) Crime is hundred-block masked, so K=3 whole-segment bands are
the right resolution — not over-refined. Seam band (sd=0) has small n for some
types (e.g. 118 for commercial↔residential) → its dip is noisy.

**Where it lives.** Not on the dashboard. Script + figure in `results/`.

---

## 2026-07-08 — Segments with vs without crime: sharp boundaries vs interior

**Question.** Of the sharp-boundary segments and the interior segments, how many
carry at least one Break-and-Enter vs none?

**Method.** Segments = adjacent block pairs (`boundary_network`). Classified at the
run's τ (zoning, τ = 0.837): sharp = walls + bypassable (`d ≥ τ`), interior =
gentle (`d < τ`). Count segments with `crime_count > 0` vs `= 0` (B&E, Equal run).

**Result:**

| group | segments | with crime | no crime | % with crime |
|---|---|---|---|---|
| **Sharp boundaries** | 623 | 195 | 428 | 31 % |
| — regional walls | 121 | (subset) | — | — |
| — bypassable | 502 | (subset) | — | — |
| **Interior (gentle)** | 8,033 | 2,056 | 5,977 | 26 % |
| **Total** | 8,656 | 2,251 | 6,405 | 26 % |

**Finding.** Most segments carry **no** B&E at all — 428 of 623 sharp (69 %) and
5,977 of 8,033 interior (74 %) are crime-free. Sharp boundaries are only slightly
more likely to have any crime than interiors (31 % vs 26 %), consistent with the
earlier result that the raw sharp/interior gap is a modest, largely locational
effect rather than a strong edge effect.

**Where it lives.** Dashboard **Map tab → "Boundary × crime" panel** (top of the
map): a metrics row (Sharp / Interior segments with crime + "with none · % have
crime") and `with crime` / `no crime` columns in the breakdown table. Follows the
sidebar crime type and the run's τ.

---

## 2026-07-07 — Theft of Vehicle by land-use transition (same sharp boundaries)

**Question.** Same transition analysis as the B&E entry below, but for a
different crime — **Theft of Vehicle** — to see whether a different crime type
concentrates on different land-use transitions.

**Method.** Identical to the B&E entry (sharp zoning edges, frontage-based
transition labels, raw crime per segment). Only the crime type changed: re-ran
Stage 4 crime→segment mapping with `crime_type = "Theft of Vehicle"` (854
records, 100 % matched: 8 direct + 705 tiebreak + 141 fallback; 797 on edges),
then `zoning_transitions.run(crime_file="segment_crime_counts_Equal_Theft_of_Vehicle.csv")`.
The sharp boundaries and frontage labels are crime-independent, so nothing else
was recomputed. (Note: "Theft of Vehicle" ≠ "Theft from Vehicle", which is a
separate, ~12× larger category.)

**Result (623 sharp boundaries):**

| transition | segments | crimes | crime / segment |
|---|---|---|---|
| **industrial ↔ mixed** | 24 | 8 | **0.33** |
| **industrial ↔ residential** | 65 | 17 | **0.26** |
| commercial ↔ mixed | 98 | 17 | 0.17 |
| commercial ↔ industrial | 22 | 3 | 0.14 |
| commercial ↔ residential | 105 | 8 | 0.08 |
| mixed ↔ residential | 293 | 19 | 0.07 |
| *institutional ↔ mixed* | *8* | *7* | *0.88 (noisy)* |
| *commercial ↔ institutional* | *6* | *2* | *0.33 (noisy)* |

**Finding — the transition profile flips vs B&E.** For B&E the top seam was
**commercial↔mixed (1.61/seg)**; for Theft of Vehicle the top reliable seams are
**industrial↔mixed (0.33)** and **industrial↔residential (0.26)**, with
commercial↔mixed dropping to 3rd (0.17). Vehicle theft concentrates on
**industrial-edge** boundaries; B&E on **commercial/mixed** boundaries. Same
sharp geometry, different crime → different transition signature, consistent with
opportunity structure (industrial/low-surveillance for vehicle theft vs
retail/commercial cores for B&E).

**Caveat.** Theft of Vehicle is far rarer than B&E (854 vs 4,872), so per-segment
rates are low and noisier; read the *ordering* of transitions, not the absolute
values. This is raw crime per segment (location, not causation) — same caveat as
the B&E entry.

**Where it lives.** Not on the dashboard (the "Zoning transitions" tab currently
shows B&E). Reproduce with: Stage 4 for the crime type, then
`zoning_transitions.run(crime_file=...)`.

---

## 2026-07-07 — Break-and-Enter by land-use transition on sharp zoning boundaries

**Question.** The sharp zoning boundaries are not one thing — a corridor is
residential↔commercial in some places, commercial↔mixed in others, etc. Of the
**623 sharp zoning boundaries**, how many are of each land-use transition type,
and which transition carries the most Break-and-Enter **per segment**? (This is
regionless — it uses only the sharp edges, no MST/region structure.)

**Method.**
- Sharp edges: `is_sharp` from `boundary_classified.csv` (zoning run, τ = 0.837 → 623 sharp of 8,656).
- Each side's land use is read from the **frontage** — the length-weighted
  composition of the parcels that actually face that street (`frontage_edges.zoning_a/zoning_b`,
  aggregated per block pair, `argmax` per side) — **not** the block's overall
  dominant land use. (See the labeling fix below; it matters.)
- Crime: B&E per segment (`segment_crime_counts_*`), raw counts. No baseline /
  excess correction — just crime per segment, ranked.
- Types with < 20 sharp segments flagged as noisy (small sample).

**Result (623 sharp boundaries):**

| transition | segments | % of sharp | crimes | crime / segment |
|---|---|---|---|---|
| **commercial ↔ mixed** | 98 | 15.7 % | 158 | **1.61** |
| commercial ↔ residential | 105 | 16.9 % | 47 | 0.45 |
| industrial ↔ mixed | 24 | 3.9 % | 10 | 0.42 |
| industrial ↔ residential | 65 | 10.4 % | 26 | 0.40 |
| commercial ↔ industrial | 22 | 3.5 % | 8 | 0.36 |
| mixed ↔ residential | 293 | 47.0 % | 101 | 0.35 |
| *industrial ↔ institutional* | *2* | *0.3 %* | *14* | *7.0 (noisy)* |
| *commercial ↔ institutional* | *6* | *1.0 %* | *18* | *3.0 (noisy)* |
| *institutional ↔ mixed* | *8* | *1.3 %* | *11* | *1.4 (noisy)* |

**Finding.**
- **commercial ↔ mixed** is the most significant transition: 98 sharp segments
  (16 % of all sharp) but **1.61 B&E per segment** — ~4–5× every other reliable
  type — and 158 of the sharp-edge crimes (the single largest share). The sharp
  commercial/mixed seams, though a minority of boundaries, are where B&E
  concentrates.
- **mixed ↔ residential** is the most *common* transition (47 % of all sharp
  boundaries) but the *lowest* crime per segment (0.35) — frequent, not crimey.
- Everything above 1.6/segment other than commercial↔mixed is a small sample
  (< 20 segments) and should not be read as a pattern (e.g. the 7.0 is 2 edges).

**Labeling fix (important, embedded in the result above).** The first pass
labeled each side by the *block's* overall dominant zoning, which produced 128
spurious "residential↔residential" sharp edges — impossible for a same-zoning
boundary to be sharp. Cause: the block-level dominant washes out the frontage.
A block that is residential overall can present a *mixed/commercial* frontage on
one street (condo/CD parcels on the arterial, houses on the side streets), and
the sharpness (`d_zoning`) is defined by that frontage, not the block average.
Switching the label to the frontage composition removed all 128 artifacts; every
one of the 623 sharp boundaries now resolves to a genuine cross-category
transition.

**Where it lives.** Dashboard tab **"Zoning transitions"** (ranked bar chart +
table + reading). Module `pipeline/zoning_transitions.py`, output
`data/processed/zoning_transitions.csv`.

**Caveat.** This is raw crime per segment — it says *where the crime is*, not
whether the transition *causes* it. commercial/mixed blocks are simply crimier;
an earlier baseline-corrected (excess) check found no transition carries elevated
crime once each edge's two blocks' own crime rates are subtracted. So the honest
reading is **locational**: B&E concentrates on commercial/mixed sharp seams
because those blocks are crimy, not because the land-use seam channels crime.
