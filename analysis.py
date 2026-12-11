"""Sensitivity analysis (tornado), Monte Carlo uncertainty, CRN pairwise P(EV < ICE),
inverse decarbonization target solver, and PM E-DRIVE carbon-abatement ROI analytics.

Pure Python + NumPy/Pandas module (ZERO Streamlit imports).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Optional

import numpy as np
import pandas as pd

import engine
from engine import Params

# Stated methodological assumption (Code Spec Section 5):
# Data quality score 5 (highest quality, primary Indian data) maps to ±5% CV
# down to score 1 (lowest quality / synthetic estimate) at ±50% CV.
QUALITY_CV_MAP: dict[int, float] = {
    5: 0.05,
    4: 0.10,
    3: 0.20,
    2: 0.35,
    1: 0.50,
}

QUALITY_DESCRIPTIONS: dict[int, str] = {
    5: "Primary Indian official/measured data (±5% CV)",
    4: "High-confidence Indian or closely adapted data (±10% CV)",
    3: "Adapted literature / secondary Indian estimate (±20% CV)",
    2: "Low-confidence proxy or partial synthetic estimate (±35% CV)",
    1: "Synthetic placeholder / rough engineering estimate (±50% CV)",
}

# Ministry of Steel Green Steel Taxonomy (Gazette Notification G.S.R. 763(E), Dec 2024)
GREEN_STEEL_TAXONOMY_TIERS: tuple[tuple[str, float], ...] = (
    ("Conventional BF-BOF / Coal DRI-EAF (No Star)", 2.55),
    ("3-Star Green Steel (< 2.2 tCO2e/tfs)", 2.15),
    ("4-Star Green Steel (< 2.0 tCO2e/tfs)", 1.95),
    ("5-Star Green Steel (< 1.6 tCO2e/tfs)", 1.55),
    ("5-Star H2-DRI / RE-EAF Deep Pathway", 0.70),
)

# Battery manufacturing supply-chain presets (kg CO2e/kWh pack cradle-to-gate)
BATTERY_SUPPLY_PRESETS: dict[str, Optional[float]] = {
    "Database Default (Imported East Asia: 88 / 92 kg/kWh)": None,
    "Indian Gigafactory — Current Grid (105 kg CO2e/kWh)": 105.0,
    "Indian Gigafactory — 50% RE (72 kg CO2e/kWh)": 72.0,
    "Indian Gigafactory — 100% RE (45 kg CO2e/kWh)": 45.0,
}


def quality_to_cv(quality: int) -> float:
    """Return coefficient of variation (relative std dev) for quality score 1..5."""
    q = int(quality)
    if q not in QUALITY_CV_MAP:
        raise ValueError(f"Quality score must be an integer in 1..5, got {quality!r}")
    return QUALITY_CV_MAP[q]


def _copy_db_with(
    db: dict[str, pd.DataFrame],
    table_name: str,
    modified_df: pd.DataFrame,
) -> dict[str, pd.DataFrame]:
    new_db = dict(db)
    new_db[table_name] = modified_df
    return new_db


def _scale_vehicle_pair(
    ev_id: str,
    ice_id: str,
    params_ev: Params,
    params_ice: Params,
    db: dict[str, pd.DataFrame],
) -> tuple[float, float, Optional[float]]:
    ev_res = engine.lifecycle(ev_id, params_ev, db)
    ice_res = engine.lifecycle(ice_id, params_ice, db)
    be_km = (
        engine.break_even_km(ev_id, ice_id, params_ev, db)
        if params_ev == params_ice
        else None
    )
    return ev_res["total"], ice_res["total"], be_km


def sensitivity(
    ev_id: str,
    ice_id: str,
    params: Optional[Params] = None,
    pct: float = 0.2,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> pd.DataFrame:
    """One-at-a-time ±pct sensitivity analysis returning a tornado-ready DataFrame.

    Measures impact on **EV Lifecycle Carbon Advantage** (``ICE/HEV total - EV total``
    in kg CO2e, where positive means EV has lower lifecycle emissions than the
    reference vehicle). Isolates use-phase Grid T&D Loss from OEM assembly grid
    and perturbs the active blended steel EF when ``green_steel_share > 0``.
    """
    if pct <= 0.0 or pct >= 1.0:
        raise ValueError(f"pct must be in (0, 1), got {pct}")

    data = engine.load_db() if db is None else db
    base_params = Params() if params is None else params
    ev_row = engine.get_vehicle_row(ev_id, data)
    ice_row = engine.get_vehicle_row(ice_id, data)
    grid_row = engine.get_grid_row(base_params.state, data)

    ev_base = engine.lifecycle(ev_id, base_params, data)["total"]
    ice_base = engine.lifecycle(ice_id, base_params, data)["total"]
    adv_base = ice_base - ev_base
    be_base = engine.break_even_km(ev_id, ice_id, base_params, data)

    lo_mult = 1.0 - pct
    hi_mult = 1.0 + pct

    records: list[dict[str, object]] = []

    def _record(
        label: str,
        ev_lo: float,
        ice_lo: float,
        be_lo: Optional[float],
        ev_hi: float,
        ice_hi: float,
        be_hi: Optional[float],
    ) -> None:
        adv_lo = ice_lo - ev_lo
        adv_hi = ice_hi - ev_hi
        delta_lo = adv_lo - adv_base
        delta_hi = adv_hi - adv_base
        swing = abs(adv_hi - adv_lo)
        records.append(
            {
                "parameter": label,
                "pct_variation": pct * 100.0,
                "base_advantage_kg": adv_base,
                "low_advantage_kg": adv_lo,
                "high_advantage_kg": adv_hi,
                "delta_low_kg": delta_lo,
                "delta_high_kg": delta_hi,
                "delta_low_t_co2e": delta_lo / 1000.0,
                "delta_high_t_co2e": delta_hi / 1000.0,
                "swing_kg": swing,
                "swing_t_co2e": swing / 1000.0,
                "ev_total_low_kg": ev_lo,
                "ev_total_high_kg": ev_hi,
                "ice_total_low_kg": ice_lo,
                "ice_total_high_kg": ice_hi,
                "break_even_base_km": be_base,
                "break_even_low_km": be_lo,
                "break_even_high_km": be_hi,
            }
        )

    # 1. Grid emission factor (kg CO2/kWh)
    # When grid_ef_override is None, perturb a virtual driving state so OEM assembly
    # electricity ('India Average') is never touched AND dynamic_grid=True still scales
    # the perturbed state trajectory proportionally along CEA NEP.
    if base_params.grid_ef_override is not None:
        base_grid_ef = float(base_params.grid_ef_override)
        p_lo = replace(base_params, grid_ef_override=max(0.0, base_grid_ef * lo_mult))
        p_hi = replace(base_params, grid_ef_override=max(0.0, base_grid_ef * hi_mult))
        _record(
            "Grid Emission Factor (kg CO2/kWh)",
            *_scale_vehicle_pair(ev_id, ice_id, p_lo, p_lo, data),
            *_scale_vehicle_pair(ev_id, ice_id, p_hi, p_hi, data),
        )
    else:
        base_grid_ef = float(grid_row["value"])
        virtual_ef_state = "__sens_use_grid_state__"
        ef_row_lo = grid_row.copy()
        ef_row_lo["state"] = virtual_ef_state
        ef_row_lo["value"] = max(0.0, base_grid_ef * lo_mult)
        ef_row_hi = grid_row.copy()
        ef_row_hi["state"] = virtual_ef_state
        ef_row_hi["value"] = max(0.0, base_grid_ef * hi_mult)
        grid_ef_lo = pd.concat([data["grid"], pd.DataFrame([ef_row_lo])], ignore_index=True)
        grid_ef_hi = pd.concat([data["grid"], pd.DataFrame([ef_row_hi])], ignore_index=True)
        p_ef = replace(base_params, state=virtual_ef_state)
        _record(
            "Grid Emission Factor (kg CO2/kWh)",
            *_scale_vehicle_pair(
                ev_id, ice_id, p_ef, p_ef, _copy_db_with(data, "grid", grid_ef_lo)
            ),
            *_scale_vehicle_pair(
                ev_id, ice_id, p_ef, p_ef, _copy_db_with(data, "grid", grid_ef_hi)
            ),
        )

    # 2. Lifetime distance (km)
    if base_params.lifetime_km is not None:
        base_km = float(base_params.lifetime_km)
        p_lo = replace(base_params, lifetime_km=base_km * lo_mult)
        p_hi = replace(base_params, lifetime_km=base_km * hi_mult)
        _record(
            "Lifetime Distance (km)",
            *_scale_vehicle_pair(ev_id, ice_id, p_lo, p_lo, data),
            *_scale_vehicle_pair(ev_id, ice_id, p_hi, p_hi, data),
        )
    else:
        veh_lo = data["vehicles"].copy()
        veh_hi = data["vehicles"].copy()
        veh_lo["default_lifetime_km"] = (
            veh_lo["default_lifetime_km"].astype(float) * lo_mult
        )
        veh_hi["default_lifetime_km"] = (
            veh_hi["default_lifetime_km"].astype(float) * hi_mult
        )
        _record(
            "Lifetime Distance (km)",
            *_scale_vehicle_pair(
                ev_id, ice_id, base_params, base_params, _copy_db_with(data, "vehicles", veh_lo)
            ),
            *_scale_vehicle_pair(
                ev_id, ice_id, base_params, base_params, _copy_db_with(data, "vehicles", veh_hi)
            ),
        )

    # 3. Reference Fuel WTW Emission Factor (ICE or HEV)
    if str(ice_row["powertrain"]) in {"ICE", "HEV"}:
        fid = str(ice_row["fuel_id"])
        fuels_lo = data["fuels"].copy()
        fuels_lo.loc[fuels_lo["fuel_id"] == fid, "value"] = (
            fuels_lo.loc[fuels_lo["fuel_id"] == fid, "value"].astype(float) * lo_mult
        )
        fuels_hi = data["fuels"].copy()
        fuels_hi.loc[fuels_hi["fuel_id"] == fid, "value"] = (
            fuels_hi.loc[fuels_hi["fuel_id"] == fid, "value"].astype(float) * hi_mult
        )
        db_lo = _copy_db_with(data, "fuels", fuels_lo)
        db_hi = _copy_db_with(data, "fuels", fuels_hi)
        ref_pt = str(ice_row["powertrain"])
        _record(
            f"{ref_pt} Fuel WTW Factor ({fid})",
            *_scale_vehicle_pair(ev_id, ice_id, base_params, base_params, db_lo),
            *_scale_vehicle_pair(ev_id, ice_id, base_params, base_params, db_hi),
        )

    # 4. Real-world consumption adjustment factor (both vehicles)
    if base_params.real_world_factor is not None:
        base_rwf = float(base_params.real_world_factor)
        p_lo = replace(base_params, real_world_factor=base_rwf * lo_mult)
        p_hi = replace(base_params, real_world_factor=base_rwf * hi_mult)
        _record(
            "Real-World Adjustment Factor",
            *_scale_vehicle_pair(ev_id, ice_id, p_lo, p_lo, data),
            *_scale_vehicle_pair(ev_id, ice_id, p_hi, p_hi, data),
        )
    else:
        veh_lo = data["vehicles"].copy()
        veh_hi = data["vehicles"].copy()
        veh_lo["real_world_factor"] = (
            veh_lo["real_world_factor"].astype(float) * lo_mult
        )
        veh_hi["real_world_factor"] = (
            veh_hi["real_world_factor"].astype(float) * hi_mult
        )
        _record(
            "Real-World Adjustment Factor",
            *_scale_vehicle_pair(
                ev_id, ice_id, base_params, base_params, _copy_db_with(data, "vehicles", veh_lo)
            ),
            *_scale_vehicle_pair(
                ev_id, ice_id, base_params, base_params, _copy_db_with(data, "vehicles", veh_hi)
            ),
        )

    # 5. EV Battery Pack Capacity (kWh) & 6. Battery Production EF (kg CO2e/kWh)
    ev_kwh = engine.effective_battery_kwh(ev_row, base_params)
    if str(ev_row["powertrain"]) == "EV" and ev_kwh > 0.0:
        p_lo = replace(base_params, battery_kwh=ev_kwh * lo_mult)
        p_hi = replace(base_params, battery_kwh=ev_kwh * hi_mult)
        _record(
            "Battery Pack Capacity (kWh)",
            *_scale_vehicle_pair(ev_id, ice_id, p_lo, p_lo, data),
            *_scale_vehicle_pair(ev_id, ice_id, p_hi, p_hi, data),
        )

    if ev_kwh > 0.0 or engine.effective_battery_kwh(ice_row, base_params) > 0.0:
        if base_params.battery_ef_override is not None:
            base_bef = float(base_params.battery_ef_override)
            p_lo = replace(base_params, battery_ef_override=max(0.0, base_bef * lo_mult))
            p_hi = replace(base_params, battery_ef_override=max(0.0, base_bef * hi_mult))
            _record(
                "Battery Production EF (kg CO2e/kWh)",
                *_scale_vehicle_pair(ev_id, ice_id, p_lo, p_lo, data),
                *_scale_vehicle_pair(ev_id, ice_id, p_hi, p_hi, data),
            )
        else:
            batt_lo = data["battery"].copy()
            batt_lo["value"] = batt_lo["value"].astype(float) * lo_mult
            batt_hi = data["battery"].copy()
            batt_hi["value"] = batt_hi["value"].astype(float) * hi_mult
            _record(
                "Battery Production EF (kg CO2e/kWh)",
                *_scale_vehicle_pair(
                    ev_id, ice_id, base_params, base_params, _copy_db_with(data, "battery", batt_lo)
                ),
                *_scale_vehicle_pair(
                    ev_id, ice_id, base_params, base_params, _copy_db_with(data, "battery", batt_hi)
                ),
            )

    # 7. Grid T&D Loss — strictly isolated to the use-phase driving state so
    # manufacturing plant electricity ('India Average') is NEVER perturbed on ICE/HEV.
    base_td = float(grid_row["td_loss"])
    virtual_state = "__sens_use_td_state__"
    td_row_lo = grid_row.copy()
    td_row_lo["state"] = virtual_state
    td_row_lo["td_loss"] = float(np.clip(base_td * lo_mult, 0.0, 0.95))
    td_row_hi = grid_row.copy()
    td_row_hi["state"] = virtual_state
    td_row_hi["td_loss"] = float(np.clip(base_td * hi_mult, 0.0, 0.95))
    grid_lo = pd.concat([data["grid"], pd.DataFrame([td_row_lo])], ignore_index=True)
    grid_hi = pd.concat([data["grid"], pd.DataFrame([td_row_hi])], ignore_index=True)
    p_td = replace(base_params, state=virtual_state)
    _record(
        "Grid T&D Loss (Use Phase)",
        *_scale_vehicle_pair(
            ev_id, ice_id, p_td, p_td, _copy_db_with(data, "grid", grid_lo)
        ),
        *_scale_vehicle_pair(
            ev_id, ice_id, p_td, p_td, _copy_db_with(data, "grid", grid_hi)
        ),
    )

    # 8. End-of-Life Recycling Rates
    if base_params.recycling_rate_override is not None:
        r_base = float(base_params.recycling_rate_override)
        p_lo = replace(
            base_params, recycling_rate_override=float(np.clip(r_base * lo_mult, 0.0, 1.0))
        )
        p_hi = replace(
            base_params, recycling_rate_override=float(np.clip(r_base * hi_mult, 0.0, 1.0))
        )
        _record(
            "EoL Recycling Rate",
            *_scale_vehicle_pair(ev_id, ice_id, p_lo, p_lo, data),
            *_scale_vehicle_pair(ev_id, ice_id, p_hi, p_hi, data),
        )
    else:
        eol_lo = data["eol"].copy()
        eol_hi = data["eol"].copy()
        eol_lo["value"] = np.clip(eol_lo["value"].astype(float) * lo_mult, 0.0, 1.0)
        eol_hi["value"] = np.clip(eol_hi["value"].astype(float) * hi_mult, 0.0, 1.0)
        _record(
            "EoL Recycling Rate",
            *_scale_vehicle_pair(
                ev_id, ice_id, base_params, base_params, _copy_db_with(data, "eol", eol_lo)
            ),
            *_scale_vehicle_pair(
                ev_id, ice_id, base_params, base_params, _copy_db_with(data, "eol", eol_hi)
            ),
        )

    # 9. Active Blended Steel Emission Factor (perturbs both steel & green_steel when share > 0)
    mat_ids = set(data["materials"]["material_id"].astype(str).tolist())
    if "steel" in mat_ids:
        mat_lo = data["materials"].copy()
        mat_hi = data["materials"].copy()
        target_mats = ["steel", "green_steel"] if base_params.green_steel_share > 0.0 else ["steel"]
        mask_m = mat_lo["material_id"].isin(target_mats)
        mat_lo.loc[mask_m, "value"] = mat_lo.loc[mask_m, "value"].astype(float) * lo_mult
        mat_hi.loc[mask_m, "value"] = mat_hi.loc[mask_m, "value"].astype(float) * hi_mult
        lbl_steel = (
            "Blended Steel Emission Factor (kg CO2e/kg)"
            if base_params.green_steel_share > 0.0
            else "Steel Emission Factor (kg CO2e/kg)"
        )
        _record(
            lbl_steel,
            *_scale_vehicle_pair(
                ev_id, ice_id, base_params, base_params, _copy_db_with(data, "materials", mat_lo)
            ),
            *_scale_vehicle_pair(
                ev_id, ice_id, base_params, base_params, _copy_db_with(data, "materials", mat_hi)
            ),
        )

    # 10. Aluminium Emission Factor
    if "aluminium" in mat_ids:
        al_lo = data["materials"].copy()
        al_hi = data["materials"].copy()
        al_lo.loc[al_lo["material_id"] == "aluminium", "value"] = (
            al_lo.loc[al_lo["material_id"] == "aluminium", "value"].astype(float) * lo_mult
        )
        al_hi.loc[al_hi["material_id"] == "aluminium", "value"] = (
            al_hi.loc[al_hi["material_id"] == "aluminium", "value"].astype(float) * hi_mult
        )
        _record(
            "Aluminium Emission Factor (kg CO2e/kg)",
            *_scale_vehicle_pair(
                ev_id, ice_id, base_params, base_params, _copy_db_with(data, "materials", al_lo)
            ),
            *_scale_vehicle_pair(
                ev_id, ice_id, base_params, base_params, _copy_db_with(data, "materials", al_hi)
            ),
        )

    # 11. Green Steel Share (when active > 0)
    if base_params.green_steel_share > 0.0:
        gss = float(base_params.green_steel_share)
        p_lo = replace(base_params, green_steel_share=float(np.clip(gss * lo_mult, 0.0, 1.0)))
        p_hi = replace(base_params, green_steel_share=float(np.clip(gss * hi_mult, 0.0, 1.0)))
        _record(
            "Green Steel Share",
            *_scale_vehicle_pair(ev_id, ice_id, p_lo, p_lo, data),
            *_scale_vehicle_pair(ev_id, ice_id, p_hi, p_hi, data),
        )

    df = pd.DataFrame(records)
    return df.sort_values("swing_kg", ascending=False).reset_index(drop=True)


def _sample_value(
    rng: np.random.Generator,
    mean: float,
    quality: int,
    n: int,
    *,
    low: float = 0.0,
    high: Optional[float] = None,
    zero_noise: bool = False,
) -> np.ndarray:
    if zero_noise or mean == 0.0:
        return np.full(n, float(mean), dtype=float)
    cv = quality_to_cv(quality)
    samples = rng.normal(loc=float(mean), scale=abs(float(mean)) * cv, size=n)
    if high is not None:
        return np.clip(samples, low, high)
    return np.maximum(samples, low)


def _interp_vec_knots(
    year: float, knots: list[tuple[float, np.ndarray]]
) -> np.ndarray:
    """Vectorized piecewise-linear interpolation across ``(year, array)`` knots."""
    if year <= knots[0][0]:
        return knots[0][1]
    if year >= knots[-1][0]:
        return knots[-1][1]
    for idx in range(len(knots) - 1):
        y0, v0 = knots[idx]
        y1, v1 = knots[idx + 1]
        if y0 <= year <= y1:
            if abs(y1 - y0) < 1e-12:
                return v1
            frac = (year - y0) / (y1 - y0)
            return v0 + frac * (v1 - v0)
    return knots[-1][1]


def _draw_shared_environment(
    rng: np.random.Generator,
    params: Params,
    data: dict[str, pd.DataFrame],
    n: int,
    zero_noise: bool,
) -> dict[str, Any]:
    """Draw shared Common Random Number (CRN) stochastic arrays across tables."""
    # 1. Materials
    mat_samples: dict[str, np.ndarray] = {}
    for _, row in data["materials"].iterrows():
        mid = str(row["material_id"])
        mat_samples[mid] = _sample_value(
            rng, float(row["value"]), int(row["quality"]), n, low=0.0, zero_noise=zero_noise
        )
    steel_ef_arr = mat_samples.get("steel")
    if steel_ef_arr is not None and "green_steel" in mat_samples:
        steel_ef_arr = (1.0 - params.green_steel_share) * steel_ef_arr + (
            params.green_steel_share * mat_samples["green_steel"]
        )

    # 2. Manufacturing grid ('India Average')
    mfg_grid_row = engine._get_manufacturing_grid_row(data)
    mfg_state_name = str(mfg_grid_row["state"])
    mfg_gen_arr = _sample_value(
        rng, float(mfg_grid_row["value"]), int(mfg_grid_row["quality"]), n, low=0.0, zero_noise=zero_noise
    )
    mfg_td_arr = _sample_value(
        rng, float(mfg_grid_row["td_loss"]), int(mfg_grid_row["quality"]), n, low=0.0, high=0.95, zero_noise=zero_noise
    )
    mfg_grid_ef_arr = mfg_gen_arr / (1.0 - mfg_td_arr)

    # 3. Processes
    proc_samples: dict[str, np.ndarray] = {}
    for _, row in data["processes"].iterrows():
        pid = str(row["process_id"])
        proc_samples[pid] = _sample_value(
            rng, float(row["value"]), int(row["quality"]), n, low=0.0, zero_noise=zero_noise
        )

    # 4. Battery EFs (keyed by battery_id; honours battery_ef_override if set)
    batt_samples: dict[str, np.ndarray] = {}
    for _, row in data["battery"].iterrows():
        bid = str(row["battery_id"])
        mean_bef = (
            float(params.battery_ef_override)
            if params.battery_ef_override is not None
            else float(row["value"])
        )
        batt_samples[bid] = _sample_value(
            rng, mean_bef, int(row["quality"]), n, low=0.0, zero_noise=zero_noise
        )

    # 5. Transport (inbound & outbound per tonne)
    inbound_per_t = np.zeros(n, dtype=float)
    outbound_per_t = np.zeros(n, dtype=float)
    for _, row in data["transport"].iterrows():
        ef_arr = _sample_value(
            rng, float(row["value"]), int(row["quality"]), n, low=0.0, zero_noise=zero_noise
        )
        term = float(row["share"]) * float(row["default_distance_km"]) * ef_arr
        if str(row["stage_role"]) == "inbound_materials":
            inbound_per_t += term
        else:
            outbound_per_t += term

    # 6. Driving state grid EF (aligned with mfg_grid draw when state == India Average & no override)
    grow = engine.get_grid_row(params.state, data)
    g_qual = int(grow["quality"])
    if str(grow["state"]) == mfg_state_name and params.grid_ef_override is None:
        use_gen_arr = mfg_gen_arr
        use_td_arr = mfg_td_arr
    else:
        base_gen = (
            float(params.grid_ef_override)
            if params.grid_ef_override is not None
            else float(grow["value"])
        )
        use_gen_arr = _sample_value(
            rng, base_gen, g_qual, n, low=0.0, zero_noise=zero_noise
        )
        if str(grow["state"]) == mfg_state_name:
            use_td_arr = mfg_td_arr
        else:
            use_td_arr = _sample_value(
                rng, float(grow["td_loss"]), g_qual, n, low=0.0, high=0.95, zero_noise=zero_noise
            )

    if params.dynamic_grid and params.grid_ef_override is None:
        # Sample projected national grid knots with their own Pedigree quality scores
        nat_y0 = float(mfg_grid_row["year"])
        knot_ef: dict[float, np.ndarray] = {nat_y0: mfg_gen_arr}
        knot_td: dict[float, np.ndarray] = {nat_y0: mfg_td_arr}
        proj_df = data["grid"][data["grid"]["scenario_type"].astype(str).str.lower() == "projected"]
        for _, prow in proj_df.iterrows():
            yr = float(prow["year"])
            pq = int(prow["quality"])
            if str(prow["state"]) == params.state and params.grid_ef_override is None:
                knot_ef[yr] = use_gen_arr
                knot_td[yr] = use_td_arr
            else:
                knot_ef[yr] = _sample_value(
                    rng, float(prow["value"]), pq, n, low=0.0, zero_noise=zero_noise
                )
                knot_td[yr] = _sample_value(
                    rng, float(prow["td_loss"]), pq, n, low=0.0, high=0.95, zero_noise=zero_noise
                )
        sorted_yrs = sorted(knot_ef.keys())
        ef_knots = [(y, knot_ef[y]) for y in sorted_yrs]
        td_knots = [(y, knot_td[y]) for y in sorted_yrs]

        scen_type = str(grow["scenario_type"]).lower()
        y_start = float(grow["year"]) if scen_type == "projected" else nat_y0
        ref_ef_start = _interp_vec_knots(y_start, ef_knots)
        ref_td_start = _interp_vec_knots(y_start, td_knots)

        deliv_sum = np.zeros(n, dtype=float)
        n_yrs = engine.DYNAMIC_GRID_HORIZON_YEARS
        for k in range(n_yrs):
            cal_y = y_start + k + 0.5
            ref_ef_k = _interp_vec_knots(cal_y, ef_knots)
            ref_td_k = _interp_vec_knots(cal_y, td_knots)
            ef_scale = np.where(ref_ef_start > 1e-12, ref_ef_k / np.maximum(ref_ef_start, 1e-12), 1.0)
            td_scale = np.where(ref_td_start > 1e-12, ref_td_k / np.maximum(ref_td_start, 1e-12), 1.0)
            gen_k = np.maximum(0.0, use_gen_arr * ef_scale)
            td_k = np.clip(use_td_arr * td_scale, 0.0, 0.95)
            deliv_sum += gen_k / (1.0 - td_k)
        use_delivered_grid_arr = deliv_sum / float(n_yrs)
    else:
        use_delivered_grid_arr = use_gen_arr / (1.0 - use_td_arr)

    # 7. Fuels
    fuel_samples: dict[str, np.ndarray] = {}
    for _, row in data["fuels"].iterrows():
        fid = str(row["fuel_id"])
        fuel_samples[fid] = _sample_value(
            rng, float(row["value"]), int(row["quality"]), n, low=0.0, zero_noise=zero_noise
        )

    # 8. EoL rates & credits
    eol_rates: dict[str, np.ndarray] = {}
    eol_credits: dict[str, np.ndarray] = {}
    for _, row in data["eol"].iterrows():
        mid = str(row["material_id"])
        e_qual = int(row["quality"])
        base_rate = (
            float(params.recycling_rate_override)
            if params.recycling_rate_override is not None
            else float(row["value"])
        )
        eol_rates[mid] = _sample_value(
            rng, base_rate, e_qual, n, low=0.0, high=1.0, zero_noise=zero_noise
        )
        eol_credits[mid] = _sample_value(
            rng, float(row["recycling_credit_factor"]), e_qual, n, low=0.0, zero_noise=zero_noise
        )
    if "steel" in eol_credits and "green_steel" in eol_credits and params.green_steel_share > 0.0:
        eol_credits["steel_blended"] = (
            (1.0 - params.green_steel_share) * eol_credits["steel"]
            + params.green_steel_share * eol_credits["green_steel"]
        )

    return {
        "mat_samples": mat_samples,
        "steel_ef_arr": steel_ef_arr,
        "mfg_grid_ef_arr": mfg_grid_ef_arr,
        "proc_samples": proc_samples,
        "batt_samples": batt_samples,
        "inbound_per_t": inbound_per_t,
        "outbound_per_t": outbound_per_t,
        "use_gen_arr": use_gen_arr,
        "use_td_arr": use_td_arr,
        "use_delivered_grid_arr": use_delivered_grid_arr,
        "fuel_samples": fuel_samples,
        "eol_rates": eol_rates,
        "eol_credits": eol_credits,
    }


def _simulate_single_vehicle(
    vehicle_id: str,
    params: Params,
    data: dict[str, pd.DataFrame],
    env: dict[str, Any],
    rng: np.random.Generator,
    n: int,
    zero_noise: bool,
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Simulate a single vehicle's lifecycle array using shared ``env`` draws."""
    vrow = engine.get_vehicle_row(vehicle_id, data)
    v_class = str(vrow["vehicle_class"])
    v_pt = str(vrow["powertrain"])
    km = engine.effective_lifetime_km(vrow, params)
    kwh = engine.effective_battery_kwh(vrow, params)
    repl = engine.effective_battery_replacements(vrow, params)

    mat_samples = env["mat_samples"]
    steel_ef_arr = env["steel_ef_arr"]

    # 1. Materials & BOM
    bom_sub = data["bom"][data["bom"]["vehicle_id"] == vehicle_id]
    bom_mass_samples: dict[str, np.ndarray] = {}
    materials_arr = np.zeros(n, dtype=float)
    total_bom_mass_arr = np.zeros(n, dtype=float)
    det_bom_mass_kg = float(bom_sub["value"].sum())

    for _, row in bom_sub.iterrows():
        mid = str(row["material_id"])
        mass_arr = _sample_value(
            rng, float(row["value"]), int(row["quality"]), n, low=0.0, zero_noise=zero_noise
        )
        bom_mass_samples[mid] = mass_arr
        total_bom_mass_arr += mass_arr
        ef_arr = (
            steel_ef_arr
            if (mid == "steel" and steel_ef_arr is not None)
            else mat_samples[mid]
        )
        materials_arr += mass_arr * ef_arr

    # 2. Manufacturing
    proc_df = data["processes"]
    proc_mask = proc_df["applies_to_powertrain"].isin(["all", v_pt]) & proc_df[
        "applies_to_class"
    ].isin(["all", v_class])
    manufacturing_arr = np.zeros(n, dtype=float)
    mfg_grid_ef_arr = env["mfg_grid_ef_arr"]
    for _, row in proc_df[proc_mask].iterrows():
        pid = str(row["process_id"])
        basis = str(row["basis"])
        val_arr = env["proc_samples"][pid]
        if basis == "per_kg_bom":
            manufacturing_arr += total_bom_mass_arr * val_arr
        elif basis == "per_vehicle":
            manufacturing_arr += val_arr
        elif basis == "kwh_per_vehicle":
            manufacturing_arr += val_arr * mfg_grid_ef_arr
        elif basis == "kwh_per_kg_bom":
            manufacturing_arr += total_bom_mass_arr * val_arr * mfg_grid_ef_arr
        else:  # pragma: no cover
            raise ValueError(f"Unsupported process basis: {basis!r}")

    # 3. Battery (EV & HEV)
    batt_ef_arr: Optional[np.ndarray] = None
    if kwh > 0.0:
        brow = engine.get_battery_row(v_class, data)
        bid = str(brow["battery_id"])
        batt_ef_arr = env["batt_samples"][bid]
        battery_arr = kwh * batt_ef_arr * (1 + repl)
    else:
        battery_arr = np.zeros(n, dtype=float)

    # 4. Logistics (includes (1 + repl) battery inbound mass & stochastic BOM outbound deviation)
    eff_batt_mass_kg = engine.estimate_battery_mass_kg(vehicle_id, params, data)
    default_batt_mass_kg = engine.estimate_battery_mass_kg(vehicle_id, Params(), data)
    inbound_tonnes_arr = (total_bom_mass_arr + (1 + repl) * eff_batt_mass_kg) / 1000.0
    effective_kerb_kg = max(
        0.0,
        float(vrow["kerb_mass_kg"]) + (eff_batt_mass_kg - default_batt_mass_kg),
    )
    outbound_tonnes_arr = (
        np.maximum(0.0, effective_kerb_kg + (total_bom_mass_arr - det_bom_mass_kg))
        / 1000.0
    )
    logistics_arr = (
        inbound_tonnes_arr * env["inbound_per_t"]
        + outbound_tonnes_arr * env["outbound_per_t"]
    )

    # 5. Use phase
    v_qual = int(vrow["quality"])
    cons_arr = _sample_value(
        rng, float(vrow["value"]), v_qual, n, low=0.0, zero_noise=zero_noise
    )
    rwf_base = engine.effective_real_world_factor(vrow, params)
    rwf_arr = _sample_value(
        rng,
        rwf_base,
        v_qual,
        n,
        low=min(0.5, rwf_base * 0.25),
        zero_noise=zero_noise,
    )
    energy_total_arr = (km / 100.0) * cons_arr * rwf_arr

    if v_pt == "EV":
        use_arr = energy_total_arr * env["use_delivered_grid_arr"]
    else:
        fid = str(vrow["fuel_id"])
        use_arr = energy_total_arr * env["fuel_samples"][fid]

    # 6. End-of-Life credits
    eol_rates = env["eol_rates"]
    eol_credits = env["eol_credits"]
    eol_arr = np.zeros(n, dtype=float)
    for mid, mass_arr in bom_mass_samples.items():
        if mid not in eol_rates:
            continue
        credit_arr = (
            eol_credits["steel_blended"]
            if (mid == "steel" and "steel_blended" in eol_credits)
            else eol_credits[mid]
        )
        eol_arr -= mass_arr * eol_rates[mid] * credit_arr

    if eff_batt_mass_kg > 0.0 and "battery_pack" in eol_rates:
        total_batt_mass = eff_batt_mass_kg * (1 + repl)
        eol_arr -= total_batt_mass * eol_rates["battery_pack"] * eol_credits["battery_pack"]

    totals = (
        materials_arr
        + manufacturing_arr
        + battery_arr
        + logistics_arr
        + use_arr
        + eol_arr
    )
    veh_draws: dict[str, np.ndarray] = {
        "consumption": cons_arr,
        "real_world_factor": rwf_arr,
        "bom_mass": total_bom_mass_arr,
    }
    if batt_ef_arr is not None:
        veh_draws["battery_ef"] = batt_ef_arr
    return totals, veh_draws


