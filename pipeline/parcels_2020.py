"""
pipeline/parcels_2020.py  —  Step 1 of the polygon-based rebuild.

Build a single clean, ready-to-map parcel file for the **2020** assessment
roll by joining:

    property-tax-report.csv        (REPORT_YEAR == 2020)   — value / age / zoning
        ⤷ key: LAND_COORDINATE  ==  TAX_COORD  ⤶
    property-parcel-polygons.csv                            — real parcel geometry

Each physical parcel (one LAND_COORDINATE / one polygon) can carry many tax
rows — the strata/condo units in the building. We therefore **aggregate the
units up to the parcel**:

    value_total   = Σ (CURRENT_LAND_VALUE + CURRENT_IMPROVEMENT_VALUE)  over units
    year_built    = most common YEAR_BUILT among the units (one building → one year)
    zoning        = most common ZONING_DISTRICT among the units → land-use category
    n_units       = number of tax rows on the parcel

then attach the parcel's polygon + point + area from the polygon layer.

Parcels created after 2020 (in the polygon layer but with no 2020 tax row)
are **dropped** — they did not exist in the 2020 city, and our crime data is
2020, so they are out of scope.

Outputs (data/derived/):
    parcels_2020.geojson   — polygons + attributes (for mapping the parcels)
    parcels_2020.csv       — same attributes without geometry (+ point lat/lon)
    parcels_2020_stats.json
"""

import json
import logging
from collections import Counter, defaultdict

import geopandas as gpd
import pandas as pd
from shapely.geometry import shape

from pipeline.config import DERIVED_DIR, GEOGRAPHIC_CRS, PROJECTED_CRS
from pipeline.stage0_data_prep import _find_raw, _classify_zoning

log = logging.getLogger(__name__)

REPORT_YEAR = "2020"


def _norm_key(s: str) -> str:
    """LAND_COORDINATE / TAX_COORD share a value but differ in leading zeros
    ('09372235' vs '9372235'); normalise to the integer string."""
    s = (s or "").strip()
    try:
        return str(int(s))
    except ValueError:
        return s


def _to_float(s) -> float:
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def _to_int(s):
    s = (s or "").strip()
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def _aggregate_tax_2020(tax_path) -> dict:
    """Stream the tax file, keep REPORT_YEAR==2020, aggregate units → parcel."""
    import csv
    csv.field_size_limit(10 ** 9)

    land = defaultdict(float)
    improv = defaultdict(float)
    n_units = defaultdict(int)
    years = defaultdict(Counter)
    zoning = defaultdict(Counter)
    zoning_class = defaultdict(Counter)
    n_rows = 0

    with open(tax_path, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f, delimiter=";"):
            if (row.get("REPORT_YEAR") or "").strip() != REPORT_YEAR:
                continue
            key = _norm_key(row.get("LAND_COORDINATE"))
            if not key:
                continue
            n_rows += 1
            land[key] += _to_float(row.get("CURRENT_LAND_VALUE"))
            improv[key] += _to_float(row.get("CURRENT_IMPROVEMENT_VALUE"))
            n_units[key] += 1
            yb = _to_int(row.get("YEAR_BUILT"))
            if yb:
                years[key][yb] += 1
            zd = (row.get("ZONING_DISTRICT") or "").strip()
            if zd:
                zoning[key][zd] += 1
            zc = (row.get("ZONING_CLASSIFICATION") or "").strip()
            if zc:
                zoning_class[key][zc] += 1

    parcels = {}
    for key in land:
        yb = years[key].most_common(1)[0][0] if years[key] else None
        zd = zoning[key].most_common(1)[0][0] if zoning[key] else ""
        zc = zoning_class[key].most_common(1)[0][0] if zoning_class[key] else ""
        parcels[key] = {
            "value_land": round(land[key], 2),
            "value_improvement": round(improv[key], 2),
            "value_total": round(land[key] + improv[key], 2),
            "n_units": n_units[key],
            "year_built": yb,
            "age_2020": (2020 - yb) if yb else None,
            "zoning_district": zd,
            "zoning_classification": zc,
            "zoning_category": _classify_zoning(zd),
        }
    log.info("Tax %s: %d rows → %d unique parcels", REPORT_YEAR, n_rows, len(parcels))
    return parcels


