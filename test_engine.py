"""Pytest verification suite for Green Auto India Round 2 prototype.

Covers all 6 mandatory sanity tests from GreenAutoIndia_Code_Specification.pdf
Section 8 plus boundary, edge-case, Monte Carlo, sensitivity, validation,
dynamic CSV extensibility, and offline Streamlit AppTest smoke tests across
all 6 dashboard views.
"""

from __future__ import annotations

import ast
import json
import math
import shutil
from pathlib import Path

import pandas as pd
import pytest

import analysis
import build_db
import engine
import validation
from engine import Params

PROJECT_DIR = Path(__file__).resolve().parent
DATA_DIR = PROJECT_DIR / "data"
DB_PATH = DATA_DIR / "lca.db"

# Stated kerb mass tolerance for BOM + estimated battery mass audit
MASS_BALANCE_TOLERANCE_PCT = 5.0


@pytest.fixture(scope="module")
def db() -> dict[str, pd.DataFrame]:
    if not DB_PATH.exists():
        build_db.build_database(DATA_DIR, DB_PATH, verbose=False)
    return engine.load_db(DB_PATH)


def _copy_data_dir(tmp_path: Path) -> Path:
    dest = tmp_path / "data"
    dest.mkdir(parents=True, exist_ok=True)
    for csv_file in DATA_DIR.glob("*.csv"):
        shutil.copy2(csv_file, dest / csv_file.name)
    return dest


# ---------------------------------------------------------------------------
# 1. Mandatory Sanity Checks (Code Spec Section 8)
# ---------------------------------------------------------------------------


def test_stage_values_add_up_to_total(db: dict[str, pd.DataFrame]) -> None:
    """Mandatory check 1: All 6 lifecycle stage values sum exactly to total."""
    scenarios = [
        Params(),
        Params(state="Karnataka", green_steel_share=0.5, battery_replacements=1),
        Params(
            state="India Projected 2030",
            lifetime_km=200000.0,
            battery_kwh=45.0,
            recycling_rate_override=0.85,
            real_world_factor=1.3,
        ),
    ]
    for vid in db["vehicles"]["vehicle_id"]:
        for params in scenarios:
            res = engine.lifecycle(vid, params, db)
            stage_sum = sum(res[k] for k in engine.STAGE_KEYS)
            assert math.isclose(stage_sum, res["total"], rel_tol=1e-9, abs_tol=1e-9)
            assert math.isclose(
                res["per_km"], res["total"] / res["lifetime_km"], rel_tol=1e-9
            )


@pytest.mark.parametrize("ev_id", ["ev_car_in", "ev_2w_in"])
def test_zero_grid_ef_gives_zero_ev_use_phase(
    db: dict[str, pd.DataFrame], ev_id: str
) -> None:
    """Mandatory check 2: With a grid emission factor of 0, EV use-phase CO2e is 0."""
    params = Params(state="India Average", grid_ef_override=0.0)
    assert engine.calc_use(ev_id, params, db) == 0.0
    assert engine.calc_use_per_km(ev_id, params, db) == 0.0
    res = engine.lifecycle(ev_id, params, db)
    assert res["use"] == 0.0


@pytest.mark.parametrize("ev_id", ["ev_car_in", "ev_2w_in"])
def test_higher_grid_ef_gives_higher_ev_use_phase(
    db: dict[str, pd.DataFrame], ev_id: str
) -> None:
    """Mandatory check 3: A higher grid emission factor strictly increases EV use-phase CO2e."""
    low = engine.calc_use(ev_id, Params(grid_ef_override=0.20), db)
    mid = engine.calc_use(ev_id, Params(grid_ef_override=0.70), db)
    high = engine.calc_use(ev_id, Params(grid_ef_override=1.10), db)
    assert 0.0 < low < mid < high

    # Also verify across real Indian states (clean hydro -> RE -> national -> heavy coal)
    hp = engine.calc_use(ev_id, Params(state="Himachal Pradesh"), db)
    ka = engine.calc_use(ev_id, Params(state="Karnataka"), db)
    ind = engine.calc_use(ev_id, Params(state="India Average"), db)
    jh = engine.calc_use(ev_id, Params(state="Jharkhand"), db)
    assert hp < ka < ind < jh


def test_bom_plus_battery_mass_within_kerb_mass_tolerance(
    db: dict[str, pd.DataFrame],
) -> None:
    """Mandatory check 4: BOM mass (+ est. battery pack mass) matches kerb mass within ±5%."""
    for vid in db["vehicles"]["vehicle_id"]:
        mb = engine.check_mass_balance(vid, db)
        assert abs(mb["diff_pct"]) <= MASS_BALANCE_TOLERANCE_PCT, (
            f"{vid}: modeled mass {mb['modeled_total_mass_kg']:.1f} kg vs "
            f"kerb {mb['kerb_mass_kg']:.1f} kg ({mb['diff_pct']:+.2f}%)"
        )


@pytest.mark.parametrize(
    "ev_id,ice_id,state",
    [
        ("ev_car_in", "petrol_car_in", "India Average"),
        ("ev_car_in", "petrol_car_in", "Karnataka"),
        ("ev_car_in", "diesel_car_in", "India Average"),
        ("ev_2w_in", "petrol_2w_in", "India Average"),
    ],
)
def test_break_even_positive_when_ev_build_higher_and_use_lower(
    db: dict[str, pd.DataFrame], ev_id: str, ice_id: str, state: str
) -> None:
    """Mandatory check 5: Break-even is positive when EV build > ICE build and EV use/km < ICE use/km."""
    p = Params(state=state)
    ev_build = engine.calc_build_footprint(ev_id, p, db)
    ice_build = engine.calc_build_footprint(ice_id, p, db)
    ev_slope = engine.calc_use_per_km(ev_id, p, db)
    ice_slope = engine.calc_use_per_km(ice_id, p, db)

    assert ev_build > ice_build
    assert ev_slope < ice_slope

    be = engine.break_even_km(ev_id, ice_id, p, db)
    assert be is not None and be > 0.0
    expected = (ev_build - ice_build) / (ice_slope - ev_slope)
    assert math.isclose(be, expected, rel_tol=1e-9)


def test_build_db_rejects_negative_value(tmp_path: Path) -> None:
    """Mandatory check 6a: build_db.py rejects a negative value and reports the bad row."""
    bad_dir = _copy_data_dir(tmp_path)
    mat_csv = bad_dir / "materials.csv"
    df = pd.read_csv(mat_csv)
    df.loc[0, "value"] = -2.5
    df.to_csv(mat_csv, index=False)

    with pytest.raises(build_db.DatabaseValidationError) as exc_info:
        build_db.build_database(bad_dir, tmp_path / "bad.db", verbose=False)

    msg = str(exc_info.value)
    assert "materials.csv" in msg
    assert "row 2" in msg
    assert not (tmp_path / "bad.db").exists()


def test_build_db_rejects_missing_source_id(tmp_path: Path) -> None:
    """Mandatory check 6b: build_db.py rejects an unknown source_id not in sources.csv."""
    bad_dir = _copy_data_dir(tmp_path)
    grid_csv = bad_dir / "grid.csv"
    df = pd.read_csv(grid_csv)
    df.loc[1, "source_id"] = "NONEXISTENT_SOURCE_999"
    df.to_csv(grid_csv, index=False)

    with pytest.raises(build_db.DatabaseValidationError) as exc_info:
        build_db.build_database(bad_dir, tmp_path / "bad.db", verbose=False)

    msg = str(exc_info.value)
    assert "grid.csv" in msg
    assert "NONEXISTENT_SOURCE_999" in msg
    assert not (tmp_path / "bad.db").exists()


# ---------------------------------------------------------------------------
# 2. Additional Strict Validator Edge Cases
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "table,col,bad_val,expected_substr",
    [
        ("materials", "quality", 6, "quality"),
        ("materials", "quality", 0, "quality"),
        ("materials", "quality", 3.5, "quality"),
        ("materials", "type", "guessed", "type"),
        ("grid", "td_loss", 1.0, "td_loss"),
        ("grid", "td_loss", -0.05, "td_loss"),
        ("eol", "value", 1.2, "value"),
        ("eol", "recycling_credit_factor", -1.0, "recycling_credit_factor"),
        ("bom", "material_id", "unobtainium", "unobtainium"),
        ("bom", "vehicle_id", "ghost_car", "ghost_car"),
        ("vehicles", "fuel_id", "jet_fuel", "jet_fuel"),
    ],
)
def test_build_db_rejects_invalid_constraints(
    tmp_path: Path, table: str, col: str, bad_val: object, expected_substr: str
) -> None:
    bad_dir = _copy_data_dir(tmp_path)
    csv_path = bad_dir / f"{table}.csv"
    df = pd.read_csv(csv_path)
    df[col] = df[col].astype(object)
    df.loc[0, col] = bad_val
    df.to_csv(csv_path, index=False)

    with pytest.raises(build_db.DatabaseValidationError) as exc_info:
        build_db.build_database(bad_dir, tmp_path / "bad.db", verbose=False)
    assert expected_substr in str(exc_info.value)


def test_build_db_rejects_missing_required_column(tmp_path: Path) -> None:
    bad_dir = _copy_data_dir(tmp_path)
    csv_path = bad_dir / "fuels.csv"
    df = pd.read_csv(csv_path).drop(columns=["quality"])
    df.to_csv(csv_path, index=False)

    with pytest.raises(build_db.DatabaseValidationError) as exc_info:
        build_db.build_database(bad_dir, tmp_path / "bad.db", verbose=False)
    assert "missing required columns" in str(exc_info.value)


