# WISH-P08 Ground-Truth Historical Chemical Cascade Dossier (Blind Benchmark)

> **Author**: `@hostile-redteam` (Phase 1 — compiled independently *prior* to inspecting Gen-1 source code)
> **Machine-Readable Companion**: [`redteam/HISTORICAL_CASCADES_GROUND_TRUTH.json`](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/redteam/HISTORICAL_CASCADES_GROUND_TRUTH.json)
> **Verification Standard**: Every CAS number verified via mathematical check digit + live NIH PubChem PUG REST (polymeric CAS noted explicitly), every physical coordinate in signed WGS84, every US plant TRIFID live-verified against EPA Envirofacts TRI, and every URL backed by verified public government/corporate/scientific/news documentation.

---

## Executive Comparison Matrix (7 Documented Physical Chemical Cascades)

| Case ID | Historical Shock & Physical Chokepoint | Event Date | Outage / Shock Duration | Primary CAS (PubChem CID) | Stoichiometric Hops | Observed Inventory Phase Lag | VIIRS Thermal Signal Applicability | Drop-In Substitute Feasible? |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`HIST-01`** | **2024 Hurricane Helene** — Spruce Pine, NC Quartz (Sibelco & The Quartz Corp; `35.9148, -82.0664`) | `2024-09-26` | 14 d (Sibelco restart `2024-10-10`) | `14808-60-7` SiO₂ (`CID 24261`) | 4 hops (`14808-60-7` -> `60676-86-0` / `7440-21-3` -> `10025-78-2` -> 300mm wafers) | **60–180 d** buffer (5 d alert; 14 d restart averted fab stop) | **NO** (`non_thermal_facility`: wet mining/beneficiation) | **NO** (6–18 mo crucible qualification; generic `7631-86-9` unusable) |
| **`HIST-02`** | **2022 Ukraine Neon Halt** — Ingas Mariupol (`47.0958, 37.5499`) & Cryoin Odesa (`46.4843, 30.7323`) | `2022-02-24` | ~189 d (market stabilization Q3 2022) | `7440-01-9` Ne (`CID 23935`) | 3 hops (ASU air -> crude Ne -> 5N Ne -> KrF/ArF excimer premix w/ `7439-90-9`, `7440-37-1`, `7782-41-4`) | **28–90 d** buffer (14 d spot spike 6–10x; 4–6 wk fab stocks) | **NO** (`non_thermal_facility`: -246 °C cryogenic ASU) | **PARTIAL** (60–180 d ASU scale-up CN/KR + 70–80% laser gas recycling) |
| **`HIST-03`** | **2023 China Ga & Ge Export Controls** — MOFCOM Ann. No. 23 (Chalco Bayer alumina / Yunnan Zn-Ge) | `2023-07-03` (eff. `08-01`) | ~75 d (zero Aug 2023 exports; Dec 2024 US ban) | `7440-55-3` Ga (`CID 5360835`), `7440-56-4` Ge (`CID 6326954`) | 4 hops (`Ga` -> `1445-79-0` TMGa -> `1303-00-0` GaAs / `25617-97-4` GaN; `Ge` -> `1310-53-8` -> `10038-98-9` GeCl₄) | **30–90 d** buffer (7 d panic buy; 45 d >50–80% price surge) | **NO** (policy cutoff; smelters keep running thermally hot!) | **NO** (180–730 d; primary supply locked to alumina/zinc byproducts) |
| **`HIST-04`** | **2012 Evonik Marl CDT Explosion** — Chemiepark Marl, DE (`51.6882, 7.0938`) | `2012-03-31` | 256 d (restart `2012-12-12`) | `4904-61-4` CDT (`CID 12668`) | 5 hops (`106-99-0` -> `4904-61-4` -> `294-62-2` -> `830-13-7` -> `947-04-6` -> `25038-74-8` / `24937-16-4` PA-12) | **14–45 d** buffer (**18 d** emergency Detroit auto summit!) | **MASKED** (100-plant Verbund masks single destroyed CDT unit!) | **NO** (45–180 d emergency OEM requalification to PA-11 / PA-6,12) |
| **`HIST-05A`** | **2021 Winter Storm Uri** — TX/LA Gulf Coast Freeze (Dow `70765THDWCHIGHW`, LyondellBasell `77571QNTMC11603`, BASF/Covestro) | `2021-02-14` | ~60 d (restart early Apr 2021; alloc. into Q3) | `74-85-1`, `115-07-1`, `75-21-8`, `101-68-8`, `80-05-7`, `106-89-8`, `872-50-4` | 5 parallel cascades (C₂H₄->EO->MEG; C₃H₆->ECH+BPA->DGEBA Epoxy; Aniline+CH₂O+COCl₂->MDI; GBL->NMP) | **7–45 d** buffer (3 d force majeure; **21 d** auto foam/paint halts) | **CAUTION** (storm clouds + huge emergency blowdown flare spikes!) | **LIMITED** (30–90 d ocean import arbitrage; correlated ERCOT failure!) |
| **`HIST-05B`** | **2019–2023 Single-Plant Explosions & Specialty Shocks** — TPC Port Neches (`77651TXSPT212SP`), LyondellBasell La Porte (`77571QNTMC11603`), Dow Plaquemine (`70765THDWCHIGHW`) + TPO (`75980-60-8`) | `2019-11-27` / `2021-07-27` / `2023-07-14` | 80 d (La Porte) to **PERMANENT** (TPC Port Neches) | `64-19-7` Acetic Acid, `106-99-0` Butadiene, `75-21-8` EO, `75980-60-8` TPO | 4 cascades (`67-56-1`->`64-19-7`->`108-05-4` VAM; `106-99-0`->SBR/ABS/CDT; `75-21-8`->`107-21-1`; `75980-60-8`->UV coatings) | **14–60 d** buffer (7 d FM; 21–30 d paint/rubber/UV ink allocation) | **MIXED** (La Porte non-fire acid release; TPO batch non-thermal; TPC permanently dark) | **MIXED** (14–30 d commodity plant swap; 60–120 d TPO->TPO-L/BAPO cure requal) |
| **`HIST-06`** | **2019 Japan–South Korea Electronic HF / Resist / Polyimide Export Curbs** — Stella Chemifa (`34.5043, 135.4104`), Morita (`33.7757, 130.9806`) | `2019-07-04` (ann. `07-01`) | ~195 d (first licenses Aug 2019; lifted Mar 2023) | `7664-39-3` 6N–12N HF (`CID 14917`), `1107-00-2` 6FDA (`CID 70677`) | 3 hops (`7789-75-5` CaF₂ + `7664-93-9` H₂SO₄ -> 3N AHF -> 6N–12N ULSI HF -> SiO₂ wafer etching `7783-61-1` SiF₄ -> DRAM/NAND) | **14–35 d** buffer (corrosive shelf-life cap; **21 d** +15–25% DRAM price jump) | **NO** (`non_thermal_facility`: bp 19.5 °C PTFE distillation + policy shock) | **NO** (90–365 d emergency Soulbrain/SK Materials purification buildout; industrial HF unusable) |

