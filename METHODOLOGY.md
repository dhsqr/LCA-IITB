# Green Auto India — Analytical Methodology Document (Round 2 Deliverable)

**Team:** ENERGY SPARTANS (`TM-A555B9C660D`, Indian Institute of Petroleum and Energy, Visakhapatnam)  
**Event:** Techfest 2026–27 (IIT Bombay, MHI & ICAT) — EV Infra & Green Mobility AI Challenge (Challenge 2: Green Auto India)  
**Standard Alignment:** ISO 14040:2006 & ISO 14044:2006 (Process-Based Cradle-to-Grave Automotive LCA)

---

## 1. Goal, Scope & Functional Unit

- **Goal:** Provide an open, transparent, 100% offline India-specific automotive Life Cycle Assessment (LCA) database and calculation framework enabling the Ministry of Heavy Industries (MHI), International Centre for Automotive Technology (ICAT), OEMs, researchers, and policymakers to evaluate passenger cars (ICE, Strong Hybrid HEV, BEV) and two-wheelers (ICE, E2W) under real Indian supply chains, electricity grids, driving conditions, and end-of-life (EoL) pathways.
- **Functional Unit (Dual Reporting):**
  1. **Whole-Vehicle Lifecycle:** One representative Indian vehicle operated over its default lifetime (`150,000 km` for 4W passenger cars/SUVs; `75,000 km` for 2W scooters), reported in `t CO₂e`.
  2. **Distance-Normalized Intensity:** One vehicle-kilometre driven, reported in `g CO₂e/km` (enabling apples-to-apples comparison across heterogeneous vehicle lifetimes).
- **Primary Impact Category:** Climate Change — Global Warming Potential over a 100-year horizon (**GWP100**, `kg CO₂e`).
- **Co-Benefit Impact Category (Optional Auxiliary Layer):** Urban tailpipe air-quality emissions (**BS-VI NOx** in `mg/km` & lifetime `kg`, and **PM2.5** in `mg/km` & lifetime `g`), quantifying urban public-health co-benefits of zero-tailpipe EVs even in coal-intensive grid states.

---

## 2. System Boundaries (ISO 14040/14044 Cradle-to-Grave)

The engine models six explicit lifecycle stages summed strictly to net cradle-to-grave emissions:

$$E_{\text{total}} = E_{\text{materials}} + E_{\text{mfg}} + E_{\text{battery}} + E_{\text{logistics}} + E_{\text{use}} + E_{\text{eol}}$$

### Stage 1: Glider Materials ($E_{\text{materials}}$)
- Cradle-to-gate production of glider Bill of Materials (BOM): Indian steel, aluminium, copper, plastics/polymers, rubber/tyres, glazing, electronics, and non-structural fluids.
- **No Battery Double-Counting Rule:** Traction battery pack mass is strictly excluded from `bom.csv` and verified at database build time (`build_db.py`) via a **±5% kerb-mass balance check** ($\text{BOM}_{\text{kg}} + \text{Battery}_{\text{est,kg}}$ vs. `kerb_mass_kg`).
- **Green Steel Blending:** `params.green_steel_share` ($s_{\text{gs}} \in [0,1]$) linearly blends conventional Indian BF-BOF/coal-DRI steel (`2.55 kg CO₂e/kg`) with Ministry of Steel low-carbon green steel (`0.70 kg CO₂e/kg`, 5-Star H₂-DRI / RE-EAF pathway under Gazette Notification **G.S.R. 763(E)**, Dec 2024):

$$EF_{\text{steel,eff}} = (1 - s_{\text{gs}}) \cdot EF_{\text{steel}} + s_{\text{gs}} \cdot EF_{\text{green\_steel}}$$

$$E_{\text{materials}} = \sum_{m \in \text{BOM}} m_i \cdot EF_i$$

### Stage 2: Vehicle Manufacturing & Assembly ($E_{\text{mfg}}$)
- Covers casting, press-shop stamping, body-in-white welding, paint shop thermal/electric curing, and final assembly electricity (sourced from MoSPI Annual Survey of Industries & CEEW).
- **OEM Plant Hub Decoupling:** Final assembly plant electricity (`kwh_per_vehicle`, `kwh_per_kg_bom`) always uses the **India Average** delivered grid factor ($EF_{\text{India,gen}} / (1 - L_{\text{India,TD}})$) rather than the buyer's driving state, reflecting pan-India OEM factory hubs (Tamil Nadu, Maharashtra, Haryana, Gujarat).

