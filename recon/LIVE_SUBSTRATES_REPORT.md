# WISH-P08 (`Unbreak-AnyMolecule`) — Gen-1 Live Substrates Reconnaissance Report

- **Probed UTC**: `2026-12-03T21:50Z` – `2026-12-03T22:35Z`
- **Author**: `@recon-archaeologist`
- **Machine-Readable Catalog**: [endpoints.json](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/endpoints.json)
- **Reproducible Probes**: `recon/probes/` (7 Python scripts, stdlib-only)
- **Live Captured Samples**: `recon/samples/` (all raw JSON/CSV/TSV/XLSX/Parquet samples verified directly from public endpoints)

---

## Executive Summary & Critical Live Discoveries

Every single core substrate required to build a real planetary stoichiometric-to-plant chemical cascade compiler is **LIVE and publicly accessible without API keys or CAPTCHAs**, with **five critical empirical findings** that prevent catastrophic silent bugs in Gen-1 ingestion:

| # | Substrate | Status | Critical Finding / Gotcha Caught Live |
|---|---|---|---|
| 1 | **US EPA TRI** | **LIVE (Bulk ZIP + REST)** | **BEST SOURCE**: Static **TRI Basic Plus ZIP** (`us_2024.zip`, 49.9 MB; `us_2023.zip`, 65.1 MB) contains **`US_1b_2024.txt`** (ALL 13 Form R Section 3 synthesis-vs-blending flags + coords + NAICS + FRS + CAS in one file!) & **`US_1a_2024.txt`** (`109. MAXIMUM AMOUNT ON SITE` + releases). In REST API, `v_tri_form_r_ez` (568 cols) has Section 3 flags but lagged/returned 0 for 2024 HF; `tri_reporting_form` requires **10-digit zero-padded** `tri_chem_id` (`0007664393`, NOT 9-digit). |
| 2 | **US EPA ECHO** | **LIVE** | Use `p_ncs=<NAICS>` (**NOT** `p_naics`, which is silently ignored and overflows the 350k queryset cap!). Two-step `get_facilities` -> `get_qid` returns 59 columns including `RegistryID` (FRS), `TRIIDs` (direct join to TRI `TRIFID`), `FacComplianceStatus`, `FacSNCFlg`. `dfr_rest_services.get_dfr?p_id=<FRS>` works. `tri_rest_services` is **404**. |
| 3 | **NIH PubChem** | **LIVE** | Property API silently maps `CanonicalSMILES`/`IsomericSMILES` -> JSON keys **`ConnectivitySMILES`** and **`SMILES`**! Honor `X-Throttling-Control` (observed `Black 180%` load spikes). **Bonus**: PUG View `heading=Methods+of+Manufacturing` yields peer-reviewed HSDB/Merck industrial synthesis routes with structured reactant **PubChem CID markup links**! |
| 4 | **Open Reaction Database (ORD)** | **LIVE (Format Changed!)** | ORD migrated from `.pb.gz` to **Git-LFS Parquet files on Hugging Face CDN** (`https://huggingface.co/datasets/open-reaction-database/ord-data/resolve/main/data/{shard}/{file}.parquet`, 2 columns: `reaction_id`, `reaction` serialized protobuf). Raw GitHub URLs return 131-byte LFS pointers! |
| 5 | **EU ECHA CHEM** | **LIVE (JSON API!)** | Undocumented-in-portals **live public JSON API** with ZERO auth & ZERO CAPTCHA: `GET /api-substance/v1/substance?searchText=<CAS>` (substring match — filter exact `rmlCas == cas`!) -> `GET /api-substance/v1/substance/<rmlId>` returns exact REACH **`tonnageBand`** (e.g. `100,000 - 1,000,000 tonnes`), EC number, SMILES, InChI, regulatory processes! |
| 6 | **NASA FIRMS VIIRS / STAC** | **LIVE (NOAA-20/21 ONLY!)** | **CRITICAL ALERT**: **Suomi-NPP (`SUOMI_VIIRS_C2_*`) NRT CSVs are EMPTY** (`0 rows`, 112 bytes, frozen since `2026-11-12`)! **NOAA-20 (`J1`)** (81,663 rows/24h) and **NOAA-21 (`J2`)** (75,494 rows/24h) are LIVE and fresh to the minute (`2026-12-03 21:42 GMT`). Regional 7d CSVs (`USA`, `Europe`) are <650 KB! Element84 STAC (`sentinel-2-l2a`, `landsat-c2-l2`) is LIVE. NOAA EOG Nightfire is **401 Unauthorized**. |
| 7 | **Incidents (CSB / eMARS / OSHA / EEA)** | **CSB & eMARS LIVE; OSHA 403; EEA 503** | **US CSB** has a direct 61 KB Excel dataset (`copy_of_accidental_release_events_2026-09-01.xlsx`, **677 real US accidental chemical releases**) + clean HTML active/completed investigations. **EU eMARS** is HTTP 200. **US OSHA** (`www.osha.gov/severeinjury*`) is **403 CloudFront WAF** (blocked — do NOT bypass). **EEA E-PRTR** (`industry.eea.europa.eu`, `discomap.eea.europa.eu`) is currently **503 Temporary Service Disruption**. |
| 8 | **Sigstore Rekor** | **LIVE** | `GET /api/v1/log` (`treeSize: 4,114,945,843`), `/api/v1/log/publicKey`, `/api/v1/log/entries?logIndex=...`, and unauthenticated `POST /api/v1/log/entries` (`hashedrekord` v0.0.1) verified live. |