def monte_carlo(
    vehicle_id: str,
    params: Optional[Params] = None,
    n: int = 1000,
    db: Optional[dict[str, pd.DataFrame]] = None,
    *,
    seed: Optional[int] = 42,
    zero_noise: bool = False,
) -> dict[str, object]:
    """Run vectorized Monte Carlo LCA sampling using per-row quality scores.

    Each input parameter is sampled around its database value with a relative
    standard deviation (CV) given by ``QUALITY_CV_MAP`` (Q5: ±5% down to Q1: ±50%).
    Returns 5th, 50th, and 95th percentiles along with mean, std, and deterministic
    baseline.
    """
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) or int(n) < 1:
        raise ValueError(f"n must be an integer >= 1, got {n!r}")
    n = int(n)

    data = engine.load_db() if db is None else db
    p = Params() if params is None else params
    det = engine.lifecycle(vehicle_id, p, data)
    vrow = engine.get_vehicle_row(vehicle_id, data)
    km = engine.effective_lifetime_km(vrow, p)

    rng = np.random.default_rng(seed)
    env = _draw_shared_environment(rng, p, data, n, zero_noise)
    totals, _ = _simulate_single_vehicle(vehicle_id, p, data, env, rng, n, zero_noise)

    p5, p50, p95 = (float(x) for x in np.percentile(totals, [5, 50, 95]))
    return {
        "vehicle_id": vehicle_id,
        "state": p.state,
        "dynamic_grid": p.dynamic_grid,
        "n": int(n),
        "deterministic_total": float(det["total"]),
        "mean": float(np.mean(totals)),
        "std": float(np.std(totals)),
        "p5": p5,
        "p50": p50,
        "p95": p95,
        "p5_t_co2e": p5 / 1000.0,
        "p50_t_co2e": p50 / 1000.0,
        "p95_t_co2e": p95 / 1000.0,
        "per_km_p5_g": (p5 / km) * 1000.0,
        "per_km_p50_g": (p50 / km) * 1000.0,
        "per_km_p95_g": (p95 / km) * 1000.0,
        "quality_cv_map": dict(QUALITY_CV_MAP),
    }


