# Confidential CAS-BOM Cascade Stress-Test & Substitute-Plant Dossier

- **Generated (UTC)**: `2026-12-04T02:33:51Z`
- **BOM Molecules Evaluated**: `7` (matched: `7`)
- **Portfolio CBI Underwriting Risk Score**: `94.86 / 100` (`critical_extreme`)
- **Highest-Risk Bottleneck CAS**: `1675-54-3`

## 1. BOM Concentration & Single-Point-of-Failure Summary

| CAS | Molecule | Purity | Verified Synthesis Plants (Excluded Blenders/Users) | Facility HHI | Country HHI | Top SPOF Plant | SPOF Share % | Stockout Window (d) | CBI Score |
| --- | --- | --- | ---: | ---: | ---: | --- | ---: | --- | ---: |
| `25038-74-8` | Polyamide-12 (PA-12) | `industrial` | 6 (excl. 0) | 1904 | 2274 | Evonik Industries - Marl Vestamid Downstream Laurolactam & PA-12 Polymerization (DE) | 28.6% | 51-150d | **91.0** |
| `4904-61-4` | 1,5,9-Cyclododecatriene (CDT) | `industrial` | 2 (excl. 0) | 5661 | 5661 | Evonik Industries - Marl Chemical Park CDT (1,5,9-Cyclododecatriene) Synthesis Unit (DE) | 68.2% | 24-70d | **86.8** |
| `101-68-8` | 4,4'-Methylenediphenyl Diisocyanate (MDI) | `industrial` | 9 (excl. 0) | 1139 | 2147 | Wanhua Chemical Group - Yantai Industrial Park World's Largest MDI & PO/PGMEA (CN) | 15.4% | 18-62d | **77.6** |
| `1675-54-3` | DGEBA Epoxy Resin (Bisphenol-A Diglycidyl Ether) | `industrial` | 5 (excl. 0) | 2117 | 2594 | FREEPORT_OLIN BC (US) | 27.3% | 49-146d | **99.3** |
| `75980-60-8` | TPO (Diphenyl(2,4,6-trimethylbenzoyl)phosphine Oxide) | `industrial` | 3 (excl. 0) | 3453 | 5352 | Tianjin Jiuri New Materials - Tianjin & Inner Mongolia TPO, BAPO & 184 (CN) | 38.8% | 39-109d | **72.5** |
| `75-21-8` | Ethylene Oxide (EO) | `industrial` | 30 (excl. 65) | 418 | 2075 | THE DOW CHEMICAL CO - LOUISIANA OPERATIONS (US) | 7.6% | 4-20d | **90.7** |
| `64-19-7` | Acetic Acid | `industrial` | 7 (excl. 0) | 1522 | 3456 | CELANESE LTD CLEAR LAKE PLANT (US) | 18.5% | 63-189d | **73.5** |

## 2. Ranked Drop-In Substitute Synthesis Plants & Alternative Routes

