# Green Auto India — 13-Slide Finale Pitch Deck & 2.5-Min Demo Video Script

**Team:** ENERGY SPARTANS (`TM-A555B9C660D`, IIPE Visakhapatnam — Pushkar & Dhruv)  
**Event:** Techfest 2026–27 (IIT Bombay, MHI & ICAT) — Challenge 2: Green Auto India  
**Judging Rubric:** Technical & Analytical Robustness (25%) • Data Quality & Integration (20%) • Relevance & Practical Usability (20%) • Innovation (15%) • Scalability & Replicability (10%) • Presentation & Communication (10%)

> **Important:** Do **not** reuse Figures 1–5 from the Round 1 DOCX in your slides. Take crisp screenshots directly from your live local Streamlit dashboard (`streamlit run app.py`).

---

## Part 1: Slide-by-Slide Content & Exact Verified Numbers

### Slide 1 — Title & Mission
- **Title:** **Green Auto India:** An Open, India-Specific Automotive Life Cycle Assessment (LCA) Database, Engine & Policy Studio
- **Subtitle:** Moving India's EV & Mobility Policy Beyond Tailpipe Emissions (ISO 14040 / 14044 GWP100)
- **Team:** ENERGY SPARTANS (`TM-A555B9C660D`) • IIPE Visakhapatnam

### Slide 2 — The Problem: Why Global LCA Databases Mislead Indian Policy
- **Core gap:** Tailpipe-only metrics call EVs "zero-emission," while European/US LCA tools (**ecoinvent**, **GREET**) misrepresent 6 Indian realities:
  1. Coal-heavy grid (**CEA v21.0: `0.710 kg CO₂/kWh`**) + **`~17%`** T&D losses + wide state generation-mix spread (`0.085` HP vs `0.940` Jharkhand).
  2. Coal-intensive Indian steel (**`2.55 tCO₂e/t`** vs `~1.85` global) & captive-coal aluminium (`TIFAC`, `CEEW`).
  3. Imported Li-ion battery cells vs domestic **PLI-ACC** gigafactory grid risk.
  4. Real-world Indian traffic/AC consumption gap (**`1.18–1.25×`** over ARAI/MIDC lab tests, `ICCT`).
  5. Informal End-of-Life (ELV) dismantling + **MoEFCC ELV Rules 2025** (`8% → 13% → 18%` steel EPR) & **CPCB BWM 2022**.
  6. Mass-market **2-wheeler dominance** (~75% of Indian vehicle sales).

### Slide 3 — Database Snapshot & Architecture *(Copy Exact `python build_db.py` Counts)*
- **Architecture:** 11 open CSVs (`SCHEMA_CONTRACT.md`) → `build_db.py` strict validator + ±5% kerb-mass balance + Tukey/MAD outlier detector → Relational SQLite (`data/lca.db` with `PK/FK/CHECK`, `PRAGMA foreign_keys = ON`, `v_inventory_provenance` view).
- **Verified Counts:**
  - **LCI Inventory Rows (9 core tables):** **`120`** (`primary = 3`, `adapted = 98`, `synthetic = 19`)
  - **Validation Benchmarks (Slide 12):** **`7`** (**Total rows: `127`**)
  - **Materials & Processes:** **`16`** (`9` materials incl. `green_steel`, `7` manufacturing processes)
  - **Vehicles (`ICE / HEV / EV`):** **`7`** (5 cars/SUVs + 2 two-wheelers) across **`4`** fuels (`petrol`, `diesel`, `e20_petrol`, `cng`)
  - **Grid Scenarios:** **`21`** (`India Average` CEA v21.0 + **`18` Indian states** incl. Haryana/ICAT Manesar & Andhra Pradesh/IIPE + `2030` + `2040`)
  - **Open Sources (`sources.csv`):** **`22`** (**zero ecoinvent rows redistributed!**)
  - **Flagged (`synthetic` or `Q ≤ 2`):** **`20` LCI rows** (all visibly badged on dashboard)

### Slide 4 — ISO 14040/14044 Methodology, Boundaries & Data Quality
- **6 Explicit Lifecycle Stages:** `Materials (BOM, excl. battery)` + `Manufacturing (India Avg plant grid)` + `Battery (+ spaced replacements)` + `Logistics (incl. replacement freight)` + `Use Phase (WTW fuel / CEA grid ÷ (1 - T&D))` + `EoL (-avoided-burden credit)`.
- **Pedigree Quality-to-Uncertainty Mapping:** `Q5 (±5%)`, `Q4 (±10%)`, `Q3 (±20%)`, `Q2 (±35%, ⚠ Flagged)`, `Q1 (±50%, ⚠ Flagged)`.
- **Synthetic Data Materiality Audit:** All `synthetic`/`Q ≤ 2` build & freight rows represent only **`1.67%–3.51%`** of static baseline lifecycle GWP (`>96%` from published open sources!).
- **Grid Precision Note:** CEA `0.710 kg CO₂/kWh` = official synchronous national compliance grid; 18 state rows = regional generation-mix sensitivity lens.