### Host-Wide Transport Requirement (CRITICAL for All Ingesters)
On this host, IPv6 TLS handshakes intermittently time out (`_ssl.c:1129`) or drop with `UNEXPECTED_EOF_WHILE_READING` / `Connection reset by peer`. **All ingesters MUST force IPv4 (`AF_INET` / `httpx.HTTPTransport(local_address="0.0.0.0")`), HTTP/1.1 (`http2=False`), `follow_redirects=True`, and 3x exponential backoff retries.**

---

## 1. US EPA TRI — Bulk Basic Plus ZIPs (Primary) & Envirofacts REST API

### 1A. Primary Ingestion Path: EPA TRI Basic Plus Static ZIPs (RECOMMENDED)
Instead of thousands of slow (5–25s) Envirofacts REST calls, EPA hosts complete annual **TRI Basic Plus** static ZIP archives directly over HTTPS with zero auth and zero rate limits:

- **RY 2024 (Latest Complete)**: `https://www.epa.gov/system/files/other-files/2025-11/us_2024.zip` — **HTTP 200, 49.9 MB**, `Last-Modified: Fri, 14 Nov 2025 18:46:10 GMT`
- **RY 2023**: `https://www.epa.gov/system/files/other-files/2025-11/us_2023.zip` — **HTTP 200, 65.1 MB**, `Last-Modified: Fri, 14 Nov 2025 18:45:33 GMT`
- **RY 2022**: `https://www.epa.gov/system/files/other-files/2025-11/us_2022.zip` — **HTTP 200**

Each ZIP contains 10 TAB-delimited (`\t`, `cp1252` encoded) files. Two files give **100% of what `facilities` and `facility_chemicals` need** (join 1:1 on `78. DOCUMENT CONTROL NUMBER`):

#### File `US_1b_2024.txt` (52.7 MB uncompressed, 146 columns — Activities & Uses + Full Facility Metadata)
Verified live from [epa_basic_plus_US_1b_2024_head5.tsv](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/epa_basic_plus_US_1b_2024_head5.tsv) and [epa_basic_plus_2024_schema.json](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/epa_basic_plus_2024_schema.json):