---

## Detailed Case Dossiers & Stoichiometric Chains

### Case 1 (`HIST-01-SPRUCE-PINE-2024`): 2024 Hurricane Helene — Spruce Pine, NC Ultra-High-Purity Quartz Halt
- **Event & Physical Chokepoint**: Hurricane Helene devastated western North Carolina on **September 26–27, 2024**, knocking out power, water, highways, and CSX rail lines serving the Spruce Pine Mining District (`35.9148°N, -82.0664°W`). **SCR-Sibelco NV** and **The Quartz Corp (TQC)**—controlling ~70–90% of Earth's semiconductor-grade ultra-high-purity pegmatite quartz (<15 ppm total impurities)—suspended mining, beneficiation, and shipments. Sibelco formally restarted mining, processing, and shipments on **October 10, 2024** (14 days offline).
- **Stoichiometric & Process Chain (4 Hops)**:
  1. `14808-60-7` (HPQ crystalline SiO₂, MW `60.084`) $\xrightarrow{\text{arc fusion } 2000\,^\circ\text{C}}$ `60676-86-0` (vitreous fused-silica Czochralski crucibles, ~1.15 kg HPQ/kg crucible; **single-use consumable** per 300 mm ingot pull).
  2. `14808-60-7` (SiO₂) + $2\text{C}$ $\xrightarrow{1900\,^\circ\text{C}}$ `7440-21-3` (MG-Si, MW `28.085`) + $2\text{CO}$ (theoretical mass ratio **2.139 kg SiO₂ / kg Si**; industrial ~2.55 kg/kg).
  3. `7440-21-3` (Si) + $3\text{HCl}$ (`7647-01-0`) $\xrightarrow{300\text{--}350\,^\circ\text{C}}$ `10025-78-2` (Trichlorosilane $\text{HSiCl}_3$, MW `135.45`) + $\text{H}_2$ (`1333-74-0`), with byproduct `10026-04-7` ($\text{SiCl}_4$).
  4. `10025-78-2` (TCS) $\xrightarrow{\text{Siemens CVD } 1100\,^\circ\text{C}}$ 11N electronic polysilicon (`7440-21-3`) $\xrightarrow{\text{Czochralski pull in Hop 1 crucible}}$ 300 mm monocrystalline silicon wafers -> global logic/memory fabs.
