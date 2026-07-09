"""
Pipeline configuration.

This is a *region-agnostic* framework for relating socioeconomic block
attributes to crime incidence. Everything that is specific to a given
city / province lives in the ``REGION`` block below — point the pipeline
at a different province by editing that block (and supplying raw files
with the documented schema), nothing else.

The pipeline covers data preparation, attribute construction, sharpness
weighting, spatial-graph assembly, and crime-to-segment mapping. (The
Persistent-Homology / TDA analysis of the original study is intentionally
out of scope here.)

No stage hardcodes a region constant or a tuning constant — they all read
from this module. Dashboard sliders are bounded by the _MIN/_MAX/_STEP
values.
"""

from pathlib import Path

# ═══════════════════════════════════════════════════════════════════════
# REGION — everything specific to one city / province
# ═══════════════════════════════════════════════════════════════════════
# To onboard a new province: copy this block, adjust the values, and drop
# raw files matching RAW_FILES into raw_data/.

REGION_NAME = "Vancouver"

# Coordinate reference systems.
#   GEOGRAPHIC_CRS — lat/lon output CRS (almost always WGS 84).
#   PROJECTED_CRS  — a metric projection valid for this region, used for
#                    accurate centroids/areas. Pick the local UTM zone.
#   CRIME_SOURCE_CRS — CRS the raw crime X/Y columns are stored in.
GEOGRAPHIC_CRS   = "EPSG:4326"
PROJECTED_CRS    = "EPSG:32610"   # UTM Zone 10N (SW British Columbia)
CRIME_SOURCE_CRS = "EPSG:32610"   # VPD publishes crime X/Y in UTM 10N

# Candidate filenames for each raw input (first match wins; searched in
# raw_data/ then data/raw/ then data/).
RAW_FILES = {
    "segments":     ["segments.csv"],
    "junctions":    ["junctions.csv"],
    "property_tax": ["property_tax.csv", "property-tax-report.csv"],
    "parcel_polygons": ["property-parcel-polygons.csv"],
    "crime":        ["crime_data.csv", "crimedata_csv_AllNeighbourhoods_2020.csv"],
}

# Zoning-district code → broad land-use category. Matched by *prefix*
# (longest sensible prefix the source uses). Categories not matched fall
# through to "other".
# NOTE: matched by *first* prefix that `str.startswith` hits, so order
# matters — list nested prefixes (CD before C-, FCCDD before FC) first.
ZONING_PREFIX_MAP = {
    # Residential — every R-prefixed district: legacy RS/RT/RM/RA/RR *and*
    # Vancouver's post-2023 "residential inclusive" R1/R3/R4/R5 codes (a
    # single "R" prefix catches them all), plus F-prefixed residential.
    "R":     "residential",   # RS, RT, RM, RA, RR, R1-1, R3-…, R4-…, R5-…
    "FM":    "residential",   # First-nations / manufactured home
    "FSD":   "residential",   # Fraserview special dwelling
    # Mixed / comprehensive development (must precede the broader C-/F rules).
    "CD":    "mixed",         # Comprehensive development (most strata condos)
    "FCCDD": "mixed",         # False Creek Comprehensive Development District
    "BCPED": "mixed",         # BC Place / NE False Creek
    # Commercial
    "C-":    "commercial",
    "DD":    "commercial",    # Downtown district
    "DEOD":  "commercial",    # Downtown-Eastside / Oppenheimer District
    "CWD":   "commercial",    # Central Waterfront District
    "FC":    "commercial",    # False Creek
    # Industrial
    "M":     "industrial",    # M-1, MC-1, …
    "I":     "industrial",    # I-1, IC-1, …
    # Institutional
    "HA":    "institutional", # Historic area
}

# Closed vocabulary of land-use categories the zoning map can emit.
ZONING_CATEGORIES = [
    "residential", "commercial", "industrial",
    "mixed", "institutional", "other",
]

# Address numbering convention: which compass side of a street carries
# EVEN civic numbers. In Vancouver even numbers sit on the south / east
# side. Used to assign each parcel to the correct block. Set to False for
# provinces that put even numbers on the north / west side.
EVEN_NUMBERS_ON_SOUTH_EAST = True

# Default crime category analysed.
CRIME_TYPE_DEFAULT = "Break and Enter"

# ═══════════════════════════════════════════════════════════════════════
# TUNING — region-independent analysis parameters
# ═══════════════════════════════════════════════════════════════════════

# Within-block outlier trimming for value/age attributes.
# WHY 1.3 SD: trims ~10 % most-extreme parcels within each block
# (derelict near-zero assessments, lone luxury units) without altering the
# block's typical character. 3.0 effectively disables trimming.
OUTLIER_SD_TRIM_DEFAULT = 1.3
OUTLIER_SD_TRIM_MIN     = 0.5
OUTLIER_SD_TRIM_MAX     = 3.0
OUTLIER_SD_TRIM_STEP    = 0.1

