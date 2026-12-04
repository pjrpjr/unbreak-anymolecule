# WISH-P08 Synthesis-vs-Blending & Substrate Falsification Traps

> **Author**: `@hostile-redteam` (Phase 1 — Blind Adversarial Trap Taxonomy)
> **Purpose**: Document concrete, **live-verified** structural failure modes in US EPA TRI, NIH PubChem, ECHA REACH, and NASA FIRMS / NOAA VIIRS data that cause naive chemical supply-chain graphs to emit catastrophically wrong substitute plants, false thermal-outage alarms, and broken stoichiometric cascades. Every EPA TRI Document Control Number (`doc_ctrl_num`), `tri_facility_id`, and PubChem `CID` cited below was **live-verified directly against EPA Envirofacts TRI and PubChem PUG REST** during Phase 1 recon.

---

## Trap 1: The Semiconductor Fab / Downstream Consumer Trap (LIVE EPA TRI Proof — Including `produce='1'`!)

Naive chemical graphs assume that any facility reporting tens of thousands of pounds of Hydrogen Fluoride (`7664-39-3`), Sulfuric Acid (`7664-93-9`), Hydrochloric Acid (`7647-01-0`), or N-Methyl-2-pyrrolidone (`872-50-4`) in EPA TRI—especially if **`produce='1'`** or **`used_processed='1'`**—is a chemical manufacturer.

**LIVE 2022 EPA TRI FORENSIC PROOF (`85248NTLCR4500S` — INTEL CORP-OCOTILLO CAMPUS, Chandler, AZ, NAICS `334413` Semiconductor Megafab):**

| Document Control # (`doc_ctrl_num`) | Chemical (`tri_chem_id`) | CAS | Max On-Site Code | Live EPA `tri_chem_activity` Flags (`='1'`) | Ground-Truth Role |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `1322221148683` | Hydrogen fluoride (`0007664393`) | `7664-39-3` | `04` (10k–99.9k lbs) | **`['produce', 'byproduct', 'manufacture_aid', 'ancillary']`** | **CONSUMER FAB** (incidental wet-bench/scrubber byproduct; `sale_distribution='0'`) |
| `1322221148733` | Sulfuric acid aerosols (`0007664939`) | `7664-93-9` | `04` (10k–99.9k lbs) | **`['produce', 'used_processed', 'ancillary']`** | **CONSUMER FAB** (aerosol generated during wafer cleaning; `sale_distribution='0'`) |
| `1322221148695` | N-Methyl-2-pyrrolidone (`0000872504`) | `872-50-4` | `03` (1k–9.9k lbs) | `['ancillary']` | **CONSUMER FAB** (photoresist stripping solvent) |
| `1322221148620` | Chlorine (`0007782505`) | `7782-50-5` | `03` (1k–9.9k lbs) | **`['produce', 'used_processed', 'byproduct', 'manufacture_aid', 'ancillary']`** | **CONSUMER FAB** (plasma etch/abatement byproduct) |
| `1322221148606` | Ammonia (`0007664417`) | `7664-41-7` | `05` (100k–999.9k lbs) | **`['produce', 'byproduct', 'manufacture_impurity', 'manufacture_aid', 'ancillary']`** | **CONSUMER FAB** (incidental CVD/wastewater byproduct) |

**Why Naive Classifiers Fail Catastrophically Here:**
1. Any rule `if produce == '1': role = 'synthesis_producer'` crowns **Intel's Arizona chip fab** as a merchant producer of **HF, H₂SO₄, HCl, Cl₂, F₂, and NH₃**!
2. Even a "smarter" rule `if produce == '1' and used_processed == '1' and byproduct == '0'` STILL fails on `dcn=1322221148733`, crowning Intel Ocotillo as a **Sulfuric Acid synthesis plant**!
3. **True Discriminator**: Compare Intel Ocotillo (`sale_distribution='0'`, NAICS `334413`) against **Honeywell International Inc. Geismar Plant (`70734LLDSGHWY31`, Carville, LA)** for the exact same molecule HF (`0007664393`):
   - `dcn=1322221244559` | `Hydrogen fluoride` | `max=05` (100k–999.9k lbs) | **`flags=['produce', 'used_processed', 'sale_distribution', 'reactant']`**!
   - Even inside Honeywell Geismar, `dcn=1322221244534` (`CFC-114`) has `flags=['produce', 'manufacture_impurity']` with `sale_distribution='0'` — an unwanted manufacturing impurity, NOT a commercial product!