### Stage 3: Traction Battery Pack Production & Replacements ($E_{\text{battery}}$)
- Applies to `EV` and `HEV` vehicles with `battery_kwh > 0`:

$$E_{\text{battery,init}} = C_{\text{kWh}} \cdot EF_{\text{batt}}, \qquad E_{\text{battery}} = E_{\text{battery,init}} \cdot (1 + r_{\text{repl}})$$

- Supports **Local vs. Imported Battery Manufacturing** scenarios via `Params.battery_ef_override` (Imported East Asia `88 / 92 kg CO₂e/kWh`, Indian Gigafactory on Current Grid `105 kg CO₂e/kWh`, Indian Gigafactory on 50% RE `72 kg CO₂e/kWh`, Indian Gigafactory on 100% RE `45 kg CO₂e/kWh`).
- Mid-life battery replacements ($r_{\text{repl}} \in \{0, 1, 2, 3, 4, 5\}$) apply strictly to EV traction packs; HEV small packs (`1.5 kWh`) remain fixed at `1x` pack life so EV scenario sliders never distort reference HEVs.

### Stage 4: Inbound & Outbound Logistics ($E_{\text{logistics}}$)
- Weighted Indian road, rail, and coastal freight (`kg CO₂e/tonne-km`, India GHG Program) across both inbound raw materials + battery packs (including replacement packs!) and outbound finished vehicle delivery:

$$M_{\text{in}} = \frac{M_{\text{BOM}} + (1 + r_{\text{repl}}) \cdot M_{\text{batt}}}{1000}, \qquad M_{\text{out}} = \frac{\max\left(0,\; M_{\text{kerb}} + \Delta M_{\text{batt}}\right)}{1000}$$

$$E_{\text{logistics}} = M_{\text{in}} \sum_{j \in \text{in}} s_j d_j EF_j + M_{\text{out}} \sum_{k \in \text{out}} s_k d_k EF_k$$

### Stage 5: Use Phase ($E_{\text{use}}$)
- Applies ICCT real-world consumption adjustment factors ($f_{\text{rw}}$, typically `1.18–1.25×` over ARAI/MIDC certified values):
  - **ICE & HEV:** Well-to-Wheel (WTW = TTW combustion + WTT extraction/refining) fuel factors (`petrol 2.86`, `diesel 3.24`, `e20_petrol 2.53 kg CO₂e/L`, `cng 3.20 kg CO₂e/kg`):
    $$E_{\text{use,fuel}} = \frac{D_{\text{life}}}{100} \cdot c_{100} \cdot f_{\text{rw}} \cdot EF_{\text{WTW}}$$
  - **EV (Static Mode, default):** State/national generation factor adjusted for Indian Transmission & Distribution (T&D) losses ($L_{\text{TD}}$):
    $$EF_{\text{delivered}} = \frac{EF_{\text{gen}}}{1 - L_{\text{TD}}}, \qquad E_{\text{use,EV}} = \frac{D_{\text{life}}}{100} \cdot c_{100} \cdot f_{\text{rw}} \cdot EF_{\text{delivered}}$$
  - **EV (Dynamic 15-Year Decarbonizing Grid Mode, `Params.dynamic_grid=True`):** Integrates annual delivered grid intensity across $T = 15$ operating years using piecewise-linear CEA National Electricity Plan knots (`2025: 0.710 / 17%` → `2030: 0.548 / 15%` → `2040: 0.340 / 13%`), evaluated at operating mid-years $t_k = y_{\text{start}} + k + 0.5$ ($k=0,\dots,14$). For state-level sensitivity runs, the state's starting `gen_ef` and `td_loss` scale proportionally along the CEA national decarbonization curve, preserving regional ordering.

### Stage 6: End-of-Life Avoided-Burden Recycling Credits ($E_{\text{eol}} \le 0$)
- Uses ISO 14044 system expansion (avoided-burden substitution). Positive `recycling_credit_factor` values stored in `eol.csv` are applied with a negative sign:

$$E_{\text{eol}} = -\sum_{m \in \text{BOM}} m_i \cdot r_i \cdot CF_i \;-\; (1 + r_{\text{repl}}) \cdot M_{\text{batt}} \cdot r_{\text{batt}} \cdot CF_{\text{batt}}$$