- **Observed Phase Lag & Physics Lesson**: Crucible and wafer manufacturers held **60–180 days** (3–6 months) of HPQ sand and crucible buffer stock. Because actual outage duration (14 d) was strictly less than the buffer horizon (60–180 d), global wafer fabs experienced **zero physical line-stoppages**—a critical calibration test ensuring the shock propagator distinguishes *market alert* from *physical stockout* when `outage_days < buffer_days`, while still scoring severe CBI tail risk (`>=75`) for a prolonged >90-day halt!
- **Adversarial Trap**: Both `14808-60-7` (crystalline quartz) and `7631-86-9` (amorphous/precipitated silica) map to PubChem **`CID=24261`**. A graph that merges them by CID falsely claims beach sand or precipitated silica can substitute for Spruce Pine HPQ.
- **Citations**:
  - Sibelco Press Release (Oct 10, 2024): https://www.sibelco.com/en/news/sibelco-restarts-production-and-customer-shipments-at-spruce-pine-following-hurricane-helene
  - PBS North Carolina: https://www.pbsnc.org/blogs/science/how-helene-impacted-the-tech-industry/
  - Forbes (Oct 11, 2024): https://www.forbes.com/sites/maryroeloffs/2024/10/11/quartz-mining-resumes-in-north-carolina-after-hurricane-helene-heres-how-storm-impacts-the-worlds-semiconductor-industry/
  - Spruce Pine Mining District: https://en.wikipedia.org/wiki/Spruce_Pine_Mining_District

### Case 2 (`HIST-02-UKRAINE-NEON-2022`): 2022 Ukraine Semiconductor-Grade Neon Halt
- **Event & Physical Chokepoint**: Russia's invasion of Ukraine on **February 24, 2022** immediately halted **Ingas LLC** (Mariupol, `47.0958°N, 37.5499°E`) and **Cryoin Engineering Ltd.** (Odesa, `46.4843°N, 30.7323°E`), which together refined **45%–54%** of the world's semiconductor-grade 5N neon (`7440-01-9`, MW `20.180`, `CID 23935`) from crude neon captured at Russian/Ukrainian steel-mill Air Separation Units (ASUs).
- **Stoichiometric & Process Chain (3 Hops)**:
  1. Large steel-mill cryogenic ASU (air at 18.18 ppmv Ne) -> crude Ne/He concentrate (~60–75% Ne).
  2. Catalytic $\text{H}_2/\text{O}_2$ removal + 27 K cryogenic adsorption/rectification -> 5N ultra-pure Ne (`7440-01-9`, >=99.999%).
  3. Precision excimer premix blending (~96% Ne `7440-01-9` + ~3.5% Kr `7439-90-9` or Ar `7440-37-1` + ~0.1–0.2% F₂ `7782-41-4`) -> KrF (248 nm) & ArF (193 nm) DUV lithography light sources -> semiconductor wafer patterning.
