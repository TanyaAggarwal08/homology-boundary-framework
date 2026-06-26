# Graph Report - .  (2026-06-15)

## Corpus Check
- 121 files · ~51,767 words
- Verdict: corpus is large enough that graph structure adds value.

## Summary
- 400 nodes · 699 edges · 29 communities (25 shown, 4 thin omitted)
- Extraction: 98% EXTRACTED · 2% INFERRED · 0% AMBIGUOUS · INFERRED: 16 edges (avg confidence: 0.82)
- Token cost: 170,830 input · 0 output

## Community Hubs (Navigation)
- [[_COMMUNITY_Dashboard App (research_code)|Dashboard App (research_code)]]
- [[_COMMUNITY_Stage 0 Data Preparation|Stage 0: Data Preparation]]
- [[_COMMUNITY_Dashboard Map Views|Dashboard Map Views]]
- [[_COMMUNITY_Crime-Theory & TDA Concepts|Crime-Theory & TDA Concepts]]
- [[_COMMUNITY_Run Persistence Store|Run Persistence Store]]
- [[_COMMUNITY_Figure Export (TDA)|Figure Export (TDA)]]
- [[_COMMUNITY_Stage 3 Spatial Graph|Stage 3: Spatial Graph]]
- [[_COMMUNITY_H1 Persistence  Loops (TDA)|H1 Persistence / Loops (TDA)]]
- [[_COMMUNITY_Stage 9 Crime Ratios (TDA)|Stage 9: Crime Ratios (TDA)]]
- [[_COMMUNITY_Stage 5 Boundary Network (research)|Stage 5: Boundary Network (research)]]
- [[_COMMUNITY_Stage 12 Sensitivity Tables (TDA)|Stage 12: Sensitivity Tables (TDA)]]
- [[_COMMUNITY_Stage 8 Crime Mapping (TDA)|Stage 8: Crime Mapping (TDA)]]
- [[_COMMUNITY_Stage 4 Crime Mapping (research)|Stage 4: Crime Mapping (research)]]
- [[_COMMUNITY_Stage 2 Sharpness Weights|Stage 2: Sharpness Weights]]
- [[_COMMUNITY_Stage 6 H0 Persistence & Threshold (research)|Stage 6: H0 Persistence & Threshold (research)]]
- [[_COMMUNITY_Stage 7 Boundary Classification (TDA)|Stage 7: Boundary Classification (TDA)]]
- [[_COMMUNITY_Stage 10 Permutation Test (TDA)|Stage 10: Permutation Test (TDA)]]
- [[_COMMUNITY_Stage 1 Block Attributes|Stage 1: Block Attributes]]
- [[_COMMUNITY_Stage 11 Null Model (TDA)|Stage 11: Null Model (TDA)]]
- [[_COMMUNITY_Stage 4 H0 Persistence (TDA)|Stage 4: H0 Persistence (TDA)]]
- [[_COMMUNITY_Stage 5 eps2 Threshold (TDA)|Stage 5: eps2 Threshold (TDA)]]
- [[_COMMUNITY_Pipeline Config|Pipeline Config]]
- [[_COMMUNITY_Region-Agnostic Framework|Region-Agnostic Framework]]
- [[_COMMUNITY_Leaflet Map Export|Leaflet Map Export]]
- [[_COMMUNITY_Paper Numbers|Paper Numbers]]

## God Nodes (most connected - your core abstractions)
1. `main()` - 33 edges
2. `run()` - 15 edges
3. `export_run_figures()` - 14 edges
4. `Dashboard app` - 14 edges
5. `load_json()` - 12 edges
6. `run()` - 11 edges
7. `draw_persistence_view()` - 10 edges
8. `Stage 0 run() — Data Preparation` - 10 edges
9. `Stage 3 run() — Spatial Graph Assembly` - 10 edges
10. `draw_map()` - 9 edges

## Surprising Connections (you probably didn't know these)
- `Stage 0 run() — Data Preparation` --conceptually_related_to--> `Crime-to-Segment Mapping`  [INFERRED]
  pipeline/stage0_data_prep.py → actual_code/Vancouver-Crime-Research/METHODOLOGY_AND_RESULTS.md