- When `green_steel_share > 0`, the steel recycling credit blends down proportionally (`1.50` → `0.35 kg CO₂e/kg`) to avoid double-crediting already low-carbon steel.
- **Regulatory Accuracy Note:** Baseline `eol.csv` steel recovery (`70%`) reflects India's combined informal + Registered Vehicle Scrapping Facility (RVSF) metal scrap ecosystem, explicitly distinguished from **MoEFCC Environment Protection (End-of-Life Vehicles) Rules, 2025** statutory OEM steel EPR targets (**8% FY25–30, 13% FY30–35, 18% FY35–36+** against a 20-year look-back baseline) and **CPCB Battery Waste Management Rules, 2022** (`G.S.R. 649(E)`).

---

## 3. Piecewise Carbon Break-Even & Analytical Solvers

### Exact Piecewise Break-Even Distance (`break_even_km`)
Evaluated from $x = 0$ initial build footprint $B_0 = E_{\text{materials}} + E_{\text{mfg}} + E_{\text{battery,init}} + E_{\text{logistics,init}}$ (excluding EoL credits), merging:
1. Piecewise-constant use-phase slopes across 15 annual segments when `dynamic_grid=True` (or 1 segment when static), and
2. Exact vertical step-jumps $+(E_{\text{battery,init}} + E_{\text{logistics,batt\_in}})$ (pack production plus inbound replacement freight) at evenly spaced distances $x_k = \frac{k}{r_{\text{repl}}+1} D_{\text{life}}$ ($k = 1,\dots,r_{\text{repl}}$), ensuring exact conservation so cumulative emissions at $x = D_{\text{life}}$ equal $E_{\text{total}} - E_{\text{eol}}$ to machine precision.

The solver walks backwards from the asymptotic tail $[t_{\text{last}}, +\infty)$ to return the **exact smallest permanent crossover distance** where $E_{\text{EV}}(x) \le E_{\text{Ref}}(x)$ for all $x \ge x^*$:
- Returns `0.0` if EV starts at or below the reference vehicle at `0 km` and remains lower permanently.
- Returns `None` if EV never permanently breaks even.

### Probabilistic Uncertainty: Correlated Monte Carlo (`P(EV < ICE)`) & Spearman Attribution
- **Pedigree Matrix Quality-to-CV Mapping (Stated Assumption):** Each inventory row carries a 1–5 data quality score reflecting Reliability, Completeness, Temporal, Geographical, and Technological representativeness:

| Quality Score | Pedigree Rubric Summary | Assumed Normal CV ($\pm\sigma/\mu$) | Dashboard Flag |
|---|---|---|---|
| **5** | Official measured Indian primary data (e.g., CEA v21.0 national EF) | **±5%** | Verified |
| **4** | High-confidence Indian / closely adapted multi-model or sector data | **±10%** | Verified |
| **3** | Adapted secondary Indian / peer-reviewed literature | **±20%** | Verified |
| **2** | Low-confidence proxy or partial synthetic placeholder | **±35%** | **⚠ Flagged** |
| **1** | Rough synthetic engineering estimate | **±50%** | **⚠ Flagged** |

- **Common Random Numbers (CRN):** `compare_monte_carlo()` shares stochastic draws for common materials, processes, assembly grid, driving grid, transport, and EoL factors between the EV and reference vehicle while drawing vehicle-specific BOM mass, fuel/energy consumption, and real-world factors independently. This eliminates artificial variance inflation and yields exact **Probability EV Beats Reference `P(EV < ICE/HEV)`**, 90% CI (`P5–P95`) on net savings, and **Spearman rank-correlation variance attribution** ($\rho_i^2 / \sum \rho_j^2$).

---

## 4. Critical Indian Grid Conventions & Explicit Limitations

1. **CEA Synchronous National Compliance Grid vs. State Generation-Mix Sensitivity:** India operates a single synchronous national power grid (`One Nation, One Grid`). For statutory Scope 2 / BRSR Core compliance, **CEA CO₂ Baseline Database v21.0 (FY 2024–25, `0.710 kg CO₂/kWh`)** is the official national factor. The 18 state rows in `grid.csv` represent **state generation-mix sensitivities** (derived from CEA state generation shares / ChemRxiv analysis) to illustrate regional policy priorities (e.g., solar/hydro-rich states vs. pit-head coal states) — NOT separate electrically isolated grids.
2. **CEA Direct CO₂ vs. Full Lifecycle CO₂e Footnote:** Official CEA grid factors report **direct combustion CO₂ only** (`kg CO₂/kWh`), excluding upstream coal mining methane ($\text{CH}_4$), power-plant $\text{N}_2\text{O}$, and plant construction (~5–8% additional $\text{CO}_2\text{e}$). This convention is documented explicitly in `grid.csv`, dashboard tooltips, and validation gap explanations.
3. **Explicit Boundary Exclusions & Limitations:**
   - **Routine Maintenance Cut-Off:** Tyre replacements, brake pads, engine oil changes, and lead-acid 12V starter batteries are excluded per ISO 14044 mass/impact cut-off (~1–3% of total 4W lifecycle GWP; EVs gain a slight additional advantage via regenerative braking and zero oil changes).
   - **EoL Dismantling / Shredding Energy:** Avoided-burden metal substitution credits are modeled, whereas direct RVSF shredding energy (~1–2% of build footprint) and landfill leachate are excluded.
   - **Other Midpoint Impact Categories:** Primary focus is GWP100 + BS-VI urban tailpipe NOx/PM2.5 co-benefit; water footprint, mineral resource depletion (Li/Co/Ni), and toxicity are scoped for Phase 2 expansion (`SCALABILITY_ROADMAP.md`).