### `25038-74-8` — Polyamide-12 (PA-12)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -3: `2696-92-6` (Nitrosyl Chloride (NOCl)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -3: `294-62-2` (Cyclododecane) — Facility HHI `10000`, Country HHI `10000`, Top plant: Evonik Industries - Marl Vestamid Downstream Laurolactam & PA-12 Polymerization (DE, 100.0%)
  - Hop -3: `830-13-7` (Cyclododecanone) — Facility HHI `10000`, Country HHI `10000`, Top plant: Evonik Industries - Marl Vestamid Downstream Laurolactam & PA-12 Polymerization (DE, 100.0%)
  - Hop -2: `946-89-4` (Cyclododecanone Oxime) — Facility HHI `5556`, Country HHI `5556`, Top plant: Evonik Industries - Marl Vestamid Downstream Laurolactam & PA-12 Polymerization (DE, 66.7%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **UBE Corporation - Ube Yamaguchi CDT, Laurolactam, PA-12, DMC & Polyimide** (`JP`, `industrial`) — Score `93.11/100`, Thermal `active_thermal`, Merchant `True`
  - **EMS-CHEMIE - Domat/Ems Graubunden Laurolactam & Grilamid PA-12** (`CH`, `industrial`) — Score `88.25/100`, Thermal `baseline_building`, Merchant `True`
  - **Arkema - Mont & Lacq PA-12 Laurolactam & Bio-PA-11 Rilsan Complex** (`FR`, `industrial`) — Score `88.25/100`, Thermal `baseline_building`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Laurolactam Hydrolytic Ring-Opening Polymerization to Polyamide-12 (PA-12)** (`ring_opening_polymerization`, `industrial`) — Feasibility `67.49/100`, Qual Lead `180d`, CapEx `medium`, Ref: `Evonik Vestamid / Arkema Rilsamid / UBE PA-12 Process`

### `4904-61-4` — 1,5,9-Cyclododecatriene (CDT)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -2: `106-97-8` (n-Butane) — Facility HHI `10000`, Country HHI `10000`, Top plant: TPC GROUP LLC (US, 100.0%)
  - Hop -2: `64-17-5` (Ethanol) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `7782-44-7` (Oxygen (O2)) — Facility HHI `3362`, Country HHI `3362`, Top plant: Baosteel Gases / Baowu - Baoshan Shanghai Integrated Steel ASU Neon (CN, 37.5%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **UBE Corporation - Ube Yamaguchi CDT, Laurolactam, PA-12, DMC & Polyimide** (`JP`, `industrial`) — Score `94.25/100`, Thermal `active_thermal`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Wilke Ziegler-Type Cyclotrimerization of 1,3-Butadiene to 1,5,9-Cyclododecatriene (CDT)** (`wilke_cyclotrimerization`, `industrial`) — Feasibility `58.04/100`, Qual Lead `180d`, CapEx `greenfield`, Ref: `PubChem HSDB 1,5,9-Cyclododecatriene (CID 21024) / Evonik Marl Process`

### `101-68-8` — 4,4'-Methylenediphenyl Diisocyanate (MDI)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -3: `124-38-9` (Carbon Dioxide (CO2)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -3: `74-82-8` (Methane (Natural Gas Feedstock)) — Facility HHI `10000`, Country HHI `10000`, Top plant: QatarEnergy LNG - Ras Laffan Helium & Industrial Gas Complex (QA, 100.0%)
  - Hop -3: `7647-14-5` (Industrial Brine Salt (Sodium Chloride, NaCl)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -3: `7732-18-5` (Process / Deionized Water (H2O)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **BASF Antwerpen NV - Antwerp Steam Cracker, MDI, EO & Caprolactam Verbund** (`BE`, `industrial`) — Score `86.86/100`, Thermal `baseline_building`, Merchant `True`
  - **Covestro - Brunsbuettel Schleswig-Holstein MDI Megaplant** (`DE`, `industrial`) — Score `86.86/100`, Thermal `baseline_building`, Merchant `True`
  - **BASF CORP** (`US`, `industrial`) — Score `83.47/100`, Thermal `active_thermal`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **MDA Phosgenation to 4,4'-Methylenediphenyl Diisocyanate (MDI)** (`phosgenation`, `industrial`) — Feasibility `56.51/100`, Qual Lead `180d`, CapEx `greenfield`, Ref: `PubChem HSDB MDI (CID 7570) / BASF, Covestro, Wanhua Process`
  - **Non-Phosgene Carbamate Route: MDA + DMC -> Methyl Carbamate Pyrolysis to MDI (Alt Route)** (`non_phosgene_carbamate_cracking`, `industrial`) — Feasibility `51.61/100`, Qual Lead `270d`, CapEx `greenfield`, Ref: `Asahi Kasei / Covestro Non-Phosgene MDI (US Patent 6596894)`

### `1675-54-3` — DGEBA Epoxy Resin (Bisphenol-A Diglycidyl Ether)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -2: `1305-62-0` (Calcium Hydroxide (Hydrated Lime)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `56-81-5` (Glycerol (Bio-Glycerin)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -3: `7647-14-5` (Industrial Brine Salt (Sodium Chloride, NaCl)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -3: `7732-18-5` (Process / Deionized Water (H2O)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **Olin Epoxy / Blue Cube - Stade Lower Saxony ECH, Allyl Chloride & Epoxy** (`DE`, `electronic_99_999`) — Score `88.25/100`, Thermal `baseline_building`, Merchant `True`
  - **Westlake Epoxy (ex-Hexion) - Pernis Rotterdam ECH & DGEBA Epoxy** (`NL`, `electronic_99_999`) — Score `86.46/100`, Thermal `baseline_building`, Merchant `True`
  - **Formosa Petrochemical (FPCC) - Mailiao Sixth Naphtha Cracker Megacomplex** (`TW`, `electronic_99_999`) — Score `83.46/100`, Thermal `low_thermal`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Epichlorohydrin + Bisphenol-A Caustic Condensation to Electronic/Structural DGEBA Epoxy** (`epoxide_etherification`, `electronic_99_999`) — Feasibility `72.36/100`, Qual Lead `150d`, CapEx `medium`, Ref: `PubChem HSDB DGEBA (CID 2286) / Olin & Hexion Process`

### `75980-60-8` — TPO (Diphenyl(2,4,6-trimethylbenzoyl)phosphine Oxide)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -1: `719-80-2` (Ethoxydiphenylphosphine) — Facility HHI `10000`, Country HHI `10000`, Top plant: Clariant - Huerth Knapsack Organophosphorus Intermediates (PCl3 / DPO / PhPCl2) (DE, 100.0%)
  - Hop -2: `1079-66-9` (Chlorodiphenylphosphine) — Facility HHI `10000`, Country HHI `10000`, Top plant: Clariant - Huerth Knapsack Organophosphorus Intermediates (PCl3 / DPO / PhPCl2) (DE, 100.0%)
  - Hop -2: `480-63-7` (2,4,6-Trimethylbenzoic Acid) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `64-17-5` (Ethanol) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **IGM Resins Italia - Mortara Lombardy TPO, TPO-L & BAPO Photoinitiators** (`IT`, `electronic_99_999`) — Score `89.25/100`, Thermal `non_thermal_facility`, Merchant `True`
  - **Changzhou Tronly New Electronic Materials - Photoinitiators & PCB Resists** (`CN`, `electronic_99_999`) — Score `71.92/100`, Thermal `non_thermal_facility`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Michaelis-Arbuzov Route: Ethoxydiphenylphosphine + 2,4,6-Trimethylbenzoyl Chloride to TPO (Alt Route)** (`michaelis_arbuzov_acylation`, `electronic_99_999`) — Feasibility `75.37/100`, Qual Lead `120d`, CapEx `low`, Ref: `US Patent 4324744 (BASF Arbuzov TPO Photoinitiator)`
  - **DPO + 2,4,6-Trimethylbenzoyl Chloride Oxidative Acylation to UV Photoinitiator TPO** (`acylphosphine_oxide_synthesis`, `electronic_99_999`) — Feasibility `62.18/100`, Qual Lead `150d`, CapEx `medium`, Ref: `PubChem TPO (CID 166480) / IGM Resins & Tianjin Jiuri Process`

### `75-21-8` — Ethylene Oxide (EO)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -2: `64-17-5` (Ethanol) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `74-82-8` (Methane (Natural Gas Feedstock)) — Facility HHI `10000`, Country HHI `10000`, Top plant: QatarEnergy LNG - Ras Laffan Helium & Industrial Gas Complex (QA, 100.0%)
  - Hop -1: `7782-44-7` (Oxygen (O2)) — Facility HHI `3362`, Country HHI `3362`, Top plant: Baosteel Gases / Baowu - Baoshan Shanghai Integrated Steel ASU Neon (CN, 37.5%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **SABIC - Jubail Industrial City Petrokemya, Sharq & Ibn Zahr Megacomplex** (`SA`, `industrial`) — Score `94.25/100`, Thermal `active_thermal`, Merchant `True`
  - **Shell Chemicals Park - Moerdijk Netherlands Steam Cracker, EO & Styrene** (`NL`, `industrial`) — Score `87.67/100`, Thermal `active_thermal`, Merchant `True`
  - **PRefChem (Petronas / Aramco) - Pengerang Johor Integrated Cracker & EO** (`MY`, `industrial`) — Score `85.04/100`, Thermal `active_thermal`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Silver-Catalyzed Direct Ethylene Epoxidation to Ethylene Oxide (EO)** (`silver_catalytic_epoxidation`, `industrial`) — Feasibility `60.8/100`, Qual Lead `120d`, CapEx `greenfield`, Ref: `PubChem HSDB Ethylene Oxide (CID 6354) / Shell-SD Process`

### `64-19-7` — Acetic Acid
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -2: `74-82-8` (Methane (Natural Gas Feedstock)) — Facility HHI `10000`, Country HHI `10000`, Top plant: QatarEnergy LNG - Ras Laffan Helium & Industrial Gas Complex (QA, 100.0%)
  - Hop -2: `7732-18-5` (Process / Deionized Water (H2O)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -3: `64-17-5` (Ethanol) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `1333-74-0` (Hydrogen (H2)) — Facility HHI `5121`, Country HHI `5121`, Top plant: LION COPOLYMER GEISMAR LLC (US, 57.8%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **Jiangsu Sopo Chemical - Zhenjiang World-Scale Acetic Acid Complex** (`CN`, `industrial`) — Score `88.25/100`, Thermal `baseline_building`, Merchant `True`
  - **Celanese Nanjing Chemical Park - Acetic Acid, VAM & Acetic Anhydride** (`CN`, `industrial`) — Score `85.25/100`, Thermal `low_thermal`, Merchant `True`
  - **INEOS Acetyls - Saltend Hull UK Acetic Acid & Acetic Anhydride** (`GB`, `industrial`) — Score `83.64/100`, Thermal `baseline_building`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Acetaldehyde Liquid-Phase Air Oxidation to Acetic Acid (CO-Free Alt Route)** (`liquid_phase_oxidation`, `industrial`) — Feasibility `73.7/100`, Qual Lead `120d`, CapEx `medium`, Ref: `PubChem HSDB Acetic Acid (CID 176)`
  - **Monsanto/Cativa Methanol + CO Carbonylation to Acetic Acid (Rh/Ir-Iodide)** (`methanol_carbonylation`, `electronic_99_999`) — Feasibility `69.9/100`, Qual Lead `120d`, CapEx `high`, Ref: `PubChem HSDB Acetic Acid (CID 176) / CSB LyondellBasell La Porte Report`