def test_build_db_rejects_domain_cross_field_violations(tmp_path: Path) -> None:
    """build_db.py enforces transport share sums, fuel WTW sum, EV/ICE vehicle rules, and benchmark FKs."""
    # 1. Transport shares not summing to 1.0
    d1 = _copy_data_dir(tmp_path / "t1")
    tr = pd.read_csv(d1 / "transport.csv")
    tr.loc[0, "share"] = 0.20
    tr.to_csv(d1 / "transport.csv", index=False)
    with pytest.raises(build_db.DatabaseValidationError, match="modal shares sum"):
        build_db.build_database(d1, tmp_path / "t1.db", verbose=False)

    # 2. Fuels value mismatch with ttw + wtt
    d2 = _copy_data_dir(tmp_path / "t2")
    fu = pd.read_csv(d2 / "fuels.csv")
    fu.loc[0, "value"] = 5.00
    fu.to_csv(d2 / "fuels.csv", index=False)
    with pytest.raises(build_db.DatabaseValidationError, match="ttw_value \\+ wtt_value"):
        build_db.build_database(d2, tmp_path / "t2.db", verbose=False)

    # 3. EV with battery_kwh == 0 and ICE with battery_kwh > 0
    d3 = _copy_data_dir(tmp_path / "t3")
    veh = pd.read_csv(d3 / "vehicles.csv")
    veh.loc[veh["vehicle_id"] == "ev_car_in", "battery_kwh"] = 0.0
    veh.loc[veh["vehicle_id"] == "petrol_car_in", "battery_kwh"] = 10.0
    veh.to_csv(d3 / "vehicles.csv", index=False)
    with pytest.raises(build_db.DatabaseValidationError) as exc3:
        build_db.build_database(d3, tmp_path / "t3.db", verbose=False)
    assert "EV vehicle must have battery_kwh > 0" in str(exc3.value)
    assert "ICE vehicle must have battery_kwh == 0" in str(exc3.value)

    # 4. Comparison benchmark missing compare_vehicle_id
    d4 = _copy_data_dir(tmp_path / "t4")
    bm = pd.read_csv(d4 / "benchmarks.csv")
    bm.loc[bm["metric_type"] == "ev_reduction_pct", "compare_vehicle_id"] = ""
    bm.to_csv(d4 / "benchmarks.csv", index=False)
    with pytest.raises(build_db.DatabaseValidationError, match="requires a non-empty compare_vehicle_id"):
        build_db.build_database(d4, tmp_path / "t4.db", verbose=False)

    # 5. Missing required India Average grid row and green_steel material row
    d5 = _copy_data_dir(tmp_path / "t5")
    gr = pd.read_csv(d5 / "grid.csv")
    gr = gr[gr["state"] != "India Average"]
    gr.to_csv(d5 / "grid.csv", index=False)
    mat = pd.read_csv(d5 / "materials.csv")
    mat = mat[mat["material_id"] != "green_steel"]
    mat.to_csv(d5 / "materials.csv", index=False)
    with pytest.raises(build_db.DatabaseValidationError) as exc5:
        build_db.build_database(d5, tmp_path / "t5.db", verbose=False)
    assert "India Average" in str(exc5.value)
    assert "green_steel" in str(exc5.value)


def test_build_db_handles_utf8_bom_all_blank_notes_and_float_int_strings(tmp_path: Path) -> None:
    """build_db.py cleanly handles Excel UTF-8-BOM CSVs, all-blank string cols, and '4.0' quality strings."""
    clean_dir = _copy_data_dir(tmp_path / "clean")

    # Add UTF-8 BOM to sources.csv
    src_path = clean_dir / "sources.csv"
    src_path.write_bytes(b"\xef\xbb\xbf" + src_path.read_bytes())

    # Clear all notes in fuels.csv (pandas parses all-empty col as float64 NaN)
    fu = pd.read_csv(clean_dir / "fuels.csv")
    fu["notes"] = ""
    fu.to_csv(clean_dir / "fuels.csv", index=False)

    # Keep only single-vehicle benchmarks so compare_vehicle_id is 100% blank
    bm = pd.read_csv(clean_dir / "benchmarks.csv")
    bm = bm[bm["metric_type"] == "per_km_g_co2e"].copy()
    bm["compare_vehicle_id"] = ""
    bm.to_csv(clean_dir / "benchmarks.csv", index=False)

    # Verify _normalize_table handles string-typed '4.0' without ValueError
    mat_df = pd.read_csv(clean_dir / "materials.csv")
    mat_df["quality"] = mat_df["quality"].astype(float).astype(str)
    norm_mat = build_db._normalize_table("materials", mat_df)
    assert norm_mat["quality"].dtype.kind in ("i", "u")

    out_db = tmp_path / "clean.db"
    build_db.build_database(clean_dir, out_db, verbose=False)
    loaded = engine.load_db(out_db)
    assert loaded["fuels"]["notes"].tolist() == [""] * len(fu)
    assert all(v == "" for v in loaded["benchmarks"]["compare_vehicle_id"].tolist())
    # Validation & provenance explorer must run cleanly with zero 'None' strings
    val_df = validation.validate_benchmarks(loaded)
    assert len(val_df) == len(bm)
    all_dp = engine.get_all_data_points(loaded)
    assert not (all_dp["notes"] == "None").any()


# ---------------------------------------------------------------------------
# 3. Architecture & Core LCA Edge Cases
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "module_file", ["engine.py", "build_db.py", "analysis.py", "validation.py"]
)
def test_core_modules_have_no_streamlit_imports(module_file: str) -> None:
    """Core modules must never import streamlit."""
    tree = ast.parse((PROJECT_DIR / module_file).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("streamlit")
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("streamlit")


def test_break_even_none_on_coal_heavy_grid(db: dict[str, pd.DataFrame]) -> None:
    """In Jharkhand/West Bengal, EV car use-phase exceeds petrol -> break_even_km is None."""
    for dirty_state in ("Jharkhand", "West Bengal"):
        be = engine.break_even_km(
            "ev_car_in", "petrol_car_in", Params(state=dirty_state), db
        )
        assert be is None


def test_break_even_zero_when_ev_starts_lower_and_stays_lower(
    db: dict[str, pd.DataFrame],
) -> None:
    """Comparing EV 2W against Petrol Car: EV starts lower at km=0 and stays lower -> 0.0."""
    be = engine.break_even_km("ev_2w_in", "petrol_car_in", Params(state="India Average"), db)
    assert be == 0.0


def test_break_even_piecewise_midlife_battery_replacement(
    db: dict[str, pd.DataFrame],
) -> None:
    """Exact piecewise crossover logic with step-jump at lifetime_km / 2."""
    # Clean grid (Himachal Pradesh): EV is so far below ICE by 75,000 km that
    # even after the mid-life replacement jump it stays below ICE -> BE unchanged!
    be_hp_0 = engine.break_even_km(
        "ev_car_in", "petrol_car_in", Params(state="Himachal Pradesh", battery_replacements=0), db
    )
    be_hp_1 = engine.break_even_km(
        "ev_car_in", "petrol_car_in", Params(state="Himachal Pradesh", battery_replacements=1), db
    )
    assert be_hp_0 is not None and be_hp_1 is not None
    assert math.isclose(be_hp_0, be_hp_1, rel_tol=1e-9)

    # Moderate grid (Tamil Nadu): crosses at ~49.5k km before mid-life, jumps back
    # above ICE at 75,000 km, and permanently breaks even again at ~93.8k km!
    be_tn_0 = engine.break_even_km(
        "ev_car_in", "petrol_car_in", Params(state="Tamil Nadu", battery_replacements=0), db
    )
    be_tn_1 = engine.break_even_km(
        "ev_car_in", "petrol_car_in", Params(state="Tamil Nadu", battery_replacements=1), db
    )
    assert be_tn_0 is not None and be_tn_1 is not None
    assert be_tn_0 < 75000.0 < be_tn_1

    # Curve data includes exact step-jump at mid-life
    curve_out = engine.break_even_curve_data(
        "ev_car_in", "petrol_car_in", Params(state="Tamil Nadu", battery_replacements=1), db
    )
    assert curve_out["mid_life_km"] == 75000.0
    assert curve_out["replacement_jump_kg"] > 0.0
    curve = curve_out["curve"]
    mid_rows = curve[curve["km"] == 75000.0]
    assert len(mid_rows) == 2
    assert math.isclose(
        float(mid_rows["ev_kg_co2e"].iloc[1] - mid_rows["ev_kg_co2e"].iloc[0]),
        float(curve_out["replacement_jump_kg"]),
        rel_tol=1e-9,
    )


def test_break_even_two_spaced_replacements_and_explicit_max_km(
    db: dict[str, pd.DataFrame],
) -> None:
    """Two replacements occur at 1/3 and 2/3 lifetime with exact piecewise crossover & honored max_km."""
    # In Karnataka with 2 replacements (50k km and 100k km):
    # Jump #1 at 50k pushes EV above ICE -> recovers at ~65.6k km.
    # Jump #2 at 100k stays below ICE -> permanent break-even is ~65.6k km (between 50k and 100k)!
    p_ka2 = Params(state="Karnataka", battery_replacements=2)
    be_ka2 = engine.break_even_km("ev_car_in", "petrol_car_in", p_ka2, db)
    assert be_ka2 is not None
    assert 50000.0 < be_ka2 < 100000.0

    # Verify exact crossover value matches (delta_build_0 + 1 * (init_batt + repl_freight)) / delta_slope
    ev_b0 = engine.calc_build_footprint("ev_car_in", p_ka2, db)
    ice_b0 = engine.calc_build_footprint("petrol_car_in", p_ka2, db)
    init_batt = engine.calc_initial_battery("ev_car_in", p_ka2, db)
    repl_freight = engine.calc_replacement_pack_logistics("ev_car_in", p_ka2, db)
    per_jump = init_batt + repl_freight
    d_slope = engine.calc_use_per_km("petrol_car_in", p_ka2, db) - engine.calc_use_per_km(
        "ev_car_in", p_ka2, db
    )
    assert math.isclose(be_ka2, (ev_b0 - ice_b0 + per_jump) / d_slope, rel_tol=1e-9)

    # Curve emits two separate step-jumps at 50,000 km and 100,000 km (each = pack + inbound freight)
    curve_out = engine.break_even_curve_data("ev_car_in", "petrol_car_in", p_ka2, db)
    assert curve_out["replacement_kms"] == [50000.0, 100000.0]
    curve = curve_out["curve"]
    for jump_x in (50000.0, 100000.0):
        j_rows = curve[curve["km"] == jump_x]
        assert len(j_rows) == 2
        assert math.isclose(
            float(j_rows["ev_kg_co2e"].iloc[1] - j_rows["ev_kg_co2e"].iloc[0]),
            per_jump,
            rel_tol=1e-9,
        )

    # Explicit max_km must be strictly respected (even when be_km > max_km)
    p_ind1 = Params(state="India Average", battery_replacements=1)
    capped = engine.break_even_curve_data(
        "ev_car_in", "petrol_car_in", p_ind1, db, max_km=150000.0
    )
    assert capped["break_even_km"] is not None and capped["break_even_km"] > 150000.0
    assert math.isclose(float(capped["curve"]["km"].max()), 150000.0, rel_tol=1e-9)

    # Comparing two EVs with battery replacements includes both EVs' jumps
    be_ev_vs_ev = engine.break_even_km("ev_2w_in", "ev_car_in", Params(battery_replacements=1), db)
    assert be_ev_vs_ev == 0.0


def test_green_steel_blending_and_eol_credit(db: dict[str, pd.DataFrame]) -> None:
    """Green steel reduces material emissions linearly; EoL is non-positive and scales with recycling rate."""
    m0 = engine.calc_materials("ev_car_in", Params(green_steel_share=0.0), db)
    m50 = engine.calc_materials("ev_car_in", Params(green_steel_share=0.5), db)
    m100 = engine.calc_materials("ev_car_in", Params(green_steel_share=1.0), db)
    assert m100 < m50 < m0
    assert math.isclose(m50, 0.5 * (m0 + m100), rel_tol=1e-9)

    eol_zero = engine.calc_eol("ev_car_in", Params(recycling_rate_override=0.0), db)
    eol_base = engine.calc_eol("ev_car_in", Params(), db)
    eol_full = engine.calc_eol("ev_car_in", Params(recycling_rate_override=1.0), db)
    assert eol_zero == 0.0
    assert eol_full < eol_base < 0.0


def test_heterogeneous_comparison_and_ice_battery_isolation(
    db: dict[str, pd.DataFrame],
) -> None:
    """Default Params preserves per-vehicle lifetimes; EV battery override never leaks onto ICE."""
    comp = engine.compare(["petrol_car_in", "ev_car_in", "petrol_2w_in", "ev_2w_in"], Params(), db)
    lifetimes = dict(zip(comp["vehicle_id"], comp["lifetime_km"]))
    assert lifetimes["petrol_car_in"] == 150000.0
    assert lifetimes["ev_car_in"] == 150000.0
    assert lifetimes["petrol_2w_in"] == 75000.0
    assert lifetimes["ev_2w_in"] == 75000.0

    # Applying battery overrides to an ICE vehicle must leave battery CO2e = 0
    ice_batt = engine.calc_battery(
        "petrol_car_in", Params(battery_kwh=60.0, battery_replacements=2), db
    )
    assert ice_batt == 0.0


def test_invalid_params_and_unknown_ids_raise(db: dict[str, pd.DataFrame]) -> None:
    with pytest.raises(ValueError):
        engine.lifecycle("ev_car_in", Params(green_steel_share=1.2), db)
    with pytest.raises(ValueError):
        engine.lifecycle("ev_car_in", Params(lifetime_km=-500.0), db)
    with pytest.raises(ValueError):
        engine.lifecycle("ev_car_in", Params(battery_replacements=-1), db)
    with pytest.raises(ValueError):
        engine.lifecycle("ev_car_in", Params(recycling_rate_override=1.5), db)
    with pytest.raises(KeyError):
        engine.lifecycle("unknown_vehicle_id", Params(), db)
    with pytest.raises(KeyError):
        engine.lifecycle("ev_car_in", Params(state="Atlantis"), db)


# ---------------------------------------------------------------------------
# 4. Analysis (Monte Carlo & Sensitivity) and Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "vid,params",
    [
        ("petrol_car_in", Params()),
        ("ev_car_in", Params()),
        (
            "ev_car_in",
            Params(
                state="Karnataka",
                green_steel_share=0.6,
                battery_replacements=1,
                recycling_rate_override=0.8,
            ),
        ),
        ("ev_2w_in", Params(state="India Projected 2030")),
    ],
)
def test_monte_carlo_zero_noise_matches_engine_exactly(
    db: dict[str, pd.DataFrame], vid: str, params: Params
) -> None:
    """Vectorized Monte Carlo math must have zero drift vs engine.lifecycle()."""
    det = engine.lifecycle(vid, params, db)["total"]
    mc = analysis.monte_carlo(vid, params, n=50, db=db, zero_noise=True)
    assert math.isclose(mc["p50"], det, rel_tol=1e-9)
    assert math.isclose(mc["p5"], det, rel_tol=1e-9)
    assert math.isclose(mc["p95"], det, rel_tol=1e-9)