def _spearman_corr(x: np.ndarray, y: np.ndarray) -> float:
    """Compute Spearman rank correlation in pure NumPy/Pandas (zero SciPy)."""
    if np.std(x) < 1e-12 or np.std(y) < 1e-12:
        return 0.0
    rx = pd.Series(x).rank(method="average").to_numpy(dtype=float)
    ry = pd.Series(y).rank(method="average").to_numpy(dtype=float)
    corr = float(np.corrcoef(rx, ry)[0, 1])
    return corr if np.isfinite(corr) else 0.0


def compare_monte_carlo(
    ev_id: str,
    ice_id: str,
    params: Optional[Params] = None,
    n: int = 1000,
    db: Optional[dict[str, pd.DataFrame]] = None,
    *,
    seed: Optional[int] = 42,
    zero_noise: bool = False,
) -> dict[str, object]:
    """Correlated pairwise Monte Carlo using Common Random Numbers (CRN).

    Computes **Probability EV Beats Reference Vehicle** ``P(EV < ICE/HEV)``,
    90% confidence interval (P5–P95) on net lifecycle carbon savings
    (``ICE/HEV - EV``), and Spearman rank-correlation variance attribution.
    """
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) or int(n) < 1:
        raise ValueError(f"n must be an integer >= 1, got {n!r}")
    n = int(n)

    data = engine.load_db() if db is None else db
    p = Params() if params is None else params
    ev_det = engine.lifecycle(ev_id, p, data)["total"]
    ice_det = engine.lifecycle(ice_id, p, data)["total"]
    savings_det = ice_det - ev_det

    ev_row = engine.get_vehicle_row(ev_id, data)
    ice_row = engine.get_vehicle_row(ice_id, data)

    rng = np.random.default_rng(seed)
    env = _draw_shared_environment(rng, p, data, n, zero_noise)
    ev_totals, ev_draws = _simulate_single_vehicle(ev_id, p, data, env, rng, n, zero_noise)
    ice_totals, ice_draws = _simulate_single_vehicle(ice_id, p, data, env, rng, n, zero_noise)

    savings_kg = ice_totals - ev_totals
    prob_ev_wins = float(np.mean(ev_totals < ice_totals))

    sp5, sp50, sp95 = (float(x) for x in np.percentile(savings_kg, [5, 50, 95]))
    ev_p5, ev_p50, ev_p95 = (float(x) for x in np.percentile(ev_totals, [5, 50, 95]))
    ice_p5, ice_p50, ice_p95 = (float(x) for x in np.percentile(ice_totals, [5, 50, 95]))

    # Spearman rank-correlation variance attribution on net savings (ICE - EV)
    candidate_drivers: dict[str, np.ndarray] = {
        "Delivered Grid Intensity (kg CO2/kWh)": env["use_delivered_grid_arr"],
        "Grid T&D Loss": env["use_td_arr"],
        f"{ev_row['vehicle_name']} Consumption": ev_draws["consumption"],
        f"{ev_row['vehicle_name']} Real-World Factor": ev_draws["real_world_factor"],
        f"{ice_row['vehicle_name']} Consumption": ice_draws["consumption"],
        f"{ice_row['vehicle_name']} Real-World Factor": ice_draws["real_world_factor"],
        "Steel Emission Factor (Blended)": env["steel_ef_arr"],
        "Aluminium Emission Factor": env["mat_samples"].get("aluminium", np.zeros(n)),
        "Inbound Freight Factor": env["inbound_per_t"],
    }
    if "battery_ef" in ev_draws:
        candidate_drivers["Battery Production EF (kg CO2e/kWh)"] = ev_draws["battery_ef"]
    if str(ice_row["powertrain"]) in {"ICE", "HEV"}:
        fid = str(ice_row["fuel_id"])
        candidate_drivers[f"Reference Fuel WTW Factor ({fid})"] = env["fuel_samples"][fid]
    if "battery_pack" in env["eol_rates"]:
        candidate_drivers["Battery Pack EoL Recycling Rate"] = env["eol_rates"]["battery_pack"]

    driver_rows: list[dict[str, object]] = []
    for label, arr in candidate_drivers.items():
        if arr is None:
            continue
        rho = _spearman_corr(arr, savings_kg)
        driver_rows.append(
            {
                "driver": label,
                "spearman_rho": round(rho, 4),
                "abs_spearman_rho": round(abs(rho), 4),
                "rho_sq": rho * rho,
                "direction": (
                    "Higher value increases EV savings"
                    if rho > 0.02
                    else (
                        "Higher value reduces EV savings"
                        if rho < -0.02
                        else "Negligible effect"
                    )
                ),
            }
        )
    drv_df = pd.DataFrame(driver_rows)
    total_rho_sq = float(drv_df["rho_sq"].sum()) if not drv_df.empty else 0.0
    if total_rho_sq > 1e-12:
        drv_df["variance_share_pct"] = (drv_df["rho_sq"] / total_rho_sq * 100.0).round(1)
    else:
        drv_df["variance_share_pct"] = 0.0
    drv_df = (
        drv_df.drop(columns=["rho_sq"])
        .sort_values("abs_spearman_rho", ascending=False)
        .reset_index(drop=True)
    )

    return {
        "ev_id": ev_id,
        "ice_id": ice_id,
        "state": p.state,
        "dynamic_grid": p.dynamic_grid,
        "n": int(n),
        "prob_ev_beats_ice": prob_ev_wins,
        "prob_ev_beats_ice_pct": prob_ev_wins * 100.0,
        "savings_det_kg": float(savings_det),
        "savings_mean_kg": float(np.mean(savings_kg)),
        "savings_std_kg": float(np.std(savings_kg)),
        "savings_p5_kg": sp5,
        "savings_p50_kg": sp50,
        "savings_p95_kg": sp95,
        "savings_det_t": float(savings_det) / 1000.0,
        "savings_mean_t": float(np.mean(savings_kg)) / 1000.0,
        "savings_p5_t": sp5 / 1000.0,
        "savings_p50_t": sp50 / 1000.0,
        "savings_p95_t": sp95 / 1000.0,
        "ev_p5_t": ev_p5 / 1000.0,
        "ev_p50_t": ev_p50 / 1000.0,
        "ev_p95_t": ev_p95 / 1000.0,
        "ice_p5_t": ice_p5 / 1000.0,
        "ice_p50_t": ice_p50 / 1000.0,
        "ice_p95_t": ice_p95 / 1000.0,
        "variance_drivers": drv_df,
        "quality_cv_map": dict(QUALITY_CV_MAP),
    }