- **Observed Phase Lag & Resolution**: Spot prices surged **6x–10x within 3–6 weeks**. Tier-1 fabs held **4–6 weeks (28–42 d)** of on-site/supplier buffer (upgraded after 2014 Crimea). No Tier-1 fab line-stoppage occurred because Chinese steel-mill ASUs (Baowu/Hangyang/Kaimeite) and South Korea's POSCO/TEMC scaled output within 60–180 days, while Cymer/ASML & SK Hynix rolled out **70–80%+ closed-loop laser neon recycling**.
- **Citations**:
  - USITC Executive Briefing on Trade: https://www.usitc.gov/publications/332/executive_briefings/ebot_decarlo_goodman_ukraine_neon_and_semiconductors.pdf
  - European Commission JRC (`JRC130349`): https://rmis.jrc.ec.europa.eu/uploads/JRC130349_01_rare_gases.pdf
  - Reuters (Mar 11, 2022): https://www.reuters.com/technology/exclusive-ukraine-halts-half-worlds-neon-output-chips-clouding-outlook-2022-03-11/

### Case 3 (`HIST-03-CHINA-GA-GE-2023`): 2023 China Gallium & Germanium Export Licensing Shock
- **Event & Physical Chokepoint**: On **July 3, 2023** (effective **August 1, 2023**), China MOFCOM Announcement No. 23 imposed export licensing on **Gallium (`7440-55-3`, `CID 5360835`)**, **Germanium (`7440-56-4`, `CID 6326954`)**, and downstream compounds. Per USGS, China accounted for **~94–98%** of global primary low-purity gallium (trace byproduct of Bayer alumina refining at Chalco/Shanxi/Guangxi complexes) and **~60–68%** of global refined germanium (byproduct of zinc smelting in Yunnan, e.g., Chihong Zn & Ge). The United States produces **0% primary unrefined gallium**.
- **Stoichiometric & Process Chain (4 Hops)**:
  1. Bayer-process alumina liquor (~50 ppm Ga in bauxite) -> 4N crude Ga -> 6N/7N zone-refined Ga (`7440-55-3`) -> **Trimethylgallium (TMGa, `1445-79-0`, MW `114.83`, 0.607 kg Ga/kg TMGa theoretical)**.
  2. `7440-55-3` (Ga) + As / `7784-42-1` (Arsine) -> **Gallium Arsenide (`1303-00-0`, MW `144.645`, 0.482 kg Ga/kg GaAs)** -> 5G RF front-end PAs, VCSELs, defense radar (USGS: ~79% of US Ga demand is GaAs/GaN/GaP wafers).
  3. `1445-79-0` (TMGa) + `7664-41-7` ($\text{NH}_3$) $\xrightarrow{\text{MOCVD } 1050\,^\circ\text{C}}$ **Gallium Nitride (`25617-97-4`, `CID 117559`, MW `83.730`)** + $3\text{CH}_4$ (practical MOCVD utilization only 15–30%, requiring ~4.5 kg TMGa/kg GaN!).
  4. `7440-56-4` (Ge) / `1310-53-8` ($\text{GeO}_2$) + $4\text{HCl}$ -> **Germanium Tetrachloride (`10038-98-9`, `CID 66226`, MW `214.4`, 0.339 kg Ge/kg GeCl₄)** -> telecom optical fiber core dopants & IR optics.
- **Observed Phase Lag & Resolution**: Chinese customs reported **zero Ga/Ge exports in August 2023** (days 30–60 post-announcement), pushing Western spot gallium prices up **>50–80%** within 45–60 days before initial export licenses cleared in Sept–Oct 2023 (~75 days). Primary supply cannot scale independently of alumina/zinc smelting capacity (180–730 d qualification/capex); near-term mitigation relied on GaAs wafer-swarf recycling (Dowa/Rasa Japan, Umicore Belgium, Teck Canada).
- **Citations**:
  - USGS Gallium Statistics: https://www.usgs.gov/centers/national-minerals-information-center/gallium-statistics-and-information
  - USGS Germanium Statistics: https://www.usgs.gov/centers/national-minerals-information-center/germanium-statistics-and-information
  - Wikipedia Gallium / Germanium (USGS MCS 2024/2025): https://en.wikipedia.org/wiki/Gallium & https://en.wikipedia.org/wiki/Germanium