def test_monte_carlo_percentiles_and_quality_width(db: dict[str, pd.DataFrame]) -> None:
    mc = analysis.monte_carlo("ev_car_in", Params(), n=1000, db=db, seed=42)
    assert mc["p5"] < mc["p50"] < mc["p95"]
    assert abs(mc["p50"] - mc["deterministic_total"]) / mc["deterministic_total"] < 0.05

    # Compare India Average (Q5) vs synthetic India Projected 2040 (Q2) relative width
    mc_q5 = analysis.monte_carlo("ev_car_in", Params(state="India Average"), n=1000, db=db, seed=42)
    mc_q2 = analysis.monte_carlo("ev_car_in", Params(state="India Projected 2040"), n=1000, db=db, seed=42)
    rel_width_q5 = (mc_q5["p95"] - mc_q5["p5"]) / mc_q5["p50"]
    rel_width_q2 = (mc_q2["p95"] - mc_q2["p5"]) / mc_q2["p50"]
    assert rel_width_q2 > rel_width_q5

    # Low real_world_factor override must not be biased upward by a hardcoded 0.5 floor
    mc_low_rwf = analysis.monte_carlo("ev_car_in", Params(real_world_factor=0.3), n=500, db=db, seed=42)
    assert abs(mc_low_rwf["p50"] - mc_low_rwf["deterministic_total"]) / mc_low_rwf["deterministic_total"] < 0.06

    # Reject non-integer or boolean n
    with pytest.raises(ValueError):
        analysis.monte_carlo("ev_car_in", Params(), n=0, db=db)
    with pytest.raises(ValueError):
        analysis.monte_carlo("ev_car_in", Params(), n=True, db=db)  # type: ignore[arg-type]


def test_sensitivity_tornado_direction_and_immutability(db: dict[str, pd.DataFrame]) -> None:
    orig_grid_val = float(
        db["grid"].loc[db["grid"]["state"] == "India Average", "value"].iloc[0]
    )
    df = analysis.sensitivity("ev_car_in", "petrol_car_in", Params(), pct=0.2, db=db)

    assert len(df) >= 8
    assert df["swing_kg"].is_monotonic_decreasing
    # Higher grid EF (+20%) must reduce EV advantage; lower (-20%) must increase EV advantage
    grid_row = df[df["parameter"].str.contains("Grid Emission Factor")].iloc[0]
    assert grid_row["delta_low_kg"] > 0.0
    assert grid_row["delta_high_kg"] < 0.0

    # Real-World Adjustment Factor and Lifetime Distance must compute exact break-even (no NaN)
    for param_name in ("Real-World Adjustment Factor", "Lifetime Distance (km)"):
        row = df[df["parameter"] == param_name].iloc[0]
        assert pd.notna(row["break_even_low_km"])
        assert pd.notna(row["break_even_high_km"])

    # Caller's db must remain untouched
    after_grid_val = float(
        db["grid"].loc[db["grid"]["state"] == "India Average", "value"].iloc[0]
    )
    assert orig_grid_val == after_grid_val


def test_benchmark_validation_table_structure(db: dict[str, pd.DataFrame], tmp_path: Path) -> None:
    df = validation.validate_benchmarks(db)
    for col in (
        "metric",
        "metric_type",
        "our_result",
        "published_value",
        "percentage_difference",
        "explanation",
    ):
        assert col in df.columns
    assert len(df) >= 5
    assert df["our_result"].notna().all()
    assert df["explanation"].str.len().min() > 20
    # Must cover ICCT, TERI, and ITF
    sids = " ".join(df["source_id"].tolist())
    assert "ICCT" in sids and "TERI" in sids and "ITF" in sids

    # Break-even benchmark returning None (e.g., Jharkhand) must NOT render 'nan%' in explanation
    d_bm = _copy_data_dir(tmp_path / "bm")
    bm = pd.read_csv(d_bm / "benchmarks.csv")
    extra = bm.iloc[0].copy()
    extra["benchmark_id"] = "TEST_JH_BE"
    extra["metric"] = "Jharkhand Break-Even"
    extra["vehicle_id"] = "ev_car_in"
    extra["compare_vehicle_id"] = "petrol_car_in"
    extra["state"] = "Jharkhand"
    extra["metric_type"] = "break_even_km"
    extra["value"] = 100000.0
    extra["unit"] = "km"
    bm = pd.concat([bm, pd.DataFrame([extra])], ignore_index=True)
    bm.to_csv(d_bm / "benchmarks.csv", index=False)
    build_db.build_database(d_bm, tmp_path / "bm.db", verbose=False)
    vdf = validation.validate_benchmarks(engine.load_db(tmp_path / "bm.db"))
    jh_exp = str(vdf[vdf["benchmark_id"] == "TEST_JH_BE"].iloc[0]["explanation"])
    assert "nan%" not in jh_exp.lower()
    assert "No break-even" in jh_exp


# ---------------------------------------------------------------------------
# 5. Dynamic CSV Drop-In Extensibility (Pushkar Handoff Guarantee)
# ---------------------------------------------------------------------------


