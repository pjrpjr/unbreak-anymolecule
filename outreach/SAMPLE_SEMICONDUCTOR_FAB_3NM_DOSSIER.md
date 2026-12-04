# Confidential CAS-BOM Cascade Stress-Test & Substitute-Plant Dossier

- **Generated (UTC)**: `2026-12-04T02:33:50Z`
- **BOM Molecules Evaluated**: `7` (matched: `7`)
- **Portfolio CBI Underwriting Risk Score**: `93.18 / 100` (`critical_extreme`)
- **Highest-Risk Bottleneck CAS**: `7783-82-6`

## 1. BOM Concentration & Single-Point-of-Failure Summary

| CAS | Molecule | Purity | Verified Synthesis Plants (Excluded Blenders/Users) | Facility HHI | Country HHI | Top SPOF Plant | SPOF Share % | Stockout Window (d) | CBI Score |
| --- | --- | --- | ---: | ---: | ---: | --- | ---: | --- | ---: |
| `14808-60-7` | Ultra-High-Purity Quartz (Crystalline SiO2) | `electronic_99_999` | 4 (excl. 0) | 3733 | 6973 | Sibelco North America - Spruce Pine HPQ Mine & Flotation (US) | 50.5% | 56-150d | **79.4** |
| `7664-39-3` | Hydrogen Fluoride (Anhydrous / 6N Electronic HF) | `electronic_99_999` | 10 (excl. 235) | 1059 | 2891 | Stella Chemifa - Izumiotsu 12N Semiconductor Electronic HF Plant (JP) | 15.0% | 20-43d | **97.7** |
| `7440-01-9` | Ultra-Pure Neon (Ne, DUV Excimer Gas) | `electronic_99_999` | 8 (excl. 0) | 1831 | 3233 | Ingas LLC - Mariupol Ultra-Pure Neon & Noble Gas Purification (UA) | 29.0% | 28-81d | **63.0** |
| `10025-78-2` | Trichlorosilane (SiHCl3) | `electronic_99_999` | 9 (excl. 0) | 1209 | 2484 | Tongwei Yongxiang - Leshan High-Purity Polysilicon Complex (CN) | 17.2% | 4-20d | **71.6** |
| `7783-82-6` | Tungsten Hexafluoride (WF6) | `electronic_99_999` | 7 (excl. 0) | 1683 | 2428 | SK Specialty (SK Materials) - Yeongju NF3, WF6, SiH4 & Disilane Megaplant (KR) | 25.9% | 6-29d | **97.8** |
| `872-50-4` | N-Methyl-2-pyrrolidone (NMP) | `electronic_99_999` | 2 (excl. 226) | 5165 | 5165 | BASF SE - Ludwigshafen Flagship Verbund Complex (DE) | 59.1% | 25-54d | **97.6** |
| `7440-55-3` | Gallium (Ga, 6N-7N Refined) | `electronic_99_999` | 4 (excl. 0) | 2806 | 7941 | Chinalco (Chalco) Shandong - Zibo Bayer Alumina & Refined Gallium (CN) | 35.0% | 60-159d | **69.8** |

## 2. Ranked Drop-In Substitute Synthesis Plants & Alternative Routes

### `14808-60-7` — Ultra-High-Purity Quartz (Crystalline SiO2)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **The Quartz Corp (TQC) - Spruce Pine UHP Quartz Complex** (`US`, `electronic_99_999`) — Score `80.25/100`, Thermal `non_thermal_facility`, Merchant `True`
  - **The Quartz Corp - Drag Ultra-High-Purity Quartz Purification** (`NO`, `electronic_99_999`) — Score `72.11/100`, Thermal `non_thermal_facility`, Merchant `True`
  - **Jiangsu Pacific Quartz - Donghai High-Purity Quartz & Fused Silica Plant** (`CN`, `electronic_99_999`) — Score `68.96/100`, Thermal `baseline_building`, Merchant `True`