| Col # | Exact Header (normalize whitespace / match by leading `#`) | Value Format / Notes |
|---|---|---|
| `1` | `1. FORM TYPE` | `"R"` (full Form R with Section 3 flags) or `"A"` (short certification — **all Section 3 flags are `"No"`!**) |
| `2` | `2. REPORTING YEAR` | `"2024"` |
| `9` | `9. TRIFD` | Primary TRI Facility ID (e.g. `13413SSSMR4355M`) |
| `10`–`15` | `10. FACILITY NAME`, `11. FACILITY STREET`, `12. FACILITY CITY`, `13. FACILITY COUNTY`, `14. FACILITY STATE`, `15. FACILITY ZIP CODE` | Physical site address |
| `41`–`46` | `41. PRIMARY NAICS CODE`, `42. NAICS CODE 2`..`46. NAICS CODE 6` | 6-digit NAICS (e.g. `325110`, `325180`, `334413`) |
| `47`–`48` | `47. LATITUDE`, `48. LONGITUDE` | Decimal WGS84 (negative west longitude, e.g. `43.07847`, `-75.33757`) |
| `71`, `73`, `74`, `76` | `71. PARENT COMPANY NAME`, `73. STANDARDIZED PARENT COMPANY NAME`, `74. FOREIGN PARENT COMPANY NAME`, `76. STANDARDIZED FOREIGN PARENT COMPANY NAME` | Corporate ownership roll-up |
| `77` | `77. FRS FACILITY ID` | 12-digit EPA FRS RegistryID (direct join key to EPA ECHO!) |
| `78` | `78. DOCUMENT CONTROL NUMBER` | Unique form PK — joins `US_1b_2024.txt` <-> `US_1a_2024.txt` |
| `79`–`81` | `79. CAS NUMBER`, `80. TRI_CHEM_ID`, `81. CHEMICAL NAME` | **GOTCHA**: Col 79 has standard hyphenated CAS (e.g. `7664-39-3`) **AND** EPA non-CAS category codes (`N100`, `N420`, `N982`). Validate with CAS check-digit! |
| **`92`** | **`92.  PRODUCE THE CHEMICAL`** | `"Yes"` / `"No"` — **Primary synthesis/manufacturing flag (Part II Sec 3.1a)** |
| **`93`** | **`93.  IMPORT THE CHEMICAL`** | `"Yes"` / `"No"` — Importer/distributor signal (Sec 3.1b) |
| **`94`** | **`94.  ON-SITE USE OF THE CHEMICAL`** | `"Yes"` / `"No"` — Produced/imported for on-site use/processing (Sec 3.1c) |
| **`95`** | **`95.  SALE OR DISTRIBUTION OF THE CHEMICAL`** | `"Yes"` / `"No"` — Produced/imported for commercial sale/distribution (Sec 3.1d) |
| **`96`** | **`96.  AS A BYPRODUCT`** | `"Yes"` / `"No"` — Coincidentally manufactured byproduct (Sec 3.1e) |
| **`97`** | **`97.  AS A MANUFACTURED IMPURITY`** | `"Yes"` / `"No"` — Coincidentally manufactured impurity (Sec 3.1f) |
| **`98`** | **`98.  USED AS A REACTANT`** | `"Yes"` / `"No"` — Consumed as chemical reactant (Sec 3.2a); sub-codes `99`–`103`: `P101 FEEDSTOCKS`, `P102 RAW MATERIALS`, `P103 INTERMEDIATES`, `P104 INITIATORS`, `P199 OTHER` |
| **`104`** | **`104. ADDED AS A FORMULATION COMPONENT`** | `"Yes"` / `"No"` — **Blending/formulating trap flag (Sec 3.2b)**; sub-codes `105`–`116` (`P201..P299`) |
| **`117`** | **`117. USED AS AN ARTICLE COMPONENT`** | `"Yes"` / `"No"` — Incorporated into manufactured article (Sec 3.2c) |
| **`118`** | **`118. REPACKAGING`** | `"Yes"` / `"No"` — **Repackaging/distributor trap flag (Sec 3.2d)** |
| **`119`** | **`119. AS A PROCESS IMPURITY`** | `"Yes"` / `"No"` (Sec 3.2e) |
| **`120`** | **`120. PROCESSED / RECYCLING`** | `"Yes"` / `"No"` (Sec 3.2f) |
| **`121`** | **`121. USED AS A CHEMICAL PROCESSING AID`** | `"Yes"` / `"No"` (Sec 3.3a); sub-codes `122`–`128` (`Z101..Z199`: solvents, catalysts, etc.) |
| **`129`** | **`129. USED AS A MANUFACTURING AID`** | `"Yes"` / `"No"` (Sec 3.3b); sub-codes `130`–`135` (`Z201..Z299`) |
| **`136`** | **`136. ANCILLARY OR OTHER USE`** | `"Yes"` / `"No"` — **Ancillary consumer trap flag (Sec 3.3c)**; sub-codes `137`–`145` (`Z301..Z399`) |

#### File `US_1a_2024.txt` (64.6 MB uncompressed, 282 columns — Max Amount On Site & Releases)
Join on `78. DOCUMENT CONTROL NUMBER` to enrich every row with:
- `109. MAXIMUM AMOUNT ON SITE`: 2-digit TRI capacity/inventory range code (`01` = 0–99 lb, `02` = 100–999 lb, `03` = 1k–9,999 lb, `04` = 10k–99,999 lb, `05` = 100k–999,999 lb, `06` = 1M–9.99M lb, `07` = 10M–49.99M lb, `08` = 50M–99.99M lb, `09` = 100M–499.99M lb, `10` = 500M–999.99M lb, `11` = >=1B lb).
- `112. TOTAL FUGITIVE AIR EMISSIONS`, `116. TOTAL STACK AIR EMISSIONS`, `118. TOTAL AIR EMISSIONS`, `270. TOTAL ON-SITE WASTE MANAGEMENT`.

