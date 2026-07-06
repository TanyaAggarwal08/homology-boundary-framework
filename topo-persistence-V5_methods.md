# Methods — Regions and Walls from a Boundary Filtration (two-pass)

*Working notes, consolidated. Region-finding and wall-inventory are two separate jobs
with two different inputs. Terminology is fixed so that "boundary strength" is the
primary recorded quantity and "persistence" is used only where it is literally a bar
length.*

This construction keeps the professor's two best ideas — the **MST / forest framing**
and the **retention of spatial location** for every boundary — and the previous
revision's fix of finding natural breaks **among the MST merge heights**, not among all
shared boundaries. It refines them in two ways: (i) region-finding and wall-inventory
are split into two passes with different inputs, and (ii) the vocabulary is made honest
about which quantities are persistence bars and which are raw dissimilarities.

---

## The argument in one paragraph (read this first)

There are two questions, and they must not share an input. **(1) How does the map
divide into regions, and where is the natural break?** Answered *only* on the clean
signal — the **n − 1 MST merge heights**. **(2) Once regions are fixed, which borders
are walls between them, and how strong is each?** Answered on the **full set of shared
borders**, because the MST keeps only the n − 1 edges it needs to join everything and,
by the MST cycle property, the edge it drops from every loop is that loop's *heaviest*
— i.e. its *sharpest* border. Inventorying walls from MST edges alone therefore
discards the sharpest walls and undercounts boundaries, biasing a study whose claim is
"crime accumulates at boundaries." The fix is a two-pass split: **Pass 1 finds the
regions from the MST merge heights; Pass 2 inventories the walls from every border
whose two sides ended up in different regions.** The threshold decision never touches
the full border list, so the old RecursiveJenks pathology does not return.

---

## Step 1–2 — The polygon complex, the dissimilarity, and the adjacency rule

Step 1 builds the polygon complex F (polygons = 2-cells, shared boundaries = 1-cells,
vertices = 0-cells). Step 2 assigns each shared 1-cell `e = (A, B)` the symmetric TOPO
dissimilarity — the **boundary strength** of that border:

```
d(A, B) = |v_A − v_B| / max(v_A, v_B),      0 ≤ d ≤ 1
```

`d = 0` means identical, `d → 1` maximally different.

**Adjacency rule (declared on purpose).** Two polygons share a 1-cell **iff they share
a boundary edge** — a street segment — **not merely a corner vertex**. This is *rook*
contiguity. *Queen* contiguity (diagonal corner-touches counted as adjacency) is **not
used**: a street is a shared edge, not a shared corner, and a diagonal corner-touch
carries no residential/commercial interface. The choice is stated explicitly because it
determines which polygon pairs even have a border `d(A, B)` to score, and therefore
which pairs can ever be walls.

---

## Step 3 — Build the merge structure (0-dimensional persistence)

Form the contiguity graph `G = (V, E, w)`: `V` = polygons, `E` = shared 1-cells,
`w(e) = d(A, B)`. Sweep a threshold `t` from 0 to 1 and keep the borders gentle enough
to have been crossed:

```
G_t = ( V , { e ∈ E : w(e) ≤ t } )
```

The regions at level `t` are the connected components of `G_t`. This sublevel filtration
is **0-dimensional persistent homology**, and it coincides with single-linkage
clustering on the contiguity graph (the region core of SKATER). Merges happen only on
the **n − 1 MST edges**; sort their weights — the **merge heights**:

```
ℓ_1 ≤ ℓ_2 ≤ … ≤ ℓ_{n−1}
```

**Birth = 0, plainly.** Every polygon enters the filtration at `t = 0`, so every finite
H0 bar is `(0, ℓ_j)` and its length equals the merge height `ℓ_j`. Hence
"persistence = death − birth" collapses to **persistence = death = ℓ_j** here; the birth
coordinate carries no independent information. A large `ℓ_j` = a region that held out to
high dissimilarity before merging (a sharp separation); a small `ℓ_j` = a gentle
interior merge.

