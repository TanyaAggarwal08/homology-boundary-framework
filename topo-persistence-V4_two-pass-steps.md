# From Polygon Complex to Regions **and Walls** — Revised Steps 3–7 (two-pass)

*Working notes: region-finding and wall-inventory are two different jobs with two
different inputs.*

This revision keeps Steps 1 and 2 exactly as written, and it keeps the previous
revision's best decision — **finding the natural breaks among the MST merge heights,
not among all shared boundaries.** It also keeps the two ideas we credited from the
original construction: the **MST/forest framing** and the **retention of spatial
location** for every boundary. What it corrects is a conflation: the plan as written
uses a single pass to do two jobs that need different inputs. We split them.

---

## The argument in one paragraph (read this first)

There are **two** questions, and they must not share an input. **(1) How does the map
divide into regions, and where are the natural breaks?** That question is answered
*only* on the clean signal — the **n − 1 MST merge heights** — exactly as the previous
revision insists. **(2) Once the regions are fixed, which borders are walls between
them, and how strong is each?** That question must be answered on the **full set of
shared borders**, because the MST deliberately keeps only the n − 1 edges it needs to
join everything and throws the rest away as "loop-closing spares" — and, by the MST
cycle property, *the spare it throws away from each loop is always the heaviest edge
in that loop, i.e. the sharpest border*. So if we inventory walls from MST edges alone
we systematically discard the sharpest walls and **undercount boundaries** — fatal for
a study whose whole claim is "crime accumulates at boundaries." The fix is a clean
two-pass split: **Pass 1 finds the regions from the MST merge heights; Pass 2
inventories the walls from every border whose two sides ended up in different
regions.** The threshold decision never touches the full border list, so the old
RecursiveJenks pathology does not return.

---

## Steps 1–2 — unchanged

Step 1 builds the polygon complex F (polygons = 2-cells, shared boundaries = 1-cells,
vertices = 0-cells). Step 2 assigns each shared 1-cell `e = (A, B)` the symmetric TOPO
dissimilarity

```
d(A, B) = |v_A − v_B| / max(v_A, v_B),      0 ≤ d ≤ 1
```

`d = 0` means identical, `d → 1` maximally different. Nothing here changes.

---

## Step 3 (revised) — Build the merge structure (0-D persistence)

Form the contiguity graph `G = (V, E, w)`: `V` = polygons, `E` = shared 1-cells,
`w(e) = d(A, B)`. Sweep a threshold `t` upward from 0 to 1 and keep the borders gentle
enough to have been crossed:

```
G_t = ( V , { e ∈ E : w(e) ≤ t } )
```