**Real Row-1 Proof of Synthesis-vs-Blending Separation** (from `US_1b_2024.txt`):
`RESONETICS SMART MATERIALS INC` (NAICS `331492`, New Hartford NY) reports `7664-39-3` (`Hydrogen fluoride`) with `92. PRODUCE = "No"`, `98. USED AS A REACTANT = "Yes"` — immediately classified as `on_site_reactant`, NOT `synthesis_producer`!

### 1B. Secondary: EPA TRI Basic Data Files CSV (Direct Download)
- URL template: `https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/{year}_{geography}/csv`
- Verified HTTP 200: `2024_US`, `2023_US`, `2022_US`, `2023_TX` (122 columns, includes `1. YEAR`, `2. TRIFD`, `3. FRS ID`, `12. LATITUDE`, `13. LONGITUDE`, `30. PRIMARY NAICS`, `37. CHEMICAL`, `39. CAS#`, `104. TOTAL RELEASES`, `122. 8.9 - PRODUCTION RATIO`).
- **Limitation**: Does **NOT** contain Section 3 activity flags (`PRODUCE`, `FORMULATION_COMPONENT`, etc.). Use Basic Plus ZIP (`us_2024.zip`) as primary!

### 1C. Secondary: EPA Envirofacts REST API (`https://data.epa.gov/efservice/...`)
Verified live table statuses (samples in `recon/samples/epa_*.json`):
- **LIVE (HTTP 200)**:
  - `tri_facility` (48 cols): `tri_facility_id`, `facility_name`, `pref_latitude`, `pref_longitude`, `epa_registry_id`, `standardized_parent_company`, `fac_closed_ind`.
  - `tri_reporting_form` (98 cols): `doc_ctrl_num`, `tri_facility_id`, `tri_chem_id` (**10-digit zero-padded**, e.g. `0007664393` for HF — 595 rows in 2024; 78,647 total forms in 2023), `reporting_year`, `max_amount_of_chem`, `production_ratio`, `cas_chem_name`. *(No Section 3 flags.)*
  - `tri_chem_info` (22 cols): maps `tri_chem_id` <-> `cas_registry_number` (`"50-00-0"`) <-> `chem_name` <-> `srs_id`.
  - `tri_form_r` (278 cols): releases/transfers + `primary_naics_code`, `naics_codes`. *(No Section 3 flags.)*
  - **`v_tri_form_r_ez` (568 cols)**: unified Form R view WITH all Section 3 flags (`produce`, `imported`, `used_processed`, `sale_distribution`, `byproduct`, `manufacture_impurity`, `reactant`, `formulation_component`, `article_component`, `repackaging`, `chem_processing_aid`, `manufacture_aid`, `ancillary` encoded `"1"`/`"0"`), `latitude`, `longitude`, `frs_id`, `primary_naics_code`, `cas_registry_number`, `max_amount_of_chem`. **CAVEAT**: Returned 0 rows for 2024 HF (`tri_chem_id/0007664393/reporting_year/2024`), indicating this materialized view lags behind Basic Plus `us_2024.zip`.
  - `mv_tri_basic_download` (122 cols), `tri_release_qty` (7 cols), `tri_transfer_qty` (16 cols), `tri_water_stream` (6 cols), `tri_source_reduct_method` (7 cols), `tri_facility_history` (45 cols).
- **HTTP 404 (Do NOT exist)**: `tri_form_r_schedule_1`, `tri_facility_naics`, `v_tri_facility`, `tri_basic_data_file`, `tri_activity`, `tri_form_a`.

---

## 2. US EPA ECHO API (`https://echodata.epa.gov/echo/...`)

- **Status**: **LIVE**, zero auth, zero CAPTCHA.
- **CRITICAL PARAMETER GOTCHA**: NAICS filter parameter is **`p_ncs`** (e.g. `p_ncs=325180`), **NOT** `p_naics`! Passing `p_naics` is silently ignored and triggers `ErrorMessage: "Rows Returned would be 350040. Queryset Limit would be exceeded"`.
- **Two-Step Paginated Workflow (Verified Live)**:
  1. **Query**: `GET https://echodata.epa.gov/echo/echo_rest_services.get_facilities?output=JSON&p_ncs=325180&p_st=LA&responseset=5`
     - Returned HTTP 200: `Results.QueryID = "335"`, `Results.QueryRows = "86"`.
  2. **Fetch Pages**: `GET https://echodata.epa.gov/echo/echo_rest_services.get_qid?output=JSON&qid=335&pageno=1&responseset=100`
     - Returned HTTP 200, **59 columns** per facility ([epa_echo_qid_la_325180.json](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/epa_echo_qid_la_325180.json)):
       - Cross-link keys: `RegistryID` (FRS ID = TRI `77. FRS FACILITY ID`), **`TRIIDs`** (direct TRI `TRIFID`, e.g. `70805LBMRLGULFS` for `ALBEMARLE CORP - PROCESS DEVELOPMENT CENTER`).
       - Classification: `FacNAICSCodes` (space-delimited), `CAANAICS`, `GHGFlag`.
       - Compliance & Enforcement: `FacComplianceStatus`, `CAAComplianceStatus`, `CWAComplianceStatus`, `RCRAComplianceStatus`, `FacSNCFlg` (`Y`/`N`), `FacQtrsWithNC`, `FacInspectionCount`, `FacFormalActionCount`, `FacTotalPenalties`, `CAA3yrComplQtrsHistory`, `CWA13qtrsComplHistory`.
  3. **Detailed Facility Report (DFR)** by FRS ID: `GET https://echodata.epa.gov/echo/dfr_rest_services.get_dfr?output=JSON&p_id=110000606602` — HTTP 200 ([epa_echo_dfr_sample.json](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/epa_echo_dfr_sample.json)).