**What the MST is for (framing, to avoid a false impression).** *The MST is used only to
compute the H0 persistence of the filtration and thereby read the natural threshold `τ`
from the largest gap in the merge heights. It is not used to decide which boundaries are
walls.* Wall membership is decided in Pass 2 by testing every shared boundary on the
full map against the `τ`-defined regions — a border is a wall exactly when its two sides
carry different region labels. This pre-empts the objection that high-dissimilarity
streets are "removed": such streets are only absent from the tree's merge list, **never
from the wall inventory**.

> The merge-height sequence `{ℓ_j}` is the input to Pass 1 — and to Pass 1 only.

### Why this is persistent homology, not merely single-linkage

Computing the 0-dimensional persistent homology of this filtration **is** the union-find
/ Kruskal MST computation — they are the same object: each union is the death of an H0
class, and the sorted death values are the merge heights. What the persistence viewpoint
adds over a bare single-linkage recipe is not a different clustering but a set of
guarantees and readings: **(a) stability** — the persistence diagram is stable in the
bottleneck metric, so small changes in the input dissimilarities `d` produce only small,
bounded changes in the diagram, certifying the regions against attribute perturbation;
**(b) significance** — that same diagram is the object on which the Step 4b bootstrap
operates, turning stability into a data-driven confidence statement. These robustness
properties, together with the **complete wall inventory** (Pass 2), the retention of
every wall's **spatial location**, and the **sharp-vs-gradient** reading of bar shape,
are what distinguish this construction from an off-the-shelf single-linkage clustering.

---

## Step 4 — **PASS 1: find the regions** (break on the merge heights)

*Input: the n − 1 MST merge heights `{ℓ_j}`. Output: how many regions, where the cut
sits, and a region label `r(·)` on every polygon.*

Take the gaps between consecutive merge heights and cut at the single largest one:

```
g_j = ℓ_{j+1} − ℓ_j ,   j = 1, …, n−2
j* = argmax_j g_j ,      τ = ( ℓ_{j*} + ℓ_{j*+1} ) / 2
```

Cut the MST at `τ`: remove every MST edge above `τ`. The tree falls into a **forest**;
its connected components are the **regions** of F. Assign each polygon its component's
label `r(·)`. The number of regions falls out of the single biggest jump — no `k` and no
hand-set `θ`.

### Step 4b (recommended) — significance instead of a hand-set threshold

The single-largest-gap rule can be jumpy when two gaps are close. Resample to decide
whether the cut is real: perturb the polygon attribute values `v` slightly (or bootstrap
the polygons), recompute the MST and its merge heights `{ℓ_j}`, repeat many times to
build a noise band for the gaps, and accept the break only if it sits above the band at
confidence `1 − α`. This is the bottleneck-bootstrap idea (AuToMATo) from the
persistence-clustering literature; it removes the last free parameter, so significance
comes from the data. It operates directly on the persistence diagram of Step 3 — the
stability property is what makes the resampled diagrams comparable.

> **Pass 1 is complete.** Regions and labels `r(·)` are fixed entirely on the clean
> merge-height signal. The full border list was not consulted, and never will be for the
> threshold decision.

---

## Step 5 — **PASS 2: inventory the walls** (all borders between different regions)

*Input: the full set of shared 1-cells `E`, plus the labels `r(·)` from Pass 1. Output:
the complete wall set, each with boundary strength and location.*

Scan **every** shared border and keep those whose two sides fell into different regions:

```
W = { e = (A, B) ∈ E : r(A) ≠ r(B) }
```

For each wall record:

```
boundary_strength = d(A, B)     (the dissimilarity across the shared border)
location          = the geographic 1-cell e and its two polygons A, B
```

Rank walls by `boundary_strength` to separate **strong** walls (high `d`) from **weak**
ones. Borders with `r(A) = r(B)` are interior fabric and are dropped.

**Terminology (honest, and applied throughout the wall table).** *Each wall is recorded
with strength equal to its border dissimilarity `d(A,B)`. For walls lying on the MST this
value coincides with the H0 death (merge) value of the filtration; for non-MST walls,
which close a cycle rather than merging two components and therefore fire no death,
`d(A,B)` is the raw border dissimilarity, reported on the same scale so that all walls
are comparable. A border qualifies as a wall by the region test `r(A) ≠ r(B)`, not by
the filtration pairing, which is why treating both cases uniformly is justified: both
measure the same physical quantity — attribute change across a shared edge.* We therefore
use **boundary strength** as the primary term in the wall table; the word **persistence**
is reserved for the MST/H0 walls, where `d(A,B)` is literally the length of a finite bar
`(0, ℓ_j)`.

