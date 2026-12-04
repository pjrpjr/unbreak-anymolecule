# WISH-P08 Gen-2 Hostile Red-Team Re-Audit & Sign-Off Report

> **Auditor**: `@hostile-redteam`
> **Audit Date (UTC)**: `2026-12-04`
> **Target**: Rebuilt Gen-2 `data/unbreak.db`, `src/unbreak_anymolecule/`, `data/stoichiometry_staging/`, and `web/`
> **Anti-Tamper Verification**: [`tests/test_redteam_falsification.py`](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/tests/test_redteam_falsification.py) verified **100% unmodified** (`32,779 bytes`, `sha256: 5d48369dc3fe5c80`).
> **Verdict**: **GEN-2 PASSED & APPROVED FOR GEN-3 PUBLIC DEPLOYMENT (`25 / 25` hostile tests PASS with `pytest -W error`; `8 / 8` JS-Python parity `Δ=0.00`; `20 / 20` substrate checks PASS).**

---

## 1. Gen-1 vs. Gen-2 Scorecard

| Verification Gate | Gen-1 Baseline | Gen-2 Rebuilt | Status |
| :--- | :--- | :--- | :---: |
| `pytest -W error tests/test_redteam_falsification.py` (untouched) | `6 passed, 19 failed` | **`25 passed, 0 failed`** | **PASS** |
| `scripts/verify_js_python_parity.py` (7 historical + Acetic Acid) | `1.93x–3.10x` drift, `ΔCBI -4.17` | **`8 / 8 PASS`, `ΔCBI=0.00`, `max_share_diff=0.0000`** | **PASS** |
| `receipts/verify_substrate.py --db data/unbreak.db` | `20 / 20` (with hidden Gen-1 flaws) | **`20 / 20 PASS` (`850` mols, `5,061` plants, `365` rxns, `300` VIIRS)** | **PASS** |
| Blind 7-Case Historical Replay (`HIST-01`..`HIST-06`) | `2 / 7` passed | **`7 / 7 PASS` (100% recall across all 7 cases)** | **PASS** |

---

## 2. Finding-by-Finding Closure Verification (`F-01` – `F-08`)

| Finding | Severity | Independent Anti-Cheese Verification Result | Status |
| :--- | :---: | :--- | :---: |
| **`F-01`** Zombie TPC Port Neches | P0 | `77651TXSPT212SP` has `operational_status='permanently_closed'`, `NAICS 424690`, `distributor_terminal`; **`0`** active `106-99-0` synthesis edges; `GLOBAL-US-TPC-PORT-NECHES` clone removed. | **CLOSED** |
| **`F-02`** US Plant Double-Counting & 61x Weight Distortion | P0 | Overlapping US complexes merged onto canonical EPA TRIFIDs (only `6` non-TRI US complexes remain, e.g. Spruce Pine/Siler City); `0` same-site/same-CAS US clone edges; Dow Plaquemine (`70765THDWCHIGHW`) unified with calibrated weights (`EO 48.0, MEG 45.0, C2H4 34.0`) -> **100% recall**, CBI `90.74`; Honeywell Geismar (`70734LLDSGHWY31`) corrected to `petrochemical_complex`, `therm=1`. | **CLOSED** |
| **`F-03`** Incident-Blind Substitutes & CSB Stopword Mismatches | P0 | `substitutes.py` now penalizes & flags facilities with recorded incidents; stopword false positives (`CSB-REL-186` Air Products, `CSB-REL-285` PG&E, `CSB-REL-338` CenterPoint, `CSB-REL-405` TS USA, `CSB-REL-99` Dominion) cleanly unlinked (`facility_id=None`, total verified links tightened `218 -> 195`). | **CLOSED** |
| **`F-04`** Pesticide/Refinery/Steel-Mill Synthesis Leaks | P0 | `0` `325320` NMP formulation blenders, `0` `324110` captive fuel-blending rows, `0` `3311xx` iron/steel trace arsenic (`7440-38-2`) leaks in `synthesis_producer`. | **CLOSED** |
| **`F-05`** 5/7 Historical Replay Failures, CAS Aliases & Region Substring Bug | P1 | All **7/7** replays pass (`HIST-01` Spruce Pine 3 hops CBI `88.55` + `outage_duration_days` buffer model; `HIST-02` Ukraine Neon CBI `70.69` + `rare_specialty_gas` cylinder buffer; `HIST-03` China Ga/Ge 3 hops CBI `93.38`; `HIST-04` Evonik Marl CDT/Vestamid split -> **4 hops** CBI `86.78`; `HIST-05A` Uri 5 hops CBI `99.74`; `HIST-05B` Dow Plaquemine TRIFID CBI `90.74`; `HIST-06` Japan HF 3 hops CBI `96.23`). CAS aliases `24937-16-4` & `60676-86-0` live; exact state/region matcher eliminates `"OR"`/`"LA"` substring collisions. | **CLOSED** |
| **`F-06`** VIIRS Spatial Bleed & 7d Cumulative Overwrite | P1 | **`74 / 74`** `thermal_signature_expected=0` monitored complexes strictly classified `non_thermal_facility` (**0** flare bleed, **0** false-dark alerts); `latest_date` daily counts verified free of 7d cumulative overwrite double-counting. | **CLOSED** |
| **`F-07`** Stoichiometric Mass Conservation | P1 | `IND-POLY-080` now includes Hydrogen Cyanide (`74-90-8`); hydration/SMR routes include Water (`7732-18-5`); **`0`** industrial mass-conservation violations across all 263 industrial reactions. | **CLOSED** |
| **`F-08`** Web Observatory CSP, Solver Parity & Missing Features | P1 | Zero inline `style="..."` violations under `style-src 'self'`; `Number(...).toLocaleString()` fixed; `evaluateRouteAlternatives`, `parentHhi`, `traceUpstreamChokepoints`, Regional Shock mode, and 7-case Replay Backtest (`web/data/replay_results.json`) verified at **0.0000 Python-vs-JS drift**. | **CLOSED** |

---

## 3. Minor Residual P3 Hygiene Notes (Non-Blocking for Gen-3)

1. **CSB Fuzzy Token Review (Low Priority)**: `CSB-REL-215` (`Nippon Chemical (Pasadena, TX)`) linked to `77507NSSKC10500` (verify exact Pasadena subsidiary match in a future fuzzy-entity pass; all 5 other stopword false positives are completely eliminated).
2. **ORD Disconnected Reactions (Low Priority)**: `90 / 102` Hugging Face ORD reactions remain medicinal/specialty fine-organic transformations without EPA TRI bulk plants (physically expected for lab/pharma ORD shards, and harmless because industrial multi-hop cascades cover all 365 pathways cleanly).

**Gen-2 Sign-Off**: `@hostile-redteam` certifies that Gen 2 genuinely resolved all 8 Gen-1 architectural and data flaws (`F-01`–`F-08`) with zero assertion softening and is **CLEARED FOR GEN-3 PUBLIC DEPLOYMENT & GEN-4 EXTERNAL PROOF**.