### Case 4 (`HIST-04-EVONIK-MARL-PA12-2012`): 2012 Evonik Industries Marl Chemical Park (Germany) CDT Explosion
- **Event & Physical Chokepoint**: On **March 31, 2012**, an explosion and fire at **Evonik Industries AG's CDT plant inside Marl Chemical Park** (`51.6882°N, 7.0938°E`, North Rhine-Westphalia, Germany) killed 2 workers and destroyed the unit producing **~40%–50%** of Earth's **1,5,9-Cyclododecatriene (CDT, `4904-61-4`, `CID 12668`)**. Full CDT production did not resume until **December 12, 2012** (~256 days).
- **Stoichiometric & Process Chain (5 Hops — Classic Tier-4 Automotive SPOF)**:
  1. $3\text{ C}_4\text{H}_6$ (`106-99-0` 1,3-Butadiene, MW `54.09`) $\xrightarrow{\text{Ziegler-Natta cyclotrimerization}}$ **CDT (`4904-61-4`, MW `162.27`)** — **3:1 molar stoichiometry, 1.00 kg/kg theoretical mass ratio!**
  2. `4904-61-4` (CDT) + $3\text{ H}_2$ (`1333-74-0`) -> **Cyclododecane (`294-62-2`, `CID 9268`, MW `168.32`)** (0.964 kg CDT/kg).
  3. `294-62-2` (Cyclododecane) $\xrightarrow{\text{air oxidation + dehydrogenation}}$ **Cyclododecanone (`830-13-7`, `CID 13246`, MW `182.30`)** (~1.10 kg/kg industrial).
  4. `830-13-7` (CDON) $\xrightarrow{\text{oximation + Beckmann rearrangement}}$ **Laurolactam (`947-04-6`, `CID 13690`, MW `197.32`)** (0.924 kg/kg theoretical).
  5. `947-04-6` (Laurolactam) $\xrightarrow{260\text{--}300\,^\circ\text{C}\text{ ring-opening polymerization}}$ **Polyamide-12 / Nylon-12 (`25038-74-8`; homopolymer alias `24937-16-4`)** -> SAE J2260 automotive fuel lines, hydraulic brake hoses, pneumatic truck air-brake tubing, solar backsheets.
- **Observed Phase Lag & Resolution**: Within **18 days** (April 17–18, 2012), >200 executives from GM, Ford, Toyota, VW, BMW, and Tier-1 tubing makers convened an emergency summit in Michigan warning of imminent global car-factory shutdowns within 2–4 weeks. Because Evonik also supplied merchant CDT to competitors (e.g., EMS-Grivory), multi-sourcing across resin brands gave **zero protection**. OEMs averted mass shutdowns by compressing safety qualification of **bio-based PA-11** (Arkema Rilsan, derived from castor oil — completely independent of petroleum CDT!), **PA-6,12**, and **PA-6,10** from 6–18 months down to 6–12 weeks.
- **Citations**:
  - BBC News (Apr 19, 2012): https://www.bbc.co.uk/news/business-17769466
  - Marl Chemical Park: https://en.wikipedia.org/wiki/Marl_Chemical_Park
  - Nylon 12 (CAS `24937-16-4` / synthesis): https://en.wikipedia.org/wiki/Nylon_12

### Case 5A (`HIST-05A-WINTER-STORM-URI-2021`): 2021 Winter Storm Uri — Texas/Louisiana Gulf Coast Multi-Molecule Freeze
- **Event & Physical Chokepoint**: Extreme Arctic cold and ERCOT grid collapse (**February 14–20, 2021**) cut Texas natural gas production by **45%** (Dallas Fed) and forced synchronized shutdowns across **>65–75% of U.S. ethylene (`74-85-1`) and propylene (`115-07-1`) cracking capacity** along the TX/LA Gulf Coast, including **Dow Louisiana Operations (`70765THDWCHIGHW`, `30.3207, -91.2398`)**, **LyondellBasell La Porte/Channelview (`77571QNTMC11603`, `29.7139, -95.0683`)**, and **BASF Geismar / Covestro Baytown** (`30.2040, -91.0220`). Full operations did not recover until **early April 2021 (~45–60 days)**.
- **Stoichiometric Multi-Chain Cascades**:
  - **EO/Glycol chain**: `74-85-1` (Ethylene) + $0.5\text{O}_2$ -> `75-21-8` (Ethylene Oxide, 0.80 kg/kg ind.) + $\text{H}_2\text{O}$ -> `107-21-1` (MEG, 0.74 kg EO/kg MEG) -> PET/antifreeze/surfactants.
  - **Epoxy chain**: `115-07-1` (Propylene) -> `106-89-8` (Epichlorohydrin) + `80-05-7` (Bisphenol A) -> `1675-54-3` / `25068-38-6` (DGEBA Epoxy Resin: **0.671 kg BPA + 0.544 kg ECH per kg DGEBA**) -> wind turbine blades, FR-4 PCBs, aerospace/marine coatings.
  - **Polyurethane MDI chain**: `62-53-3` (Aniline) + `50-00-0` (Formaldehyde) + `75-44-5` (Phosgene) -> `101-68-8` (MDI) -> auto seats, appliance/building foam.
  - **Battery/Semi Solvent chain**: `96-48-0` (GBL) + Methylamine -> `872-50-4` (NMP, 0.868 kg GBL/kg NMP) -> Li-ion cathode PVDF slurry & photoresist stripping.