def test_dynamic_drop_in_new_vehicle_and_state(tmp_path: Path) -> None:
    """Adding a brand-new vehicle & state via CSV works end-to-end with zero code edits."""
    drop_dir = _copy_data_dir(tmp_path)

    base_summary = build_db.compute_summary_counts(
        {t: pd.read_csv(drop_dir / f"{t}.csv") for t in build_db.TABLE_BUILD_ORDER}
    )

    # Append a new state ("Assam") to grid.csv
    grid_df = pd.read_csv(drop_dir / "grid.csv")
    new_state = grid_df.iloc[0].copy()
    new_state["state"] = "Assam"
    new_state["scenario_type"] = "state"
    new_state["value"] = 0.65
    new_state["td_loss"] = 0.18
    new_state["geography"] = "Assam"
    grid_df = pd.concat([grid_df, pd.DataFrame([new_state])], ignore_index=True)
    grid_df.to_csv(drop_dir / "grid.csv", index=False)

    # Append a new EV sedan ("ev_sedan_in") to vehicles.csv and bom.csv (with balanced sedan steel mass)
    veh_df = pd.read_csv(drop_dir / "vehicles.csv")
    new_veh = veh_df[veh_df["vehicle_id"] == "ev_car_in"].iloc[0].copy()
    new_veh["vehicle_id"] = "ev_sedan_in"
    new_veh["vehicle_name"] = "Indian Electric Sedan (45 kWh)"
    new_veh["battery_kwh"] = 45.0
    new_veh["kerb_mass_kg"] = 1420.0
    veh_df = pd.concat([veh_df, pd.DataFrame([new_veh])], ignore_index=True)
    veh_df.to_csv(drop_dir / "vehicles.csv", index=False)

    bom_df = pd.read_csv(drop_dir / "bom.csv")
    sedan_bom = bom_df[bom_df["vehicle_id"] == "ev_car_in"].copy()
    sedan_bom["vehicle_id"] = "ev_sedan_in"
    sedan_bom.loc[sedan_bom["material_id"] == "steel", "value"] = (
        sedan_bom.loc[sedan_bom["material_id"] == "steel", "value"].astype(float) + 80.0
    )
    bom_df = pd.concat([bom_df, sedan_bom], ignore_index=True)
    bom_df.to_csv(drop_dir / "bom.csv", index=False)

    tmp_db = tmp_path / "lca.db"
    summary = build_db.build_database(drop_dir, tmp_db, verbose=False)
    assert summary["vehicles"] == base_summary["vehicles"] + 1
    assert summary["grid_states"] == base_summary["grid_states"] + 1

    loaded = engine.load_db(tmp_db)
    res = engine.lifecycle("ev_sedan_in", Params(state="Assam"), loaded)
    assert res["total"] > 0.0
    be = engine.break_even_km("ev_sedan_in", "petrol_car_in", Params(state="Assam"), loaded)
    assert be is not None and be > 0.0


# ---------------------------------------------------------------------------
# 6. Offline Streamlit Dashboard Smoke Tests (All 6 Views)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "view_name",
    [
        "1. Vehicle comparison",
        "2. Scenario lab",
        "3. State map",
        "4. Break-even chart",
        "5. Data explorer",
        "6. Export",
    ],
)
def test_streamlit_app_all_six_views_render_cleanly(view_name: str) -> None:
    """Smoke-test every single sidebar view offline using Streamlit AppTest."""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=20)
    at.run()
    assert not at.exception, f"Initial load failed: {at.exception}"

    # Switch sidebar navigation radio to the requested view
    nav_radio = at.sidebar.radio[0]
    nav_radio.set_value(view_name)
    at.run()
    assert not at.exception, f"View {view_name!r} raised exception: {at.exception}"


def test_streamlit_interactive_controls_across_views() -> None:
    """Verify interactive widgets (presets, overrides, battery replacements, filters) work cleanly."""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=20)
    at.run()
    assert not at.exception

    # View 1: switch preset to Two-Wheelers (2W)
    at.radio[0].set_value("Two-Wheelers (2W)")
    at.run()
    assert not at.exception

    # View 2: enable overrides & set battery replacement = 1
    at.sidebar.radio[0].set_value("2. Scenario lab")
    at.run()
    assert not at.exception
    at.radio[0].set_value(1)  # Mid-life battery replacements = 1
    for cb in at.checkbox:
        cb.set_value(True)
    at.run()
    assert not at.exception

    # View 3: switch EV to 2W -> ICE must auto-switch to 2W petrol scooter (not stay on petrol car!)
    at.sidebar.radio[0].set_value("3. State map")
    at.run()
    at.selectbox[0].set_value("ev_2w_in")
    at.run()
    assert at.selectbox[1].value == "petrol_2w_in"
    at.radio[0].set_value("Break-Even Distance (km)")
    at.run()
    assert not at.exception

    # View 4: switch EV to 2W -> ICE auto-switches to 2W; then switch back & test Jharkhand + 2 replacements
    at.sidebar.radio[0].set_value("4. Break-even chart")
    at.run()
    at.selectbox[0].set_value("ev_2w_in")
    at.run()
    assert at.selectbox[1].value == "petrol_2w_in"
    at.selectbox[0].set_value("ev_car_in")
    at.run()
    at.selectbox[2].set_value("Jharkhand")
    at.radio[0].set_value(2)
    at.run()
    assert not at.exception

    # View 5: enable Flagged only filter
    at.sidebar.radio[0].set_value("5. Data explorer")
    at.run()
    at.checkbox[0].set_value(True)
    at.run()
    assert not at.exception

    # View 6: verify Export view auto-switches ICE class and renders cleanly with 7 CSV exports
    at.sidebar.radio[0].set_value("6. Export")
    at.run()
    assert not at.exception
    at.selectbox[1].set_value("ev_2w_in")
    at.run()
    assert at.selectbox[2].value == "petrol_2w_in"
    assert not at.exception


def test_view3_offline_geojson_choropleth_with_state_aliases(
    db: dict[str, pd.DataFrame], tmp_path: Path
) -> None:
    """Verify View 3 offline GeoJSON choropleth handles Survey-of-India aliases like 'NCT of Delhi'."""
    import app as dashboard_app

    mock_geo = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"ST_NM": "Himachal Pradesh"},
                "geometry": {"type": "Polygon", "coordinates": [[[76, 31], [78, 31], [78, 33], [76, 33], [76, 31]]]},
            },
            {
                "type": "Feature",
                "properties": {"ST_NM": "Karnataka"},
                "geometry": {"type": "Polygon", "coordinates": [[[74, 12], [77, 12], [77, 16], [74, 16], [74, 12]]]},
            },
            {
                "type": "Feature",
                "properties": {"ST_NM": "Jharkhand"},
                "geometry": {"type": "Polygon", "coordinates": [[[83, 22], [87, 22], [87, 25], [83, 25], [83, 22]]]},
            },
            {
                "type": "Feature",
                "properties": {"ST_NM": "NCT of Delhi"},
                "geometry": {"type": "Polygon", "coordinates": [[[76.8, 28.4], [77.3, 28.4], [77.3, 28.9], [76.8, 28.9], [76.8, 28.4]]]},
            },
        ],
    }
    state_df = dashboard_app._compute_state_summary(
        db, "ev_car_in", "petrol_car_in", include_non_states=False, battery_replacements=0
    )
    fk = dashboard_app._find_geojson_state_key(mock_geo, set(state_df["state"].tolist()))
    assert fk == "properties.ST_NM"

    geo_norm, df_norm, norm_key = dashboard_app._prepare_geojson_choropleth(mock_geo, state_df, fk)
    assert norm_key == "properties._norm_state"
    geo_norm_states = {f["properties"]["_norm_state"] for f in geo_norm["features"]}
    assert "delhi" in geo_norm_states
    assert geo_norm_states.issubset(set(df_norm["_norm_state"].tolist()))

    # Execute actual View 3 choropleth branch inside Streamlit AppTest with local GeoJSON
    from streamlit.testing.v1 import AppTest

    geo_file = tmp_path / "india_states.geojson"
    attr_file = tmp_path / "india_states_attribution.txt"
    geo_file.write_text(json.dumps(mock_geo), encoding="utf-8")
    attr_file.write_text("Test Survey-of-India Offline GeoJSON", encoding="utf-8")

    snippet = (
        f"from pathlib import Path\n"
        f"import app, engine\n"
        f"app.GEOJSON_PATH = Path({str(geo_file)!r})\n"
        f"app.GEOJSON_ATTRIBUTION_PATH = Path({str(attr_file)!r})\n"
        f"app.render_view_3_state_map(engine.load_db())\n"
    )
    at_geo = AppTest.from_string(snippet, default_timeout=20)
    at_geo.run()
    assert not at_geo.exception, f"GeoJSON View 3 failed: {at_geo.exception}"
    captions = " ".join(c.value for c in at_geo.caption)
    assert "Test Survey-of-India Offline GeoJSON" in captions

    # Also verify choropleth Plotly figure JSON has zero external URLs and handles NaN break-even
    import plotly.express as px

    choro = px.choropleth(
        df_norm,
        geojson=geo_norm,
        locations="_norm_state",
        featureidkey=norm_key,
        hover_name="state",
        color="break_even_km",
        color_continuous_scale="RdYlGn_r",
    )
    choro.update_geos(fitbounds="locations", visible=False)
    choro_json = choro.to_json()
    assert "http://" not in choro_json and "https://" not in choro_json



# ---------------------------------------------------------------------------
# 7. Round 2 Upgrades: SQLite DDL/FKs, HEV, Dynamic Grid, CRN, Policy & Sandbox
# ---------------------------------------------------------------------------