# Sharpness weight configurations (alpha=value, beta=age, gamma=zoning).
# Each is a convex combination (sums to 1). "Equal" is primary; the
# single-attribute configs isolate which dimension drives contrast.
WEIGHT_CONFIGS = {
    "Equal":      (1/3, 1/3, 1/3),
    "Value Only": (1.0, 0.0, 0.0),
    "Age Only":   (0.0, 1.0, 0.0),
    "Zone Only":  (0.0, 0.0, 1.0),
}
WEIGHT_PRIMARY = "Equal"

# If the direct crime→segment match rate falls below this, warn.
MATCH_RATE_WARNING_THRESHOLD = 0.60

# ── Boundary-dissimilarity scaling (Stage 5) ────────────────────────────
# Block property value is extremely heavy-tailed (skew ≈ 22; a $1 B mega-block
# vs a ~$2 M median). But the normalized dissimilarity d = |vA-vB| / max(vA, vB)
# is ALREADY a bounded, relative measure, so on this data the tail does NOT swamp
# the signal — only ~8 % of borders saturate (d > 0.9), and those are genuine
# mega-block-vs-houses cliffs (correctly sharp). We therefore COMMIT to "raw":
#   "raw"    — |vA-vB| / max(vA, vB)                    ← committed default
#   "winsor" — clip to [1, WINSOR_PCT] pct, then raw    (≈ raw: corr 0.99 — redundant)
#   "log"    — |ln vA - ln vB|, min-max normalised      (over-compresses: the min-max
#              span is set by the $2 / $1 B extremes, so ~85 % of borders collapse to ≈0)
# raw needs no clip parameter and keeps the residential signal (median d ≈ 0.16);
# raw ≈ winsor means the regions are insensitive to the choice. winsor/log remain
# as CLI-only robustness options. Age is mildly tailed and zoning is a bounded TV
# distance, so the transform targets value only.
VALUE_TRANSFORM_DEFAULT = "raw"
VALUE_TRANSFORM_CHOICES = ("raw", "winsor", "log")
WINSOR_PCT = 98.0

# ── Boundary threshold mode (Stage 6) ───────────────────────────────────
# How "sharp" boundaries are separated from "gradual" ones:
#   "single_gap" — the revised-notes primary rule (Pass 1): cut at the SINGLE
#                  largest gap in the MST merge heights, τ = midpoint. Clean and
#                  PARAMETER-FREE (no break_dominance); the number of regions
#                  falls out of the one biggest jump. This is the default.
#   "gap"        — the recursive dominant-gap heuristic (largest gap must be
#                  ≥ break_dominance × the next). More flexible (multi-level
#                  branches) but carries the break_dominance free parameter.
#   "percentile" — the top (100 - SHARP_PERCENTILE)% of edges are boundaries.
#                  Use when transitions are gradual but the high-d *tail* is
#                  still meaningful (Vancouver's value field — see §audit).
#   "recursive_jenks" — RecursiveJenks (TOPO Step 3): k=2 Jenks split on ALL
#                  shared 1-cells, recurse on the upper partition while GVF > θ;
#                  τ = the topmost accepted break. No break above θ → nothing sharp.
THRESHOLD_MODE_DEFAULT = "single_gap"
THRESHOLD_MODE_CHOICES = ("single_gap", "gap", "percentile", "recursive_jenks")
SHARP_PERCENTILE = 95.0
JENKS_THETA_DEFAULT = 0.8      # GVF-gain threshold for RecursiveJenks

# ── Bootstrap significance for the break (Stage 6, Step 4b) ──────────────
# Parameter-free replacement for break_dominance. Resample the PARCELS within
# each block (with replacement), re-aggregate every block attribute, recompute
# the MST merge heights, and measure how much the H0 persistence diagram wobbles
# — the bottleneck distance between each resampled diagram and the observed one.
# The band half-width q is the (1 − α) quantile of those bottleneck distances;
# the single-largest-gap break is accepted iff the observed gap exceeds 2·q.
# This is the bottleneck-bootstrap / AuToMATo rule: significance comes from the
# data's own sampling variability, so no hand-set dominance ratio is needed.
BOOTSTRAP_SIGNIFICANCE_DEFAULT = False   # off in the default run (adds ~30–60 s)
N_BOOTSTRAP_DEFAULT = 100                 # resamples B
BOOTSTRAP_ALPHA = 0.05                    # 95 % confidence band
BOOTSTRAP_SEED = 12345

# ═══════════════════════════════════════════════════════════════════════
# PATHS (relative to project root)
# ═══════════════════════════════════════════════════════════════════════
_ROOT = Path(__file__).resolve().parent.parent

# Raw inputs ship in raw_data/ (searched first), then data/raw/, then data/.
RAW_DIR       = _ROOT / "raw_data"
DATA_DIR      = _ROOT / "data"
DERIVED_DIR   = _ROOT / "data" / "derived"
PROCESSED_DIR = _ROOT / "data" / "processed"
RUNS_DIR      = _ROOT / "runs"