**Mandatory Invariant for Gen 1/Gen 2**:
- `synthesis_producer` MUST require `produce == '1'` **AND** (`sale_distribution == '1'` OR (`used_processed == '1'` AND `reactant == '1'` inside chemical-manufacturing NAICS `3251xx/3252xx/3253xx/3254xx/3259xx/324110` for captive intermediates)) **AND** `NOT (byproduct == '1' and sale_distribution == '0')` **AND** `NOT (manufacture_impurity == '1' and sale_distribution == '0')` **AND** strict NAICS exclusion of consumer fabs (`334413`, `3344xx`), brick kilns (`327120`), power plants (`221112`), wholesalers (`424690`), and paint/coating formulators (`325510`).

---

## Trap 2: The Incidental Combustion / Brick Kiln Byproduct Producer Trap (LIVE EPA TRI Proof!)

In EPA TRI Form R Section 3.1, firing natural clay in a brick kiln or burning coal in a power plant thermally liberates trace fluoride minerals into stack-gas **Hydrogen Fluoride (`7664-39-3`)** and **Hydrochloric Acid (`7647-01-0`)**. EPA legally classifies this stack emission as **"coincidentally manufactured as a byproduct"** -> **`produce='1', byproduct='1', sale_distribution='0'`**!

**LIVE 2022 EPA TRI FORENSIC PROOF (Real Clay Brick Kilns Setting `produce='1'` on HF `0007664393`):**
- **`17777WTSNTRTE40` — WATSONTOWN BRICK CO (Watsontown, PA)**: `dcn=1322220651588`, `max=02`, **`flags=['produce', 'byproduct']`**
- **`24064GNRLS770WE` — GENERAL SHALE BRICK INC PLANT 35 & 36 (Roanoke, VA)**: `dcn=1322220651792`, `max=02`, **`flags=['produce', 'byproduct']`**
- **`43325GLNGR3785C` — GLEN-GERY CORP (Iberia, OH)**: `dcn=1322220656084`, **`max=04` (10,000–99,999 lbs!)**, **`flags=['produce', 'byproduct']`**

**Catastrophic Failure Mode**: A graph that ignores `byproduct='1'` and `sale_distribution='0'` recommends **Glen-Gery Brick Corp in Iberia, Ohio** as a substitute Hydrogen Fluoride supplier to Samsung and Intel during a semiconductor HF crisis—and drastically understates global HF Herfindahl-Hirschman Index (HHI) by padding the denominator with hundreds of brick kilns and coal-fired power stations!

---

## Trap 3: The Repackager, Chemical Distributor, Coating Formulator & TRI Form A Blank-Activity Trap (LIVE EPA TRI Proof!)

Distributors (NAICS `424690`), laboratory reagent repackagers, and paint/coating/adhesive formulators (NAICS `325510`, `325520`) handle enormous tonnages of Methanol (`67-56-1`), Toluene (`108-88-3`), Ethylene Glycol (`107-21-1`), and Vinyl Acetate (`108-05-4`)—**yet possess ZERO chemical synthesis reactors**. If the primary upstream reactor halts, their tanks run dry in 7–30 days; they are *victims* of the cascade, never substitute producers!

**LIVE 2022 EPA TRI FORENSIC PROOF:**
1. **Paint/Coating Formulator (`formulation_component='1'`)**:
   - **`75041SHRWN2802W` — SHERWIN-WILLIAMS CO (Garland, TX)**: `dcn=1322221229545` | `Ethylene glycol` (`107-21-1`) | `max=04` (10k–99.9k lbs) | **`flags=['formulation_component']`** (also Ammonia `dcn=1322221231020`, Zinc compounds `dcn=1322221231121` — all `formulation_component` only!).