def test_sqlite_ddl_constraints_and_provenance_view(tmp_path: Path) -> None:
    """SQLite DB enforces real PRIMARY KEY, FOREIGN KEY, CHECK constraints & exposes v_inventory_provenance."""
    import contextlib
    import sqlite3

    out_db = tmp_path / "ddl_test.db"
    summary = build_db.build_database(DATA_DIR, out_db, verbose=False)

    with contextlib.closing(sqlite3.connect(out_db)) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        assert conn.execute("PRAGMA foreign_key_check;").fetchall() == []
        view_count = conn.execute("SELECT COUNT(*) FROM v_inventory_provenance;").fetchone()[0]
        assert view_count == summary["total_data_points"]
        assert summary["lci_inventory_rows"] + summary["benchmarks"] == summary["total_data_points"]

        # Verify SQLite itself rejects unknown FK source_id
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO materials (material_id, material_name, category, value, unit, year, geography, source_id, quality, type, notes) "
                "VALUES ('bad_mat', 'Bad', 'metal', 1.0, 'kg CO2e/kg', 2024, 'India', 'NONEXISTENT_SRC', 3, 'adapted', '')"
            )
        # Verify SQLite itself rejects quality outside 1..5
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO materials (material_id, material_name, category, value, unit, year, geography, source_id, quality, type, notes) "
                "VALUES ('bad_q', 'BadQ', 'metal', 1.0, 'kg CO2e/kg', 2024, 'India', 'CEA_2025_V21', 7, 'adapted', '')"
            )
        # Verify SQLite itself rejects negative value
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO materials (material_id, material_name, category, value, unit, year, geography, source_id, quality, type, notes) "
                "VALUES ('bad_neg', 'BadNeg', 'metal', -1.0, 'kg CO2e/kg', 2024, 'India', 'CEA_2025_V21', 3, 'adapted', '')"
            )


def test_build_db_enforces_applies_to_class_fk_mass_balance_and_hev_rules(tmp_path: Path) -> None:
    """Validator catches unknown applies_to_class, >5% kerb-mass imbalance, and invalid HEV rows."""
    # 1. Unknown applies_to_class in processes.csv
    d1 = _copy_data_dir(tmp_path / "cls")
    proc = pd.read_csv(d1 / "processes.csv")
    proc.loc[0, "applies_to_class"] = "flying_saucer"
    proc.to_csv(d1 / "processes.csv", index=False)
    with pytest.raises(build_db.DatabaseValidationError, match="flying_saucer"):
        build_db.build_database(d1, tmp_path / "cls.db", verbose=False)

    # 2. Battery double-counting in BOM breaks ±5% kerb-mass balance
    d2 = _copy_data_dir(tmp_path / "mb")
    bom = pd.read_csv(d2 / "bom.csv")
    bom.loc[(bom["vehicle_id"] == "ev_car_in") & (bom["material_id"] == "steel"), "value"] = 850.0
    bom.to_csv(d2 / "bom.csv", index=False)
    with pytest.raises(build_db.DatabaseValidationError, match="mass balance failed"):
        build_db.build_database(d2, tmp_path / "mb.db", verbose=False)

    # 3. HEV with battery_kwh == 0 rejected
    d3 = _copy_data_dir(tmp_path / "hev")
    veh = pd.read_csv(d3 / "vehicles.csv")
    veh.loc[veh["vehicle_id"] == "hev_car_in", "battery_kwh"] = 0.0
    veh.to_csv(d3 / "vehicles.csv", index=False)
    with pytest.raises(build_db.DatabaseValidationError, match="HEV vehicle must have traction battery_kwh > 0"):
        build_db.build_database(d3, tmp_path / "hev.db", verbose=False)


def test_strict_backwards_compatibility_without_optional_columns(tmp_path: Path) -> None:
    """Drop-in CSVs following Pushkar's original 11-CSV schema (no optional cols) work seamlessly."""
    legacy_dir = _copy_data_dir(tmp_path / "legacy")

    # Strip optional columns from bom.csv and vehicles.csv
    bom = pd.read_csv(legacy_dir / "bom.csv").drop(columns=["component"], errors="ignore")
    bom.to_csv(legacy_dir / "bom.csv", index=False)

    veh = pd.read_csv(legacy_dir / "vehicles.csv").drop(
        columns=["nox_mg_per_km", "pm25_mg_per_km"], errors="ignore"
    )
    veh.to_csv(legacy_dir / "vehicles.csv", index=False)

    legacy_db_path = tmp_path / "legacy.db"
    summary = build_db.build_database(legacy_dir, legacy_db_path, verbose=False)
    assert summary["vehicles"] == len(veh)

    loaded = engine.load_db(legacy_db_path)
    assert "component" not in loaded["bom"].columns
    assert "nox_mg_per_km" not in loaded["vehicles"].columns

    # Engine optional helpers degrade cleanly
    assert engine.calc_component_breakdown("ev_car_in", Params(), loaded).empty
    assert engine.calc_air_quality_cobenefit("ev_car_in", Params(), loaded) is None

    # Full calculation, analytics, validation & JSON-LD run with zero errors
    comp = engine.compare(["petrol_car_in", "hev_car_in", "ev_car_in"], Params(), loaded)
    assert len(comp) == 3
    assert "nox_mg_per_km" not in comp.columns
    assert len(validation.validate_benchmarks(loaded)) >= 5
    cm = analysis.compare_monte_carlo("ev_car_in", "petrol_car_in", Params(), n=100, db=loaded)
    assert 0.0 <= cm["prob_ev_beats_ice"] <= 1.0
    assert len(engine.export_glad_jsonld(["ev_car_in"], Params(), loaded)["datasets"]) == 1

    # View 1 renders cleanly via AppTest against legacy DB without optional columns
    from streamlit.testing.v1 import AppTest

    snippet = (
        f"import app, engine\n"
        f"db = engine.load_db({str(legacy_db_path)!r})\n"
        f"app.render_view_1_comparison(db, {str(legacy_db_path)!r})\n"
    )
    at = AppTest.from_string(snippet, default_timeout=20)
    at.run()
    assert not at.exception, f"Legacy schema View 1 failed: {at.exception}"


def test_hev_powertrain_replacement_logistics_and_battery_override(db: dict[str, pd.DataFrame]) -> None:
    """HEV models traction battery + petrol fuel cleanly; EV replacement packs add inbound logistics."""
    # HEV has small traction battery & fuel use, stays isolated from EV battery sliders
    hev_base = engine.lifecycle("hev_car_in", Params(), db)
    assert hev_base["battery"] > 0.0
    assert hev_base["use"] > 0.0
    assert hev_base["eol"] < 0.0
    hev_over = engine.lifecycle("hev_car_in", Params(battery_kwh=60.0, battery_replacements=2), db)
    assert math.isclose(hev_base["battery"], hev_over["battery"], rel_tol=1e-9)
    assert math.isclose(hev_base["total"], hev_over["total"], rel_tol=1e-9)

    # battery_ef_override scales battery CO2e linearly for EV and HEV
    ev_re = engine.calc_battery("ev_car_in", Params(battery_ef_override=45.0), db)
    ev_coal = engine.calc_battery("ev_car_in", Params(battery_ef_override=105.0), db)
    assert math.isclose(ev_re, 35.0 * 45.0, rel_tol=1e-9)
    assert math.isclose(ev_coal, 35.0 * 105.0, rel_tol=1e-9)
    assert ev_re < ev_coal

    # Replacement battery adds inbound freight logistics without shifting km=0 build footprint
    log_0 = engine.calc_logistics("ev_car_in", Params(battery_replacements=0), db)
    log_1 = engine.calc_logistics("ev_car_in", Params(battery_replacements=1), db)
    assert log_1 > log_0
    in_per_t, _ = engine._transport_factors_per_tonne(db)
    batt_mass_t = engine.estimate_battery_mass_kg("ev_car_in", Params(), db) / 1000.0
    assert math.isclose(log_1 - log_0, batt_mass_t * in_per_t, rel_tol=1e-9)
    assert math.isclose(
        engine.calc_build_footprint("ev_car_in", Params(battery_replacements=0), db),
        engine.calc_build_footprint("ev_car_in", Params(battery_replacements=1), db),
        rel_tol=1e-9,
    )

    # Optional component breakdown sum equals materials + battery
    cb = engine.calc_component_breakdown("ev_car_in", Params(), db)
    assert not cb.empty
    ev_res = engine.lifecycle("ev_car_in", Params(), db)
    assert math.isclose(
        float(cb["emissions_kg"].sum()),
        ev_res["materials"] + ev_res["battery"],
        rel_tol=1e-9,
    )
    # Optional air quality co-benefit: EV is strictly 0 while petrol SUV > 0
    aq_ev = engine.calc_air_quality_cobenefit("ev_car_in", Params(), db)
    aq_suv = engine.calc_air_quality_cobenefit("petrol_suv_in", Params(), db)
    assert aq_ev is not None and aq_suv is not None
    assert aq_ev["lifetime_nox_kg"] == 0.0 and aq_ev["lifetime_pm25_g"] == 0.0
    assert aq_suv["lifetime_nox_kg"] > 0.0 and aq_suv["lifetime_pm25_g"] > 0.0


def test_dynamic_15yr_grid_math_and_piecewise_break_even(db: dict[str, pd.DataFrame]) -> None:
    """Dynamic 15-year CEA NEP grid decreases monotonically, lowers EV use, and solves exact piecewise BE."""
    sched = engine.get_dynamic_grid_schedule("India Average", Params(dynamic_grid=True), db)
    assert len(sched) == 15
    assert sched["gen_ef"].is_monotonic_decreasing
    assert sched["delivered_ef"].is_monotonic_decreasing

    ev_static = engine.lifecycle("ev_car_in", Params(state="India Average", dynamic_grid=False), db)
    ev_dyn = engine.lifecycle("ev_car_in", Params(state="India Average", dynamic_grid=True), db)
    assert ev_dyn["use"] < ev_static["use"]
    assert ev_dyn["total"] < ev_static["total"]

    # ICE and HEV are invariant to dynamic_grid
    for non_ev in ("petrol_suv_in", "hev_car_in"):
        r0 = engine.lifecycle(non_ev, Params(dynamic_grid=False), db)
        r1 = engine.lifecycle(non_ev, Params(dynamic_grid=True), db)
        assert math.isclose(r0["total"], r1["total"], rel_tol=1e-9)

    # Dynamic grid flips BEV vs HEV on India Average from no break-even to finite break-even < 150k km
    be_hev_static = engine.break_even_km("ev_car_in", "hev_car_in", Params(dynamic_grid=False), db)
    be_hev_dyn = engine.break_even_km("ev_car_in", "hev_car_in", Params(dynamic_grid=True), db)
    assert be_hev_static is None
    assert be_hev_dyn is not None and 0.0 < be_hev_dyn < 150000.0

    # Curve intersection at break-even km matches EV == ICE exactly
    out_dyn = engine.break_even_curve_data("ev_car_in", "petrol_suv_in", Params(state="Jharkhand", dynamic_grid=True), db)
    be_jh = out_dyn["break_even_km"]
    assert be_jh is not None and 0.0 < be_jh < 150000.0
    row_at_be = out_dyn["curve"][out_dyn["curve"]["km"].sub(be_jh).abs() < 1e-6].iloc[0]
    assert math.isclose(float(row_at_be["ev_kg_co2e"]), float(row_at_be["ice_kg_co2e"]), rel_tol=1e-6)

    # Zero grid_ef_override with dynamic_grid=True still gives exact 0.0 EV use phase
    assert engine.calc_use("ev_car_in", Params(grid_ef_override=0.0, dynamic_grid=True), db) == 0.0


