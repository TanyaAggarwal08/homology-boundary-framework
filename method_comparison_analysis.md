# Methodological Comparison — "Revised Steps 3–7" vs. Our Implementation

*Analysis prepared for the methods/discussion section of the paper. Every claim is
traced to either the working notes (the revised Steps 3–7 PDF) or our code
(`pipeline/stage5_boundary_network.py`, `pipeline/stage6_persistence.py`,
`pipeline/stage7_regions.py`). Verdicts are argued, not asserted.*

---

## 0. Executive summary (the verdict up front)

1. **On the single most important point, we and the notes already agree.** The notes'
   central correction — *find the natural breaks among the n−1 MST merge heights, not
   among all shared boundaries* — is **already what our code does**
   (`stage6_persistence.py:235–240`: `natural_breaks` runs on `merge_deaths`, the Kruskal
   merge subsequence). So the notes do not overturn our method; they validate its core.

2. **The one place the notes are clearly stronger is significance.** Their **Step 4b
   (bootstrap / bottleneck-resampling, "AuToMATo")** is a *parameter-free, data-driven*
   test for which boundaries are real. Our code instead uses a **hand-set dominance ratio**
   (`break_dominance = 2.0`), which is exactly the kind of free threshold θ the notes set
   out to eliminate. **For peer review this is our biggest liability, and adopting Step 4b
   is the single highest-value change.**

3. **Efficiency is not the deciding axis.** Both approaches are dominated by one MST
   computation (`O(E log E)`, E≈9.5k edges → milliseconds). The bootstrap multiplies that
   by the resample count B (≈10²–10³), which is still seconds. The choice is about
   **statistical defensibility, not speed.**

4. **We extend the notes in one respect they don't cover: multi-attribute dissimilarity**
   (value + age + zoning, zoning via total-variation distance). This is a genuine addition,
   but it introduces choices a reviewer will probe (the TV-vs-L2 zoning metric, the
   mean-combination) that the single-attribute notes never have to defend.

