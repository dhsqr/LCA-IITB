# Green Auto India — Demonstration Case Study (Round 2 Deliverable)

**Team:** ENERGY SPARTANS (`TM-A555B9C660D`, IIPE Visakhapatnam)  
**Scope:** Indian Passenger Cars (Same-Segment Compact SUV ICE vs. Strong Hybrid HEV vs. BEV, plus Hatchback & Diesel) and Mass-Market Two-Wheelers (Petrol Scooter vs. Electric 2W) across **18 Indian States** and National Decarbonization Trajectories.

*Every numerical figure below is live-computed directly from `green_auto_india/data/lca.db` via `engine.py`, `analysis.py`, and `validation.py` (CEA CO₂ Baseline v21.0 FY 2024–25: `0.710 kg CO₂/kWh`).*

---

## 1. Executive Summary of Key Findings

1. **Same-Segment 4W Compact SUV Showdown (ICE vs. Strong Hybrid HEV vs. BEV):**
   - Against a same-segment **Petrol Compact SUV** (`35.33 t CO₂e`, `235.5 g/km`), a **35 kWh Compact BEV** already delivers **`-21.6%` (`7.64 t`) savings** (`40,247 km` break-even, `P(EV < ICE) = 90.3%`) even on India's static 2025 grid — widening to **`-39.3%` (`13.89 t`)** (`34,315 km` break-even, `P(EV < ICE) = 98.9%`) under India's **15-Year CEA NEP Dynamic Grid**.
   - **The Strong Hybrid (HEV) Pivot Point:** On a **frozen 2025 coal-heavy grid**, a **Strong Hybrid Compact SUV** (`23.95 t CO₂e`, `159.6 g/km`) outperforms a BEV (`27.68 t CO₂e`) by **`3.74 t CO₂e`**. However, once the **15-year CEA NEP grid decarbonization trajectory (`2025 → 2030 → 2040`)** is accounted for, the **BEV drops to `21.44 t CO₂e` (`142.9 g/km`) and decisively beats the Strong Hybrid by `2.51 t CO₂e` (`-10.5%`, break-even `100,816 km`, `P(EV < HEV) = 69.3%`)**. This quantifies why Strong Hybrids serve as a practical near-term bridge in coal-locked grids, while BEVs win over real 15-year operating lives as India executes its 500 GW non-fossil roadmap.
2. **Electric Two-Wheelers (E2W) Win in ALL 18 Indian States:**
   - Even in India's most coal-intensive state (**Jharkhand**, `0.940 kg CO₂/kWh`, `23%` T&D loss), an E2W (`3.2 kWh`) cuts lifecycle emissions by **`22.6%`** (`1.18 t CO₂e`, break-even **`11,088 km`**, `P(EV < ICE) = 83.2%`). On the national average grid, E2Ws cut GHG by **`41.7%`** (`6,486 km` break-even, `P(EV < ICE) = 99.7%`).
3. **PLI-ACC Domestic Gigafactory Policy Trap:**
   - Moving battery cell manufacturing from East Asia (`88 kg CO₂e/kWh`) to an **Indian gigafactory powered by current coal-heavy grid electricity (`105 kg CO₂e/kWh`)** *increases* EV lifecycle carbon (`27.68 → 28.28 t`) and pushes break-even back by **`+8,636 km`**. Pairing PLI-ACC gigafactories with **100% Renewable Power (`45 kg CO₂e/kWh`)** slashes EV build debt and cuts break-even vs. Petrol SUV in **more than half** (`40,247 → 18,402 km`).
4. **MHI PM E-DRIVE Fiscal Efficiency (`3.6×` Regional Spread):**
   - Under MHI's **PM E-DRIVE** e-2W subsidy (`₹5,000` cap, `₹2,767 Cr` e-2W outlay within the `₹11,900 Cr` revised scheme through March 2028), carbon abatement cost ranges from **`₹1,174/tCO₂e`** (`8,521 tCO₂e/₹ Cr`) in Himachal Pradesh to **`₹2,292/tCO₂e`** (`4,363 tCO₂e/₹ Cr`) nationally to **`₹4,240/tCO₂e`** (`2,358 tCO₂e/₹ Cr`) in Jharkhand — demonstrating why pairing subsidies with green charging maximizes taxpayer carbon ROI.