def test_analysis_bug_fixes_td_isolation_blended_steel_and_mc_zero_noise(db: dict[str, pd.DataFrame]) -> None:
    """Verifies T&D isolation on India Average, blended steel sensitivity at 100%, and zero-noise MC."""
    # 1. Grid T&D Loss must NOT leak into ICE manufacturing on India Average
    sens = analysis.sensitivity("ev_car_in", "petrol_suv_in", Params(state="India Average"), pct=0.2, db=db)
    td_row = sens[sens["parameter"].str.contains("Grid T&D Loss")].iloc[0]
    assert math.isclose(float(td_row["ice_total_low_kg"]), float(td_row["ice_total_high_kg"]), rel_tol=1e-12)

    # 2. Blended Steel EF sensitivity stays active at green_steel_share == 1.0
    sens_gs = analysis.sensitivity("ev_car_in", "petrol_suv_in", Params(green_steel_share=1.0), pct=0.2, db=db)
    steel_row = sens_gs[sens_gs["parameter"].str.contains("Blended Steel Emission Factor")].iloc[0]
    assert float(steel_row["swing_kg"]) > 0.0

    # 3. Sensitivity respects battery_ef_override
    sens_bo = analysis.sensitivity("ev_car_in", "petrol_suv_in", Params(battery_ef_override=45.0), pct=0.2, db=db)
    batt_row = sens_bo[sens_bo["parameter"].str.contains("Battery Production EF")].iloc[0]
    assert float(batt_row["swing_kg"]) > 0.0

    # 4. Zero-noise Monte Carlo matches engine.lifecycle() across HEV, dynamic_grid & overrides
    for vid, p in [
        ("hev_car_in", Params()),
        ("ev_car_in", Params(dynamic_grid=True, battery_ef_override=45.0, battery_replacements=1)),
        ("ev_car_in", Params(grid_ef_override=0.045, green_steel_share=1.0)),
    ]:
        det = engine.lifecycle(vid, p, db)["total"]
        mc = analysis.monte_carlo(vid, p, n=30, db=db, zero_noise=True)
        assert math.isclose(float(mc["p50"]), det, rel_tol=1e-9)


def test_correlated_compare_monte_carlo_and_spearman_attribution(db: dict[str, pd.DataFrame]) -> None:
    """CRN compare_monte_carlo computes calibrated P(EV < Ref) and normalized Spearman variance drivers."""
    # Zero-noise matches deterministic savings identically
    cm0 = analysis.compare_monte_carlo("ev_car_in", "petrol_suv_in", Params(), n=25, db=db, zero_noise=True)
    det_sav = engine.lifecycle("petrol_suv_in", Params(), db)["total"] - engine.lifecycle("ev_car_in", Params(), db)["total"]
    assert math.isclose(float(cm0["savings_p50_kg"]), det_sav, rel_tol=1e-9)

    # Clean hydro grid -> ~100% probability EV beats SUV
    cm_hp = analysis.compare_monte_carlo("ev_car_in", "petrol_suv_in", Params(state="Himachal Pradesh"), n=500, db=db, seed=42)
    assert cm_hp["prob_ev_beats_ice_pct"] > 99.0

    # National grid -> high probability EV beats SUV and 2W EV beats petrol 2W
    cm_ind = analysis.compare_monte_carlo("ev_car_in", "petrol_suv_in", Params(state="India Average"), n=1000, db=db, seed=42)
    assert cm_ind["prob_ev_beats_ice_pct"] > 85.0
    assert cm_ind["savings_p5_t"] < cm_ind["savings_p50_t"] < cm_ind["savings_p95_t"]

    drv = cm_ind["variance_drivers"]
    assert not drv.empty
    assert math.isclose(float(drv["variance_share_pct"].sum()), 100.0, abs_tol=1.0)
    top3 = " ".join(drv.head(3)["driver"].tolist())
    assert "Grid" in top3 or "Fuel" in top3 or "Real-World" in top3


def test_inverse_target_solver_and_pm_edrive_roi(db: dict[str, pd.DataFrame]) -> None:
    """Inverse target solver hits exact target when plugged back; PM E-DRIVE ranks clean states highest."""
    target_g = 120.0
    target_be = 25000.0
    sol = analysis.solve_decarbonization_targets(
        "ev_car_in",
        "petrol_suv_in",
        Params(state="India Average"),
        target_ev_g_per_km=target_g,
        target_break_even_km=target_be,
        db=db,
    )
    it = sol["intensity_target"]
    assert it["grid_alone_achievable"]
    req_g = it["max_grid_gen_ef"]
    check_ev = engine.lifecycle("ev_car_in", Params(state="India Average", grid_ef_override=req_g), db)
    assert math.isclose(check_ev["per_km_g"], target_g, abs_tol=0.1)

    bt = sol["break_even_target"]
    assert bt["grid_alone_achievable"]
    be_check = engine.break_even_km(
        "ev_car_in", "petrol_suv_in", Params(state="India Average", grid_ef_override=bt["max_grid_gen_ef"]), db
    )
    assert be_check is not None and be_check <= target_be + 50.0

    # PM E-DRIVE 2W ROI
    pm = analysis.pm_edrive_abatement_analysis(
        "ev_2w_in", "petrol_2w_in", subsidy_inr=5000.0, budget_crore=2767.0, include_non_states=True, db=db
    )
    assert pm["tco2e_per_crore_inr"].is_monotonic_decreasing
    hp_roi = float(pm[pm["state"] == "Himachal Pradesh"]["tco2e_per_crore_inr"].iloc[0])
    jh_roi = float(pm[pm["state"] == "Jharkhand"]["tco2e_per_crore_inr"].iloc[0])
    assert hp_roi > jh_roi > 0.0

    # Invalid subsidy/budget rejected
    with pytest.raises(ValueError):
        analysis.pm_edrive_abatement_analysis("ev_2w_in", "petrol_2w_in", subsidy_inr=0.0, db=db)


def test_validation_pp_units_and_static_vs_dynamic_side_by_side(db: dict[str, pd.DataFrame]) -> None:
    """TERI EV reduction benchmark reports percentage points (pp) and shows Dynamic 15-Year Grid side-by-side."""
    vdf = validation.validate_benchmarks(db)
    assert "our_result_dynamic_15yr" in vdf.columns
    assert "diff_display" in vdf.columns
    assert "dynamic_diff_display" in vdf.columns

    teri_red = vdf[vdf["benchmark_id"] == "TERI_PV_EV_REDUCTION"].iloc[0]
    assert teri_red["diff_unit"] == "pp"
    assert str(teri_red["diff_display"]).endswith(" pp")
    assert "-55.7" not in str(teri_red["explanation"])
    assert float(teri_red["our_result_dynamic_15yr"]) > float(teri_red["our_result"])


def test_live_csv_sandbox_validator_and_iqr_mad_outliers(db: dict[str, pd.DataFrame]) -> None:
    """In-memory CSV sandbox accepts valid drop-ins, rejects bad rows, and flags 10x IQR/MAD typos."""
    # 1. Valid new state
    g_valid = db["grid"].copy()
    nr = g_valid[g_valid["state"] == "Andhra Pradesh"].iloc[0].copy()
    nr["state"] = "Assam"
    nr["geography"] = "Assam"
    nr["value"] = 0.65
    res_ok = build_db.audit_csv_sandbox("grid", pd.concat([g_valid, pd.DataFrame([nr])], ignore_index=True), base_tables=db)
    assert res_ok["valid"] is True
    assert res_ok["sandbox_db"] is not None
    assert "Assam" in res_ok["sandbox_db"]["grid"]["state"].tolist()

    # 2. Invalid row (negative + bad source_id)
    m_bad = db["materials"].copy()
    m_bad.loc[0, "value"] = -5.0
    m_bad.loc[1, "source_id"] = "FAKE_SRC"
    res_bad = build_db.audit_csv_sandbox("materials", m_bad, base_tables=db)
    assert res_bad["valid"] is False
    assert len(res_bad["errors"]) >= 2

    # 3. Schema-valid 10x typo caught by IQR/MAD statistical outlier detector
    m_out = db["materials"].copy()
    m_out.loc[m_out["material_id"] == "steel", "value"] = 55.0
    res_out = build_db.audit_csv_sandbox("materials", m_out, base_tables=db)
    assert res_out["valid"] is True
    assert len(res_out["outliers"]) >= 1
    assert any(o["item"] == "steel" for o in res_out["outliers"])