def _load_matched_polygons(poly_path, tax_parcels: dict):
    """Stream the polygon layer; for every TAX_COORD that has a 2020 tax
    parcel, build a GeoJSON feature (geometry + joined attributes)."""
    import csv
    csv.field_size_limit(10 ** 9)

    feats = []
    n_poly = 0
    seen = set()
    with open(poly_path, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f, delimiter=";"):
            n_poly += 1
            key = _norm_key(row.get("TAX_COORD"))
            attrs = tax_parcels.get(key)
            if attrs is None:
                continue
            if key in seen:          # one polygon per parcel (first wins)
                continue
            geom_raw = (row.get("Geom") or "").strip()
            if not geom_raw:
                continue
            try:
                geom = shape(json.loads(geom_raw))
            except (json.JSONDecodeError, ValueError, KeyError):
                continue
            seen.add(key)
            lat = lon = None
            pt = (row.get("geo_point_2d") or "").strip()
            if "," in pt:
                a, b = pt.split(",", 1)
                lat, lon = _to_float(a), _to_float(b)
            props = dict(attrs)
            props.update({
                "land_coordinate": key,
                "civic_number": (row.get("CIVIC_NUMBER") or "").strip(),
                "street": (row.get("STREETNAME") or "").strip(),
                "lat": lat,
                "lon": lon,
            })
            feats.append({"geometry": geom, "props": props})
    log.info("Polygons: %d rows → %d matched parcels with geometry", n_poly, len(feats))
    return feats


def run() -> dict:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s  %(levelname)-7s  %(message)s",
                        datefmt="%H:%M:%S")
    DERIVED_DIR.mkdir(parents=True, exist_ok=True)

    tax_path = _find_raw("property_tax")
    poly_path = _find_raw("parcel_polygons")

    log.info("Step 1a — aggregating the 2020 tax roll by parcel …")
    tax_parcels = _aggregate_tax_2020(tax_path)

    log.info("Step 1b — joining to parcel polygons …")
    feats = _load_matched_polygons(poly_path, tax_parcels)

    # ── assemble GeoDataFrame; compute true parcel area in the metric CRS ──
    gdf = gpd.GeoDataFrame(
        [f["props"] for f in feats],
        geometry=[f["geometry"] for f in feats],
        crs=GEOGRAPHIC_CRS,
    )
    gdf["area_m2"] = gdf.geometry.to_crs(PROJECTED_CRS).area.round(1)

    col_order = [
        "land_coordinate", "civic_number", "street",
        "value_land", "value_improvement", "value_total", "n_units",
        "year_built", "age_2020",
        "zoning_district", "zoning_classification", "zoning_category",
        "area_m2", "lat", "lon",
    ]
    gdf = gdf[col_order + ["geometry"]]

    geojson_path = DERIVED_DIR / "parcels_2020.geojson"
    csv_path = DERIVED_DIR / "parcels_2020.csv"
    gdf.to_file(geojson_path, driver="GeoJSON")
    gdf.drop(columns="geometry").to_csv(csv_path, index=False)

    n_matched = len(gdf)
    n_dropped = len(tax_parcels) - n_matched
    stats = {
        "report_year": REPORT_YEAR,
        "n_tax_parcels_2020": len(tax_parcels),
        "n_parcels_with_geometry": n_matched,
        "n_dropped_no_polygon": n_dropped,
        "match_pct": round(100.0 * n_matched / max(len(tax_parcels), 1), 2),
        "n_with_value": int((gdf["value_total"] > 0).sum()),
        "n_with_year_built": int(gdf["year_built"].notna().sum()),
        "zoning_category_counts": gdf["zoning_category"].value_counts().to_dict(),
        "median_value_total": float(gdf["value_total"].median()),
        "median_area_m2": float(gdf["area_m2"].median()),
        "total_units_represented": int(gdf["n_units"].sum()),
    }
    (DERIVED_DIR / "parcels_2020_stats.json").write_text(json.dumps(stats, indent=2))
    log.info("Wrote %d parcels → %s\n%s", n_matched, geojson_path.name,
             json.dumps(stats, indent=2))
    return stats


if __name__ == "__main__":
    run()