- `_norm_diff_scalar (value/age dissimilarity)` --implements--> `Normalized Boundary Dissimilarity`  [EXTRACTED]
  pipeline/stage5_boundary_network.py → DOCUMENTATION.md
- `Stage 2 run() — Sharpness Weights` --implements--> `Sharpness Weight w(A,B)`  [EXTRACTED]
  pipeline/stage2_sharpness.py → DOCUMENTATION.md
- `Stage 3 run() — Spatial Graph Assembly` --implements--> `Block-Adjacency Graph`  [EXTRACTED]
  pipeline/stage3_graph.py → DOCUMENTATION.md
- `Stage 1 run() — Block Attributes` --implements--> `Block Attribute Vectors (v_hat, a_hat, z_vec)`  [EXTRACTED]
  pipeline/stage1_attributes.py → actual_code/Vancouver-Crime-Research/METHODOLOGY_AND_RESULTS.md

## Hyperedges (group relationships)
- **Stage 0-6 Pipeline Flow** — stage0_data_prep_run, stage1_attributes_run, stage2_sharpness_run, stage3_graph_run, stage4_crime_mapping_run, stage5_boundary_network_run, stage6_persistence_run [EXTRACTED 1.00]
- **Four Boundary-Dissimilarity Attributes (value/age/zoning/all)** — stage5_boundary_network_norm_diff_scalar, stage5_boundary_network_zoning_tv_distance, concept_normalized_boundary_dissimilarity, config_weight_configs [INFERRED 0.75]
- **Dashboard Views (sharp/strength/persistence/crime/stats)** — app_draw_sharp_boundary_map, app_draw_boundary_diff_map, app_draw_persistence_view, app_draw_map, app_data_summary_card [EXTRACTED 1.00]
- **Stage 0-12 TDA Crime Pipeline** — stage0_data_prep_run, stage1_attributes_run, stage2_sharpness_run, stage3_graph_run, stage4_h0_persistence_run, stage5_threshold_run, stage6_h1_persistence_run, stage7_classify_run, stage8_crime_mapping_run, stage9_ratio_run, stage10_permutation_run, stage11_null_model_run, stage12_sensitivity_run [EXTRACTED 1.00]
- **H0 to Threshold to H1 Topology Flow** — h0_persistence, eps2_threshold, h1_persistence [EXTRACTED 1.00]
- **Permutation and Null-Model Significance Tests** — crime_concentration_ratio_r, permutation_test, null_model [EXTRACTED 1.00]

## Communities (29 total, 4 thin omitted)

### Community 0 - "Dashboard App (research_code)"
Cohesion: 0.07
Nodes (72): build_output_paths(), _crime_density_trace(), crime_tag(), csv_download_button(), data_summary_card(), _diff_bins(), draw_betti_chart(), draw_boundary_diff_map() (+64 more)

### Community 1 - "Stage 0: Data Preparation"
Cohesion: 0.06
Nodes (52): _build_address_index(), _build_blocks(), _canonicalize_street(), _classify_zoning(), _compute_centroids(), _derive_adjacency(), _even_side(), _find_raw() (+44 more)

### Community 2 - "Dashboard Map Views"
Cohesion: 0.05
Nodes (51): data_summary_card (Statistics view), draw_boundary_diff_map (Boundary strength view), draw_map (Crime map view), draw_persistence_view (Persistence view), draw_sharp_boundary_map (Sharp boundaries view), _load_boundary_classified, _load_boundary_network, Dashboard app.main (+43 more)

### Community 3 - "Crime-Theory & TDA Concepts"
Cohesion: 0.11
Nodes (31): Dashboard app, Betti Curve, Boundary/Interior Classification, Brantingham & Brantingham (1993), Block-Adjacency Graph, TDA Exclusion / eps1 Removal, Pipeline Config, Crime Concentration Ratio R (+23 more)

### Community 4 - "Run Persistence Store"
Cohesion: 0.18
Nodes (19): delete_run(), _ensure_dir(), get_runs_summary(), load_all_runs(), load_run(), load_runs_by_param(), _param_hash(), Run persistence — save, load, query, and delete pipeline runs.  Every run is sav (+11 more)