- **Other ECHO services**: `air_rest_services.get_facilities` (200), `cwa_rest_services.get_facilities` (200); `tri_rest_services.get_facilities` is **HTTP 404**.

---

## 3. NIH PubChem PUG REST & PUG View (`https://pubchem.ncbi.nlm.nih.gov/rest/...`)

- **Status**: **LIVE**, zero auth, zero CAPTCHA ([pubchem_probe_result.json](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/pubchem_probe_result.json)).
- **Verified Endpoints**:
  - CAS -> CID: `GET /rest/pug/compound/name/{cas}/cids/JSON` (verified: HF `7664-39-3` -> `14917`, NMP `872-50-4` -> `13387`, SiHCl3 `10025-78-2` -> `24811`, MDI `101-68-8` -> `7570`, TPO `75980-60-8` -> `166480`).
  - Batch Properties (up to ~100 CIDs comma-separated): `GET /rest/pug/compound/cid/{cid1,cid2,...}/property/MolecularFormula,MolecularWeight,SMILES,ConnectivitySMILES,InChIKey,IUPACName/JSON`
    - **KEY SCHEMA GOTCHA**: Requesting `CanonicalSMILES` or `IsomericSMILES` returns JSON keys **`ConnectivitySMILES`** and **`SMILES`** — NOT `CanonicalSMILES`/`IsomericSMILES`!
  - Synonyms: `GET /rest/pug/compound/cid/{cid}/synonyms/JSON` (119 synonyms returned for HF).
  - GHS Safety: `GET /rest/pug_view/data/compound/{cid}/JSON?heading=GHS+Classification` — HTTP 200 ([pubchem_pug_view_ghs_hf.json](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/pubchem_pug_view_ghs_hf.json)).
  - **Industrial Synthesis Pathways (HIGH VALUE)**: `GET /rest/pug_view/data/compound/{cid}/JSON?heading=Methods+of+Manufacturing` — HTTP 200 ([pubchem_pug_view_mfg_hf.json](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/pubchem_pug_view_mfg_hf.json)). Returns peer-reviewed HSDB / Merck Index manufacturing descriptions WITH structured `Markup` links pointing directly to reactant PubChem CIDs (e.g., `CID-1118` Sulfuric acid + `CID-84512` Calcium fluoride -> `CID-14917` Hydrogen fluoride)!
- **Rate Limits**: Nominal max 5 req/s & 400 req/min, **actively dynamic**: `X-Throttling-Control` header returned `Service status: Black (180%)` during our probe. Always batch CID property lookups, pace to <=3 req/s, and pause when `X-Throttling-Control` reports `Red`/`Black` or HTTP 429/503.

---

## 4. Open Reaction Database (ORD) (`open-reaction-database/ord-data`)

