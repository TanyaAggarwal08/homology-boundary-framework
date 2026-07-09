"""
pipeline/zoning_transitions.py — crime by land-use transition, SHARP edges only.

Look only at the SHARP zoning boundaries (is_sharp) — not all borders. Label each
by the two blocks' dominant zoning categories (residential↔commercial,
commercial↔mixed, …), count how many sharp boundaries are of each transition
type, and rank the types by **Break-and-Enter per segment** to see which
transitions are the most significant.

Uses only what already exists (no MST, no regions, no baseline model):
  • boundary_classified.csv  — the sharp zoning edges (is_sharp, per pair)
  • block_attributes.csv     — each block's zoning vector → dominant category
  • segment_crime_counts_*   — B&E per adjacent pair

Output: data/processed/zoning_transitions.csv
    transition · n_segments · crimes · crime_per_segment · share_of_sharp_pct · reliable
"""

import ast
import logging

import numpy as np
import pandas as pd

from pipeline.config import PROCESSED_DIR

log = logging.getLogger(__name__)

_OUT = PROCESSED_DIR / "zoning_transitions.csv"
MIN_RELIABLE_N = 20          # transition types below this are flagged as noisy


def _canon(a, b):
    a, b = str(a), str(b)
    return (a, b) if a <= b else (b, a)


# Frontage composition category order (pipeline.config.ZONING_CATEGORIES).
_FRONT_CATS = ["residential", "commercial", "industrial", "mixed", "institutional", "other"]


def _parse_vec(s):
    try:
        return np.asarray(ast.literal_eval(s), dtype=float)
    except (ValueError, SyntaxError, TypeError):
        return None


def _frontage_labels() -> dict:
    """canonical pair → (category_of_pair[0]_side, category_of_pair[1]_side).

    The transition MUST be read from the same data that produced the sharpness —
    the parcels FACING the street (the frontage composition), NOT the block's
    overall dominant land use. A block that is residential overall can present a
    mixed/commercial frontage on one street; block-dominant labelling would wrongly
    call that a residential↔residential edge. We aggregate each pair's segments by
    frontage length and take each side's dominant frontage category."""
    from collections import defaultdict
    fe = pd.read_csv(PROCESSED_DIR / "frontage_edges.csv")
    fe["block_a"] = fe["block_a"].astype(str)
    fe["block_b"] = fe["block_b"].astype(str)
    w_all = fe["frontlen_a"].fillna(0.0) + fe["frontlen_b"].fillna(0.0)

    acc = defaultdict(lambda: {"w": 0.0, "v0": np.zeros(6), "v1": np.zeros(6)})
    for r, w in zip(fe.itertuples(index=False), w_all):
        va, vb = _parse_vec(r.zoning_a), _parse_vec(r.zoning_b)
        if va is None or vb is None:
            continue
        p = _canon(r.block_a, r.block_b)
        w = w if w > 0 else 1.0
        d = acc[p]
        d["w"] += w
        # align side vectors to the canonical pair order (p[0], p[1])
        if r.block_a == p[0]:
            d["v0"] += w * va; d["v1"] += w * vb
        else:
            d["v0"] += w * vb; d["v1"] += w * va

    def dom(v):
        return "unknown" if v.sum() == 0 else _FRONT_CATS[int(np.argmax(v))]

    return {p: (dom(d["v0"]), dom(d["v1"])) for p, d in acc.items()}


def run(crime_file: str = "segment_crime_counts_Equal_Break_and_Enter.csv",
        classified_csv: str = "boundary_classified.csv",
        out_csv=None) -> pd.DataFrame:
    bc = pd.read_csv(PROCESSED_DIR / classified_csv)
    if bc.get("attribute", pd.Series(["?"])).iloc[0] != "zoning":
        log.warning("boundary_classified is attribute=%s, not zoning — run the zoning "
                    "pipeline for a meaningful transition analysis.",
                    bc.get("attribute", pd.Series(["?"])).iloc[0])
    bc["block_a"] = bc["block_a"].astype(str)
    bc["block_b"] = bc["block_b"].astype(str)

    # SHARP boundaries only — B&E per canonical pair attached to each
    sharp = bc[bc["is_sharp"].astype(bool)].copy()
    cc = pd.read_csv(PROCESSED_DIR / crime_file)
    cc["_p"] = [_canon(a, b) for a, b in zip(cc["block_a"], cc["block_b"])]
    crime = cc.groupby("_p")["crime_count"].sum()
    sharp["crime"] = [float(crime.get(_canon(a, b), 0.0))
                      for a, b in zip(sharp["block_a"], sharp["block_b"])]

    # label each sharp boundary by its FRONTAGE transition type — the same data
    # that made it sharp (parcels facing the street), not the block's overall mix.
    front = _frontage_labels()

    def _label(a, b):
        fl = front.get(_canon(a, b))
        return "unknown" if not fl else " ↔ ".join(sorted(fl))

    sharp["transition"] = [_label(a, b) for a, b in zip(sharp["block_a"], sharp["block_b"])]

    n_sharp = len(sharp)
    g = (sharp.groupby("transition")
         .agg(n_segments=("crime", "size"), crimes=("crime", "sum"),
              crime_per_segment=("crime", "mean"))
         .reset_index())
    g["crimes"] = g["crimes"].astype(int)
    g["share_of_sharp_pct"] = (100.0 * g["n_segments"] / n_sharp).round(1)
    g["reliable"] = g["n_segments"] >= MIN_RELIABLE_N
    g["crime_per_segment"] = g["crime_per_segment"].round(3)
    # rank by the thing that matters: crime per segment (reliable types first)
    g = g.sort_values(["reliable", "crime_per_segment"], ascending=[False, False]).reset_index(drop=True)
    g = g[["transition", "n_segments", "share_of_sharp_pct", "crimes",
           "crime_per_segment", "reliable"]]
    g.to_csv(out_csv or _OUT, index=False)
    print(f"{n_sharp} sharp zoning boundaries by transition type:")
    print(g.to_string(index=False))
    return g


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run()
