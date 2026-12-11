# Green Auto India — CSV Schema Contract (Data Team Handoff)

This document locks the exact schema for all **11 CSV files** inside `green_auto_india/data/`.
Any updated or expanded CSV datasets (more Indian vehicle models, all 28 states + 8 UTs, refined primary Indian factors) that follow this contract can be dropped directly into `data/` and rebuilt with `python build_db.py` **without modifying a single line of Python code**.

> **STRICT BACKWARDS-COMPATIBILITY GUARANTEE (Team Split Ownership):**  
> Every newly supported auxiliary column (`bom.csv: component`, `vehicles.csv: nox_mg_per_km, pm25_mg_per_km`) is **STRICTLY OPTIONAL**. Drop-in CSVs following only the core required 11-CSV schema below pass `build_db.py`, `engine.py`, `analysis.py`, `validation.py`, and `app.py` cleanly with automatic safe fallback defaults.

---

## 1. Global Rules (Enforced Strictly by `build_db.py` & SQLite DDL)

1. **Open Data Only:** Redistribute strictly open/published sources (CEA, TIFAC, CEEW, ASI, ICCT, ITF, TERI, CPCB, MoS, MHI, SIAM, India GHG Program, CSIR-NEERI/UNEP, open GREET methodology, etc.). **Never copy rows from proprietary databases such as ecoinvent.**
2. **Common Provenance Columns:** Every CSV file **except `sources.csv`** MUST include all 8 common columns:
   - `value` — primary numeric quantity (`>= 0`, finite float)
   - `unit` — non-empty unit string (see table specs below)
   - `year` — integer reference/projection year (`1990` to `2050`)
   - `geography` — non-empty geography string (e.g., `India`, `Maharashtra`, `India-adapted`)
   - `source_id` — MUST exist in `sources.csv` (enforced by Python validator AND SQLite `FOREIGN KEY`)
   - `quality` — integer from **`1` to `5`** (enforced by SQLite `CHECK (quality BETWEEN 1 AND 5)`):
     - `5` = Highest quality (official measured Indian primary data, Monte Carlo `±5%` CV)
     - `4` = High-confidence Indian or closely adapted data (`±10%` CV)
     - `3` = Adapted secondary literature (`±20%` CV)
     - `2` = Low-confidence proxy / partial synthetic (`±35%` CV — **auto-flagged on dashboard**)
     - `1` = Synthetic placeholder (`±50%` CV — **auto-flagged on dashboard**)
   - `type` — one of `primary`, `adapted`, or `synthetic` (`synthetic` rows are **auto-flagged on dashboard**)
   - `notes` — clear human-readable explanation/assumptions (quote any field containing commas!)
3. **Zero Negative Numbers:** All numeric fields (`value`, `td_loss`, `recycling_credit_factor`, `kerb_mass_kg`, etc.) MUST be `>= 0`.
   - End-of-life avoided-burden credits are stored **non-negative** in `eol.csv` (`recycling_credit_factor >= 0`); `engine.py` applies the negative sign.
4. **No Battery Double-Counting (±5% Mass Balance Enforced at Build Time):** Traction battery pack mass MUST be **excluded** from `bom.csv`. The engine calculates battery production and mass solely from `vehicles.csv` (`battery_kwh`) and `battery.csv` (`value`, `pack_energy_density_wh_per_kg`), and **both `build_db.py` and `test_engine.py`** enforce `BOM_mass + estimated_battery_mass` within **±5.0%** of `kerb_mass_kg`.
5. **Relational SQLite Integrity:** `build_db.py` emits real SQLite DDL (`PRIMARY KEY`, `FOREIGN KEY`, `CHECK` constraints, `PRAGMA foreign_keys = ON`, `PRAGMA foreign_key_check`) and creates the unified `v_inventory_provenance` SQL view.

---

## 2. File-by-File Schema Specification