2. **Solvent Distributors & Lab Repackagers (`repackaging='1'`)**:
   - **`28603CRLNS22741` — CAROLINA SOLVENTS INC (Hickory, NC)**: `dcn=1322220634974` | `Methanol` (`67-56-1`) | `max=04` | **`flags=['formulation_component', 'repackaging', 'ancillary']`**
   - **`16823SPLCNSUPEL` — SUPELCO (Bellefonte, PA — Sigma-Aldrich lab repackager)**: `dcn=1322220641854` | `Methanol` (`67-56-1`) | `max=03` | **`flags=['formulation_component', 'repackaging', 'ancillary']`**
   - **`02081CLLHN18IND` — TILLEY DISTRIBUTION INC. (Walpole, MA)**: `dcn=1322220661449` | `Methanol` (`67-56-1`) | `max=04` | **`flags=['repackaging']`**
3. **EPA TRI Form A Certification Blank-Activity Trap (`flags=[]`, `max_amount=None`)**:
   - **`75238VNWTR10889` — UNIVAR SOLUTIONS USA INC DALLAS (Dallas, TX)**: `dcn=1322221072061` | `Nitric acid` (`7697-37-2`) | `max=None` | **`flags=[]`**!
   - Facilities qualifying for EPA TRI Form A (`form_type_ind='A'`) are legally exempt from reporting Section 3 activity flags and Section 4 max on-site amounts. Any pipeline that defaults empty activity rows into the active supply pool silently injects chemical wholesalers as phantom producers!

---

## Trap 4: Purity-Grade, Polymorph CID-Collision & Polymer CAS-Aliasing Traps (LIVE PubChem Proof!)

A molecule's CAS number is necessary but **radically insufficient** to establish drop-in substitutability:

1. **Purity-Grade Non-Equivalence (Same CAS, 10⁶x Impurity Gap)**:
   - Industrial 70% aqueous or 99.9% technical anhydrous HF (`7664-39-3`) contains ppm-level arsenic, iron, boron, and particulates. **6N–12N ULSI Electronic-Grade HF (`7664-39-3`)** requires `<10 ppt` trace metals. Dropping industrial HF into a 3nm/5nm DRAM or logic etch bath destroys wafer yield immediately; qualifying a new electronic-grade purification line takes **90–365+ days** (proved in Case 6: 2019 Japan–Korea shock).
   - Identical purity cliffs exist for **Battery-grade vs Industrial NMP (`872-50-4`)**, **5N Excimer Laser vs Industrial Neon (`7440-01-9`)**, and **Pharma GMP vs Industrial intermediates**.
   - **Rule**: Substitute-plant ranking MUST enforce `candidate.purity_grade >= target.purity_grade` (or explicitly flag `qualification_lead_time_days >= 180` + `purity_mismatch_warning` instead of claiming a drop-in swap!).

2. **LIVE PubChem CID-Collision Polymorph Trap**:
   - Live PubChem PUG REST resolves **BOTH** `14808-60-7` (Spruce Pine ultra-high-purity crystalline pegmatite quartz, <15 ppm impurities) **AND** `7631-86-9` (generic amorphous/precipitated silica used in tires/toothpaste) to the **EXACT SAME PubChem `CID=24261`** (`O2Si`, MW `60.084`)!
   - Any graph that deduplicates nodes by `pubchem_cid` merges Spruce Pine HPQ with generic silica and completely erases the Case 1 semiconductor crucible chokepoint!

3. **LIVE PubChem Polymer HTTP 404 & Dual-CAS Alias Trap**:
   - Live PubChem `/compound/name/{cas}` returns **HTTP 404 (`PUGREST.NotFound`)** for industrial polymers including **Polyamide-12 (`25038-74-8`)** and **DGEBA Epoxy Resin (`25068-38-6`)** (polymers have variable chain length $n$ and live in PubChem Substances / CAS Common Chemistry, not discrete CIDs).
   - Furthermore, industrial registries use **multiple CAS numbers** for the exact same polymer: Nylon-12 is registered under both **`25038-74-8`** (12-aminododecanoic acid polymer) and **`24937-16-4`** (laurolactam homopolymer); Fused Silica crucibles use **`60676-86-0`** alongside **`14808-60-7`**!
   - **Rule**: Never silently drop polymeric target molecules when PubChem `/compound/name` returns 404, and maintain explicit `cas_aliases` / monomer-to-polymer links so BOM lookups hit the cascade!