def _classify_green_steel_star(required_steel_ef: float) -> str:
    """Map required steel EF (tCO2e/tfs) to MoS Green Steel Taxonomy G.S.R. 763(E)."""
    if required_steel_ef >= 2.20:
        return "Conventional Steel suffices (>= 2.2 tCO2e/tfs)"
    if required_steel_ef >= 2.00:
        return "3-Star Green Steel (< 2.2 tCO2e/tfs)"
    if required_steel_ef >= 1.60:
        return "4-Star Green Steel (< 2.0 tCO2e/tfs)"
    if required_steel_ef >= 0.70:
        return "5-Star Green Steel (< 1.6 tCO2e/tfs)"
    return "Beyond 5-Star H2-DRI (< 0.70 tCO2e/tfs; combine with grid/battery levers)"


def solve_decarbonization_targets(
    ev_id: str,
    ice_id: str,
    params: Optional[Params] = None,
    *,
    target_ev_g_per_km: Optional[float] = None,
    target_break_even_km: Optional[float] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> dict[str, Any]:
    """Analytically solve exact grid, green-steel, and battery-EF levers to hit targets.

    Given an EV/reference pair and user decarbonization targets:
      - ``target_ev_g_per_km``: maximum EV lifecycle intensity (g CO2e/km)
      - ``target_break_even_km``: maximum acceptable break-even distance (km)
    returns closed-form/exact thresholds for Grid Generation EF, MoS Green Steel
    Taxonomy tier (G.S.R. 763(E)), Battery Production EF, and combined policy checks.
    """
    data = engine.load_db() if db is None else db
    p = Params() if params is None else params
    ev_row = engine.get_vehicle_row(ev_id, data)
    engine.get_vehicle_row(ice_id, data)
    grow = engine.get_grid_row(p.state, data)

    cur_ev = engine.lifecycle(ev_id, p, data)
    cur_be = engine.break_even_km(ev_id, ice_id, p, data)
    km = cur_ev["lifetime_km"]
    kwh = engine.effective_battery_kwh(ev_row, p)
    repl = engine.effective_battery_replacements(ev_row, p)
    base_gen_ef = (
        float(p.grid_ef_override)
        if p.grid_ef_override is not None
        else float(grow["value"])
    )
    brow = engine.get_battery_row(str(ev_row["vehicle_class"]), data)
    base_batt_ef = (
        float(p.battery_ef_override)
        if p.battery_ef_override is not None
        else float(brow["value"])
    )

    result: dict[str, Any] = {
        "ev_id": ev_id,
        "ice_id": ice_id,
        "state": p.state,
        "current_ev_g_per_km": round(cur_ev["per_km_g"], 2),
        "current_break_even_km": cur_be,
        "current_grid_gen_ef": base_gen_ef,
        "current_battery_ef": base_batt_ef,
    }

    # --- Part A: Target EV Lifecycle Intensity (g CO2e/km) ---
    is_ev = str(ev_row["powertrain"]) == "EV"
    if target_ev_g_per_km is not None:
        if target_ev_g_per_km <= 0.0:
            raise ValueError("target_ev_g_per_km must be > 0")
        target_total_kg = (float(target_ev_g_per_km) / 1000.0) * km
        non_use_kg = cur_ev["total"] - cur_ev["use"]
        already_met_g = bool(cur_ev["per_km_g"] <= target_ev_g_per_km + 1e-9)

        # 1. Exact required Grid Generation EF (only applicable to grid-charged EVs)
        if is_ev:
            p_unit = replace(p, grid_ef_override=1.0, dynamic_grid=False)
            use_at_unit_grid = engine.calc_use(ev_id, p_unit, data)
            req_grid_ef = (
                (target_total_kg - non_use_kg) / use_at_unit_grid
                if use_at_unit_grid > 1e-12
                else None
            )
        else:
            req_grid_ef = None

        # 2. Exact required Green Steel Share & MoS Star Tier
        p_gs0 = replace(p, green_steel_share=0.0)
        p_gs1 = replace(p, green_steel_share=1.0)
        tot_gs0 = engine.lifecycle(ev_id, p_gs0, data)["total"]
        tot_gs1 = engine.lifecycle(ev_id, p_gs1, data)["total"]
        max_steel_saving = tot_gs0 - tot_gs1
        if max_steel_saving > 1e-12:
            raw_gs_share = (tot_gs0 - target_total_kg) / max_steel_saving
        else:
            raw_gs_share = None
        mat_map = dict(zip(data["materials"]["material_id"], data["materials"]["value"].astype(float)))
        steel_base_ef = mat_map.get("steel", 2.55)
        gs_base_ef = mat_map.get("green_steel", 0.70)
        steel_achievable = bool(raw_gs_share is not None and raw_gs_share <= 1.0 + 1e-9)
        if raw_gs_share is None:
            req_gs_share_out: Optional[float] = None
            req_steel_ef_out: Optional[float] = round(steel_base_ef, 3)
            steel_tier = _classify_green_steel_star(steel_base_ef)
        elif raw_gs_share <= 0.0:
            req_gs_share_out = 0.0
            req_steel_ef_out = round(steel_base_ef, 3)
            steel_tier = _classify_green_steel_star(steel_base_ef)
        elif raw_gs_share <= 1.0 + 1e-9:
            clamped_share = min(1.0, raw_gs_share)
            req_gs_share_out = round(clamped_share * 100.0, 1)
            raw_steel_ef = steel_base_ef - clamped_share * (steel_base_ef - gs_base_ef)
            req_steel_ef_out = round(raw_steel_ef, 3)
            steel_tier = _classify_green_steel_star(raw_steel_ef)
        else:
            req_gs_share_out = None
            req_steel_ef_out = None
            steel_tier = _classify_green_steel_star(0.0)

        # 3. Exact required Battery Production EF (kg CO2e/kWh)
        batt_scale_kwh = kwh * (1 + repl)
        non_batt_kg = cur_ev["total"] - cur_ev["battery"]
        req_batt_ef = (
            (target_total_kg - non_batt_kg) / batt_scale_kwh
            if batt_scale_kwh > 1e-12
            else None
        )

        # 4. Combined policy pathways (reads India Projected 2030 from DB if available)
        has_proj_2030 = "India Projected 2030" in set(data["grid"]["state"].astype(str))
        if has_proj_2030:
            p_combo_2030 = replace(
                p,
                state="India Projected 2030",
                grid_ef_override=None,
                green_steel_share=1.0,
                battery_ef_override=45.0,
                dynamic_grid=False,
            )
        else:
            p_combo_2030 = replace(
                p,
                grid_ef_override=0.548,
                green_steel_share=1.0,
                battery_ef_override=45.0,
                dynamic_grid=False,
            )
        p_combo_solar = replace(
            p,
            grid_ef_override=0.045,
            green_steel_share=1.0,
            battery_ef_override=45.0,
            dynamic_grid=False,
        )
        combo_2030_g = engine.lifecycle(ev_id, p_combo_2030, data)["per_km_g"]
        combo_solar_g = engine.lifecycle(ev_id, p_combo_solar, data)["per_km_g"]

        result["intensity_target"] = {
            "target_g_per_km": float(target_ev_g_per_km),
            "already_met": already_met_g,
            "max_grid_gen_ef": (
                round(req_grid_ef, 4)
                if (req_grid_ef is not None and req_grid_ef >= 0.0)
                else None
            ),
            "grid_alone_achievable": bool(req_grid_ef is not None and req_grid_ef >= 0.0),
            "min_green_steel_share_pct": req_gs_share_out,
            "steel_alone_achievable": steel_achievable,
            "required_steel_ef_t_per_tfs": req_steel_ef_out,
            "required_green_steel_tier": steel_tier,
            "max_steel_saving_g_per_km": round((max_steel_saving / km) * 1000.0, 2),
            "max_battery_ef_kg_kwh": (
                round(req_batt_ef, 2)
                if (req_batt_ef is not None and req_batt_ef >= 0.0)
                else None
            ),
            "battery_alone_achievable": bool(req_batt_ef is not None and req_batt_ef >= 0.0),
            "combined_2030_re_g_per_km": round(combo_2030_g, 2),
            "combined_2030_meets_target": bool(combo_2030_g <= target_ev_g_per_km + 1e-9),
            "combined_solar_re_g_per_km": round(combo_solar_g, 2),
            "combined_solar_meets_target": bool(combo_solar_g <= target_ev_g_per_km + 1e-9),
        }

    # --- Part B: Target Break-Even Distance (km) ---
    if target_break_even_km is not None:
        if target_break_even_km <= 0.0:
            raise ValueError("target_break_even_km must be > 0")
        t_be = float(target_break_even_km)
        already_met_be = cur_be is not None and cur_be <= t_be + 1e-9

        def _bisect_max_param(
            make_params: Any, lo: float, init_hi: float, max_hi: float
        ) -> Optional[float]:
            be_at_lo = engine.break_even_km(ev_id, ice_id, make_params(lo), data)
            if be_at_lo is None or be_at_lo > t_be + 1e-9:
                return None
            hi = init_hi
            be_at_hi = engine.break_even_km(ev_id, ice_id, make_params(hi), data)
            # Dynamically expand upper bound until crossing occurs (never clamp silently!)
            while be_at_hi is not None and be_at_hi <= t_be + 1e-9 and hi < max_hi:
                hi = min(max_hi, hi * 2.0)
                be_at_hi = engine.break_even_km(ev_id, ice_id, make_params(hi), data)
            if be_at_hi is not None and be_at_hi <= t_be + 1e-9:
                return hi
            left, right = lo, hi
            for _ in range(55):
                mid = 0.5 * (left + right)
                be_m = engine.break_even_km(ev_id, ice_id, make_params(mid), data)
                if be_m is not None and be_m <= t_be + 1e-9:
                    left = mid
                else:
                    right = mid
            return left

        req_be_grid = (
            _bisect_max_param(
                lambda g: replace(p, grid_ef_override=g, dynamic_grid=False),
                0.0,
                2.0,
                20.0,
            )
            if is_ev
            else None
        )
        req_be_batt = (
            _bisect_max_param(
                lambda b: replace(p, battery_ef_override=b),
                0.0,
                250.0,
                5000.0,
            )
            if kwh > 0.0
            else None
        )
        # Check green steel share (0..1) — higher green steel helps ONLY if EV has more steel than ICE,
        # or test both ends to verify feasibility
        be_gs1 = engine.break_even_km(ev_id, ice_id, replace(p, green_steel_share=1.0), data)
        p_combo_be = replace(
            p, grid_ef_override=0.045, green_steel_share=1.0, battery_ef_override=45.0, dynamic_grid=False
        )
        be_combo_solar = engine.break_even_km(ev_id, ice_id, p_combo_be, data)

        result["break_even_target"] = {
            "target_break_even_km": t_be,
            "already_met": bool(already_met_be),
            "max_grid_gen_ef": round(req_be_grid, 4) if req_be_grid is not None else None,
            "grid_alone_achievable": bool(req_be_grid is not None),
            "max_battery_ef_kg_kwh": round(req_be_batt, 2) if req_be_batt is not None else None,
            "battery_alone_achievable": bool(req_be_batt is not None),
            "be_at_100pct_green_steel_km": round(be_gs1, 1) if be_gs1 is not None else None,
            "combined_solar_re_be_km": (
                round(be_combo_solar, 1) if be_combo_solar is not None else None
            ),
            "combined_solar_meets_target": bool(
                be_combo_solar is not None and be_combo_solar <= t_be + 1e-9
            ),
        }

    return result


def pm_edrive_abatement_analysis(
    ev_id: str,
    ice_id: str,
    *,
    subsidy_inr: float = 5000.0,
    budget_crore: float = 2767.0,
    include_non_states: bool = False,
    dynamic_grid: bool = False,
    battery_replacements: int = 0,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> pd.DataFrame:
    """Compute state-wise MHI PM E-DRIVE carbon abatement ROI (INR/tCO2e & tCO2e/Cr).

    Aligns with MHI's PM E-DRIVE revised framework (total outlay INR 11,900 Cr
    through March 2028; e-2W allocation INR 2,767 Cr with INR 5,000 cap / INR 2,500
    per kWh; extensible to hypothetical 4W consumer subsidies).
    """
    if subsidy_inr <= 0.0:
        raise ValueError(f"subsidy_inr must be > 0, got {subsidy_inr}")
    if budget_crore <= 0.0:
        raise ValueError(f"budget_crore must be > 0, got {budget_crore}")

    data = engine.load_db() if db is None else db
    grid_df = data["grid"]
    if not include_non_states:
        grid_df = grid_df[grid_df["scenario_type"] == "state"]

    vehicles_funded = (budget_crore * 1e7) / subsidy_inr
    rows: list[dict[str, Any]] = []
    for _, grow in grid_df.iterrows():
        st_name = str(grow["state"])
        p = Params(
            state=st_name,
            dynamic_grid=dynamic_grid,
            battery_replacements=battery_replacements,
        )
        ev_res = engine.lifecycle(ev_id, p, data)
        ice_res = engine.lifecycle(ice_id, p, data)
        savings_t = (ice_res["total"] - ev_res["total"]) / 1000.0
        savings_pct = (
            ((ice_res["total"] - ev_res["total"]) / ice_res["total"]) * 100.0
            if ice_res["total"] > 0.0
            else 0.0
        )
        tco2e_per_crore = (1e7 / subsidy_inr) * savings_t
        inr_per_tco2e = (subsidy_inr / savings_t) if savings_t > 0.0 else float("nan")
        fleet_mt_co2e = (vehicles_funded * savings_t) / 1e6

        if savings_t <= 0.0:
            status = "Net Carbon Penalty (Prioritize Grid RE First)"
        elif inr_per_tco2e <= 3000.0:
            status = "High-Efficiency Abatement (<= INR 3,000/t)"
        elif inr_per_tco2e <= 8000.0:
            status = "Moderate-Cost Abatement"
        else:
            status = "High-Cost Abatement (> INR 8,000/t)"

        rows.append(
            {
                "state": st_name,
                "scenario_type": str(grow["scenario_type"]),
                "grid_ef_kg_kwh": float(grow["value"]),
                "delivered_ef_kg_kwh": engine.effective_ev_delivered_grid_ef(p, data),
                "ev_savings_t_co2e": round(savings_t, 3),
                "ev_savings_pct": round(savings_pct, 1),
                "inr_per_tco2e": round(inr_per_tco2e, 0) if pd.notna(inr_per_tco2e) else float("nan"),
                "tco2e_per_crore_inr": round(tco2e_per_crore, 1),
                "vehicles_funded": int(round(vehicles_funded)),
                "fleet_abated_mt_co2e": round(fleet_mt_co2e, 3),
                "status": status,
            }
        )

    return (
        pd.DataFrame(rows)
        .sort_values("tco2e_per_crore_inr", ascending=False)
        .reset_index(drop=True)
    )
