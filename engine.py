"""Core India-specific automotive LCA calculation engine.

Pure Python module with ZERO Streamlit imports so it can be unit-tested,
scripted, and reused independently of the web dashboard.

Supports ICE, Strong Hybrid (HEV), and Battery Electric (EV) vehicles,
static and dynamic 15-year CEA NEP decarbonizing electricity grids,
local vs. imported battery manufacturing overrides, optional component-level
BOM breakdowns, optional BS-VI urban air-quality co-benefit indicators,
and GLAD/ILCD-aligned JSON-LD dataset export.
"""

from __future__ import annotations

import contextlib
import sqlite3
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Optional

import pandas as pd

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = PROJECT_DIR / "data" / "lca.db"

DYNAMIC_GRID_HORIZON_YEARS = 15

TABLE_NAMES = (
    "sources",
    "materials",
    "processes",
    "battery",
    "grid",
    "fuels",
    "transport",
    "vehicles",
    "bom",
    "eol",
    "benchmarks",
)

DATA_TABLE_NAMES = tuple(t for t in TABLE_NAMES if t != "sources")

STAGE_KEYS = (
    "materials",
    "manufacturing",
    "battery",
    "logistics",
    "use",
    "eol",
)

# Deterministic namespace for GLAD/ILCD UUID generation
_GLAD_UUID_NS = uuid.UUID("7f3c8e2a-9b41-4c6e-a512-1d8a0f3b9c44")


@dataclass
class Params:
    """Adjustable LCA scenario parameters (Code Spec Section 4 + Round 2 levers).

    Vehicle-specific fields (``lifetime_km``, ``battery_kwh``,
    ``recycling_rate_override``, ``real_world_factor``) default to ``None`` so
    comparing heterogeneous vehicles (e.g., 4W vs 2W or EV vs ICE/HEV) applies
    each vehicle's own database defaults unless explicitly overridden.
    """

    state: str = "India Average"
    lifetime_km: Optional[float] = None
    battery_kwh: Optional[float] = None
    recycling_rate_override: Optional[float] = None
    green_steel_share: float = 0.0
    battery_replacements: int = 0
    real_world_factor: Optional[float] = None
    grid_ef_override: Optional[float] = None
    battery_ef_override: Optional[float] = None
    dynamic_grid: bool = False


def load_db(path: str | Path = DEFAULT_DB_PATH) -> dict[str, pd.DataFrame]:
    """Load all SQLite LCA tables into a dictionary of pandas DataFrames."""
    db_path = Path(path)
    if not db_path.exists():
        raise FileNotFoundError(
            f"SQLite database not found at {db_path}. Run `python build_db.py` first."
        )
    tables: dict[str, pd.DataFrame] = {}
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        for table in TABLE_NAMES:
            tables[table] = pd.read_sql_query(f'SELECT * FROM "{table}"', conn)
    return tables


def _resolve_db(db: Optional[dict[str, pd.DataFrame]]) -> dict[str, pd.DataFrame]:
    return db if db is not None else load_db()


def _resolve_params(params: Optional[Params]) -> Params:
    p = params if params is not None else Params()
    _validate_params(p)
    return p


def _validate_params(params: Params) -> None:
    if not (0.0 <= params.green_steel_share <= 1.0):
        raise ValueError(
            f"green_steel_share must be in [0, 1], got {params.green_steel_share}"
        )
    if (
        isinstance(params.battery_replacements, bool)
        or params.battery_replacements < 0
        or int(params.battery_replacements) != params.battery_replacements
    ):
        raise ValueError(
            f"battery_replacements must be a non-negative integer, got {params.battery_replacements}"
        )
    if params.recycling_rate_override is not None and not (
        0.0 <= params.recycling_rate_override <= 1.0
    ):
        raise ValueError(
            f"recycling_rate_override must be in [0, 1], got {params.recycling_rate_override}"
        )
    if params.lifetime_km is not None and params.lifetime_km <= 0.0:
        raise ValueError(f"lifetime_km must be > 0, got {params.lifetime_km}")
    if params.battery_kwh is not None and params.battery_kwh < 0.0:
        raise ValueError(f"battery_kwh must be >= 0, got {params.battery_kwh}")
    if params.real_world_factor is not None and params.real_world_factor <= 0.0:
        raise ValueError(
            f"real_world_factor must be > 0, got {params.real_world_factor}"
        )
    if params.grid_ef_override is not None and params.grid_ef_override < 0.0:
        raise ValueError(
            f"grid_ef_override must be >= 0, got {params.grid_ef_override}"
        )
    if params.battery_ef_override is not None and params.battery_ef_override < 0.0:
        raise ValueError(
            f"battery_ef_override must be >= 0, got {params.battery_ef_override}"
        )
    if not isinstance(params.dynamic_grid, bool):
        raise ValueError(
            f"dynamic_grid must be a boolean, got {params.dynamic_grid!r}"
        )


def get_vehicle_row(vehicle_id: str, db: dict[str, pd.DataFrame]) -> pd.Series:
    vehicles = db["vehicles"]
    matches = vehicles[vehicles["vehicle_id"] == vehicle_id]
    if matches.empty:
        available = sorted(vehicles["vehicle_id"].tolist())
        raise KeyError(
            f"Unknown vehicle_id {vehicle_id!r}. Available: {available}"
        )
    return matches.iloc[0]


def get_grid_row(state: str, db: dict[str, pd.DataFrame]) -> pd.Series:
    grid = db["grid"]
    matches = grid[grid["state"] == state]
    if matches.empty:
        available = sorted(grid["state"].tolist())
        raise KeyError(f"Unknown grid state {state!r}. Available: {available}")
    return matches.iloc[0]


def get_battery_row(vehicle_class: str, db: dict[str, pd.DataFrame]) -> pd.Series:
    battery = db["battery"]
    matches = battery[battery["applies_to_class"] == vehicle_class]
    if not matches.empty:
        return matches.iloc[0]
    fallback = battery[battery["applies_to_class"] == "all"]
    if not fallback.empty:
        return fallback.iloc[0]
    return battery.iloc[0]


def _get_manufacturing_grid_row(db: dict[str, pd.DataFrame]) -> pd.Series:
    """Return the India Average (or national fallback) grid row for plant assembly."""
    grid = db["grid"]
    matches = grid[grid["state"] == "India Average"]
    if matches.empty:
        matches = grid[grid["scenario_type"] == "national"]
    return matches.iloc[0] if not matches.empty else grid.iloc[0]


def _get_manufacturing_grid_ef(db: dict[str, pd.DataFrame]) -> float:
    """Return delivered India Average grid EF (kg CO2/kWh) for plant assembly.

    Vehicle manufacturing occurs at OEM hubs rather than the end-user's driving
    state, so plant assembly electricity uses the India Average grid factor
    with T&D loss rather than ``params.state``.
    """
    row = _get_manufacturing_grid_row(db)
    return float(row["value"]) / (1.0 - float(row["td_loss"]))


