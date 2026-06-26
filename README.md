Urban Crime × Socioeconomic-Boundary Framework
===============================================

A region-agnostic pipeline + dashboard that ingests open municipal data
(street network, property assessments, crime records), builds a graph of
city blocks weighted by socioeconomic "sharpness" (how different adjacent
blocks are in value, building age, and zoning), and maps crime onto the
street network.

It reproduces the **data-processing, cleaning, transformation,
crime-mapping, and map-visualisation / interaction** layer of the original
Vancouver study, **up to but not including** its Persistent-Homology / TDA
analysis — leaving a clean base for a different downstream methodology.

Everything specific to one city/province lives in a single `REGION` block
in `pipeline/config.py`. Point it at another province by editing that
block and supplying raw files with the documented schema.

Pipeline stages
---------------

| Stage | Module | Purpose |
|-------|--------|---------|
| 0 | `pipeline/stage0_data_prep.py` | Polygonise the street network into blocks; geocode parcels to blocks; derive adjacency, centroids; standardise crime data (source CRS → WGS 84); map street segments (with real endpoint geometry). |
| 1 | `pipeline/stage1_attributes.py` | Per-block normalised attributes: value `v_hat`, age `a_hat`, zoning vector `z_vec` (outlier trimming + min-max). |
| 2 | `pipeline/stage2_sharpness.py` | Weighted-Euclidean socioeconomic sharpness `w(A,B)` for each adjacent block pair. |
| 3 | `pipeline/stage3_graph.py` | Assemble the full block-adjacency graph (sharpness edges + centroid geometry) and report graph-health diagnostics. |
| 4 | `pipeline/stage4_crime_mapping.py` | Map each crime of the selected type to a street segment (direct / proximity / fallback tiers) and aggregate counts onto the graph edges. |

`pipeline/config.py` holds all configuration; `pipeline/run_store.py`
persists each run as JSON in `runs/`.

There is **no spatial-radius (`eps1`) parameter** — block adjacency comes
directly from shared street segments, so the graph is the complete
adjacency graph. (Centroid distance is still recorded per edge, via a
region-independent haversine, as QA metadata.)

Quick start
-----------

```bash
python -m pip install -r requirements.txt
python -m streamlit run Dashboard/app.py
```

Raw inputs ship in `raw_data/` (searched first, then `data/raw/`, then
`data/`). Derived files land in `data/derived/`, per-run processed files
in `data/processed/`, and standalone Leaflet maps in
`data/processed/external_maps/`.

Dashboard
---------

The map is the centerpiece — a large interactive map (scroll to zoom,
drag to pan) with a base-map selector (**OpenStreetMap / Light / Dark**)
and layer toggles:

- **All streets** — the complete street network drawn from real segment
  geometry; grey segments have 0 crimes, so every street is visible.
- **Crime intensity** — streets coloured by crime count (1 / 2–3 / 4–6 / 7+).
- **Crime hotspots** — sized markers at segment midpoints.
- **Block value nodes** — each block's centroid coloured by its average
  (trimmed-mean) property value, with the dollar value in the hover.

Controls (sidebar): attribute weights (Equal / Value / Age / Zone /
Custom), outlier-trim, crime type, fallback-match toggle, and **RUN
PIPELINE**. Collapsible panels below the map hold supporting charts
(sharpness histogram, crime-vs-sharpness, match funnel), a data summary,
run history, CSV downloads, and a standalone-map export.

Adapting to another province
-----------------------------

Edit the `REGION` block in `pipeline/config.py`:

- `REGION_NAME` — label shown in the dashboard.
- `PROJECTED_CRS` — the local UTM zone (for accurate centroids).
- `CRIME_SOURCE_CRS` — CRS of the raw crime X/Y columns.
- `RAW_FILES` — accepted filenames for each raw input.
- `ZONING_PREFIX_MAP` / `ZONING_CATEGORIES` — that province's zoning codes
  → broad land-use categories.
- `EVEN_NUMBERS_ON_SOUTH_EAST` — address-numbering convention.

Then drop the raw files into `raw_data/`. Expected schemas:

- **segments.csv** — `id`, `hblock`, `neighbors` (junction-id pair),
  `latitude`, `longitude`.
- **junctions.csv** — `id`, `latitude`, `longitude`.
- **property tax** (`;`-delimited) — `FROM_CIVIC_NUMBER`/`TO_CIVIC_NUMBER`,
  `STREET_NAME`, `ZONING_DISTRICT`, `CURRENT_LAND_VALUE`,
  `CURRENT_IMPROVEMENT_VALUE`, `YEAR_BUILT`.
- **crime** — `TYPE`, `YEAR`/`MONTH`/`DAY`/`HOUR`, `HUNDRED_BLOCK`,
  `NEIGHBOURHOOD`, `X`, `Y`.

No stage hardcodes a region constant — they all read from config.

---

Migration notes (vs. the original study)
-----------------------------------------

**Recreated:** Stages 0–3 (data prep, attributes, sharpness, graph) plus a
crime-mapping stage adapted from the original Stage 8 (it joins crime
counts onto the spatial graph instead of TDA-classified segments).

**Excluded — Persistent Homology / TDA:** H0/H1 persistence, automatic
`eps2` threshold derivation, boundary/interior classification, R-ratio,
permutation and null-model tests, sensitivity tables, and the `gudhi` /
`kaleido` dependencies.

**Also removed in this framework:** the `eps1` spatial-radius parameter
(and its hardcoded-latitude distance approximation), and every
region-specific constant that used to be inlined in the stage code (now in
config).

**Verification:** runs end-to-end on the shipped Vancouver data — 4,308
blocks, 1,448,001 parcels matched, 9,441 sharpness/adjacency edges (36
components), 10,513 street segments, 4,872 Break-and-Enter crimes mapped.