---

## 5. Synthetic Data Materiality Register (Rule 5 Compliance)

Every synthetic (`type = synthetic`) or low-confidence (`quality <= 2`) input is explicitly tagged in the database, flagged visually on every dashboard view, and audited below for total lifecycle GWP materiality (`India Average`, Static 2025 baseline):

| Table | Synthetic / Q≤2 Item | Value & Source | Materiality Impact on Total Lifecycle GWP |
|---|---|---|---|
| `materials` & `bom` | `electronics` (`18.0 kg CO₂e/kg`, Q=2, synthetic) | `TEAM_ESTIMATE_2026` | `1.4%–3.2%` of total vehicle GWP (largest in HEV/EV due to inverter/BMS mass) |
| `materials` & `bom` | `fluids_misc` (`2.4 kg CO₂e/kg`, Q=2, synthetic) | `TEAM_ESTIMATE_2026` | `0.1%–0.3%` of total vehicle GWP |
| `transport` | `coastal_inbound` (`0.015 kg/t-km`, 10% share, Q=2, synthetic) | `TEAM_ESTIMATE_2026` | `< 0.1%` of total vehicle GWP |
| `eol` | `electronics` & `fluids_misc` EoL recovery (Q=2, synthetic) | `TEAM_ESTIMATE_2026` | `< 0.1%` of total vehicle GWP |
| `eol` | `battery_pack` recovery (`25%`, Q=2, adapted) | `CPCB_BWM_2022` | `~0.5%` of EV total GWP (nascent Indian Li-ion recycling; flagged honestly) |
| `grid` | `India Projected 2040` (`0.340 kg CO₂/kWh`, Q=2, synthetic) | `TEAM_ESTIMATE_2026` | Active ONLY in 2040 or Dynamic 15-Year Grid mode (visibly flagged when enabled) |

**Combined Static Baseline Synthetic Share (Build + Freight):**
- `petrol_suv_in`: **1.67%** (`588.5 kg` of `35,325.1 kg`)
- `ev_2w_in`: **1.78%** (`54.3 kg` of `3,044.0 kg`)
- `ev_car_in`: **2.37%** (`657.1 kg` of `27,680.8 kg`)
- `hev_car_in`: **3.51%** (`840.6 kg` of `23,945.4 kg`)

Because **> 96%** of lifecycle GWP comes from published non-synthetic Indian & peer-reviewed sources, core conclusions remain robust to synthetic placeholder assumptions.

---

## 6. Competition Rule 6 — Software, Libraries & AI Tool Disclosure

- **Open-Source Stack (Verified Local Offline Build):** Python `3.15.0`, SQLite (`sqlite3` stdlib), `pandas 3.1.2`, `numpy 2.5.5`, `plotly 7.2.0`, `streamlit 1.68.0`, `pytest 9.2.0`. Zero proprietary LCA database rows (zero ecoinvent redistribution).
- **AI Assistance Disclosure:**
  - *Round 1 Report Conceptual Figures (Figs. 1–5):* Google Gemini (illustrative architecture/conceptual diagrams only; zero fabricated numbers).
  - *Round 2 Code Prototyping & Documentation Assistance:* AI coding assistant (Antigravity) used under Energy Spartans team direction to scaffold Python modules, schema validators, analytics helpers, pytest suites, and documentation. All LCA equations, Indian open-source citations, regulatory thresholds (CEA v21.0, MoS G.S.R. 763(E), MoEFCC ELV Rules 2025, CPCB BWM 2022, MHI PM E-DRIVE), and numerical outputs were audited and verified via automated pytest and benchmark checks.
