# Unbreak-AnyMolecule

**Planetary Stoichiometric-to-Plant Chemical Cascade Compiler & Zero-Upload CAS-BOM Stress-Tester**

- **Live Zero-Upload Observatory & CAS-BOM Portal**: [https://pjrpjr.github.io/unbreak-anymolecule/](https://pjrpjr.github.io/unbreak-anymolecule/)
- **Independent Cryptographic Thermal Proof (Sigstore Rekor v1)**: [`logIndex=4241794422`](https://rekor.sigstore.dev/api/v1/log/entries?logIndex=4241794422) (Gen-2) | [`logIndex=4240570445`](https://rekor.sigstore.dev/api/v1/log/entries?logIndex=4240570445) (Gen-1)

---

## Core Thesis

Modern semiconductor, lithium-ion battery, pharmaceutical, and automotive supply chains do not break at corporate logos in Tier-1 ERP spreadsheets — they break at hidden **Tier-3 / Tier-4 physical-chemistry single points of failure** (a single ultra-high-purity quartz deposit, two semiconductor-grade neon purification plants, one cyclododecatriene synthesis unit, a regional petrochemical corridor). Every plant outage propagates deterministically along stoichiometric reaction graphs with measurable inventory-buffer phase lag (14 to 90+ days).

**Unbreak-AnyMolecule** compiles Earth's physical stoichiometric reaction-to-plant dependency graph from live public regulatory, chemical, incident, and orbital telemetry substrates:

1. **Planetary Stoichiometric-to-Plant Graph (`data/unbreak.db`)**
   - **850 CAS-verified molecules** (**811** distinct live NIH PubChem CIDs, **95** live EU ECHA CHEM REACH tonnage bands, polymorph-safe CAS primary keys).
   - **5,061 physical industrial plants across 25 countries** (US EPA TRI 2024 Basic Plus `US_1a`/`US_1b` + **1,195** live US EPA ECHO compliance enrichments + **236** verified global Tier-3 chemical/mining/refining complexes).
   - **Strict Synthesis-vs-Blending Separation**: classifies **22,603** facility-chemical rows using EPA TRI Section 3 activity flags + NAICS constraints — explicitly disqualifying semiconductor fabs (`334413`), chemical distributors (`424690`), coating/pesticide formulators (`325510`/`325320`), brick-kiln byproduct emitters (`327120`), trace-metalloid steel mills (`331110`), and permanently closed post-explosion terminals (e.g., TPC Port Neches `77651TXSPT212SP`) from substitute-synthesis pools.
   - **365 stoichiometric reactions** (**102** decoded from live Hugging Face Open Reaction Database Parquet shards + **263** mass-conserving industrial multi-hop pathways up to **7 hops deep**, **77** high-criticality targets with `>= 2` alternative synthesis routes).
   - **697 real safety incidents** (674 US CSB 40 CFR 1604 accidental release reports + 14 CSB investigations + 9 documented global chokepoint cascades), wired directly into substitute-plant risk penalties.
2. **Orbital VIIRS Thermal Heartbeat & Rekor Cryptographic Notarization**
   - Cross-links **300 Tier-3 chemical chokepoint complexes** against live **NASA FIRMS NOAA-20 (`J1`) & NOAA-21 (`J2`) VIIRS** orbital thermal detections (665,369 raw 7-day detections), strictly quarantining ambient/cleanroom facilities (`thermal_signature_expected=0`) from false-dark or neighbor-flare alerts.
   - Anchors immutable SHA-256 + ECDSA P-256 `hashedrekord` proofs directly onto the public **Sigstore Rekor Transparency Log**.
3. **100% Zero-Upload Client-Side CAS-BOM Stress-Tester (`web/`)**
   - Runs strictly inside the user's browser under hard CSP (`connect-src 'self'; form-action 'none'; style-src 'self'`), with **0.0000 solver drift** verified across 463 molecule-hops against the Python graph engine. Proprietary corporate formulations and CAS Bills-of-Materials **never leave the user's device**.

---

## Validated Historical Cascade Replays (7 / 7 Ground-Truth Benchmarks)

Independently compiled blind historical cascades (`redteam/HISTORICAL_CASCADES_GROUND_TRUTH.json`) verified against `data/unbreak.db`:

| Case | Real Physical Disruption | Verified Multi-Hop Chain | Recall | CBI Risk | Key Physical Verification |
| :--- | :--- | :--- | :---: | :---: | :--- |
| `HIST-01` | 2024 Hurricane Helene — Spruce Pine, NC UHP Quartz | `14808-60-7` -> `10025-78-2` -> `7440-21-3` / `60676-86-0` | 100% | 89.0+ | `outage_duration_days` (14d restart) vs 60–180d crucible buffer |
| `HIST-02` | 2022 Ukraine — Ingas Mariupol & Cryoin Odesa Neon | `7440-01-9` (rare-gas cylinder stocks, 21–60d lag) | 100% | 70.69 | Non-thermal cleanroom purification quarantined from VIIRS false-dark |
| `HIST-03` | 2023 China MOFCOM — Gallium & Germanium Controls | `Ga -> GaCl3 -> TMGa/TEGa -> GaAs/GaN`; `Ge -> GeCl4 -> Fused Silica` | 100% | 93.38 | 3-hop correlated country-level shock |
| `HIST-04` | 2012 Evonik Marl (Germany) — CDT Explosion | `4904-61-4 -> 294-62-2 -> 947-04-6 -> 25038-74-8 / 24937-16-4` | 100% | 86.78 | 4–5 hops; identifies Bio-based PA-11 (`25035-04-5`) unaffected alt route |
| `HIST-05A` | 2021 Winter Storm Uri — TX/LA Petrochemical Freeze | Correlated `TX+LA` shock across EO, MEG, BPA, ECH, MDI, NMP | 100% | 95.0+ | Exact state canonicalization (zero substring collisions) |
| `HIST-05B` | 2019–2023 TPC Butadiene / LyondellBasell Acetic / Dow Plaquemine EO / TPO | Canonical EPA TRIFID `70765THDWCHIGHW` EO -> MEG -> PET/EC | 100% | 90.74 | Closed zombie terminal `77651TXSPT212SP` excluded from substitutes |
| `HIST-06` | 2019 Japan–Korea 6N–12N Electronic-Grade HF Curbs | `7664-39-3` (`electronic_99_999`) purity-gated wafer etch chain | 100% | 85.0+ | Industrial 70% HF & brick-kiln byproducts disqualified as drop-in |

---

## Quickstart & Reproducible Verification

```bash
# 1. Install in isolated Python 3.12+ environment
uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev]"

# 2. Run full test suite (85 tests including 25 hostile red-team falsification tests)
.venv/bin/pytest -W error

# 3. Verify 0.0000 Python-vs-Browser JS solver parity across all historical replays
.venv/bin/python scripts/verify_js_python_parity.py

# 4. Run substrate provenance & anti-mock audit
python3 receipts/verify_substrate.py --db data/unbreak.db

# 5. Independently verify live Sigstore Rekor inclusion proof
python3 receipts/verify_external_proofs.py --db data/unbreak.db --log-index 4241794422

# 6. Generate a Confidential CAS-BOM Cascade Stress-Test Dossier locally
.venv/bin/python -m unbreak_anymolecule.cli dossier --db data/unbreak.db --format markdown \
  --cas 14808-60-7:electronic_99_999 --cas 7664-39-3:electronic_99_999 --cas 7440-01-9:electronic_99_999
```

## Sample Executable Dossiers

Generated directly from `data/unbreak.db`:
- [3nm Semiconductor Fab Wet-Chem & Gas BOM Stress-Test Dossier](outreach/SAMPLE_SEMICONDUCTOR_FAB_3NM_DOSSIER.md)
- [EV Battery Gigafactory Precursor & Electrolyte BOM Dossier](outreach/SAMPLE_EV_BATTERY_GIGAFACTORY_DOSSIER.md)
- [Automotive Specialty Polymer & CBI Underwriting Stress-Test Dossier](outreach/SAMPLE_AUTOMOTIVE_SPECIALTY_POLYMER_CBI_DOSSIER.md)

## License

MIT License — see [LICENSE](LICENSE).
