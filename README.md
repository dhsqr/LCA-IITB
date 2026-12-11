# Green Auto India — Round 2 Automotive LCA Prototype

**Team ENERGY SPARTANS** (Team ID: `TM-A555B9C660D`, Indian Institute of Petroleum and Energy, Visakhapatnam)  
**Event:** Techfest 2026–27 (IIT Bombay, MHI & ICAT) — EV Infra & Green Mobility AI Challenge (Challenge 2: Green Auto India)

An open, transparent, **100% offline** India-specific automotive Life Cycle Assessment (LCA) relational database, pure-Python ISO 14040/14044 calculation engine, correlated probabilistic analytics & policy optimization studio, literature benchmark validator, and interactive Streamlit dashboard.

---

## 1. Official Round 2 Deliverables Checklist (MIH / ICAT Rulebook)

| # | Official Expected Deliverable | Location in Repository |
|---|---|---|
| 1 | Prototype India-specific automotive LCA database | `data/*.csv` (11 open CSVs, 120 LCI rows + 7 benchmarks, 22 open sources) → `data/lca.db` (SQLite with PK/FK/CHECK DDL + `v_inventory_provenance` view) |
| 2 | Database architecture & data-collection framework | `SCHEMA_CONTRACT.md`, `build_db.py`, and **View 5 → Live CSV Ingestion & IQR/MAD Quality Sandbox** |
| 3 | Environmental impact calculation engine | `engine.py` (ICE, HEV, EV; Static & Dynamic 15-Yr Grid; GLAD JSON-LD) + `analysis.py` (Tornado, Monte Carlo, CRN `P(EV < ICE)`, Inverse Target Solver, PM E-DRIVE ROI) — **ZERO Streamlit imports** |
| 4 | Web-based dashboard / visualisation platform | `app.py` (100% offline 8-view Streamlit dashboard, zero external CDN/tile dependencies) |
| 5 | Methodology document | `METHODOLOGY.md` (also rendered inside View 8) |
| 6 | Demonstration case study | `CASE_STUDY.md` (same-segment 4W SUV/HEV/EV + 2W across 18 states; also in View 8) |
| 7 | Scalability roadmap + Round 1 → Round 2 walkthrough | `SCALABILITY_ROADMAP.md` (ICAT, MHI, CSIR-NEERI/UNEP GLAD, OEM/BRSR/CBAM; also in View 8) |

---

## 2. Project Layout

```text
green_auto_india/
├── data/                     # 11 open CSV datasets (source of truth) + generated lca.db
│   ├── sources.csv           # 22 open/published bibliographic citations (zero ecoinvent)
│   ├── materials.csv         # Indian steel, MoS 5-Star green steel, Al, Cu, polymers, etc.
│   ├── processes.csv         # Casting, stamping, welding, painting, assembly (ASI/CEEW)
│   ├── battery.csv           # Li-ion pack cradle-to-gate EF & energy density (4W & 2W)
│   ├── grid.csv              # CEA v21.0 India Average (0.710) + 18 states + Projected 2030/2040
│   ├── fuels.csv             # BS-VI Petrol, Diesel, E20 Petrol & CNG (WTW = TTW + WTT)
│   ├── transport.csv         # Road, rail & coastal freight (inbound materials + outbound vehicle)
│   ├── vehicles.csv          # 7 Indian models (Hatchback, Petrol SUV, Strong Hybrid HEV, Diesel SUV, EV Car/SUV, Petrol 2W, EV 2W)
│   ├── bom.csv               # Glider BOMs (excludes battery) + optional `component` layer
│   ├── eol.csv               # Indian ELV (MoEFCC 2025) & CPCB BWM 2022 recycling credits
│   ├── benchmarks.csv        # 7 published ICCT, TERI & ITF India validation benchmarks
│   └── lca.db                # Generated SQLite database with PK/FK/CHECK DDL + provenance view
├── build_db.py               # Strict CSV validator, SQLite DDL builder, Slide 3 counts & live sandbox auditor
├── engine.py                 # Pure-Python LCA core (zero Streamlit imports) + GLAD/ILCD JSON-LD export
├── analysis.py               # Tornado, Monte Carlo, CRN P(EV<ICE), Spearman attribution, Target Solver & PM E-DRIVE ROI
├── validation.py             # Slide 12 Static 2025 vs. Dynamic 15-Year validation (reports pp for %)
├── app.py                    # 8-view 100% offline Streamlit dashboard (6 spec views + Policy Studio + Docs)
├── test_engine.py            # Comprehensive pytest suite (sanity, DDL/FK, HEV, dynamic grid, CRN, backwards-compat, AppTest)
├── METHODOLOGY.md            # Official Deliverable #5
├── CASE_STUDY.md             # Official Deliverable #6
├── SCALABILITY_ROADMAP.md    # Official Deliverable #7 (incl. Round 1 -> Round 2 Evolution table)
├── SCHEMA_CONTRACT.md        # Locked CSV schema contract with optional-column backwards compatibility
├── requirements.txt          # Python dependencies
└── README.md                 # Quickstart, architecture, sources & Rule 6 disclosure
```

---

## 3. Quickstart (100% Local Offline)

```bash
cd green_auto_india

# 1. Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Validate all 11 CSVs, build data/lca.db with SQLite DDL/FKs, and print Slide 3 counts
python build_db.py

# 4. Print Slide 12 Static 2025 vs. Dynamic 15-Year Grid benchmark validation table
python validation.py

# 5. Run the complete pytest suite
pytest -v

# 6. Launch the 100% offline interactive dashboard
streamlit run app.py
```