### Slide 5 — Round 1 → Round 2 Evolution Walkthrough *(Mandatory per MIH PDF Page 7)*
*(Screenshot/table from `SCALABILITY_ROADMAP.md` Section 1)*
- **Added since Round 1:** Unlocked **`HEV`** powertrain & same-segment 4W SUV parity; upgraded to **CEA v21.0 (`0.710`)** + 18 states; added **Dynamic 15-Year CEA NEP Grid**; upgraded independent MC to **Correlated CRN `P(EV < ICE)` + Spearman variance attribution**; added **Inverse Decarbonization Target Solver**, **MHI PM E-DRIVE ROI Allocator**, **Live CSV Ingestion Sandbox**, and **GLAD/ILCD JSON-LD export**.

### Slide 6 — Live Finding #1: 4W Same-Segment Showdown & The Strong Hybrid Pivot
*(Insert View 1 screenshot showing Stacked Bars + CRN `P(EV < Ref)` cards)*
- **Petrol Compact SUV (`petrol_suv_in`):** **`35.33 t`** (`235.5 g/km`)
- **Strong Hybrid SUV (`hev_car_in`):** **`23.95 t`** (`159.6 g/km`)
- **BEV Compact SUV 35 kWh (`ev_car_in`):**
  - **Static 2025 Grid:** **`27.68 t`** (`184.5 g/km`) → beats Petrol SUV by **`-21.6%` (`P = 90.3%`)**, *trails* Strong Hybrid by `3.74 t`.
  - **Dynamic 15-Year CEA NEP Grid (`2025→2040`):** Drops to **`21.44 t`** (`142.9 g/km`) → beats Petrol SUV by **`-39.3%` (`P = 98.9%`)** AND **decisively beats Strong Hybrid by `-10.5%` (`2.51 t`, `P(EV < HEV) = 69.3%`)**!

### Slide 7 — Live Finding #2: Two-Wheelers Win in ALL 18 States
*(Insert View 3 State Rankings + View 4 Break-Even screenshot)*
- **E2W (`3.2 kWh`) vs Petrol Scooter:** **`3.04 t` (`40.6 g/km`) vs `5.23 t` (`69.7 g/km`)** nationally (`-41.7%`, **`6,486 km` break-even**, `P = 99.7%`).
- **Even in coal-heavy Jharkhand (`0.940`, 23% T&D):** E2W still cuts emissions **`-22.6%`** (`11,088 km` break-even, `P = 83.2%`).
- **Urban Air-Quality Co-Benefit:** 4W EVs also eliminate **`6.75 kg` NOx & `525 g` PM2.5** (vs Petrol SUV) and **`11.25 kg` NOx & `675 g` PM2.5** (vs Diesel SUV) in cities.

### Slide 8 — Supply-Chain Policy Levers (Scenario Lab & Break-Even)
*(Insert View 2 Tornado + View 4 Mid-Life Battery Step-Jump screenshot)*
- **PLI-ACC Battery Localization Warning:** Building cells in India on **current coal grid (`105 kg/kWh`)** *raises* EV lifecycle GWP (`27.68 → 28.28 t`) and delays break-even `+8,636 km`. Pairing PLI-ACC with **100% RE (`45 kg/kWh`)** slashes break-even vs Petrol SUV from `40,247` to **`18,402 km`**.
- **MoS Green Steel Taxonomy `G.S.R. 763(E)`:** 5-Star H₂-DRI (`0.70 tCO₂e/tfs`) + 100% Solar Charging + RE Battery cuts EV footprint to **`6.41 t` (`42.7 g/km`, `-81.9%` vs Petrol SUV, `7,769 km` break-even)**.

### Slide 9 — Policy & Optimization Studio (Innovation — 15%)
*(Insert View 7 screenshot)*
- **Inverse Decarbonization Target Solver:** Solves exact required Grid EF (`0.374 kg/kWh` to hit `120 g/km`), MoS Green Steel star tier, and Battery EF.
- **MHI PM E-DRIVE Carbon-Abatement ROI (`₹11,900 Cr` through Mar 2028, `₹5,000` e-2W cap):**
  - Cleanest Hydro (**Himachal Pradesh**): **`₹1,174 / tCO₂e`** (`8,521 t / ₹ Cr`)
  - National Baseline (**India Avg**): **`₹2,292 / tCO₂e`** (`4,363 t / ₹ Cr`)
  - Auto Hub (**Haryana / ICAT Manesar**): **`₹2,524 / tCO₂e`** (`3,962 t / ₹ Cr`)
  - Coal-Heavy (**Jharkhand**): **`₹4,240 / tCO₂e`** (`2,358 t / ₹ Cr`)

### Slide 10 — Live CSV Ingestion & Statistical Quality Auditor (Deliverable #2)
*(Insert View 5 Live CSV Sandbox screenshot)*
- Demonstrates zero-code drop-in extensibility live: rejects bad/negative/unreferenced rows with exact CSV line numbers, runs **Tukey `3.0×IQR` + `MAD` outlier checks**, and simulates valid new vehicles/states in-memory.