---

## 2. Full 7-Vehicle Lifecycle Comparison (`India Average` Grid)

| Vehicle Model | Powertrain | Lifetime (km) | Materials (t) | Mfg (t) | Battery (t) | Logistics (t) | Use Static (t) | EoL Credit (t) | **Static Total (t / g/km)** | **Dynamic 15-Yr (t / g/km)** |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Indian Petrol Hatchback (`petrol_car_in`) | ICE | 150,000 | 4.02 | 1.39 | 0.00 | 0.14 | 26.17 | -1.46 | **30.27 t** (`201.8 g/km`) | **30.27 t** (`201.8 g/km`) |
| Indian Petrol Compact SUV (`petrol_suv_in`) | ICE | 150,000 | 4.58 | 1.48 | 0.00 | 0.16 | 30.77 | -1.68 | **35.33 t** (`235.5 g/km`) | **35.33 t** (`235.5 g/km`) |
| Indian Strong Hybrid SUV (`hev_car_in`) | HEV | 150,000 | 5.17 | 1.52 | 0.13 | 0.18 | 18.84 | -1.89 | **23.95 t** (`159.6 g/km`) | **23.95 t** (`159.6 g/km`) |
| Indian Diesel Compact SUV (`diesel_car_in`) | ICE | 150,000 | 4.74 | 1.50 | 0.00 | 0.17 | 27.64 | -1.74 | **32.31 t** (`215.4 g/km`) | **32.31 t** (`215.4 g/km`) |
| Indian Electric Compact SUV (`ev_car_in`, 35 kWh) | EV | 150,000 | 4.36 | 1.38 | 3.08 | 0.18 | 20.44 | -1.76 | **27.68 t** (`184.5 g/km`) | **21.44 t** (`142.9 g/km`) |
| Indian Petrol 2W Scooter (`petrol_2w_in`) | ICE | 75,000 | 0.49 | 0.16 | 0.00 | 0.01 | 4.76 | -0.20 | **5.23 t** (`69.7 g/km`) | **5.23 t** (`69.7 g/km`) |
| Indian Electric 2W Scooter (`ev_2w_in`, 3.2 kWh) | EV | 75,000 | 0.41 | 0.15 | 0.29 | 0.02 | 2.35 | -0.18 | **3.04 t** (`40.6 g/km`) | **2.33 t** (`31.0 g/km`) |

*Urban Air-Quality Co-Benefit (Optional BS-VI Tailpipe Layer):* Over 150,000 km, `ev_car_in` avoids **`6.75 kg` urban tailpipe NOx** and **`525 g` PM2.5** vs. `petrol_suv_in` (and **`11.25 kg` NOx** / **`675 g` PM2.5** vs. `diesel_car_in`), delivering immediate urban public-health benefits regardless of grid coal share.

---

## 3. State-by-State Grid Sensitivity & Probabilistic Certainty (`P(EV < ICE)`)

### 3A. Same-Segment 4W Compact SUV (`ev_car_in` vs. `petrol_suv_in`)

