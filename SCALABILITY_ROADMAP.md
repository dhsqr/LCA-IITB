# Green Auto India — Institutional Scalability Roadmap & Round 1 → Round 2 Evolution

**Team:** ENERGY SPARTANS (`TM-A555B9C660D`, Indian Institute of Petroleum and Energy, Visakhapatnam)  
**Event:** Techfest 2026–27 (IIT Bombay, MHI & ICAT) — Challenge 2: Green Auto India

---

## 1. Round 1 → Round 2 Evolution Walkthrough (Mandatory Finale Deliverable)

Per the official Techfest 2026–27 Round 2 briefing, the table below maps every commitment from our **Round 1 Concept & Roadmap (submitted 30 Oct 2026)** to what we built, verified, and upgraded for the Grand Finale:

| Round 1 Commitment (Oct 2026) | Round 2 Delivered Implementation | Technical Evolution & Rationale |
|---|---|---|
| **Open modular database (SQLite / CSV)** with row-level provenance & quality flags | 11 open CSVs → strict `build_db.py` validator → relational SQLite (`data/lca.db`) with `PRIMARY KEY`, `FOREIGN KEY`, `CHECK (quality BETWEEN 1 AND 5)`, `PRAGMA foreign_keys = ON`, and `v_inventory_provenance` SQL view (`120` LCI rows + `7` validation benchmarks across `22` open sources) | Added strict **±5% BOM + battery kerb-mass balance**, `applies_to_class` FK, and an interactive **Live CSV Ingestion & IQR/MAD Quality Auditor Sandbox** (View 5) so ICAT/OEM analysts can validate drop-in data live |
| **Compare ICE, Hybrid (HEV), and EV** across Indian cars & 2-wheelers | Unlocked **`HEV` powertrain** alongside `ICE` & `EV`; shipped **7 Indian vehicles** including same-segment Petrol Compact SUV (`petrol_suv_in`), Strong Hybrid SUV (`hev_car_in`), Compact EV (`ev_car_in`), Petrol Hatchback, Diesel SUV, and 2W Petrol/EV scooters + `e20_petrol` & `cng` fuel factors | Solved the 4W segment-parity gap and quantified the exact static-vs-dynamic grid pivot between Strong Hybrids and BEVs in India |
| **CEA current + future grids & state-wise sensitivity** | Updated national baseline to **CEA CO₂ Baseline v21.0 (FY 2024–25, `0.710 kg CO₂/kWh`)**, expanded to **18 Indian states** (incl. Haryana/ICAT Manesar & Andhra Pradesh/IIPE) + 2030/2040 projections + **Dynamic 15-Year Decarbonizing Grid mode** (`engine.py`) | Added explicit regulatory distinction between CEA synchronous national compliance grid vs. state generation-mix sensitivity, plus 100% Rooftop Solar (`0.045`) and custom grid overrides |
| **Python engine (custom or Brightway2)** with parameterized scenarios | Pure-Python ISO 14040/14044 `engine.py` + `analysis.py` (ZERO Streamlit imports, verified by AST test) with `Params` covering state, dynamic grid, green steel, battery size/replacements, **Local vs. Imported Battery EF**, EoL recycling, and real-world gap | Selected a zero-overhead custom pure-Python engine over Brightway2 so the entire app installs cleanly, runs 100% offline in milliseconds on Python 3.15, and stays auditable line-by-line by the jury |
| **Sensitivity, uncertainty & ICCT/TERI/ITF validation** | ±20% Sensitivity Tornado, vectorized `n=1000` Pedigree-score Monte Carlo, **Correlated CRN Pairwise `P(EV < ICE)` + Spearman Variance Attribution**, and side-by-side Static vs. Dynamic 15-Year Slide 12 validation (reporting `pp` for reduction benchmarks) | Upgraded independent MC to Common Random Numbers (CRN) so policymakers get decision-grade confidence probabilities (`P(EV < ICE)`) rather than overlapping error bars |
| **Simple web dashboard (Streamlit/Plotly) + offline reliability** | 100% offline **7-view Streamlit dashboard** (6 required spec views + **View 7: Policy & Target Studio**, plus standalone `METHODOLOGY.md`, `CASE_STUDY.md`, `SCALABILITY_ROADMAP.md`, and `PITCH_DECK_OUTLINE.md`) with zero external CDN/map tile calls | Added **Inverse Decarbonization Target Solver** (solving exact grid EF, MoS `G.S.R. 763(E)` Green Steel star tier, and Battery EF) and **PM E-DRIVE Carbon-Abatement ROI Allocator** (`₹/tCO₂e` & `tCO₂e/₹ Cr`) |
| **CSIR-NEERI / UNEP National LCA Database & GLAD alignment** | Built-in 1-click **GLAD / ILCD-aligned JSON-LD export** (`engine.export_glad_jsonld` & View 6) + deterministic UUIDs + Pedigree quality metadata | Demonstrated machine-readable interoperability ready for CSIR-NEERI National LCA Database and UNEP GLAD node ingestion |
| **Git version control & full Rule 6 disclosure** | Clean local Git repository in `green_auto_india/`, full `METHODOLOGY.md`, `CASE_STUDY.md`, `SCALABILITY_ROADMAP.md`, and 1-click Rule 6 CSV/Markdown export | Automated full pytest verification suite (`test_engine.py`) including backwards-compatible schema drop-in tests and Streamlit `AppTest` smoke checks |

---

## 2. Four-Pillar Institutional Adoption & Scalability Roadmap

