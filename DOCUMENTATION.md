# Project Documentation

Running log of the data model, pipeline, and design decisions for the
`research_code` project. Intended as a reference while writing the paper.
Last updated: 2026-06-11.

---

## 1. What this project is

A region-agnostic pipeline + dashboard that ingests open municipal data
(street network, property assessments, crime records), builds a graph of
city **blocks** weighted by socioeconomic *sharpness* (how different
adjacent blocks are in property value, building age, and zoning), and
maps crime onto the street network.

It reproduces the **data-processing, cleaning, transformation,
crime-mapping, and map-visualisation** layer of an earlier Vancouver
study, **stopping before** that study's Persistent-Homology / Topological
Data Analysis (TDA) stage. The intent is a clean, verified base on which a
*different* downstream methodology will be built (still to be decided).

**Primary study region:** Vancouver (2020 open-data snapshot). The code is
written so another province can be onboarded by editing one config block.

---

## 2. Data sources (raw inputs)

All raw files live in `raw_data/`. Source: Vancouver Open Data (2020).

| File | Rows | Key columns used |
|------|------|------------------|
| `segments.csv` | 10,513 | `id`, `hblock`, `neighbors` (junction-id pair), `latitude`, `longitude` |
| `junctions.csv` | 6,179 | `id`, `latitude`, `longitude` |
| `property-tax-report.csv` (`;`-delimited) | 1,551,082 (7 report years 2020–2026; **only the latest roll, ~226 K rows, is geocoded** — see §5.x) | `TO_CIVIC_NUMBER` (**street number**), `FROM_CIVIC_NUMBER` (**unit/suite #, not used for location**), `STREET_NAME`, `ZONING_DISTRICT`, `CURRENT_LAND_VALUE`, `CURRENT_IMPROVEMENT_VALUE`, `YEAR_BUILT`, `REPORT_YEAR` |
| `crimedata_csv_AllNeighbourhoods_2020.csv` | 37,511 | `TYPE`, `YEAR/MONTH/DAY/HOUR`, `HUNDRED_BLOCK`, `NEIGHBOURHOOD`, `X`, `Y` (UTM 10N) |

---

## 3. The block data model  *(discussed 2026-06-11)*

Blocks are **polygons with coordinates, each tagged with an assigned ID**,
stored across several files all keyed by `block_id`.

### 3.1 `data/derived/blocks.geojson` — authoritative geometry
- Standard GeoJSON `FeatureCollection`, **4,308 features** (one per block).
- Each feature: `properties = {"block_id": "BLK_00000"}` and a
  `Polygon` geometry — a closed ring of `(lon, lat)` corner points.
- CRS: **EPSG:4326** (WGS 84).
- Only `block_id` is stored on the geometry; all other attributes live in
  separate tables joined by `block_id`.

### 3.2 How blocks and IDs are created
In `pipeline/stage0_data_prep.py`:
1. Street segments (junction→junction lines) are fed to
   `shapely.ops.polygonize()`, which returns every closed face of the
   street network as a polygon. **A block = a face of the planar street
   graph.**
2. IDs are assigned by polygonize output order: `BLK_00000` …
   `BLK_04307` (`f"BLK_{i:05d}"`).

**Important property:** `block_id` is a **positional index, not a
meaningful code** (not a neighbourhood, not geographically ordered). It is
stable for the same input street files, but could renumber if the street
data changes.

### 3.3 Companion tables (joined by `block_id`)
| File | Columns | Meaning |
|------|---------|---------|
| `data/derived/block_centroids.csv` | `block_id, lat, lon` | one representative point per block (UTM centroid → WGS84) |
| `data/derived/block_adjacency.csv` | `block_a, block_b` | block pairs that share a street segment |
| `data/processed/block_attributes.csv` | `block_id, v_raw, v_hat, a_raw, a_hat, z_vec, …` | socioeconomic attributes (Stage 1) |

**Data model summary:** geometry in `blocks.geojson`, `block_id` is the
join key, every other property is a separate table merged by that key.

---

## 4. Pipeline stages (what "RUN PIPELINE" does)

Stages 0–4 only. No topology is computed.

| Stage | Module | Output(s) | Purpose |
|-------|--------|-----------|---------|
| 0 | `stage0_data_prep.py` | `blocks.geojson`, `parcels.csv`, `block_adjacency.csv`, `block_centroids.csv`, `vpd_crime.csv`, `street_segments_mapped.csv` | Polygonise blocks; geocode parcels to blocks; standardise crime (UTM→WGS84); map street segments w/ real endpoint geometry. **Skipped on rerun** if `stage0_stats.json` exists. |
| 1 | `stage1_attributes.py` | `block_attributes.csv` | Per-block normalised value `v_hat`, age `a_hat`, zoning vector `z_vec` (outlier trim + min-max). |
| 2 | `stage2_sharpness.py` | `sharpness_{config}.csv` | Sharpness `w(A,B)=√(α·Δv² + β·Δa² + γ·‖Δz‖²)` per adjacent block pair. |
| 3 | `stage3_graph.py` | `graph_{config}.csv`, `stage3_stats_{config}.json` | Assemble full adjacency graph (sharpness edges + centroid geometry) + health stats. |
| 4 | `stage4_crime_mapping.py` | `crimes_mapped_{config}_{crime}.csv`, `segment_crime_counts_{config}_{crime}.csv`, `stage4_stats_{config}_{crime}.json` | Map each crime to a street segment (direct / proximity / fallback); aggregate counts onto graph edges. |
| 5 | `stage5_boundary_network.py` | `boundary_network.csv`, `stage5_stats.json` | **Normalized boundary-dissimilarity network** (the framework quantity — see §4.3). |
| 6 | `stage6_persistence.py` | `persistence_forest.csv`, `persistence_h0.csv`, `boundary_classified.csv`, `stage6_stats.json` | **Forest filtration + branch-terminal persistence** — natural-break branches, sharp/gradual classification (see §4.4). |
| 7 | `stage7_regions.py` | `region_assignments.csv`, `region_summary.csv`, `region_boundaries.csv`, `stage7_stats.json` | **Read off regions + gradients** (Brantingham Step 6) — connected components below the sharp threshold; boundaries = located sharp 1-cells; per-region gradient profile (see §4.5). |

### 4.1 Sharpness weight configurations
α=value, β=age, γ=zoning (convex, sum to 1). Presets: **Equal** (1/3 each,
primary), Value Only, Age Only, Zone Only, Custom.

### 4.2 Verified run numbers (Vancouver, Equal weights)
4,308 blocks · 1,448,001 parcels matched · 9,441 sharpness/adjacency edges
(36 connected components, mean degree 4.38) · 10,513 street segments ·
4,872 Break-and-Enter crimes mapped.

### 4.3 Normalized boundary dissimilarity (Stage 5 — framework quantity)  *(2026-06-12)*

This is the quantity the framework actually uses (the earlier absolute-
difference map was illustrative only). For every adjacent block pair from
`block_adjacency.csv`, compute a dissimilarity in **[0, 1]** and assign it
to the shared boundary (street segment):

- **Value / Age** (scalar attributes):
  `d(A,B) = |x_A − x_B| / max(x_A, x_B)`  — scales the difference by local
  magnitude (e.g. $20 vs $80 → d = 0.75 is sharper than $1.00M vs $1.06M
  → d ≈ 0.06, despite the larger absolute gap).
- **Zoning** (composition vector): total-variation distance
  `d = ½·Σ_c |z_c(A) − z_c(B)|` ∈ [0, 1] — the share of land-use mix that
  differs.
- **All**: mean of the three component dissimilarities (∈ [0, 1]).

Output `boundary_network.csv` columns: `block_a, block_b, d_value, d_age,
d_zoning, d_all, boundary_strength, attribute`. `boundary_strength` = the
attribute selected by the **pipeline "Boundary attribute" radio**
(value / age / zoning / all). This edge list — nodes = blocks, edges =
boundaries, weight = `boundary_strength` ∈ [0, 1] — is the **input to the
persistent-homology filtration** (next step).

Verified (Vancouver): 9,402 boundary edges (159 skipped for blocks lacking
attributes). Median strength — value 0.136, age 0.236, zoning 0.084,
all 0.188.

### 4.4 Forest filtration & branch-terminal persistence (Stage 6)  *(2026-06-15)*

Implements Steps 3–5 of Brantingham's working notes. The boundary network
is a weighted graph (nodes = blocks, edges = boundaries weighted by
`boundary_strength`). Instead of standard H0 (one death per merge — which
buries the boundary signal), we use a **forest filtration**: merges are
grouped into **branches** by natural breaks, and one death fires per
branch at its terminal (highest-dissimilarity) edge.

- **Step 3 — natural breaks (heuristic, replaces RecursiveJenks).** A
  recursive **dominant-gap** test on the MST merge subsequence: find the
  largest gap above a noise floor; accept it as a break only if it is
  ≥ `break_dominance` × the next-largest gap (the analogue of Jenks's
  GVF-gain stop θ); recurse on the upper partition. Operating on the merge
  subsequence (not the full dense S) avoids the sparse-tail bias that makes
  raw MaximumBreaks impose spurious breaks.
- **Step 4 — forest filtration.** Kruskal/union-find over edges in
  increasing `d` gives the MST merges (edge identity retained). Merges are
  assigned to branches by their d-interval; interior merges are silent;
  each branch's death = its highest-d merge.
- **Step 5 — branch-terminal persistence with location.** Per branch:
  birth = branch opening level, death = terminal d, persistence =
  death − birth, **location** = terminal edge's two blocks + centroid
  midpoint. Output `persistence_forest.csv` = one (birth, death, location)
  row per branch — a *spatially-embedded* persistence diagram.
- **Classification.** Each edge's `branch` = its d-interval; `is_sharp` =
  above the highest break (branch k). Output `boundary_classified.csv`.
- `persistence_h0.csv` (standard one-death-per-merge barcode) is still
  written, only to visualise the contrast.

Symmetry/MST note: `d` is symmetric so the MST/forest is canonical **under
distinct weights**; ties (esp. zoning: 2,006 edges at 0.0, 152 at 1.0)
break strict uniqueness, so edges are unioned in a stable
`(d, block_a, block_b)` order to keep the forest deterministic.

**Verified finding (Vancouver), break_dominance = 2.0:**
- **value** → 1 dominant break at 0.772 (gap 0.033 vs 0.016) → 2 branches,
  669 sharp edges (7.1 %).
- **all** → 1 dominant break at 0.744 (gap 0.079 ≫ 0.012) → 183 sharp
  (1.95 %) — the genuine value/age/zoning cliffs.
- **age, zoning** → **no dominant gap** (ratios 1.4, 1.8 < 2.0) → 1 branch,
  0 sharp: transitions are gradual, no natural boundary scale.

So the result is attribute-dependent and honest: value (and the combined
"all") have a real sharp-boundary scale; age and zoning do not. The
sidebar exposes `noise_floor_pct`, `break_dominance`, `max_branches`.

### 4.5 Read off the regions and their gradients (Stage 7 — Brantingham Step 6)  *(2026-06-15)*

Step 6 turns the forest partition into an explicit, spatially-located
**regionalization**:

- **Regions** = connected components of the subcomplex *just below* the
  final branch's terminal threshold — i.e. drop the **sharp** 1-cells
  (d ≥ `sharp_threshold`) and read off connected components. Each region
  is a maximal set of blocks with no internal sharp boundary.
- **Boundaries** = the spatially-located sharp terminal 1-cells, each
  carrying its dissimilarity as a boundary-strength certificate and a
  midpoint location (`region_boundaries.csv`).
- **Gradient** = per-region internal-dissimilarity profile
  (`region_summary.csv`): with lower breaks, a region whose strongest
  internal edge crosses a lower break is *heterogeneous*; otherwise the
  gradient is read continuously (homogeneous if max internal d ≤ noise
  floor, else *graded*).

Regions are **derived, not imposed** — every boundary carries a
branch-terminal persistence certificate, which is what separates this
from k-means / administrative carve-ups.

**Verified (Vancouver):**
- **value** → 82 regions, but **one dominant region of 4 168 blocks** plus
  a fringe of 13 small enclaves and 69 singletons; 461 inter-region
  boundaries. Honest topological reading: property-value sharp boundaries
  are mostly **linear/dangling, not enclosing**, so they carve enclaves
  off a single connected city rather than tiling it.
- **all** → 5 regions (largest 4 257), 14 inter-region boundaries.
- **age, zoning** → no sharp break ⇒ a **single region**, no partition
  derived (consistent with §4.4).

Dashboard: **Regions** view maps the dominant region (grey), carved-out
enclaves (coloured), and boundary certificates (red), with the
per-region gradient table.

### 4.6 The filtration end-to-end, in plain terms  *(2026-06-22)*

This section walks through the whole method — from the raw boundary
numbers, through the heuristic break-finder, to the persistent-homology
filtration and the final regions — in everyday language. It is the
"how it all fits together" companion to §4.3–§4.5.

**The picture.** Think of the city as **dots joined by links**:
- each **dot** is a city block;
- each **link** joins two blocks that share a street boundary;
- each link carries a number `d ∈ [0,1]` — the **dissimilarity** between
  the two blocks (how different they are in value / age / zoning). Small
  `d` = near-identical neighbours; large `d` = a sharp socioeconomic edge.
  (This is Stage 5, §4.3.)

**The everyday analogy — a rising water level.** Imagine slowly raising a
"difference level" from 0 toward 1. At each level you are allowed to
**glue together** any two blocks whose link is *below* the current level.
At level 0 every block is its own island. As the level rises, low-`d`
links activate first and similar blocks fuse into bigger and bigger
patches; the last links to activate are the high-`d` ones — the genuine
edges between different kinds of neighbourhood. *Watching what fuses, and
at what level, is exactly persistent homology in dimension 0 (H0).* The
"difference level" is the **filtration parameter**, and the growing set of
glued blocks is the **filtration**.

**Step A — build the merge sequence (the filtration itself).**
We sort all links by `d` from low to high and add them one at a time
(a Kruskal / union-find sweep). Most links, when added, join two blocks
that are *already* in the same patch — those do nothing. The ones that
matter are the **merges**: a link that fuses two *separate* patches into
one. Each merge is an **H0 event** and happens at a specific `d`. The list
of merge-`d` values, in order, is the spine of everything that follows.
(Number of merges = blocks − connected-components.)

**Why not stop here? (standard H0 buries the signal.)** Classic H0 records
one "death" at *every* merge. With ~4,200 merges that's a barcode of
thousands of tiny bars — the few real boundaries are lost in a sea of
interior fusions. (`persistence_h0.csv` keeps this standard barcode only
as a *contrast* to show the problem.)

**Step B — find the natural breaks (the heuristic, §"recursive dominant
gap").** We look at the sorted merge-`d` values and hunt for a **big jump**
— a level where the gap to the next merge is unusually large, meaning
"everything below here was easy fusing; everything above is a different
regime." The rule:
1. ignore the bottom `noise_floor_pct`% (interior noise);
2. find the single **largest gap**;
3. accept it as a **break** only if it is at least `break_dominance` ×
   the **second-largest** gap (so it genuinely stands out — not just
   marginally bigger than typical);
4. if accepted, **recurse** on the values above it to find further breaks;
   stop when no gap dominates (or the `max_branches` cap is hit).
The accepted break levels slice the `d`-axis into **branches**.

**Step C — the forest filtration (the key modification to H0).** Instead
of one death per merge, we group the merges into the branches from Step B
and treat each branch as one "tree" of the forest. Inside a branch, all
the merges are **interior fusing** and are kept **silent** — they don't
each fire an event. Each branch fires **exactly one** death, at its
**terminal**: the highest-`d` merge inside that branch (the last, sharpest
fusion before the next break). So a barcode of thousands collapses to a
handful of meaningful bars — one per branch.

**Step D — branch-terminal persistence (with a location).** For each
branch we record a triple:
- **birth** = the level the branch opened (its lower break, or 0);
- **death** = its terminal `d` (the sharpest fusion in the branch);
- **persistence** = death − birth (how long that regime survived);
- **location** = the two blocks joined by the terminal merge, plus their
  midpoint lat/lon.
This is a **spatially-embedded persistence diagram**
(`persistence_forest.csv`): not just *that* a boundary exists and how
strong, but *where* it is on the map.

**Step E — classify every edge as sharp or gradual.** We pick a single
**sharp threshold** and label each boundary link `is_sharp = d ≥
threshold` (`boundary_classified.csv`). Two ways to set it:
- **gap mode** (default) — the threshold is the **top** break from Step B.
  If no gap dominated, nothing is sharp (the honest "it's gradual" answer).
- **percentile mode** — the threshold is a high percentile (e.g. top 5%),
  used when the data is a smooth continuum but you still want to surface
  the strongest tail (Vancouver value — see the §8 audit).

**Step F — read off the regions (Stage 7, §4.5).** Finally, drop the sharp
links and see what stays connected: each connected lump of blocks is a
**region**, and the sharp links you removed are its **boundaries**, each
carrying its persistence value as a strength certificate. The leftover
within-region dissimilarities describe each region's internal **gradient**
(homogeneous vs. internally mixed).

**One-line summary of the whole chain:**
> blocks + dissimilarity links (Stage 5) → sweep `d` low→high and list the
> merges (filtration) → find dominant gaps = branches (heuristic, Step B) →
> one death per branch at its terminal, with a location (forest filtration,
> Steps C–D) → threshold into sharp/gradual edges (Step E) → remove sharp
> edges to get regions + gradients (Step F).

What makes this *persistent homology* and not just clustering: every
boundary it reports comes with a **topological certificate** — the `d`
level at which two genuinely-separate parts of the city first refused to
merge — rather than a region count imposed from outside.

---

## 5. Key design decisions

1. **TDA excluded.** All Persistent-Homology stages (H0/H1 persistence,
   automatic ε₂ threshold, boundary/interior classification, R-ratio,
   permutation & null-model tests, sensitivity tables, `gudhi`/`kaleido`)
   were intentionally left out. The pipeline stops at the Stage-3 graph +
   Stage-4 crime join, which is exactly the input the TDA stage used to
   consume.

2. **`eps1` removed entirely.** The earlier study had a spatial-radius
   parameter that filtered graph edges by centroid distance. Removed —
   block adjacency already comes from shared street segments, so the graph
   is the *complete* adjacency graph (9,441 edges vs. 7,100 under the old
   200 m filter). Centroid distance is still recorded per edge (region-
   independent haversine) as QA metadata only.

3. **Crime mapping re-pointed.** The original Stage 8 joined crime onto
   TDA-classified boundary/interior segments. Here crime is joined onto
   the Stage-3 sharpness graph instead, so outputs carry
   `sharpness_weight` + geometry with no topological assumptions baked in.

4. **Full street geometry persisted.** Stage 0 now stores each segment's
   real endpoint coordinates (`lat1/lon1/lat2/lon2`) so the map can draw
   the complete street network (all 10,513 segments), not just block-
   centroid connections.

5. **Region-agnostic framework.** Every city-specific constant (CRS / UTM
   zone, zoning-code map, even/odd address-side convention, raw filenames)
   lives in one `REGION` block in `pipeline/config.py`. Stages hardcode
   nothing.

6. **Geocoding-key fix + report-year dedup (Stage 0)**  *(2026-06-22)*.
   The reference study (and our initial recreation) geocoded each parcel by
   `FROM_CIVIC_NUMBER`, falling back to `TO_CIVIC_NUMBER`. Investigation of
   the raw roll showed this is **backwards**: `TO_CIVIC_NUMBER` is the
   building's **street number**, while `FROM_CIVIC_NUMBER` is the **unit /
   suite number** for stratified properties (90.8 % of buildings have many
   distinct `FROM` values sharing one `TO`; e.g. *1128 Hastings St W* has
   443 units). The old logic therefore mis-located **every condo** onto its
   unit-number block. Fixed to use `TO` as the street number (`FROM` only as
   a blank-`TO` fallback). Simultaneously, only the **latest `REPORT_YEAR`**
   roll is geocoded (the raw file stacks 7 years, inflating every count ~7×).

   **Impact (measured):**
   - Parcels geocoded: 1,448,001 → **214,593**; mean parcels/block
     338.7 → **50.4** (max 15,376 → 1,685); 33 → **51** zero-property blocks.
   - **Property value `v_raw` changed > 5 % on 59.5 % of blocks** (median
     6.5 %, 90th pct 75 %); age moved little (30.5 % of blocks > 5 yr).
   - **Downstream the result reverses:** the previously-reported sharp
     value boundaries were largely an **artifact of the mis-geocoding**.
     After the fix the gap-dominance ratio drops value 2.09 → 1.01,
     all 6.63 → 1.75 → **0 sharp boundaries, 1 region** for value / all /
     zoning; only **age** retains a tiny dominant break (10 edges, 0.11 %).
     With correctly-located parcels, Vancouver's socioeconomic transitions
     are **gradual, not cliff-like** — see §4.4/§4.5 caveat.

---

## 6. Dashboard (current state)

- Map is the centerpiece: large, interactive (scroll-zoom, drag-pan),
  with base-map selector (OpenStreetMap / Light / Dark).
- Layers: **All streets** (grey = 0 crimes, every segment visible),
  **crime-intensity streets** (1 / 2–3 / 4–6 / 7+), **crime hotspots**,
  **block value nodes** (centroids coloured by average property value).
- Below the map (collapsible): sharpness histogram, crime-vs-sharpness
  scatter, crime-matching funnel, data summary, run history, CSV
  downloads, standalone Leaflet map export.
- Controls (sidebar): weight preset, outlier-trim, crime type, fallback-
  match toggle, RUN PIPELINE.

**Run note:** use the interpreter that has the geo stack:
`PYTHONPATH=. /opt/anaconda3/bin/python -m streamlit run Dashboard/app.py`.
After editing `pipeline/config.py`, fully restart the server (Streamlit
caches imported submodules; a hot-reload won't pick up config changes).

---

## 7. Open / to decide

- **Smooth distribution / no natural gap.** H0 found no dominant
  topological break in Vancouver — the threshold falls back to a
  percentile. Decide how to frame this for the paper: report it as a
  substantive finding (gradual socioeconomic transitions), and/or explore
  the sidebar gap-search parameters for robustness.
- **Crime test (likely NEXT).** Does crime concentrate on the
  persistence-classified *sharp* boundaries vs *gradual* ones? Would reuse
  the Stage-4 crime counts + `boundary_classified.csv` (a ratio / lift /
  permutation test, like the reference study's R but on this construction).
- **H1 (optional, later).** Only if the question becomes "do sharp
  boundaries form rings enclosing neighbourhoods?"

---

## 8. Discussion log

- **2026-06-22** — **Methodology audit + three fixes.** Investigated whether
  the property→block mapping yields a meaningful similarity structure.
  Findings & actions:
  1. **Geocoding key bug** (fixed earlier same day): `TO_CIVIC_NUMBER` is the
     street number, `FROM_CIVIC_NUMBER` the unit # — every condo had been
     mis-located. + latest-`REPORT_YEAR` dedup. Parcels 1.45M→215K,
     mean/block 339→50.
  2. **Zoning misclassification** (fixed): `ZONING_PREFIX_MAP` predated
     Vancouver's rezoning, dumping **R1-1 (68K parcels), R3/R4/R5/RA** into
     "other" (36.6 % of parcels). Rebuilt the map (generic `R`→residential,
     `CD`/`FCCDD` before `C-`); "other" 36.6 %→0 %, mean block residential
     share 0.19→0.79.
  3. **Heavy-tailed value** (skew ≈ 22, max **$1.04 B** commercial
     mega-blocks): raw `|vA−vB|/max` lets outliers saturate. Added
     `VALUE_TRANSFORM` (`raw`/`winsor`/`log`, default winsor) to Stage 5.
  4. **No clean gap ≠ no boundaries.** The sorted dissimilarity is a smooth
     continuum; the strongest edges are scattered *outlier stars* (land-use
     jumps), not residential fronts. Added a **percentile threshold mode**
     to Stage 6 (`threshold_mode = gap | percentile`, top 5 % = boundary).
     **Verdict:** residential value transitions are *genuinely gradual*; the
     earlier "sharp boundaries" were geocoding + outlier artifacts. Audit
     plots in `analysis/` (`value_distributions.png`, `discontinuity_maps.png`).

- **2026-06-15** — Replaced standard H0 + single-gap threshold with the
  **forest filtration** (Brantingham Steps 3–5). RecursiveJenks → heuristic
  recursive dominant-gap break finder on the MST merge subsequence; one
  death per branch at its terminal edge; spatially-embedded diagram
  (`persistence_forest.csv`) with birth/death/location per branch; edges
  classified by branch + `is_sharp` (top branch). Dropped GUDHI (union-find
  computes the MST/H0 directly and keeps edge identity, which GUDHI's pairs
  don't). Dashboard Persistence view rebuilt: forest diagram + per-branch
  table, merge-curve-with-breaks, branch histogram, and the standard
  barcode kept only as a "signal buried" contrast. Finding: value/all have
  a dominant break (sharp boundaries); age/zoning do not (gradual).
- **2026-06-14** — Added `stage6_persistence.py`: GUDHI H0 sub-level
  filtration over the boundary network, natural threshold via largest-gap
  search (percentile fallback), `is_sharp` classification. Dashboard:
  "Sharp boundaries (H0)" map view + persistence panel (sorted merge curve
  + split histogram) + sidebar gap-search options. Confirmed H0 suffices
  for thresholding; H1 reserved for boundary-loop questions. Finding:
  smooth merge curve, no qualifying gap (fallback used).
- **2026-06-12** — Formalised the framework quantity: **normalized
  boundary dissimilarity** `d = |x_A − x_B| / max(x_A, x_B)` (value/age),
  total-variation distance (zoning), mean (all). Added
  `stage5_boundary_network.py` + a pipeline "Boundary attribute" radio.
  Replaced the illustrative absolute-difference map with the normalized
  [0,1] version reading `boundary_network.csv`. Persistent homology over
  this network is the agreed next module.
- **2026-06-11** — Confirmed block storage model: polygons in
  `blocks.geojson` with positional `BLK_xxxxx` IDs; attributes/crime in
  separate `block_id`-keyed tables. Started this documentation file.