- **Observed Phase Lag**: Force majeure declarations began in **2–5 days** (Feb 16–19, 2021); downstream automotive seat-foam, paint/coating, and wind-blade factories hit physical shortages and rolling curtailments in **14–28 days** (March 2021), with allocation and record epoxy/MDI prices persisting into Q3 2021. Proves that **regional utility/grid correlation** defeats naive plant-count diversification inside TX/LA!
- **Citations**:
  - Federal Reserve Bank of Dallas (Q2 2021): https://www.dallasfed.org/research/swe/2021/swe2102/swe2102c
  - S&P Global Commodity Insights (Feb 16, 2021): https://www.spglobal.com/energy/en/news-research/latest-news/chemicals/021621-multiple-petrochemical-producers-declare-force-majeure-on-deep-freeze-fallout
  - ResourceWise: https://www.resourcewise.com/blog/chemicals-blog/texas-deep-freeze-the-aftermath

### Case 5B (`HIST-05B-SPECIALTY-PLANT-FIRES-2019-2023`): Single-Plant Chemical Explosions, Fires & UV Photoinitiator Supply Shocks
- **Three EPA-TRIFID-Verified Physical Plant Shocks + Specialty Photoinitiator Shock**:
  1. **TPC Group Port Neches, TX (`77651TXSPT212SP`, `29.9913, -93.9585`) — Nov 27, 2019 Butadiene (`106-99-0`) Explosion**: Evacuated 60,000 residents and **permanently eliminated ~16% of US butadiene extraction** (TPC filed Chapter 11 on June 1, 2022 and converted Port Neches solely into a storage terminal — yet EPA TRI *still* lists `fac_closed_ind='0'`!). Tightened SBR/PBR tire rubber, ABS, adiponitrile, and CDT within **21–45 days**.
  2. **LyondellBasell Acetyls LLC La Porte, TX (`77571QNTMC11603`, `29.7139, -95.0683`) — July 27, 2021 Acetic Acid (`64-19-7`) Fatal Release**: ~100,000 lbs pressurized release (2 fatalities; **non-fire toxic release -> ZERO VIIRS fire spike!**), cascading `67-56-1` (Methanol) -> `64-19-7` (Acetic Acid) -> `108-05-4` (Vinyl Acetate Monomer, 0.72 kg acetic acid/kg VAM) into architectural paint/adhesive/EVA-solar allocation within **14–30 days**.
  3. **Dow Louisiana Operations Plaquemine, LA (`70765THDWCHIGHW`, `30.3207, -91.2398`) — July 14, 2023 Glycol-2 Ethylene Oxide (`75-21-8`) Fire/Explosion**: Took major US EO/glycol capacity offline for months while adjacent crackers masked the single-unit shutdown at coarse VIIRS resolution.
  4. **2021–2023 UV Photoinitiator Supply & Regulatory Shocks (`75980-60-8` TPO, `CID 166480`; `947-19-3` PI-184, `CID 70355`)**: Low-tonnage batch specialty chemistry (0.5–5 wt% in UV-curable PCB solder masks, optical-fiber coatings, 3D-printing/dental resins) where zero photoinitiator = zero UV cure; ambient/moderate-temp batch reactors emit **zero VIIRS flare**, and switching from TPO (`75980-60-8`) to TPO-L (`84434-11-7`) or BAPO (`162881-26-7`) requires **60–120 days** of UV-lamp spectral & regulatory requalification.