### Phase 1 (Months 0–6): ICAT Manesar Homologation & Teardown Pilot
- **AIS-137 Integration:** Connect ICAT's existing tailpipe/chassis-dynamometer homologation workflows (AIS-137, MIDC, WLTC, real-world PEMS cycles) directly to `vehicles.csv` so OEMs submit standardized real-world consumption and optional NOx/PM2.5 measurements via our CSV ingestion validator.
- **OEM Component Teardown LCI:** Leverage the optional `component` column in `bom.csv` (`Body-in-White`, `Powertrain`, `Battery Pack`, `Electronics`, `Tyres & Rubber`, `Glazing`) to replace the `2–3.5%` synthetic electronics/fluids placeholders with anonymized primary Indian Tier-1 supplier teardown data (ACMA / SIAM).
- **Zero-Code Data Expansion:** Because `SCHEMA_CONTRACT.md` locks an extensible 11-CSV relational contract, expanding from 7 representative models to **200+ Indian passenger cars, 2Ws, 3Ws (L5), e-buses, and HDVs** across all **28 States + 8 UTs** requires **zero Python engine edits**.

### Phase 2 (Months 6–12): MHI Policy Integration (PM E-DRIVE & VAHAN)
- **Live VAHAN Fleet Coupling:** Join state-wise VAHAN vehicle registrations (`EV / HEV / ICE / CNG`) with `engine.lifecycle()` and `analysis.pm_edrive_abatement_analysis()` to compute real-time district/state carbon abatement (`Mt CO₂e`) per ₹ Crore disbursed under **PM E-DRIVE (`₹11,900 Cr` through March 2028)**.
- **PLI-ACC Battery Carbon Passport:** Couple our `battery_ef_override` module with India's proposed **Battery Pack Aadhaar System (BPAN)** and CPCB Battery Waste Management EPR Portal (`eprbattery.cpcb.gov.in`) to verify domestic gigafactory renewable-energy sourcing (`45` vs. `105 kg CO₂e/kWh`) and end-of-life hydrometallurgical recovery (`90%` FY27 EPR target).
- **MoS Green Steel Taxonomy Certification:** Integrate plant-level **NISST** star-rating certificates (`G.S.R. 763(E)`: 3-Star `<2.2`, 4-Star `<2.0`, 5-Star `<1.6 tCO₂e/tfs`) directly into OEM procurement BOMs to quantify verified Scope 3 steel reductions.

### Phase 3 (Months 12–24): National LCA Database (CSIR-NEERI / UNEP) & GLAD Node
- **Native GLAD / ILCD Node Publishing:** Upgrade our existing **GLAD / ILCD JSON-LD export** (View 6) into a RESTful read-only open LCI API node compliant with the **CSIR-NEERI & UNEP National LCA Database Roadmap**, allowing international tools (OpenLCA, Brightway2, SimaPro) to harvest India-specific automotive datasets while preserving national data sovereignty.
- **Multi-Impact Expansion (ReCiPe / EF 3.1):** Extend the modular `materials.csv` / `processes.csv` schema with optional columns for **Water Scarcity (AWARE)**, **Abiotic Mineral Resource Depletion (Li/Co/Ni/Cu)**, **Human Toxicity**, and **Land Use**, building directly on our backwards-compatible optional-column pattern (already proven with `component`, `nox_mg_per_km`, and `pm25_mg_per_km`).

### Phase 4 (Months 24+): OEM ESG, SEBI BRSR Core & EU CBAM Compliance
- **SEBI BRSR Core & Scope 3 Reporting:** Provide Indian OEMs and Tier-1/2 suppliers (ACMA members) with a standardized, zero-licence-fee Scope 3 Category 1 (Purchased Goods) & Category 11 (Use of Sold Products) calculator backed by CEA v21.0 and audited Pedigree uncertainty bounds.
- **EU CBAM Export Competitiveness:** Enable Indian automotive steel, aluminium, and component exporters to document verified Indian plant-specific carbon intensities (e.g., 5-Star Green Steel + RE-powered forging/casting) rather than facing punitive EU CBAM default emission penalties.

---

## 3. Technical Scalability Architecture Summary

| Dimension | Current Round 2 Prototype | Production National Platform (MHI / ICAT) |
|---|---|---|
| **Storage Layer** | 11 open CSVs → SQLite (`lca.db`) with PK/FK/CHECK DDL | PostgreSQL + PostGIS with row-level audit trail & versioned dataset releases |
| **Ingestion & QA** | `build_db.py` + Live CSV Sandbox + IQR/MAD outlier detector | Automated OEM/RVSF portal with CPCB EPR / NISST / CEA API sync + third-party ISO 14044 critical review |
| **Vehicle & Energy Scope** | 7 models (4W ICE/HEV/EV, 2W ICE/EV), 4 fuels (`petrol`, `diesel`, `e20_petrol`, `cng`), 18 states + 2030/2040 | Full Indian fleet (2W, 3W, 4W, e-Bus, LCV, HDV), PHEV, FCEV (green H₂), flex-fuel E85, all 28 States + 8 UTs + hourly marginal grid |
| **Interoperability** | Offline CSV + GLAD/ILCD JSON-LD download | Public CSIR-NEERI/GLAD API node + OpenLCA / Brightway2 connector |
| **Licensing & Governance** | 100% open-source Python + open public datasets | Open-governance public digital infrastructure hosted under MHI / ICAT / CSIR-NEERI |