### Community 5 - "Figure Export (TDA)"
Cohesion: 0.2
Nodes (20): _build_paths(), _crime_tag(), _eps_tag(), export_run_figures(), _fig_betti(), _fig_cluster_quartile(), _fig_crime_vs_sharpness(), _fig_gap() (+12 more)

### Community 6 - "Stage 3: Spatial Graph"
Cohesion: 0.25
Nodes (12): _count_components(), _distance_metres(), _eps_tag(), _graph_components(), _haversine_m(), pipeline/stage3_graph.py Stage 3 - Spatial Graph  Constructs a weighted spatial, Great-circle distance in metres (region-independent)., If eps1_list provided, run for each eps1 in the list.     Returns dict of {(weig (+4 more)

### Community 7 - "H1 Persistence / Loops (TDA)"
Cohesion: 0.31
Nodes (12): _build_simplex_tree(), _edge_key(), _eps_tag(), _extract_h1_pairs(), _from_filtration_value(), _graph_components(), _path_between(), pipeline/stage6_h1_persistence.py Stage 6 - Strict H1 extraction using Gudhi Sim (+4 more)

### Community 8 - "Stage 9: Crime Ratios (TDA)"
Cohesion: 0.36
Nodes (10): _crime_tag(), _distance_m(), _eps_tag(), _inside_blocks_from_cycle(), _order_cycle(), _pair_key(), pipeline/stage9_ratio.py Stage 9 - Crime incidence ratios at levels 1/2/3., run() (+2 more)

### Community 9 - "Stage 5: Boundary Network (research)"
Cohesion: 0.27
Nodes (9): _load_block_attributes(), _norm_diff_scalar(), pipeline/stage5_boundary_network.py Stage 5 — Normalized Boundary-Dissimilarity, |x - y| / max(x, y), guarded against the all-zero case → 0.0., Total-variation distance between two zoning composition vectors ∈ [0,1]., block_id → (v_raw, a_raw, z_vec). Blocks without attributes are absent., Compute the normalized boundary-dissimilarity network.      Parameters     -----, run() (+1 more)

### Community 10 - "Stage 12: Sensitivity Tables (TDA)"
Cohesion: 0.38
Nodes (9): _build_table_vi(), _crime_tag(), _eps_tag(), _extract_row(), _latest_runs(), pipeline/stage12_sensitivity.py Stage 12 - Build paper-ready sensitivity tables, run(), _safe_name() (+1 more)

### Community 11 - "Stage 8: Crime Mapping (TDA)"
Cohesion: 0.38
Nodes (9): _crime_tag(), _eps_tag(), _nearest_segment(), _normalize_street_name(), _pair_key(), _parse_crime_hundred_block(), pipeline/stage8_crime_mapping.py Stage 8 - Crime-to-segment mapping and label jo, run() (+1 more)

### Community 12 - "Stage 4: Crime Mapping (research)"
Cohesion: 0.42
Nodes (8): _crime_tag(), _nearest_segment(), _normalize_street_name(), _pair_key(), _parse_crime_hundred_block(), pipeline/stage4_crime_mapping.py Stage 4 — Crime-to-segment mapping and edge-cou, run(), _safe_name()

### Community 13 - "Stage 2: Sharpness Weights"
Cohesion: 0.47
Nodes (7): _parse_zoning_vector(), pipeline/stage2_sharpness.py Stage 2 - Sharpness Weights  For every spatially ad, If weight_config_name is a key in config.WEIGHT_CONFIGS, use those weights., _resolve_weight_configs(), run(), _series_stats(), _validate_weight_sum()

### Community 14 - "Stage 6: H0 Persistence & Threshold (research)"
Cohesion: 0.32
Nodes (7): _h0_intervals(), pipeline/stage6_persistence.py Stage 6 — H0 Persistent Homology & Natural Bounda, Compute H0 persistence, derive the threshold, classify boundaries., Return H0 (birth, death) intervals for the weighted boundary graph.      Vertice, Pick the threshold at the largest meaningful gap in the H0 deaths.      Paramete, run(), select_threshold()

### Community 15 - "Stage 7: Boundary Classification (TDA)"
Cohesion: 0.43
Nodes (6): _eps_tag(), pipeline/stage7_classify.py Stage 7 - Boundary/Interior classification and persi, run(), _safe_name(), _uf_find(), _uf_union()

### Community 16 - "Stage 10: Permutation Test (TDA)"
Cohesion: 0.46
Nodes (7): _compute_r(), _crime_tag(), _eps_tag(), pipeline/stage10_permutation.py Stage 10 - Permutation significance test for obs, run(), _safe_div(), _safe_name()

### Community 17 - "Stage 1: Block Attributes"
Cohesion: 0.43
Nodes (5): pipeline/stage1_attributes.py Stage 1 — Block Attribute Vectors  Reads geocoded, Return (trimmed_mean, n_before, n_after) for a 1-D array.      Removes values mo, Run Stage 1.  If *outlier_sd_trim* is None, uses config default.      Returns th, run(), _trim_series()

### Community 18 - "Stage 11: Null Model (TDA)"
Cohesion: 0.48
Nodes (6): _components(), _edge_key(), _eps_tag(), pipeline/stage11_null_model.py Stage 11 - Null model for loop persistence struct, run(), _safe_name()

### Community 19 - "Stage 4: H0 Persistence (TDA)"
Cohesion: 0.47
Nodes (5): _eps_tag(), pipeline/stage4_h0_persistence.py Stage 4 - H0 Persistence with Spatial Merge Tr, Returns stage4_stats dict., run(), _safe_name()

### Community 20 - "Stage 5: eps2 Threshold (TDA)"
Cohesion: 0.6
Nodes (4): _eps_tag(), pipeline/stage5_threshold.py Stage 5 - Automatic eps2 threshold derivation from, run(), _safe_name()

## Ambiguous Edges - Review These
- `Vancouver Crime Research README` → `Methodology and Results`  [AMBIGUOUS]
  actual_code/Vancouver-Crime-Research/README.md · relation: references

## Knowledge Gaps
- **111 isolated node(s):** `pipeline/stage5_boundary_network.py Stage 5 — Normalized Boundary-Dissimilarity`, `|x - y| / max(x, y), guarded against the all-zero case → 0.0.`, `Total-variation distance between two zoning composition vectors ∈ [0,1].`, `block_id → (v_raw, a_raw, z_vec). Blocks without attributes are absent.`, `Compute the normalized boundary-dissimilarity network.      Parameters     -----` (+106 more)
  These have ≤1 connection - possible missing edges or undocumented components.
- **4 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **What is the exact relationship between `Vancouver Crime Research README` and `Methodology and Results`?**
  _Edge tagged AMBIGUOUS (relation: references) - confidence is low._
- **Why does `Dashboard app` connect `Crime-Theory & TDA Concepts` to `Dashboard Map Views`?**
  _High betweenness centrality (0.015) - this node is a cross-community bridge._
- **Why does `run_pipeline (Stage 0-6 orchestrator)` connect `Dashboard Map Views` to `Crime-Theory & TDA Concepts`?**
  _High betweenness centrality (0.011) - this node is a cross-community bridge._
- **Why does `Stage 3 run() — Spatial Graph Assembly` connect `Crime-Theory & TDA Concepts` to `Dashboard Map Views`?**
  _High betweenness centrality (0.010) - this node is a cross-community bridge._
- **What connects `pipeline/stage5_boundary_network.py Stage 5 — Normalized Boundary-Dissimilarity`, `|x - y| / max(x, y), guarded against the all-zero case → 0.0.`, `Total-variation distance between two zoning composition vectors ∈ [0,1].` to the rest of the system?**
  _111 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `Dashboard App (research_code)` be split into smaller, more focused modules?**
  _Cohesion score 0.07 - nodes in this community are weakly interconnected._
- **Should `Stage 0: Data Preparation` be split into smaller, more focused modules?**
  _Cohesion score 0.06 - nodes in this community are weakly interconnected._