### `7664-39-3` — Hydrogen Fluoride (Anhydrous / 6N Electronic HF)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -1: `7789-75-5` (Fluorspar (Acid-Grade Calcium Fluoride, CaF2)) — Facility HHI `10000`, Country HHI `10000`, Top plant: Orbia Fluor & Energy (Koura) - Las Cuevas Fluorspar Mine (MX, 100.0%)
  - Hop -2: `7704-34-9` (Elemental Sulfur) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `7732-18-5` (Process / Deionized Water (H2O)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `7782-44-7` (Oxygen (O2)) — Facility HHI `3362`, Country HHI `3362`, Top plant: Baosteel Gases / Baowu - Baoshan Shanghai Integrated Steel ASU Neon (CN, 37.5%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **Soulbrain Co. - Gongju Electronic 12N HF, BOE & Electrolyte Complex** (`KR`, `electronic_99_999`) — Score `84.94/100`, Thermal `non_thermal_facility`, Merchant `True`
  - **Do-Fluoride New Materials - Jiaozuo Electronic HF & LiPF6** (`CN`, `electronic_99_999`) — Score `82.22/100`, Thermal `baseline_building`, Merchant `True`
  - **Morita Chemical Industries - Kanzakigawa Osaka Electronic HF** (`JP`, `electronic_99_999`) — Score `80.25/100`, Thermal `non_thermal_facility`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Acid-Grade Fluorspar + Sulfuric Acid Rotary Kiln to Electronic 6N-12N HF** (`rotary_kiln_acidulation_rectification`, `electronic_99_999`) — Feasibility `61.39/100`, Qual Lead `210d`, CapEx `high`, Ref: `PubChem HSDB Hydrogen Fluoride (CID 14917) / USGS Fluorspar`
  - **Phosphate-Rock Hexafluorosilicic Acid Recovery to Anhydrous HF (Alt Route)** (`fsa_thermal_recovery`, `industrial`) — Feasibility `4.36/100`, Qual Lead `270d`, CapEx `greenfield`, Ref: `Buss ChemTech FSA-to-AHF Process / US Patent 8197781`

### `7440-01-9` — Ultra-Pure Neon (Ne, DUV Excimer Gas)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -1: `7440-59-7` (Helium (He)) — Facility HHI `10000`, Country HHI `10000`, Top plant: QatarEnergy LNG - Ras Laffan Helium & Industrial Gas Complex (QA, 100.0%)
  - Hop -1: `7727-37-9` (Nitrogen (N2)) — Facility HHI `3395`, Country HHI `5556`, Top plant: LINDE INC (US, 38.9%)
  - Hop -1: `7782-44-7` (Oxygen (O2)) — Facility HHI `3362`, Country HHI `3362`, Top plant: Baosteel Gases / Baowu - Baoshan Shanghai Integrated Steel ASU Neon (CN, 37.5%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **Cryoin Engineering - Odesa Ultra-Pure Neon & Kr/Xe Purification** (`UA`, `electronic_99_999`) — Score `80.25/100`, Thermal `non_thermal_facility`, Merchant `True`
  - **POSCO / TEMC - Gwangyang Steelmaking ASU Ultra-Pure Neon** (`KR`, `electronic_99_999`) — Score `78.62/100`, Thermal `active_thermal`, Merchant `True`
  - **Baosteel Gases / Baowu - Baoshan Shanghai Integrated Steel ASU Neon** (`CN`, `electronic_99_999`) — Score `76.38/100`, Thermal `baseline_building`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Integrated Steelmaking BOF Air Separation + Cryogenic Rectification to 5N Neon** (`cryogenic_air_separation_bof`, `electronic_99_999`) — Feasibility `56.94/100`, Qual Lead `180d`, CapEx `greenfield`, Ref: `PubChem Neon (CID 23935) / USITC Neon Semiconductor Report`
  - **Standalone Merchant Cryogenic ASU + Pressure-Swing Purification to 5N Neon (Alt Route)** (`standalone_merchant_asu`, `electronic_99_999`) — Feasibility `51.41/100`, Qual Lead `270d`, CapEx `greenfield`, Ref: `US Patent 9366477 (Linde/Air Liquide Neon Recovery)`

### `10025-78-2` — Trichlorosilane (SiHCl3)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -1: `7440-44-0` (High-Purity Carbon / Needle Coke) — Facility HHI `10000`, Country HHI `10000`, Top plant: Mitsubishi Chemical - Sakaide Kagawa Battery Anode Graphite & Needle Coke (JP, 100.0%)
  - Hop -2: `74-82-8` (Methane (Natural Gas Feedstock)) — Facility HHI `10000`, Country HHI `10000`, Top plant: QatarEnergy LNG - Ras Laffan Helium & Industrial Gas Complex (QA, 100.0%)
  - Hop -2: `7732-18-5` (Process / Deionized Water (H2O)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -3: `7647-14-5` (Industrial Brine Salt (Sodium Chloride, NaCl)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **Wacker Chemie - Burghausen Polysilicon & Silicone Verbund** (`DE`, `electronic_99_999`) — Score `88.25/100`, Thermal `baseline_building`, Merchant `True`
  - **Tokuyama Corporation - Shunan Electronic Polysilicon, IPA & TMAH** (`JP`, `electronic_99_999`) — Score `85.32/100`, Thermal `active_thermal`, Merchant `True`
  - **DDP SPECIALTY ELECTRONIC MATERIALS US 9 LLC. (HIMS)** (`US`, `electronic_99_999`) — Score `82.46/100`, Thermal `baseline_building`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Direct Silicon Hydrochlorination to Trichlorosilane (Fluidized Bed)** (`fluidized_bed_hydrochlorination`, `electronic_99_999`) — Feasibility `73.68/100`, Qual Lead `150d`, CapEx `medium`, Ref: `PubChem HSDB Trichlorosilane (CID 24811)`
  - **UHP Quartz Integrated Carbothermic + HCl Hydrochlorination to Trichlorosilane** (`fluidized_bed_hydrochlorination`, `electronic_99_999`) — Feasibility `65.94/100`, Qual Lead `180d`, CapEx `high`, Ref: `PubChem HSDB Trichlorosilane (CID 24811) / US Patent 4676967`
  - **SiCl4 Hydrogenation Recycle Route to Trichlorosilane (Alt Route)** (`high_pressure_hydrogenation`, `electronic_99_999`) — Feasibility `64.86/100`, Qual Lead `180d`, CapEx `high`, Ref: `US Patent 4676967 (Union Carbide Hydrochlorination)`

### `7783-82-6` — Tungsten Hexafluoride (WF6)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -1: `13283-01-7` (Tungsten Hexachloride (WCl6)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -1: `7440-33-7` (Tungsten (W)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `7789-75-5` (Fluorspar (Acid-Grade Calcium Fluoride, CaF2)) — Facility HHI `10000`, Country HHI `10000`, Top plant: Orbia Fluor & Energy (Koura) - Las Cuevas Fluorspar Mine (MX, 100.0%)
  - Hop -3: `7704-34-9` (Elemental Sulfur) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **PERIC Special Gases (CSIC 718) - Handan NF3 & WF6 Complex** (`CN`, `electronic_99_999`) — Score `89.25/100`, Thermal `non_thermal_facility`, Merchant `True`
  - **Kanto Denka Kogyo - Shibukawa NF3, WF6, SF6 & LiPF6 Plant** (`JP`, `electronic_99_999`) — Score `88.21/100`, Thermal `non_thermal_facility`, Merchant `True`
  - **VERSUM MATERIALS US LLC** (`US`, `electronic_99_999`) — Score `81.08/100`, Thermal `non_thermal_facility`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Direct Tungsten + Fluorine Gas Fluorination to Electronic WF6 (CVD Interconnect)** (`direct_gas_fluorination`, `electronic_99_999`) — Feasibility `57.3/100`, Qual Lead `240d`, CapEx `high`, Ref: `PubChem HSDB Tungsten Hexafluoride (CID 522684)`
  - **Tungsten Hexachloride + Anhydrous HF Fluorination to WF6 (Alt Route)** (`halide_exchange_fluorination`, `electronic_99_999`) — Feasibility `56.93/100`, Qual Lead `270d`, CapEx `high`, Ref: `US Patent 3639100 (WCl6 + HF Route to WF6)`

### `872-50-4` — N-Methyl-2-pyrrolidone (NMP)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -3: `110-15-6` (Succinic Acid (Bio-Intermediate)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -3: `74-86-2` (Acetylene) — Facility HHI `10000`, Country HHI `10000`, Top plant: BASF SE - Ludwigshafen Flagship Verbund Complex (DE, 100.0%)
  - Hop -3: `1333-74-0` (Hydrogen (H2)) — Facility HHI `5121`, Country HHI `5121`, Top plant: LION COPOLYMER GEISMAR LLC (US, 57.8%)
  - Hop -3: `7727-37-9` (Nitrogen (N2)) — Facility HHI `3395`, Country HHI `5556`, Top plant: LINDE INC (US, 38.9%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **Mitsubishi Chemical - Mie Yokkaichi Battery Electrolytes, EC/DMC & NMP** (`JP`, `electronic_99_999`) — Score `88.25/100`, Thermal `baseline_building`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **GBL + Methylamine Aminolysis to Battery & Electronic-Grade NMP** (`lactam_aminolysis`, `electronic_99_999`) — Feasibility `67.01/100`, Qual Lead `180d`, CapEx `medium`, Ref: `PubChem HSDB NMP (CID 13387) / BASF & LyondellBasell Process`
  - **Direct Maleic Anhydride + Methylamine + H2 One-Pot Route to Battery NMP (Alt Route)** (`reductive_amination_cyclization`, `battery_grade`) — Feasibility `24.39/100`, Qual Lead `210d`, CapEx `high`, Ref: `US Patent 5990322 (Direct MA+MMA Hydrogenation to NMP)`

### `7440-55-3` — Gallium (Ga, 6N-7N Refined)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -2: `7704-34-9` (Elemental Sulfur) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `7732-18-5` (Process / Deionized Water (H2O)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -1: `1310-73-2` (Sodium Hydroxide (Caustic Soda, NaOH)) — Facility HHI `5176`, Country HHI `5176`, Top plant: FREEPORT_OLIN BC (US, 59.4%)
  - Hop -1: `1344-28-1` (Alumina / Bauxite Feedstock (Al2O3)) — Facility HHI `5005`, Country HHI `10000`, Top plant: Chinalco (Chalco) Shandong - Zibo Bayer Alumina & Refined Gallium (CN, 51.6%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **Vital Materials - Qingyuan 7N Gallium & Germanium Primary Refinery** (`CN`, `electronic_99_999`) — Score `73.6/100`, Thermal `baseline_building`, Merchant `True`
  - **Chinalco Guangxi - Pingguo Alumina & Primary Gallium Smelter** (`CN`, `electronic_99_999`) — Score `73.25/100`, Thermal `baseline_building`, Merchant `True`
  - **Dowa Holdings - Iijima Akita Zinc Smelter, Gallium & GaAs Wafers** (`JP`, `electronic_99_999`) — Score `72.93/100`, Thermal `baseline_building`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Zinc Smelter Leach Residue Recovery to Electronic Gallium (Alt Route)** (`hydrometallurgical_zinc_residue`, `electronic_99_999`) — Feasibility `49.56/100`, Qual Lead `300d`, CapEx `greenfield`, Ref: `USGS Gallium Secondary Zinc Residue Recovery`
  - **Bayer Alumina Liquor Ion-Exchange & Electrolysis to 6N-7N Gallium** (`bayer_liquor_extraction`, `electronic_99_999`) — Feasibility `41.15/100`, Qual Lead `240d`, CapEx `greenfield`, Ref: `USGS Mineral Commodity Summaries 2024 - Gallium / PubChem CID 5360835`

