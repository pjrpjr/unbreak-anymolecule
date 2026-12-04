# Confidential CAS-BOM Cascade Stress-Test & Substitute-Plant Dossier

- **Generated (UTC)**: `2026-12-04T02:33:50Z`
- **BOM Molecules Evaluated**: `7` (matched: `7`)
- **Portfolio CBI Underwriting Risk Score**: `82.47 / 100` (`critical_extreme`)
- **Highest-Risk Bottleneck CAS**: `75-21-8`

## 1. BOM Concentration & Single-Point-of-Failure Summary

| CAS | Molecule | Purity | Verified Synthesis Plants (Excluded Blenders/Users) | Facility HHI | Country HHI | Top SPOF Plant | SPOF Share % | Stockout Window (d) | CBI Score |
| --- | --- | --- | ---: | ---: | ---: | --- | ---: | --- | ---: |
| `21324-40-3` | Lithium Hexafluorophosphate (LiPF6) | `battery_grade` | 7 (excl. 0) | 1764 | 4607 | Guangzhou Tinci Materials - Jiujiang Hukou LiPF6 & LiFSI Megaplant (CN) | 28.7% | 11-32d | **80.5** |
| `872-50-4` | N-Methyl-2-pyrrolidone (NMP) | `battery_grade` | 5 (excl. 226) | 2122 | 2722 | Anhui Mychem / Bynel - Tongling Electronic & Battery NMP, BDO & GBL (CN) | 28.3% | 29-60d | **53.2** |
| `96-49-1` | Ethylene Carbonate (EC) | `battery_grade` | 6 (excl. 0) | 1818 | 3141 | Shida Shenghua (Shinghwa) - Dongying Battery EC, DMC, EMC & DEC Complex (CN) | 25.9% | 19-41d | **74.2** |
| `1310-65-2` | Lithium Hydroxide (LiOH) | `battery_grade` | 6 (excl. 0) | 1797 | 2685 | Ganfeng Lithium - Xinyu Jiangxi Battery LiOH, Li2CO3 & LiF Complex (CN) | 26.0% | 92-245d | **65.0** |
| `7782-42-5` | Battery-Grade Anode Graphite | `battery_grade` | 5 (excl. 0) | 2357 | 4161 | BTR New Material - Baotou Inner Mongolia Synthetic Battery Graphite (CN) | 31.6% | 60-161d | **34.0** |
| `24937-79-9` | Polyvinylidene Fluoride (PVDF) | `battery_grade` | 5 (excl. 0) | 2011 | 2938 | Syensqo (Solvay) - Tavaux France VDF, Battery PVDF & Epichlorohydrin (FR) | 22.4% | 18-62d | **44.7** |
| `75-21-8` | Ethylene Oxide (EO) | `industrial` | 30 (excl. 65) | 418 | 2075 | THE DOW CHEMICAL CO - LOUISIANA OPERATIONS (US) | 7.6% | 4-20d | **90.7** |

## 2. Ranked Drop-In Substitute Synthesis Plants & Alternative Routes