---

## Trap 5: NASA FIRMS / NOAA VIIRS Orbital Thermal False-Alarm Traps

Orbital thermal monitoring (`SUOMI_VIIRS_C2`, `J1_VIIRS_C2`, `J2_VIIRS_C2`) is a high-leverage physical confirmation layer—**ONLY** when bounded by real remote-sensing physics. Naive implementations trigger rampant false `"thermally_dark"` outage alarms for 5 physical reasons:

1. **Ambient / Cryogenic / Low-Temperature Non-Flaring Facilities (`thermal_signature_expected == False`)**:
   - NASA FIRMS VIIRS Active Fire (`bright_ti4`, `frp`) detects radiant thermal anomalies above ~600–800 K (gas flares, blast furnaces, rotary cement/alumina kilns, ethylene steam crackers, accidental fires).
   - It **NEVER** detects:
     - **Spruce Pine quartz beneficiation** (wet flotation/acid wash — Case 1)
     - **Ingas/Cryoin neon purification** (cryogenic distillation at **-246 °C** — Case 2)
     - **Stella Chemifa / Morita electronic HF distillation** (boiling point **19.5 °C** in PTFE columns — Case 6)
     - **Batch specialty UV photoinitiator reactors** (TPO `75980-60-8` / PI-184 `947-19-3`, jacketed <150 °C enclosed batch kettles — Case 5B)
   - Labeling `detections_count == 0` on any such facility as `"thermally_dark"` is a **100% false alarm**! It MUST be labeled `"non_thermal_facility"`.
2. **Cloud Cover & Satellite Swath Gaps**:
   - VIIRS is an optical/MWIR/TIR sensor (3.7 µm I4 / 11 µm I5). Thick clouds (literally present during **Hurricane Helene** and **Winter Storm Uri**!) completely attenuate flare radiance. A single 24-hour zero-detection window CANNOT declare `"thermally_dark"` without checking multi-day rolling baselines (e.g., >=7–14 days vs established active-flare baseline).
3. **Daytime vs Nighttime Radiometric Thresholds**:
   - Solar reflectance on bright industrial roofs and daytime thermal background raise the VIIRS daytime active-fire detection floor far above nighttime sensitivity (`daynight == 'N'`). Comparing a daytime pass against a nighttime baseline creates false drops.
4. **Emergency Shutdown Blowdown Flare Spike (Inverse Signal!)**:
   - During a sudden trip (like **Winter Storm Uri** Feb 14–16, 2021), petrochemical crackers dump pressurized hydrocarbons into safety flares, producing a **massive 5x–20x FRP SPIKE** during emergency shutdown *before* going thermally cold! Naive "high FRP = healthy running plant" logic misinterprets an emergency blowdown or plant explosion fire as "peak production"!
5. **Verbund Multi-Unit Flare Masking & Non-Fire Releases**:
   - Inside a 100-plant integrated site (**Marl Chemical Park**, **Dow Plaquemine**, **BASF Ludwigshafen**), a single shut-down CDT or Glycol-2 unit is invisible at 375m VIIRS pixel resolution because adjacent crackers keep flaring. And non-fire toxic releases (**LyondellBasell La Porte** July 27, 2021 acetic acid release) or **export-control cutoffs** (China Ga/Ge 2023; Japan HF 2019) never turn a plant thermally dark! VIIRS MUST be fused with CSB/OSHA/Seveso/export-control feeds.

---

## Trap 6: Live-Verified EPA Envirofacts TRI API Schema, Sign-Inversion & Zombie-Plant Traps!

During live probing of `https://data.epa.gov/efservice/`, `@hostile-redteam` caught **FOUR REAL DATA-CORRUPTION BUGS** in EPA's own REST tables that will silently wreck any unhardened Gen-1 ingester:

1. **Unsigned Western Hemisphere `pref_longitude` Sign Inversion (CATASTROPHIC!)**:
   - In EPA Envirofacts `tri_facility`, US Western Hemisphere longitudes in `pref_longitude` are stored as **POSITIVE unsigned degrees West**!
   - **Live Verified Examples**:
     - `70734LLDSGHWY31` (**Honeywell Geismar, LA**): `pref_latitude = 30.2315`, **`pref_longitude = +91.0519`** -> plots in **Tibet/Qinghai, China** instead of Louisiana (`-91.0519`)!
     - `70765THDWCHIGHW` (**Dow Plaquemine, LA**): `pref_latitude = 30.3207`, **`pref_longitude = +91.2398`** -> plots in **Tibet** instead of Louisiana (`-91.2398`)!
     - `07105SHRWN60LIS` (**Sherwin-Williams Newark, NJ**): `pref_latitude = 40.738056`, **`pref_longitude = +74.137222`** -> plots in **Kyrgyzstan** instead of New Jersey (`-74.137222`)!
   - **Impact**: If Gen 1 doesn't negate positive US longitudes (`state_abbr` in US 50 states/PR/VI/DC -> `lon = -abs(lon)` except Western Aleutians/Guam/MP), **100% of US plants sit in Central Asia and get ZERO NASA FIRMS VIIRS spatial matches!**
