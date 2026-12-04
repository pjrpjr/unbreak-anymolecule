# WISH-P08 Gen-1 Hostile Red-Team Falsification Report

> **Auditor**: `@hostile-redteam`
> **Audit Target**: Gen-1 `data/unbreak.db` (846 molecules, 5,112 facilities, 22,687 facility-chemical rows, 358 reactions, 697 incidents, 707 thermal observations), `src/unbreak_anymolecule/`, and `web/`
> **Executable Falsification Suite**: [`tests/test_redteam_falsification.py`](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/tests/test_redteam_falsification.py)
> **Blind Ground-Truth Benchmark**: [`redteam/HISTORICAL_CASCADES_GROUND_TRUTH.json`](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/redteam/HISTORICAL_CASCADES_GROUND_TRUTH.json)
> **Verdict**: **GEN 1 FALSIFIED — `19 FAILED / 6 PASSED` (`25` hostile tests under `pytest -W error`; `ruff check` 0 warnings). GEN-2 ARCHITECTURAL REBUILD MANDATORY.**

---

## 1. Executive Scorecard — What Held vs. What Shattered

### What Gen 1 Got Right (6 / 25 Passing Hostile Checks)
1. **Semiconductor Fabs (`334413`), Distributors (`424690`), Paint Formulators (`325510`), Brick Kilns (`3271xx`), Power Plants (`2211xx`)**: Zero leaks into `synthesis_producer` (`Intel Ocotillo 85248NTLCR4500S`, `Sherwin-Williams 75041SHRWN2802W`, `Tilley 02081CLLHN18IND`, `Univar 75238VNWTR10889` all correctly excluded from synthesis capacity pools).
2. **WGS84 Coordinate Hygiene**: Zero unsigned positive US longitudes, zero Null Island `(0, 0)` coordinates, zero out-of-range DDMMSS integers (`5,112` valid facilities across 25 countries).
3. **Electronic-Grade HF Purity Gate (when explicitly requested)** & **Polymorph Separation**: `14808-60-7` (UHP Quartz) and `7631-86-9` (Amorphous/Fused Silica) preserved as distinct CAS nodes despite colliding on PubChem `CID=24261`.
4. **Two Historical Regional/Country Replays Passed Out of the Box**: `HIST-05A` (2021 Winter Storm Uri TX+LA freeze: recall `1.00`, 3 hops, CBI `97.01`) and `HIST-06` (2019 Japan–Korea 6N HF/6FDA curbs: recall `1.00`, 2 hops, CBI `93.54`).

### Why Gen 1 Is Fundamentally Broken for Production (19 / 25 Failing Hostile Checks)