def effective_lifetime_km(vehicle_row: pd.Series, params: Params) -> float:
    return (
        float(params.lifetime_km)
        if params.lifetime_km is not None
        else float(vehicle_row["default_lifetime_km"])
    )


def effective_battery_kwh(vehicle_row: pd.Series, params: Params) -> float:
    """Return active traction battery capacity (kWh).

    - ``ICE``: always ``0.0``.
    - ``EV``: uses ``params.battery_kwh`` when explicitly overridden, else DB default.
    - ``HEV``: uses the vehicle's own small traction pack from ``vehicles.csv``
      so adjusting the EV battery-size slider never distorts a reference HEV.
    """
    pt = str(vehicle_row["powertrain"])
    if pt == "EV":
        if params.battery_kwh is not None:
            return float(params.battery_kwh)
        return float(vehicle_row["battery_kwh"])
    if pt == "HEV":
        return float(vehicle_row["battery_kwh"])
    return 0.0


def effective_battery_replacements(vehicle_row: pd.Series, params: Params) -> int:
    """Return mid-life battery replacements (applies to EV traction packs)."""
    if str(vehicle_row["powertrain"]) != "EV":
        return 0
    return int(params.battery_replacements)


def effective_real_world_factor(vehicle_row: pd.Series, params: Params) -> float:
    return (
        float(params.real_world_factor)
        if params.real_world_factor is not None
        else float(vehicle_row["real_world_factor"])
    )


def _interp_trajectory(year: float, knots: list[tuple[float, float]]) -> float:
    """Piecewise-linear interpolation across sorted ``(year, val)`` knots with flat clamping."""
    if not knots:
        return 0.0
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


def _get_national_grid_knots(
    db: dict[str, pd.DataFrame],
) -> tuple[list[tuple[float, float]], list[tuple[float, float]], float]:
    """Extract sorted ``(year, gen_ef)`` and ``(year, td_loss)`` national CEA knots."""
    grid_df = db["grid"]
    nat_row = _get_manufacturing_grid_row(db)
    y0 = float(nat_row["year"])
    ef0 = float(nat_row["value"])
    td0 = float(nat_row["td_loss"])

    knot_map: dict[float, tuple[float, float]] = {y0: (ef0, td0)}
    proj = grid_df[
        (grid_df["scenario_type"].astype(str).str.lower() == "projected")
        & (~grid_df["state"].astype(str).str.startswith("__sens_"))
    ]
    for _, row in proj.iterrows():
        yr = float(row["year"])
        knot_map[yr] = (float(row["value"]), float(row["td_loss"]))

    sorted_years = sorted(knot_map.keys())
    ef_knots = [(y, knot_map[y][0]) for y in sorted_years]
    td_knots = [(y, knot_map[y][1]) for y in sorted_years]
    return ef_knots, td_knots, y0


def get_dynamic_grid_schedule(
    state: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
    *,
    years: int = DYNAMIC_GRID_HORIZON_YEARS,
) -> pd.DataFrame:
    """Return year-by-year CEA NEP decarbonizing grid schedule over ``years`` operating years.

    For ``India Average``, interpolates directly along the CEA national knots
    (e.g., 2025 -> 2030 -> 2040). For state-level scenarios, scales the starting
    generation EF and T&D loss proportionally along the national CEA decarbonization
    trajectory so regional ordering is preserved. When an explicit fixed supply
    ``grid_ef_override`` (e.g., 100% Rooftop Solar ``0.045`` or custom EF) is set,
    holds the override constant over all years instead of applying coal-grid decay.
    """
    data = _resolve_db(db)
    p = _resolve_params(params)
    grow = get_grid_row(state, data)

    base_td = float(grow["td_loss"])
    scen_type = str(grow["scenario_type"]).lower()
    ef_knots, td_knots, nat_y0 = _get_national_grid_knots(data)
    y_start = float(grow["year"]) if scen_type == "projected" else nat_y0

    if p.grid_ef_override is not None:
        fixed_gen = max(0.0, float(p.grid_ef_override))
        fixed_deliv = fixed_gen / (1.0 - base_td)
        return pd.DataFrame(
            [
                {
                    "year_index": k + 1,
                    "calendar_year": y_start + k + 0.5,
                    "gen_ef": fixed_gen,
                    "td_loss": base_td,
                    "delivered_ef": fixed_deliv,
                }
                for k in range(int(years))
            ]
        )

    base_gen = float(grow["value"])
    ref_ef_start = _interp_trajectory(y_start, ef_knots)
    ref_td_start = _interp_trajectory(y_start, td_knots)

    rows: list[dict[str, float | int]] = []
    for k in range(int(years)):
        cal_year = y_start + k + 0.5
        ref_ef_k = _interp_trajectory(cal_year, ef_knots)
        ref_td_k = _interp_trajectory(cal_year, td_knots)

        ef_scale = (ref_ef_k / ref_ef_start) if ref_ef_start > 1e-12 else 1.0
        td_scale = (ref_td_k / ref_td_start) if ref_td_start > 1e-12 else 1.0

        gen_k = max(0.0, base_gen * ef_scale)
        td_k = min(0.95, max(0.0, base_td * td_scale))
        deliv_k = gen_k / (1.0 - td_k)
        rows.append(
            {
                "year_index": k + 1,
                "calendar_year": cal_year,
                "gen_ef": gen_k,
                "td_loss": td_k,
                "delivered_ef": deliv_k,
            }
        )
    return pd.DataFrame(rows)