- **Status**: **LIVE**, zero auth — **FORMAT MIGRATED FROM `.pb.gz` TO PARQUET ON HUGGING FACE CDN!**
- **Verified Live Facts** ([ord_probe_result.json](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/ord_probe_result.json)):
  - GitHub repo `open-reaction-database/ord-data` has **77 hex shards** under `data/` (`00`..`ff`), containing `ord_dataset-<uuid>.parquet` files stored via Git LFS whose `.lfsconfig` redirects all reads to Hugging Face: `https://huggingface.co/datasets/open-reaction-database/ord-data`.
  - Raw GitHub URLs (`raw.githubusercontent.com`) return **131-byte LFS pointers** — DO NOT parse raw GitHub URLs!
  - **Direct Zero-Auth Parquet Download URL**:
    `https://huggingface.co/datasets/open-reaction-database/ord-data/resolve/main/data/{shard}/ord_dataset-{uuid}.parquet`
    Verified live on `data/00/ord_dataset-00005539a1e04c809a9a78647bea649c.parquet` -> HTTP 200, 285,104 bytes, valid `PAR1` Parquet downloaded in 1.5s ([ord_dataset-00005539a1e04c809a9a78647bea649c.parquet](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/ord_dataset-00005539a1e04c809a9a78647bea649c.parquet)).
  - **Dataset Listing API**: `GET https://huggingface.co/api/datasets/open-reaction-database/ord-data` (HTTP 200, 101 siblings / tree listing).
  - **Parquet Schema** (verified from Thrift footer): 2 columns — `reaction_id` (`string`, e.g. `ord-ffcc436f225c440ca5c8c1a40df255a3`) and `reaction` (`binary`, serialized `ord_schema.proto.reaction_pb2.Reaction` protobuf message).
  - **Python Parsing Options**:
    - `ord-schema==0.10.2` on PyPI requires Python >=3.11, `pyarrow>=14`, `protobuf<7,>=4.22.3`, and heavy `rdkit>=2026.09.1` (note: downloading `pyarrow` 35 MB wheel timed out at default `UV_HTTP_TIMEOUT=30s` — set `UV_HTTP_TIMEOUT=180` if installing!).
    - Lighter alternative: install just `pyarrow` + `protobuf` (or compile `reaction.proto` from `https://raw.githubusercontent.com/open-reaction-database/ord-schema/main/ord_schema/proto/reaction.proto`) to read `reaction_id` + `Reaction` inputs/outcomes/SMILES/conditions without `rdkit`.
  - **Coverage Guidance**: ORD contains predominantly organic/pharmaceutical/USPTO coupling reactions (Buchwald-Hartwig, Suzuki, amide couplings, etc.). Pair real ORD Parquet reactions with PubChem `Methods of Manufacturing` + literature-cited industrial stoichiometry for semiconductor/battery/commodity inorganic chains (`SiO2 -> Si -> SiHCl3`, `CaF2 + H2SO4 -> HF`, `CDT -> Laurolactam -> PA-12`, `Aniline + Formaldehyde + Phosgene -> MDI`, `GBL + Methylamine -> NMP`).

---

## 5. EU ECHA CHEM, EEA E-PRTR, and Chemical Incident Feeds (CSB, eMARS, OSHA)

### 5A. EU ECHA CHEM — LIVE Public JSON API (Zero Auth, Zero CAPTCHA!)
Contrary to legacy ECHA documentation, the new **ECHA CHEM** platform exposes a clean, public, unauthenticated JSON API verified live across 3 critical chemicals:
1. **CAS Search**: `GET https://chem.echa.europa.eu/api-substance/v1/substance?searchText={CAS}&pageIndex=1&pageSize=5`
   - **GOTCHA**: `searchText` performs substring matching (`872-50-4` returned both `872-50-4` and `380872-50-4`). Always filter `item["substanceIndex"]["rmlCas"] == cas`!
2. **Substance Detail + REACH Tonnage Band**: `GET https://chem.echa.europa.eu/api-substance/v1/substance/{rmlId}`
   - Verified live outputs ([echa_chem_substance_detail.json](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/echa_chem_substance_detail.json)):
     - HF (`7664-39-3`) -> `rmlId: 100.028.759` -> **`tonnageBand: "100,000 - 1,000,000 tonnes"`**, `rmlEc: "231-634-8"`, `listParticipation: ["REACH REGISTERED"]`
     - NMP (`872-50-4`) -> `rmlId: 100.011.662` -> **`tonnageBand: "10,000 - 100,000 tonnes"`**, `rmlEc: "212-828-1"`
     - MDI (`101-68-8`) -> `rmlId: 100.002.697` -> **`tonnageBand: "100,000 - 1,000,000 tonnes"`**, `rmlEc: "202-966-0"`

### 5B. US CSB Chemical Incidents — LIVE (Structured Bulk XLSX + Investigation Pages)
- **Accidental Release Events Bulk Excel (BEST)**: `https://www.csb.gov/assets/1/6/copy_of_accidental_release_events_2026-09-01.xlsx` (follow 302 redirect; 61 KB; **677 real US chemical release events from 2020 through 2026-09-01**, parseable with stdlib `zipfile` + `xml.etree.ElementTree`, sample at [csb_accidental_releases_2026-09-01.xlsx](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/csb_accidental_releases_2026-09-01.xlsx)).
  - Columns: `Number`, `Incident Date` (Excel serial integer, epoch `1899-12-30`), `Company`, `City`, `State`, `Fatality`, `Serious Injury`, `Substantial Property Damage`, `Report`.