| Finding ID | Severity | Structural Failure Mode | Exact Live Evidence in Gen 1 | Failing Red-Team Tests |
| :--- | :--- | :--- | :--- | :--- |
| **`F-01`** | **P0 CRITICAL** | **Zombie Exploded Plant Active as Giant Producer** | `GLOBAL-US-TPC-PORT-NECHES` stays active as a `240.0`-weight `106-99-0` Butadiene producer despite Nov 27, 2019 explosion & permanent terminal conversion (EPA TRI `77651TXSPT212SP` itself proves `NAICS 424690`, 0 synthesis!). | `test_trap_tpc_port_neches_zombie_terminal_not_active_butadiene_producer` |
| **`F-02`** | **P0 CRITICAL** | **US Physical Plant Double-Counting (TRI vs `GLOBAL-US-*` Clones) + 10x–61x Weight Scale Distortion** | **49 / 58** `GLOBAL-US-*` complexes duplicate US EPA TRI sites (**14+** double-count identical CAS synthesis edges, e.g. Honeywell Geismar, Dow Plaquemine, Covestro Baytown). Global weights (`240–480`) dwarf TRI weights (`1.5–50`) up to **61x** -> shocking real Dow Plaquemine TRIFID `70765THDWCHIGHW` produces **0.00 recall** on EO & MEG! | `test_no_us_physical_plant_double_counting_between_tri_and_global_staging`, `test_capacity_weight_scale_consistency_between_tri_and_global`, `test_replay_case5b_dow_plaquemine_eo_fire_via_real_trifid` |
| **`F-03`** | **P0 CRITICAL** | **Substitute Ranker Completely Ignores Recorded Safety Incidents + 10.6% CSB Stopword Mismatches** | `substitutes.py` never reads `graph.incidents_by_facility` (`GLOBAL-US-HONEYWELL-GEISMAR` has 3 incidents yet ranks #2 HF substitute with zero warnings!). `csb.py:204` matches generic words (`products`, `chemical`, `gas`, `energy`, `usa`), mislinking `Air Products` -> `Universal Stainless & Alloy Products`, `PG&E` -> `Airgas`, `Nippon Chemical` -> `Nouryon`, `TS USA` -> `Univar` (**23 / 218** links suspect!). | `test_csb_incident_matcher_zero_stopword_false_positives`, `test_substitute_ranker_flags_facilities_with_recorded_incidents` |
| **`F-04`** | **P0 CRITICAL** | **Pesticide/Refinery Formulation Blenders & Steel-Mill Trace Metalloids Leaking Into `synthesis_producer`** | `325320` pesticide formulators (`31774BLDCRHWY12`, `31794BLDCRMAGNO` Adama) marked `synthesis_producer` of NMP (`872-50-4`) despite `formulation_flag=1`! `324110` petroleum refineries hold **825** synthesis edges (**543** fuel-blending `formulation_flag=1`, **253** captive `sale=0`). `331110` iron plant (`7837WVSTLP28KAY` ArcelorMittal HBI) crowned #1 Arsenic (`7440-38-2`) supplier for GaAs wafers! | `test_trap_pesticide_and_refinery_formulation_blenders_excluded_from_synthesis`, `test_trap_steel_mill_not_electronic_arsenic_producer` |
| **`F-05`** | **P1 HIGH** | **5 of 7 Historical Cascade Replays Fail + Missing CAS Aliases + Unsafe Region Substring Match** | `HIST-04` Evonik Marl (`max_hops=0 < 3` because Hop-0 collapses all 5 PA-12 intermediates!); `HIST-02` Ukraine Neon (`CBI 65.39 < 70`, 4d pipeline gas lag instead of 4–6 wk rare-gas cylinder stock); `HIST-03` China Ga/Ge (`max_hops=2 < 3`); `HIST-01` Spruce Pine lacks `outage_duration_days` (14d real restart vs 60–180d buffer); missing CAS aliases `24937-16-4` (PA-12 homopolymer) & `60676-86-0` (Fused Silica); `propagator.py:104` substring match causes `('US','OR')` to wipe out `North Carolina`, `Georgia`, `Florida`! | `test_replay_case1..4`, `test_replay_case5b`, `test_trap_purity_grade_and_polymorph_separation`, `test_propagator_region_matching_rejects_unsafe_substring_collisions` |
| **`F-06`** | **P1 HIGH** | **VIIRS Spatial Bleed on Non-Thermal Sites + 7-Day Cumulative Overwrite Double-Counting** | **10** `thermal_signature_expected=0` facilities (**50 rows**, e.g. `GLOBAL-US-LINDE-EAST-CHICAGO` 24 hits at 2.01 km, `GLOBAL-FR-AIR-LIQUIDE-FOS` 19 hits at 2.37 km, `GLOBAL-US-NOURYON-LA-PORTE` 11 hits at 2.25 km) falsely tagged `active_thermal` from neighboring steel/petrochem flares! And `viirs.py:326` writes `len(fac_window_dets)` (7d total!) into the single `latest_date` row (`70047TRNSM14902`: prior 5 days sum 51, Dec 3 overwritten with `57`), double-counting every detection! | `test_viirs_zero_false_dark_and_zero_non_thermal_spatial_bleed`, `test_viirs_daily_observations_do_not_double_count_7d_window` |
| **`F-07`** | **P1 HIGH** | **Stoichiometric Mass-Conservation Violations & 88% Isolated ORD Islands** | **5** industrial reactions violate conservation of mass (`SUM(reactant mass_ratio) < 0.85`): critically, `IND-POLY-080` (Butadiene Hydrocyanation to HMDA) **omits Hydrogen Cyanide (`74-90-8`)** (`sum_mr=0.62`); 4 hydration/SMR routes omit `H2O`. **90 / 102 (88.2%)** ORD reactions are disconnected islands with zero linked synthesis plants. | `test_stoichiometric_mass_conservation_and_no_missing_key_reactants` |
| **`F-08`** | **P1 HIGH** | **Web Observatory CSP Self-Violation, 2x–3x Solver Drift vs Python & Missing Core Views** | `web/app.js:356-357` injects inline `style="..."` violating `index.html`'s `style-src 'self'` CSP; `app.js:705-709` calls `.toLocaleString()` on `String()` (no-op); JS propagator omits `evaluateRouteAlternatives` & `parentHhi` causing **2x–3x capacity-share divergence vs Python** (`7440-21-3` PY `0.427` vs JS `0.826`; Ibuprofen `15687-27-1` PY `0.323` vs JS `1.000`); lacks BOM reverse upstream Tier-3/4 tracer, Regional Shock simulator (TX/LA Uri), and Historical Replay Backtest view! | `test_web_app_zero_inline_style_csp_violations_and_valid_number_formatting`, `test_web_app_includes_upstream_chokepoint_tracer_regional_shocks_and_replay_backtest` |

---

## 2. Detailed Forensic Evidence

### `F-01` & `F-02`: Double-Counted US Clones, Zombie Terminal & 61x Capacity Distortion
Exact SQL cross-check between US `epa_tri` facilities and US `verified_global_registry` staged complexes:
- **49 of 58** `GLOBAL-US-*` rows duplicate physical EPA TRI plants within `0.06°` (~5 km).
- **14+ pairs double-count the EXACT same `cas_number` as `synthesis_producer`**, including:
  - `70734LLDSGHWY31` (`HONEYWELL INTERNATIONAL INC GEISMAR PLANT`) **+** `GLOBAL-US-HONEYWELL-GEISMAR` -> BOTH produce `7664-39-3` (HF) (and `70734LLDSGHWY31` is misclassified `air_separation_standalone` `therm=0` because of NAICS `325120`, while its clone is `therm=1`!).
  - `70765THDWCHIGHW` (`THE DOW CHEMICAL CO - LOUISIANA OPERATIONS`) **+** `GLOBAL-US-DOW-PLAQUEMINE` -> BOTH produce `107-21-1` (MEG), `75-21-8` (EO), `74-85-1` (Ethylene).
  - `77520MBYCR8500W` (`COVESTRO LLC`) **+** `GLOBAL-US-COVESTRO-BAYTOWN` -> BOTH produce `62-53-3`, `75-44-5`, `80-05-7`.
  - `77651TXSPT212SP` (`TPC GROUP`, 2024 EPA TRI `NAICS 424690 distributor_terminal`, `0` synthesis edges) **+** `GLOBAL-US-TPC-PORT-NECHES` (`NAICS 325110 petrochemical_complex`, **ACTIVE `106-99-0` Butadiene weight `240.0`** — despite being permanently destroyed in the Nov 27, 2019 explosion!).
- **Weight Scale Distortion (`epa_tri_basic_plus` vs `verified_global_registry`)**:

| CAS | Molecule | EPA TRI Plants / Sum / Max Weight | Global Staged Plants / Sum / Max Weight | Max Ratio (Global / TRI) |
| :--- | :--- | ---: | ---: | ---: |
| `7664-39-3` | Hydrogen Fluoride | 8 plants / sum `47.5` / max `10.0` | 13 plants / sum `2,910.0` / max `340.0` | **34.0x** (total pool **61x**) |
| `75-21-8` | Ethylene Oxide | 15 plants / sum `189.5` / max `25.0` | 19 plants / sum `5,050.0` / max `380.0` | **15.2x** (total pool **26.6x**) |
| `107-21-1` | Monoethylene Glycol | 21 plants / sum `262.5` / max `50.0` | 11 plants / sum `3,100.0` / max `420.0` | **8.4x** |
| `67-56-1` | Methanol | 39 plants / sum `481.5` / max `50.0` | 5 plants / sum `1,580.0` / max `420.0` | **8.4x** |

Because `GLOBAL-*` weights are inflated 10x–34x over `TRI_MAX_AMOUNT_WEIGHTS`, shocking real EPA TRI Dow Plaquemine (`70765THDWCHIGHW`) drops its EO share below `min_propagated_share = 0.05` and returns **`RECALL = 0.00`** on Ethylene Oxide (`75-21-8`) and MEG (`107-21-1`)!

---

### `F-03`: CSB Incident Stopword Mismatches & Substitute-Ranker Blindness
Live query on `incidents JOIN facilities WHERE source_system='csb'` (`218` matched incidents) revealed **23 suspected false-positive company links (`10.6%`)** caused by `csb.py:204` (`any(tok in fname for tok in tokens[:2])`) matching unstripped generic words:
- `CSB-REL-186`: `Air Products (Bridgeville, PA)` -> wrongly attached to `15017CYTMPMAYER` (`UNIVERSAL STAINLESS & ALLOY PRODUCTS INC`)
- `CSB-REL-215`: `Nippon Chemical (Pasadena, TX)` -> wrongly attached to `77507KZCHM13000` (`NOURYON FUNCTIONAL CHEMICALS LLC`)
- `CSB-REL-283`: `Chemical Products Corporation (Cartersville, GA)` -> wrongly attached to `30120CLRKC103WA` (`INNOVATIVE CHEMICAL TECHNOLOGIES INC`)
- `CSB-REL-285`: `Pacific Gas and Electric (San Jose, CA)` -> wrongly attached to `95110RGSXX441HB` (`AIRGAS USA LLC - SAN JOSE`)
- `CSB-REL-99`: `Dominion Energy (Akron, OH)` -> wrongly attached to `4430WLTRRN12EWA` (`ALTERRA ENERGY LLC`)
- `CSB-REL-338`: `CenterPoint Energy (Houston, TX)` -> wrongly attached to `7702WPRNCN777WA` (`VIBRANTZ ENERGY LLC`)
- `CSB-REL-405`: `TS USA (Chattanooga, TN)` -> wrongly attached to `37406VNWTRTHREE` (`UNIVAR SOLUTIONS USA`)

Simultaneously, `src/unbreak_anymolecule/graph/substitutes.py` **never inspects `graph.incidents_by_facility`** at all—ranking facilities with multiple fatal/severe chemical releases (e.g., `GLOBAL-US-HONEYWELL-GEISMAR`, 3 recorded incidents) at the very top (`82.7/100`) with zero incident warning or score penalty.

---

### `F-04`: Synthesis-vs-Blending Leakage in `325320`, `324110`, and `331110`
- **Pesticide Formulators Claiming NMP Synthesis**: `31774BLDCRHWY12` (`MAKHTESHIM AGAN / ADAMA OCILLA`, NAICS `325320`) and `31794BLDCRMAGNO` (`ADAMA TIFTON`, NAICS `325320`) report `formulation_flag=1` on NMP (`872-50-4`) — yet `classifier.py:259` assigns `synthesis_producer` (`conf=0.95`) because `3253` is blanket-listed in `SYNTHESIS_NAICS_PREFIXES`!
- **Petroleum Refinery Fuel-Blending Pollution**: `97` refineries (`NAICS 324110`) hold **825** `synthesis_producer` edges (`28.6%` of the global synthesis pool), including **543** with `formulation_flag=1`/`repackaging_flag=1` (gasoline/fuel-pool blending of Toluene, Xylene, Benzene, Hexane, Naphthalene) and **253** with `sale_dist_flag=0` (captive-only refinery streams!).
- **Steel Mill as Electronic Arsenic Supplier**: Running `generate_bom_dossier` on `1303-00-0` (Gallium Arsenide) surfaced **`7837WVSTLP28KAY` (`ARCELORMITTAL TEXAS HBI LLC`, NAICS `331110` iron direct-reduction plant)** as the top upstream Arsenic (`7440-38-2`) supplier!

---

### `F-05`: Blind 7-Case Historical Cascade Replay Results (Gen 1 Baseline)

| Case ID | Trigger Tested | Recall | Precision | Hops (Exp) | Pred Lag vs. Obs Lag (d) | CBI (Exp) | Gen-1 Result & Root Cause |
| :--- | :--- | ---: | ---: | :---: | :---: | ---: | :--- |
| **`HIST-01`** | Spruce Pine Sibelco + TQC (`6N`) | `1.00` | `0.29` | `3` (`>=3`) | `[49,216]` vs `[45,180]` | `86.6` (`>=75`) | **FAIL (missing `outage_duration_days` -> cannot distinguish 14d buffer-absorbed halt vs 120d stop; missing `60676-86-0`)** |
| **`HIST-02`** | Ukraine Ingas + Cryoin (`6N`) | `0.67` | `0.40` | `1` (`>=1`) | **`[4,18]`** vs `[21,60]` | **`65.4`** (`>=70`) | **FAIL (CBI < 70; `industrial_gas` 3–14d buffer mismodels 4–6 wk rare-gas cylinder stocks!)** |
| **`HIST-03`** | China Export Control (`6N`) | `1.00` | `0.13` | **`2`** (`>=3`) | `[16,171]` vs `[30,90]` | `93.3` (`>=80`) | **FAIL (`max_hops=2 < 3`: Hop-0 country sweep swallowed both upstream Ga/Ge & downstream compounds)** |
| **`HIST-04`** | Evonik Marl CDT Explosion | `1.00` | `0.83` | **`0`** (`>=3`) | `[21,81]` vs `[14,45]` | **`82.8`** (`>=85`) | **FAIL (`max_hops=0`: Hop-0 listed all 5 PA-12 intermediates on Marl instead of unit-scoped CDT cascade; missing `24937-16-4` alias!)** |
| **`HIST-05A`** | Winter Storm Uri (`US/TX`, `US/LA`) | `1.00` | `0.03` | `3` (`>=3`) | `[4,125]` vs `[14,60]` | `97.0` (`>=85`) | **PASS** (note: `propagator.py:104` substring match is broken on `"OR"`, `"LA"` vs full state names!) |
| **`HIST-05B`** | Dow Plaquemine TRIFID `70765THDWCHIGHW` | **`0.00`** | `0.00` | **`0`** (`>=1`) | `[30,132]` vs `[14,60]` | `80.9` (`>=55`) | **FAIL (`recall=0.00`: missed BOTH `75-21-8` EO & `107-21-1` MEG due to clone `GLOBAL-US-DOW-PLAQUEMINE` + 26x weight inflation!)** |
| **`HIST-06`** | Japan Export Control (`6N`) | `1.00` | `0.06` | `2` (`>=2`) | `[18,70]` vs `[14,35]` | `93.5` (`>=85`) | **PASS** |

---

### `F-06`: VIIRS Orbital Thermal Spatial Bleed & 7d Overwrite Bug
1. **Spatial Bleed (`10` facilities / `50` rows)**: `viirs.py` assigns `active_thermal` to `thermal_signature_expected=0` facilities whenever any flare falls within `2.5 km` (e.g., `GLOBAL-US-LINDE-EAST-CHICAGO` `air_separation_standalone` picked up `24` hits at `2.014 km` from neighboring Cleveland-Cliffs Indiana Harbor steel blast furnaces; `GLOBAL-FR-AIR-LIQUIDE-FOS` picked up `19` hits at `2.368 km` from ArcelorMittal Fos; `GLOBAL-US-NOURYON-LA-PORTE` picked up `11` hits at `2.254 km` from La Porte crackers!).
2. **7-Day Window Overwrite Double-Counting (`viirs.py:326`)**: After inserting daily rows for days 1..6, line 326 writes `detections_count = len(fac_window_dets)` (the 7-day cumulative total!) into the `latest_date` row (`VIIRS-{fid}-2026-12-03`), causing `70047TRNSM14902` to record `[14, 8, 4, 16, 9, 57]` — doubling every detection in SQL aggregations!

---

### `F-07`: Stoichiometric Mass-Balance Violations & Disconnected ORD Reactions
- **5 industrial reactions violate mass conservation (`SUM(reactant mass_ratio) < 0.85`)**:
  - `IND-POLY-080` (**Butadiene Direct Hydrocyanation to HMDA**): `sum_mr = 0.62` — **missing Hydrogen Cyanide (`74-90-8`)!**
  - `IND-SEMI-053` (`sum_mr = 0.74`), `IND-BATT-017` (`sum_mr = 0.76`), `IND-POLY-036` (`sum_mr = 0.62`), `IND-ALT-011` (`sum_mr = 0.76`) — missing co-reactant `H2O` (`7732-18-5`).
- **90 / 102 ORD reactions (88.2%)** have zero connected synthesis facilities on either input or target side.

---

### `F-08`: Zero-Upload Web App (`web/index.html`, `web/app.js`) CSP Violation & 2x–3x Solver Drift
- **CSP Violation**: `web/app.js:356-357` writes inline `style="..."` into `#bom-summary-body` while `web/index.html:6` enforces `style-src 'self'` (blocking inline styles in strict browsers).
- **Formatting Bug**: `web/app.js:705-709` runs `String(...).toLocaleString()` (no-op on Strings).
- **Verified Python-vs-JS Solver Drift**:
  - Spruce Pine (6N): **12 / 14** molecules diverge by >5% share (e.g., Silicon `7440-21-3`: Python `0.427` vs JS `0.826` — **1.93x drift!**).
  - Acetic Acid (100%): **9 / 15** molecules diverge by >5% share (e.g., Ibuprofen `15687-27-1`: Python `0.323` vs JS `1.000` — **3.10x drift!**).
  - Evonik Marl: CBI Python `82.77` vs JS `78.60` (`-4.17` drift from dropping `parentHhi` & route-alternative evaluation).
- **Missing Client-Side Features**: No reverse 3-hop upstream Tier-3/4 chokepoint tracing in BOM scanner; no Regional Shock mode (TX/LA Uri); no Historical Shock Replay Backtest tab; Pharma preset uses industrial bulk solvents instead of `pharma_gmp` APIs.

---

## 3. Mandatory Gen-2 Rebuild Acceptance Criteria

Gen 2 will **NOT** pass `@hostile-redteam` sign-off until ALL of the following are rebuilt and **25 / 25 tests in `tests/test_redteam_falsification.py` pass with zero warnings (`pytest -W error`)**:

1. **Entity Deduplication & Operational Status (`F-01`, `F-02`)**:
   - Reconcile/merge overlapping US `GLOBAL-US-*` records onto their canonical EPA `TRIFID` (zero duplicate physical US plants producing the same CAS!).
   - Add `operational_status` (`active | terminal_only | decommissioned | incident_halted`) and deactivate post-explosion zombie terminal `GLOBAL-US-TPC-PORT-NECHES` (`77651TXSPT212SP`).
   - Calibrate TRI and global staged capacity weights onto ONE consistent tonnage scale (`global_max / tri_max <= 5.0` on world-scale US chemicals) so real TRIFID outages (e.g., Dow Plaquemine `70765THDWCHIGHW`) propagate accurately.
2. **Classifier Hardening (`F-04`)**:
   - Exclude pesticide formulation blenders (`325320` w/ `formulation_flag=1`), captive fuel-blending refinery rows (`324110` w/ `formulation_flag=1` & `sale_dist_flag=0`), and steel-mill trace metalloids (`3311xx` on `7440-38-2` Arsenic) from `synthesis_producer`.
3. **CSB Stopword-Hardened Matcher & Incident-Aware Substitutes (`F-03`)**:
   - Strip corporate/industry stopwords in `csb.py` `_match_facility` (zero stopword false positives across all 218+ CSB links).
   - Wire `graph.incidents_by_facility` into `substitutes.py` with explicit incident risk penalties & warnings.
4. **Propagator, Storage Classes, CAS Aliases & Historical Replays (`F-05`, `F-07`)**:
   - Add `cas_aliases` normalization (`24937-16-4 -> 25038-74-8`, `60676-86-0 -> 14808-60-7` / fused silica node) across graph + BOM dossier + web bundle.
   - Add `rare_specialty_gas` storage class (`21–60d` buffer for cylinder-stockpiled Ne/Kr/Xe).
   - Add `outage_duration_days` to `ShockRequest` (distinguishing buffer-absorbed halts like 14d Spruce Pine from stockout-triggering halts).
   - Fix `propagator.py:104` to exact normalized state/region matching (zero `"OR"`/`"LA"` substring collisions).
   - Fix multi-hop attribution so Evonik Marl CDT (`HIST-04`) and China Ga/Ge (`HIST-03`) preserve >=3 stoichiometric cascade hops rather than collapsing into Hop 0; fix the 5 mass-conservation violations (especially adding `74-90-8` HCN to `IND-POLY-080`!).
5. **VIIRS Thermal Pipeline Integrity (`F-06`)**:
   - Prevent `thermal_signature_expected=0` facilities from being labeled `active_thermal` via 1–2.5 km neighbor spatial bleed (keep `non_thermal_facility`, optionally recording `nearby_flare_bleed` metadata).
   - Fix `viirs.py:326` so `observed_date = latest_date` stores ONLY single-day `len(latest_hits)` (zero 7d overwrite double-counting!) and re-notarize the rebuilt VIIRS snapshot to Sigstore Rekor.
6. **Zero-Upload Web App Parity & Strict CSP (`F-08`)**:
   - Remove all inline `style="..."` from `web/app.js` (use CSS classes); fix `Number(...).toLocaleString()`.
   - Port `evaluateRouteAlternatives`, `parentHhi`, reverse 3-hop `traceUpstreamChokepoints`, Regional Shock mode, CAS alias resolution, and a live **Historical Shock Replay Backtest tab** into `web/app.js` + `web/index.html` with strict zero-upload CSP compliance!