### `21324-40-3` — Lithium Hexafluorophosphate (LiPF6)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -1: `10026-13-8` (Phosphorus Pentachloride (PCl5)) — Facility HHI `10000`, Country HHI `10000`, Top plant: ICL-IP AMERICA INC (US, 100.0%)
  - Hop -1: `7647-19-0` (Phosphorus Pentafluoride (PF5)) — Facility HHI `10000`, Country HHI `10000`, Top plant: Guangzhou Tinci Materials - Jiujiang Hukou LiPF6 & LiFSI Megaplant (CN, 100.0%)
  - Hop -2: `7789-75-5` (Fluorspar (Acid-Grade Calcium Fluoride, CaF2)) — Facility HHI `10000`, Country HHI `10000`, Top plant: Orbia Fluor & Energy (Koura) - Las Cuevas Fluorspar Mine (MX, 100.0%)
  - Hop -3: `1305-62-0` (Calcium Hydroxide (Hydrated Lime)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **Do-Fluoride New Materials - Jiaozuo Electronic HF & LiPF6** (`CN`, `battery_grade`) — Score `79.25/100`, Thermal `baseline_building`, Merchant `True`
  - **Kanto Denka Kogyo - Shibukawa NF3, WF6, SF6 & LiPF6 Plant** (`JP`, `battery_grade`) — Score `77.96/100`, Thermal `non_thermal_facility`, Merchant `True`
  - **Enchem Co. - Cheonan Battery Electrolyte & LiPF6/LiFSI Synthesis** (`KR`, `battery_grade`) — Score `75.54/100`, Thermal `non_thermal_facility`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Direct PCl5 + HF + LiF Organic Carbonate Route to LiPF6 (Alt Route)** (`organic_solvent_fluorination`, `battery_grade`) — Feasibility `64.49/100`, Qual Lead `210d`, CapEx `high`, Ref: `US Patent 6235259 (Organic Solvent LiPF6 Synthesis)`
  - **Anhydrous HF Solvent Route: PF5 + LiF to Battery-Grade LiPF6 Electrolyte Salt** (`anhydrous_hf_complexation`, `battery_grade`) — Feasibility `50.54/100`, Qual Lead `180d`, CapEx `high`, Ref: `PubChem LiPF6 (CID 23688914) / Morita & Tinci Process`

### `872-50-4` — N-Methyl-2-pyrrolidone (NMP)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -2: `106-97-8` (n-Butane) — Facility HHI `10000`, Country HHI `10000`, Top plant: TPC GROUP LLC (US, 100.0%)
  - Hop -2: `74-82-8` (Methane (Natural Gas Feedstock)) — Facility HHI `10000`, Country HHI `10000`, Top plant: QatarEnergy LNG - Ras Laffan Helium & Industrial Gas Complex (QA, 100.0%)
  - Hop -2: `7732-18-5` (Process / Deionized Water (H2O)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -3: `110-15-6` (Succinic Acid (Bio-Intermediate)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **BASF SE - Ludwigshafen Flagship Verbund Complex** (`DE`, `electronic_99_999`) — Score `88.25/100`, Thermal `baseline_building`, Merchant `True`
  - **BASF CORP** (`US`, `battery_grade`) — Score `84.33/100`, Thermal `active_thermal`, Merchant `True`
  - **LYONDELL CHEMICAL CO** (`US`, `battery_grade`) — Score `82.56/100`, Thermal `active_thermal`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **GBL + Methylamine Aminolysis to Battery & Electronic-Grade NMP** (`lactam_aminolysis`, `electronic_99_999`) — Feasibility `67.01/100`, Qual Lead `180d`, CapEx `medium`, Ref: `PubChem HSDB NMP (CID 13387) / BASF & LyondellBasell Process`
  - **Direct Maleic Anhydride + Methylamine + H2 One-Pot Route to Battery NMP (Alt Route)** (`reductive_amination_cyclization`, `battery_grade`) — Feasibility `64.39/100`, Qual Lead `210d`, CapEx `high`, Ref: `US Patent 5990322 (Direct MA+MMA Hydrogenation to NMP)`

### `96-49-1` — Ethylene Carbonate (EC)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -1: `124-38-9` (Carbon Dioxide (CO2)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `7732-18-5` (Process / Deionized Water (H2O)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -3: `64-17-5` (Ethanol) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -3: `74-82-8` (Methane (Natural Gas Feedstock)) — Facility HHI `10000`, Country HHI `10000`, Top plant: QatarEnergy LNG - Ras Laffan Helium & Industrial Gas Complex (QA, 100.0%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **Mitsubishi Chemical - Mie Yokkaichi Battery Electrolytes, EC/DMC & NMP** (`JP`, `battery_grade`) — Score `81.11/100`, Thermal `baseline_building`, Merchant `True`
  - **Lotte Chemical - Daesan Steam Cracker, EO, EC & DMC Complex** (`KR`, `battery_grade`) — Score `79.89/100`, Thermal `low_thermal`, Merchant `True`
  - **Shenzhen Capchem - Daya Bay Huizhou Carbonate Solvents & LiFSI** (`CN`, `battery_grade`) — Score `76.25/100`, Thermal `low_thermal`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Ethylene Glycol + Urea Alcoholysis to Ethylene Carbonate (EO-Free Alt Route)** (`urea_alcoholysis`, `battery_grade`) — Feasibility `73.14/100`, Qual Lead `180d`, CapEx `medium`, Ref: `US Patent 5489702 (Urea Alcoholysis to EC)`
  - **Ethylene Oxide + CO2 Cycloaddition to Battery-Grade Ethylene Carbonate (EC)** (`cyclic_carbonate_cycloaddition`, `battery_grade`) — Feasibility `72.75/100`, Qual Lead `120d`, CapEx `medium`, Ref: `PubChem HSDB Ethylene Carbonate (CID 7303)`

### `1310-65-2` — Lithium Hydroxide (LiOH)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -1: `1305-62-0` (Calcium Hydroxide (Hydrated Lime)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `497-19-8` (Sodium Carbonate (Soda Ash)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `7704-34-9` (Elemental Sulfur) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
  - Hop -2: `7732-18-5` (Process / Deionized Water (H2O)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **Albemarle Australia - Kemerton WA Battery Lithium Hydroxide Refinery** (`AU`, `battery_grade`) — Score `88.25/100`, Thermal `baseline_building`, Merchant `True`
  - **POSCO Future M - Gwangyang Cathode Precursor & Battery Anode Complex** (`KR`, `battery_grade`) — Score `87.52/100`, Thermal `active_thermal`, Merchant `True`
  - **SQM Salar de Atacama & Carmen Lithium Carbonate/Hydroxide Complex** (`CL`, `battery_grade`) — Score `85.4/100`, Thermal `non_thermal_facility`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Li2CO3 Causticization with Lime to Battery-Grade Lithium Hydroxide (LiOH)** (`causticization`, `battery_grade`) — Feasibility `69.03/100`, Qual Lead `150d`, CapEx `medium`, Ref: `PubChem HSDB Lithium Hydroxide (CID 3939)`
  - **Direct Spodumene-Sulfate + NaOH Crystallization to Battery-Grade LiOH (Alt Route)** (`direct_spodumene_lioh`, `battery_grade`) — Feasibility `56.49/100`, Qual Lead `210d`, CapEx `greenfield`, Ref: `Albemarle Kemerton / Tianqi Kwinana Direct LiOH`

### `7782-42-5` — Battery-Grade Anode Graphite
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -1: `7440-44-0` (High-Purity Carbon / Needle Coke) — Facility HHI `10000`, Country HHI `10000`, Top plant: Mitsubishi Chemical - Sakaide Kagawa Battery Anode Graphite & Needle Coke (JP, 100.0%)
  - Hop -2: `7789-75-5` (Fluorspar (Acid-Grade Calcium Fluoride, CaF2)) — Facility HHI `10000`, Country HHI `10000`, Top plant: Orbia Fluor & Energy (Koura) - Las Cuevas Fluorspar Mine (MX, 100.0%)
  - Hop -3: `74-82-8` (Methane (Natural Gas Feedstock)) — Facility HHI `10000`, Country HHI `10000`, Top plant: QatarEnergy LNG - Ras Laffan Helium & Industrial Gas Complex (QA, 100.0%)
  - Hop -3: `7647-14-5` (Industrial Brine Salt (Sodium Chloride, NaCl)) — Facility HHI `10000`, Country HHI `10000`, Top plant: N/A (N/A, 0.0%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **POSCO Future M - Gwangyang Cathode Precursor & Battery Anode Complex** (`KR`, `battery_grade`) — Score `83.07/100`, Thermal `active_thermal`, Merchant `True`
  - **Mitsubishi Chemical - Sakaide Kagawa Battery Anode Graphite & Needle Coke** (`JP`, `battery_grade`) — Score `81.09/100`, Thermal `active_thermal`, Merchant `True`
  - **Ningbo Shanshan - Baotou Integrated Graphitization & Anode Base** (`CN`, `battery_grade`) — Score `79.25/100`, Thermal `baseline_building`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **Natural Flake Graphite HF Chemical Purification & Spheroidization to Anode Graphite (Alt Route)** (`hf_leach_spheroidization`, `battery_grade`) — Feasibility `60.99/100`, Qual Lead `210d`, CapEx `high`, Ref: `Syrah Resources Vidalia / BTR Natural Anode Graphite`
  - **Petroleum Needle Coke Acheson 3000C Graphitization to Synthetic Battery Graphite** (`acheson_graphitization`, `battery_grade`) — Feasibility `57.34/100`, Qual Lead `180d`, CapEx `greenfield`, Ref: `USGS Mineral Commodity Summaries 2024 - Graphite / PubChem CID 5462310`

### `24937-79-9` — Polyvinylidene Fluoride (PVDF)
- **Hidden Tier-3/4 Upstream Chokepoints**:
  - Hop -3: `75-37-6` (1,1-Difluoroethane (HFC-152a)) — Facility HHI `10000`, Country HHI `10000`, Top plant: Arkema - Pierre-Benite Lyon Kynar PVDF & Fluorogases (FR, 100.0%)
  - Hop -2: `75-68-3` (1-Chloro-1,1-difluoroethane (HCFC-142b)) — Facility HHI `5000`, Country HHI `5000`, Top plant: ARKEMA INC (US, 50.0%)
- **Top Unaffected Verified Synthesis Substitute Plants**:
  - **Kureha Corporation - Iwaki Fukushima Battery-Grade PVDF Plant** (`JP`, `battery_grade`) — Score `87.21/100`, Thermal `baseline_building`, Merchant `True`
  - **Arkema Fluorochemicals - Changshu Jiangsu Battery PVDF Plant** (`CN`, `battery_grade`) — Score `86.17/100`, Thermal `baseline_building`, Merchant `True`
  - **ARKEMA INC** (`US`, `battery_grade`) — Score `81.12/100`, Thermal `baseline_building`, Merchant `True`
- **Alternative Synthesis Routes**:
  - **VDF Emulsion/Suspension Polymerization to Battery-Grade PVDF Cathode Binder** (`fluoropolymer_emulsion_polymerization`, `battery_grade`) — Feasibility `60.82/100`, Qual Lead `210d`, CapEx `high`, Ref: `Solvay Solef / Arkema Kynar / Kureha Battery PVDF`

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