- **Citations**:
  - TPC Group / Port Neches Explosion: https://en.wikipedia.org/wiki/TPC_Group & https://www.reuters.com/article/us-chemicals-fire-tpc-portneches-idUSKBN1Y10U1
  - US EPA Envirofacts TRI live facility records: https://data.epa.gov/efservice/tri_facility/tri_facility_id/77571QNTMC11603/json
  - U.S. CSB Completed Investigations: https://www.csb.gov/investigations/completed-investigations/

### Case 6 (`HIST-06-JAPAN-KOREA-HF-2019`): 2019 Japan–South Korea Electronic-Grade HF / Photoresist / Fluorinated Polyimide Export Restrictions
- **Event & Physical Chokepoint**: Announced **July 1, 2019**, effective **July 4, 2019**, Japan METI required case-by-case export licenses (up to **90-day** review) to South Korea for three ultra-high-purity materials dominated by Japanese complexes (including **Stella Chemifa Izumiotsu** `34.5043°N, 135.4104°E`, **Morita Chemical Kanda** `33.7757°N, 130.9806°E`, **Showa Denko / Kanto Denka**, **JSR**, **Shin-Etsu**, **Sumitomo Chemical**):
  - **Electronic-Grade Hydrogen Fluoride (`7664-39-3`, `CID 14917`)**: Japan ~70% global high-purity share; 44% of Korea total HF imports (>85% for ultra-pure 12N etching gas).
  - **Photoresists**: Japan ~90% global share; 92% of Korea imports (KITA).
  - **Fluorinated Polyimide (`1107-00-2` 6FDA monomer, `CID 70677`)**: Japan ~90% global share; 94% of Korea imports (KITA).
- **Stoichiometric & Purity Chain (3 Hops)**:
  1. `7789-75-5` (Acid-grade Fluorspar $\text{CaF}_2$, MW `78.07`) + `7664-93-9` ($\text{H}_2\text{SO}_4$, MW `98.08`) -> $2\text{ HF}$ (`7664-39-3`, MW `20.0064`) + $\text{CaSO}_4$ (**1.951 kg $\text{CaF}_2$ + 2.451 kg $\text{H}_2\text{SO}_4$ per kg HF** theoretical; ~2.15 kg fluorspar industrial) -> Technical 99.9% AHF.
  2. Technical 3N AHF -> multi-stage PTFE sub-boiling distillation (bp 19.5 °C — **zero VIIRS flare!**) -> **ULSI 6N–12N Electronic-Grade HF (<10 ppt trace metals)**.
  3. ULSI HF + $\text{SiO}_2$ wafer layer -> $\text{SiF}_4$ (`7783-61-1`) + $2\text{H}_2\text{O}$ -> patterned DRAM (~65–70% global Korea share) & 3D-NAND (~45–50% global Korea share) wafers at Samsung Electronics & SK Hynix.
- **Observed Phase Lag & Resolution**: Because corrosive electronic-grade HF leaches ppb impurities from storage containers and faces strict hazardous-storage caps, Samsung and SK Hynix held only **14–30 days** of buffer stock (vs METI's 90-day licensing window!). DRAM spot prices jumped **15–25% within 3 weeks**. Industrial 70% HF from non-electronic chemical plants (or brick kilns!) is **100% unusable** as a drop-in substitute. Emergency Japanese individual licenses in August 2019 (~35–55 d) prevented immediate fab stoppages, while South Korea invested >$1B+ to localize 12N liquid HF (**Soulbrain**, ~6 mo) and 5N gaseous HF (**SK Materials**, ~11 mo).
- **Citations**:
  - CNBC (July 23, 2019): https://www.cnbc.com/2019/07/23/japan-south-korea-dispute-impact-on-semiconductor-supply-chain-prices.html
  - Japan–South Korea trade dispute (METI/KITA data): https://en.wikipedia.org/wiki/Japan%E2%80%93South_Korea_trade_dispute
  - CNN Business (July 26, 2019): https://edition.cnn.com/2019/07/26/tech/japan-south-korea-trade-war/index.html
