"""Validate CSV inventory files and build the Green Auto India SQLite database.

Reads all 11 CSV files in ``data/``, enforces schema, range, type, quality,
foreign-key, ``applies_to_class``, and ±5% BOM + battery kerb-mass balance
integrity rules, stops with a detailed row-by-row error report if any
validation fails, writes ``data/lca.db`` atomically with real SQLite DDL
constraints (``PRIMARY KEY``, ``FOREIGN KEY``, ``CHECK``, ``PRAGMA foreign_keys
= ON``) and a ``v_inventory_provenance`` SQL view, and prints Slide 3 summary
counts.

Pure Python module (ZERO Streamlit imports). Also exposes ``audit_csv_sandbox``
for in-memory CSV schema + statistical (IQR / MAD) outlier auditing without
modifying ``data/lca.db`` on disk.
"""

from __future__ import annotations

import contextlib
import math
import sqlite3
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = PROJECT_DIR / "data"
DEFAULT_DB_NAME = "lca.db"

MASS_BALANCE_TOLERANCE_PCT = 5.0

COMMON_COLUMNS = (
    "value",
    "unit",
    "year",
    "geography",
    "source_id",
    "quality",
    "type",
    "notes",
)

ALLOWED_TYPES = {"primary", "adapted", "synthetic"}
ALLOWED_POWERTRAINS = {"ICE", "EV", "HEV"}
ALLOWED_PROCESS_POWERTRAINS = {"all", "ICE", "EV", "HEV"}
ALLOWED_PROCESS_BASES = {
    "per_kg_bom",
    "per_vehicle",
    "kwh_per_vehicle",
    "kwh_per_kg_bom",
}
ALLOWED_GRID_SCENARIOS = {"national", "state", "projected"}
ALLOWED_TRANSPORT_ROLES = {"inbound_materials", "outbound_vehicle"}
ALLOWED_METRIC_TYPES = {
    "per_km_g_co2e",
    "total_t_co2e",
    "ev_reduction_pct",
    "break_even_km",
}
ALLOWED_YES_NO = {"yes", "no"}

TABLE_SCHEMAS: dict[str, tuple[str, ...]] = {
    "sources": ("source_id", "full_citation", "url", "publisher", "year", "licence"),
    "materials": ("material_id", "material_name", "category", *COMMON_COLUMNS),
    "processes": (
        "process_id",
        "process_name",
        "basis",
        "applies_to_powertrain",
        "applies_to_class",
        *COMMON_COLUMNS,
    ),
    "battery": (
        "battery_id",
        "chemistry",
        "applies_to_class",
        "adapted_for_india",
        "pack_energy_density_wh_per_kg",
        *COMMON_COLUMNS,
    ),
    "grid": ("state", "scenario_type", "td_loss", *COMMON_COLUMNS),
    "fuels": ("fuel_id", "fuel_name", "ttw_value", "wtt_value", *COMMON_COLUMNS),
    "transport": (
        "mode_id",
        "mode_name",
        "stage_role",
        "default_distance_km",
        "share",
        *COMMON_COLUMNS,
    ),
    "vehicles": (
        "vehicle_id",
        "vehicle_name",
        "vehicle_class",
        "powertrain",
        "fuel_id",
        "kerb_mass_kg",
        "battery_kwh",
        "default_lifetime_km",
        "real_world_factor",
        *COMMON_COLUMNS,
    ),
    "bom": ("vehicle_id", "material_id", *COMMON_COLUMNS),
    "eol": ("material_id", "recycling_credit_factor", *COMMON_COLUMNS),
    "benchmarks": (
        "benchmark_id",
        "metric",
        "vehicle_id",
        "compare_vehicle_id",
        "state",
        "lifetime_km",
        "metric_type",
        *COMMON_COLUMNS,
    ),
}

# Strictly OPTIONAL columns (backwards-compatible with Pushkar's locked 11-CSV schema)
OPTIONAL_NUMERIC_COLUMNS: dict[str, tuple[str, ...]] = {
    "vehicles": ("nox_mg_per_km", "pm25_mg_per_km"),
}
OPTIONAL_STRING_COLUMNS: dict[str, tuple[str, ...]] = {
    "bom": ("component",),
}

STRING_COLUMNS: dict[str, tuple[str, ...]] = {
    "sources": ("source_id", "full_citation", "url", "publisher", "licence"),
    "materials": ("material_id", "material_name", "category", "unit", "geography", "source_id", "type", "notes"),
    "processes": (
        "process_id",
        "process_name",
        "basis",
        "applies_to_powertrain",
        "applies_to_class",
        "unit",
        "geography",
        "source_id",
        "type",
        "notes",
    ),
    "battery": (
        "battery_id",
        "chemistry",
        "applies_to_class",
        "adapted_for_india",
        "unit",
        "geography",
        "source_id",
        "type",
        "notes",
    ),
    "grid": ("state", "scenario_type", "unit", "geography", "source_id", "type", "notes"),
    "fuels": ("fuel_id", "fuel_name", "unit", "geography", "source_id", "type", "notes"),
    "transport": ("mode_id", "mode_name", "stage_role", "unit", "geography", "source_id", "type", "notes"),
    "vehicles": (
        "vehicle_id",
        "vehicle_name",
        "vehicle_class",
        "powertrain",
        "fuel_id",
        "unit",
        "geography",
        "source_id",
        "type",
        "notes",
    ),
    "bom": ("vehicle_id", "material_id", "unit", "geography", "source_id", "type", "notes", "component"),
    "eol": ("material_id", "unit", "geography", "source_id", "type", "notes"),
    "benchmarks": (
        "benchmark_id",
        "metric",
        "vehicle_id",
        "compare_vehicle_id",
        "state",
        "metric_type",
        "unit",
        "geography",
        "source_id",
        "type",
        "notes",
    ),
}