**A wall is about region membership, not local `d` alone.** A sharp border whose two
sides happen to lie in the *same* region — a high-`d` edge that is bypassable by a gentle
detour — is interior fabric, not a wall. Wall status is a statement about `r(A) ≠ r(B)`.
(Whether such internal sharp edges should nonetheless enter the crime treatment set is a
question of **scale**, tested head-on in Step 7b: region-dividing walls vs. every locally
sharp interface — the internal sharp edges are the treatment increment.)

### Why Pass 2 needs the full border list (the correction)

The MST keeps only the n − 1 edges required to join everything and discards every other
shared border as a loop-closing spare. The discards are not random: by the **MST cycle
property, the edge removed from any cycle is always the heaviest edge in that cycle** —
heaviest meaning most dissimilar, i.e. **the sharpest border**. An MST-only wall
inventory is thus *biased against exactly the walls we care about most*: it undercounts
boundaries, and it undercounts them at the strong end. Region-finding and wall-inventory
therefore require different inputs.

### Worked micro-example — a wall the MST drops, Pass 2 recovers

A commercial block **C** touches two residential blocks **R1** and **R2**, which also
touch each other. Take a commercial index `v ∈ [0, 1]`:

```
v_C  = 1.00   (commercial)
v_R1 = 0.20   (residential)
v_R2 = 0.25   (residential)
```

Border strengths `d = |Δv| / max`:

```
d(C , R1)  = |1.00 − 0.20| / 1.00 = 0.80     ← strongest border
d(C , R2)  = |1.00 − 0.25| / 1.00 = 0.75
d(R1, R2)  = |0.20 − 0.25| / 0.25 = 0.20     ← gentle, same land-use
```

**MST (Pass-1 machinery).** Kruskal adds the two cheapest acyclic edges: R1–R2 (0.20),
then C–R2 (0.75). The third edge **C–R1 (0.80) closes the only cycle, so the MST drops
it** — the heaviest of the three, the cycle property in action.

**Regions (Pass 1).** Merge heights `{0.20, 0.75}`; the single gap sits between them, so
`τ = (0.20 + 0.75)/2 = 0.475`. R1–R2 (0.20 < τ) merges → R1 and R2 share a region; C–R2
(0.75 > τ) does not → C stays alone. Labels: `r(R1) = r(R2) ≠ r(C)`.

**Walls (Pass 2).** Scan all three borders:

```
C–R1 : r(C) ≠ r(R1)   →  WALL, boundary strength 0.80   ← RECOVERED (MST had dropped it)
C–R2 : r(C) ≠ r(R2)   →  WALL, boundary strength 0.75
R1–R2: r(R1) = r(R2)  →  interior, not a wall
```

An MST-cut-edge inventory reports **one** wall for block C (C–R2, 0.75). **Pass 2 reports
two** (C–R1 at **0.80** and C–R2 at 0.75) — and the one it restores is the *sharpest of
the three*. Block C is a commercial island walled on two sides by residential blocks;
only the two-pass inventory sees both walls — exactly the "crime on both edges of a
block" signal the study is after.

### Why this is **not** a return to RecursiveJenks

The threshold decision — how many regions, where the break sits — happens in Pass 1
**only** on the clean MST merge heights `{ℓ_j}`, never on the full border list. The full
border list enters **only afterward**, in Pass 2, to *label which borders are walls once
regions are fixed*. Pass 2 makes no threshold decision at all — it applies the
already-fixed regions to every border. The old Jenks pathology (searching for the cut
inside the full noisy pile of all borders, spares included) does not return: threshold
decision stays clean; wall inventory becomes complete.

---

## Optional diagnostic — H1 (enclosure structure)

One-dimensional persistent homology (H1) of the same filtration is computed **once, as a
diagnostic, not as a dependency**. An H1 class is a loop — a cycle of borders enclosing
an area — and its representative cycle is made of exactly the **non-MST, loop-closing
borders**. Enclosure matters to the crime hypothesis because it separates a region
*surrounded by* a different land use from one merely *adjacent to* it. Two honest
outcomes, and the method's validity rests on **neither**:

- **If significant H1 loops are found:** report them as enclosure structure (e.g. a
  residential pocket fully ringed by commercial blocks) and distinguish "surrounded by"
  from "adjacent to" in the crime analysis.
- **If no significant loops are found:** state that H1 was computed and revealed no
  significant enclosed regions in the study area — itself a valid, reportable result,
  indicating the boundary structure is **edge-like rather than enclosure-like**.

Region-finding (Pass 1) and wall-inventory (Pass 2) are unaffected either way; H1 only
attaches an enclosure label where one exists.

---

## Step 6 — Sharp walls versus street-level gradients

Working over the wall set `W` and the region interiors, classify transitions:

- **Homogeneous region** — internal border strengths are all small and close; no gap
  stands out.
- **Gradient region** — internal strengths rise in small, even steps with **no single
  dominant gap**: the signature of a gradual residential → commercial transition
  accumulating across space.
- **Sharp wall** — a **single dominant jump** in `d` separates one region from a
  neighbour.

A gradient measure along a chain of adjacent polygons `P_1, …, P_L` is the sequence
`d(P_1,P_2), d(P_2,P_3), …`: steadily rising with no spike = gradient; flat with one
spike = sharp wall. The distinction is exactly *(dominant gap present)* vs *(no dominant
gap)* — the Pass-1 test read locally. Because Pass 2 gives the **complete** wall set,
this classification covers every real border between regions, so a block flanked by two
sharp walls is described as such.

---

## Step 7 — Test whether crime accumulates at walls (over the full `W`)

We have three kinds of place: **walls** (the between-region borders `W` from Pass 2),
**gradient zones** (Step 6), and **homogeneous interiors**.

1. Around each wall `e ∈ W`, draw a spatial buffer of width `r`. Do the same for matched
   interior and gradient locations.
2. Count crime incidents in each buffer type.
3. Test with a **permutation / relocation test**: repeatedly re-place the wall set at
   random (respecting the graph and geography) to build a null distribution of "crime
   near a wall," then compare the observed count against it.

- If crime near walls significantly exceeds the null → **crime accumulates at
  boundaries** (the main hypothesis).
- Comparing **sharp-wall** buffers against **gradient-zone** buffers tests the finer
  claim: do abrupt residential–commercial edges attract more crime than gradual ones?
- Because every wall carries a **boundary strength** `d(A,B)` and a location, test the
  **dose–response** version: does crime rise with wall sharpness?

**Why over `W` and not the MST cut edges.** The complete wall set restores the sharpest,
MST-dropped borders and captures **both** sides of a walled-in block. Testing on the
undercounted MST set would drop strong walls from the treatment group and bias the
estimate toward the null.

### Step 7b — A scale test: regional walls vs. local sharp interfaces

The primary treatment set is the **regional walls** (macro scale) — the Pass-2
definition, topologically clean:

```
W_region = { (A,B) ∈ E : r(A) ≠ r(B) }
```

A second treatment set adds every **locally sharp interface**, regardless of whether the
two sides fall in the same region (micro / street scale):

```
W_local  = { (A,B) ∈ E : d(A,B) > τ }
```

The two sets are **nested, `W_region ⊆ W_local`**, and their difference is *exactly* the
set of **internal sharp edges** — borders that are sharp (`d > τ`) yet sit inside a
single region because a gentle detour connects the two sides (the "Larch Street" case).
*[The nesting is forced by the cycle property: if `r(A) ≠ r(B)` then the MST path between
A and B must contain a cut edge of weight `> τ`, and a non-MST border is the heaviest
edge on its cycle, so every between-region border already satisfies `d > τ`. Hence
`W_local \ W_region` is precisely the sharp borders whose two sides share a region.]*

**Run both, and read the contrast as a finding about scale — not as a robustness
footnote.** The increment `W_local \ W_region` is criminologically the most interesting
set in the study, not an annoyance: it is precisely the sharp residential/commercial
seams that a coarse regional map smooths over. The comparison therefore tests directly
**at what scale land-use boundaries channel crime**:

- **If `W_local` adds substantial crime signal over `W_region`** — the internal sharp
  edges also accumulate crime — then crime responds to **local land-use contrast**, and
  the regional partition is *too coarse* for the crime story. A finding.
- **If `W_local` adds nothing over `W_region`** — internal sharp edges look like ordinary
  interior — then it is specifically the **region-dividing walls** that matter, and
  separation at the regional scale (not mere local dissimilarity) is the operative
  mechanism. Also a finding, and the more surprising one.

Either outcome is informative about the scale at which boundaries organise crime — a
stronger result than "boundaries correlate with crime." Keep `W_region` as the primary,
topologically-clean definition; report the `W_region`-vs-`W_local` gap as a scale test.

**Known assumption (declared, not silent).** `W_local` reuses the **regional `τ`** as the
local-sharpness cutoff. That `τ` is the natural break in the *merge heights* — the right
threshold for "what separates regions" — and it is **not guaranteed** to be the right
cutoff for "what counts as a locally sharp street," which is a different question that
could carry its own natural break. We reuse `τ` for **parsimony**: introducing a second,
independent threshold would reopen the "where did this number come from?" question that
Step 4 worked to close. We therefore **state the reuse as an explicit assumption** rather
than letting it pass silently. The referee-facing alternative — letting the local cutoff
be its own bootstrap-derived quantity (Step 4b applied to the full border list) — is
noted but not adopted as primary, precisely to avoid a silent second parameter in the
robustness table.

---

## What we kept, and what we changed

**Kept (credited, unchanged):**

- The polygon complex and the symmetric TOPO dissimilarity (Steps 1–2).
- The **MST / forest framing** as the engine of region-finding (Pass 1).
- **Finding the natural break only among the merge heights `{ℓ_j}`** (previous revision).
- The **spatial record** for every boundary — extended to the full wall set.
- The **sharp-vs-gradient** distinction and the crime test.

**Changed / clarified:**

- **Two passes.** Pass 1 (Steps 3–4) finds regions from the MST merge heights; Pass 2
  (Step 5) inventories walls from **all** borders between different regions,
  `W = { (A,B) : r(A) ≠ r(B) }`.
- **The crime test runs over `W`** (complete), not the MST cut edges.
- **Scale test (Step 7b).** Regional walls `W_region = {r(A)≠r(B)}` vs. all local sharp
  interfaces `W_local = {d>τ}` are compared as a first-class question about the *scale* at
  which boundaries channel crime; the sets are nested and their difference is exactly the
  internal sharp edges. Reusing the regional `τ` as the local cutoff is declared as an
  explicit assumption.
- **Terminology fixed.** "Boundary strength `= d(A,B)`" is the primary recorded quantity;
  "persistence" is used only for MST/H0 bars, where it is literally a bar length.
- **MST reframed** as a threshold-finder for `τ`, not a boundary filter.
- **H1 added as an optional diagnostic** with both outcomes pre-stated; nothing depends
  on loops existing.
- **Adjacency declared** as rook (shared-edge) contiguity.

**Why this is safer, not just different:**

- **Completeness without contamination.** The threshold stays on the clean merge-height
  signal; the wall inventory is finally complete.
- **Removes a directional bias.** The MST-only inventory discards each loop's heaviest
  (sharpest) edge; Pass 2 removes that bias exactly where the study is most sensitive.
- **Earned label.** The persistence framing supplies stability and bootstrap
  significance, which a bare single-linkage recipe does not claim.

**Anticipated questions**

- *"Isn't Pass 2 just RecursiveJenks again?"* No — Pass 2 makes no threshold decision;
  it labels borders against regions already fixed on the merge heights.
- *"Isn't the region core just single-linkage / SKATER?"* Yes — and that is a strength
  (proven, stable). The contribution is the **complete** wall inventory, **boundary
  location and strength** as first-class outputs, the **sharp-vs-gradient** split, and
  the **crime-accumulation** test at certified boundaries.
- *"Why keep the MST if it drops walls?"* Because the MST is the right tool for the
  *region* question (merges happen only on MST edges) and the wrong tool for the *wall*
  question — so each pass uses the input suited to its job.