### 1. `sources.csv`
| Column | Type / Allowed Values | Notes |
|---|---|---|
| `source_id` | Unique non-empty string (PK) | Referenced by all other 10 CSVs |
| `full_citation` | Non-empty string | Complete bibliographic citation |
| `url` | Non-empty string | Verified official URL or local doc pointer (no placeholder GitHub URLs) |
| `publisher` | Non-empty string | Organization name |
| `year` | Integer `[1990, 2050]` | Publication year |
| `licence` | Non-empty string | e.g., `CC-BY-4.0`, `Public / Government of India Open Data` |

### 2. `materials.csv`
- **Primary `value`:** Cradle-to-gate emission factor (`kg CO2e/kg`).
- **Required columns:** `material_id` (PK), `material_name`, `category`, + 8 common columns.
- **Special convention:** Keep both `steel` (conventional Indian steel) and `green_steel` (low-carbon green steel aligned with MoS `G.S.R. 763(E)`) rows — `build_db.py` requires `green_steel` so `Params.green_steel_share` blends dynamically.

### 3. `processes.csv`
- **Primary `value`:** Manufacturing/assembly emission factor OR plant electricity consumption.
- **Required columns:** `process_id` (PK), `process_name`, `basis`, `applies_to_powertrain`, `applies_to_class`, + 8 common columns.
- **Allowed `basis`:** `per_kg_bom`, `per_vehicle`, `kwh_per_vehicle`, `kwh_per_kg_bom`.
- **Allowed `applies_to_powertrain`:** `all`, `ICE`, `EV`, `HEV`.
- **Allowed `applies_to_class`:** `all` or a `vehicle_class` present in `vehicles.csv` (FK-checked by `build_db.py`).

### 4. `battery.csv`
- **Primary `value`:** Traction battery pack cradle-to-gate emission factor (`kg CO2e/kWh`).
- **Required columns:** `battery_id` (PK), `chemistry`, `applies_to_class` (FK-checked vs `vehicles.vehicle_class` or `all`), `adapted_for_india` (`yes`/`no`), `pack_energy_density_wh_per_kg` (`> 0`), + 8 common columns.
- **Matching:** Engine selects row matching `vehicle_class` (fallback to `all` or first row).

### 5. `grid.csv`
- **Primary `value`:** Grid generation emission factor (`kg CO2/kWh`, CEA convention — direct CO₂ only).
- **Required columns:** `state` (PK), `scenario_type` (`national`, `state`, `projected`), `td_loss` (float in `[0, 1)`), + 8 common columns.
- **Delivered EF formula:** `delivered_ef = value / (1 - td_loss)`.
- **State naming:** Use standard Survey of India / Census state names (e.g., `Maharashtra`, `Tamil Nadu`, `Haryana`, `Andhra Pradesh`). `build_db.py` requires one row named `India Average` (currently CEA CO₂ Baseline v21.0 FY 2024–25: `0.710 kg CO2/kWh`). Note: state rows represent generation-mix sensitivities distinct from India's synchronous national compliance grid.

### 6. `fuels.csv`
- **Primary `value`:** Total Well-to-Wheel (WTW) fuel emission factor (`kg CO2e/L` for liquid fuels; `kg CO2e/kg` for CNG).
- **Required columns:** `fuel_id` (PK), `fuel_name`, `ttw_value` (`>= 0`, tailpipe), `wtt_value` (`>= 0`, upstream refining/extraction), + 8 common columns. `build_db.py` checks `|value - (ttw_value + wtt_value)| <= 0.02`.

### 7. `transport.csv`
- **Primary `value`:** Freight emission factor (`kg CO2e/tonne-km`).
- **Required columns:** `mode_id` (PK), `mode_name`, `stage_role` (`inbound_materials` or `outbound_vehicle`), `default_distance_km` (`>= 0`), `share` (`[0, 1]`), + 8 common columns.
- **Required shares rule:** Both `inbound_materials` and `outbound_vehicle` must be present, and modal `share` values within each `stage_role` MUST sum to `1.0` (`±1e-4`).