# Topological parent-before-child build order for SQLite FOREIGN KEY constraints
TABLE_BUILD_ORDER = (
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

DATA_TABLES = tuple(t for t in TABLE_BUILD_ORDER if t != "sources")
LCI_TABLES = tuple(t for t in DATA_TABLES if t != "benchmarks")


class DatabaseValidationError(ValueError):
    """Raised when one or more CSV validation rules fail."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        header = f"Database validation failed with {len(errors)} error(s):\n"
        body = "\n".join(f"  - {err}" for err in errors)
        super().__init__(header + body)


def _is_missing(val: Any) -> bool:
    if val is None:
        return True
    try:
        if pd.isna(val):
            return True
    except (TypeError, ValueError):
        pass
    return isinstance(val, str) and val.strip() == ""


def _parse_float(val: Any) -> float | None:
    if _is_missing(val):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return f


def _parse_int(val: Any) -> int | None:
    f = _parse_float(val)
    if f is None or not f.is_integer():
        return None
    return int(f)


def _csv_row_num(idx: int) -> int:
    """Return 1-indexed CSV spreadsheet row number (row 1 is header)."""
    return idx + 2


def _check_non_empty_str(
    df: pd.DataFrame,
    table: str,
    col: str,
    errors: list[str],
) -> None:
    for idx, val in enumerate(df[col]):
        if _is_missing(val):
            errors.append(
                f"{table}.csv row {_csv_row_num(idx)} [{col}]: missing or empty value"
            )


def _check_unique_key(
    df: pd.DataFrame,
    table: str,
    cols: tuple[str, ...],
    errors: list[str],
) -> None:
    seen: dict[tuple[str, ...], int] = {}
    for idx in range(len(df)):
        raw_vals = [df.iloc[idx][c] for c in cols]
        if any(_is_missing(v) for v in raw_vals):
            continue
        key = tuple(str(v).strip() for v in raw_vals)
        if key in seen:
            col_label = ", ".join(cols)
            errors.append(
                f"{table}.csv row {_csv_row_num(idx)} [{col_label}]: "
                f"duplicate key {key!r} (first seen at row {seen[key]})"
            )
        else:
            seen[key] = _csv_row_num(idx)


def _check_numeric(
    df: pd.DataFrame,
    table: str,
    col: str,
    errors: list[str],
    *,
    min_val: float | None = 0.0,
    max_val: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
    allow_empty: bool = False,
) -> None:
    for idx, val in enumerate(df[col]):
        if allow_empty and _is_missing(val):
            continue
        num = _parse_float(val)
        if num is None:
            errors.append(
                f"{table}.csv row {_csv_row_num(idx)} [{col}]: "
                f"expected finite number, got {val!r}"
            )
            continue
        if min_val is not None:
            too_low = num <= min_val if strict_min else num < min_val
            if too_low:
                op = ">" if strict_min else ">="
                errors.append(
                    f"{table}.csv row {_csv_row_num(idx)} [{col}]: "
                    f"value {num} must be {op} {min_val}"
                )
        if max_val is not None:
            too_high = num >= max_val if strict_max else num > max_val
            if too_high:
                op = "<" if strict_max else "<="
                errors.append(
                    f"{table}.csv row {_csv_row_num(idx)} [{col}]: "
                    f"value {num} must be {op} {max_val}"
                )


def _check_int_range(
    df: pd.DataFrame,
    table: str,
    col: str,
    min_val: int,
    max_val: int,
    errors: list[str],
) -> None:
    for idx, val in enumerate(df[col]):
        num = _parse_int(val)
        if num is None or num < min_val or num > max_val:
            errors.append(
                f"{table}.csv row {_csv_row_num(idx)} [{col}]: "
                f"expected integer in [{min_val}, {max_val}], got {val!r}"
            )


def _check_allowed_set(
    df: pd.DataFrame,
    table: str,
    col: str,
    allowed: set[str],
    errors: list[str],
    *,
    case_insensitive: bool = False,
) -> None:
    compare_set = {a.lower() for a in allowed} if case_insensitive else allowed
    for idx, val in enumerate(df[col]):
        if _is_missing(val):
            errors.append(
                f"{table}.csv row {_csv_row_num(idx)} [{col}]: "
                f"missing value (allowed: {sorted(allowed)})"
            )
            continue
        s = str(val).strip()
        target = s.lower() if case_insensitive else s
        if target not in compare_set:
            errors.append(
                f"{table}.csv row {_csv_row_num(idx)} [{col}]: "
                f"invalid value {s!r} (allowed: {sorted(allowed)})"
            )


def _check_fk(
    df: pd.DataFrame,
    table: str,
    col: str,
    valid_ids: set[str],
    ref_table: str,
    errors: list[str],
    *,
    allow_empty: bool = False,
    extra_allowed: set[str] | None = None,
) -> None:
    allowed = set(valid_ids)
    if extra_allowed:
        allowed |= extra_allowed
    for idx, val in enumerate(df[col]):
        if _is_missing(val):
            if allow_empty:
                continue
            ref_label = ref_table if ".csv" in ref_table else f"{ref_table}.csv"
            errors.append(
                f"{table}.csv row {_csv_row_num(idx)} [{col}]: "
                f"missing reference to {ref_label}"
            )
            continue
        s = str(val).strip()
        if s not in allowed:
            ref_label = ref_table if ".csv" in ref_table else f"{ref_table}.csv"
            errors.append(
                f"{table}.csv row {_csv_row_num(idx)} [{col}]: "
                f"unknown reference {s!r} not found in {ref_label}"
            )


def _lookup_battery_density(batt_df: pd.DataFrame, vehicle_class: str) -> float | None:
    """Return pack_energy_density_wh_per_kg matching vehicle_class (or fallback)."""
    cls_col = batt_df["applies_to_class"].astype(str).str.strip()
    matches = batt_df[cls_col == vehicle_class]
    if matches.empty:
        matches = batt_df[cls_col == "all"]
    if matches.empty:
        matches = batt_df
    if matches.empty:
        return None
    return _parse_float(matches.iloc[0]["pack_energy_density_wh_per_kg"])


def _validate_all_tables(tables: dict[str, pd.DataFrame]) -> list[str]:
    """Run all schema, value, range, relational integrity, and mass-balance validations."""
    errors: list[str] = []

    # 1. Required columns & non-empty checks
    schema_ok: dict[str, bool] = {}
    for table, required_cols in TABLE_SCHEMAS.items():
        df = tables[table]
        missing_cols = [c for c in required_cols if c not in df.columns]
        if missing_cols:
            errors.append(f"{table}.csv: missing required columns {missing_cols}")
            schema_ok[table] = False
            continue
        if len(df) == 0:
            errors.append(f"{table}.csv: file contains 0 data rows")
            schema_ok[table] = False
            continue
        schema_ok[table] = True

    if not all(schema_ok.values()):
        return errors

    # 2. Validate sources.csv first so we have authoritative source_ids
    sources_df = tables["sources"]
    for col in ("source_id", "full_citation", "url", "publisher", "licence"):
        _check_non_empty_str(sources_df, "sources", col, errors)
    _check_int_range(sources_df, "sources", "year", 1990, 2050, errors)
    _check_unique_key(sources_df, "sources", ("source_id",), errors)
    valid_sources = {
        str(v).strip() for v in sources_df["source_id"] if not _is_missing(v)
    }

    # 3. Validate common columns across all 10 data tables
    for table in DATA_TABLES:
        df = tables[table]
        _check_numeric(df, table, "value", errors, min_val=0.0)
        _check_non_empty_str(df, table, "unit", errors)
        _check_int_range(df, table, "year", 1990, 2050, errors)
        _check_non_empty_str(df, table, "geography", errors)
        _check_fk(df, table, "source_id", valid_sources, "sources", errors)
        _check_int_range(df, table, "quality", 1, 5, errors)
        _check_allowed_set(
            df, table, "type", ALLOWED_TYPES, errors, case_insensitive=True
        )

    # 4. Table-specific primary keys, domain ranges, and foreign keys
    # materials
    mat_df = tables["materials"]
    for col in ("material_id", "material_name", "category"):
        _check_non_empty_str(mat_df, "materials", col, errors)
    _check_unique_key(mat_df, "materials", ("material_id",), errors)
    valid_materials = {
        str(v).strip() for v in mat_df["material_id"] if not _is_missing(v)
    }
    if "green_steel" not in valid_materials:
        errors.append(
            "materials.csv: missing required 'green_steel' row (needed for green_steel_share blending)"
        )

    # fuels (validated before vehicles so valid_fuels is authoritative)
    fuels_df = tables["fuels"]
    for col in ("fuel_id", "fuel_name"):
        _check_non_empty_str(fuels_df, "fuels", col, errors)
    _check_unique_key(fuels_df, "fuels", ("fuel_id",), errors)
    _check_numeric(fuels_df, "fuels", "ttw_value", errors, min_val=0.0)
    _check_numeric(fuels_df, "fuels", "wtt_value", errors, min_val=0.0)
    for idx in range(len(fuels_df)):
        wtw = _parse_float(fuels_df.iloc[idx]["value"])
        ttw = _parse_float(fuels_df.iloc[idx]["ttw_value"])
        wtt = _parse_float(fuels_df.iloc[idx]["wtt_value"])
        if wtw is not None and ttw is not None and wtt is not None:
            if abs(wtw - (ttw + wtt)) > 0.02:
                errors.append(
                    f"fuels.csv row {_csv_row_num(idx)} [value]: "
                    f"WTW value {wtw} must equal ttw_value + wtt_value ({ttw + wtt:.3f} ± 0.02)"
                )
    valid_fuels = {str(v).strip() for v in fuels_df["fuel_id"] if not _is_missing(v)}

    # vehicles (validated before processes/battery so valid_vehicle_classes is authoritative)
    veh_df = tables["vehicles"]
    for col in ("vehicle_id", "vehicle_name", "vehicle_class", "fuel_id"):
        _check_non_empty_str(veh_df, "vehicles", col, errors)
    _check_unique_key(veh_df, "vehicles", ("vehicle_id",), errors)
    _check_allowed_set(veh_df, "vehicles", "powertrain", ALLOWED_POWERTRAINS, errors)
    _check_numeric(
        veh_df, "vehicles", "value", errors, min_val=0.0, strict_min=True
    )
    _check_numeric(
        veh_df, "vehicles", "kerb_mass_kg", errors, min_val=0.0, strict_min=True
    )
    _check_numeric(veh_df, "vehicles", "battery_kwh", errors, min_val=0.0)
    _check_numeric(
        veh_df,
        "vehicles",
        "default_lifetime_km",
        errors,
        min_val=0.0,
        strict_min=True,
    )
    _check_numeric(
        veh_df,
        "vehicles",
        "real_world_factor",
        errors,
        min_val=0.0,
        strict_min=True,
    )
    # Optional BS-VI urban air-quality co-benefit columns (strictly optional)
    for opt_col in OPTIONAL_NUMERIC_COLUMNS["vehicles"]:
        if opt_col in veh_df.columns:
            _check_numeric(
                veh_df, "vehicles", opt_col, errors, min_val=0.0, allow_empty=True
            )

    for idx in range(len(veh_df)):
        pt = str(veh_df.iloc[idx]["powertrain"]).strip()
        fid = str(veh_df.iloc[idx]["fuel_id"]).strip()
        bkwh = _parse_float(veh_df.iloc[idx]["battery_kwh"])
        if pt == "ICE":
            if fid not in valid_fuels:
                errors.append(
                    f"vehicles.csv row {_csv_row_num(idx)} [fuel_id]: "
                    f"ICE fuel_id {fid!r} not found in fuels.csv"
                )
            if bkwh is not None and bkwh > 0.0:
                errors.append(
                    f"vehicles.csv row {_csv_row_num(idx)} [battery_kwh]: "
                    f"ICE vehicle must have battery_kwh == 0, got {bkwh}"
                )
        elif pt == "EV":
            if fid != "electricity":
                errors.append(
                    f"vehicles.csv row {_csv_row_num(idx)} [fuel_id]: "
                    f"EV vehicle must have fuel_id 'electricity', got {fid!r}"
                )
            if bkwh is not None and bkwh <= 0.0:
                errors.append(
                    f"vehicles.csv row {_csv_row_num(idx)} [battery_kwh]: "
                    f"EV vehicle must have battery_kwh > 0, got {bkwh}"
                )
        elif pt == "HEV":
            if fid not in valid_fuels:
                errors.append(
                    f"vehicles.csv row {_csv_row_num(idx)} [fuel_id]: "
                    f"HEV fuel_id {fid!r} not found in fuels.csv"
                )
            if bkwh is not None and bkwh <= 0.0:
                errors.append(
                    f"vehicles.csv row {_csv_row_num(idx)} [battery_kwh]: "
                    f"HEV vehicle must have traction battery_kwh > 0, got {bkwh}"
                )
    valid_vehicles = {
        str(v).strip() for v in veh_df["vehicle_id"] if not _is_missing(v)
    }
    valid_vehicle_classes = {
        str(v).strip() for v in veh_df["vehicle_class"] if not _is_missing(v)
    }

    # processes
    proc_df = tables["processes"]
    for col in ("process_id", "process_name", "applies_to_class"):
        _check_non_empty_str(proc_df, "processes", col, errors)
    _check_unique_key(proc_df, "processes", ("process_id",), errors)
    _check_allowed_set(proc_df, "processes", "basis", ALLOWED_PROCESS_BASES, errors)
    _check_allowed_set(
        proc_df,
        "processes",
        "applies_to_powertrain",
        ALLOWED_PROCESS_POWERTRAINS,
        errors,
    )
    _check_fk(
        proc_df,
        "processes",
        "applies_to_class",
        valid_vehicle_classes,
        "vehicles.csv (vehicle_class)",
        errors,
        extra_allowed={"all"},
    )

    # battery
    batt_df = tables["battery"]
    for col in ("battery_id", "chemistry", "applies_to_class"):
        _check_non_empty_str(batt_df, "battery", col, errors)
    _check_unique_key(batt_df, "battery", ("battery_id",), errors)
    _check_fk(
        batt_df,
        "battery",
        "applies_to_class",
        valid_vehicle_classes,
        "vehicles.csv (vehicle_class)",
        errors,
        extra_allowed={"all"},
    )
    _check_allowed_set(
        batt_df,
        "battery",
        "adapted_for_india",
        ALLOWED_YES_NO,
        errors,
        case_insensitive=True,
    )
    _check_numeric(
        batt_df,
        "battery",
        "pack_energy_density_wh_per_kg",
        errors,
        min_val=0.0,
        strict_min=True,
    )

    # grid
    grid_df = tables["grid"]
    _check_non_empty_str(grid_df, "grid", "state", errors)
    _check_unique_key(grid_df, "grid", ("state",), errors)
    _check_allowed_set(
        grid_df,
        "grid",
        "scenario_type",
        ALLOWED_GRID_SCENARIOS,
        errors,
        case_insensitive=True,
    )
    _check_numeric(
        grid_df,
        "grid",
        "td_loss",
        errors,
        min_val=0.0,
        max_val=1.0,
        strict_max=True,
    )
    valid_states = {str(v).strip() for v in grid_df["state"] if not _is_missing(v)}
    if "India Average" not in valid_states:
        errors.append(
            "grid.csv: missing required 'India Average' national baseline row"
        )

    # transport
    tr_df = tables["transport"]
    for col in ("mode_id", "mode_name"):
        _check_non_empty_str(tr_df, "transport", col, errors)
    _check_unique_key(tr_df, "transport", ("mode_id",), errors)
    _check_allowed_set(
        tr_df, "transport", "stage_role", ALLOWED_TRANSPORT_ROLES, errors
    )
    _check_numeric(tr_df, "transport", "default_distance_km", errors, min_val=0.0)
    _check_numeric(tr_df, "transport", "share", errors, min_val=0.0, max_val=1.0)
    role_sums: dict[str, float] = {}
    role_invalid: set[str] = set()
    for idx in range(len(tr_df)):
        role = str(tr_df.iloc[idx]["stage_role"]).strip()
        if role not in ALLOWED_TRANSPORT_ROLES:
            continue
        sh = _parse_float(tr_df.iloc[idx]["share"])
        if sh is None:
            role_invalid.add(role)
            continue
        role_sums[role] = role_sums.get(role, 0.0) + sh
    for role in sorted(ALLOWED_TRANSPORT_ROLES):
        if role in role_invalid:
            continue
        if role not in role_sums:
            errors.append(
                f"transport.csv: missing required stage_role {role!r}"
            )
        elif abs(role_sums[role] - 1.0) > 1e-4:
            errors.append(
                f"transport.csv [stage_role={role!r}]: modal shares sum to "
                f"{role_sums[role]:.4f}, expected 1.0"
            )

    # bom
    bom_df = tables["bom"]
    _check_fk(bom_df, "bom", "vehicle_id", valid_vehicles, "vehicles", errors)
    _check_fk(bom_df, "bom", "material_id", valid_materials, "materials", errors)
    _check_unique_key(bom_df, "bom", ("vehicle_id", "material_id"), errors)
    bom_vehicles = {
        str(v).strip() for v in bom_df["vehicle_id"] if not _is_missing(v)
    }
    for vid in sorted(valid_vehicles - bom_vehicles):
        errors.append(f"bom.csv: vehicle_id {vid!r} has no BOM material rows")

    # BOM + estimated traction battery mass vs kerb_mass_kg (±5% balance audit)
    bom_sums: dict[str, float] = {}
    bom_has_invalid: set[str] = set()
    for idx in range(len(bom_df)):
        vid = str(bom_df.iloc[idx]["vehicle_id"]).strip()
        val = _parse_float(bom_df.iloc[idx]["value"])
        if val is None or val < 0.0:
            bom_has_invalid.add(vid)
            continue
        bom_sums[vid] = bom_sums.get(vid, 0.0) + val

    for idx in range(len(veh_df)):
        vid = str(veh_df.iloc[idx]["vehicle_id"]).strip()
        if not vid or vid in bom_has_invalid or vid not in bom_sums:
            continue
        kerb = _parse_float(veh_df.iloc[idx]["kerb_mass_kg"])
        bkwh = _parse_float(veh_df.iloc[idx]["battery_kwh"])
        pt = str(veh_df.iloc[idx]["powertrain"]).strip()
        v_cls = str(veh_df.iloc[idx]["vehicle_class"]).strip()
        if kerb is None or kerb <= 0.0 or bkwh is None or bkwh < 0.0:
            continue
        est_batt_kg = 0.0
        if pt in {"EV", "HEV"} and bkwh > 0.0:
            density = _lookup_battery_density(batt_df, v_cls)
            if density is None or density <= 0.0:
                continue
            est_batt_kg = (bkwh * 1000.0) / density
        modeled_kg = bom_sums[vid] + est_batt_kg
        diff_pct = ((modeled_kg - kerb) / kerb) * 100.0
        if abs(diff_pct) > MASS_BALANCE_TOLERANCE_PCT:
            errors.append(
                f"vehicles.csv row {_csv_row_num(idx)} [kerb_mass_kg]: "
                f"vehicle {vid!r} mass balance failed — BOM ({bom_sums[vid]:.1f} kg) + "
                f"est. battery ({est_batt_kg:.1f} kg) = {modeled_kg:.1f} kg vs kerb_mass_kg "
                f"({kerb:.1f} kg) differs by {diff_pct:+.2f}% (exceeds ±{MASS_BALANCE_TOLERANCE_PCT:.1f}% "
                f"tolerance; check for battery double-counting or missing BOM items)"
            )

    # eol
    eol_df = tables["eol"]
    _check_fk(
        eol_df,
        "eol",
        "material_id",
        valid_materials,
        "materials",
        errors,
        extra_allowed={"battery_pack"},
    )
    _check_unique_key(eol_df, "eol", ("material_id",), errors)
    _check_numeric(eol_df, "eol", "value", errors, min_val=0.0, max_val=1.0)
    _check_numeric(
        eol_df, "eol", "recycling_credit_factor", errors, min_val=0.0
    )

    # benchmarks
    bm_df = tables["benchmarks"]
    for col in ("benchmark_id", "metric"):
        _check_non_empty_str(bm_df, "benchmarks", col, errors)
    _check_unique_key(bm_df, "benchmarks", ("benchmark_id",), errors)
    _check_fk(bm_df, "benchmarks", "vehicle_id", valid_vehicles, "vehicles", errors)
    _check_fk(
        bm_df,
        "benchmarks",
        "compare_vehicle_id",
        valid_vehicles,
        "vehicles",
        errors,
        allow_empty=True,
    )
    _check_fk(bm_df, "benchmarks", "state", valid_states, "grid", errors)
    _check_numeric(bm_df, "benchmarks", "lifetime_km", errors, min_val=0.0)
    _check_allowed_set(
        bm_df, "benchmarks", "metric_type", ALLOWED_METRIC_TYPES, errors
    )
    for idx in range(len(bm_df)):
        mtype = str(bm_df.iloc[idx]["metric_type"]).strip()
        if mtype in {"ev_reduction_pct", "break_even_km"} and _is_missing(
            bm_df.iloc[idx]["compare_vehicle_id"]
        ):
            errors.append(
                f"benchmarks.csv row {_csv_row_num(idx)} [compare_vehicle_id]: "
                f"metric_type {mtype!r} requires a non-empty compare_vehicle_id"
            )

    return errors


def _normalize_table(table: str, df: pd.DataFrame) -> pd.DataFrame:
    """Clean whitespace and standardize numeric/string types before SQLite write."""
    clean = df.copy()
    str_cols = set(STRING_COLUMNS[table])
    opt_num_cols = set(OPTIONAL_NUMERIC_COLUMNS.get(table, ()))
    for col in clean.columns:
        if col in opt_num_cols:
            continue
        if (
            col in str_cols
            or pd.api.types.is_string_dtype(clean[col])
            or clean[col].dtype == object
        ):
            clean[col] = (
                clean[col].astype(object).fillna("").astype(str).str.strip()
            )

    if table == "sources":
        clean["year"] = clean["year"].astype(float).astype(int)
        return clean

    clean["value"] = clean["value"].astype(float)
    clean["year"] = clean["year"].astype(float).astype(int)
    clean["quality"] = clean["quality"].astype(float).astype(int)
    clean["type"] = clean["type"].str.lower()

    if table == "battery":
        clean["pack_energy_density_wh_per_kg"] = clean[
            "pack_energy_density_wh_per_kg"
        ].astype(float)
        clean["adapted_for_india"] = clean["adapted_for_india"].str.lower()
    elif table == "grid":
        clean["td_loss"] = clean["td_loss"].astype(float)
        clean["scenario_type"] = clean["scenario_type"].str.lower()
    elif table == "fuels":
        clean["ttw_value"] = clean["ttw_value"].astype(float)
        clean["wtt_value"] = clean["wtt_value"].astype(float)
    elif table == "transport":
        clean["default_distance_km"] = clean["default_distance_km"].astype(float)
        clean["share"] = clean["share"].astype(float)
    elif table == "vehicles":
        for col in (
            "kerb_mass_kg",
            "battery_kwh",
            "default_lifetime_km",
            "real_world_factor",
        ):
            clean[col] = clean[col].astype(float)
        for opt_col in OPTIONAL_NUMERIC_COLUMNS["vehicles"]:
            if opt_col in clean.columns:
                clean[opt_col] = pd.to_numeric(clean[opt_col], errors="coerce").fillna(0.0).astype(float)
    elif table == "bom":
        if "component" in clean.columns:
            clean["component"] = clean["component"].replace("", "Unassigned")
    elif table == "eol":
        clean["recycling_credit_factor"] = clean["recycling_credit_factor"].astype(
            float
        )
    elif table == "benchmarks":
        clean["lifetime_km"] = clean["lifetime_km"].astype(float)

    return clean


def _build_table_ddl(table: str, df: pd.DataFrame) -> str:
    """Emit real SQLite DDL with PRIMARY KEY, FOREIGN KEY, and CHECK constraints."""
    common_ddl = [
        "value REAL NOT NULL CHECK (value >= 0)",
        "unit TEXT NOT NULL",
        "year INTEGER NOT NULL CHECK (year BETWEEN 1990 AND 2050)",
        "geography TEXT NOT NULL",
        "source_id TEXT NOT NULL REFERENCES sources(source_id)",
        "quality INTEGER NOT NULL CHECK (quality BETWEEN 1 AND 5)",
        "type TEXT NOT NULL CHECK (type IN ('primary', 'adapted', 'synthetic'))",
        "notes TEXT NOT NULL DEFAULT ''",
    ]

    known_cols: dict[str, tuple[list[str], list[str]]] = {
        "sources": (
            [
                "source_id TEXT PRIMARY KEY",
                "full_citation TEXT NOT NULL",
                "url TEXT NOT NULL",
                "publisher TEXT NOT NULL",
                "year INTEGER NOT NULL CHECK (year BETWEEN 1990 AND 2050)",
                "licence TEXT NOT NULL",
            ],
            [],
        ),
        "materials": (
            [
                "material_id TEXT PRIMARY KEY",
                "material_name TEXT NOT NULL",
                "category TEXT NOT NULL",
                *common_ddl,
            ],
            [],
        ),
        "processes": (
            [
                "process_id TEXT PRIMARY KEY",
                "process_name TEXT NOT NULL",
                "basis TEXT NOT NULL CHECK (basis IN ('per_kg_bom', 'per_vehicle', 'kwh_per_vehicle', 'kwh_per_kg_bom'))",
                "applies_to_powertrain TEXT NOT NULL CHECK (applies_to_powertrain IN ('all', 'ICE', 'EV', 'HEV'))",
                "applies_to_class TEXT NOT NULL",
                *common_ddl,
            ],
            [],
        ),
        "battery": (
            [
                "battery_id TEXT PRIMARY KEY",
                "chemistry TEXT NOT NULL",
                "applies_to_class TEXT NOT NULL",
                "adapted_for_india TEXT NOT NULL CHECK (adapted_for_india IN ('yes', 'no'))",
                "pack_energy_density_wh_per_kg REAL NOT NULL CHECK (pack_energy_density_wh_per_kg > 0)",
                *common_ddl,
            ],
            [],
        ),
        "grid": (
            [
                "state TEXT PRIMARY KEY",
                "scenario_type TEXT NOT NULL CHECK (scenario_type IN ('national', 'state', 'projected'))",
                "td_loss REAL NOT NULL CHECK (td_loss >= 0 AND td_loss < 1)",
                *common_ddl,
            ],
            [],
        ),
        "fuels": (
            [
                "fuel_id TEXT PRIMARY KEY",
                "fuel_name TEXT NOT NULL",
                "ttw_value REAL NOT NULL CHECK (ttw_value >= 0)",
                "wtt_value REAL NOT NULL CHECK (wtt_value >= 0)",
                *common_ddl,
            ],
            ["CHECK (ABS(value - (ttw_value + wtt_value)) <= 0.020001)"],
        ),
        "transport": (
            [
                "mode_id TEXT PRIMARY KEY",
                "mode_name TEXT NOT NULL",
                "stage_role TEXT NOT NULL CHECK (stage_role IN ('inbound_materials', 'outbound_vehicle'))",
                "default_distance_km REAL NOT NULL CHECK (default_distance_km >= 0)",
                "share REAL NOT NULL CHECK (share >= 0 AND share <= 1)",
                *common_ddl,
            ],
            [],
        ),
        "vehicles": (
            [
                "vehicle_id TEXT PRIMARY KEY",
                "vehicle_name TEXT NOT NULL",
                "vehicle_class TEXT NOT NULL",
                "powertrain TEXT NOT NULL CHECK (powertrain IN ('ICE', 'EV', 'HEV'))",
                "fuel_id TEXT NOT NULL",
                "kerb_mass_kg REAL NOT NULL CHECK (kerb_mass_kg > 0)",
                "battery_kwh REAL NOT NULL CHECK (battery_kwh >= 0)",
                "default_lifetime_km REAL NOT NULL CHECK (default_lifetime_km > 0)",
                "real_world_factor REAL NOT NULL CHECK (real_world_factor > 0)",
                "value REAL NOT NULL CHECK (value > 0)",
                *common_ddl[1:],
            ],
            [
                "CHECK ((powertrain = 'EV' AND fuel_id = 'electricity' AND battery_kwh > 0) "
                "OR (powertrain = 'ICE' AND fuel_id <> 'electricity' AND battery_kwh = 0) "
                "OR (powertrain = 'HEV' AND fuel_id <> 'electricity' AND battery_kwh > 0))"
            ],
        ),
        "bom": (
            [
                "vehicle_id TEXT NOT NULL REFERENCES vehicles(vehicle_id)",
                "material_id TEXT NOT NULL REFERENCES materials(material_id)",
                *common_ddl,
            ],
            ["PRIMARY KEY (vehicle_id, material_id)"],
        ),
        "eol": (
            [
                "material_id TEXT PRIMARY KEY",
                "recycling_credit_factor REAL NOT NULL CHECK (recycling_credit_factor >= 0)",
                "value REAL NOT NULL CHECK (value >= 0 AND value <= 1)",
                *common_ddl[1:],
            ],
            [],
        ),
        "benchmarks": (
            [
                "benchmark_id TEXT PRIMARY KEY",
                "metric TEXT NOT NULL",
                "vehicle_id TEXT NOT NULL REFERENCES vehicles(vehicle_id)",
                "compare_vehicle_id TEXT NOT NULL DEFAULT ''",
                "state TEXT NOT NULL REFERENCES grid(state)",
                "lifetime_km REAL NOT NULL CHECK (lifetime_km >= 0)",
                "metric_type TEXT NOT NULL CHECK (metric_type IN ('per_km_g_co2e', 'total_t_co2e', 'ev_reduction_pct', 'break_even_km'))",
                *common_ddl,
            ],
            [
                "CHECK ((metric_type NOT IN ('ev_reduction_pct', 'break_even_km')) "
                "OR compare_vehicle_id <> '')"
            ],
        ),
    }

    col_defs, table_constraints = known_cols[table]
    col_defs = list(col_defs)
    defined_names = {c.split()[0] for c in col_defs}

    # Dynamically support optional / user-extended CSV columns without breaking strict DDL
    for extra_col in df.columns:
        if extra_col in defined_names:
            continue
        safe_col = f'"{extra_col}"'
        if extra_col in OPTIONAL_NUMERIC_COLUMNS.get(table, ()):
            col_defs.append(f"{safe_col} REAL NOT NULL DEFAULT 0.0 CHECK ({safe_col} >= 0)")
        elif pd.api.types.is_numeric_dtype(df[extra_col]):
            col_defs.append(f"{safe_col} REAL")
        else:
            col_defs.append(f"{safe_col} TEXT NOT NULL DEFAULT ''")

    body = ",\n    ".join(col_defs + list(table_constraints))
    return f'CREATE TABLE "{table}" (\n    {body}\n);'


PROVENANCE_VIEW_SQL = """
CREATE VIEW v_inventory_provenance AS
SELECT
    inv.table_name,
    inv.item_id,
    inv.item_label,
    inv.value,
    inv.unit,
    inv.year,
    inv.geography,
    inv.quality,
    inv.type,
    CASE
        WHEN inv.type = 'synthetic' AND inv.quality <= 2 THEN 'WARNING: Synthetic & Low Quality (Q<=2)'
        WHEN inv.type = 'synthetic' THEN 'WARNING: Synthetic'
        WHEN inv.quality <= 2 THEN 'WARNING: Low Quality (Q<=2)'
        ELSE 'Verified'
    END AS provenance_flag,
    inv.source_id,
    s.publisher,
    s.full_citation,
    s.licence,
    inv.notes
FROM (
    SELECT 'materials' AS table_name, material_id AS item_id, material_name AS item_label, value, unit, year, geography, quality, type, source_id, notes FROM materials
    UNION ALL
    SELECT 'processes', process_id, process_name, value, unit, year, geography, quality, type, source_id, notes FROM processes
    UNION ALL
    SELECT 'battery', battery_id, chemistry, value, unit, year, geography, quality, type, source_id, notes FROM battery
    UNION ALL
    SELECT 'grid', state, scenario_type, value, unit, year, geography, quality, type, source_id, notes FROM grid
    UNION ALL
    SELECT 'fuels', fuel_id, fuel_name, value, unit, year, geography, quality, type, source_id, notes FROM fuels
    UNION ALL
    SELECT 'transport', mode_id, mode_name, value, unit, year, geography, quality, type, source_id, notes FROM transport
    UNION ALL
    SELECT 'vehicles', vehicle_id, vehicle_name, value, unit, year, geography, quality, type, source_id, notes FROM vehicles
    UNION ALL
    SELECT 'bom', vehicle_id || ' -> ' || material_id, 'BOM (' || vehicle_id || ': ' || material_id || ')', value, unit, year, geography, quality, type, source_id, notes FROM bom
    UNION ALL
    SELECT 'eol', material_id, 'EoL (' || material_id || ')', value, unit, year, geography, quality, type, source_id, notes FROM eol
    UNION ALL
    SELECT 'benchmarks', benchmark_id, metric, value, unit, year, geography, quality, type, source_id, notes FROM benchmarks
) AS inv
JOIN sources AS s ON inv.source_id = s.source_id;
"""


def compute_summary_counts(tables: dict[str, pd.DataFrame]) -> dict[str, Any]:
    """Compute database summary counts (ready for Slide 3 of the deck).

    Explicitly separates ``lci_inventory_rows`` (the 9 core LCI tables) from
    ``benchmarks`` (validation references), while preserving ``total_data_points``
    as their combined count.
    """
    per_table = {name: int(len(df)) for name, df in tables.items()}
    lci_inventory_rows = sum(per_table[t] for t in LCI_TABLES)
    benchmarks_count = per_table["benchmarks"]
    total_data_points = lci_inventory_rows + benchmarks_count

    type_counts = {"primary": 0, "adapted": 0, "synthetic": 0}
    lci_type_counts = {"primary": 0, "adapted": 0, "synthetic": 0}
    flagged_count = 0
    lci_flagged_count = 0
    for table in DATA_TABLES:
        df = tables[table]
        for t_name in type_counts:
            c = int((df["type"] == t_name).sum())
            type_counts[t_name] += c
            if table in LCI_TABLES:
                lci_type_counts[t_name] += c
        flagged_mask = (df["type"] == "synthetic") | (df["quality"] <= 2)
        fc = int(flagged_mask.sum())
        flagged_count += fc
        if table in LCI_TABLES:
            lci_flagged_count += fc

    grid_df = tables["grid"]
    state_count = int((grid_df["scenario_type"] == "state").sum())
    projected_count = int((grid_df["scenario_type"] == "projected").sum())

    return {
        "lci_inventory_rows": lci_inventory_rows,
        "benchmarks": benchmarks_count,
        "total_data_points": total_data_points,
        "sources": per_table["sources"],
        "materials": per_table["materials"],
        "processes": per_table["processes"],
        "materials_and_processes": per_table["materials"] + per_table["processes"],
        "vehicles": per_table["vehicles"],
        "grid_total": per_table["grid"],
        "grid_states": state_count,
        "grid_projected": projected_count,
        "type_counts": type_counts,
        "lci_type_counts": lci_type_counts,
        "flagged_low_quality_or_synthetic": flagged_count,
        "lci_flagged_low_quality_or_synthetic": lci_flagged_count,
        "per_table": per_table,
    }


def detect_statistical_outliers(
    table_name: str,
    df: pd.DataFrame,
    *,
    vehicles_df: pd.DataFrame | None = None,
) -> list[dict[str, Any]]:
    """Run Tukey extreme IQR (3.0x) and Modified Z-score (MAD > 3.5) outlier audit.

    Groups strictly within comparable units/classes (never mixing ``kWh/100km``
    with ``L/100km`` or 2W scooters with 4W cars) and catches point-mass typos
    even in zero-variance peer groups (where IQR == 0 and MAD == 0).
    """
    if table_name == "sources" or "value" not in df.columns or len(df) < 4:
        return []

    work = df.reset_index(drop=True).copy()
    vals = pd.to_numeric(work["value"], errors="coerce")
    if vals.isna().all():
        return []

    # Build scientifically comparable peer keys (never mix incompatible units/classes)
    if table_name == "bom" and "material_id" in work.columns:
        mat_key = work["material_id"].astype(str).str.strip()
        if (
            vehicles_df is not None
            and {"vehicle_id", "vehicle_class"}.issubset(vehicles_df.columns)
            and "vehicle_id" in work.columns
        ):
            v_ids = vehicles_df["vehicle_id"].astype(str).str.strip()
            cls_map = dict(zip(v_ids, vehicles_df["vehicle_class"].astype(str).str.strip()))
            v_cls = work["vehicle_id"].astype(str).str.strip().map(cls_map).fillna("unknown")
            if "powertrain" in vehicles_df.columns:
                pt_map = dict(zip(v_ids, vehicles_df["powertrain"].astype(str).str.strip()))
                v_pt = work["vehicle_id"].astype(str).str.strip().map(pt_map).fillna("unknown")
                peer_key = v_cls + " : " + v_pt + " : " + mat_key
            else:
                peer_key = v_cls + " : " + mat_key
        else:
            peer_key = mat_key
    elif table_name == "vehicles" and {"vehicle_class", "unit"}.issubset(work.columns):
        peer_key = (
            work["vehicle_class"].astype(str).str.strip()
            + " : "
            + work["unit"].astype(str).str.strip()
        )
    elif table_name == "materials" and {"category", "unit"}.issubset(work.columns):
        peer_key = (
            work["category"].astype(str).str.strip()
            + " : "
            + work["unit"].astype(str).str.strip()
        )
    elif table_name == "transport" and {"stage_role", "unit"}.issubset(work.columns):
        peer_key = (
            work["stage_role"].astype(str).str.strip()
            + " : "
            + work["unit"].astype(str).str.strip()
        )
    elif "unit" in work.columns:
        peer_key = work["unit"].astype(str).str.strip()
    else:
        peer_key = pd.Series(["all"] * len(work), index=work.index)

    id_col = TABLE_SCHEMAS[table_name][0]
    outliers: list[dict[str, Any]] = []

    for grp_name, sub in work.groupby(peer_key, dropna=False):
        if len(sub) < 4:
            continue
        series = pd.to_numeric(sub["value"], errors="coerce").dropna()
        if len(series) < 4:
            continue
        arr = series.to_numpy(dtype=float)
        q1, med, q3 = (float(x) for x in np.percentile(arr, [25, 50, 75]))
        iqr = q3 - q1
        iqr_lo = q1 - 3.0 * iqr
        iqr_hi = q3 + 3.0 * iqr
        mad = float(np.median(np.abs(arr - med)))

        for pos_idx, v in series.items():
            fv = float(v)
            iqr_flag = iqr > 1e-12 and (fv < iqr_lo or fv > iqr_hi)
            const_flag = iqr <= 1e-12 and mad <= 1e-12 and abs(fv - med) > 1e-12
            if mad > 1e-12:
                mod_z = 0.6745 * abs(fv - med) / mad
            elif iqr > 1e-12:
                mod_z = abs(fv - med) / iqr
            elif const_flag:
                mod_z = 999.0
            else:
                mod_z = 0.0
            mad_flag = mod_z > 3.5

            if iqr_flag or mad_flag or const_flag:
                methods = []
                if const_flag:
                    methods.append(f"Constant-peer deviation (median={med:.3g})")
                else:
                    if iqr_flag:
                        methods.append(f"Extreme IQR [{iqr_lo:.3g}, {iqr_hi:.3g}]")
                    if mad_flag:
                        methods.append(f"MAD |z|={mod_z:.2f} > 3.5")
                row_num = _csv_row_num(int(pos_idx))
                item = (
                    f"{work.loc[pos_idx, 'vehicle_id']} -> {work.loc[pos_idx, 'material_id']}"
                    if table_name == "bom" and {"vehicle_id", "material_id"}.issubset(work.columns)
                    else (str(work.loc[pos_idx, id_col]) if id_col in work.columns else f"row {row_num}")
                )
                outliers.append(
                    {
                        "table": table_name,
                        "csv_row": row_num,
                        "item": item,
                        "peer_group": str(grp_name),
                        "value": fv,
                        "peer_median": round(med, 4),
                        "modified_z": round(mod_z, 2),
                        "reason": " & ".join(methods),
                    }
                )
    return outliers


def audit_csv_sandbox(
    table_name: str,
    uploaded_df: pd.DataFrame,
    *,
    base_tables: dict[str, pd.DataFrame] | None = None,
    base_data_dir: str | Path = DEFAULT_DATA_DIR,
) -> dict[str, Any]:
    """Validate a candidate CSV table in-memory without modifying ``data/lca.db``.

    Runs the complete ``build_db._validate_all_tables`` integrity suite (schema,
    types, non-negative bounds, FKs, ``applies_to_class``, modal shares, fuel WTW,
    ±5% kerb-mass balance) plus an IQR/MAD statistical outlier audit.
    """
    if table_name not in TABLE_SCHEMAS:
        return {
            "valid": False,
            "errors": [f"Unknown table name {table_name!r}; expected one of {list(TABLE_SCHEMAS)}"],
            "outliers": [],
            "sandbox_db": None,
            "summary": None,
        }

    if base_tables is not None:
        sandbox_raw = {k: v.copy() for k, v in base_tables.items()}
    else:
        data_path = Path(base_data_dir)
        sandbox_raw = {}
        for tbl in TABLE_BUILD_ORDER:
            if tbl == table_name:
                continue
            sandbox_raw[tbl] = pd.read_csv(
                data_path / f"{tbl}.csv", keep_default_na=True, encoding="utf-8-sig"
            )

    sandbox_raw[table_name] = uploaded_df.copy()
    errors = _validate_all_tables(sandbox_raw)
    outliers = detect_statistical_outliers(
        table_name,
        uploaded_df,
        vehicles_df=sandbox_raw.get("vehicles"),
    )

    if errors:
        return {
            "valid": False,
            "errors": errors,
            "outliers": outliers,
            "sandbox_db": None,
            "summary": None,
        }

    clean_tables = {
        tbl: _normalize_table(tbl, df) for tbl, df in sandbox_raw.items()
    }
    return {
        "valid": True,
        "errors": [],
        "outliers": outliers,
        "sandbox_db": clean_tables,
        "summary": compute_summary_counts(clean_tables),
    }


def build_database(
    data_dir: str | Path = DEFAULT_DATA_DIR,
    db_path: str | Path | None = None,
    *,
    verbose: bool = True,
) -> dict[str, Any]:
    """Validate all CSV files in ``data_dir`` and write SQLite DB to ``db_path``."""
    data_path = Path(data_dir)
    target_db = Path(db_path) if db_path is not None else data_path / DEFAULT_DB_NAME

    load_errors: list[str] = []
    raw_tables: dict[str, pd.DataFrame] = {}
    for table in TABLE_BUILD_ORDER:
        csv_file = data_path / f"{table}.csv"
        if not csv_file.exists():
            load_errors.append(f"{table}.csv: required file not found in {data_path}")
            continue
        try:
            raw_tables[table] = pd.read_csv(
                csv_file, keep_default_na=True, encoding="utf-8-sig"
            )
        except Exception as exc:  # pragma: no cover - defensive CSV parse guard
            load_errors.append(f"{table}.csv: failed to parse CSV ({exc})")

    if load_errors:
        raise DatabaseValidationError(load_errors)

    validation_errors = _validate_all_tables(raw_tables)
    if validation_errors:
        raise DatabaseValidationError(validation_errors)

    clean_tables = {
        table: _normalize_table(table, df) for table, df in raw_tables.items()
    }

    target_db.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = target_db.with_suffix(".db.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    try:
        with contextlib.closing(sqlite3.connect(tmp_db)) as conn:
            conn.execute("PRAGMA foreign_keys = ON;")
            for table in TABLE_BUILD_ORDER:
                df = clean_tables[table]
                conn.execute(_build_table_ddl(table, df))
                df.to_sql(table, conn, if_exists="append", index=False)
            conn.execute(PROVENANCE_VIEW_SQL)
            fk_issues = conn.execute("PRAGMA foreign_key_check;").fetchall()
            if fk_issues:  # pragma: no cover - guarded by Python validator
                raise DatabaseValidationError(
                    [f"SQLite PRAGMA foreign_key_check failed: {fk_issues}"]
                )
            conn.commit()
        tmp_db.replace(target_db)
    except Exception:
        if tmp_db.exists():
            tmp_db.unlink()
        raise

    summary = compute_summary_counts(clean_tables)
    if verbose:
        _print_summary(target_db, summary)
    return summary


def _print_summary(db_path: Path, summary: dict[str, Any]) -> None:
    print("=" * 68)
    print("Green Auto India — SQLite Database Built Successfully")
    print("=" * 68)
    print(f"Database path                       : {db_path}")
    print(f"LCI inventory rows (9 core tables)  : {summary['lci_inventory_rows']}")
    print(f"Validation benchmarks (Slide 12)    : {summary['benchmarks']}")
    print(f"Total data rows (LCI + benchmarks)  : {summary['total_data_points']}")
    print(f"  - Materials                       : {summary['materials']}")
    print(f"  - Manufacturing processes         : {summary['processes']}")
    print(f"  - Materials + Processes           : {summary['materials_and_processes']}")
    print(f"  - Vehicles                        : {summary['vehicles']}")
    print(
        f"  - Grid rows (states/proj/all)     : "
        f"{summary['grid_states']} states, "
        f"{summary['grid_projected']} projected, "
        f"{summary['grid_total']} total"
    )
    print(f"Unique open sources (sources.csv)   : {summary['sources']}")
    tc = summary["type_counts"]
    lci_tc = summary["lci_type_counts"]
    print(
        f"LCI provenance breakdown            : "
        f"primary={lci_tc['primary']}, adapted={lci_tc['adapted']}, synthetic={lci_tc['synthetic']}"
    )
    print(
        f"All-tables provenance breakdown     : "
        f"primary={tc['primary']}, adapted={tc['adapted']}, synthetic={tc['synthetic']}"
    )
    print(
        f"Flagged (synthetic or Q <= 2)       : "
        f"{summary['flagged_low_quality_or_synthetic']} total "
        f"({summary['lci_flagged_low_quality_or_synthetic']} in LCI)"
    )
    print("-" * 68)
    print("Rows per table:")
    for table, count in summary["per_table"].items():
        print(f"  {table:<14s}: {count}")
    print("=" * 68)


def main() -> int:
    try:
        build_database()
        return 0
    except DatabaseValidationError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
