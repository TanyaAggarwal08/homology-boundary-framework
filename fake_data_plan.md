# Fake-Data Test Plan — Hand-Verifiable Pipeline Check

## Goal
Bypass Stage 0's spatial machinery (polygonize, segment probing, geocoding) entirely.
Hand-author the parcel→block assignment and the block adjacency, then run the **real**
Stage 1 → 5 → 6 → 7 code on it, printing every intermediate so each number can be
reproduced by hand and checked against the code.

## Decisions locked
- **Data values:** raw real parcels (verbatim figures, no rounding).
- **Adjacency:** the 2×3 grid below.

## Fixture — 6 blocks (A–F), 5 real parcels each (30 total)

Sourced verbatim from `data/derived/parcels.csv` (real `assessed_value`, `year_built`,
`zoning_category`). `assessment_year = 2025` is added so age is deterministic; the per-row
addresses are dropped (not needed — no geocoding).

| blk | parcels (value · age) | trimmed mean v_raw | mean age | zoning mix |
|----|----|----|----|----|
| **A** | 591k·39, 615k·48, 639k·37, 667k·38, 696k·29 | ~641,740 | 38 | 5 residential |
| **B** | 1.638M·112, 1.655M·37, 1.673M·83, 1.688M·75, 1.705M·112 | ~1,671,860 | 84 | 5 residential |
| **C** | 1.887M·61, 1.904M·100, 1.921M·33, 1.940M·33, **17.13M·61 ◄ outlier** | ~1,913,150 *(C5 trimmed)* | — | 5 residential |
| **D** | 2.101M·17, 2.129M·36, 2.159M·18, 751k·11, 760k·26 | ~1,580,000 | 22 | 3 residential + 2 mixed |
| **E** | 682k·20, 688k·29, 693k·8, 699k·77, 706k·16 | ~693,600 | 30 | 5 commercial |
| **F** | 928k·31, 942k·12, 957k·6, 1.053M·31, 1.071M·45 | ~990,200 | 25 | 3 commercial + 2 mixed |

Global zoning categories (sorted) = `[commercial, mixed, residential]` → `z_vec` length 3.

**What the fixture deliberately exercises**
- **C** has a planted outlier ($17.1M vs four ~$1.9M); at 1.3 SD the trim should drop only
  C5 → v_raw ≈ 1.913M, n_trimmed = 4. (Trimming check.)
- **Zoning varies** (A/B/C pure, D = res+mixed, E pure commercial, F = commercial+mixed) →
  real 3-vector `z_vec`, so the TV-distance check is non-trivial.
- **Value gradient** A → E → F → D → B → C drives a meaningful MST with at least one clear
  sharp edge.

## Adjacency — 2×3 grid
```
A — B — C        edges: A–B, B–C, A–D, B–E, C–F, D–E, E–F
|   |   |         (7 edges, 6 nodes → 2 cycles, so Kruskal drops 2 edges)
D — E — F
```

## Deterministic settings (so hand-calc is unambiguous)
- `assessment_year = 2025` → age = 2025 − year_built.
- `parcel_area_m2` dropped → `z_vec` is **count-fractions** (not area-weighted).
- Stage 5 value transform = **raw** (`|Δ|/max`); re-run later with winsor/log.
- Stage 6 = **gap** threshold mode, `break_dominance = 2.0`, `noise_floor_pct = 10`,
  `max_branches = 6`.

## What each stage verifies

| Stage | Real functions exercised | Math to redo by hand |
|------|--------------------------|----------------------|
| **1 — attributes** | `_trim_series`, `run` | per block: drop parcels with \|x−μ\|>1.3σ → **v_raw, a_raw**; **z_vec** = count-fractions; then **v_hat, a_hat** = min–max across the 6 blocks |
| **2 — sharpness** *(optional)* | `run` | per edge: √(α·Δv̂² + β·Δâ² + γ·‖Δz‖²), Equal = ⅓ each |
| **5 — boundary** | `_norm_diff_scalar`, `_zoning_tv_distance`, `_value_transformer`, `run` | per edge: **d_value** = \|Δ\|/max, **d_age** likewise, **d_zoning** = ½·Σ\|Δz\|, **d_all** = mean of three |
| **6 — persistence** | `kruskal_merges`, `natural_breaks`, `branch_terminals`, `_branch_of`, `run` | sort 7 edges, union-find → **MST (5 merges)**; **gaps** + dominance test → **break(s)**; **branches**; **sharp_threshold** = last break; **is_sharp** per edge |
| **7 — regions** | `run` | drop sharp edges → **connected components**; **inter-region boundaries** = sharp edges between different regions; per-region internal-d gradient |

Plus isolated unit checks for the gnarly pure functions:
`_trim_series([1,1,1,9],1.3)`, `_zoning_tv_distance([1,0],[0,1])`, `kruskal_merges` on a
3-edge toy, `natural_breaks` on a hand-made sequence.

## Function coverage
Every algebraic function in Stages 1/2/5/6/7 is hit (end-to-end run + isolated unit checks).
Stage 0 spatial functions (`polygonize`, `_map_segments_to_blocks`) are out of scope (the
part we bypass). Optional: unit-test the two pure Stage-0 helpers `_classify_zoning` and
`_derive_adjacency`.

## Deliverables
1. `tests/build_fixture.py` — writes `parcels.csv`, `block_adjacency.csv`,
   `block_centroids.csv` into `tests/fixture_run/` (real `data/` untouched).
2. `tests/run_checks.py` — runs the real stages on the fixture and prints every
   intermediate, plus the isolated unit checks.
3. `tests/WORKSHEET.md` — inputs + formulas with **blank answers** to fill in and compare.

## Open / to discuss
- **Zoning method** — count- vs area-weighting of `z_vec`, the TV-distance ½ factor,
  classification-by-prefix, the closed category vocabulary. (Discussing before execution.)