| State / Grid Scenario | Gen EF (kg/kWh) | T&D Loss | Static EV Savings | Static Break-Even | Static `P(EV<ICE)` | Dynamic 15-Yr Savings | Dynamic Break-Even | Dynamic `P(EV<ICE)` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Himachal Pradesh** (Hydro) | 0.085 | 13% | **+25.75 t (+72.9%)** | 14,625 km | **100.0%** | **+26.45 t (+74.9%)** | 14,577 km | **100.0%** |
| **Karnataka** (High RE) | 0.420 | 14% | **+16.41 t (+46.5%)** | 21,770 km | **100.0%** | **+19.94 t (+56.4%)** | 21,088 km | **100.0%** |
| **Andhra Pradesh** (IIPE Home) | 0.690 | 14% | **+8.91 t (+25.2%)** | 35,846 km | **88.7%** | **+14.70 t (+41.6%)** | 31,712 km | **98.7%** |
| **India Average** (CEA v21.0) | 0.710 | 17% | **+7.64 t (+21.6%)** | 40,247 km | **90.3%** | **+13.89 t (+39.3%)** | 34,315 km | **98.9%** |
| **Maharashtra** (Industrial Hub) | 0.740 | 16% | **+7.03 t (+19.9%)** | 42,771 km | **86.2%** | **+13.44 t (+38.0%)** | 35,773 km | **98.3%** |
| **Haryana** (ICAT Manesar Home) | 0.780 | 16% | **+5.90 t (+16.7%)** | 48,439 km | **76.6%** | **+12.64 t (+35.8%)** | 38,755 km | **96.4%** |
| **Jharkhand** (Pit-Head Coal) | 0.940 | 23% | **-1.09 t (-3.1%)** | 259,269 km | **43.2%** | **+8.04 t (+22.8%)** | 65,141 km | **82.3%** |

*Key Takeaway:* Under a static grid, a compact EV SUV in Jharkhand fails to pay back within its 150,000 km lifetime (`259,269 km` break-even). Under India's 15-year CEA NEP decarbonizing trajectory, even Jharkhand flips to **`+8.04 t (+22.8%)`** net carbon savings (`65,141 km` break-even, `P(EV < ICE) = 82.3%`)!

### 3B. Mass-Market 2W Scooters (`ev_2w_in` vs. `petrol_2w_in`)

| State / Grid Scenario | EV Total (t) | Petrol 2W Total (t) | Net Savings | Break-Even Distance | `P(EV < ICE)` |
|---|---:|---:|---:|---:|---:|
| Himachal Pradesh | 0.97 t | 5.23 t | **+4.26 t (+81.5%)** | 3,486 km | **100.0%** |
| Karnataka | 2.04 t | 5.23 t | **+3.19 t (+61.0%)** | 4,578 km | **100.0%** |
| Andhra Pradesh (IIPE) | 2.90 t | 5.23 t | **+2.33 t (+44.5%)** | 6,117 km | **99.3%** |
| India Average (CEA v21.0) | 3.04 t | 5.23 t | **+2.18 t (+41.7%)** | 6,486 km | **99.7%** |
| Maharashtra | 3.11 t | 5.23 t | **+2.11 t (+40.4%)** | 6,680 km | **98.8%** |
| Haryana (ICAT Manesar) | 3.24 t | 5.23 t | **+1.98 t (+37.9%)** | 7,074 km | **96.8%** |
| Jharkhand | 4.05 t | 5.23 t | **+1.18 t (+22.6%)** | 11,088 km | **83.2%** |

---

## 4. Supply-Chain & Policy Decarbonization Levers (`ev_car_in`, India Average)

| Decarbonization Policy Lever | EV Lifecycle Total | Intensity | Break-Even vs. Petrol SUV | Key Policy Mechanism |
|---|---:|---:|---:|---|
| Baseline (Static 2025 Grid, East Asia Battery, Conv. Steel) | 27.68 t | 184.5 g/km | 40,247 km | Status quo |
| 100% 5-Star H₂-DRI Green Steel (`0.70 tCO₂e/tfs`) | 27.06 t | 180.4 g/km | 44,006 km* | MoS Taxonomy `G.S.R. 763(E)` (*cuts BOTH EV & SUV steel; SUV has more steel) |
| Indian Gigafactory — Current Coal Grid (`105 kg/kWh`) | 28.28 t | 188.5 g/km | 48,883 km | **Warning:** Unpaired PLI-ACC localization raises embodied carbon |
| Indian Gigafactory — 100% Renewable Power (`45 kg/kWh`) | 26.18 t | 174.5 g/km | **18,402 km** | **PLI-ACC + Mandatory 100% RE Open-Access PPA** |
| Dynamic 15-Year Grid (CEA NEP `2025 → 2040`) | 21.44 t | 142.9 g/km | **34,315 km** | 500 GW Non-Fossil Capacity & T&D Loss Reduction |
| 100% Rooftop Solar EV Charging (`0.045 kg CO₂/kWh`) | 8.54 t | 56.9 g/km | **14,109 km** | PM Surya Ghar + Solar Charging Carports |
| **Combined Deep-Decarbonization Stack** (Solar + 5-Star Steel + RE Batt) | **6.41 t** | **42.7 g/km** | **7,769 km** | **`-81.9%` lifecycle GHG cut vs. Petrol Compact SUV** |