The regions at level `t` are the connected components of `G_t`. This is 0-dimensional
persistent homology of the sublevel filtration, and it is **identical to single-linkage
clustering on the contiguity graph** (equivalently SKATER's region core). A merge can
only happen along an edge of the **minimum spanning tree** of `G`; there are exactly
**n − 1** such edges. Sort their weights — the **merge heights**:

```
ℓ_1 ≤ ℓ_2 ≤ … ≤ ℓ_{n−1}
```

Each region is born at `t = 0` and dies at the merge height of the edge that absorbs
it, so its persistence is `ℓ_j`. One region (the whole map) never dies. A large `ℓ_j`
means a region held out to a high dissimilarity before merging — a sharp separation; a
small `ℓ_j` is a gentle interior merge.

> **This sequence `{ℓ_j}` is the input to Pass 1 — and to Pass 1 only.** It is never the
> input to the wall inventory.

---

## Step 4 — **PASS 1: find the regions** (break on the merge heights)

*Input: the n − 1 MST merge heights `{ℓ_j}`. Output: how many regions, where the cut
sits, and a region label `r(·)` for every polygon.*

Take the gaps between consecutive merge heights and cut at the single largest one:

```
g_j = ℓ_{j+1} − ℓ_j ,   j = 1, …, n−2
j* = argmax_j g_j ,      τ = ( ℓ_{j*} + ℓ_{j*+1} ) / 2
```

Cut the MST at `τ`: remove every MST edge with weight above `τ`. The tree falls into a
**forest**; its connected components are the **regions** of F. Assign each polygon its
component's label `r(·)`. The number of regions falls out of the single biggest jump —
no `k` is chosen in advance and no hand-set `θ` is needed.

### Step 4b (recommended) — significance instead of a hand-set threshold

The single-largest-gap rule can be jumpy when two gaps are close. To decide which cut
is real rather than noise, **resample**: perturb the polygon attribute values `v`
slightly (or bootstrap the polygons), recompute the MST and its merge heights `{ℓ_j}`,
repeat many times to build a noise band for the gaps, and accept the break only if it
sits above the band at confidence `1 − α`. This is the bottleneck-bootstrap idea from
the persistence-clustering literature (AuToMATo). It removes the last free parameter:
significance now comes from the data.

> **Pass 1 is now complete.** We have regions and a label `r(·)` on every polygon,
> decided entirely on the clean MST merge-height signal. We did **not** look at the
> full border list to make this decision, and we never will.

---

## Step 5 — **PASS 2: inventory the walls** (all borders between different regions)

*Input: the **full** set of shared 1-cells `E`, together with the region labels `r(·)`
fixed in Pass 1. Output: the complete wall set, each with strength and location.*

With regions fixed, define the **wall set** by scanning **every** shared border and
keeping those whose two sides fell into different regions:

```
W = { e = (A, B) ∈ E : r(A) ≠ r(B) }
```

Every such border is a genuine wall between two qualitatively different regions. For
each wall keep the same spatially-embedded record the construction always asked for:

```
( birth , death , location ) = ( 0 , d(A, B) , geo-coords of e and its two polygons )
strength = death − birth = d(A, B)
```

Rank walls by `d` to separate **strong** walls (high `d`) from **weak** ones. Borders
with `r(A) = r(B)` are interior fabric and are dropped.

### Why Pass 2 needs the full border list (inherit this reasoning)

The MST keeps only the **n − 1** edges required to join everything and discards every
other shared border as a loop-closing spare. But a discarded border can be a **real,
sharp wall**. Worse, the discards are not random: by the **MST cycle property, the edge
removed from any cycle is always the heaviest edge in that cycle** — and heaviest means
**most dissimilar**, i.e. **the sharpest boundary**. So an MST-only wall inventory is
*biased against exactly the walls we care about most.* It undercounts boundaries, and
it undercounts them precisely at the strong end. For a study claiming "crime
accumulates at boundaries," that undercount biases the treatment set and weakens the
result. Region-finding and wall-inventory therefore need different inputs.

### Worked micro-example — a wall the MST drops, Pass 2 recovers

A commercial block **C** touches two residential blocks **R1** and **R2**, which also
touch each other. Take a commercial index `v ∈ [0, 1]`:

```
v_C  = 1.00   (commercial)
v_R1 = 0.20   (residential)
v_R2 = 0.25   (residential)
```

The three shared borders and their dissimilarities `d = |Δv| / max`:

```
d(C , R1)  = |1.00 − 0.20| / 1.00 = 0.80     ← strongest border
d(C , R2)  = |1.00 − 0.25| / 1.00 = 0.75
d(R1, R2)  = |0.20 − 0.25| / 0.25 = 0.20     ← gentle, same land-use
```

**MST (Pass-1 machinery).** Kruskal adds the two cheapest acyclic edges: R1–R2 (0.20),
then C–R2 (0.75). The third edge **C–R1 (0.80) closes the only cycle, so the MST drops
it** — and note it is the *heaviest* of the three, the cycle property in action.

**Regions (Pass 1).** The merge heights are `{0.20, 0.75}`; the largest (only) gap sits
between them, so `τ = (0.20 + 0.75)/2 = 0.475`. R1–R2 (0.20 < τ) merges → R1 and R2
share a region; C–R2 (0.75 > τ) does not → C stays alone. Labels: `r(R1) = r(R2) ≠
r(C)`.

**Walls (Pass 2).** Scan **all three** borders and keep the between-region ones:

```
C–R1 : r(C) ≠ r(R1)   →  WALL, strength 0.80   ← RECOVERED (MST had dropped it)
C–R2 : r(C) ≠ r(R2)   →  WALL, strength 0.75
R1–R2: r(R1) = r(R2)  →  interior, not a wall
```

An **MST-cut-edge inventory reports one wall** for block C (C–R2, 0.75). **Pass 2
reports two** (C–R1 at **0.80** *and* C–R2 at 0.75) — and the one it restores is the
*sharpest of the three*. Block C is a commercial island walled on two sides by
residential blocks; only the two-pass inventory sees **both** walls — exactly the
"crime on both edges of a block" signal the study is after.

### Why this is **not** a return to RecursiveJenks (state this clearly)

The threshold decision — how many regions, where the natural break sits — happens in
Pass 1 **only** on the clean MST merge heights `{ℓ_j}`. It is never computed on the
full border list. The full border list enters **only afterward**, in Pass 2, to *report
which borders are walls once the regions are already fixed*. The original Jenks problem
was searching for the cut *inside* the full noisy pile of all borders (spares
included); that search does not come back, because Pass 2 makes no threshold decision
at all — it just labels borders against regions that are already set. **Threshold
decision stays clean; wall inventory becomes complete.**

---

## Step 6 (revised) — Sharp walls versus street-level gradients

This is where the construction speaks to the research question: which transitions are
**sharp walls** and which are **gentle ramps** (residential slowly becoming
commercial). Work over the wall set `W` and the region interiors:

- **Homogeneous region** — internal border dissimilarities are all small and close; no
  gap stands out.
- **Gradient region** — internal dissimilarities rise in small, even steps with **no
  single dominant gap**: the signature of a gradual residential → commercial transition
  accumulating across space.
- **Sharp wall** — a **single dominant jump** in `d` separates one region from a
  neighbour.

A simple gradient measure along a chain of adjacent polygons `P_1, P_2, …, P_L` is the
sequence `d(P_1,P_2), d(P_2,P_3), …`. A steadily rising sequence with no spike is a
gradient; a flat sequence with one spike is a sharp wall. The distinction is exactly
*(dominant gap present)* vs. *(no dominant gap)* — the same test used to place the cut
in Pass 1, now read locally.

Because Pass 2 gives the **complete** wall set, this classification is applied to every
real border between regions, not only to the n − 1 MST edges — so a block flanked by
two sharp walls is correctly described as such.

---

## Step 7 (revised) — Test whether crime accumulates at walls (**over the full W**)

Now the topology feeds the criminology. We have three kinds of place: **walls** (the
between-region borders `W` from Pass 2), **gradient zones** (Step 6), and
**homogeneous interiors**.

1. Around each wall `e ∈ W`, draw a spatial buffer of width `r`. Do the same for a
   matched set of interior and gradient locations.
2. Count crime incidents in each buffer type.
3. Test with a **permutation / relocation test**: repeatedly re-place the wall set at
   random (respecting the graph and geography) to build a null distribution of "crime
   near a wall," then compare the observed count against it.

- If crime near walls significantly exceeds the null → **crime accumulates at
  boundaries** (the main hypothesis).
- Comparing **sharp-wall** buffers against **gradient-zone** buffers tests the finer
  claim: do abrupt residential–commercial edges attract more crime than gradual ones?
- Because every wall carries a strength `d(A,B)` and a location, test the
  **dose–response** version: does crime rise with wall sharpness?

**Why running the test over `W` (not the MST cut edges) matters.** The complete wall
set restores the sharpest, MST-dropped borders and, crucially, captures **both** sides
of a walled-in block. Seeing crime pile up on *both* commercial/residential edges of a
block is stronger, less accident-prone evidence than seeing only the one edge the MST
happened to keep. Testing on the undercounted MST set would dilute the treatment group
with the strong walls missing — biasing the estimate toward the null.

---

## What we kept, and what we changed (summary for the discussion)

**Kept (all correct, all retained):**

- The polygon complex and the symmetric TOPO dissimilarity (Steps 1–2).
- The **MST / forest framing** and the merge-height view of region structure — the
  professor's construction, unchanged as the engine of Pass 1.
- **Finding the natural break only among the merge heights `{ℓ_j}`** (the previous
  revision's fix) — untouched.
- The **spatial record** for every boundary `(birth, death, location)` — kept and, in
  fact, extended to the full wall set.
- The **sharp-vs-gradient** distinction and the crime test.

**Changed (one idea):**

- **Split the single pass into two.** *Pass 1* (Steps 3–4) finds regions from the MST
  merge heights. *Pass 2* (Step 5) inventories walls from **all** borders between
  different regions: `W = { (A,B) : r(A) ≠ r(B) }`.
- The **crime test now runs over `W`**, the complete wall set, not the MST cut edges.

**Two reasons this is safer, not just different:**

- **Completeness without contamination.** The threshold stays on the clean merge-height
  signal (no Jenks-on-all-borders regression), while the wall inventory is finally
  complete. We get both guarantees at once.
- **Removes a directional bias.** The MST-only inventory doesn't merely miss borders at
  random — by the cycle property it discards the **heaviest edge of every loop**, i.e.
  the sharpest walls. Pass 2 removes that bias exactly where the study is most
  sensitive.

**Anticipated questions**

- *"Isn't Pass 2 just RecursiveJenks again?"* No — Pass 2 makes **no** threshold
  decision. Regions are already fixed by Pass 1 on the merge heights; Pass 2 only labels
  borders against them. The cut is never searched for in the full border pile.
- *"Isn't the region core just single-linkage / SKATER?"* Yes, and that is a strength:
  it is proven and stable. The contribution is (a) boundary **location and strength** as
  first-class outputs, (b) **complete** wall inventory via the two-pass split, (c)
  separating **sharp walls from gradients**, and (d) testing **crime accumulation** at
  topologically certified boundaries.
- *"Why keep the professor's MST at all if it drops walls?"* Because the MST is the
  right tool for the *region* question (merges happen only on MST edges) — it is simply
  the wrong tool for the *wall* question. Each pass uses the input suited to its job.