def effective_ev_delivered_grid_ef(
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Return active delivered grid EF (kg CO2/kWh), static or 15-year dynamic mean.

    An explicit ``grid_ef_override`` (e.g., Rooftop Solar ``0.045``) is treated as
    a fixed supply intensity and is never decayed by ``dynamic_grid``.
    """
    data = _resolve_db(db)
    p = _resolve_params(params)
    if p.dynamic_grid and p.grid_ef_override is None:
        sched = get_dynamic_grid_schedule(p.state, p, data)
        return float(sched["delivered_ef"].mean())
    grow = get_grid_row(p.state, data)
    gen_ef = (
        float(p.grid_ef_override)
        if p.grid_ef_override is not None
        else float(grow["value"])
    )
    td_loss = float(grow["td_loss"])
    return float(gen_ef / (1.0 - td_loss))


def estimate_battery_mass_kg(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Estimate traction battery pack mass (kg) from kWh and pack energy density."""
    data = _resolve_db(db)
    p = _resolve_params(params)
    vrow = get_vehicle_row(vehicle_id, data)
    kwh = effective_battery_kwh(vrow, p)
    if kwh <= 0.0:
        return 0.0
    brow = get_battery_row(str(vrow["vehicle_class"]), data)
    wh_per_kg = float(brow["pack_energy_density_wh_per_kg"])
    return (kwh * 1000.0) / wh_per_kg


def check_mass_balance(
    vehicle_id: str,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> dict[str, float | str]:
    """Audit BOM mass + estimated traction battery mass against vehicle kerb mass."""
    data = _resolve_db(db)
    vrow = get_vehicle_row(vehicle_id, data)
    bom_sub = data["bom"][data["bom"]["vehicle_id"] == vehicle_id]
    bom_mass = float(bom_sub["value"].sum())
    batt_mass = estimate_battery_mass_kg(vehicle_id, Params(), data)
    modeled_total = bom_mass + batt_mass
    kerb_mass = float(vrow["kerb_mass_kg"])
    diff_kg = modeled_total - kerb_mass
    diff_pct = (diff_kg / kerb_mass) * 100.0 if kerb_mass > 0 else 0.0
    return {
        "vehicle_id": vehicle_id,
        "vehicle_name": str(vrow["vehicle_name"]),
        "powertrain": str(vrow["powertrain"]),
        "bom_mass_kg": bom_mass,
        "estimated_battery_mass_kg": batt_mass,
        "modeled_total_mass_kg": modeled_total,
        "kerb_mass_kg": kerb_mass,
        "diff_kg": diff_kg,
        "diff_pct": diff_pct,
    }


def calc_materials(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Cradle-to-gate glider material emissions (kg CO2e).

    Traction battery mass is excluded from ``bom.csv`` (no double-counting).
    ``params.green_steel_share`` linearly blends the ``steel`` and
    ``green_steel`` emission factors for BOM steel rows.
    """
    data = _resolve_db(db)
    p = _resolve_params(params)
    get_vehicle_row(vehicle_id, data)  # Validate vehicle_id exists

    bom_sub = data["bom"][data["bom"]["vehicle_id"] == vehicle_id]
    mat_df = data["materials"]
    ef_map = dict(zip(mat_df["material_id"], mat_df["value"].astype(float)))

    steel_ef = ef_map.get("steel")
    if steel_ef is not None and "green_steel" in ef_map:
        steel_ef = (1.0 - p.green_steel_share) * steel_ef + (
            p.green_steel_share * ef_map["green_steel"]
        )

    total = 0.0
    for _, row in bom_sub.iterrows():
        mat_id = str(row["material_id"])
        mass_kg = float(row["value"])
        ef = steel_ef if (mat_id == "steel" and steel_ef is not None) else ef_map[mat_id]
        total += mass_kg * ef
    return float(total)


def calc_component_breakdown(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> pd.DataFrame:
    """Optional component-level material + battery footprint breakdown (kg CO2e).

    Returns an empty DataFrame cleanly if the optional ``component`` column is
    absent from ``bom.csv`` (100% backwards-compatible with Pushkar's 11-CSV schema).
    """
    data = _resolve_db(db)
    p = _resolve_params(params)
    get_vehicle_row(vehicle_id, data)

    if "component" not in data["bom"].columns:
        return pd.DataFrame(columns=["component", "mass_kg", "emissions_kg", "emissions_t"])

    bom_sub = data["bom"][data["bom"]["vehicle_id"] == vehicle_id]
    mat_df = data["materials"]
    ef_map = dict(zip(mat_df["material_id"], mat_df["value"].astype(float)))
    steel_ef = ef_map.get("steel")
    if steel_ef is not None and "green_steel" in ef_map:
        steel_ef = (1.0 - p.green_steel_share) * steel_ef + (
            p.green_steel_share * ef_map["green_steel"]
        )

    comp_mass: dict[str, float] = {}
    comp_em: dict[str, float] = {}
    for _, row in bom_sub.iterrows():
        comp = str(row["component"]).strip() or "Unassigned"
        mat_id = str(row["material_id"])
        mass_kg = float(row["value"])
        ef = steel_ef if (mat_id == "steel" and steel_ef is not None) else ef_map[mat_id]
        comp_mass[comp] = comp_mass.get(comp, 0.0) + mass_kg
        comp_em[comp] = comp_em.get(comp, 0.0) + mass_kg * ef

    batt_em = calc_battery(vehicle_id, p, data)
    if batt_em > 0.0:
        vrow = get_vehicle_row(vehicle_id, data)
        repl = effective_battery_replacements(vrow, p)
        batt_mass = estimate_battery_mass_kg(vehicle_id, p, data) * (1 + repl)
        comp_mass["Traction Battery Pack"] = batt_mass
        comp_em["Traction Battery Pack"] = batt_em

    rows = [
        {
            "component": comp,
            "mass_kg": round(comp_mass[comp], 2),
            "emissions_kg": comp_em[comp],
            "emissions_t": comp_em[comp] / 1000.0,
        }
        for comp in comp_em
    ]
    return pd.DataFrame(rows).sort_values("emissions_kg", ascending=False).reset_index(drop=True)


def calc_air_quality_cobenefit(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> Optional[dict[str, float]]:
    """Optional BS-VI urban tailpipe NOx & PM2.5 air-quality co-benefit indicator.

    Returns ``None`` cleanly when optional ``nox_mg_per_km`` / ``pm25_mg_per_km``
    columns are absent from ``vehicles.csv`` (backwards-compatible).
    """
    data = _resolve_db(db)
    p = _resolve_params(params)
    vrow = get_vehicle_row(vehicle_id, data)
    if "nox_mg_per_km" not in vrow.index or "pm25_mg_per_km" not in vrow.index:
        return None
    km = effective_lifetime_km(vrow, p)
    pt = str(vrow["powertrain"])
    nox_mg_km = 0.0 if pt == "EV" else float(vrow["nox_mg_per_km"])
    pm25_mg_km = 0.0 if pt == "EV" else float(vrow["pm25_mg_per_km"])
    return {
        "nox_mg_per_km": nox_mg_km,
        "pm25_mg_per_km": pm25_mg_km,
        "lifetime_nox_kg": (nox_mg_km * km) / 1_000_000.0,
        "lifetime_pm25_g": (pm25_mg_km * km) / 1_000.0,
    }


def calc_manufacturing(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Vehicle manufacturing & assembly process emissions (kg CO2e)."""
    data = _resolve_db(db)
    _resolve_params(params)
    vrow = get_vehicle_row(vehicle_id, data)

    v_class = str(vrow["vehicle_class"])
    v_pt = str(vrow["powertrain"])
    bom_mass_kg = float(
        data["bom"][data["bom"]["vehicle_id"] == vehicle_id]["value"].sum()
    )
    mfg_grid_ef = _get_manufacturing_grid_ef(data)

    proc_df = data["processes"]
    mask = proc_df["applies_to_powertrain"].isin(["all", v_pt]) & proc_df[
        "applies_to_class"
    ].isin(["all", v_class])
    applicable = proc_df[mask]

    total = 0.0
    for _, row in applicable.iterrows():
        basis = str(row["basis"])
        val = float(row["value"])
        if basis == "per_kg_bom":
            total += bom_mass_kg * val
        elif basis == "per_vehicle":
            total += val
        elif basis == "kwh_per_vehicle":
            total += val * mfg_grid_ef
        elif basis == "kwh_per_kg_bom":
            total += bom_mass_kg * val * mfg_grid_ef
        else:  # pragma: no cover - guarded by build_db.py
            raise ValueError(f"Unsupported process basis: {basis!r}")
    return float(total)


def calc_initial_battery(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Initial traction battery pack production emissions at km = 0 (kg CO2e)."""
    data = _resolve_db(db)
    p = _resolve_params(params)
    vrow = get_vehicle_row(vehicle_id, data)
    kwh = effective_battery_kwh(vrow, p)
    if kwh <= 0.0:
        return 0.0
    brow = get_battery_row(str(vrow["vehicle_class"]), data)
    batt_ef = (
        float(p.battery_ef_override)
        if p.battery_ef_override is not None
        else float(brow["value"])
    )
    return float(kwh * batt_ef)


def calc_battery(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Traction battery pack production plus mid-life replacements (kg CO2e)."""
    data = _resolve_db(db)
    p = _resolve_params(params)
    vrow = get_vehicle_row(vehicle_id, data)
    initial = calc_initial_battery(vehicle_id, p, data)
    if initial <= 0.0:
        return 0.0
    repl = effective_battery_replacements(vrow, p)
    return float(initial * (1 + repl))


def _transport_factors_per_tonne(db: dict[str, pd.DataFrame]) -> tuple[float, float]:
    tr_df = db["transport"]
    inbound_rows = tr_df[tr_df["stage_role"] == "inbound_materials"]
    outbound_rows = tr_df[tr_df["stage_role"] == "outbound_vehicle"]
    inbound_per_tonne = float(
        (
            inbound_rows["share"].astype(float)
            * inbound_rows["default_distance_km"].astype(float)
            * inbound_rows["value"].astype(float)
        ).sum()
    )
    outbound_per_tonne = float(
        (
            outbound_rows["share"].astype(float)
            * outbound_rows["default_distance_km"].astype(float)
            * outbound_rows["value"].astype(float)
        ).sum()
    )
    return inbound_per_tonne, outbound_per_tonne


def calc_initial_logistics(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Initial km = 0 logistics (inbound glider + initial pack + outbound vehicle)."""
    data = _resolve_db(db)
    p = _resolve_params(params)
    p_init = replace(p, battery_replacements=0)
    return calc_logistics(vehicle_id, p_init, data)


def calc_logistics(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Inbound raw-material/battery freight plus outbound finished-vehicle transport (kg CO2e).

    Includes ``(1 + battery_replacements) * eff_batt_mass_kg`` in inbound freight
    so replacement battery packs carry their inbound shipping burden.
    """
    data = _resolve_db(db)
    p = _resolve_params(params)
    vrow = get_vehicle_row(vehicle_id, data)

    bom_mass_kg = float(
        data["bom"][data["bom"]["vehicle_id"] == vehicle_id]["value"].sum()
    )
    eff_batt_mass_kg = estimate_battery_mass_kg(vehicle_id, p, data)
    default_batt_mass_kg = estimate_battery_mass_kg(vehicle_id, Params(), data)
    repl = effective_battery_replacements(vrow, p)

    inbound_mass_tonnes = (bom_mass_kg + (1 + repl) * eff_batt_mass_kg) / 1000.0
    effective_kerb_kg = float(vrow["kerb_mass_kg"]) + (
        eff_batt_mass_kg - default_batt_mass_kg
    )
    outbound_mass_tonnes = max(0.0, effective_kerb_kg) / 1000.0

    inbound_per_tonne, outbound_per_tonne = _transport_factors_per_tonne(data)
    return float(
        inbound_mass_tonnes * inbound_per_tonne
        + outbound_mass_tonnes * outbound_per_tonne
    )


def calc_use_per_km(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Average use-phase emissions per kilometre driven (kg CO2e/km)."""
    data = _resolve_db(db)
    p = _resolve_params(params)
    vrow = get_vehicle_row(vehicle_id, data)

    consumption_per_100km = float(vrow["value"])
    rwf = effective_real_world_factor(vrow, p)
    energy_per_km = (consumption_per_100km / 100.0) * rwf

    if str(vrow["powertrain"]) == "EV":
        delivered_ef = effective_ev_delivered_grid_ef(p, data)
        return float(energy_per_km * delivered_ef)

    fuels = data["fuels"]
    fuel_matches = fuels[fuels["fuel_id"] == str(vrow["fuel_id"])]
    if fuel_matches.empty:
        raise KeyError(
            f"Fuel {vrow['fuel_id']!r} for vehicle {vehicle_id!r} not found in fuels table"
        )
    fuel_ef = float(fuel_matches.iloc[0]["value"])
    return float(energy_per_km * fuel_ef)


def calc_use(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Lifetime use-phase emissions (kg CO2e)."""
    data = _resolve_db(db)
    p = _resolve_params(params)
    vrow = get_vehicle_row(vehicle_id, data)
    km = effective_lifetime_km(vrow, p)
    return float(calc_use_per_km(vehicle_id, p, data) * km)


def calc_eol(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """End-of-life avoided-burden recycling credits (<= 0 kg CO2e).

    ``recycling_credit_factor`` is stored non-negative in ``eol.csv`` and
    applied with a negative sign here. Covers glider BOM materials plus
    traction battery packs for both EV and HEV powertrains.
    """
    data = _resolve_db(db)
    p = _resolve_params(params)
    vrow = get_vehicle_row(vehicle_id, data)

    eol_df = data["eol"]
    eol_map = {
        str(row["material_id"]): (
            float(row["value"]),
            float(row["recycling_credit_factor"]),
        )
        for _, row in eol_df.iterrows()
    }

    bom_sub = data["bom"][data["bom"]["vehicle_id"] == vehicle_id]
    total_credit = 0.0
    for _, row in bom_sub.iterrows():
        mat_id = str(row["material_id"])
        mass_kg = float(row["value"])
        if mat_id not in eol_map:
            continue
        base_rate, credit_factor = eol_map[mat_id]
        if mat_id == "steel" and "green_steel" in eol_map and p.green_steel_share > 0.0:
            _, gs_credit = eol_map["green_steel"]
            credit_factor = (
                (1.0 - p.green_steel_share) * credit_factor
                + p.green_steel_share * gs_credit
            )
        rate = (
            float(p.recycling_rate_override)
            if p.recycling_rate_override is not None
            else base_rate
        )
        total_credit -= mass_kg * rate * credit_factor

    eff_batt_mass_kg = estimate_battery_mass_kg(vehicle_id, p, data)
    if eff_batt_mass_kg > 0.0 and "battery_pack" in eol_map:
        repl = effective_battery_replacements(vrow, p)
        batt_mass_kg = eff_batt_mass_kg * (1 + repl)
        base_rate, credit_factor = eol_map["battery_pack"]
        rate = (
            float(p.recycling_rate_override)
            if p.recycling_rate_override is not None
            else base_rate
        )
        total_credit -= batt_mass_kg * rate * credit_factor

    return float(total_credit)


def calc_build_footprint(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Initial km = 0 build footprint (materials + manufacturing + initial battery + km=0 logistics).

    Excludes End-of-Life credits and future mid-life battery replacements.
    """
    data = _resolve_db(db)
    p = _resolve_params(params)
    return float(
        calc_materials(vehicle_id, p, data)
        + calc_manufacturing(vehicle_id, p, data)
        + calc_initial_battery(vehicle_id, p, data)
        + calc_initial_logistics(vehicle_id, p, data)
    )


def lifecycle(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> dict[str, float]:
    """Full cradle-to-grave breakdown for a single vehicle (kg CO2e)."""
    data = _resolve_db(db)
    p = _resolve_params(params)
    vrow = get_vehicle_row(vehicle_id, data)
    km = effective_lifetime_km(vrow, p)

    materials = calc_materials(vehicle_id, p, data)
    manufacturing = calc_manufacturing(vehicle_id, p, data)
    battery = calc_battery(vehicle_id, p, data)
    logistics = calc_logistics(vehicle_id, p, data)
    use = calc_use(vehicle_id, p, data)
    eol = calc_eol(vehicle_id, p, data)
    initial_battery = calc_initial_battery(vehicle_id, p, data)
    initial_logistics = calc_initial_logistics(vehicle_id, p, data)

    total = materials + manufacturing + battery + logistics + use + eol
    build_footprint = materials + manufacturing + initial_battery + initial_logistics
    per_km = total / km

    return {
        "materials": materials,
        "manufacturing": manufacturing,
        "battery": battery,
        "logistics": logistics,
        "use": use,
        "eol": eol,
        "build_footprint": build_footprint,
        "total": total,
        "per_km": per_km,
        "per_km_g": per_km * 1000.0,
        "lifetime_km": km,
    }


def calc_replacement_pack_logistics(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> float:
    """Inbound freight CO2e (kg) for a single replacement traction battery pack."""
    data = _resolve_db(db)
    p = _resolve_params(params)
    eff_batt_mass_kg = estimate_battery_mass_kg(vehicle_id, p, data)
    if eff_batt_mass_kg <= 0.0:
        return 0.0
    inbound_per_tonne, _ = _transport_factors_per_tonne(data)
    return float((eff_batt_mass_kg / 1000.0) * inbound_per_tonne)


def _replacement_schedule(
    vehicle_id: str,
    params: Params,
    db: dict[str, pd.DataFrame],
) -> list[tuple[float, float]]:
    """Return evenly spaced ``(distance_km, jump_kg)`` battery replacement events.

    Each replacement jump includes both pack cradle-to-gate production
    (``calc_initial_battery``) and inbound freight shipping
    (``calc_replacement_pack_logistics``) so cumulative curves at ``lifetime_km``
    equal ``lifecycle()['total'] - lifecycle()['eol']`` with exact conservation.

    For 1 replacement, the event occurs at exact mid-life (``lifetime_km / 2``).
    For ``r >= 2`` replacements, events are spaced at ``k * lifetime_km / (r + 1)``
    for ``k = 1, ..., r`` (e.g., ``1/3`` and ``2/3`` of lifetime for ``r = 2``).
    Returns an empty list for ICE/HEV vehicles or when ``battery_replacements == 0``.
    """
    vrow = get_vehicle_row(vehicle_id, db)
    replacements = effective_battery_replacements(vrow, params)
    if replacements <= 0:
        return []
    init_batt = calc_initial_battery(vehicle_id, params, db)
    repl_freight = calc_replacement_pack_logistics(vehicle_id, params, db)
    per_jump = init_batt + repl_freight
    if per_jump <= 0.0:
        return []
    life_km = effective_lifetime_km(vrow, params)
    return [
        (life_km * k / (replacements + 1), per_jump)
        for k in range(1, replacements + 1)
    ]


def _vehicle_slope_segments(
    vehicle_id: str,
    params: Params,
    db: dict[str, pd.DataFrame],
) -> list[tuple[float, float]]:
    """Return sorted ``(start_km, slope_kg_per_km)`` piecewise-constant slope schedule."""
    vrow = get_vehicle_row(vehicle_id, db)
    if (
        not params.dynamic_grid
        or params.grid_ef_override is not None
        or str(vrow["powertrain"]) != "EV"
    ):
        return [(0.0, calc_use_per_km(vehicle_id, params, db))]

    sched = get_dynamic_grid_schedule(params.state, params, db)
    life_km = effective_lifetime_km(vrow, params)
    n_years = len(sched)
    km_per_yr = life_km / float(n_years)
    energy_per_km = (float(vrow["value"]) / 100.0) * effective_real_world_factor(
        vrow, params
    )
    segs: list[tuple[float, float]] = []
    for k, row in sched.iterrows():
        segs.append((float(k) * km_per_yr, float(energy_per_km * float(row["delivered_ef"]))))
    return segs


def _slope_at_km(segs: list[tuple[float, float]], x_km: float) -> float:
    """Return active slope on interval containing ``x_km`` (right-continuous at knots)."""
    active = segs[0][1]
    for start_km, slope in segs:
        if x_km >= start_km - 1e-12:
            active = slope
        else:
            break
    return active


def _eval_piecewise_vehicle_curve(
    build_0: float,
    slope_segs: list[tuple[float, float]],
    jumps: list[tuple[float, float]],
    x_km: float,
    *,
    include_at_x: bool,
) -> float:
    """Evaluate exact cumulative CO2e at distance ``x_km`` for static or dynamic grid."""
    total = build_0
    # Integrate piecewise-constant slope segments from 0 to x_km
    for idx, (seg_start, slope) in enumerate(slope_segs):
        if x_km <= seg_start:
            break
        seg_end = slope_segs[idx + 1][0] if idx + 1 < len(slope_segs) else x_km
        dx = min(x_km, seg_end) - seg_start
        if dx > 0.0:
            total += slope * dx

    for j_km, j_kg in jumps:
        if include_at_x:
            if j_km <= x_km + 1e-12:
                total += j_kg
        else:
            if j_km < x_km - 1e-12:
                total += j_kg
    return float(total)


def break_even_km(
    ev_id: str,
    ice_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> Optional[float]:
    """Compute exact cumulative distance (km) at which EV permanently breaks even.

    Works identically for static grids (single slope) and dynamic 15-year CEA NEP
    decarbonizing grids (15 annual piecewise-linear slope segments), and handles
    exact vertical battery-replacement step-jumps for 0, 1, or 2+ replacements:

    - Returns ``0.0`` if ``ev_id`` starts at or below ``ice_id`` at km = 0 and
      remains lower permanently (including after all replacement jumps).
    - Returns ``None`` if ``ev_id`` never permanently breaks even against ``ice_id``.
    - Returns the smallest permanent crossover distance in km otherwise.
    """
    data = _resolve_db(db)
    p = _resolve_params(params)

    get_vehicle_row(ev_id, data)
    get_vehicle_row(ice_id, data)

    ev_build_0 = calc_build_footprint(ev_id, p, data)
    ice_build_0 = calc_build_footprint(ice_id, p, data)
    ev_slopes = _vehicle_slope_segments(ev_id, p, data)
    ice_slopes = _vehicle_slope_segments(ice_id, p, data)
    ev_jumps = _replacement_schedule(ev_id, p, data)
    ice_jumps = _replacement_schedule(ice_id, p, data)

    # Collect all breakpoints where either slope changes or a step-jump occurs
    bp_set: set[float] = {0.0}
    for s_km, _ in ev_slopes + ice_slopes:
        if s_km > 0.0:
            bp_set.add(float(s_km))
    for j_km, _ in ev_jumps + ice_jumps:
        if j_km > 0.0:
            bp_set.add(float(j_km))
    bps = sorted(bp_set)

    def _gap(x: float, include_at_x: bool) -> float:
        ev_y = _eval_piecewise_vehicle_curve(
            ev_build_0, ev_slopes, ev_jumps, x, include_at_x=include_at_x
        )
        ice_y = _eval_piecewise_vehicle_curve(
            ice_build_0, ice_slopes, ice_jumps, x, include_at_x=include_at_x
        )
        return ev_y - ice_y

    tol = 1e-12
    last_idx = len(bps) - 1
    t_last = bps[last_idx]
    s_last = _slope_at_km(ev_slopes, t_last) - _slope_at_km(ice_slopes, t_last)
    g_last = _gap(t_last, include_at_x=True)

    # 1. Analyze final open tail [t_last, +inf)
    if s_last > tol:
        return None
    if abs(s_last) <= tol:
        if g_last > tol:
            return None
        earliest = t_last
    else:  # s_last < -tol (EV strictly lower use-phase slope on tail)
        if g_last > tol:
            return float(t_last - g_last / s_last)
        earliest = t_last

    # 2. Walk backwards through bounded segments [bps[j], bps[j+1])
    for j in range(last_idx - 1, -1, -1):
        t_left = bps[j]
        t_right = bps[j + 1]
        g_left = _gap(t_left, include_at_x=True)
        g_right = _gap(t_right, include_at_x=False)
        if g_right > tol:
            return float(earliest)
        if g_left <= tol:
            earliest = t_left
            continue
        # Linear sign change inside [t_left, t_right]: g_left > tol and g_right <= tol
        denom = g_left - g_right
        if denom <= tol:
            return float(t_right)
        cross = t_left + (t_right - t_left) * (g_left / denom)
        return float(max(t_left, min(t_right, cross)))

    return 0.0


def break_even_curve_data(
    ev_id: str,
    ice_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
    max_km: Optional[float] = None,
) -> dict[str, object]:
    """Generate exact piecewise cumulative CO2e curve points for EV vs ICE/HEV."""
    data = _resolve_db(db)
    p = _resolve_params(params)

    ev_row = get_vehicle_row(ev_id, data)
    ev_life = effective_lifetime_km(ev_row, p)
    ev_build_0 = calc_build_footprint(ev_id, p, data)
    ice_build_0 = calc_build_footprint(ice_id, p, data)
    ev_use_km = calc_use_per_km(ev_id, p, data)
    ice_use_km = calc_use_per_km(ice_id, p, data)

    ev_slopes = _vehicle_slope_segments(ev_id, p, data)
    ice_slopes = _vehicle_slope_segments(ice_id, p, data)
    ev_jumps = _replacement_schedule(ev_id, p, data)
    ice_jumps = _replacement_schedule(ice_id, p, data)
    repl_jump = float(sum(j for _, j in ev_jumps))
    per_repl_jump = float(ev_jumps[0][1]) if ev_jumps else 0.0
    replacement_kms = [float(x) for x, _ in ev_jumps]
    mid_km = float(replacement_kms[0]) if len(replacement_kms) == 1 else None

    be_km = break_even_km(ev_id, ice_id, p, data)

    if max_km is not None:
        horizon = float(max_km)
    else:
        horizon = ev_life
        if be_km is not None and be_km > horizon and be_km <= ev_life * 2.5:
            horizon = be_km * 1.15

    step = horizon / 100.0
    base_points = [i * step for i in range(101)]
    active_jump_kms = sorted(
        {
            x
            for x, _ in (ev_jumps + ice_jumps)
            if 0.0 < x <= horizon + 1e-12
        }
    )
    slope_knots = [
        x
        for x, _ in (ev_slopes + ice_slopes)
        if 0.0 < x <= horizon + 1e-12
    ]

    extra_pts = set(active_jump_kms) | set(slope_knots) | {0.0, horizon}
    if be_km is not None and 0.0 < be_km <= horizon + 1e-12:
        extra_pts.add(float(be_km))
    all_x = sorted(set(base_points) | extra_pts)
    jump_set = set(active_jump_kms)

    km_vals: list[float] = []
    ev_vals: list[float] = []
    ice_vals: list[float] = []

    for x in all_x:
        if x in jump_set:
            km_vals.append(x)
            ev_vals.append(
                _eval_piecewise_vehicle_curve(ev_build_0, ev_slopes, ev_jumps, x, include_at_x=False)
            )
            ice_vals.append(
                _eval_piecewise_vehicle_curve(ice_build_0, ice_slopes, ice_jumps, x, include_at_x=False)
            )
            km_vals.append(x)
            ev_vals.append(
                _eval_piecewise_vehicle_curve(ev_build_0, ev_slopes, ev_jumps, x, include_at_x=True)
            )
            ice_vals.append(
                _eval_piecewise_vehicle_curve(ice_build_0, ice_slopes, ice_jumps, x, include_at_x=True)
            )
        else:
            km_vals.append(x)
            ev_vals.append(
                _eval_piecewise_vehicle_curve(ev_build_0, ev_slopes, ev_jumps, x, include_at_x=True)
            )
            ice_vals.append(
                _eval_piecewise_vehicle_curve(ice_build_0, ice_slopes, ice_jumps, x, include_at_x=True)
            )

    curve_df = pd.DataFrame(
        {
            "km": km_vals,
            "ev_kg_co2e": ev_vals,
            "ice_kg_co2e": ice_vals,
            "ev_t_co2e": [v / 1000.0 for v in ev_vals],
            "ice_t_co2e": [v / 1000.0 for v in ice_vals],
        }
    )

    be_y_kg = (
        _eval_piecewise_vehicle_curve(ice_build_0, ice_slopes, ice_jumps, be_km, include_at_x=True)
        if be_km is not None
        else None
    )

    return {
        "curve": curve_df,
        "break_even_km": be_km,
        "break_even_y_kg": be_y_kg,
        "mid_life_km": mid_km,
        "replacement_kms": replacement_kms,
        "per_replacement_jump_kg": per_repl_jump,
        "replacement_jump_kg": repl_jump,
        "ev_build_0_kg": ev_build_0,
        "ice_build_0_kg": ice_build_0,
        "ev_use_per_km_kg": ev_use_km,
        "ice_use_per_km_kg": ice_use_km,
        "dynamic_grid": p.dynamic_grid,
    }


def vehicle_has_flagged_data(
    vehicle_id: str,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> tuple[bool, int]:
    """Return ``(has_flagged, count)`` for synthetic or quality <= 2 rows used."""
    data = _resolve_db(db)
    p = _resolve_params(params)
    vrow = get_vehicle_row(vehicle_id, data)
    v_class = str(vrow["vehicle_class"])
    v_pt = str(vrow["powertrain"])

    frames: list[pd.DataFrame] = []
    frames.append(data["vehicles"][data["vehicles"]["vehicle_id"] == vehicle_id])

    bom_sub = data["bom"][data["bom"]["vehicle_id"] == vehicle_id]
    frames.append(bom_sub)

    used_mats = set(bom_sub["material_id"].astype(str).tolist())
    if p.green_steel_share > 0.0 and "steel" in used_mats:
        used_mats.add("green_steel")
    frames.append(data["materials"][data["materials"]["material_id"].isin(used_mats)])

    proc_df = data["processes"]
    proc_mask = proc_df["applies_to_powertrain"].isin(["all", v_pt]) & proc_df[
        "applies_to_class"
    ].isin(["all", v_class])
    proc_used = proc_df[proc_mask]
    frames.append(proc_used)

    seen_grid_states: set[str] = set()
    if proc_used["basis"].isin(["kwh_per_vehicle", "kwh_per_kg_bom"]).any():
        mfg_grow = _get_manufacturing_grid_row(data)
        seen_grid_states.add(str(mfg_grow["state"]))
        frames.append(pd.DataFrame([mfg_grow]))
    frames.append(data["transport"])

    eol_ids = set(used_mats)
    if effective_battery_kwh(vrow, p) > 0.0:
        eol_ids.add("battery_pack")
        brow = get_battery_row(v_class, data)
        frames.append(pd.DataFrame([brow]))

    if v_pt == "EV":
        grow = get_grid_row(p.state, data)
        if str(grow["state"]) not in seen_grid_states:
            seen_grid_states.add(str(grow["state"]))
            frames.append(pd.DataFrame([grow]))
        if p.dynamic_grid and p.grid_ef_override is None:
            proj = data["grid"][data["grid"]["scenario_type"].astype(str).str.lower() == "projected"]
            proj_new = proj[~proj["state"].isin(seen_grid_states)]
            if not proj_new.empty:
                frames.append(proj_new)
    else:
        frames.append(data["fuels"][data["fuels"]["fuel_id"] == str(vrow["fuel_id"])])

    frames.append(data["eol"][data["eol"]["material_id"].isin(eol_ids)])

    flagged = 0
    for f in frames:
        if f.empty:
            continue
        mask = (f["type"].astype(str).str.lower() == "synthetic") | (
            f["quality"].astype(int) <= 2
        )
        flagged += int(mask.sum())
    return (flagged > 0, flagged)


def compare(
    ids: Iterable[str],
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> pd.DataFrame:
    """Compare lifecycle emissions across multiple vehicles (chart-ready DataFrame)."""
    data = _resolve_db(db)
    p = _resolve_params(params)

    rows: list[dict[str, object]] = []
    for vid in ids:
        vrow = get_vehicle_row(vid, data)
        res = lifecycle(vid, p, data)
        has_flag, flag_count = vehicle_has_flagged_data(vid, p, data)
        aq = calc_air_quality_cobenefit(vid, p, data)
        row_dict: dict[str, object] = {
            "vehicle_id": vid,
            "vehicle_name": str(vrow["vehicle_name"]),
            "vehicle_class": str(vrow["vehicle_class"]),
            "powertrain": str(vrow["powertrain"]),
            "state": p.state,
            "dynamic_grid": p.dynamic_grid,
            "lifetime_km": res["lifetime_km"],
            "materials": res["materials"],
            "manufacturing": res["manufacturing"],
            "battery": res["battery"],
            "logistics": res["logistics"],
            "use": res["use"],
            "eol": res["eol"],
            "build_footprint": res["build_footprint"],
            "total": res["total"],
            "total_t_co2e": res["total"] / 1000.0,
            "per_km": res["per_km"],
            "per_km_g": res["per_km_g"],
            "has_flagged_data": has_flag,
            "flagged_data_points": flag_count,
        }
        if aq is not None:
            row_dict["nox_mg_per_km"] = aq["nox_mg_per_km"]
            row_dict["pm25_mg_per_km"] = aq["pm25_mg_per_km"]
            row_dict["lifetime_nox_kg"] = aq["lifetime_nox_kg"]
            row_dict["lifetime_pm25_g"] = aq["lifetime_pm25_g"]
        rows.append(row_dict)
    return pd.DataFrame(rows)


def get_all_data_points(
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> pd.DataFrame:
    """Return a unified provenance table across all 10 data CSV tables.

    Also exposes secondary numeric audit columns (``td_loss``,
    ``recycling_credit_factor``, ``ttw_value``, ``wtt_value``,
    ``pack_energy_density_wh_per_kg``) for judge inspection in View 5.
    """
    data = _resolve_db(db)
    sources = data["sources"].set_index("source_id")

    label_cols = {
        "materials": ("material_id", "material_name"),
        "processes": ("process_id", "process_name"),
        "battery": ("battery_id", "chemistry"),
        "grid": ("state", "scenario_type"),
        "fuels": ("fuel_id", "fuel_name"),
        "transport": ("mode_id", "mode_name"),
        "vehicles": ("vehicle_id", "vehicle_name"),
        "bom": ("vehicle_id", "material_id"),
        "eol": ("material_id", "material_id"),
        "benchmarks": ("benchmark_id", "metric"),
    }

    records: list[dict[str, object]] = []
    for table in DATA_TABLE_NAMES:
        df = data[table]
        id_col, desc_col = label_cols[table]
        for _, row in df.iterrows():
            sid = str(row["source_id"])
            citation = (
                str(sources.loc[sid, "full_citation"]) if sid in sources.index else ""
            )
            publisher = (
                str(sources.loc[sid, "publisher"]) if sid in sources.index else ""
            )
            dtype = str(row["type"]).lower()
            qual = int(row["quality"])
            is_synth = dtype == "synthetic"
            is_low_q = qual <= 2
            if is_synth and is_low_q:
                flag = "WARNING: Synthetic & Low Quality (Q<=2)"
            elif is_synth:
                flag = "WARNING: Synthetic"
            elif is_low_q:
                flag = "WARNING: Low Quality (Q<=2)"
            else:
                flag = "Verified"

            item_id = (
                f"{row[id_col]} -> {row[desc_col]}"
                if table == "bom"
                else str(row[id_col])
            )
            item_label = (
                f"BOM mass ({row['vehicle_id']}: {row['material_id']})"
                if table == "bom"
                else (
                    f"EoL recycling rate ({row['material_id']})"
                    if table == "eol"
                    else str(row[desc_col])
                )
            )

            td_loss = float(row["td_loss"]) if table == "grid" else None
            rcf = float(row["recycling_credit_factor"]) if table == "eol" else None
            ttw = float(row["ttw_value"]) if table == "fuels" else None
            wtt = float(row["wtt_value"]) if table == "fuels" else None
            pack_ed = (
                float(row["pack_energy_density_wh_per_kg"])
                if table == "battery"
                else None
            )

            records.append(
                {
                    "table": table,
                    "item_id": item_id,
                    "item_label": item_label,
                    "value": float(row["value"]),
                    "unit": str(row["unit"]),
                    "td_loss": td_loss,
                    "recycling_credit_factor": rcf,
                    "ttw_value": ttw,
                    "wtt_value": wtt,
                    "pack_energy_density_wh_per_kg": pack_ed,
                    "year": int(row["year"]),
                    "geography": str(row["geography"]),
                    "quality": qual,
                    "type": dtype,
                    "flag": flag,
                    "is_flagged": bool(is_synth or is_low_q),
                    "source_id": sid,
                    "publisher": publisher,
                    "citation": citation,
                    "notes": "" if pd.isna(row["notes"]) else str(row["notes"]),
                }
            )
    return pd.DataFrame(records)


def export_glad_jsonld(
    vehicle_ids: Optional[Iterable[str]] = None,
    params: Optional[Params] = None,
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> dict[str, Any]:
    """Export GLAD / ILCD-aligned JSON-LD dataset for CSIR-NEERI/UNEP interoperability.

    Produces a self-contained ISO 14040/14044 JSON-LD document with deterministic
    UUIDs, lifecycle stage flows, provenance citations, and data quality metadata.
    """
    data = _resolve_db(db)
    p = _resolve_params(params)
    vids = (
        list(vehicle_ids)
        if vehicle_ids is not None
        else data["vehicles"]["vehicle_id"].tolist()
    )

    datasets: list[dict[str, Any]] = []
    for vid in vids:
        vrow = get_vehicle_row(vid, data)
        res = lifecycle(vid, p, data)
        has_flag, flag_count = vehicle_has_flagged_data(vid, p, data)
        uuid_seed = (
            f"green-auto-india:{vid}:{p.state}:{p.dynamic_grid}:"
            f"{p.lifetime_km}:{p.battery_kwh}:{p.green_steel_share}:"
            f"{p.battery_replacements}:{p.recycling_rate_override}:"
            f"{p.real_world_factor}:{p.grid_ef_override}:{p.battery_ef_override}"
        )
        ds_uuid = str(uuid.uuid5(_GLAD_UUID_NS, uuid_seed))
        aq = calc_air_quality_cobenefit(vid, p, data)

        exchanges = [
            {
                "stage": stage,
                "flowName": f"GHG emissions ({stage}) — GWP100",
                "direction": "Output" if res[stage] >= 0 else "AvoidedBurdenCredit",
                "amount": round(res[stage], 3),
                "unit": "kg CO2-eq",
            }
            for stage in STAGE_KEYS
        ]
        if aq is not None:
            exchanges.extend(
                [
                    {
                        "stage": "use_urban_air_quality",
                        "flowName": "Nitrogen oxides (NOx, urban tailpipe BS-VI)",
                        "direction": "Output",
                        "amount": round(aq["lifetime_nox_kg"], 4),
                        "unit": "kg NOx",
                    },
                    {
                        "stage": "use_urban_air_quality",
                        "flowName": "Particulate matter (PM2.5, urban tailpipe BS-VI)",
                        "direction": "Output",
                        "amount": round(aq["lifetime_pm25_g"], 3),
                        "unit": "g PM2.5",
                    },
                ]
            )

        datasets.append(
            {
                "@type": "ilcd:ProcessDataSet",
                "dataSetInformation": {
                    "UUID": ds_uuid,
                    "name": f"Green Auto India — {vrow['vehicle_name']} ({p.state})",
                    "vehicleId": vid,
                    "vehicleClass": str(vrow["vehicle_class"]),
                    "powertrain": str(vrow["powertrain"]),
                    "classification": "Transport / Road Vehicles / India",
                    "generalComment": str(vrow["notes"]),
                },
                "quantitativeReference": {
                    "functionalUnit": f"1 vehicle operated over {res['lifetime_km']:,.0f} km",
                    "netLifecycleGWP100_kgCO2e": round(res["total"], 3),
                    "intensityGWP100_gCO2e_per_km": round(res["per_km_g"], 2),
                },
                "time": {
                    "referenceYear": int(vrow["year"]),
                    "dynamicGridMode": bool(p.dynamic_grid),
                    "gridHorizonYears": DYNAMIC_GRID_HORIZON_YEARS if p.dynamic_grid else 1,
                },
                "geography": {
                    "country": "IN",
                    "subRegionOrGridScenario": p.state,
                },
                "modellingAndValidation": {
                    "lciMethodPrinciple": "Process-based Cradle-to-Grave (ISO 14040/14044), Avoided-Burden EoL",
                    "dataQualityScore_1to5": int(vrow["quality"]),
                    "containsSyntheticOrLowQualityInputs": bool(has_flag),
                    "flaggedInputCount": int(flag_count),
                    "primaryReferenceSourceId": str(vrow["source_id"]),
                },
                "exchanges": exchanges,
            }
        )

    sources_meta = [
        {
            "source_id": str(r["source_id"]),
            "publisher": str(r["publisher"]),
            "year": int(r["year"]),
            "licence": str(r["licence"]),
            "url": str(r["url"]),
            "full_citation": str(r["full_citation"]),
        }
        for _, r in data["sources"].iterrows()
    ]

    return {
        "@context": {
            "glad": "https://www.globallcadataaccess.org/schema/v1/",
            "ilcd": "http://lca.jrc.ec.europa.eu/ILCD/Process/",
            "iso": "urn:iso:std:iso:14040:2006",
            "schema": "https://schema.org/",
        },
        "@type": "glad:DataNodeExport",
        "nodeMetadata": {
            "name": "Green Auto India — Open Automotive LCA Prototype Node",
            "team": "Team ENERGY SPARTANS (TM-A555B9C660D, IIPE Visakhapatnam)",
            "event": "Techfest 2026-27 (IIT Bombay, MHI & ICAT) — Challenge 2",
            "interoperabilityTarget": "CSIR-NEERI / UNEP National LCA Database Roadmap & GLAD Network",
            "openDataCompliance": "100% open/published sources; zero proprietary ecoinvent rows redistributed",
        },
        "scenarioParameters": {
            "state": p.state,
            "dynamic_grid": p.dynamic_grid,
            "green_steel_share": p.green_steel_share,
            "battery_replacements": p.battery_replacements,
            "grid_ef_override": p.grid_ef_override,
            "battery_ef_override": p.battery_ef_override,
            "recycling_rate_override": p.recycling_rate_override,
            "real_world_factor": p.real_world_factor,
        },
        "datasets": datasets,
        "sources": sources_meta,
    }