---

## 5. MHI PM E-DRIVE Carbon Abatement Economics (e-2W Program)

Evaluating the PM E-DRIVE e-2W allocation (**₹2,767 Crore**, `₹5,000` subsidy cap per e-2W → ~5.53M funded vehicles within the revised **₹11,900 Crore** scheme through March 2028):

| State Tier | Representative State | Lifetime Savings / e-2W | Abatement Cost (`₹/tCO₂e`) | Abatement per `₹1 Cr` Subsidy | Potential Fleet Abatement (`Mt CO₂e`) |
|---|---|---:|---:|---:|---:|
| Cleanest Hydro | Himachal Pradesh | 4.26 t | **₹1,174 / t** | **8,521 t / ₹ Cr** | 23.58 Mt |
| High Renewable | Karnataka | 3.19 t | **₹1,568 / t** | **6,377 t / ₹ Cr** | 17.65 Mt |
| National Baseline | India Average (CEA v21.0) | 2.18 t | **₹2,292 / t** | **4,363 t / ₹ Cr** | 12.07 Mt |
| Auto Manufacturing Hub | Haryana (ICAT Manesar) | 1.98 t | **₹2,524 / t** | **3,962 t / ₹ Cr** | 10.96 Mt |
| Coal-Heavy Eastern Grid | Jharkhand | 1.18 t | **₹4,240 / t** | **2,358 t / ₹ Cr** | 6.53 Mt |

*Actionable MHI Insight:* Even in India's highest-coal state, e-2W incentives under PM E-DRIVE deliver carbon abatement at `₹4,240/tCO₂e` (~$50/tCO₂e) — cheaper than global carbon pricing benchmarks — while clean-grid states achieve `< ₹1,600/tCO₂e` (~$19/tCO₂e).

---

## 6. External Literature Validation Summary (Slide 12 — Zero Input Tuning)

| Published Benchmark | Our Static 2025 | Our Dynamic 15-Yr | Published | Static Gap | Dynamic Gap |
|---|---:|---:|---:|---:|---:|
| Petrol Car (ICCT India 2021) | `201.8 g/km` | `201.8 g/km` | `214.0 g/km` | `-5.7%` | `-5.7%` |
| BEV Car — India Grid (ICCT 2021) | `184.5 g/km` | `142.9 g/km` | `173.0 g/km` | `+6.7%` | `-17.4%` |
| BEV Car — 2030 Grid (ICCT 2021) | `151.0 g/km` | `123.9 g/km` | `135.0 g/km` | `+11.8%` | `-8.2%` |
| Petrol Car (TERI India 2021) | `201.8 g/km` | `201.8 g/km` | `208.0 g/km` | `-3.0%` | `-3.0%` |
| BEV vs. Petrol Car Reduction (TERI 2021) | `8.55%` | `29.17%` | `18.0%` | **`-9.5 pp`** | **`+11.2 pp`** |
| Petrol 2W (ITF India 2022) | `69.7 g/km` | `69.7 g/km` | `66.0 g/km` | `+5.6%` | `+5.6%` |
| Electric 2W (ICCT India 2023) | `40.6 g/km` | `31.0 g/km` | `43.0 g/km` | `-5.6%` | `-27.8%` |

Every static baseline benchmark falls within **`±3% to ±12%`** (and `TERI` reduction sits cleanly bracketed between our static 2025 `8.6%` and dynamic 15-year `29.2%` values), with transparent methodological explanations and zero parameter tuning.