- **Active Investigations HTML**: `https://www.csb.gov/investigations/current-investigations/?Type=1` (HTTP 200, zero CAPTCHA; includes Nippon Dynawave, Catalyst Refiners, Woodland Pulp, Accurate Energetic Systems).
- **Completed Investigations HTML (paginated `?pg=N`)**: `https://www.csb.gov/investigations/completed-investigations/?Type=2` (HTTP 200, zero CAPTCHA; includes Shell Polymers Furnace Explosion, Bio-Lab Conyers Fire, US Steel Clairton, Givaudan, LyondellBasell La Porte, TPC Group).
- Note: `/rss/` returned HTTP 404.

### 5C. EU Seveso / eMARS — LIVE HTML/AngularJS
- `https://emars.jrc.ec.europa.eu/en/emars/content` & `/en/emars/accident/search` — HTTP 200, zero CAPTCHA/WAF.

### 5D. Blocked / Disrupted Endpoints (Honest Record — Zero Bypass)
- **US OSHA Severe Injury (`www.osha.gov/severeinjury*`)**: **HTTP 403 Forbidden** (CloudFront WAF `"Request blocked"`). Stopped immediately; use CSB Incident Reporting Rule XLSX + CSB Investigations instead.
- **EEA E-PRTR (`industry.eea.europa.eu`, `discomap.eea.europa.eu`)**: **HTTP 503 Service Temporarily Unavailable** (`"Temporary disruption to European Environment Agency online services"`). Use ECHA CHEM API + verified global/EU chokepoint complexes with explicit provenance; retry EEA only if service recovers in Gen 2/3.

---

## 6. NASA FIRMS VIIRS Orbital Thermal Feeds & Element84 Earth Search STAC

### 6A. NASA FIRMS Open NRT CSVs (No API Key Required)
- **CRITICAL LIVE WARNING**: **Suomi-NPP (`SUOMI_VIIRS_C2_*`) feeds are EMPTY (`0 data rows`, 112 bytes header-only, stale `Last-Modified: Thu, 12 Nov 2026 15:49:29 GMT`)!** Do **NOT** rely on Suomi-NPP!
- **LIVE & FRESH FEEDS** (all verified HTTP 200, `Last-Modified: Thu, 03 Dec 2026 21:40–21:45 GMT`):
  - **NOAA-20 (`J1`) Global 24h**: `https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_24h.csv` (81,663 rows, 6.77 MB)
  - **NOAA-21 (`J2`) Global 24h**: `https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-21-viirs-c2/csv/J2_VIIRS_C2_Global_24h.csv` (75,494 rows, 6.25 MB)
  - **NOAA-20 Global 7d**: `.../noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_7d.csv` (28.0 MB)
  - **NOAA-21 Global 7d**: `.../noaa-21-viirs-c2/csv/J2_VIIRS_C2_Global_7d.csv` (27.0 MB)
  - **Fast Regional 7d Feeds**:
    - `.../noaa-20-viirs-c2/csv/J1_VIIRS_C2_USA_contiguous_and_Hawaii_7d.csv` (7,670 rows, 648 KB)
    - `.../noaa-21-viirs-c2/csv/J2_VIIRS_C2_USA_contiguous_and_Hawaii_7d.csv` (7,484 rows, 633 KB)
    - `.../noaa-20-viirs-c2/csv/J1_VIIRS_C2_Europe_7d.csv` (1,406 rows, 116 KB)
  - **MODIS C6.1 Global 24h** (tertiary fallback): `https://firms.modaps.eosdis.nasa.gov/data/active_fire/modis-c6.1/csv/MODIS_C6_1_Global_24h.csv` (8,120 rows, 622 KB)
- **Exact CSV Header (13 cols)**: `latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,confidence,version,bright_ti5,frp,daynight`
  - Sample NOAA-20 row: `-4.03142,34.18366,329.37,0.73,0.76,2026-12-02,0005,N20,nominal,2.0NRT,281.57,3.67,N`
  - Note: `satellite` values are `N20` / `N21`; `confidence` is string (`low`, `nominal`, `high`); `daynight` is `D` or `N`.