def test_glad_jsonld_zero_ecoinvent_and_offline_choropleth_nan_handling(db: dict[str, pd.DataFrame]) -> None:
    """GLAD JSON-LD is valid, CSVs have zero ecoinvent rows, and NaN break-even states render explicitly."""
    import app as dashboard_app

    # 1. GLAD / ILCD JSON-LD structure
    glad = engine.export_glad_jsonld(["petrol_suv_in", "hev_car_in", "ev_car_in"], Params(dynamic_grid=True), db)
    assert "@context" in glad and "datasets" in glad and len(glad["datasets"]) == 3
    assert all("UUID" in ds["dataSetInformation"] for ds in glad["datasets"])
    assert len(glad["sources"]) == len(db["sources"])

    # 2. ZERO ecoinvent mentions in any redistributed CSV file
    for csv_file in DATA_DIR.glob("*.csv"):
        txt = csv_file.read_text(encoding="utf-8").lower()
        assert "ecoinvent" not in txt, f"Proprietary ecoinvent mention found in {csv_file.name}"

    # 3. Offline choropleth renders NaN break-even states in dedicated dark-red trace (not blank holes)
    mock_geo = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"ST_NM": "Karnataka"}, "geometry": {"type": "Polygon", "coordinates": [[[74, 12], [77, 12], [77, 16], [74, 16], [74, 12]]]}},
            {"type": "Feature", "properties": {"ST_NM": "Jharkhand"}, "geometry": {"type": "Polygon", "coordinates": [[[83, 22], [87, 22], [87, 25], [83, 25], [83, 22]]]}},
            {"type": "Feature", "properties": {"ST_NM": "West Bengal"}, "geometry": {"type": "Polygon", "coordinates": [[[86, 22], [89, 22], [89, 26], [86, 26], [86, 22]]]}},
        ],
    }
    st_df = dashboard_app._compute_state_summary(db, "ev_car_in", "petrol_car_in", include_non_states=False, battery_replacements=0)
    fk = dashboard_app._find_geojson_state_key(mock_geo, set(st_df["state"].tolist()))
    geo_norm, df_norm, norm_key = dashboard_app._prepare_geojson_choropleth(mock_geo, st_df, fk)
    choro = dashboard_app._build_offline_choropleth(geo_norm, df_norm, norm_key, "break_even_km", "Break-Even Distance (km)")
    trace_names = [t.name for t in choro.data]
    assert any("Never Breaks Even" in str(n) for n in trace_names)
    choro_json = choro.to_json()
    assert "http://" not in choro_json and "https://" not in choro_json

    # 4. _render_flag_banner must NOT flag grid scenario when only ICE vehicles are selected
    from streamlit.testing.v1 import AppTest

    snippet = (
        "import app, engine\n"
        "from engine import Params\n"
        "db = engine.load_db()\n"
        "app._render_flag_banner(db, ['petrol_car_in', 'diesel_car_in'], Params(state='India Projected 2040'))\n"
    )
    at = AppTest.from_string(snippet, default_timeout=20)
    at.run()
    assert not at.exception
    md_text = " ".join(m.value for m in at.markdown)
    assert "Grid Scenario Flagged" not in md_text


@pytest.mark.parametrize(
    "view_name",
    [
        "7. Policy & target studio",
    ],
)
def test_streamlit_new_views_and_sandbox_buttons(view_name: str) -> None:
    """Smoke-test View 7 offline."""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=20)
    at.run()
    assert not at.exception
    at.sidebar.radio[0].set_value(view_name)
    at.run()
    assert not at.exception, f"View {view_name!r} failed: {at.exception}"


def test_streamlit_view2_delta_color_and_view5_sandbox_demos() -> None:
    """Verify View 2 negative advantage renders normal delta_color and View 5 sandbox buttons work."""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=20)
    at.run()

    # View 2: select Jharkhand (negative EV advantage vs petrol hatchback) and check delta_color="normal"
    at.sidebar.radio[0].set_value("2. Scenario lab")
    at.run()
    assert not at.exception
    at.selectbox[2].set_value("Jharkhand")
    at.run()
    assert not at.exception
    adv_metric = [m for m in at.metric if m.label == "EV Net Carbon Advantage"][0]
    assert adv_metric.delta.startswith("-")
    # Proto MetricColor: 0 == RED (delta_color="normal" on negative delta), 1 == GREEN
    assert adv_metric.proto.color == 0

    # View 5: click all 3 sandbox demo buttons (valid, bad, outlier) cleanly
    at.sidebar.radio[0].set_value("5. Data explorer")
    at.run()
    assert not at.exception
    for btn_idx in range(min(3, len(at.button))):
        at.button[btn_idx].click()
        at.run()
        assert not at.exception


# ---------------------------------------------------------------------------
# 8. Deep Adversarial Regression Tests (Review Fixes)
# ---------------------------------------------------------------------------


def test_fixed_grid_override_does_not_decay_under_dynamic_grid_and_preserves_sensitivity(
    db: dict[str, pd.DataFrame],
) -> None:
    """Explicit grid_ef_override (e.g., 100% Rooftop Solar 0.045) stays constant under dynamic_grid=True."""
    p_stat = Params(state="India Average", grid_ef_override=0.045, dynamic_grid=False)
    p_dyn = Params(state="India Average", grid_ef_override=0.045, dynamic_grid=True)

    # Rooftop solar must NOT decay along CEA's coal-grid schedule
    assert math.isclose(
        engine.calc_use("ev_car_in", p_stat, db),
        engine.calc_use("ev_car_in", p_dyn, db),
        rel_tol=1e-12,
    )
    sched = engine.get_dynamic_grid_schedule("India Average", p_dyn, db)
    assert (sched["gen_ef"] == 0.045).all()

    # Zero-noise Monte Carlo must match engine.lifecycle() identically for both
    mc_dyn_ov = analysis.monte_carlo("ev_car_in", p_dyn, n=25, db=db, zero_noise=True)
    det_dyn_ov = engine.lifecycle("ev_car_in", p_dyn, db)["total"]
    assert math.isclose(float(mc_dyn_ov["p50"]), det_dyn_ov, rel_tol=1e-9)

    # Sensitivity Grid EF with dynamic_grid=True (no override) still scales dynamically & isolates ICE
    for st in ("India Average", "India Projected 2030"):
        p_base = Params(state=st, dynamic_grid=True)
        ev_base = engine.lifecycle("ev_car_in", p_base, db)["total"]
        sens = analysis.sensitivity("ev_car_in", "petrol_suv_in", p_base, pct=0.2, db=db)
        g_row = sens[sens["parameter"].str.contains("Grid Emission Factor")].iloc[0]
        assert math.isclose(float(g_row["ice_total_low_kg"]), float(g_row["ice_total_high_kg"]), rel_tol=1e-12)
        assert math.isclose(
            0.5 * (float(g_row["ev_total_low_kg"]) + float(g_row["ev_total_high_kg"])),
            ev_base,
            rel_tol=1e-9,
        )

    # View 2 UI guard: selecting 100% Rooftop Solar disables Dynamic 15-Year Grid checkbox
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=20)
    at.run()
    at.sidebar.radio[0].set_value("2. Scenario lab")
    at.run()
    grid_sb = [sb for sb in at.selectbox if sb.label == "Charging Power Supply Preset"][0]
    grid_sb.set_value("100% Rooftop Solar (0.045 kg CO₂/kWh)")
    at.run()
    assert not at.exception
    dyn_cb = [cb for cb in at.checkbox if "Dynamic 15-Year" in cb.label][0]
    assert dyn_cb.disabled is True
    ev_m = [m for m in at.metric if m.label == "EV Lifecycle Total"][0]
    assert "8.54 t" in ev_m.value


def test_break_even_curve_exact_conservation_with_battery_replacements(
    db: dict[str, pd.DataFrame],
) -> None:
    """Cumulative break-even curve at lifetime_km equals lifecycle()['total'] - lifecycle()['eol'] exactly."""
    for dyn in (False, True):
        for repl in (0, 1, 2, 3, 4, 5):
            p = Params(state="India Average", battery_replacements=repl, dynamic_grid=dyn)
            lc = engine.lifecycle("ev_car_in", p, db)
            cd = engine.break_even_curve_data("ev_car_in", "petrol_suv_in", p, db, max_km=150000.0)
            curve_end = float(cd["curve"]["ev_kg_co2e"].iloc[-1])
            assert math.isclose(curve_end, lc["total"] - lc["eol"], rel_tol=1e-9), (
                f"Conservation gap for dyn={dyn}, repl={repl}: curve={curve_end} vs lc-eol={lc['total']-lc['eol']}"
            )


def test_outlier_detector_zero_false_positives_on_shipped_data_and_catches_typos(
    db: dict[str, pd.DataFrame],
) -> None:
    """Outlier detector respects unit/class peers, catches constant-group typos, and handles non-RangeIndex."""
    # 1. Shipped CSVs pass with zero false positives in sandbox audit
    for tbl in ("grid", "vehicles", "bom", "materials", "transport"):
        res = build_db.audit_csv_sandbox(tbl, db[tbl], base_tables=db)
        assert res["valid"] is True
        assert res["outliers"] == [], f"Unexpected false-positive outliers on shipped {tbl}: {res['outliers']}"

    # 2. Constant peer group [1, 1, 1, 1, 1, 999] must catch the 999x typo!
    df_const = pd.DataFrame(
        {
            "material_id": ["a", "b", "c", "d", "e", "typo"],
            "category": ["metal"] * 6,
            "unit": ["kg CO2e/kg"] * 6,
            "value": [1.0, 1.0, 1.0, 1.0, 1.0, 999.0],
        }
    )
    outs_const = build_db.detect_statistical_outliers("materials", df_const)
    assert len(outs_const) == 1 and outs_const[0]["item"] == "typo"

    # 3. Non-RangeIndex DataFrame reports true 1-indexed positional CSV row (row 2, not row 12)
    df_nonrange = db["materials"].copy()
    df_nonrange.index = [10, 20, 30, 40, 50, 60, 70, 80, 90]
    df_nonrange.loc[10, "value"] = 55.0
    outs_nr = build_db.detect_statistical_outliers("materials", df_nonrange)
    assert any(o["item"] == "steel" and o["csv_row"] == 2 for o in outs_nr)