---

## 4. Dashboard Views (`app.py`)

1. **1. Vehicle comparison:** Stacked cradle-to-grave bars (`Total t CO₂e` or `Intensity g CO₂e/km`), toggleable Dynamic 15-Year Grid, P50-aligned Monte Carlo P5–P95 error bars, pairwise `P(EV < ICE)`, optional Component-Level Breakdown, and optional BS-VI Urban Air-Quality Co-Benefit (NOx / PM2.5).
2. **2. Scenario lab:** Live controls for all `Params` including State Grid / 100% Rooftop Solar / Custom Grid EF, **Local vs. Imported Battery Manufacturing** (`Imported East Asia` vs. `Indian Gigafactory Current Grid` vs. `Indian Gigafactory 100% RE`), Dynamic 15-Year Grid, MoS Green Steel share, Battery Replacements, EoL Recycling Rate, and Real-World Factor — plus ±20% Sensitivity Tornado, CRN `P(EV < ICE)` probability, and Spearman Variance Attribution.
3. **3. State map:** 100% offline 18-state ranking chart & automatic offline GeoJSON choropleth (with explicit dark-red `"Never Breaks Even"` rendering for `NaN` states and cross-class lifetime mismatch warnings).
4. **4. Break-even chart:** Cumulative CO₂e vs. distance driven with exact piecewise battery-replacement step-jumps and Dynamic 15-Year CEA NEP decarbonizing curve mode.
5. **5. Data explorer:** Searchable provenance table exposing secondary numeric audit columns (`td_loss`, `recycling_credit_factor`, `ttw_value`, `wtt_value`, `pack_energy_density_wh_per_kg`), Slide 12 Static vs. Dynamic benchmark validation, ±5% BOM Mass-Balance Audit, Open Sources Directory, and **Live CSV Ingestion & IQR/MAD Statistical Quality Sandbox**.
6. **6. Export:** 1-click CSV exports for all views/slides, **Competition Rule 6 Disclosure CSV & Markdown**, and **GLAD / ILCD-aligned JSON-LD** dataset export.
7. **7. Policy & Target Studio:** Analytical **Inverse Decarbonization Target Solver** (exact required Grid EF, MoS `G.S.R. 763(E)` Green Steel star tier, and Battery EF) + **MHI PM E-DRIVE Carbon-Abatement ROI Allocator** (`₹/tCO₂e` & `tCO₂e/₹ Cr` across states).
8. **8. Docs, Case Study & Roadmap:** Built-in offline reader for `METHODOLOGY.md`, `CASE_STUDY.md`, `SCALABILITY_ROADMAP.md`, Round 1 → Round 2 Evolution Walkthrough, and Competition Rule 6 Disclosures.

---

## 5. Competition Rule 6 — Software, Libraries & AI Tool Disclosure

### Open-Source Python Libraries & Runtime
| Component | Version (Verified Local Build) | Licence | Role |
|---|---|---|---|
| Python | 3.15.0 | PSF | Core runtime |
| SQLite (`sqlite3` stdlib) | Python built-in | Public Domain | Local offline relational LCA database (`data/lca.db`) with PK/FK/CHECK DDL & provenance view |
| `pandas` | 3.1.2 | BSD-3-Clause | CSV ingestion, schema validation, tabular analytics & exports |
| `numpy` | 2.5.5 | BSD-3-Clause | Vectorized Monte Carlo (`n = 1,000`), CRN `P(EV < ICE)`, Spearman attribution & IQR/MAD auditing |
| `plotly` | 7.2.0 | MIT | Interactive 100% offline charts (stacked bars, tornado, break-even, state rankings/choropleth) |
| `streamlit` | 1.68.0 | Apache-2.0 | 8-view local offline web dashboard |
| `pytest` | 9.2.0 | MIT | Automated sanity, DDL/FK, backwards-compatibility & Streamlit `AppTest` verification |

### Open Datasets & Zero Proprietary Redistribution
All 22 sources in `data/sources.csv` are open/published Indian government, think-tank, or peer-reviewed sources (CEA CO₂ Baseline v21.0 FY24–25, CEA NEP 2029–30, Ministry of Steel Green Steel Taxonomy `G.S.R. 763(E)`, MoEFCC ELV Rules 2025, CPCB Battery Waste Management Rules 2022, MHI PM E-DRIVE, TIFAC, CEEW, MoSPI ASI, SIAM/ARAI, ICCT, ITF/OECD, TERI, India GHG Program, CSIR-NEERI/UNEP, ANL open GREET methodology). **Zero rows from proprietary databases (such as ecoinvent) are redistributed.** Every synthetic or `quality <= 2` estimate is visibly flagged in the database and across every dashboard view (accounting for only `1.7%–3.5%` of static lifecycle GWP).

### AI Assistance Disclosure
- **Round 1 Conceptual Diagrams (Figures 1–5 in Round 1 submission):** Google Gemini (illustrative architecture/conceptual diagrams only; no fabricated results).
- **Round 2 Code Prototyping & Documentation Assistance:** AI coding assistant (Antigravity) used under Energy Spartans team supervision to scaffold Python modules, SQLite DDL/validators, analytical solvers, unit tests, and documentation. All LCA formulas, Indian policy citations, regulatory accuracy checks, and numerical results were audited and verified by Team Energy Spartans.
# LCA---india-specific
