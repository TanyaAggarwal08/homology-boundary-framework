# Project Documentation

Complete reference for the data model, pipeline, formulas, and design
decisions of the `research_code` project. Written to be enough, on its own,
to reproduce the method and write the paper.

Last updated: 2026-07-04.

---

## 1. What this project is

A region-agnostic pipeline + Streamlit dashboard that:

1. ingests open municipal data (street network, property assessments, crime
   records);
2. builds a graph of city **blocks** and quantifies, for every pair of
   adjacent blocks, how *different* they are in **property value**,
   **building age**, and **zoning** (a normalized **boundary
   dissimilarity**);
3. runs a **forest filtration** (a modified 0-dimensional persistent
   homology) over that boundary network to find natural **regions** and the
   **sharp boundaries** between them; and
4. maps **Break-and-Enter** crime onto the street segments and tests whether
   crime concentrates on the sharp boundaries.

**Primary study region:** Vancouver (2020 open-data snapshot). Every
city-specific constant lives in one `REGION` block in
`pipeline/config.py`, so another city can be onboarded by editing that block
and supplying raw files with the documented schema.

---

## 2. Data sources (raw inputs)

All raw files live in `raw_data/`. Source: Vancouver Open Data (2020 roll).

| File | Rows | Key columns used |
|------|------|------------------|
| `segments.csv` | 10,513 | `id`, `hblock`, `neighbors` (junction-id pair), `latitude`, `longitude` |
| `junctions.csv` | 6,179 | `id`, `latitude`, `longitude` |
| `property-tax-report.csv` (`;`-delimited) | 1,551,082 stacked (7 report years 2020–2026; **only the latest roll, ~226 K rows, is geocoded** — see §5.6) | `TO_CIVIC_NUMBER` (**street number**), `FROM_CIVIC_NUMBER` (**unit/suite #, not a location**), `STREET_NAME`, `ZONING_DISTRICT`, `CURRENT_LAND_VALUE`, `CURRENT_IMPROVEMENT_VALUE`, `YEAR_BUILT`, `REPORT_YEAR` |
| `crimedata_csv_AllNeighbourhoods_2020.csv` | 37,511 | `TYPE`, `YEAR/MONTH/DAY/HOUR`, `HUNDRED_BLOCK`, `NEIGHBOURHOOD`, `X`, `Y` (UTM 10N) |

**Crime privacy masking (important for §4.4).** VPD masks the hundred-block:
the last two digits are wildcarded (`10XX GRANVILLE ST`), ~10 % of records
read `OFFSET TO PROTECT PRIVACY`, and violent "Offence Against a Person"
records are fully geo-masked (0 mappable). Only property-type crimes have
usable coordinates — Break-and-Enter is the analysed type because it is the
crime a *property* boundary could plausibly affect.

---

## 3. The block data model

Blocks are **polygons, each tagged with an assigned ID**, stored across
several files all keyed by `block_id`.

### 3.1 `data/derived/blocks.geojson` — authoritative geometry
- GeoJSON `FeatureCollection`, **4,308 features** (one per block).
- Each feature: `properties = {"block_id": "BLK_00000"}` + a `Polygon`
  geometry (closed ring of `(lon, lat)` corners). CRS **EPSG:4326** (WGS 84).
- Only `block_id` is on the geometry; all other attributes live in separate
  tables joined by `block_id`.

### 3.2 How blocks and IDs are created (Stage 0)
1. Street segments (junction→junction lines) are fed to
   `shapely.ops.polygonize()`, which returns every closed face of the
   street network. **A block = a face of the planar street graph.**
2. IDs are assigned by polygonize output order: `BLK_00000` … `BLK_04307`
   (`f"BLK_{i:05d}"`).

`block_id` is a **positional index, not a meaningful code** — stable for the
same street files, but it renumbers if the street data changes. Because
blocks are street faces, a few are abnormally large/irregular (e.g. a
school+park superblock, or an arterial-bounded lot); their centroids can be
unrepresentative — see the note in §7.

### 3.3 Companion tables (joined by `block_id`)
| File | Columns | Meaning |
|------|---------|---------|
| `data/derived/block_centroids.csv` | `block_id, lat, lon` | one representative point per block (UTM centroid → WGS 84) |
| `data/derived/block_adjacency.csv` | `block_a, block_b` | block pairs that share a street segment |
| `data/processed/block_attributes.csv` | `block_id, v_raw, v_hat, a_raw, a_hat, z_vec, …` | socioeconomic attributes (Stage 1) |

---

## 4. Pipeline stages (what "RUN PIPELINE" does)

| Stage | Module | Output(s) | Purpose |
|-------|--------|-----------|---------|
| 0 | `stage0_data_prep.py` | `blocks.geojson`, `parcels.csv`, `block_adjacency.csv`, `block_centroids.csv`, `vpd_crime.csv`, `street_segments_mapped.csv` | Polygonise blocks; geocode parcels; standardise crime (UTM→WGS 84); map street segments w/ real endpoints. **Skipped on rerun** if `stage0_stats.json` exists. |
| 1 | `stage1_attributes.py` | `block_attributes.csv`, `zoning_categories.json` | Per-block value `v_hat`, age `a_hat`, zoning vector `z_vec`. |
| 2 | `stage2_sharpness.py` | `sharpness_{config}.csv` | Weighted-Euclidean **sharpness weight** per adjacent pair (feeds the crime graph). |
| 3 | `stage3_graph.py` | `graph_{config}.csv`, `stage3_stats_{config}.json` | Assemble the full adjacency graph + centroid geometry + health stats. |
| 4 | `stage4_crime_mapping.py` | `crimes_mapped_*`, `segment_crime_counts_*`, `stage4_stats_*` | Map each Break-and-Enter crime to a street segment; aggregate counts onto edges. |
| 5 | `stage5_boundary_network.py` | `boundary_network.csv`, `stage5_stats.json` | **Normalized boundary-dissimilarity network** (the framework quantity — §4.5). |
| 6 | `stage6_persistence.py` | `persistence_forest.csv`, `persistence_h0.csv`, `boundary_classified.csv`, `stage6_stats.json` | **Forest filtration + branch-terminal persistence** — natural break, sharp/gradual classification (§4.6). |
| 7 | `stage7_regions.py` | `region_assignments.csv`, `region_summary.csv`, `region_boundaries.csv`, `stage7_stats.json` | **Read off regions + gradients** — components below the sharp threshold; boundaries = located sharp edges (§4.7). |

### 4.1 Stage 0 — data preparation (details)
- **Blocks**: `polygonize` the junction→junction street lines (§3.2).
- **Parcel geocoding**: each property row is placed on a block by its
  **street number** (`TO_CIVIC_NUMBER`) + `STREET_NAME`, using the
  even/odd-side convention (`EVEN_NUMBERS_ON_SOUTH_EAST = True` in
  Vancouver). **Only the latest `REPORT_YEAR` roll is used** (the raw file
  stacks 7 years). See §5.6 for why `TO`, not `FROM`.
- **Zoning category** per parcel: `ZONING_DISTRICT` code → broad land use via
  `ZONING_PREFIX_MAP` (longest-prefix-first, so `CD`/`FCCDD` resolve to
  *mixed* before the bare `C-`→*commercial* rule; generic `R…`→*residential*).
- **Crime**: reproject `X/Y` from UTM 10N to WGS 84 lat/lon; keep type,
  date, hundred-block.
- **Street segments**: store each segment's **real endpoint coordinates**
  (`lat1/lon1/lat2/lon2`) + midpoint + the block(s) on either side, so the
  dashboard can draw the true street network (all 10,513 segments), not just
  centroid-to-centroid stubs.

### 4.2 Stage 1 — block attribute vectors (formulas)
For each block, group its parcels and compute three attributes:

- **Property value** `v_raw` = **outlier-trimmed mean** of assessed value
  (`CURRENT_LAND_VALUE + CURRENT_IMPROVEMENT_VALUE`). Trim = drop parcels
  more than `OUTLIER_SD_TRIM` (**default 1.3**) SD from the block mean —
  removes ~10 % most-extreme parcels (derelict near-zero lots, a lone luxury
  tower) without moving the block's typical character. Then **min-max
  normalise** across all blocks → `v_hat ∈ [0, 1]`.
- **Building age** `a_raw` = trimmed mean of `2020 − YEAR_BUILT`; min-max →
  `a_hat ∈ [0, 1]`.
- **Zoning composition** `z_vec` = **area-weighted fraction vector** over the
  land-use categories. For block *B* and category *c*:

  ```
  z_c(B) = (area of parcels in B zoned c) / (total parcel area in B)
  ```

  (falls back to parcel-count weighting when area is absent), renormalised to
  sum to 1 (a point on the probability **simplex**). The category order is
  **fixed and identical for every block**, read from `zoning_categories.json`
  (sorted): `[commercial, industrial, institutional, mixed, residential]`.

  Example real rows: `BLK_00002 = [0,0,0,0,1.0]` (100 % residential);
  `BLK_00028 = [0.40, 0, 0, 0.01, 0.59]` (40 % commercial, 59 % residential).

### 4.3 Stage 2 — sharpness weight (the crime graph)
Combines the three attributes of an adjacent pair into **one** scalar
"sharpness" via a **weighted Euclidean distance**:

```
w(A,B) = √( α·Δv² + β·Δa² + γ·‖Δz‖² )
       Δv = v̂_A − v̂_B ,  Δa = â_A − â_B ,  ‖Δz‖ = L2 norm of the zoning-vector difference
```

with convex weights (α value, β age, γ zoning; sum to 1). Presets in
`WEIGHT_CONFIGS`: **Equal** (⅓,⅓,⅓ — primary), **Value Only**, **Age Only**,
**Zone Only**. This scalar `sharpness_weight` is what the **crime mapping**
(Stage 4) and the crime-vs-sharpness scatter use. (Note: Stage 2 uses the
**L2** zoning distance; Stage 5's `d_zoning` uses TV distance — see §4.5.)

### 4.4 Stage 4 — crime → street mapping (Break-and-Enter only)
Each B&E crime is attached to a street segment, then counts are aggregated
onto boundary edges. Matching is a three-tier funnel:

1. **direct** — parse the crime's masked hundred-block (`10XX GRANVILLE ST`)
   to a normalised street name; if exactly one segment carries that street
   name, use it.
2. **proximity tiebreak** — if several segments share the street name, pick
   the nearest to the crime's own coordinates.
3. **fallback spatial** — if the name can't be parsed/found, snap to the
   nearest segment by coordinates (toggleable).

**Hundred-block parser** (the fix that made name-matching work): VPD masks
the block as `10XX …` (digits then literal `X`s). The regex
`(\d+)(X*)\s+(.+)` extracts the number, and `OFFSET TO PROTECT PRIVACY` /
`NK_LOC` rows are dropped. Street names are canonicalised (`STREET`→`ST`,
`AVENUE`→`AVE`, …) on **both** sides before comparison.

**Verified funnel (Vancouver, B&E):** 4,872 input crimes → 61 direct
(1.3 %) + 4,381 proximity-tiebreak (89.9 %) + 430 fallback (8.8 %) = 4,872
mapped; **91.2 % name-matched**. ~4,494 land on the boundary edges (Equal).

### 4.5 Stage 5 — normalized boundary dissimilarity (framework quantity)
This is the quantity the **forest filtration** actually consumes. For every
adjacent pair it computes a dissimilarity **and keeps the three attributes
separate** (Stage 2 collapsed them into one scalar; here we don't):

- **Value / Age** (scalar attributes) — *relative* difference in [0, 1]:

  ```
  d(A,B) = |x_A − x_B| / max(x_A, x_B)
  ```

  This scales by local magnitude, so **$20 vs $80** (`d = 0.75`) is treated
  as sharper than **$1.00 M vs $1.06 M** (`d ≈ 0.06`), even though the second
  has the larger absolute gap. Value uses the **raw** transform (committed;
  see §5.4); `winsor`/`log` remain CLI-only robustness options.

- **Zoning** (composition vector) — **total-variation distance** in [0, 1]:

  ```
  d_zoning(A,B) = ½ · Σ_c | z_c(A) − z_c(B) |
  ```

  read as "the share of the land-use mix that differs." Worked example
  (real pair): `BLK_00003 = [0,0,0,0,1.0]` (residential) vs
  `BLK_00020 = [0,0,0,1.0,0]` (mixed) → `|Δ| = [0,0,0,1,1]` →
  `d_zoning = ½·(1+1) = 1.0` (maximally different). A soft example
  (70 % resid/30 % commercial vs 100 % resid) gives `½·(0.3+0.3) = 0.3`.

- **All** — the mean of the three: `d_all = (d_value + d_age + d_zoning) / 3`.

Output `boundary_network.csv`: `block_a, block_b, d_value, d_age, d_zoning,
d_all, boundary_strength, attribute`. `boundary_strength` = whichever
attribute the run selected (the value the filtration sweeps).

**Verified (Vancouver):** 9,299 boundary edges. Median dissimilarity —
value 0.159, age 0.252, **zoning 0.000** (most adjacent blocks share the
same land use, so the median difference is exactly 0), all 0.179; each
component's max reaches 1.0.

### 4.6 Stage 6 — forest filtration & branch-terminal persistence
The boundary network is a weighted graph (nodes = blocks, edges =
boundaries weighted by `boundary_strength`). We run a **0-dimensional
persistent-homology filtration** on it, but with a modification that keeps
the boundary signal readable.

**Why not standard H0?** Sorting edges low→high `d` and merging with
union-find (Kruskal) *is* H0 = single-linkage clustering. Standard H0
records a death at **every** merge → ~4,200 tiny bars, real boundaries lost
in interior noise. (`persistence_h0.csv` keeps this barcode only as a
contrast.)

**The forest filtration.** Group the merges into a few **branches** split by
a natural break in the sorted merge heights, and fire **one death per
branch**, at its terminal (highest-`d`) edge. Branch *k* holds the sharpest
boundaries.

**Finding the break — three modes (`THRESHOLD_MODE`):**
- **`single_gap` (default, committed, parameter-free).** Sort the MST merge
  heights, ignore the bottom `noise_floor_pct`, find the **single biggest
  gap** between consecutive heights, and put the threshold τ at that gap's
  **midpoint**. No tuning constant — the number of regions falls out of the
  one largest jump. There is always a biggest gap, so this always yields a
  cut.
- **`gap`.** The recursive *dominant-gap* variant: accept the largest gap
  only if it is ≥ `break_dominance` × the next-largest, then recurse. More
  flexible (multi-level branches) but carries the `break_dominance` free
  parameter, and can return "no dominant gap ⇒ 1 region, nothing sharp."
- **`percentile`.** Flag the top `(100 − SHARP_PERCENTILE)` % of edges as
  sharp — for when the field is a smooth continuum but the high-`d` tail is
  still worth surfacing.

**Branch-terminal persistence (with location).** Per branch record
(`birth` = branch opening level, `death` = terminal `d`,
`persistence = death − birth`, `location` = the terminal edge's two blocks +
their midpoint lat/lon). Output `persistence_forest.csv` is a
**spatially-embedded persistence diagram** — not just *that* a boundary
exists and how strong, but *where*.

**Classification.** Every edge gets `branch` (its `d`-interval) and
`is_sharp = d ≥ sharp_threshold` → `boundary_classified.csv`.

**Determinism note.** `d` is symmetric, so the MST/forest is canonical
*under distinct weights*. Heavily-tied attributes (zoning has thousands of
0.0 and many 1.0 edges) break strict uniqueness, so edges are unioned in a
stable `(d, block_a, block_b)` order.

**Verified (Vancouver, `single_gap`):** the current zoning run cuts at
τ = 0.889 (biggest gap 0.0287) → 2 branches.

### 4.7 Stage 7 — regions and their gradients
- **Regions** = connected components after **removing the sharp edges**
  (`d ≥ sharp_threshold`). Each region is a maximal block set with no
  internal sharp boundary.
- **Boundaries** = the located sharp terminal edges (`region_boundaries.csv`),
  each carrying its dissimilarity as a strength certificate + a midpoint. A
  wall between two *different* regions is a **regional wall**; a sharp edge
  that sits *inside* one region (bypassable by a gentler detour) is an
  **internal sharp** edge.
- **Gradient** = per-region internal-dissimilarity profile
  (`region_summary.csv`): homogeneous if the max internal `d` stays under the
  noise floor, otherwise graded.

Regions are **derived, not imposed** — every boundary carries a
branch-terminal persistence certificate, which is what separates this from
k-means / administrative carve-ups.

**Verified (Vancouver, zoning run):** 36 regions, **one dominant region of
4,196 blocks** + 5 multi-block enclaves + singletons; 140 inter-region
walls. The honest topological reading: sharp boundaries are mostly
**linear/dangling, not enclosing**, so they carve enclaves off one connected
city rather than tiling it into many regions.

### 4.8 The filtration end-to-end, in plain terms

**The picture.** The city is **dots joined by links**: each dot is a block;
each link joins two blocks that share a street; each link carries `d ∈ [0,1]`
= how different the two blocks are (Stage 5). Small `d` = near-identical
neighbours; large `d` = a sharp socioeconomic edge.

**The rising-water analogy.** Slowly raise a "difference level" from 0 → 1.
At each level, glue together any two blocks whose link is *below* it. At 0,
every block is its own island; as the level rises, low-`d` links fire first
and similar blocks fuse into growing patches; the last links to activate are
the high-`d` ones — the genuine edges between different neighbourhoods.
Watching *what* fuses and *at what level* is exactly H0 persistent homology.

**Merges = events.** Sort links low→high and add one at a time (Kruskal).
Most links join blocks already in the same patch (nothing happens); a
**merge** fuses two separate patches (an H0 event at a specific `d`). Number
of merges = blocks − components.

**One death per branch.** Find the single biggest jump in the sorted merge
heights (`single_gap`); it splits the axis into branches. Instead of one
death per merge, fire one death per branch at its sharpest fusion. Thousands
of bars collapse to a handful of meaningful ones.

**Threshold, then regions.** Sharp edges are those above the break; remove
them and the connected lumps that remain are the **regions**, and the
removed links are their **boundaries**, each with a persistence certificate.

**One-line chain:**
> blocks + dissimilarity links (Stage 5) → sweep `d` and list merges
> (filtration) → biggest gap = the break (Stage 6) → one death per branch at
> its terminal, with a location → threshold into sharp/gradual → remove sharp
> edges → regions + gradients (Stage 7).

What makes it *persistent homology* and not just clustering: every boundary
comes with a **topological certificate** — the `d` level at which two
genuinely-separate parts of the city first refused to merge — not a region
count imposed from outside.

---

## 5. Crime on the boundaries (the analysis)

The dashboard's **Map view** shows a per-run **"Boundary × crime" panel** that
answers the study's core question: *does crime concentrate on sharp
boundaries?* At the run's τ, every edge is classified:

- **regional wall** (`d > τ`, sides in different regions),
- **internal sharp / bypassable** (`d > τ`, sides already in the same region),
- **gentle interior** (`d ≤ τ`).

For each class it reports segment count, crime count, and crime/segment.

### 5.1 Raw ratio vs. baseline-corrected (the key reconciliation)
The reference study reports **"+67 % more crime on boundaries."** We
reproduce that as a **raw rate ratio** — e.g. sharp 0.729 vs interior 0.453
crimes/segment = **1.61× (+61 %)**. But the panel also shows the
**baseline-corrected** reading:

```
excess(edge) = crime(edge) − ½ ( baseline(A) + baseline(B) )
   baseline(block) = its mean crime over incident edges
```

Corrected, the sharp-vs-interior excess collapses to ≈ 0 (often slightly
negative). **Interpretation:** the raw +61 % is a **location confound** —
sharp boundaries happen to sit next to crimier blocks (baseline ≈ 0.72 vs
0.43), not because the wall itself channels crime. The **bypassable**
internal-sharp edges even carry the *highest* raw rate, which crime tracks
location, not walls. Across attributes the corrected effect is a **null**:
Break-and-Enter behaves as an **interior** crime, not an edge crime.

This is an honest, defensible finding, and it is what the panel surfaces
directly next to the raw number so the two can't be confused.

---

## 6. Dashboard (current state)

Run:
```
PYTHONPATH=. /opt/anaconda3/bin/python -m streamlit run Dashboard/app.py \
  --server.port 8533 --server.headless true
```
After editing `pipeline/config.py`, **fully restart** the server (Streamlit
caches imported submodules; hot-reload won't pick up config changes).

**Views:** *How it works · Map · Sharp boundaries · Boundary strength ·
Persistence · Filtration · Regions · Crime map · Statistics & data.*

- **Map** — one shared interactive map with toggleable layers (Streets,
  Boundary strength, Sharp boundaries, Filtration patches, Regions, Crime
  density, Attribute nodes, Boundary hover) + the **Boundary × crime panel**
  (§5). Locked to the last run's attribute.
- **Persistence** — forest diagram, branch barcode, gap-size bars, **MST on
  map**, merge tree. Edges/lines are drawn **centroid-to-centroid**; large
  irregular blocks therefore show long lines (see §7).
- **Filtration** — drag the difference level τ and watch blocks fuse into
  patches (the H0 filtration live); "snap τ to the heuristic threshold" makes
  the patches equal the region partition.
- **Regions** — dominant region (grey), carved-out enclaves (coloured),
  region walls (red), + per-region gradient; colour blocks by region /
  property value / building age.
- **Crime map** — kernel-density heatmap + crime-on-boundary overlays.
- **Statistics & data** — sharpness histogram, crime-vs-sharpness scatter,
  crime-match funnel, data summary, run history, CSV downloads.

Sidebar controls: boundary **attribute** (value / age / zoning / all),
`outlier_sd_trim`, **crime type** (Break and Enter), fallback-match toggle,
boundary-threshold mode, **RUN PIPELINE**.

---

## 7. Known data-geometry caveat (block centroids)

Because a block is a *street face*, a handful are abnormally large/irregular
(e.g. `BLK_01824` is a 738 m-tall arterial superblock — taller than 99.7 %
of blocks — whose centroid falls **outside its own polygon**). Two
consequences on centroid-based visuals:
1. its centroid can land ~20 m from a neighbour's, showing as "two dots on
   top of each other";
2. a real shared border (verified 0 m polygon gap) drawn centroid→centroid
   becomes a long line that visually crosses intervening blocks, looking like
   an edge to a non-adjacent block.
The adjacency is correct; the centroid is just a poor summary point for such
blocks. (Boundary edges also store the true `segment_midpoint`, which could
be used instead of centroids to remove the illusion.)

---

## 8. Key design decisions

1. **Region-agnostic framework.** Every city-specific constant (CRS/UTM zone,
   `ZONING_PREFIX_MAP`, even/odd address side, raw filenames) lives in one
   `REGION` block in `config.py`. Stages hardcode nothing.

2. **No `eps1` spatial radius.** Adjacency comes from shared street segments,
   so the graph is the **complete** adjacency graph — no centroid-distance
   edge filter. Centroid distance is still recorded per edge as QA metadata.

3. **Two dissimilarity computations, on purpose.** Stage 2 collapses value/
   age/zoning into one weighted-Euclidean `sharpness_weight` (for the crime
   graph, reference-study compatible); Stage 5 keeps three separate
   normalized [0,1] dissimilarities + mean (for the forest filtration). They
   answer different questions and are allowed to differ (e.g. zoning: L2 in
   Stage 2, TV distance in Stage 5).

4. **Value transform = `raw`, committed.** Property value is heavy-tailed
   (skew ≈ 22; a $1 B mega-block vs a ~$2 M median), but `d = |Δ|/max` is
   already bounded and relative, so only ~8 % of borders saturate (genuine
   mega-block-vs-houses cliffs). `winsor ≈ raw` (r = 0.99, redundant); `log`
   over-compresses (~85 % of borders collapse to ≈0). So `raw` is the default;
   `winsor`/`log` stay as CLI-only options.

5. **`single_gap` threshold, parameter-free.** The committed break rule is
   the single largest gap in the merge heights (τ = its midpoint) — no
   `break_dominance` to hand-tune. `gap` and `percentile` remain as alternate
   modes.

6. **Crime mapping re-pointed + hundred-block fix.** Crime is joined onto the
   boundary network (not TDA-classified segments), carrying `sharpness_weight`
   + geometry with no topological assumptions baked in. The VPD `10XX`
   wildcard parser fix took name-matching from **0 % → 91.2 %**.

7. **Geocoding-key fix + report-year dedup (Stage 0).** The reference geocoded
   parcels by `FROM_CIVIC_NUMBER` (with a `TO` fallback). That is
   **backwards**: `TO_CIVIC_NUMBER` is the **street number**;
   `FROM_CIVIC_NUMBER` is the **unit/suite** number for stratified condos
   (90.8 % of buildings have many `FROM` values sharing one `TO`; e.g. *1128
   Hastings St W* has 443 units). The old logic mis-located **every condo**.
   Fixed to use `TO` (with `FROM` only as a blank-`TO` fallback), and only the
   latest `REPORT_YEAR` roll is geocoded (the raw file stacks 7 years,
   inflating counts ~7×).
   **Impact:** parcels geocoded 1,448,001 → **214,593**; mean parcels/block
   339 → **50.4**. Property value `v_raw` moved > 5 % on 59.5 % of blocks.
   Downstream, the previously-"sharp" value boundaries were largely an
   **artifact of the mis-geocoding** — with correctly-located parcels,
   Vancouver's value/age transitions are **gradual, not cliff-like**.

8. **Zoning reclassification (Stage 0).** The old `ZONING_PREFIX_MAP`
   predated Vancouver's rezoning and dumped R1-1 (68 K parcels), R3/R4/R5/RA
   into "other" (36.6 % of parcels). Rebuilt (generic `R`→residential,
   `CD`/`FCCDD` before `C-`): "other" 36.6 % → 0 %, mean block residential
   share 0.19 → 0.79.

---

## 9. Verified run numbers (Vancouver, current build)

- **Blocks:** 4,308 · **parcels geocoded:** 214,593 (mean 50.4/block) ·
  **adjacency edges:** 9,561 · **boundary edges:** 9,299 · **street
  segments:** 10,513.
- **Median boundary dissimilarity:** value 0.159 · age 0.252 · zoning 0.000 ·
  all 0.179.
- **Crime (B&E):** 4,872 mapped (91.2 % name-matched: 61 direct +
  4,381 tiebreak + 430 fallback); ~4,494 on edges (Equal).
- **Zoning run (`single_gap`):** τ = 0.889, 2 branches, 36 regions
  (largest 4,196), 140 regional walls; sharp segments = 140 walls +
  ~498 bypassable, ~8,669 gentle.
- **Boundary × crime:** raw sharp/interior ≈ 0.729/0.453 = **1.61× (+61 %)**;
  baseline-corrected ≈ **null** (a location confound). B&E is an interior
  crime.

---

## 10. Scope: what is intentionally *not* here

- **H1 (loops).** Only H0 (components/boundaries) is computed. H1 would be
  added only to ask "do sharp boundaries form rings enclosing neighbourhoods?"
- **GUDHI standard-persistence pairing.** Union-find computes the MST/H0
  directly and keeps edge identity (which GUDHI's pairs discard), so GUDHI is
  not used.
- Any earlier illustrative absolute-difference boundary map (superseded by
  the normalized Stage 5 network).

---

## 11. Discussion log

- **2026-07-03/04** — Reconciled the reference's "+67 % on boundaries":
  reproduced it as a raw rate ratio (+61 %) and showed it is a **location
  confound** — baseline-corrected, the sharp-vs-interior effect is a null;
  B&E is an interior crime. Added the per-run **Boundary × crime panel** to
  the Map view. Fixed the VPD `10XX` hundred-block parser (0 % → 91.2 %
  name-matched). Documented the large-block centroid caveat (§7).
- **2026-06-22** — Methodology audit + fixes: geocoding-key bug
  (`TO` vs `FROM`) + report-year dedup (parcels 1.45 M → 215 K); zoning
  reclassification ("other" 36.6 % → 0 %); committed value transform to
  `raw`; recognised value/age transitions as genuinely gradual.
- **2026-06-15** — Replaced standard H0 + single-gap-only with the **forest
  filtration** (Brantingham Steps 3–5): recursive/parameter-free break
  finder on the MST merge subsequence; one death per branch at its terminal;
  spatially-embedded diagram (`persistence_forest.csv`); Stage 7 regions +
  gradients. Dropped GUDHI in favour of union-find (keeps edge identity).
- **2026-06-12** — Formalised the framework quantity: **normalized boundary
  dissimilarity** (`|Δ|/max` for value/age, TV distance for zoning, mean for
  all); added `stage5_boundary_network.py` + the "Boundary attribute" radio.
- **2026-06-11** — Confirmed the block storage model (polygons in
  `blocks.geojson`, positional `BLK_xxxxx` IDs, attributes/crime in separate
  `block_id`-keyed tables). Started this documentation file.