def test_target_solver_hardening_non_ev_clean_grid_and_2030_td(
    db: dict[str, pd.DataFrame],
) -> None:
    """Target solver rejects grid lever for non-EVs, expands upper bounds dynamically, and uses DB 2030 T&D."""
    # 1. Non-EV (HEV) must NOT claim a grid EF lever
    sol_hev = analysis.solve_decarbonization_targets(
        "hev_car_in", "petrol_suv_in", Params(), target_ev_g_per_km=120.0, target_break_even_km=30000.0, db=db
    )
    assert sol_hev["intensity_target"]["max_grid_gen_ef"] is None
    assert sol_hev["intensity_target"]["grid_alone_achievable"] is False
    assert sol_hev["break_even_target"]["max_grid_gen_ef"] is None
    assert sol_hev["break_even_target"]["grid_alone_achievable"] is False

    # 2. Clean state (Himachal Pradesh) expands battery EF search beyond 250 kg/kWh (never caps silently)
    sol_hp = analysis.solve_decarbonization_targets(
        "ev_car_in", "petrol_suv_in", Params(state="Himachal Pradesh"), target_ev_g_per_km=120.0, target_break_even_km=100000.0, db=db
    )
    assert sol_hp["break_even_target"]["max_battery_ef_kg_kwh"] > 250.0
    assert sol_hp["intensity_target"]["min_green_steel_share_pct"] == 0.0

    # 3. Deep unachievable steel-only target never reports negative tCO2e/tfs
    sol_deep = analysis.solve_decarbonization_targets(
        "ev_car_in", "petrol_suv_in", Params(state="India Average"), target_ev_g_per_km=120.0, db=db
    )
    assert sol_deep["intensity_target"]["steel_alone_achievable"] is False
    assert sol_deep["intensity_target"]["required_steel_ef_t_per_tfs"] is None

    # 4. 2030 combined package uses India Projected 2030's own DB T&D loss (invariant to starting state)
    sol_jh = analysis.solve_decarbonization_targets(
        "ev_car_in", "petrol_suv_in", Params(state="Jharkhand"), target_ev_g_per_km=120.0, db=db
    )
    assert math.isclose(
        sol_jh["intensity_target"]["combined_2030_re_g_per_km"],
        sol_deep["intensity_target"]["combined_2030_re_g_per_km"],
        rel_tol=1e-9,
    )


def test_cng_drop_in_vehicle_and_hardened_sqlite_ddl_and_glad_uuids(
    db: dict[str, pd.DataFrame], tmp_path: Path
) -> None:
    """CNG drop-in vehicle works end-to-end; SQLite DDL enforces domain CHECKs; GLAD UUIDs vary by Params."""
    import contextlib
    import sqlite3

    # 1. Hardened SQLite DDL rejects invalid EoL > 1, fuels WTW mismatch, and EV with battery_kwh == 0
    out_db = tmp_path / "hard_ddl.db"
    build_db.build_database(DATA_DIR, out_db, verbose=False)
    with contextlib.closing(sqlite3.connect(out_db)) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO eol (material_id, recycling_credit_factor, value, unit, year, geography, source_id, quality, type, notes) "
                "VALUES ('bad_eol', 1.0, 1.5, 'fraction', 2025, 'India', 'CPCB_ELV_2025', 3, 'adapted', '')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO fuels (fuel_id, fuel_name, ttw_value, wtt_value, value, unit, year, geography, source_id, quality, type, notes) "
                "VALUES ('bad_fuel', 'Bad', 2.0, 0.5, 9.0, 'kg CO2e/L', 2024, 'India', 'ICCT_INDIA_PV_2021', 3, 'adapted', '')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO vehicles (vehicle_id, vehicle_name, vehicle_class, powertrain, fuel_id, kerb_mass_kg, battery_kwh, default_lifetime_km, real_world_factor, value, unit, year, geography, source_id, quality, type, notes) "
                "VALUES ('bad_ev', 'BadEV', 'passenger_car', 'EV', 'electricity', 1200, 0.0, 150000, 1.18, 13.5, 'kWh/100km', 2024, 'India', 'ICCT_INDIA_PV_2021', 3, 'adapted', '')"
            )

    # 2. GLAD JSON-LD UUIDs differ when scenario levers (green_steel_share / battery_ef_override) differ
    g1 = engine.export_glad_jsonld(["ev_car_in"], Params(green_steel_share=0.0), db)
    g2 = engine.export_glad_jsonld(["ev_car_in"], Params(green_steel_share=1.0), db)
    assert g1["datasets"][0]["dataSetInformation"]["UUID"] != g2["datasets"][0]["dataSetInformation"]["UUID"]

    # 3. CNG drop-in vehicle end-to-end
    cng_dir = _copy_data_dir(tmp_path / "cng")
    veh = pd.read_csv(cng_dir / "vehicles.csv")
    cng_v = veh[veh["vehicle_id"] == "petrol_car_in"].iloc[0].copy()
    cng_v["vehicle_id"] = "cng_car_in"
    cng_v["vehicle_name"] = "Indian CNG Hatchback"
    cng_v["fuel_id"] = "cng"
    cng_v["kerb_mass_kg"] = 1110.0
    cng_v["value"] = 3.80
    cng_v["unit"] = "kg/100km"
    pd.concat([veh, pd.DataFrame([cng_v])], ignore_index=True).to_csv(cng_dir / "vehicles.csv", index=False)

    bom = pd.read_csv(cng_dir / "bom.csv")
    cng_b = bom[bom["vehicle_id"] == "petrol_car_in"].copy()
    cng_b["vehicle_id"] = "cng_car_in"
    cng_b.loc[cng_b["material_id"] == "steel", "value"] = cng_b.loc[cng_b["material_id"] == "steel", "value"].astype(float) + 60.0
    pd.concat([bom, cng_b], ignore_index=True).to_csv(cng_dir / "bom.csv", index=False)

    cng_db_path = tmp_path / "cng.db"
    build_db.build_database(cng_dir, cng_db_path, verbose=False)
    cng_db = engine.load_db(cng_db_path)
    res_cng = engine.lifecycle("cng_car_in", Params(), cng_db)
    assert res_cng["use"] > 0.0 and res_cng["total"] > 0.0
    mc_cng = analysis.compare_monte_carlo("ev_car_in", "cng_car_in", Params(), n=100, db=cng_db)
    assert 0.0 <= mc_cng["prob_ev_beats_ice"] <= 1.0


def test_minimal_legacy_csv_renders_all_8_views_and_sandbox_and_policy_cleanly(
    tmp_path: Path,
) -> None:
    """Minimal legacy Pushkar CSVs (no optional cols, no Andhra Pradesh, zero state rows) never crash any view."""
    from streamlit.testing.v1 import AppTest

    min_dir = _copy_data_dir(tmp_path / "min_legacy")
    veh = pd.read_csv(min_dir / "vehicles.csv").drop(columns=["nox_mg_per_km", "pm25_mg_per_km"], errors="ignore")
    veh = veh[~veh["vehicle_id"].isin(["petrol_suv_in", "hev_car_in"])]
    veh.to_csv(min_dir / "vehicles.csv", index=False)

    bom = pd.read_csv(min_dir / "bom.csv").drop(columns=["component"], errors="ignore")
    bom = bom[bom["vehicle_id"].isin(veh["vehicle_id"])]
    bom.to_csv(min_dir / "bom.csv", index=False)

    # Keep ONLY India Average (0 state rows!) to test extreme minimal grid fallback
    grid = pd.read_csv(min_dir / "grid.csv")
    grid = grid[grid["state"] == "India Average"]
    grid.to_csv(min_dir / "grid.csv", index=False)

    bm = pd.read_csv(min_dir / "benchmarks.csv")
    bm = bm[bm["state"] == "India Average"]
    bm.to_csv(min_dir / "benchmarks.csv", index=False)

    min_db = tmp_path / "min_legacy.db"
    build_db.build_database(min_dir, min_db, verbose=False)

    snippet = (
        f"from pathlib import Path\n"
        f"import app\n"
        f"app.DEFAULT_DB_PATH = Path({str(min_db)!r})\n"
        f"app.main()\n"
    )
    at = AppTest.from_string(snippet, default_timeout=25)
    at.run()
    assert not at.exception, f"Initial load failed on minimal legacy DB: {at.exception}"

    for view_name in (
        "1. Vehicle comparison",
        "2. Scenario lab",
        "3. State map",
        "4. Break-even chart",
        "5. Data explorer",
        "6. Export",
        "7. Policy & target studio",
    ):
        at.sidebar.radio[0].set_value(view_name)
        at.run()
        assert not at.exception, f"View {view_name!r} crashed on minimal legacy DB: {at.exception}"
        if view_name == "5. Data explorer":
            # All 4 sandbox buttons (Valid, Bad, Outlier, Reset) must execute cleanly!
            for idx in range(min(4, len(at.button))):
                at.button[idx].click()
                at.run()
                assert not at.exception, f"View 5 sandbox button {idx} crashed on minimal legacy DB: {at.exception}"


def test_battery_replacements_up_to_5_and_rule6_7view_text() -> None:
    """Verify Rule 6 says 7-view dashboard and Views 2/3/4 handle 5 battery replacements cleanly."""
    from streamlit.testing.v1 import AppTest

    import app

    r6_df = app._build_rule6_disclosure_df()
    st_role = r6_df.loc[r6_df["component"] == "streamlit", "role"].iloc[0]
    assert "7-view" in st_role and "8-view" not in st_role

    at = AppTest.from_file(str(PROJECT_DIR / "app.py"), default_timeout=25)
    at.run()
    assert not at.exception

    # View 2: Battery Replacements Over Lifetime -> 5
    at.sidebar.radio[0].set_value("2. Scenario lab")
    at.run()
    assert not at.exception
    repl_radios_v2 = [r for r in at.radio if "Battery Replacements" in r.label]
    assert repl_radios_v2, "Expected Battery Replacements radio in View 2"
    repl_radios_v2[0].set_value(5)
    at.run()
    assert not at.exception

    # View 3: Battery replacements selectbox -> 5
    at.sidebar.radio[0].set_value("3. State map")
    at.run()
    assert not at.exception
    map_repl_sb = [sb for sb in at.selectbox if sb.label == "Battery replacements"]
    assert map_repl_sb, "Expected Battery replacements selectbox in View 3"
    map_repl_sb[0].set_value(5)
    at.run()
    assert not at.exception

    # View 4: Battery Replacements radio -> 5 (must render compact R1..R5 caption cleanly)
    at.sidebar.radio[0].set_value("4. Break-even chart")
    at.run()
    assert not at.exception
    repl_radios_v4 = [r for r in at.radio if "Battery Replacements" in r.label]
    assert repl_radios_v4, "Expected Battery Replacements radio in View 4"
    repl_radios_v4[0].set_value(5)
    at.run()
    assert not at.exception
    assert any("R1–R5" in c.value for c in at.caption)