### 6B. Element84 Earth Search STAC & NOAA EOG Nightfire
- **Element84 Earth Search STAC** (`https://earth-search.aws.element84.com/v1/collections`, `POST /v1/search`): **LIVE, ZERO AUTH**. Verified over Geismar, LA chemical corridor (`bbox: [-91.10, 30.18, -90.98, 30.25]`) -> 3,972 scenes across `sentinel-2-l2a` (latest S2C `2026-11-30`) & `landsat-c2-l2` (latest LC09 `2026-11-28`, includes thermal/cloud-cover metadata `eo:cloud_cover` for cloud-masking VIIRS false-dark alerts!).
- **NOAA EOG VIIRS Nightfire** (`eogdata.mines.edu/wwwdata/viirs_products/vnf/v30/`): **HTTP 401 Unauthorized** (requires EOG account/subscription — parked; use NASA FIRMS NOAA-20/21 VIIRS C2).

---

## 7. Sigstore Rekor Public Transparency Log (`https://rekor.sigstore.dev`)

- **Status**: **LIVE**, unauthenticated public read/write ([rekor_probe_result.json](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/rekor_probe_result.json), [rekor_hashedrekord_sample.json](file:///Users/a1-6/wish-singularity/expeditions/WISH-P08/recon/samples/rekor_hashedrekord_sample.json)).
- **Verified Live Endpoints**:
  - `GET https://rekor.sigstore.dev/api/v1/log` -> `treeID: 1193050959916656506`, `treeSize: 4,114,945,843`.
  - `GET https://rekor.sigstore.dev/api/v1/log/publicKey` -> PEM ECDSA P-256 public key.
  - `GET https://rekor.sigstore.dev/api/v1/log/entries?logIndex=4114945841` -> verified real `hashedrekord` v0.0.1 entry with `body`, `integratedTime`, `logID`, `logIndex`, `verification.{inclusionProof, signedEntryTimestamp}`.
  - `POST https://rekor.sigstore.dev/api/v1/log/entries` -> accepts `hashedrekord` `apiVersion: "0.0.1"` (`spec.data.hash.{algorithm:"sha256", value}` + `spec.signature.{content: base64(DER ECDSA-P256-SHA256), publicKey.content: base64(PEM SPKI)}`), returns `201 Created` (or `409 Conflict` if already logged).

---

## Actionable Handoff Checklist for `@systems-architect`

1. **EPA TRI Ingester**: Download `https://www.epa.gov/system/files/other-files/2025-11/us_2024.zip` (49.9 MB) directly; stream `US_1b_2024.txt` + `US_1a_2024.txt` (joined on col 78 `DOCUMENT CONTROL NUMBER`, `cp1252` decoded, matched by leading column number `92.`..`136.`). Filter out EPA category codes (`Nxxx`) via CAS validator and never mark `FORM TYPE == "A"` or consumer/blender NAICS (`334413`, `424690`, `325510`) as `synthesis_producer`.
2. **EPA ECHO Enricher**: Query `echo_rest_services.get_facilities?output=JSON&p_ncs={naics}&p_st={st}` -> `get_qid` and join to TRI facilities on `RegistryID` (`epa_frs_id`) / `TRIIDs` (`tri_facility_id`) for `echo_compliance_status`.
3. **PubChem + ECHA CHEM Molecule Enricher**: Batch CID lookups + properties (reading **`SMILES` / `ConnectivitySMILES`**), enrich `echa_tonnage_band` via `chem.echa.europa.eu/api-substance/v1/substance?searchText={cas}` (exact `rmlCas == cas` filter) -> `/api-substance/v1/substance/{rmlId}`, and pull HSDB manufacturing routes via PUG View `heading=Methods+of+Manufacturing`.
4. **ORD Reactions Ingester**: Pull real ORD Parquet datasets from `https://huggingface.co/datasets/open-reaction-database/ord-data/resolve/main/data/...` (NOT GitHub LFS pointers!), decode `reaction` protobuf bytes, and combine with PubChem/literature industrial stoichiometric routes.
5. **NASA FIRMS VIIRS Ingester**: **Switch default feeds to NOAA-20 (`J1`) + NOAA-21 (`J2`)** (`J1_VIIRS_C2_Global_24h.csv` / `_7d.csv` and `J2_VIIRS_C2_Global_24h.csv` / `_7d.csv`) — **drop or treat Suomi-NPP as empty/deprecated** until NASA resumes populating it! Optionally query Element84 STAC `eo:cloud_cover` to prevent cloud-cover false-dark alarms.
6. **US CSB Incident Ingester**: Parse `https://www.csb.gov/assets/1/6/copy_of_accidental_release_events_2026-09-01.xlsx` (677 events, stdlib `zipfile`+XML, Excel serial dates) + scrape `/investigations/current-investigations/?Type=1` & `/completed-investigations/?Type=2`.
7. **Transport Hygiene**: Enforce IPv4 (`local_address="0.0.0.0"`), HTTP/1.1 (`http2=False`), `follow_redirects=True`, and 3x backoff retries across every live ingester.