### 8. `vehicles.csv`
- **Primary `value`:** Certified fuel/electricity consumption (`> 0`; `L/100km` for liquid ICE/HEV, `kg/100km` for CNG, `kWh/100km` for EV).
- **Required columns:** `vehicle_id` (PK), `vehicle_name`, `vehicle_class`, `powertrain` (`ICE`, `EV`, or `HEV`), `fuel_id` (FK to `fuels.csv` for ICE/HEV; MUST be `"electricity"` for EV), `kerb_mass_kg` (`> 0`), `battery_kwh` (`== 0.0` for ICE; `> 0.0` for EV and HEV), `default_lifetime_km` (`> 0`), `real_world_factor` (`> 0`), + 8 common columns.
- **OPTIONAL columns (strictly backwards-compatible):**
  - `nox_mg_per_km` (`>= 0`, float) — BS-VI urban tailpipe NOx indicator (`0.0` for EVs). If omitted, View 1 hides the urban air-quality co-benefit panel gracefully.
  - `pm25_mg_per_km` (`>= 0`, float) — BS-VI urban tailpipe PM2.5 indicator (`0.0` for EVs). If omitted, View 1 hides the urban air-quality co-benefit panel gracefully.

### 9. `bom.csv`
- **Primary `value`:** Glider material mass in `kg` (`unit = kg`). **Exclude traction battery pack mass.**
- **Required columns:** `vehicle_id` (FK to `vehicles.csv`), `material_id` (FK to `materials.csv`), + 8 common columns.
- **Key rule:** `(vehicle_id, material_id)` pairs must be unique, and every vehicle in `vehicles.csv` must have at least one BOM row.
- **OPTIONAL column (strictly backwards-compatible):**
  - `component` (string, e.g., `Body-in-White`, `Chassis`, `Powertrain`, `Tyres & Rubber`, `Glazing`, `Electronics`, `Interior & Misc`) — powers the interactive Component-Level Breakdown chart in View 1. If omitted from drop-in CSVs, `build_db.py` and `engine.py` continue cleanly and View 1 gracefully hides the component breakdown panel.

### 10. `eol.csv`
- **Primary `value`:** Baseline Indian material recycling/recovery rate (fraction in `[0, 1]`, `unit = fraction`).
- **Required columns:** `material_id` (PK; FK to `materials.csv` OR `"battery_pack"`), `recycling_credit_factor` (`>= 0`, `kg CO2e/kg` recycled; applied negative in engine), + 8 common columns.

### 11. `benchmarks.csv`
- **Primary `value`:** Published reference figure from ICCT, TERI, or ITF India.
- **Required columns:** `benchmark_id` (PK), `metric`, `vehicle_id` (FK to `vehicles.csv`), `compare_vehicle_id` (FK to `vehicles.csv`; required for `ev_reduction_pct` and `break_even_km`, empty for single-vehicle metrics), `state` (FK to `grid.csv`), `lifetime_km` (`>= 0`), `metric_type` (`per_km_g_co2e`, `total_t_co2e`, `ev_reduction_pct`, or `break_even_km`), + 8 common columns.

---

## 3. How to Validate & Update Data (Workflow for Pushkar)

1. Edit any CSV file in `green_auto_india/data/` (UTF-8 and Excel UTF-8-with-BOM are both supported; optional columns can be omitted or included).
2. Run:
   ```bash
   python build_db.py
   ```
   - Stops immediately with exact CSV filename and row number on any negative value, missing `source_id`, invalid quality/type, unknown `applies_to_class`, or >±5% kerb-mass imbalance.
   - On success, prints cleanly separated **LCI inventory rows** vs. **validation benchmarks** for **Slide 3**.
   - You can also test candidate CSV files live without modifying `data/lca.db` inside **View 5 → Live CSV Ingestion & Quality Sandbox** (which runs schema/FK/mass-balance checks + IQR/MAD outlier auditing in memory).
3. Run:
   ```bash
   python validation.py
   pytest -v
   ```
   - Copy the printed **Static 2025 vs. Dynamic 15-Year Grid** validation table into **Slide 12** (never tune inputs to force a match; explain methodological gaps).