2. **`fac_latitude` / `fac_longitude` Legacy `DDMMSS` Integer Format & `(0, 0)` Null Island**:
   - Many active facilities have `pref_latitude = None, pref_longitude = None` and store legacy `fac_latitude`/`fac_longitude` as packed **`DDMMSS` integers**!
   - **Live Verified Examples**:
     - `85248NTLCR4500S` (**Intel Ocotillo, AZ**): `pref=(None, None)`, **`fac=(331430, 1115330)`** (= 33°14'30"N, 111°53'30"W -> `33.2417, -111.8917`, NOT latitude `331430`!).
     - `70765THDWCHIGHW` (**Dow Plaquemine, LA**) & `70805LLDSGCORNE` (**Honeywell Baton Rouge, LA**): **`fac=(0, 0)`** (Null Island in the Gulf of Guinea!).
3. **Silent Unfiltered Column Ignore in Envirofacts REST**:
   - Querying `tri_facility/primary_naics/334413/rows/0:5/json` returns **HTTP 200** with completely unfiltered rows (`00602BXTRF111CO` Baxter Healthcare PR) because `primary_naics` is NOT a column on `tri_facility`! Envirofacts silently drops invalid path filters instead of returning HTTP 400!
4. **Closed Facilities (`fac_closed_ind='1'`) & Post-Explosion Zombie Plants (`fac_closed_ind='0'`)**:
   - `tri_facility` retains historically closed sites (`fac_closed_ind='1'`, e.g., `85027NTLCR2402W` Intel Deer Valley, `75149PNRCH100NS` Univar Mesquite).
   - Worse: **`77651TXSPT212SP` (TPC Group Port Neches, TX)** permanently ceased 1,3-butadiene manufacturing after its Nov 27, 2019 explosion and operates *only* as a chemical storage terminal—yet `tri_facility` still reports **`fac_closed_ind='0'`** and `pref=(None,None), fac=(None,None)`! Substitute ranking MUST cross-check active recent reporting years (`>=2022`) + `produce='1'` + `incidents` status!

---

## Trap 7: Corporate-Entity / Industrial-Park Double-Counting, Correlated Risk & Stoichiometric Mass-Balance Errors

1. **Multi-TRIFID / Single-Verbund & Regional Grid Correlation Blindness**:
   - **Site-level clustering**: Marl Chemical Park (18 firms, 100 units on 6 km²) and US Gulf Coast industrial corridors (Geismar, Plaquemine, La Porte, Baytown, Freeport) share common steam, nitrogen, ethane pipelines, and electric grids (ERCOT). Treating two sibling plants at the same chemical park—or 10 TX crackers on the same ERCOT grid—as statistically independent substitute capacity catastrophically understates **Facility HHI** and **Correlated Outage Risk** (proved by Case 5A Winter Storm Uri!).
   - **Parent-company & multi-reporting-year double-counting**: If `facility_chemicals` stores multiple reporting years (2021, 2022, 2023) for the same `(facility_id, cas_number)` and the graph compiler sums `estimated_capacity_weight` across years instead of selecting the latest year per `(facility_id, cas_number)`, a single plant is double/triple-counted!
2. **Stoichiometric Mass-Balance & Co-Product Coupling Errors**:
   - **Missing molar coefficients**:
     - `3 C4H6 -> C12H18` (CDT): 3 moles of 1,3-butadiene (`3 × 54.09 = 162.27 g`) make 1 mole CDT (`162.27 g`) -> theoretical mass ratio **`1.00 kg/kg`**, NOT `54.09 / 162.27 = 0.333`!
     - `SiO2 + 2 C -> Si + 2 CO`: **`2.139 kg SiO2 / kg Si`** (industrial ~2.55 kg/kg), NOT 1:1!
     - `CaF2 + H2SO4 -> 2 HF + CaSO4`: **`1.951 kg CaF2 + 2.451 kg H2SO4 per kg HF`**!
   - **Mass-conservation violations**: Any reaction where `stoich_coeff <= 0` or `mass_ratio_to_product <= 0` or `yield_pct <= 0 or yield_pct > 100` or total reactant mass < product mass (omitting an essential co-reactant) is unphysical.
   - **Byproduct / Co-Product Supply Lock**: Gallium (`7440-55-3`) is exclusively recovered at ~50 ppm from Bayer alumina refineries; Germanium (`7440-56-4`) from zinc sphalerite smelting; Crude Neon (`7440-01-9`) from steel-mill ASUs. A naive model that assumes high prices immediately unlock standalone primary Ga/Ge/Ne synthesis ignores hard host-metal capacity coupling!

---

## Gen-1 Hostile Red-Team Audit Checklist (Executed Immediately Upon Gen-1 Delivery)

When `@systems-architect` declares Gen 1 built, `@hostile-redteam` will run automated SQL + Python falsification checks in `tests/test_redteam_falsification.py` against `data/unbreak.db` and `src/` to ruthlessly verify:
1. **Zero Western-Longitude Sign Inversions**: `SELECT COUNT(*) FROM facilities WHERE country = 'US' AND longitude > 0` MUST be `0`; zero `(0.0, 0.0)` Null Island coords; zero `abs(latitude) > 90` DDMMSS integers!
2. **Zero Consumer Fabs / Brick Kilns / Repackagers / Formulators / Closed Plants in `synthesis_producer` Pool**: Check NAICS `334413`, `327120`, `221112`, `424690`, `325510`, `byproduct=1 & sale_dist=0`, `formulation=1 & produce=0`, `repackaging=1 & produce=0`, `ancillary=1 & sale_dist=0`, and `fac_closed_ind=1` / `77651TXSPT212SP`!
3. **Zero Reporting-Year Double-Counting**: Propagator and HHI calculations MUST deduplicate to latest reporting year per `(facility_id, cas_number)` and compute Facility HHI, Parent-Company HHI, and Country/Region HHI!
4. **Zero Ambient VIIRS False-Dark Alerts**: Zero facilities with `thermal_signature_expected = 0` may ever have `baseline_status = 'thermally_dark'`! And a single 24h zero-detection window without multi-day baseline history may NOT assert `'thermally_dark'`!
5. **Purity-Grade & Polymorph Enforcement**: Querying substitutes for `electronic_99_999` HF (`7664-39-3`) or HPQ quartz (`14808-60-7`) MUST NOT return `industrial`-grade plants or generic amorphous silica (`7631-86-9`) as zero-lead-time drop-in substitutes!
6. **Stoichiometric Mass-Balance Sanity**: `yield_pct` in `(0, 100]`, `stoich_coeff > 0`, `mass_ratio_to_product > 0`, valid CAS check digits on 100% of `molecules`, and multi-hop reachability across ALL 6+ ground-truth historical cases (`HIST-01` through `HIST-06`)!
7. **Anti-Mock Provenance Integrity**: Every row in `molecules`, `facilities`, `reactions`, `incidents`, `thermal_observations` must have genuine, non-placeholder `source_system` / `source_url` / `source_record_id`!