### Slide 11 — Institutional Scalability Roadmap (Deliverable #7)
1. **ICAT Manesar:** AIS-137 / MIDC / PEMS homologation feed + Tier-1 component teardown BOM (`component` column).
2. **MHI (PM E-DRIVE & VAHAN):** State VAHAN fleet coupling + PLI-ACC Battery Aadhaar + NISST Green Steel certificates.
3. **CSIR-NEERI & UNEP GLAD:** Built-in 1-click **GLAD / ILCD JSON-LD export** (View 6) → National LCA Database node + ReCiPe multi-impact expansion.
4. **OEM ESG & Trade:** SEBI BRSR Core Scope 3 & EU CBAM export compliance.

### Slide 12 — Benchmark Validation Table *(Copy Exact `python validation.py` Output — Zero Input Tuning)*
| Published Benchmark | Static 2025 | Dynamic 15-Yr | Published | Static Gap | Dynamic Gap |
|---|---:|---:|---:|---:|---:|
| Petrol Car (ICCT India 2021) | `201.8 g/km` | `201.8 g/km` | `214.0 g/km` | `-5.7%` | `-5.7%` |
| BEV Car — India Grid (ICCT 2021) | `184.5 g/km` | `142.9 g/km` | `173.0 g/km` | `+6.7%` | `-17.4%` |
| BEV Car — 2030 Grid (ICCT 2021) | `151.0 g/km` | `123.9 g/km` | `135.0 g/km` | `+11.8%` | `-8.2%` |
| Petrol Car (TERI India 2021) | `201.8 g/km` | `201.8 g/km` | `208.0 g/km` | `-3.0%` | `-3.0%` |
| BEV vs. Petrol Reduction (TERI 2021) | `8.55%` | `29.17%` | `18.0%` | **`-9.5 pp`** | **`+11.2 pp`** |
| Petrol 2W (ITF India 2022) | `69.7 g/km` | `69.7 g/km` | `66.0 g/km` | `+5.6%` | `+5.6%` |
| Electric 2W (ICCT India 2023) | `40.6 g/km` | `31.0 g/km` | `43.0 g/km` | `-5.6%` | `-27.8%` |

### Slide 13 — Competition Rule 6 Disclosure & Open-Source Compliance
*(Copy from `README.md` Section 5 or View 6 `Rule 6 Disclosure` export)*
- **Runtime & Libraries:** Python `3.15.0`, SQLite, `pandas 3.1.2`, `numpy 2.5.5`, `plotly 7.2.0`, `streamlit 1.68.0`, `pytest 9.2.0` (`72/72` passing).
- **Open Data Only:** 22 open/published sources (`sources.csv`); **zero ecoinvent rows** redistributed.
- **AI Disclosure:** Google Gemini (Round 1 conceptual Figs. 1–5); Antigravity AI coding assistant (Round 2 Python/test scaffolding under team direction and full `pytest` verification).

---

## Part 2: 2.5-Minute Offline Backup Demo Video Script (Record with Wi-Fi OFF!)

1. **0:00–0:30 — View 1 (Vehicle Comparison):** Show `Petrol SUV` vs `Strong Hybrid` vs `EV SUV`. Point out the clean **Correlated Monte Carlo `P(EV < Ref)` cards** (`90.3%` vs Petrol SUV, `22.5%` vs HEV). Now click **`Dynamic 15-Year Grid (CEA NEP)`** → show EV drop to `21.44 t` and `P(EV < HEV)` flip to **`69.3%`**! Switch briefly to **Two-Wheelers** (`99.7%` win).
2. **0:30–1:00 — View 2 (Scenario Lab):** Toggle **Battery Manufacturing Supply Chain** from `Imported East Asia` → `Indian Gigafactory Coal (105)` (show carbon *rising*) → `Indian Gigafactory 100% RE (45)`. Slide **Green Steel Share** to `100%`. Point to the **±20% Tornado** and **Spearman Variance Drivers**.
3. **1:00–1:25 — View 3 & View 4 (State Rankings & Break-Even):** Switch EV to `2W` vs `4W` in View 3 (`All 18 states` green for 2W vs Jharkhand red for static 4W). In View 4, toggle **Battery Replacements = 1** to show the exact vertical mid-life step-jump at `75,000 km`.
4. **1:25–2:00 — View 5 (Data Explorer & Live CSV Sandbox):** Show `⚠ Synthetic / Q≤2` badges + **Slide 12 Validation Table** (`Static vs Dynamic`, zero input tuning). Click **`✗ Bad Row`** (instant red rejection) then **`✓ Valid Row`** (instant green validation + live preview).
5. **2:00–2:30 — View 7 & View 6 (Policy Studio & Exports):** In View 7, run the **Inverse Target Solver** (`120 g/km`) and show **PM E-DRIVE `₹/tCO₂e` ROI** (`₹1,174/t` HP → `₹4,240/t` Jharkhand). Finish in View 6 showing **1-click Slide 3, Slide 12, Rule 6, and GLAD JSON-LD exports**.