**Bottom line:** keep our architecture (it already implements the notes' key idea), **add
the Step 4b bootstrap to remove the `break_dominance` free parameter**, and either simplify
our recursive break rule to the notes' single-largest-gap or explicitly justify the
recursion. That combination is both more defensible than our current code *and* more
complete than the notes.

---

## 1. What the revised notes propose (précis)

- **Steps 1–2 (unchanged):** polygon complex; symmetric scalar dissimilarity
  `d(A,B) = |v_A − v_B| / max(v_A, v_B) ∈ [0,1]` on a *single* attribute.
- **Step 3 (revised):** contiguity graph `G=(V,E,w)`, sweep threshold `t`; regions at level
  `t` = connected components of `G_t = {e : w(e) ≤ t}`. This is **0-D persistent homology of
  the sublevel filtration = single-linkage clustering**. Merges happen only on the **n−1 MST
  edges**; their sorted weights are the **merge heights** `ℓ_1 ≤ … ≤ ℓ_{n−1}`, which *are*
  the boundary strengths.
- **Step 4 (revised):** cut at the **single largest gap** in the merge heights:
  `j* = argmax(ℓ_{j+1} − ℓ_j)`, `τ = (ℓ_{j*} + ℓ_{j*+1})/2`. Edges above `τ` are sharp;
  `#regions = #edges above τ + 1`. No `k`, no `θ`.
- **Step 4b (recommended):** replace the hand-set threshold with **bootstrap significance** —
  perturb attributes / resample, recompute the MST and merge heights many times, build a
  noise band, keep only boundaries whose merge height sits above it (confidence `1−α`). Cites
  the bottleneck-bootstrap / **AuToMATo** persistence-clustering literature.
- **Step 5:** remove significant edges → forest → regions; record `(birth, death, location) =
  (0, w(e*), geo-coords)` per cut edge.
- **Step 6:** classify each region as homogeneous / gradient / sharp by whether its internal
  merge heights contain a **dominant gap**.
- **Step 7 (new):** buffer crime around sharp-boundary edges; **permutation/relocation test**
  vs. a null; dose–response of crime against boundary strength.
- **Framing arguments:** (i) *consistency* — the old Step 3 (breaks on all edges) contradicted
  the old Step 4 (deaths only at merges); the revision aligns them; (ii) *stability* — the
  single-linkage merge tree is provably metric-stable, a stronger guarantee than
  "uniqueness under all-distinct weights."

---

## 2. What our pipeline currently does (précis, with code anchors)

- **Dissimilarity (Stage 5):** *multi-attribute.* `d_value = |Δ|/max` (with optional
  winsor/log transform), `d_age = |Δ|/max`, `d_zoning = ½·Σ|Δz|` (**TV distance**), and
  `d_all = mean` of the three. The selected attribute becomes `boundary_strength`
  (`stage5_boundary_network.py`).
- **Merge structure (Stage 6):** `kruskal_merges` builds the MST merge sequence; we run the
  break-finder **on those merge heights** — `merge_deaths` — exactly as the notes require
  (`stage6_persistence.py:235–240`).
- **Break rule (Stage 6):** a **recursive dominant-gap heuristic** — accept the largest gap
  only if `largest / second ≥ break_dominance` (default 2.0), then recurse into the *upper*
  partition; caps `noise_floor_pct`, `min_segment`, `max_branches`
  (`stage6_persistence.py:102–119`).
- **Region cut (Stage 6/7):** `sharp_threshold = breaks[-1]`; edges `≥` threshold are sharp;
  Stage 7 takes connected components over the gradual edges and records inter-region boundary
  certificates + per-region internal-d gradient (`homogeneous`/`graded`).
- **No boundary-significance bootstrap** exists in our pipeline. (The reference study's
  `stage10_permutation` / `stage11_null_model` are the *crime-accumulation* null, i.e. the
  analogue of the notes' Step 7 — **not** the Step 4b boundary bootstrap.)

---

## 3. Point-by-point comparison

### 3.1 Where the breaks are found — the central claim (★ we already agree)

The notes' headline argument is that breaks must be found among the **n−1 MST merge heights**,
because non-MST edges are loop-closing and carry no region information, yet they bias a
Jenks/gap search run on the full edge list.

**Our code already does exactly this.** `natural_breaks` receives `merge_deaths`, not the full
`boundary_network`. Our own docstring gives the same reasoning ("a raw-gap search on the dense
full S is biased toward the sparse high-d tail"). 

*Consequence for the paper:* the notes are not a competing method here — they are an
independent derivation of the design decision we already made. **Cite them as corroboration.**
Neither is "more efficient": both compute a single MST and scan `n−1` heights.

### 3.2 The break rule — single largest gap vs. recursive dominance ratio

| | Notes Step 4 | Our code |
|---|---|---|
| Rule | single global largest gap → one `τ` | recursive: largest gap, accept if `≥ break_dominance × 2nd`, recurse upward |
| Free parameters | **none** | **`break_dominance` (=2.0)**, `noise_floor_pct`, `min_segment`, `max_branches` |
| Output | one threshold; regions = edges above `τ` + 1 | a hierarchy of break levels; region cut uses the top break `breaks[-1]` |
| Failure mode | "jumpy" if two gaps are near-equal (notes admit this) | one-sided recursion only subdivides the sharp tail; documented quirk (peels the top, can stall at 2 branches) |

**Reasoning.** The notes' rule is simpler and parameter-free, which is a real virtue under
peer review ("the number of regions falls out of the single biggest jump"). Our rule adds
flexibility (a multi-level hierarchy) but pays for it with (a) a hand-set `break_dominance`
and (b) a recursion that only ever descends into the *upper* partition — so on data whose one
dominant gap sits at the very top (Vancouver: gap at merge-rank 4233/4235), the recursion
stalls and the extra machinery buys almost nothing over the single-gap rule.

*Honest counter-point in our favour:* our `break_dominance` ratio is, in effect, a cheap guard
against precisely the "jumpiness" the notes flag as the weakness of the single-gap rule (it
refuses a break unless it clearly dominates the runner-up). So our rule is not wrong — it is a
lightweight robustness heuristic. But it is **still a free parameter**, and a reviewer will ask
how 2.0 was chosen. The notes' Step 4b answers that question properly; our ratio does not.

**Verdict 3.2:** for a defensible paper, prefer the notes' single-largest-gap as the *primary*
rule (or keep the dominance ratio only as a fast pre-filter), and let significance — not a
magic constant — decide how many boundaries survive.

### 3.3 Significance — hand-set dominance vs. bootstrap (★ the decisive difference)

This is where the two approaches genuinely diverge, and where the notes are stronger.

- **Notes Step 4b:** perturb the attribute values (or bootstrap polygons), recompute the MST
  and merge heights B times, form a noise band, and **keep only boundaries above it**. This is
  the bottleneck-bootstrap / AuToMATo idea. It has **no free threshold** — significance is read
  off the data at a stated confidence `1−α`.
- **Ours:** `break_dominance = 2.0`. A single hand-set constant decides what counts as a real
  gap. This is *exactly* the θ the notes set out to remove.

**Reasoning.** A referee evaluating a topological-inference claim will ask: *is this boundary
real or an artefact of one noisy assessment?* The bootstrap answers with a confidence
statement and a citation to established persistence-stability theory; `break_dominance = 2.0`
answers with an unjustified constant. The bootstrap also composes cleanly with the notes'
**stability** argument (small `Δd` → small `Δ`merge-tree): resampling *operationalises* that
stability into a p-value.

**Verdict 3.3:** **adopt Step 4b.** It is the single change that most improves defensibility.
Cost is `O(B·E log E)` ≈ seconds for B≈500 on our graph — negligible.

### 3.4 Region extraction, boundary location, gradient profile (aligned)

Notes Steps 5–6 and our Stage 7 are essentially the same construction: remove sharp edges →
forest → connected components = regions; record `(0, w(e*), location)` per cut edge; classify
regions by whether their *internal* merge heights contain a dominant gap
(homogeneous/gradient/sharp). We already emit `region_boundaries.csv` (certificates with
endpoints) and per-region `internal_d_*` + a `graded`/`homogeneous` label. **No material
difference; no efficiency gap.** The paper can present these as a faithful implementation of
Steps 5–6.

### 3.5 Multi-attribute dissimilarity — our extension (not in the notes)

The notes are strictly **single-attribute** (`v` = one residential–commercial index). We
generalise to **value + age + zoning**. This is a contribution *beyond* the notes, but it
imports two choices the notes never have to defend:

- **Zoning metric.** We use **TV distance** `½·Σ|Δz| ∈ [0,1]`; the reference study
  (`stage2_sharpness.py`) uses the **L2 norm** `‖Δz‖₂ ∈ [0,√2]`. These disagree numerically
  (e.g. pure-residential vs pure-commercial: TV = 1.0, L2 = √2 ≈ 1.414). Our choice keeps
  zoning on the same `[0,1]` scale as value/age so `d_all = mean` is coherent; the L2 choice
  keeps consistency with the reference sharpness weight. **This must be stated and justified
  in the paper** (see §8).
- **Combination.** We average three `[0,1]` dissimilarities; the reference combines them in
  quadrature (`√(αΔv̂²+βΔâ²+γ‖Δz‖²)`). Averaging is defensible precisely because each term is
  already normalised to `[0,1]`; quadrature is defensible as a Euclidean distance in
  normalised-attribute space. Either is fine **if argued**.

*Reasoning:* the multi-attribute step is worth keeping (crime responds to value *and* land-use,
not one index), but it is the part most exposed to reviewer scrutiny because it is *ours*, not
the notes'. Pre-empt it.

### 3.6 Crime accumulation test (Step 7)

The notes' Step 7 (buffer + permutation/relocation null + dose–response) is **not yet wired
into our forest-filtration path**, though the reference study ships the machinery
(`stage10_permutation`, `stage11_null_model`). To complete the pipeline as the notes envision,
we should run the buffer/permutation test using *our* sharp-boundary edges as the treatment
set. This is additive, not a conflict.

---

## 4. Computational complexity & efficiency

| Step | Notes | Ours | Cost (n≈4.3k blocks, E≈9.5k edges) |
|---|---|---|---|
| Build graph | `O(E)` | `O(E)` | trivial |
| MST (Kruskal + union-find) | `O(E log E)` | `O(E log E)` | ms |
| Break-finding | single argmax `O(n)` | recursive scan `O(n log n)` | µs–ms |
| Significance | bootstrap `O(B·E log E)` | none | ~seconds at B≈500 |
| Regions (forest components) | `O(E)` | `O(E)` | ms |

**Reasoning.** *Efficiency does not separate the methods.* Everything is dominated by one MST;
the recursive break rule adds nothing measurable; the only real cost is the bootstrap, and it
is a small constant factor away from free at our scale. **Do not argue the choice on speed —
argue it on rigor.** (If N were ~10⁶ polygons, the bootstrap's `B×` factor would start to
matter and one would switch to incremental-MST resampling; not relevant here.)

---

## 5. Statistical & theoretical defensibility (for peer review)

1. **H0 persistence = single-linkage = SKATER.** The notes are refreshingly honest that the
   region core is single-linkage clustering on a contiguity graph (SKATER). *Embrace this in
   the paper.* Claiming novel "topological" machinery where the H0 object is standard
   clustering invites a rejection; framing the contribution as (a) boundary **location +
   strength** as first-class outputs, (b) **sharp-vs-gradient** separation, (c) **crime
   accumulation** at certified boundaries — is the honest and stronger claim.
2. **Stability > uniqueness.** The notes' stability argument (metric stability of the merge
   tree) is the right theoretical footing and is literature-backed. Our code currently leans on
   a weaker property (deterministic tie-breaking via stable `(d, a, b)` ordering). Cite
   stability; keep our tie-breaking as an implementation detail.
3. **Free parameters are the attack surface.** Our `break_dominance`, `noise_floor_pct`,
   `min_segment`, `max_branches` are all reviewer targets. The bootstrap collapses the first
   into a confidence level; the others should be reported with a sensitivity analysis (the
   reference's `stage12_sensitivity` is the template).
4. **Consistency.** We already satisfy the notes' consistency requirement (breaks on merge
   heights), so that critique does not apply to us — state it explicitly to forestall it.

---

## 6. Verdict — which is better, and why

- **Where breaks are found:** *tie* — we already implement the notes' correct choice.
- **Break rule:** *notes slightly better* — parameter-free single gap beats a hand-set ratio,
  though our ratio is a reasonable robustness guard. Simplicity wins in review.
- **Significance:** ***notes clearly better*** — bootstrap (Step 4b) removes the last free
  parameter and is literature-backed; our `break_dominance` is an unjustified constant.
- **Regions / location / gradients:** *tie* — same construction, already implemented.
- **Multi-attribute dissimilarity:** *ours is more ambitious* but carries choices (zoning
  metric, combination) that need explicit defence; the notes sidestep this by being
  single-attribute.
- **Crime test:** *notes more complete on paper* — we have the machinery but haven't wired the
  buffer/permutation test to our boundaries yet.
- **Efficiency:** *tie / irrelevant* — all cheap; the bootstrap is a tractable constant factor.

**Overall:** the notes are not a different philosophy — they are our method with (i) a cleaner,
parameter-free break/significance rule and (ii) a sharper theoretical framing. The *best*
method for the paper is the **union**: our merge-height engine + multi-attribute inputs +
region/gradient outputs (all built) **plus the notes' Step 4b bootstrap significance and its
stability framing** (to add). That beats either document alone.

---

## 7. Recommendations for the paper (concrete)

**Adopt from the notes**
1. **Step 4b bootstrap significance** for boundaries → retire `break_dominance` as the
   decision rule (keep it, if at all, as a fast pre-filter only). *Highest priority.*
2. **Stability framing** (metric stability of the single-linkage merge tree) as the
   theoretical guarantee; cite the persistence-stability / AuToMATo literature.
3. **Honest SKATER / single-linkage positioning** — locate the novelty in
   location+strength+gradient+crime, not in the clustering core.
4. Consider replacing the recursive break rule with the **single-largest-gap** primary rule
   (or justify the recursion explicitly; note its one-sided behaviour).

**Keep from our implementation**
5. The **merge-height break-finding** (already the notes' core fix).
6. **Multi-attribute dissimilarity** — but add a paragraph justifying the zoning metric and the
   mean-combination.
7. Region certificates, per-region gradient profile, deterministic tie-breaking.

**Complete**
8. Wire the **Step 7 buffer + permutation test** to *our* sharp-boundary edge set; run the
   reference's `stage12_sensitivity`-style sweep over remaining parameters.

---

## 8. Open decisions (need your call before writing the methods section)

1. **Zoning metric:** TV (ours, `[0,1]`) vs. L2 (reference, `[0,√2]`) vs. a config switch to
   report both. (See separate discussion.)
2. **Break rule:** single-largest-gap (notes, simpler) vs. keep recursive dominance (ours,
   flexible but parametric).
3. **Significance:** commit to implementing the bootstrap now, or defer and report a
   sensitivity analysis over `break_dominance` in the interim.
4. **Attribute of record:** single residential–commercial index (as the notes assume) vs. the
   multi-attribute `d_all` (ours) as the primary reported result, with the others as
   robustness.
