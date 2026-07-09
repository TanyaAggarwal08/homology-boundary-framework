# Project Documentation

Complete reference for the data model, pipeline, formulas, results and design
decisions of the `research_code` project. Written to be enough, on its own, to
reproduce the method and write the paper.

Last updated: 2026-07-08.

---

## 1. What this project is

A region-agnostic pipeline + Streamlit dashboard that:

1. ingests open municipal data (street network, property assessments, parcel
   polygons, crime records);
2. builds a graph of city **blocks** and, for every pair of adjacent blocks,
   quantifies how *different* they are in **property value**, **building age**
   and **zoning** — measured from the parcels that actually **face the shared
   street** (the **frontage** method), giving a normalized **boundary
   dissimilarity** per street segment;
3. runs a **forest filtration** (a modified 0-dimensional persistent homology)
   over that boundary network to find natural **regions** and the **sharp
   boundaries** between them; and
4. maps **Break-and-Enter** crime (and other crime types) onto the street
   segments and characterises how crime is organised **around** those sharp
   boundaries — on the seam, by land-use transition type, and as a signed
   distance profile.

**Primary study region:** Vancouver (2020 open-data snapshot). Every
city-specific constant lives in one `REGION` block in `pipeline/config.py`, so
another city can be onboarded by editing that block and supplying raw files with
the documented schema.

**Two representations of a block (important).** The pipeline keeps *two* views:
- a **block-level ("centroid") representation** — each block collapsed to one
  point with area-weighted value/age/zoning (Stage 1). Used for the *sharpness*
  crime graph and the attribute-node overlay.
- a **frontage representation** — each street segment scored by the parcels
  fronting it on each side (Stage 5, `frontage_*`). Used for the *boundary
  dissimilarity*, the filtration, regions and every crime-vs-boundary result.

The frontage representation **superseded** the earlier centroid-based boundary
computation (old `stage5_boundary_network.py`, removed) because block-average
zoning washes out street-facing structure — see §4.6 and §8.

---

## 2. Data sources (raw inputs)

All raw files live in `raw_data/`. Source: Vancouver Open Data (2020 roll).

| File | Rows | Key columns used |
|------|------|------------------|
| `segments.csv` | 10,513 | `id`, `hblock`, `neighbors` (junction-id pair), `length_metres`, `traffic_*`, `land_uses`, `latitude`, `longitude` |
| `junctions.csv` | 6,179 | `id`, `latitude`, `longitude`, environmental counts (`transit_count`, `rapid_transit_count`, `retail_count`, `stores_count`, `schools_count`, `graffiti_count`, …) |
| `property-tax-report.csv` (`;`-delimited) | 1,551,082 stacked (7 report years 2020–2026) | `LAND_COORDINATE`, `REPORT_YEAR`, `TO_CIVIC_NUMBER` (**street number**), `FROM_CIVIC_NUMBER` (**unit/suite #**), `STREET_NAME`, `ZONING_DISTRICT`, `ZONING_CLASSIFICATION`, `CURRENT_LAND_VALUE`, `CURRENT_IMPROVEMENT_VALUE`, `YEAR_BUILT` |
| `property-parcel-polygons.csv` (`;`-delimited) | ~112 K | `TAX_COORD`, `Geom` (parcel polygon GeoJSON), `geo_point_2d`, `CIVIC_NUMBER`, `STREETNAME` |
| `crimedata_csv_AllNeighbourhoods_2020.csv` | 37,511 | `TYPE`, `YEAR/MONTH/DAY/HOUR`, `HUNDRED_BLOCK`, `NEIGHBOURHOOD`, `X`, `Y` (UTM 10N) |

**Crime privacy masking.** VPD masks the hundred-block: the last two digits are
wildcarded (`10XX GRANVILLE ST`), ~10 % of records read `OFFSET TO PROTECT
PRIVACY`, and violent "Offence Against a Person" records are fully geo-masked
(0 mappable). Only property-type crimes have usable coordinates. Break-and-Enter
is the primary analysed type (the crime a *property* boundary could plausibly
affect); the method generalises to any type (e.g. Theft of Vehicle — §5.3).

**Crime-type counts (mappable, 2020):** Theft from Vehicle 10,431 · Other Theft
8,649 · Mischief 6,107 · Break-and-Enter Commercial 2,788 + Residential/Other
2,084 (= **4,872** combined "Break and Enter") · Theft of Bicycle 1,987 · Theft
of Vehicle 854.

---

## 3. The block & parcel data model

### 3.1 `data/derived/blocks.geojson` — authoritative block geometry
- GeoJSON `FeatureCollection`, **4,308 features** (one per block).
- Each feature: `properties = {"block_id": "BLK_00000"}` + a `Polygon` geometry
  (`(lon, lat)` ring). CRS **EPSG:4326** (WGS 84).
- Only `block_id` is on the geometry; all other attributes join by `block_id`.

**How blocks/IDs are made (Stage 0).** Street segments (junction→junction lines)
are fed to `shapely.ops.polygonize()`, which returns every closed face of the
street network. **A block = a face of the planar street graph.** IDs are
positional by polygonize order: `BLK_00000` … `BLK_04307`. `block_id` is a
positional index, not a meaningful code (renumbers if street data changes). A
few blocks are abnormally large/irregular (school+park superblocks, arterial
lots); their centroids can be unrepresentative — see §7.

### 3.2 Companion tables (joined by `block_id`)
| File | Columns | Meaning |
|------|---------|---------|
| `data/derived/block_centroids.csv` | `block_id, lat, lon` | one representative point per block (UTM centroid → WGS 84) |
| `data/derived/block_adjacency.csv` | `block_a, block_b` | block pairs sharing a street segment (the graph edges) |
| `data/derived/street_segments_mapped.csv` | `segment_id, street_name, block_a, block_b, midpoint, lat1/lon1/lat2/lon2` | each street segment with real endpoints + the two blocks it separates |
| `data/processed/block_attributes.csv` | `block_id, v_raw, v_hat, a_raw, a_hat, z_vec, zoning_categories, …` | block-level ("centroid") attributes (Stage 1) |

### 3.3 `data/derived/parcels_2020.geojson` — exact 2020 parcels
Built by `pipeline/parcels_2020.py` (Step 1 of the polygon rebuild): the 2020
tax roll joined to real parcel polygons.
- Join key: tax `LAND_COORDINATE` == polygon `TAX_COORD` (int-normalised; 99.9 %
  unique, 98.8 % of polygons covered by a 2020 tax row). Parcels created after
  2020 are dropped (out of scope; crime data is 2020).
- Strata/condo units on one parcel are aggregated up to the parcel: `value_total`
  = Σ(land+improvement) over units; `year_built` = modal; `zoning_category` =
  modal `ZONING_DISTRICT` → land-use class.
- **92,639 parcels** with polygon geometry, `value_total`, `age_2020`,
  `zoning_district/category`, `area_m2`, `lat/lon`, `n_units`.

---

## 4. Pipeline stages (what "RUN PIPELINE" does)

| Stage | Module | Output(s) | Purpose |
|-------|--------|-----------|---------|
| 0 | `stage0_data_prep.py` | `blocks.geojson`, `parcels.csv`, `block_adjacency.csv`, `block_centroids.csv`, `vpd_crime.csv`, `street_segments_mapped.csv` | Polygonise blocks; block-geocode parcels; standardise crime; map street segments w/ real endpoints. |
| — | `parcels_2020.py` | `parcels_2020.geojson/.csv` | 2020 tax roll ⋈ parcel polygons (the exact parcels; §3.3). Built once, cached. |
| 1 | `stage1_attributes.py` | `block_attributes.csv`, `zoning_categories.json` | Block-level ("centroid") value `v_hat`, age `a_hat`, zoning vector `z_vec`. |
| 2 | `stage2_sharpness.py` | `sharpness_{config}.csv` | Weighted-Euclidean **sharpness weight** per adjacent pair (feeds the crime graph). |
| 3 | `stage3_graph.py` | `graph_{config}.csv` | Assemble the full adjacency graph + geometry + health stats. |
| 4 | `stage4_crime_mapping.py` | `crimes_mapped_*`, `segment_crime_counts_*` | Map each crime of the selected type to a street segment; aggregate counts onto edges. |
| 5 | `frontage_edges.py` + `frontage_boundary.py` | `frontage_edges.csv`, `boundary_network.csv` | **Frontage boundary dissimilarity** — per-street contrast of the parcels facing each side (§4.6). Replaces the old centroid Stage 5. |
| 6 | `stage6_persistence.py` | `persistence_forest.csv`, `persistence_h0.csv`, `boundary_classified.csv` | **Forest filtration + branch-terminal persistence**; sharp/gradual classification (§4.7). |
| 7 | `stage7_regions.py` | `region_assignments.csv`, `region_summary.csv`, `region_boundaries.csv` | **Read off regions + gradients**; walls vs bypassable (§4.8). |

### 4.1 Stage 0 — data preparation
- **Blocks**: `polygonize` the junction→junction street lines (§3.1).
- **Parcel block-geocoding (for Stage 1)**: each tax row is placed on a block by
  its **street number** (`TO_CIVIC_NUMBER`) + `STREET_NAME`, using the even/odd
  side convention (`EVEN_NUMBERS_ON_SOUTH_EAST = True`). Only the latest
  `REPORT_YEAR` roll is used. (See §8.7 for why `TO`, not `FROM`.)
- **Zoning category** per parcel: `ZONING_DISTRICT` → broad land use via
  `ZONING_PREFIX_MAP` (longest prefix first: `CD`/`FCCDD`→*mixed* before `C-`→
  *commercial*; generic `R…`→*residential*).
- **Crime**: reproject `X/Y` UTM 10N → WGS 84; keep type, date, hundred-block.
- **Street segments**: store real endpoints + midpoint + the two adjacent blocks.

### 4.2 Stage 1 — block-level ("centroid") attributes
For each block, group its parcels and compute three block attributes. **This is
the "centroid" representation** — one value per block, still used for the
sharpness crime graph (Stage 2) and the attribute-node map overlay, but **no
longer for the boundary dissimilarity** (that is now frontage-based, §4.6).

- **Property value** `v_raw` = outlier-trimmed mean of assessed value
  (land+improvement); trim drops parcels >`OUTLIER_SD_TRIM` (default 1.3) SD from
  the block mean; then min-max normalise → `v_hat ∈ [0,1]`.
- **Building age** `a_raw` = trimmed mean of `2020 − YEAR_BUILT`; min-max → `a_hat`.
- **Zoning composition** `z_vec` = **area-weighted fraction vector** over land-use
  categories. For block *B*, category *c*:
  ```
  z_c(B) = (area of parcels in B zoned c) / (total parcel area in B)
  ```
  (parcel-count fallback), renormalised to sum 1 (a point on the simplex). The
  category order is fixed for every block, from `zoning_categories.json`:
  `[commercial, industrial, institutional, mixed, residential]` (5 classes;
  post-reclassification "other" is ~0 %). Example: `BLK_00002 = [0,0,0,0,1.0]`
  (100 % residential).

> This is the "**how zoning is calculated for the centroid**" answer: it is the
> block's *area-weighted* land-use mixture over all its parcels — a single
> composition vector per block. The frontage method (§4.6) instead builds a
> *length-weighted* composition from only the parcels facing a particular street.

### 4.3 Stage 2 — sharpness weight (the crime graph)
Collapses the three block attributes of an adjacent pair into one scalar via a
weighted Euclidean distance:
```
w(A,B) = √( α·Δv² + β·Δa² + γ·‖Δz‖² )
```
with convex weights (`WEIGHT_CONFIGS`: Equal ⅓,⅓,⅓ primary; Value/Age/Zone Only).
`sharpness_weight` feeds crime mapping (Stage 4) and the crime-vs-sharpness
scatter. (Stage 2 uses **L2** zoning distance; the frontage boundary uses **TV**
distance — §4.6 — on purpose; see §8.3.)

### 4.4 Stage 4 — crime → street mapping
Each crime of the selected type is attached to a street segment via a three-tier
funnel: **direct** (parse the masked hundred-block `10XX GRANVILLE ST` to a
street name; unique segment match) → **proximity tiebreak** (nearest same-name
segment) → **fallback spatial** (nearest segment by coordinates). The hundred-
block parser (`(\d+)(X*)\s+(.+)`, dropping `OFFSET TO PROTECT PRIVACY`) took
name-matching from 0 % → 91 %.

**Verified (B&E):** 4,872 crimes → 61 direct + 4,381 tiebreak + 430 fallback =
4,872 mapped (91 % name-matched), landing on 2,624 distinct segments.

### 4.5 (parcels_2020) — the exact 2020 parcel file
See §3.3. Prerequisite for the frontage stage; built once and cached.

### 4.6 Stage 5 — FRONTAGE boundary dissimilarity (the framework quantity)
Instead of collapsing a block to a centroid, each **street segment** is scored by
the parcels that actually **face it** on each side. `frontage_edges.py`:

1. **Assign** every 2020 parcel to a block (point-in-polygon on its interior
   point).
2. **Frontage length.** For a block's bounding segments, a parcel *fronts* a
   segment `S` if its boundary runs within `FRONT_BUFFER_M = 16 m` of `S`; the
   **frontage length** = metres of the parcel boundary lying along `S` (boundary
   ∩ buffer(S), projected onto `S`). A mid-block lot fronts one street; a corner
   lot two (long + short face, measured separately); a whole-block parcel fronts
   all its streets. Guards: drop frontages < `MIN_FRONT_M = 3 m`; keep the
   nearest segment as a floor so no parcel is orphaned.
3. **Adaptive-buffer recovery (fix a).** If a segment **side caught zero parcels**
   at 16 m — but the block *has* parcels — widen that side's buffer in 8 m steps
   up to `FRONT_BUFFER_MAX_M = 40 m` (≈ block depth) until the set-back parcels
   are found. This recovers boundaries on **wide arterials + set-back
   developments** (buildings behind parking/plaza) that the fixed buffer silently
   dropped. Sides whose block genuinely has no parcels (parks, rail) stay empty.
   **565 sides recovered**; both-sides coverage 90 % → **94.9 %**.
4. **Aggregate each side** over its facing parcels, **length-weighted**:
   - value / age: `Σ(xᵢ·lenᵢ) / Σ(lenᵢ)` (length-weighted mean)
   - zoning: composition vector = fraction of the side's frontage **length** in
     each of the 6 config categories `[residential, commercial, industrial,
     mixed, institutional, other]`.
5. **Edge value = contrast of the two sides** (all ∈ [0,1]):
   ```
   d_value  = |value_A − value_B| / max(value_A, value_B)
   d_age    = |age_A   − age_B|   / max(age_A, age_B)
   d_zoning = ½ · Σ_c | z_c(A) − z_c(B) |          (total-variation)
   d_all    = mean of the available components
   ```

`frontage_boundary.py` collapses the per-segment `frontage_edges.csv` to one row
per adjacent block **pair** (the graph edge the filtration needs), combining a
pair's multiple segments by a **frontage-length-weighted mean**. Output
`boundary_network.csv`: `block_a, block_b, d_value, d_age, d_zoning, d_all,
boundary_strength, attribute` (`boundary_strength` = the selected attribute).

**Why frontage, not centroid.** A block that is residential overall can present a
mixed/commercial frontage on one street (e.g. a CD/condo strip on the arterial,
houses on the side streets). Block-average zoning (§4.2) scores that seam as
0; the frontage sees the real residential↔mixed contrast. Switching from
centroid to frontage took the zoning field from ~1 region to a structured field
with real seams; it is also what makes the transition-type analysis (§5.3)
faithful to what created each sharp edge.

**Verified (Vancouver, zoning):** 9,943 adjacency segments → **9,102 pair edges**;
median `d_zoning` = 0.000 (most adjacent blocks share land use); `d_value`
median 0.24, `d_age` 0.26; each component's max = 1.0.

### 4.7 Stage 6 — forest filtration & branch-terminal persistence
The boundary network is a weighted graph (nodes = blocks, edges weighted by
`boundary_strength`). We run a modified **0-dimensional persistent homology**:

- **Why not standard H0?** Kruskal/union-find over edges sorted low→high `d`
  *is* H0 = single-linkage; it records a death at **every** merge (~4,200 tiny
  bars, real boundaries lost). (`persistence_h0.csv` keeps this as a contrast.)
- **Forest filtration.** Group merges into a few **branches** split by a natural
  break in the sorted merge heights, and fire **one death per branch** at its
  terminal (highest-`d`) edge.
- **Finding the break (`THRESHOLD_MODE`):** `single_gap` (default, parameter-
  free) — the single largest gap in the MST merge heights, τ = its midpoint;
  `gap` (recursive dominant-gap, carries `break_dominance`); `percentile` (top
  `(100 − SHARP_PERCENTILE)`% of edges).
- **Branch-terminal persistence** records `birth`, `death`, `persistence`, and
  the terminal edge's **location** → `persistence_forest.csv` is a spatially-
  embedded persistence diagram.
- **Classification:** every edge gets `branch` and `is_sharp = d ≥ sharp_threshold`
  → `boundary_classified.csv`. Applied to **all** adjacency edges, not just MST
  edges — so 81 % of the sharp edges are *bypassable* (sharp non-tree edges the
  MST skipped), which only exists because the whole graph is classified.

**Verified (Vancouver, zoning, `single_gap`):** τ = **0.837** → 2 branches;
**734 / 9,102 sharp (8.1 %)** after the adaptive-buffer recovery (was 623 before;
+111 recovered set-back boundaries).

### 4.8 Stage 7 — regions and their gradients
- **Regions** = connected components of the **full graph after removing sharp
  edges** (`d ≥ τ`). Each region is a maximal block set with no internal sharp
  boundary.
- **Boundaries** = the sharp edges, each carrying its dissimilarity + midpoint.
  A sharp edge whose two blocks fall in **different** regions is a **regional
  wall**; a sharp edge **inside** one region (a gentler detour exists) is an
  **internal sharp / bypassable** edge.
- **Gradient** = per-region internal-dissimilarity profile.

**Verified (Vancouver, zoning):** **28 regions** — one dominant region of ~4,237
blocks + a few multi-block enclaves + singletons; **89 inter-region walls**.

### 4.9 The filtration in plain terms
The city is dots (blocks) joined by links carrying `d ∈ [0,1]`. Raise a
"difference level" from 0→1; glue any two blocks whose link is below it. Similar
blocks fuse first; the last links to fire are the high-`d` seams. The single
biggest jump in the merge heights sets the break τ; removing the above-τ links
leaves the **regions**, and the removed links are the **boundaries**, each with a
persistence certificate (the level at which two parts first refused to merge) —
that certificate is what makes it persistent homology, not k-means.

---

## 5. Results (the analysed cases)

All results below are for the **zoning** attribute (the run of primary interest)
and Break-and-Enter unless stated. Reproducible scripts live in `results/`; a
running findings log is in `results.md`.

### 5.1 Regions: sharp boundaries are lines, not loops
Zoning yields **one dominant region + small enclaves** (§4.8), not a tiling.
Reason: (i) 70.5 % of adjacent pairs have `d_zoning = 0` (same land use), so the
residential fabric fuses at once; (ii) sharp zoning edges form **lines**
(corridors), not **closed loops**, and a line does not disconnect a planar
graph — the residential fabric wraps around a corridor's ends. Splitting the map
would require the walls to *enclose* an area (an **H1** question, out of scope).
So H0 correctly reports *where* the walls are without carving the city into many
regions.

### 5.2 Boundary × crime: sharp vs interior
At the run's τ, classify every segment wall / bypassable / interior and count
B&E. Shown in the Map tab's **Boundary × crime** panel.
- **Raw rate:** sharp ≈ 0.63 vs interior ≈ 0.47 crimes/segment (≈ +35 %); this
  reproduces the reference's "more crime on boundaries" as a raw ratio. The level
  gap is largely a **location** effect (sharp seams sit next to commercial
  blocks), so read *shape*, not height (§5.4).
- **Segments with vs without crime:** of 623–734 sharp segments, **195 have any
  B&E, 428 have none (31 %)**; of 8,033 interior segments, **2,056 have any,
  5,977 none (26 %)**. Most segments carry no B&E; sharp are only slightly more
  likely to have any.

### 5.3 Crime by land-use transition (sharp boundaries only)
Each sharp zoning boundary is labelled by the two blocks' **frontage** dominant
land use (residential↔commercial, commercial↔mixed, …) — read from the same
frontage data that produced the sharpness, **not** the block-average (which
otherwise produced 128 spurious "residential↔residential" sharp edges). Ranked by
crime per segment (`results/`… dashboard **Zoning transitions** tab):

| transition (B&E) | segments | crime/seg |
|---|---:|---:|
| **commercial ↔ mixed** | 98 | **1.61** |
| commercial ↔ residential | 105 | 0.45 |
| industrial ↔ mixed | 24 | 0.42 |
| industrial ↔ residential | 65 | 0.40 |
| commercial ↔ industrial | 22 | 0.36 |
| mixed ↔ residential | 293 | 0.35 |

commercial↔mixed carries ~4–5× the per-segment B&E of any other type (and the
largest crime share), while mixed↔residential is the *most common* seam (47 %)
but the *lowest* rate. **The transition signature is crime-type specific:** for
**Theft of Vehicle** the ranking flips to industrial-facing seams
(industrial↔mixed 0.33, industrial↔residential 0.26 top; commercial↔mixed drops
to 3rd), consistent with vehicle theft favouring industrial/low-surveillance
edges vs B&E favouring commercial cores.

### 5.4 Pooled distance-from-boundary crime profile
Align every sharp boundary at a common origin; assign each nearby segment a
**signed graph-step distance** (negative = toward the higher-intensity/commercial
side, positive = residential; K=3); pool and average crime per band
(`results/distance_profile.py`, `distance_profile.{csv,svg,png}`).

Mean B&E per segment by signed distance:

| sd | overall | commercial↔mixed | commercial↔residential | mixed↔residential |
|---:|---:|---:|---:|---:|
| −1 | 0.65 | 1.52 | **0.68** | 0.43 |
| 0 | 0.62 | **1.55** | 0.42 | 0.36 |
| +3 | 0.58 | 1.19 | 0.44 | 0.35 |

Reading (interpret **shape**, not height — the level gaps are location):
- **Overall:** near-flat (~0.55–0.65), faint rise near the seam on the intense
  side — because the dominant type is flat (below).
- **commercial↔mixed:** a real **asymmetric** signature — an elevated plateau on
  the commercial side and seam (−2..0 ≈ 1.5) that **decays into the mixed side**
  (+1→+3: 1.36→1.19). Crime sits on/near the seam and the commercial side.
- **commercial↔residential:** peaks **one step off** the seam (−1) on the
  commercial side, dipping at the seam (noisier, n=118).
- **mixed↔residential (47 % of seams):** **flat** — no boundary organisation,
  pure ambient location crime. This flatness is the confound test and it drags
  the overall curve flat.
- **Land-use coincidence:** the seam/−1 bands are where mixed+commercial frontage
  peaks (sd=0 → 34 % mixed, 19 % commercial; ±3 → ~70 % residential); the crime
  hump tracks the land-use hump.

**Net finding.** Once transition types are separated, crime *is* boundary-
organised for **commercial-facing seams** (an asymmetric gradient, high on the
commercial side, decaying into residential), while residential↔mixed seams are
flat. The absolute levels are locational; the *flat-vs-decaying shape* is what
location alone cannot produce.

---

## 6. Dashboard (current state)

Run:
```
PYTHONPATH=. /opt/anaconda3/bin/python -m streamlit run Dashboard/app.py \
  --server.port 8533 --server.headless true
```
After editing `pipeline/config.py`, **fully restart** the server.

**Views:** *How it works · Map · Sharp boundaries · Boundary strength ·
Persistence · Filtration · Regions · Crime map · Zoning transitions ·
Statistics & data.*

- **Map** — one shared interactive map, toggleable layers: Streets, Boundary
  strength, Sharp boundaries, Filtration patches, Regions, Crime density,
  **Crime points** (each incident at its exact lat/lon, white-haloed dots),
  **Parcels (2020)** (native mapbox fill of the exact parcel polygons, coloured
  by Zoning / Property value / Building age), Attribute nodes, Boundary hover.
  Plus the **Boundary × crime** panel at the top (§5.2, incl. segments with/
  without crime). Locked to the last run's attribute & crime type.
- **Zoning transitions** — sharp-boundary crime by land-use transition (§5.3),
  ranked bar chart (reliable types only) + table; follows the sidebar crime type.
- **Persistence / Filtration / Regions** — forest diagram, MST-on-map, merge
  tree; drag-τ filtration; dominant region + enclaves + walls.
- **Crime map** — kernel-density heatmap + overlays.
- **Statistics & data** — sharpness histogram, crime-vs-sharpness scatter,
  match funnel, run history, CSV downloads.

Sidebar: boundary **attribute** (value/age/zoning/all), `outlier_sd_trim`,
**crime type**, fallback-match toggle, threshold mode, **RUN PIPELINE**.

The former standalone "Parcels (2020)" tab (pydeck) was **folded into the Map**
as a layer so parcels can be seen alongside boundaries and regions.

---

## 7. Known caveats

1. **Block centroids.** A few blocks are large/irregular street faces (e.g.
   `BLK_01824`, a 738 m arterial superblock whose centroid falls outside its own
   polygon). Centroid-to-centroid visuals (Persistence MST-on-map) can show
   coincident dots or long lines that appear to cross intervening blocks; the
   adjacency is correct. The frontage boundary uses real segment geometry, not
   centroids, so it is unaffected.
2. **Graph-step distance (§5.4).** A step ≈ 110 m median (p90 215 m), but 4.5 %
   of segments > 250 m and max ~1 km — superblocks stretch some steps; the signed
   distance axis is approximate.
3. **Crime geocoding is hundred-block masked**, so fine distance bands are noisy;
   K=3 whole-segment bands are the right resolution (do not over-refine).
4. **Frontage buffer.** Recovery (§4.6.3) closes most one-sided dropouts, but
   sides whose block genuinely has no parcels (parks, rail) still drop out (a
   park has no zoning frontage).

---

## 8. Key design decisions

1. **Region-agnostic framework.** Every city-specific constant lives in one
   `REGION` block in `config.py`.
2. **No `eps1` spatial radius.** Adjacency = shared street segments (the complete
   adjacency graph); centroid distance is QA metadata only.
3. **Two dissimilarity computations, on purpose.** Stage 2 collapses value/age/
   zoning into one weighted-Euclidean `sharpness_weight` (crime graph); Stage 5
   keeps three separate frontage dissimilarities + mean (filtration). Zoning uses
   L2 in Stage 2 but **TV** in Stage 5.
4. **Frontage, not centroid, for boundaries.** Block-average zoning washes out
   street-facing structure; frontage scores each seam from the parcels facing it
   (§4.6). This is the central methodological choice.
5. **Adaptive-buffer recovery.** Set-back developments on wide arterials are
   recovered by widening a *missing* side's buffer to 40 m (§4.6.3): +111 sharp
   zoning boundaries, coverage 90 % → 94.9 %.
6. **Frontage-based transition labels.** Sharp edges are labelled by their
   frontage composition, not block-average — removing 128 spurious
   "residential↔residential" sharp edges (§5.3).
7. **`single_gap` threshold, parameter-free.** τ = midpoint of the single largest
   merge-height gap; `gap`/`percentile` are alternates.
8. **Value transform = `raw`, committed.** `d = |Δ|/max` is already bounded/
   relative; `winsor ≈ raw`, `log` over-compresses.
9. **Geocoding-key fix + report-year dedup (Stage 0).** `TO_CIVIC_NUMBER` is the
   street number; `FROM_CIVIC_NUMBER` is the unit/suite (90.8 % of buildings share
   one `TO` across many `FROM`; *1128 Hastings St W* has 443 units). Using `TO`
   (+ latest roll only) took block-geocoded parcels 1.45 M → **214,593** (mean
   339 → 50.4/block); the previously-"sharp" value boundaries were largely a
   mis-geocoding artifact — value/age transitions are genuinely gradual.
10. **Zoning reclassification.** Generic `R`→residential, `CD`/`FCCDD` before
    `C-`: "other" 36.6 % → ~0 %, mean block residential share 0.19 → 0.79.
11. **Crime is joined onto the boundary network** (not TDA-classified segments),
    carrying no topological assumptions; the hundred-block parser took name-
    matching 0 % → 91 %.

---

## 9. Verified run numbers (Vancouver, current build)

- **Blocks:** 4,308 · **adjacency edges:** 9,561 · **street segments:** 10,513.
- **Parcels:** block-geocoded (Stage 1) 214,593 (mean 50.4/block); **exact 2020
  parcels (frontage)** 92,639.
- **Frontage (zoning):** 9,943 adjacency segments → 9,102 pair edges; both-sides
  94.9 % (565 set-back sides recovered by adaptive buffer).
- **Crime (B&E):** 4,872 mapped (91 % name-matched), on 2,624 distinct segments.
- **Zoning run (`single_gap`):** τ = **0.837**, 2 branches, **734 sharp** (walls
  + bypassable) of 9,102, **28 regions** (largest ~4,237), 89 regional walls.
- **Sharp transition mix (frontage):** mixed↔residential 293 · commercial↔
  residential 105 · commercial↔mixed 98 · industrial↔residential 65 · … .
- **Top crime/seg (B&E):** commercial↔mixed 1.61; (Theft of Vehicle) industrial↔
  mixed 0.33.

---

## 10. Scope: what is intentionally *not* here

- **H1 (loops).** Only H0 (components/boundaries). H1 would test whether sharp
  boundaries form rings *enclosing* neighbourhoods (§5.1).
- **GUDHI standard-persistence pairing.** Union-find computes MST/H0 directly and
  keeps edge identity (which GUDHI discards), so GUDHI is not used.
- **Causal claims.** Crime results are descriptive (location vs shape); no causal
  identification is asserted.

---

## 11. Changelog

- **2026-07-08** — Adaptive-buffer recovery for set-back frontages (+111 sharp
  zoning boundaries; coverage 90 %→94.9 %). Built **crime-by-land-use-transition**
  analysis (frontage-labelled sharp edges; commercial↔mixed top for B&E,
  industrial for Theft of Vehicle) → "Zoning transitions" tab. Built the **pooled
  distance-from-boundary crime profile** (`results/distance_profile.py`, two-panel
  figure). Added the method-schematic figure. Folded the Parcels view into the Map
  as a layer; added a Crime-points layer and segments-with/without-crime to the
  Boundary × crime panel. Findings logged in `results.md`.
- **2026-07-04/05** — **Frontage refactor:** replaced the centroid boundary
  (`stage5_boundary_network.py`, removed) with the frontage method
  (`parcels_2020.py`, `frontage_edges.py`, `frontage_boundary.py`) — parcels
  facing each street, length-weighted, TV zoning; reverted zoning to config
  categories + TV. Built the exact 2020 parcel file (tax ⋈ polygons, 92,639).
- **2026-06-22** — Geocoding-key fix (`TO` vs `FROM`) + report-year dedup
  (parcels 1.45 M → 215 K); zoning reclassification ("other" 36.6 % → 0 %);
  committed value transform to `raw`.
- **2026-06-15** — Forest filtration (Brantingham Steps 3–5): parameter-free
  break finder, one death per branch, spatially-embedded diagram, Stage 7 regions.
- **2026-06-11/12** — Block storage model; normalized boundary dissimilarity
  formalised; documentation started.
