"""Green Auto India — 100% Offline Interactive Automotive LCA Dashboard.

Run locally offline with:
    streamlit run app.py

Implements all six views required by GreenAutoIndia_Code_Specification.pdf
plus our Policy & Target Studio module:
  1. Vehicle comparison (stacked lifecycle bars, t/g-per-km toggle, dynamic grid, MC P50 CI, optional component & air-quality panels)
  2. Scenario lab (live Params incl. Grid/Solar & Local-vs-Imported Battery levers, Tornado, CRN P(EV<ICE) & Spearman attribution)
  3. State map (side-by-side 100% offline India State Heatmap Choropleth + sorted state ranking bar chart)
  4. Break-even chart (exact piecewise cumulative CO2e vs km with battery replacement step-jumps & Dynamic 15-Year Grid)
  5. Data explorer (provenance table with secondary numeric audit columns, Static vs Dynamic Slide 12 validation, Mass Balance, Live CSV Sandbox)
  6. Export (one-click CSV downloads, Competition Rule 6 Disclosure CSV/MD & GLAD/ILCD JSON-LD)
  7. Policy & target studio (Inverse Decarbonization Target Solver + MHI PM E-DRIVE Carbon-Abatement ROI Allocator)
"""

from __future__ import annotations

import importlib.metadata
import io
import json
import platform
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import plotly
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import analysis
import build_db
import engine
import validation
from engine import DEFAULT_DB_PATH, Params

PROJECT_DIR = Path(__file__).resolve().parent
DATA_DIR = PROJECT_DIR / "data"
GEOJSON_PATH = DATA_DIR / "india_states.geojson"
GEOJSON_ATTRIBUTION_PATH = DATA_DIR / "india_states_attribution.txt"

STAGE_LABELS = {
    "materials": "Materials (Glider BOM)",
    "manufacturing": "Manufacturing & Assembly",
    "battery": "Battery Production & Repl.",
    "logistics": "Inbound & Outbound Logistics",
    "use": "Use Phase (Fuel / Grid)",
    "eol": "End-of-Life Recycling Credit",
}

STAGE_COLORS = {
    "materials": "#3B6E8C",
    "manufacturing": "#6B8FA3",
    "battery": "#E07A5F",
    "logistics": "#9C89B8",
    "use": "#D1495B",
    "eol": "#2A9D8F",
}

GRID_EF_PRESETS: dict[str, float | None] = {
    "State Grid (Database)": None,
    "100% Rooftop Solar (0.045 kg CO₂/kWh)": 0.045,
    "Custom Grid EF": -1.0,
}

BATTERY_EF_PRESETS: dict[str, float | None] = {
    "Database Default (Imported East Asia: 88 / 92 kg/kWh)": None,
    "Indian Gigafactory — Current Grid (105 kg CO₂e/kWh)": 105.0,
    "Indian Gigafactory — 50% RE (72 kg CO₂e/kWh)": 72.0,
    "Indian Gigafactory — 100% RE (45 kg CO₂e/kWh)": 45.0,
    "Custom Battery EF": -1.0,
}


def _configure_page() -> None:
    """Apply Streamlit page config and offline CSS styling inside main()."""
    st.set_page_config(
        page_title="Green Auto India — Automotive LCA Prototype",
        page_icon="🌿",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    # Subtle offline CSS styling (zero external fonts or CDN imports)
    st.markdown(
        """
        <style>
        .flag-badge {
            display: inline-block;
            background-color: #FFF3CD;
            color: #7A4F01;
            border: 1px solid #F0C36D;
            border-radius: 6px;
            padding: 4px 10px;
            font-size: 0.85rem;
            font-weight: 600;
            margin: 2px 4px 6px 0;
        }
        .ok-badge {
            display: inline-block;
            background-color: #E6F4EA;
            color: #137333;
            border: 1px solid #A8DAB5;
            border-radius: 6px;
            padding: 4px 10px;
            font-size: 0.85rem;
            font-weight: 600;
            margin: 2px 4px 6px 0;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _db_mtime_ns(db_path_str: str) -> int:
    """Return file mtime_ns so Streamlit cache invalidates immediately when lca.db is rebuilt."""
    p = Path(db_path_str)
    return p.stat().st_mtime_ns if p.exists() else 0


@st.cache_data
def _load_cached_db_versioned(db_path_str: str, mtime_ns: int) -> dict[str, pd.DataFrame]:
    del mtime_ns
    return engine.load_db(db_path_str)


def load_cached_db(db_path_str: str) -> dict[str, pd.DataFrame]:
    """Load SQLite tables once per DB revision and cache in memory across reruns."""
    return _load_cached_db_versioned(db_path_str, _db_mtime_ns(db_path_str))


@st.cache_data
def _cached_all_data_points_versioned(db_path_str: str, mtime_ns: int) -> pd.DataFrame:
    db = _load_cached_db_versioned(db_path_str, mtime_ns)
    return engine.get_all_data_points(db)


def cached_all_data_points(db_path_str: str) -> pd.DataFrame:
    return _cached_all_data_points_versioned(db_path_str, _db_mtime_ns(db_path_str))


@st.cache_data
def _cached_benchmarks_versioned(db_path_str: str, mtime_ns: int) -> pd.DataFrame:
    db = _load_cached_db_versioned(db_path_str, mtime_ns)
    return validation.validate_benchmarks(db)


def cached_benchmarks(db_path_str: str) -> pd.DataFrame:
    return _cached_benchmarks_versioned(db_path_str, _db_mtime_ns(db_path_str))


@st.cache_data
def _cached_monte_carlo_versioned(
    db_path_str: str,
    mtime_ns: int,
    vehicle_ids: tuple[str, ...],
    state: str,
    lifetime_km: float | None,
    battery_kwh: float | None,
    recycling_rate_override: float | None,
    green_steel_share: float,
    battery_replacements: int,
    real_world_factor: float | None,
    n: int = 1000,
    grid_ef_override: float | None = None,
    battery_ef_override: float | None = None,
    dynamic_grid: bool = False,
) -> dict[str, dict[str, Any]]:
    db = _load_cached_db_versioned(db_path_str, mtime_ns)
    p = Params(
        state=state,
        lifetime_km=lifetime_km,
        battery_kwh=battery_kwh,
        recycling_rate_override=recycling_rate_override,
        green_steel_share=green_steel_share,
        battery_replacements=battery_replacements,
        real_world_factor=real_world_factor,
        grid_ef_override=grid_ef_override,
        battery_ef_override=battery_ef_override,
        dynamic_grid=dynamic_grid,
    )
    return {
        vid: analysis.monte_carlo(vid, p, n=n, db=db, seed=42)
        for vid in vehicle_ids
    }


def cached_monte_carlo(
    db_path_str: str,
    vehicle_ids: tuple[str, ...],
    state: str,
    lifetime_km: float | None,
    battery_kwh: float | None,
    recycling_rate_override: float | None,
    green_steel_share: float,
    battery_replacements: int,
    real_world_factor: float | None,
    n: int = 1000,
    grid_ef_override: float | None = None,
    battery_ef_override: float | None = None,
    dynamic_grid: bool = False,
) -> dict[str, dict[str, Any]]:
    return _cached_monte_carlo_versioned(
        db_path_str,
        _db_mtime_ns(db_path_str),
        vehicle_ids,
        state,
        lifetime_km,
        battery_kwh,
        recycling_rate_override,
        green_steel_share,
        battery_replacements,
        real_world_factor,
        n,
        grid_ef_override,
        battery_ef_override,
        dynamic_grid,
    )


@st.cache_data
def _cached_compare_monte_carlo_versioned(
    db_path_str: str,
    mtime_ns: int,
    ev_id: str,
    ice_id: str,
    state: str,
    lifetime_km: float | None,
    battery_kwh: float | None,
    recycling_rate_override: float | None,
    green_steel_share: float,
    battery_replacements: int,
    real_world_factor: float | None,
    grid_ef_override: float | None = None,
    battery_ef_override: float | None = None,
    dynamic_grid: bool = False,
    n: int = 1000,
) -> dict[str, Any]:
    db = _load_cached_db_versioned(db_path_str, mtime_ns)
    p = Params(
        state=state,
        lifetime_km=lifetime_km,
        battery_kwh=battery_kwh,
        recycling_rate_override=recycling_rate_override,
        green_steel_share=green_steel_share,
        battery_replacements=battery_replacements,
        real_world_factor=real_world_factor,
        grid_ef_override=grid_ef_override,
        battery_ef_override=battery_ef_override,
        dynamic_grid=dynamic_grid,
    )
    return analysis.compare_monte_carlo(ev_id, ice_id, p, n=n, db=db, seed=42)


def cached_compare_monte_carlo(
    db_path_str: str,
    ev_id: str,
    ice_id: str,
    state: str,
    lifetime_km: float | None,
    battery_kwh: float | None,
    recycling_rate_override: float | None,
    green_steel_share: float,
    battery_replacements: int,
    real_world_factor: float | None,
    grid_ef_override: float | None = None,
    battery_ef_override: float | None = None,
    dynamic_grid: bool = False,
    n: int = 1000,
) -> dict[str, Any]:
    return _cached_compare_monte_carlo_versioned(
        db_path_str,
        _db_mtime_ns(db_path_str),
        ev_id,
        ice_id,
        state,
        lifetime_km,
        battery_kwh,
        recycling_rate_override,
        green_steel_share,
        battery_replacements,
        real_world_factor,
        grid_ef_override,
        battery_ef_override,
        dynamic_grid,
        n,
    )


def _default_index(options: list[str], preferred: str) -> int:
    return options.index(preferred) if preferred in options else 0


def _reference_vehicle_options(db: dict[str, pd.DataFrame]) -> list[str]:
    """Return non-EV reference vehicles (ICE and HEV)."""
    veh_df = db["vehicles"]
    return veh_df[veh_df["powertrain"].isin(["ICE", "HEV"])]["vehicle_id"].tolist()


def _default_ice_for_ev(
    ev_id: str, ice_options: list[str], db: dict[str, pd.DataFrame]
) -> str:
    """Choose a same-class ICE petrol baseline for any EV model."""
    ev_class = str(engine.get_vehicle_row(ev_id, db)["vehicle_class"])
    veh_df = db["vehicles"]
    same_class_ice = veh_df[
        (veh_df["powertrain"] == "ICE") & (veh_df["vehicle_class"] == ev_class)
    ]
    petrol_same = same_class_ice[same_class_ice["fuel_id"] == "petrol"]
    if not petrol_same.empty:
        return str(petrol_same.iloc[0]["vehicle_id"])
    if not same_class_ice.empty:
        return str(same_class_ice.iloc[0]["vehicle_id"])
    return ice_options[0]


def _vehicle_label_map(db: dict[str, pd.DataFrame]) -> dict[str, str]:
    veh = db["vehicles"]
    return {
        str(r["vehicle_id"]): f"{r['vehicle_name']} ({r['powertrain']})"
        for _, r in veh.iterrows()
    }


def _check_cross_class_warning(
    ev_id: str, ref_id: str, db: dict[str, pd.DataFrame]
) -> None:
    """Warn clearly whenever two compared vehicles have mismatched default lifetimes."""
    ev_row = engine.get_vehicle_row(ev_id, db)
    ref_row = engine.get_vehicle_row(ref_id, db)
    ev_life = float(ev_row["default_lifetime_km"])
    ref_life = float(ref_row["default_lifetime_km"])
    if abs(ev_life - ref_life) > 1.0:
        st.warning(
            f"**Cross-Class Lifetime Mismatch:** `{ev_row['vehicle_name']}` uses a "
            f"**{ev_life:,.0f} km** default lifetime whereas `{ref_row['vehicle_name']}` uses "
            f"**{ref_life:,.0f} km**. Total lifetime tonne savings are not apples-to-apples "
            f"across classes — prefer per-km intensity (`g CO₂e/km`) or match vehicle classes."
        )


def _render_flag_banner(
    db: dict[str, pd.DataFrame],
    vehicle_ids: list[str],
    params: Params,
) -> None:
    """Display a visible transparency tag whenever synthetic or Q<=2 data is used.

    Only shows the Grid Scenario Flagged badge when at least one selected vehicle
    uses grid electricity (``EV`` or ``PHEV``).
    """
    uses_grid_elec = any(
        str(engine.get_vehicle_row(vid, db)["powertrain"]) in {"EV", "PHEV"}
        for vid in vehicle_ids
    )
    grid_row = engine.get_grid_row(params.state, db)
    grid_flagged = (
        str(grid_row["type"]).lower() == "synthetic"
        or int(grid_row["quality"]) <= 2
    )

    badges: list[str] = []
    if uses_grid_elec and grid_flagged:
        badges.append(
            f'<span class="flag-badge">⚠ Grid Scenario Flagged: '
            f'{params.state} (type={grid_row["type"]}, Q={int(grid_row["quality"])})</span>'
        )
    if uses_grid_elec and params.dynamic_grid and params.grid_ef_override is None:
        badges.append(
            '<span class="flag-badge">⚡ Dynamic 15-Year Grid Active '
            "(integrates CEA 2030 Q=3 & synthetic 2040 Q=2 knots)</span>"
        )

    flagged_vehicles: list[str] = []
    for vid in vehicle_ids:
        has_flag, count = engine.vehicle_has_flagged_data(vid, params, db)
        if has_flag:
            vname = str(engine.get_vehicle_row(vid, db)["vehicle_name"])
            flagged_vehicles.append(f"{vname} ({count} inputs)")

    if flagged_vehicles:
        badges.append(
            '<span class="flag-badge">⚠ Synthetic / Low-Quality Inputs (Q≤2) Active: '
            + "; ".join(flagged_vehicles)
            + " — inspect in View 5 (Data Explorer)</span>"
        )
    else:
        badges.append(
            '<span class="ok-badge">✓ All active inputs have quality ≥ 3 and non-synthetic provenance</span>'
        )

    st.markdown("".join(badges), unsafe_allow_html=True)


def _stacked_lifecycle_figure(
    comp_df: pd.DataFrame,
    mc_results: dict[str, dict[str, Any]] | None = None,
    title: str = "Cradle-to-Grave Lifecycle Emissions by Stage (t CO₂e)",
    unit_mode: str = "Total (t CO₂e)",
) -> go.Figure:
    fig = go.Figure()
    x_labels = comp_df["vehicle_name"].tolist()
    is_intensity = unit_mode == "Intensity (g CO₂e/km)"
    unit_short = "g/km" if is_intensity else "t"
    unit_full = "g CO₂e/km" if is_intensity else "t CO₂e"

    for stage in engine.STAGE_KEYS:
        if is_intensity:
            y_vals = ((comp_df[stage] / comp_df["lifetime_km"]) * 1000.0).tolist()
            hover_fmt = ":.1f"
        else:
            y_vals = (comp_df[stage] / 1000.0).tolist()
            hover_fmt = ":.2f"
        fig.add_trace(
            go.Bar(
                name=STAGE_LABELS[stage],
                x=x_labels,
                y=y_vals,
                marker_color=STAGE_COLORS[stage],
                hovertemplate=(
                    "<b>%{x}</b><br>"
                    f"{STAGE_LABELS[stage]}: %{{y{hover_fmt}}} {unit_full}<extra></extra>"
                ),
            )
        )

    net_vals = (
        comp_df["per_km_g"].tolist() if is_intensity else comp_df["total_t_co2e"].tolist()
    )
    if mc_results:
        if is_intensity:
            p5_vals = [mc_results[vid]["per_km_p5_g"] for vid in comp_df["vehicle_id"]]
            p50_vals = [mc_results[vid]["per_km_p50_g"] for vid in comp_df["vehicle_id"]]
            p95_vals = [mc_results[vid]["per_km_p95_g"] for vid in comp_df["vehicle_id"]]
            lbl_fmt = lambda v: f"  P50: {v:.1f} {unit_short}"
            h_fmt = ":.1f"
        else:
            p5_vals = [mc_results[vid]["p5_t_co2e"] for vid in comp_df["vehicle_id"]]
            p50_vals = [mc_results[vid]["p50_t_co2e"] for vid in comp_df["vehicle_id"]]
            p95_vals = [mc_results[vid]["p95_t_co2e"] for vid in comp_df["vehicle_id"]]
            lbl_fmt = lambda v: f"  P50: {v:.2f} {unit_short}" if abs(v) < 10.0 else f"  P50: {v:.1f} {unit_short}"
            h_fmt = ":.2f"

        err_plus = [max(0.0, hi - mid) for hi, mid in zip(p95_vals, p50_vals)]
        err_minus = [max(0.0, mid - lo) for mid, lo in zip(p50_vals, p5_vals)]
        custom = [
            [p5, p50, p95, det]
            for p5, p50, p95, det in zip(p5_vals, p50_vals, p95_vals, net_vals)
        ]
        fig.add_trace(
            go.Scatter(
                name="Monte Carlo Median (P50 ± P5–P95)",
                x=x_labels,
                y=p50_vals,
                mode="markers+text",
                text=[lbl_fmt(v) for v in p50_vals],
                textposition="middle right",
                marker=dict(color="#1B263B", size=10, symbol="diamond"),
                error_y=dict(
                    type="data",
                    symmetric=False,
                    array=err_plus,
                    arrayminus=err_minus,
                    color="#1B263B",
                    thickness=2,
                    width=8,
                ),
                customdata=custom,
                hovertemplate=(
                    "<b>%{x}</b><br>"
                    f"P5: %{{customdata[0]{h_fmt}}} {unit_full}<br>"
                    f"P50 (Median): %{{customdata[1]{h_fmt}}} {unit_full}<br>"
                    f"P95: %{{customdata[2]{h_fmt}}} {unit_full}<br>"
                    f"Deterministic: %{{customdata[3]{h_fmt}}} {unit_full}<extra></extra>"
                ),
            )
        )
    else:
        fmt_str = "{:.1f} g/km" if is_intensity else "{:.2f} t"
        fig.add_trace(
            go.Scatter(
                name="Net Lifecycle Total",
                x=x_labels,
                y=net_vals,
                mode="markers+text",
                text=[fmt_str.format(v) for v in net_vals],
                textposition="top center",
                marker=dict(color="#1B263B", size=9, symbol="diamond"),
                hovertemplate=f"<b>%{{x}}</b><br>Net Total: %{{y:.2f}} {unit_full}<extra></extra>",
            )
        )

    fig.update_layout(
        title=title,
        barmode="relative",
        template="plotly_white",
        yaxis_title=f"Lifecycle GHG Emissions ({unit_full})",
        xaxis_title="",
        legend=dict(orientation="h", yanchor="bottom", y=-0.34, xanchor="center", x=0.5),
        margin=dict(t=55, b=110, l=55, r=35),
        height=510,
    )
    fig.add_hline(y=0, line_width=1, line_color="#495057")
    return fig


def render_view_1_comparison(db: dict[str, pd.DataFrame], db_path_str: str) -> None:
    st.header("1. Vehicle Lifecycle Comparison")
    st.caption(
        "Cradle-to-grave GWP100 comparison across Indian ICE, Strong Hybrid (HEV), and EV models "
        "(negative bars below zero indicate End-of-Life avoided-burden recycling credits)."
    )

    veh_df = db["vehicles"]
    all_vids = veh_df["vehicle_id"].tolist()
    label_map = _vehicle_label_map(db)
    states = db["grid"]["state"].tolist()

    col_a, col_b, col_c = st.columns([2.2, 1.3, 1.2])
    with col_a:
        default_vids = [
            v
            for v in ("petrol_suv_in", "hev_car_in", "diesel_car_in", "ev_car_in")
            if v in all_vids
        ] or [
            v for v in ("petrol_car_in", "diesel_car_in", "ev_car_in") if v in all_vids
        ] or all_vids[:3]
        preset = st.radio(
            "Quick vehicle group",
            ["Custom / Passenger Cars", "Two-Wheelers (2W)", "All Vehicles"],
            horizontal=True,
        )
        if preset == "Two-Wheelers (2W)":
            preset_vids = veh_df[veh_df["vehicle_class"] == "two_wheeler"][
                "vehicle_id"
            ].tolist()
            selected_vids = st.multiselect(
                "Select vehicles to compare",
                options=all_vids,
                default=preset_vids or default_vids,
                format_func=lambda v: label_map[v],
                key="cmp_vehicles_2w",
            )
        elif preset == "All Vehicles":
            selected_vids = st.multiselect(
                "Select vehicles to compare",
                options=all_vids,
                default=all_vids,
                format_func=lambda v: label_map[v],
                key="cmp_vehicles_all",
            )
        else:
            selected_vids = st.multiselect(
                "Select vehicles to compare",
                options=all_vids,
                default=default_vids,
                format_func=lambda v: label_map[v],
                key="cmp_vehicles_custom",
            )
    with col_b:
        state = st.selectbox(
            "Electricity Grid State / Scenario",
            options=states,
            index=_default_index(states, "India Average"),
        )
        dynamic_grid = st.checkbox(
            "Dynamic 15-Year Grid (CEA NEP)",
            value=False,
            help="Integrates year-by-year grid decarbonization (2025 -> 2030 -> 2040) over the 15-year vehicle life.",
        )
    with col_c:
        unit_mode = st.radio(
            "Display Unit",
            ["Total (t CO₂e)", "Intensity (g CO₂e/km)"],
            horizontal=False,
        )
        show_mc = st.checkbox(
            "Show Monte Carlo P5–P95 (n=1000)",
            value=True,
            help="Samples input uncertainty from each data point's Pedigree quality score (Q5: ±5% CV to Q1: ±50% CV).",
        )

    if not selected_vids:
        st.info("Select at least one vehicle above to render the comparison.")
        return

    params = Params(state=state, dynamic_grid=dynamic_grid)
    _render_flag_banner(db, selected_vids, params)

    comp_df = engine.compare(selected_vids, params, db)
    mc_results = None
    if show_mc:
        mc_results = cached_monte_carlo(
            db_path_str,
            tuple(selected_vids),
            state,
            None,
            None,
            None,
            0.0,
            0,
            None,
            1000,
            None,
            None,
            dynamic_grid,
        )

    # Top KPI cards
    kpi_cols = st.columns(min(len(selected_vids), 5))
    for idx, (_, row) in enumerate(comp_df.iterrows()):
        col = kpi_cols[idx % len(kpi_cols)]
        if unit_mode == "Intensity (g CO₂e/km)":
            val_txt = f"{row['per_km_g']:.1f} g CO₂e/km"
            delta_txt = f"{row['total_t_co2e']:.2f} t over {row['lifetime_km']:,.0f} km"
        else:
            val_txt = f"{row['total_t_co2e']:.2f} t CO₂e"
            delta_txt = f"{row['per_km_g']:.1f} g CO₂e/km ({row['lifetime_km']:,.0f} km)"
        col.metric(
            label=str(row["vehicle_name"]),
            value=val_txt,
            delta=delta_txt,
            delta_color="off",
        )

    grid_mode_lbl = "Dynamic 15-Yr CEA NEP" if dynamic_grid else "Static"
    fig = _stacked_lifecycle_figure(
        comp_df,
        mc_results=mc_results,
        title=f"Cradle-to-Grave Emissions by Stage — {state} ({grid_mode_lbl})",
        unit_mode=unit_mode,
    )
    st.plotly_chart(fig, width="stretch")

    # Correlated Pairwise P(EV < ICE/HEV) callout when MC is active and an EV + non-EV pair is selected
    ev_sel = [v for v in selected_vids if str(engine.get_vehicle_row(v, db)["powertrain"]) == "EV"]
    ref_sel = [v for v in selected_vids if str(engine.get_vehicle_row(v, db)["powertrain"]) in {"ICE", "HEV"}]
    if show_mc and ev_sel and ref_sel:
        ev_first = ev_sel[0]
        ev_cls = str(engine.get_vehicle_row(ev_first, db)["vehicle_class"])
        same_cls_refs = [
            v for v in ref_sel if str(engine.get_vehicle_row(v, db)["vehicle_class"]) == ev_cls
        ]
        if same_cls_refs:
            ev_name = str(engine.get_vehicle_row(ev_first, db)["vehicle_name"])
            st.markdown(
                f"**Correlated Monte Carlo Certainty** — *{ev_name}* "
                "(Common Random Numbers, n = 1,000)"
            )
            mc_cols = st.columns(len(same_cls_refs[:3]))
            for col_card, r_vid in zip(mc_cols, same_cls_refs[:3]):
                cm = cached_compare_monte_carlo(
                    db_path_str,
                    ev_first,
                    r_vid,
                    state,
                    None,
                    None,
                    None,
                    0.0,
                    0,
                    None,
                    None,
                    None,
                    dynamic_grid,
                    1000,
                )
                r_name = str(engine.get_vehicle_row(r_vid, db)["vehicle_name"])
                col_card.metric(
                    label=f"vs. {r_name}",
                    value=f"{cm['prob_ev_beats_ice_pct']:.1f}% EV Win",
                    delta=(
                        f"90% CI: {cm['savings_p5_t']:+.2f} to "
                        f"{cm['savings_p95_t']:+.2f} t CO₂e"
                    ),
                    delta_color="off",
                )

    # Stage breakdown table
    display_df = pd.DataFrame(
        {
            "Vehicle": comp_df["vehicle_name"],
            "Powertrain": comp_df["powertrain"],
            "Lifetime (km)": comp_df["lifetime_km"].map(lambda x: f"{x:,.0f}"),
            "Materials (t)": (comp_df["materials"] / 1000.0).round(2),
            "Mfg (t)": (comp_df["manufacturing"] / 1000.0).round(2),
            "Battery (t)": (comp_df["battery"] / 1000.0).round(2),
            "Logistics (t)": (comp_df["logistics"] / 1000.0).round(2),
            "Use Phase (t)": (comp_df["use"] / 1000.0).round(2),
            "EoL Credit (t)": (comp_df["eol"] / 1000.0).round(2),
            "Net Total (t)": comp_df["total_t_co2e"].round(2),
            "Intensity (g/km)": comp_df["per_km_g"].round(1),
        }
    )
    if mc_results:
        if unit_mode == "Intensity (g CO₂e/km)":
            display_df["MC P5 (g/km)"] = [
                round(mc_results[v]["per_km_p5_g"], 1) for v in comp_df["vehicle_id"]
            ]
            display_df["MC P50 (g/km)"] = [
                round(mc_results[v]["per_km_p50_g"], 1) for v in comp_df["vehicle_id"]
            ]
            display_df["MC P95 (g/km)"] = [
                round(mc_results[v]["per_km_p95_g"], 1) for v in comp_df["vehicle_id"]
            ]
        else:
            display_df["MC P5 (t)"] = [
                round(mc_results[v]["p5_t_co2e"], 2) for v in comp_df["vehicle_id"]
            ]
            display_df["MC P50 (t)"] = [
                round(mc_results[v]["p50_t_co2e"], 2) for v in comp_df["vehicle_id"]
            ]
            display_df["MC P95 (t)"] = [
                round(mc_results[v]["p95_t_co2e"], 2) for v in comp_df["vehicle_id"]
            ]

    st.subheader("Stage-by-Stage Numerical Breakdown")
    st.dataframe(display_df, width="stretch", hide_index=True)

    # Optional Component-Level Breakdown (gracefully hidden if `component` col absent from bom.csv)
    if "component" in db["bom"].columns:
        with st.expander("Component-Level Embodied Footprint (Optional BOM Component Layer)"):
            comp_rows: list[pd.DataFrame] = []
            for vid in selected_vids:
                cb = engine.calc_component_breakdown(vid, params, db)
                if not cb.empty:
                    cb["vehicle_name"] = str(engine.get_vehicle_row(vid, db)["vehicle_name"])
                    comp_rows.append(cb)
            if comp_rows:
                all_cb = pd.concat(comp_rows, ignore_index=True)
                fig_comp = px.bar(
                    all_cb,
                    x="vehicle_name",
                    y="emissions_t",
                    color="component",
                    barmode="stack",
                    title="Embodied Material + Battery Emissions by Vehicle System Component (t CO₂e)",
                    labels={"vehicle_name": "", "emissions_t": "Embodied GHG (t CO₂e)", "component": "Component System"},
                    template="plotly_white",
                )
                fig_comp.update_layout(height=420, margin=dict(t=45, b=40, l=45, r=20))
                st.plotly_chart(fig_comp, width="stretch")

    # Optional GHG vs Urban Air-Quality Co-Benefit (gracefully hidden if optional columns absent)
    if {"nox_mg_per_km", "pm25_mg_per_km"}.issubset(set(db["vehicles"].columns)):
        with st.expander("GHG vs. Urban Tailpipe Air-Quality Co-Benefit (BS-VI NOx & PM2.5)"):
            st.caption(
                "Zero tailpipe emissions give EVs immediate urban NOx and PM2.5 public-health "
                "co-benefits even in coal-intensive grid states (indicative BS-VI tailpipe layer)."
            )
            aq_tbl = pd.DataFrame(
                {
                    "Vehicle": comp_df["vehicle_name"],
                    "Powertrain": comp_df["powertrain"],
                    "Lifecycle GHG (g CO₂e/km)": comp_df["per_km_g"].round(1),
                    "Urban Tailpipe NOx (mg/km)": comp_df["nox_mg_per_km"].round(1),
                    "Lifetime Tailpipe NOx (kg)": comp_df["lifetime_nox_kg"].round(2),
                    "Urban Tailpipe PM2.5 (mg/km)": comp_df["pm25_mg_per_km"].round(1),
                    "Lifetime Tailpipe PM2.5 (g)": comp_df["lifetime_pm25_g"].round(1),
                }
            )
            st.dataframe(aq_tbl, width="stretch", hide_index=True)

    if show_mc:
        with st.expander("Monte Carlo Uncertainty Methodology (Pedigree Quality-to-CV Assumption)"):
            st.markdown(
                "Uncertainty is sampled over **n = 1,000** runs by assigning each "
                "input parameter a relative standard deviation (Coefficient of Variation) "
                "from its Pedigree database quality score (1–5):"
            )
            q_df = pd.DataFrame(
                [
                    {
                        "Quality Score": q,
                        "Assumed CV (±)": f"±{int(cv * 100)}%",
                        "Interpretation": analysis.QUALITY_DESCRIPTIONS[q],
                    }
                    for q, cv in sorted(analysis.QUALITY_CV_MAP.items(), reverse=True)
                ]
            )
            st.dataframe(q_df, width="stretch", hide_index=True)


def render_view_2_scenario_lab(db: dict[str, pd.DataFrame], db_path_str: str) -> None:
    st.header("2. Scenario Lab, Sensitivity Tornado & Probabilistic Certainty")
    st.caption(
        "Adjust every Indian LCA lever live: state grids, Rooftop Solar, Dynamic 15-Year Grid, "
        "Local vs. Imported Battery Manufacturing, MoS Green Steel (G.S.R. 763(E)), "
        "MoEFCC ELV 2025 / CPCB BWM 2022 recycling, and real-world driving gaps."
    )

    veh_df = db["vehicles"]
    ev_options = veh_df[veh_df["powertrain"] == "EV"]["vehicle_id"].tolist()
    ref_options = _reference_vehicle_options(db)
    label_map = _vehicle_label_map(db)
    states = db["grid"]["state"].tolist()

    if not ev_options or not ref_options:
        st.warning("Database requires at least one EV and one ICE/HEV reference vehicle.")
        return

    c_pair1, c_pair2 = st.columns(2)
    with c_pair1:
        ev_id = st.selectbox(
            "Electric Vehicle (EV)",
            options=ev_options,
            index=_default_index(ev_options, "ev_car_in"),
            format_func=lambda v: label_map[v],
            key="scen_ev",
        )
    ev_row = engine.get_vehicle_row(ev_id, db)
    ev_class = str(ev_row["vehicle_class"])
    with c_pair2:
        default_ref = _default_ice_for_ev(ev_id, ref_options, db)
        ice_id = st.selectbox(
            "Reference ICE / Strong Hybrid (HEV) Vehicle",
            options=ref_options,
            index=_default_index(ref_options, default_ref),
            format_func=lambda v: label_map[v],
            key=f"scen_ice_{ev_class}",
        )

    default_km = int(ev_row["default_lifetime_km"])
    default_kwh = float(ev_row["battery_kwh"])
    default_rwf = float(ev_row["real_world_factor"])

    st.subheader("Interactive Scenario Controls (`Params`)")
    s1, s2, s3 = st.columns(3)
    with s1:
        state = st.selectbox(
            "State / Grid Scenario",
            options=states,
            index=_default_index(states, "India Average"),
            key="scen_state",
        )
        grid_preset = st.selectbox(
            "Charging Power Supply Preset",
            options=list(GRID_EF_PRESETS.keys()),
            index=0,
            key="scen_grid_preset",
            help="Switch between database state grid, 100% Rooftop Solar (0.045 kg CO₂/kWh), or custom grid EF.",
        )
        if grid_preset == "Custom Grid EF":
            state_ef_default = float(engine.get_grid_row(state, db)["value"])
            grid_ef_override: float | None = float(
                st.slider(
                    "Custom Grid Generation EF (kg CO₂/kWh)",
                    min_value=0.0,
                    max_value=1.20,
                    value=round(state_ef_default, 3),
                    step=0.01,
                    key="scen_custom_grid_ef",
                )
            )
        else:
            grid_ef_override = GRID_EF_PRESETS[grid_preset]

        fixed_supply_active = grid_ef_override is not None
        dynamic_grid_raw = st.checkbox(
            "Dynamic 15-Year Grid (CEA NEP 2025–2040)",
            value=False,
            disabled=fixed_supply_active,
            key="scen_dyn_grid",
            help=(
                "Integrates CEA National Electricity Plan decarbonization over a 15-year vehicle life. "
                "Automatically disabled when a fixed power supply override (100% Rooftop Solar or Custom EF) is active."
            ),
        )
        dynamic_grid = False if fixed_supply_active else bool(dynamic_grid_raw)
        if fixed_supply_active:
            st.caption("Fixed power supply override active — held constant over 15 years (CEA coal-grid decay disabled).")

        step_km = 10000 if default_km >= 100000 else 5000
        min_km = min(50000 if default_km >= 100000 else 20000, default_km)
        min_km = max(step_km, (min_km // step_km) * step_km)
        max_km = max(300000 if default_km >= 100000 else 150000, default_km * 2)
        if min_km >= max_km:
            min_km = max(1000, default_km // 2)
            max_km = max(default_km * 2, min_km + step_km)
        lifetime_km = float(
            st.slider(
                "Lifetime Distance (km)",
                min_value=int(min_km),
                max_value=int(max_km),
                value=int(default_km),
                step=int(step_km),
                key=f"scen_km_{ev_id}",
            )
        )
    with s2:
        step_kwh = 1.0 if default_kwh >= 10.0 else 0.2
        min_kwh = round(max(step_kwh, min(default_kwh, default_kwh * 0.4)), 1)
        max_kwh = round(max(default_kwh * 2.2, default_kwh + 5.0), 1)
        battery_kwh = float(
            st.slider(
                "EV Battery Capacity (kWh)",
                min_value=float(min_kwh),
                max_value=float(max_kwh),
                value=float(default_kwh),
                step=float(step_kwh),
                key=f"scen_kwh_{ev_id}",
            )
        )
        # Keep Battery Replacements as first radio in View 2 for clean UX & test stability
        battery_replacements = int(
            st.radio(
                "Battery Replacements Over Lifetime",
                options=[0, 1, 2],
                index=0,
                horizontal=True,
                help="1 replacement occurs at mid-life (lifetime_km / 2); 2 replacements occur at 1/3 and 2/3 of lifetime.",
            )
        )
        batt_preset = st.selectbox(
            "Battery Manufacturing Supply Chain",
            options=list(BATTERY_EF_PRESETS.keys()),
            index=0,
            key="scen_batt_preset",
            help="Compare Imported East Asian cells (~88 kg/kWh) vs. Indian PLI-ACC Gigafactory on current coal grid (105) vs. 100% RE (45).",
        )
        if batt_preset == "Custom Battery EF":
            default_bef = float(engine.get_battery_row(ev_class, db)["value"])
            battery_ef_override: float | None = float(
                st.slider(
                    "Custom Battery Pack Production EF (kg CO₂e/kWh)",
                    min_value=25.0,
                    max_value=150.0,
                    value=round(default_bef, 1),
                    step=1.0,
                    key="scen_custom_batt_ef",
                )
            )
        else:
            battery_ef_override = BATTERY_EF_PRESETS[batt_preset]

    with s3:
        green_steel_pct = st.slider(
            "Green Steel Share (%)",
            min_value=0,
            max_value=100,
            value=0,
            step=5,
            help="Blends Indian BF-BOF steel (2.55 t/tfs) with 5-Star Green Steel (0.70 t/tfs, MoS G.S.R. 763(E): <2.2 3-Star, <2.0 4-Star, <1.6 5-Star).",
        )
        override_recyc = st.checkbox(
            "Override Uniform EoL Recycling Rate",
            value=False,
            help=(
                "Override baseline Indian informal+RVSF metal recovery rates with a uniform scenario "
                "(note: MoEFCC ELV Rules 2025 set statutory OEM steel EPR quotas at 8% FY25-30, "
                "13% FY30-35, and 18% FY35-36+ vs. 20-year look-back, distinct from aspirational 80-85% formal RVSF recovery)."
            ),
        )
        recycling_override = (
            float(
                st.slider(
                    "Uniform Recycling Rate (%)",
                    min_value=0,
                    max_value=100,
                    value=80,
                    step=5,
                )
            )
            / 100.0
            if override_recyc
            else None
        )
        override_rwf = st.checkbox(
            "Override Real-World Factor (Both Vehicles)",
            value=False,
        )
        rwf_min = min(1.00, round(default_rwf * 0.8, 2))
        rwf_max = max(1.50, round(default_rwf + 0.2, 2))
        rwf_override = (
            float(
                st.slider(
                    "Real-World Consumption Multiplier",
                    min_value=float(rwf_min),
                    max_value=float(rwf_max),
                    value=round(default_rwf, 2),
                    step=0.02,
                )
            )
            if override_rwf
            else None
        )

    params = Params(
        state=state,
        lifetime_km=lifetime_km,
        battery_kwh=battery_kwh,
        recycling_rate_override=recycling_override,
        green_steel_share=green_steel_pct / 100.0,
        battery_replacements=battery_replacements,
        real_world_factor=rwf_override,
        grid_ef_override=grid_ef_override,
        battery_ef_override=battery_ef_override,
        dynamic_grid=dynamic_grid,
    )

    _render_flag_banner(db, [ev_id, ice_id], params)

    ev_res = engine.lifecycle(ev_id, params, db)
    ice_res = engine.lifecycle(ice_id, params, db)
    adv_t = (ice_res["total"] - ev_res["total"]) / 1000.0
    adv_pct = (
        ((ice_res["total"] - ev_res["total"]) / ice_res["total"]) * 100.0
        if ice_res["total"] > 0
        else 0.0
    )
    be_km = engine.break_even_km(ev_id, ice_id, params, db)
    cm = cached_compare_monte_carlo(
        db_path_str,
        ev_id,
        ice_id,
        state,
        lifetime_km,
        battery_kwh,
        recycling_override,
        green_steel_pct / 100.0,
        battery_replacements,
        rwf_override,
        grid_ef_override,
        battery_ef_override,
        dynamic_grid,
        1000,
    )

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("EV Lifecycle Total", f"{ev_res['total'] / 1000:.2f} t CO₂e", f"{ev_res['per_km_g']:.1f} g/km", delta_color="off")
    k2.metric("Reference Lifecycle Total", f"{ice_res['total'] / 1000:.2f} t CO₂e", f"{ice_res['per_km_g']:.1f} g/km", delta_color="off")
    # Fix M1: delta_color="normal" unconditionally so negative EV advantage renders RED!
    k3.metric(
        "EV Net Carbon Advantage",
        f"{adv_t:+.2f} t CO₂e",
        f"{adv_pct:+.1f}% vs Ref",
        delta_color="normal",
    )
    if be_km is None:
        be_delta = "EV use CO₂e/km ≥ Ref"
    elif be_km == 0.0:
        be_delta = "Immediate (EV lower from km = 0)"
    elif be_km <= lifetime_km:
        be_delta = f"Within lifetime ({(be_km / lifetime_km) * 100:.0f}%)"
    else:
        be_delta = "Exceeds selected lifetime"
    k4.metric(
        "Carbon Break-Even Distance",
        f"{be_km:,.0f} km" if be_km is not None else "Never",
        be_delta,
        delta_color="off",
    )
    k5.metric(
        "Prob. EV Beats Ref P(EV<Ref)",
        f"{cm['prob_ev_beats_ice_pct']:.1f}%",
        f"90% CI: {cm['savings_p5_t']:+.1f} to {cm['savings_p95_t']:+.1f} t",
        delta_color="off",
    )

    comp_df = engine.compare([ice_id, ev_id], params, db)
    mc_pair = cached_monte_carlo(
        db_path_str,
        (ice_id, ev_id),
        state,
        lifetime_km,
        battery_kwh,
        recycling_override,
        green_steel_pct / 100.0,
        battery_replacements,
        rwf_override,
        1000,
        grid_ef_override,
        battery_ef_override,
        dynamic_grid,
    )
    left_col, right_col = st.columns([1.05, 1.15])

    with left_col:
        st.plotly_chart(
            _stacked_lifecycle_figure(
                comp_df,
                mc_results=mc_pair,
                title="Live Scenario Comparison with Monte Carlo P5–P95 (t CO₂e)",
            ),
            width="stretch",
        )

    with right_col:
        sens_df = analysis.sensitivity(ev_id, ice_id, params, pct=0.2, db=db)
        sens_plot = sens_df.sort_values("swing_t_co2e", ascending=True)

        tornado = go.Figure()
        tornado.add_trace(
            go.Bar(
                y=sens_plot["parameter"],
                x=sens_plot["delta_low_t_co2e"],
                name="Input −20%",
                orientation="h",
                marker_color="#2A9D8F",
                hovertemplate="<b>%{y}</b><br>Input −20%: %{x:+.2f} t CO₂e change<extra></extra>",
            )
        )
        tornado.add_trace(
            go.Bar(
                y=sens_plot["parameter"],
                x=sens_plot["delta_high_t_co2e"],
                name="Input +20%",
                orientation="h",
                marker_color="#E76F51",
                hovertemplate="<b>%{y}</b><br>Input +20%: %{x:+.2f} t CO₂e change<extra></extra>",
            )
        )
        tornado.update_layout(
            title="±20% Sensitivity Tornado (Impact on EV Advantage = Ref − EV)",
            barmode="overlay",
            template="plotly_white",
            xaxis_title="Change in EV Carbon Savings vs. Baseline (t CO₂e)",
            yaxis_title="",
            yaxis=dict(automargin=True),
            legend=dict(orientation="h", yanchor="bottom", y=-0.25, xanchor="center", x=0.5),
            margin=dict(t=55, b=85, l=25, r=20),
            height=510,
        )
        tornado.add_vline(x=0, line_width=1.5, line_color="#1B263B")
        st.plotly_chart(tornado, width="stretch")

    # Spearman Rank-Correlation Variance Attribution (CRN Monte Carlo)
    drv_df = cm["variance_drivers"]
    if not drv_df.empty:
        with st.expander("Uncertainty Variance Attribution (Spearman Rank Correlation — CRN Monte Carlo)"):
            top_drv = drv_df.head(8).sort_values("variance_share_pct", ascending=True)
            fig_sp = go.Figure(
                go.Bar(
                    y=top_drv["driver"],
                    x=top_drv["variance_share_pct"],
                    orientation="h",
                    marker_color=[
                        "#2A9D8F" if r >= 0 else "#E76F51" for r in top_drv["spearman_rho"]
                    ],
                    text=[
                        f"{sh:.1f}% (ρ={r:+.2f})"
                        for sh, r in zip(top_drv["variance_share_pct"], top_drv["spearman_rho"])
                    ],
                    textposition="outside",
                    cliponaxis=False,
                )
            )
            fig_sp.update_layout(
                title="Share of Uncertainty Variance in Net EV Savings (ICE/HEV − EV)",
                template="plotly_white",
                xaxis_title="Normalized Variance Share (% of Σρ²)",
                xaxis=dict(range=[0.0, max(float(top_drv["variance_share_pct"].max()) * 1.25, 10.0)]),
                yaxis=dict(automargin=True),
                height=340,
                margin=dict(t=45, b=40, l=20, r=90),
            )
            st.plotly_chart(fig_sp, width="stretch")


def _compute_state_summary(
    db: dict[str, pd.DataFrame],
    ev_id: str,
    ice_id: str,
    include_non_states: bool,
    battery_replacements: int,
    dynamic_grid: bool = False,
) -> pd.DataFrame:
    grid_df = db["grid"]
    if not include_non_states:
        grid_df = grid_df[grid_df["scenario_type"] == "state"]

    rows: list[dict[str, Any]] = []
    for _, grow in grid_df.iterrows():
        st_name = str(grow["state"])
        p = Params(
            state=st_name,
            battery_replacements=battery_replacements,
            dynamic_grid=dynamic_grid,
        )
        ev_res = engine.lifecycle(ev_id, p, db)
        ice_res = engine.lifecycle(ice_id, p, db)
        adv_t = (ice_res["total"] - ev_res["total"]) / 1000.0
        adv_pct = (
            ((ice_res["total"] - ev_res["total"]) / ice_res["total"]) * 100.0
            if ice_res["total"] > 0
            else 0.0
        )
        intensity_sav_g = ice_res["per_km_g"] - ev_res["per_km_g"]
        be_km = engine.break_even_km(ev_id, ice_id, p, db)
        gen_ef = float(grow["value"])
        td = float(grow["td_loss"])
        flagged = str(grow["type"]).lower() == "synthetic" or int(grow["quality"]) <= 2
        rows.append(
            {
                "state": st_name,
                "scenario_type": str(grow["scenario_type"]),
                "grid_ef_kg_kwh": gen_ef,
                "td_loss_pct": td * 100.0,
                "delivered_ef_kg_kwh": engine.effective_ev_delivered_grid_ef(p, db),
                "ev_total_t": ev_res["total"] / 1000.0,
                "ice_total_t": ice_res["total"] / 1000.0,
                "ev_per_km_g": ev_res["per_km_g"],
                "ice_per_km_g": ice_res["per_km_g"],
                "intensity_savings_g_km": intensity_sav_g,
                "ev_advantage_t": adv_t,
                "ev_advantage_pct": adv_pct,
                "break_even_km": be_km,
                "quality": int(grow["quality"]),
                "type": str(grow["type"]),
                "data_flag": "⚠ Synthetic / Q≤2" if flagged else "✓ Verified",
            }
        )
    return pd.DataFrame(rows)


STATE_NAME_ALIASES: dict[str, str] = {
    "nct of delhi": "delhi",
    "national capital territory of delhi": "delhi",
    "orissa": "odisha",
    "uttaranchal": "uttarakhand",
    "pondicherry": "puducherry",
    "jammu and kashmir": "jammu & kashmir",
    "andaman and nicobar": "andaman & nicobar islands",
    "andaman and nicobar islands": "andaman & nicobar islands",
    "arunanchal pradesh": "arunachal pradesh",
    "dadara and nagar havelli": "dadra and nagar haveli",
    "telengana": "telangana",
    "chhatisgarh": "chhattisgarh",
    "tamilnadu": "tamil nadu",
}


def _normalize_state_name(name: object) -> str:
    """Normalize common Survey-of-India / DataMeet GeoJSON state name variants."""
    cleaned = " ".join(str(name).strip().lower().replace("&", "and").split())
    cleaned = STATE_NAME_ALIASES.get(cleaned, cleaned)
    return STATE_NAME_ALIASES.get(cleaned, cleaned)


def _find_geojson_state_key(geojson: dict[str, Any], state_names: set[str]) -> str | None:
    features = geojson.get("features", [])
    if not features:
        return None
    norm_states = {_normalize_state_name(s) for s in state_names}
    sample_props = features[0].get("properties", {})
    best_key: str | None = None
    best_matches = 0
    for key in sample_props:
        matches = sum(
            1
            for feat in features
            if _normalize_state_name(feat.get("properties", {}).get(key, "")) in norm_states
        )
        if matches > best_matches:
            best_matches = matches
            best_key = key
    if best_key is not None and best_matches >= min(3, max(1, len(norm_states))):
        return f"properties.{best_key}"
    return None


def _prepare_geojson_choropleth(
    geojson: dict[str, Any],
    state_only_df: pd.DataFrame,
    feature_key: str,
) -> tuple[dict[str, Any], pd.DataFrame, str]:
    """Attach canonical normalized state keys to GeoJSON copy & DataFrame for alias-safe joining."""
    prop_name = feature_key.split(".", 1)[1] if "." in feature_key else feature_key
    geo_copy = {
        "type": geojson.get("type", "FeatureCollection"),
        "features": [],
    }
    for feat in geojson.get("features", []):
        props = dict(feat.get("properties", {}))
        props["_norm_state"] = _normalize_state_name(props.get(prop_name, ""))
        geo_copy["features"].append({**feat, "properties": props})

    df_copy = state_only_df.copy()
    df_copy["_norm_state"] = df_copy["state"].map(_normalize_state_name)
    return geo_copy, df_copy, "properties._norm_state"


def _build_offline_choropleth(
    geo_norm: dict[str, Any],
    df_norm: pd.DataFrame,
    norm_key: str,
    color_col: str,
    metric_choice: str,
) -> go.Figure:
    """Build offline Plotly choropleth with explicit dark-red 'Never Breaks Even' rendering for NaN."""
    if color_col == "break_even_km":
        valid_df = df_norm[df_norm["break_even_km"].notna()].copy()
        nan_df = df_norm[df_norm["break_even_km"].isna()].copy()
        if not valid_df.empty:
            fig = px.choropleth(
                valid_df,
                geojson=geo_norm,
                locations="_norm_state",
                featureidkey=norm_key,
                hover_name="state",
                color="break_even_km",
                color_continuous_scale="RdYlGn_r",
                hover_data={
                    "_norm_state": False,
                    "grid_ef_kg_kwh": ":.3f",
                    "td_loss_pct": ":.1f",
                    "ev_advantage_t": ":.2f",
                    "ev_advantage_pct": ":.1f",
                    "break_even_km": ":,.0f",
                },
                title=f"Offline India State Choropleth — {metric_choice}",
            )
        else:
            fig = go.Figure()
            fig.update_layout(title=f"Offline India State Choropleth — {metric_choice}")

        if not nan_df.empty:
            fig.add_trace(
                go.Choropleth(
                    geojson=geo_norm,
                    locations=nan_df["_norm_state"],
                    featureidkey=norm_key,
                    z=[1.0] * len(nan_df),
                    colorscale=[[0.0, "#8B0000"], [1.0, "#8B0000"]],
                    showscale=False,
                    name="Never Breaks Even (EV ≥ ICE)",
                    showlegend=True,
                    text=nan_df["state"],
                    customdata=nan_df[["grid_ef_kg_kwh", "td_loss_pct"]].to_numpy(),
                    hovertemplate=(
                        "<b>%{text}</b><br>"
                        "Break-Even: <b>Never (EV use CO₂e/km ≥ Ref)</b><br>"
                        "Gen EF: %{customdata[0]:.3f} kg CO₂/kWh<br>"
                        "T&D Loss: %{customdata[1]:.1f}%<extra></extra>"
                    ),
                )
            )
    else:
        fig = px.choropleth(
            df_norm,
            geojson=geo_norm,
            locations="_norm_state",
            featureidkey=norm_key,
            hover_name="state",
            color=color_col,
            color_continuous_scale="RdYlGn",
            hover_data={
                "_norm_state": False,
                "grid_ef_kg_kwh": ":.3f",
                "td_loss_pct": ":.1f",
                "ev_advantage_t": ":.2f",
                "ev_advantage_pct": ":.1f",
                "intensity_savings_g_km": ":.1f",
            },
            title=f"Offline India State Choropleth — {metric_choice}",
        )

    fig.update_geos(fitbounds="locations", visible=False)
    # Render unmodeled states/UTs from GeoJSON in soft neutral gray so India's full outline stays intact
    modeled_norms = set(df_norm["_norm_state"].tolist())
    unmodeled_norms: list[str] = []
    unmodeled_names: list[str] = []
    prop_raw_key = next(
        (k for k in ("ST_NM", "st_nm", "NAME_1", "name", "state") if geo_norm.get("features") and k in geo_norm["features"][0].get("properties", {})),
        "_norm_state",
    )
    for feat in geo_norm.get("features", []):
        props = feat.get("properties", {})
        ns = props.get("_norm_state", "")
        if ns and ns not in modeled_norms:
            unmodeled_norms.append(ns)
            unmodeled_names.append(str(props.get(prop_raw_key, ns.title())))
    if unmodeled_norms:
        fig.add_trace(
            go.Choropleth(
                geojson=geo_norm,
                locations=unmodeled_norms,
                featureidkey=norm_key,
                z=[0.0] * len(unmodeled_norms),
                colorscale=[[0.0, "#E5E7EB"], [1.0, "#E5E7EB"]],
                showscale=False,
                name="Not Yet Modeled in grid.csv",
                showlegend=True,
                text=unmodeled_names,
                hovertemplate=(
                    "<b>%{text}</b><br>"
                    "Not yet modeled in grid.csv<extra></extra>"
                ),
            )
        )

    fig.update_layout(
        margin=dict(t=45, b=10, l=10, r=10),
        height=540,
        paper_bgcolor="white",
        legend=dict(orientation="h", yanchor="bottom", y=-0.05, xanchor="center", x=0.5),
    )
    return fig


def render_view_3_state_map(db: dict[str, pd.DataFrame]) -> None:
    st.header("3. State-by-State Grid Impact Across India")
    state_rows = db["grid"][db["grid"]["scenario_type"] == "state"]
    if not state_rows.empty:
        cleanest = state_rows.loc[state_rows["value"].astype(float).idxmin()]
        dirtiest = state_rows.loc[state_rows["value"].astype(float).idxmax()]
        ratio = (
            float(dirtiest["value"]) / float(cleanest["value"])
            if float(cleanest["value"]) > 0
            else 0.0
        )
        st.caption(
            f"India operates one synchronous national compliance grid (CEA v21.0: 0.710 kg CO₂/kWh), "
            f"yet state generation mixes span an {ratio:.1f}× spread — from {cleanest['state']} "
            f"({float(cleanest['value']):.3f} kg CO₂/kWh) to {dirtiest['state']} "
            f"({float(dirtiest['value']):.3f} kg CO₂/kWh). 100% offline rendering (zero external map tiles)."
        )
    else:
        st.caption("Compare EV lifecycle savings and break-even distances across Indian grid scenarios.")

    veh_df = db["vehicles"]
    ev_options = veh_df[veh_df["powertrain"] == "EV"]["vehicle_id"].tolist()
    ref_options = _reference_vehicle_options(db)
    label_map = _vehicle_label_map(db)

    if not ev_options or not ref_options:
        st.warning("Database requires at least one EV and one ICE/HEV vehicle.")
        return

    c1, c2, c3, c4 = st.columns([1.4, 1.4, 1.3, 1.1])
    with c1:
        ev_id = st.selectbox(
            "EV Model",
            options=ev_options,
            index=_default_index(ev_options, "ev_car_in"),
            format_func=lambda v: label_map[v],
            key="map_ev",
        )
    ev_class = str(engine.get_vehicle_row(ev_id, db)["vehicle_class"])
    with c2:
        default_ice = _default_ice_for_ev(ev_id, ref_options, db)
        ice_id = st.selectbox(
            "Reference ICE / HEV Model",
            options=ref_options,
            index=_default_index(ref_options, default_ice),
            format_func=lambda v: label_map[v],
            key=f"map_ice_{ev_class}",
        )
    with c3:
        metric_choice = st.radio(
            "Metric to display",
            [
                "EV Lifecycle Advantage (%)",
                "EV Savings (t CO₂e)",
                "Intensity Savings (g CO₂e/km)",
                "Break-Even Distance (km)",
            ],
            horizontal=False,
        )
    with c4:
        include_non_states = st.checkbox("Include India Avg & 2030/2040", value=True)
        dynamic_grid = st.checkbox("Dynamic 15-Yr Grid (CEA NEP)", value=False, key="map_dyn")
        batt_repl = st.selectbox("Battery replacements", [0, 1, 2], index=0, key="map_repl")

    _check_cross_class_warning(ev_id, ice_id, db)

    state_df = _compute_state_summary(
        db,
        ev_id,
        ice_id,
        include_non_states=include_non_states,
        battery_replacements=batt_repl,
        dynamic_grid=dynamic_grid,
    )

    choro: go.Figure | None = None
    choro_attribution = ""
    if GEOJSON_PATH.exists():
        try:
            geojson = json.loads(GEOJSON_PATH.read_text(encoding="utf-8"))
            state_only_df = state_df[state_df["scenario_type"] == "state"].copy()
            feature_key = _find_geojson_state_key(
                geojson, set(state_only_df["state"].tolist())
            )
            if feature_key:
                geo_norm, df_norm, norm_key = _prepare_geojson_choropleth(
                    geojson, state_only_df, feature_key
                )
                color_map = {
                    "EV Lifecycle Advantage (%)": "ev_advantage_pct",
                    "EV Savings (t CO₂e)": "ev_advantage_t",
                    "Intensity Savings (g CO₂e/km)": "intensity_savings_g_km",
                    "Break-Even Distance (km)": "break_even_km",
                }
                choro = _build_offline_choropleth(
                    geo_norm, df_norm, norm_key, color_map[metric_choice], metric_choice
                )
                choro_attribution = (
                    GEOJSON_ATTRIBUTION_PATH.read_text(encoding="utf-8").strip()
                    if GEOJSON_ATTRIBUTION_PATH.exists()
                    else "Local offline GeoJSON (data/india_states.geojson)"
                )
        except Exception as exc:
            st.warning(
                f"Could not render local GeoJSON ({exc}); showing offline state ranking chart below."
            )

    # Flag badge if any displayed row is synthetic/low-quality
    flagged_rows = state_df[state_df["data_flag"] != "✓ Verified"]
    if not flagged_rows.empty:
        st.markdown(
            '<span class="flag-badge">⚠ Flagged Grid Scenario(s): '
            + ", ".join(
                f"{r['state']} ({r['type']}, Q={r['quality']})"
                for _, r in flagged_rows.iterrows()
            )
            + "</span>",
            unsafe_allow_html=True,
        )

    # Build crisp 100% offline sorted horizontal bar chart
    bar_fig: go.Figure | None = None
    unreachable = pd.DataFrame()
    if metric_choice == "Break-Even Distance (km)":
        ev_life = float(engine.get_vehicle_row(ev_id, db)["default_lifetime_km"])
        plot_df = state_df.copy()
        plot_df["is_reachable"] = plot_df["break_even_km"].notna()
        reachable = plot_df[plot_df["is_reachable"]].sort_values(
            "break_even_km", ascending=False
        )
        unreachable = plot_df[~plot_df["is_reachable"]]

        if not reachable.empty:
            bar_fig = go.Figure()
            colors = [
                "#2A9D8F" if km <= ev_life else "#E9C46A"
                for km in reachable["break_even_km"]
            ]
            max_x = max(float(reachable["break_even_km"].max()), ev_life)
            bar_fig.add_trace(
                go.Bar(
                    y=reachable["state"],
                    x=reachable["break_even_km"],
                    orientation="h",
                    marker_color=colors,
                    text=[f"{km:,.0f} km" for km in reachable["break_even_km"]],
                    textposition="outside",
                    cliponaxis=False,
                    hovertemplate=(
                        "<b>%{y}</b><br>Break-even: %{x:,.0f} km<extra></extra>"
                    ),
                )
            )
            bar_fig.add_vline(
                x=ev_life,
                line_dash="dash",
                line_color="#1B263B",
                annotation_text=f"Vehicle Lifetime ({ev_life:,.0f} km)",
                annotation_position="top right",
            )
            bar_fig.update_layout(
                title=f"Carbon Break-Even Distance by State ({label_map[ev_id]} vs {label_map[ice_id]})",
                template="plotly_white",
                xaxis_title="Break-Even Distance (km)",
                xaxis=dict(range=[0.0, max_x * 1.22 if max_x > 0 else 10000.0]),
                yaxis_title="",
                yaxis=dict(automargin=True),
                height=max(540, 29 * len(reachable) + 120),
                margin=dict(t=55, b=50, l=25, r=95),
            )
    else:
        col_map = {
            "EV Lifecycle Advantage (%)": ("ev_advantage_pct", "%"),
            "EV Savings (t CO₂e)": ("ev_advantage_t", "t CO₂e"),
            "Intensity Savings (g CO₂e/km)": ("intensity_savings_g_km", "g/km"),
        }
        col_name, unit_lbl = col_map[metric_choice]
        plot_df = state_df.sort_values(col_name, ascending=True)
        colors = [
            "#2A9D8F" if v >= 0 else "#D1495B" for v in plot_df[col_name]
        ]
        min_v = float(plot_df[col_name].min())
        max_v = float(plot_df[col_name].max())
        span = max(max_v - min_v, 1.0)
        x_lo = min(0.0, min_v) - 0.16 * span
        x_hi = max(0.0, max_v) + 0.18 * span

        bar_fig = go.Figure(
            go.Bar(
                y=plot_df["state"],
                x=plot_df[col_name],
                orientation="h",
                marker_color=colors,
                text=[f"{v:+.1f} {unit_lbl}" for v in plot_df[col_name]],
                textposition="outside",
                cliponaxis=False,
                hovertemplate=(
                    "<b>%{y}</b><br>"
                    f"{metric_choice}: %{{x:+.2f}} {unit_lbl}<extra></extra>"
                ),
            )
        )
        bar_fig.add_vline(x=0, line_width=1.5, line_color="#1B263B")
        bar_fig.update_layout(
            title=f"{metric_choice} by State / Grid Scenario",
            template="plotly_white",
            xaxis_title=f"{metric_choice} (positive = EV cleaner than Reference)",
            xaxis=dict(range=[x_lo, x_hi]),
            yaxis_title="",
            yaxis=dict(automargin=True),
            height=max(540, 28 * len(plot_df) + 120),
            margin=dict(t=55, b=50, l=25, r=105),
        )

    if choro is not None and bar_fig is not None:
        col_map_viz, col_bar_viz = st.columns([1.05, 1.0])
        with col_map_viz:
            st.plotly_chart(choro, width="stretch")
            st.caption(f"Map boundary attribution: {choro_attribution}")
        with col_bar_viz:
            st.plotly_chart(bar_fig, width="stretch")
    elif choro is not None:
        st.plotly_chart(choro, width="stretch")
        st.caption(f"Map boundary attribution: {choro_attribution}")
    elif bar_fig is not None:
        st.plotly_chart(bar_fig, width="stretch")

    if not unreachable.empty:
        st.error(
            "States where EV **never breaks even** (EV use-phase CO₂e/km ≥ Ref use-phase CO₂e/km): **"
            + ", ".join(unreachable["state"].tolist())
            + "**"
        )

    st.subheader("State-by-State Summary Table")
    tbl = pd.DataFrame(
        {
            "State / Scenario": state_df["state"],
            "Category": state_df["scenario_type"],
            "Gen EF (kg/kWh)": state_df["grid_ef_kg_kwh"].round(3),
            "T&D Loss (%)": state_df["td_loss_pct"].round(1),
            "Active Deliv. EF (kg/kWh)": state_df["delivered_ef_kg_kwh"].round(3),
            "EV Total (t)": state_df["ev_total_t"].round(2),
            "Ref Total (t)": state_df["ice_total_t"].round(2),
            "EV Savings (t)": state_df["ev_advantage_t"].round(2),
            "EV Savings (%)": state_df["ev_advantage_pct"].round(1),
            "Intensity Sav. (g/km)": state_df["intensity_savings_g_km"].round(1),
            "Break-Even (km)": state_df["break_even_km"].map(
                lambda x: f"{x:,.0f}" if pd.notna(x) else "Never"
            ),
            "Quality": state_df["quality"],
            "Flag": state_df["data_flag"],
        }
    )
    st.dataframe(tbl, width="stretch", hide_index=True)


def render_view_4_break_even(db: dict[str, pd.DataFrame]) -> None:
    st.header("4. Cumulative CO₂e Break-Even Chart")
    st.caption(
        "Tracks cumulative greenhouse gas emissions from km = 0 (initial build footprint, "
        "excluding End-of-Life) across distance driven. Supports exact vertical battery-replacement "
        "step-jumps and Dynamic 15-Year CEA NEP decarbonizing grid trajectories."
    )

    veh_df = db["vehicles"]
    ev_options = veh_df[veh_df["powertrain"] == "EV"]["vehicle_id"].tolist()
    ref_options = _reference_vehicle_options(db)
    label_map = _vehicle_label_map(db)
    states = db["grid"]["state"].tolist()

    if not ev_options or not ref_options:
        st.warning("Database requires at least one EV and one ICE/HEV vehicle.")
        return

    c1, c2, c3 = st.columns(3)
    with c1:
        ev_id = st.selectbox(
            "EV Model",
            options=ev_options,
            index=_default_index(ev_options, "ev_car_in"),
            format_func=lambda v: label_map[v],
            key="be_ev",
        )
    ev_row = engine.get_vehicle_row(ev_id, db)
    ev_class = str(ev_row["vehicle_class"])
    with c2:
        default_ice = _default_ice_for_ev(ev_id, ref_options, db)
        ice_id = st.selectbox(
            "Reference ICE / HEV Model",
            options=ref_options,
            index=_default_index(ref_options, default_ice),
            format_func=lambda v: label_map[v],
            key=f"be_ice_{ev_class}",
        )
    with c3:
        state = st.selectbox(
            "Grid State / Scenario",
            options=states,
            index=_default_index(states, "India Average"),
            key="be_state",
        )

    ev_default_km = int(ev_row["default_lifetime_km"])
    o1, o2, o3, o4 = st.columns(4)
    with o1:
        be_step = 10000 if ev_default_km >= 100000 else 5000
        be_min = min(50000 if ev_default_km >= 100000 else 20000, ev_default_km)
        be_min = max(be_step, (be_min // be_step) * be_step)
        be_max = max(250000 if ev_default_km >= 100000 else 150000, ev_default_km * 2)
        if be_min >= be_max:
            be_min = max(1000, ev_default_km // 2)
            be_max = max(ev_default_km * 2, be_min + be_step)
        lifetime_km = float(
            st.slider(
                "Lifetime Distance (km)",
                min_value=int(be_min),
                max_value=int(be_max),
                value=int(ev_default_km),
                step=int(be_step),
                key=f"be_km_{ev_id}",
            )
        )
    with o2:
        batt_repl = int(
            st.radio("Battery Replacements", [0, 1, 2], index=0, horizontal=True, key="be_repl")
        )
    with o3:
        green_steel_pct = st.slider("Green Steel Share (%)", 0, 100, 0, 10, key="be_gs")
    with o4:
        dynamic_grid = st.checkbox(
            "Dynamic 15-Year Grid (CEA NEP)",
            value=False,
            key="be_dyn",
        )
        overlay_2030 = st.checkbox(
            "Overlay India Projected 2030",
            value=("India Projected 2030" in states and state != "India Projected 2030"),
            disabled=("India Projected 2030" not in states),
        )

    params = Params(
        state=state,
        lifetime_km=lifetime_km,
        battery_replacements=batt_repl,
        green_steel_share=green_steel_pct / 100.0,
        dynamic_grid=dynamic_grid,
    )
    _render_flag_banner(db, [ev_id, ice_id], params)

    data_out = engine.break_even_curve_data(ev_id, ice_id, params, db)
    curve_df = data_out["curve"]
    be_km = data_out["break_even_km"]
    be_y_kg = data_out["break_even_y_kg"]
    replacement_kms = data_out["replacement_kms"]
    per_repl_jump_t = float(data_out["per_replacement_jump_kg"]) / 1000.0

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("EV Initial Build (km=0)", f"{data_out['ev_build_0_kg'] / 1000:.2f} t CO₂e")
    m2.metric("Ref Initial Build (km=0)", f"{data_out['ice_build_0_kg'] / 1000:.2f} t CO₂e")
    m3.metric(
        "Avg Use-Phase Slope (EV vs Ref)",
        f"{data_out['ev_use_per_km_kg'] * 1000:.1f} vs {data_out['ice_use_per_km_kg'] * 1000:.1f} g/km",
    )
    m4.metric(
        "Exact Break-Even Distance",
        f"{be_km:,.0f} km" if be_km is not None else "No Break-Even",
    )

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=curve_df["km"],
            y=curve_df["ice_t_co2e"],
            name=f"{label_map[ice_id]}",
            mode="lines",
            line=dict(color="#D1495B", width=3),
            hovertemplate="Distance: %{x:,.0f} km<br>Ref Cumulative: %{y:.2f} t CO₂e<extra></extra>",
        )
    )
    mode_tag = "Dynamic 15-Yr" if dynamic_grid else "Static"
    fig.add_trace(
        go.Scatter(
            x=curve_df["km"],
            y=curve_df["ev_t_co2e"],
            name=f"{label_map[ev_id]} ({state} — {mode_tag})",
            mode="lines",
            line=dict(color="#2A9D8F", width=3),
            hovertemplate="Distance: %{x:,.0f} km<br>EV Cumulative: %{y:.2f} t CO₂e<extra></extra>",
        )
    )

    if overlay_2030 and "India Projected 2030" in states and state != "India Projected 2030":
        p2030 = Params(
            state="India Projected 2030",
            lifetime_km=lifetime_km,
            battery_replacements=batt_repl,
            green_steel_share=green_steel_pct / 100.0,
            dynamic_grid=False,
        )
        horizon = float(curve_df["km"].max())
        out_2030 = engine.break_even_curve_data(ev_id, ice_id, p2030, db, max_km=horizon)
        c2030 = out_2030["curve"]
        be_2030 = out_2030["break_even_km"]
        be_lbl = f"BE: {be_2030:,.0f} km" if be_2030 is not None else "No BE"
        fig.add_trace(
            go.Scatter(
                x=c2030["km"],
                y=c2030["ev_t_co2e"],
                name=f"{label_map[ev_id]} (India Projected 2030 — {be_lbl})",
                mode="lines",
                line=dict(color="#1D6F8A", width=2.5, dash="dash"),
            )
        )

    for idx_r, r_km in enumerate(replacement_kms, start=1):
        lbl = (
            f"Repl. #{idx_r} (+{per_repl_jump_t:.2f} t)"
            if len(replacement_kms) > 1
            else f"Battery Repl. (+{per_repl_jump_t:.2f} t @ {r_km:,.0f} km)"
        )
        fig.add_vline(
            x=r_km,
            line_dash="dot",
            line_color="#E07A5F",
            annotation_text=lbl,
            annotation_position="top left" if idx_r % 2 == 1 else "top right",
            annotation_yshift=-18 if (len(replacement_kms) > 1 and idx_r % 2 == 0) else 0,
            annotation_font_size=11,
        )

    if be_km is not None and be_km <= float(curve_df["km"].max()):
        be_y = (
            data_out["ev_build_0_kg"] / 1000.0
            if be_km == 0.0
            else float(be_y_kg) / 1000.0
        )
        fig.add_trace(
            go.Scatter(
                x=[be_km],
                y=[be_y],
                mode="markers+text",
                name=f"Break-Even ({be_km:,.0f} km)",
                marker=dict(color="#1B263B", size=12, symbol="star"),
                text=[f"Break-even: {be_km:,.0f} km"],
                textposition="bottom right",
            )
        )
        fig.add_vline(x=be_km, line_dash="dash", line_color="#1B263B", opacity=0.45)

    fig.update_layout(
        title=f"Cumulative Emissions vs. Distance Driven — {state} ({mode_tag})",
        template="plotly_white",
        xaxis_title="Cumulative Distance Driven (km)",
        yaxis_title="Cumulative Emissions (t CO₂e, excluding EoL)",
        legend=dict(orientation="h", yanchor="bottom", y=-0.32, xanchor="center", x=0.5),
        margin=dict(t=55, b=115, l=55, r=30),
        height=540,
    )
    st.plotly_chart(fig, width="stretch")

    if be_km is None:
        st.error(
            f"Under the **{state} ({mode_tag})** scenario, the EV does **not permanently break even** "
            f"against {label_map[ice_id]} without further grid decarbonization."
        )
    elif be_km == 0.0:
        st.success(
            "EV starts at or below reference vehicle at **0 km** and remains lower across the entire lifetime."
        )
    elif be_km > lifetime_km:
        st.warning(
            f"Break-even occurs at **{be_km:,.0f} km**, which exceeds the selected "
            f"vehicle lifetime of **{lifetime_km:,.0f} km**."
        )
    else:
        st.success(
            f"EV pays back its higher upfront manufacturing/battery carbon debt at "
            f"**{be_km:,.0f} km** ({(be_km / lifetime_km) * 100:.1f}% of vehicle lifetime)."
        )


def render_view_5_data_explorer(db: dict[str, pd.DataFrame], db_path_str: str) -> None:
    st.header("5. Data Provenance Explorer, Validation & Live CSV Sandbox")
    st.caption(
        "Full row-level traceability across all 10 open tables (with secondary numeric audit columns), "
        "Slide 12 Static vs. Dynamic validation, BOM kerb-mass audits, and an interactive in-memory "
        "CSV ingestion + IQR/MAD statistical quality auditor."
    )

    all_df = cached_all_data_points(db_path_str)
    summary = build_db.compute_summary_counts(db)

    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("LCI Inventory Rows", summary["lci_inventory_rows"])
    k2.metric("Slide 12 Benchmarks", summary["benchmarks"])
    k3.metric("Materials & Processes", summary["materials_and_processes"])
    k4.metric("Vehicles", summary["vehicles"])
    k5.metric("Open Sources", summary["sources"])
    k6.metric(
        "Flagged (Synthetic/Q≤2)",
        summary["flagged_low_quality_or_synthetic"],
    )

    tab_inv, tab_val, tab_mass, tab_sandbox, tab_src = st.tabs(
        [
            "Inventory Data Explorer",
            "Slide 12 Benchmark Validation",
            "BOM Mass-Balance Audit",
            "Live CSV Ingestion & Quality Sandbox",
            "Open Sources Directory",
        ]
    )

    with tab_inv:
        f1, f2, f3, f4, f5 = st.columns([1.6, 1.0, 1.0, 0.9, 1.0])
        with f1:
            search = st.text_input(
                "Search (item, source_id, geography, notes)", value=""
            ).strip().lower()
        with f2:
            table_filter = st.multiselect(
                "Table",
                options=sorted(all_df["table"].unique().tolist()),
                default=[],
            )
        with f3:
            type_filter = st.multiselect(
                "Provenance Type",
                options=["primary", "adapted", "synthetic"],
                default=[],
            )
        with f4:
            quality_filter = st.multiselect(
                "Quality (1–5)",
                options=[5, 4, 3, 2, 1],
                default=[],
            )
        with f5:
            # Keep as first checkbox in View 5 for AppTest stability
            flagged_only = st.checkbox("Flagged only (synthetic / Q≤2)", value=False)

        filtered = all_df.copy()
        if search:
            mask = (
                filtered["item_id"].str.lower().str.contains(search, regex=False)
                | filtered["item_label"].str.lower().str.contains(search, regex=False)
                | filtered["source_id"].str.lower().str.contains(search, regex=False)
                | filtered["geography"].str.lower().str.contains(search, regex=False)
                | filtered["notes"].str.lower().str.contains(search, regex=False)
            )
            filtered = filtered[mask]
        if table_filter:
            filtered = filtered[filtered["table"].isin(table_filter)]
        if type_filter:
            filtered = filtered[filtered["type"].isin(type_filter)]
        if quality_filter:
            filtered = filtered[filtered["quality"].isin(quality_filter)]
        if flagged_only:
            filtered = filtered[filtered["is_flagged"]]

        st.write(f"Showing **{len(filtered)}** of **{len(all_df)}** total rows ({summary['lci_inventory_rows']} LCI + {summary['benchmarks']} benchmarks).")
        display_cols = [
            "flag",
            "table",
            "item_id",
            "item_label",
            "value",
            "unit",
            "td_loss",
            "recycling_credit_factor",
            "ttw_value",
            "wtt_value",
            "pack_energy_density_wh_per_kg",
            "year",
            "geography",
            "quality",
            "type",
            "source_id",
            "notes",
        ]
        st.dataframe(filtered[display_cols], width="stretch", hide_index=True)

    with tab_val:
        st.subheader("Published Literature Validation (Slide 12: Static 2025 vs. Dynamic 15-Year Grid)")
        st.caption(
            "Direct comparison against ICCT, TERI, and ITF India studies — zero input tuning; "
            "percentage-reduction benchmarks report differences in exact percentage points (pp)."
        )
        val_df = cached_benchmarks(db_path_str).copy()
        val_df["flag"] = val_df.apply(
            lambda r: "⚠ Synthetic / Q≤2"
            if (str(r["type"]).lower() == "synthetic" or int(r["quality"]) <= 2)
            else "✓ Verified",
            axis=1,
        )
        st.dataframe(
            val_df[
                [
                    "flag",
                    "metric",
                    "our_result",
                    "our_result_dynamic_15yr",
                    "published_value",
                    "unit",
                    "diff_display",
                    "dynamic_diff_display",
                    "source_id",
                    "explanation",
                ]
            ].rename(
                columns={
                    "our_result": "Static 2025",
                    "our_result_dynamic_15yr": "Dynamic 15-Yr",
                    "published_value": "Published",
                    "diff_display": "Static Gap",
                    "dynamic_diff_display": "Dynamic Gap",
                }
            ),
            width="stretch",
            hide_index=True,
        )

        per_km_bm = val_df[val_df["metric_type"] == "per_km_g_co2e"]
        if not per_km_bm.empty:
            fig_bm = go.Figure()
            fig_bm.add_trace(
                go.Bar(
                    name="Green Auto India (Static 2025)",
                    x=per_km_bm["metric"],
                    y=per_km_bm["our_result"],
                    marker_color="#2A9D8F",
                )
            )
            fig_bm.add_trace(
                go.Bar(
                    name="Green Auto India (Dynamic 15-Yr CEA NEP)",
                    x=per_km_bm["metric"],
                    y=per_km_bm["our_result_dynamic_15yr"],
                    marker_color="#1D6F8A",
                )
            )
            fig_bm.add_trace(
                go.Bar(
                    name="Published Literature Benchmark",
                    x=per_km_bm["metric"],
                    y=per_km_bm["published_value"],
                    marker_color="#E07A5F",
                )
            )
            fig_bm.update_layout(
                title="Lifecycle Intensity: Static vs. Dynamic 15-Yr vs. Published Benchmarks (g CO₂e/km)",
                barmode="group",
                template="plotly_white",
                yaxis_title="g CO₂e / km",
                xaxis=dict(tickangle=-18, automargin=True),
                height=470,
                margin=dict(t=55, b=115, l=50, r=20),
            )
            st.plotly_chart(fig_bm, width="stretch")

    with tab_mass:
        st.subheader("Vehicle Kerb Mass vs. BOM + Traction Battery Mass Balance")
        st.caption(
            "Enforced at database build time by build_db.py (±5.0% tolerance): verifies zero "
            "battery double-counting across ICE, HEV, and EV powertrains."
        )
        mb_rows = [
            engine.check_mass_balance(vid, db)
            for vid in db["vehicles"]["vehicle_id"].tolist()
        ]
        mb_df = pd.DataFrame(mb_rows)
        mb_df["status"] = mb_df["diff_pct"].map(
            lambda pct: "✓ Within ±5% tolerance" if abs(pct) <= 5.0 else "⚠ Exceeds ±5% tolerance"
        )
        st.dataframe(mb_df, width="stretch", hide_index=True)

    with tab_sandbox:
        st.subheader("Live CSV Ingestion & Statistical Quality Auditor Sandbox (Deliverable #2)")
        st.caption(
            "Demonstrates how ICAT, OEMs, or researchers drop new open datasets into Green Auto India: "
            "runs full schema, FK, applies_to_class, ±5% kerb-mass balance, and IQR/MAD outlier checks "
            "entirely in memory without modifying `data/lca.db` on disk."
        )

        def _read_uploaded_csv_safe(upload_obj: Any) -> pd.DataFrame:
            raw_bytes = upload_obj.getvalue()
            if not raw_bytes or not raw_bytes.strip():
                raise ValueError("Uploaded CSV file is empty.")
            last_exc: Exception | None = None
            for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
                try:
                    df_parsed = pd.read_csv(
                        io.BytesIO(raw_bytes), keep_default_na=True, encoding=enc
                    )
                    if len(df_parsed.columns) == 1 and ";" in str(df_parsed.columns[0]):
                        raise ValueError(
                            "Detected semicolon-delimited header; Green Auto India CSVs must be comma-delimited."
                        )
                    return df_parsed
                except UnicodeDecodeError as exc:
                    last_exc = exc
                    continue
            raise ValueError(f"Could not decode CSV file ({last_exc}).")

        sb_col1, sb_col2 = st.columns([1.2, 2.0])
        with sb_col1:
            target_table = st.selectbox(
                "Target CSV Table",
                options=list(build_db.TABLE_BUILD_ORDER),
                index=_default_index(list(build_db.TABLE_BUILD_ORDER), "grid"),
                key="sb_target_table",
            )
            uploaded = st.file_uploader(
                f"Upload candidate `{target_table}.csv`",
                type=["csv"],
                key="sb_uploader",
            )
        with sb_col2:
            st.markdown("**Or click a built-in live stage demo scenario:**")
            d1, d2, d3, d4 = st.columns([1.2, 1.2, 1.2, 0.7])
            if d1.button("✓ Valid Row (Add Assam State)", key="sb_demo_valid"):
                demo_df = db["grid"].copy()
                state_sub = demo_df[demo_df["scenario_type"] == "state"]
                template_row = (
                    state_sub.iloc[0].copy() if not state_sub.empty else demo_df.iloc[0].copy()
                )
                existing_states = set(demo_df["state"].astype(str).tolist())
                demo_state_name = next(
                    (
                        cand
                        for cand in ("Assam", "Sikkim", "Goa", "Tripura", "Assam (Sandbox Demo)")
                        if cand not in existing_states
                    ),
                    "Demo State",
                )
                template_row["state"] = demo_state_name
                template_row["scenario_type"] = "state"
                template_row["geography"] = demo_state_name
                template_row["value"] = 0.650
                template_row["td_loss"] = 0.18
                template_row["notes"] = "Demo live drop-in state added via Sandbox"
                st.session_state["sb_demo_table"] = "grid"
                st.session_state["sb_demo_df"] = pd.concat(
                    [demo_df, pd.DataFrame([template_row])], ignore_index=True
                )
                st.session_state["sb_active_mode"] = "demo"
            if d2.button("✗ Bad Row (Neg EF + Bad FK)", key="sb_demo_bad"):
                demo_df = db["materials"].copy()
                demo_df.loc[demo_df.index[0], "value"] = -2.55
                fk_idx = demo_df.index[1] if len(demo_df) > 1 else demo_df.index[0]
                demo_df.loc[fk_idx, "source_id"] = "UNKNOWN_PROPRIETARY_DB"
                st.session_state["sb_demo_table"] = "materials"
                st.session_state["sb_demo_df"] = demo_df
                st.session_state["sb_active_mode"] = "demo"
            if d3.button("⚠ 10× Typo Outlier (IQR/MAD)", key="sb_demo_outlier"):
                demo_df = db["materials"].copy()
                if "steel" in set(demo_df["material_id"].astype(str)):
                    demo_df.loc[demo_df["material_id"] == "steel", "value"] = 55.0
                else:
                    demo_df.loc[demo_df.index[0], "value"] = 55.0
                st.session_state["sb_demo_table"] = "materials"
                st.session_state["sb_demo_df"] = demo_df
                st.session_state["sb_active_mode"] = "demo"
            if d4.button("Reset", key="sb_demo_reset"):
                st.session_state.pop("sb_demo_table", None)
                st.session_state.pop("sb_demo_df", None)
                st.session_state["sb_active_mode"] = "none"

        # Detect newly uploaded file so upload vs demo button precedence is always intuitive
        upload_sig = (uploaded.name, uploaded.size) if uploaded is not None else None
        if upload_sig is not None and upload_sig != st.session_state.get("sb_last_upload_sig"):
            st.session_state["sb_last_upload_sig"] = upload_sig
            st.session_state["sb_active_mode"] = "upload"
        elif upload_sig is None and st.session_state.get("sb_active_mode") == "upload":
            st.session_state["sb_active_mode"] = "none"

        candidate_df: pd.DataFrame | None = None
        audit_table = target_table
        active_mode = st.session_state.get("sb_active_mode", "upload" if uploaded is not None else "none")
        if active_mode == "upload" and uploaded is not None:
            try:
                candidate_df = _read_uploaded_csv_safe(uploaded)
            except Exception as exc:
                st.error(f"Failed to parse uploaded CSV: {exc}")
        elif active_mode == "demo" and "sb_demo_df" in st.session_state:
            audit_table = str(st.session_state["sb_demo_table"])
            candidate_df = st.session_state["sb_demo_df"]

        if candidate_df is not None:
            st.markdown(f"**Auditing candidate `{audit_table}.csv` ({len(candidate_df)} rows) in memory...**")
            audit = build_db.audit_csv_sandbox(
                audit_table, candidate_df, base_tables=db
            )
            if not audit["valid"]:
                st.error(
                    f"**REJECTED — {len(audit['errors'])} Schema / Integrity Violation(s) Detected:**\n\n"
                    + "\n".join(f"- `{err}`" for err in audit["errors"])
                )
            else:
                st.success(
                    f"**PASSED ALL SCHEMA, FK & ±5% MASS-BALANCE CHECKS!** "
                    f"(In-memory sandbox DB has **{audit['summary']['lci_inventory_rows']}** LCI rows "
                    f"and **{audit['summary']['grid_states']}** states — disk `data/lca.db` untouched.)"
                )
                if audit["outliers"]:
                    st.warning(
                        f"**Statistical Quality Audit Flagged {len(audit['outliers'])} Potential Outlier(s) "
                        "(Tukey Extreme IQR / Modified Z-Score MAD > 3.5):** Review before promoting to production!"
                    )
                    st.dataframe(pd.DataFrame(audit["outliers"]), width="stretch", hide_index=True)
                else:
                    st.info("✓ Zero IQR / MAD statistical outliers detected in peer numeric distributions.")

                # Live sandbox preview simulation (auto-focuses any newly added state or vehicle)
                sb_db = audit["sandbox_db"]
                new_states = sorted(
                    set(sb_db["grid"]["state"].astype(str)) - set(db["grid"]["state"].astype(str))
                )
                sim_state = new_states[0] if new_states else "India Average"
                sb_vids_all = sb_db["vehicles"]["vehicle_id"].astype(str).tolist()
                new_vids = [
                    v for v in sb_vids_all if v not in set(db["vehicles"]["vehicle_id"].astype(str))
                ]
                preferred_vids = [
                    v for v in ("petrol_suv_in", "hev_car_in", "ev_car_in", "petrol_car_in")
                    if v in sb_vids_all and v not in new_vids
                ]
                sim_vids = (new_vids + preferred_vids)[:4] or sb_vids_all[:3]
                sb_comp = engine.compare(sim_vids, Params(state=sim_state), sb_db)
                st.markdown(f"**Live In-Memory Sandbox Simulation Preview ({sim_state} Grid):**")
                st.dataframe(
                    sb_comp[["vehicle_name", "powertrain", "total_t_co2e", "per_km_g"]],
                    width="stretch",
                    hide_index=True,
                )

    with tab_src:
        st.subheader("Open Source Citations (Zero Proprietary Data Redistributed)")
        st.dataframe(db["sources"], width="stretch", hide_index=True)


def _pkg_version_safe(pkg: str, fallback: str = "installed") -> str:
    try:
        return importlib.metadata.version(pkg)
    except importlib.metadata.PackageNotFoundError:
        return fallback


def _build_rule6_disclosure_df() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"category": "Runtime", "component": "Python", "version": platform.python_version(), "licence": "PSF", "role": "Core LCA execution runtime"},
            {"category": "Database", "component": "SQLite (sqlite3 stdlib)", "version": "Python stdlib", "licence": "Public Domain", "role": "Offline relational LCA database with PK/FK/CHECK DDL & provenance view"},
            {"category": "Python Library", "component": "pandas", "version": pd.__version__, "licence": "BSD-3-Clause", "role": "CSV ingestion, validation, tabular processing & exports"},
            {"category": "Python Library", "component": "numpy", "version": np.__version__, "licence": "BSD-3-Clause", "role": "Vectorized Monte Carlo (n=1,000), CRN P(EV<ICE), Spearman & IQR/MAD auditing"},
            {"category": "Python Library", "component": "plotly", "version": plotly.__version__, "licence": "MIT", "role": "100% offline interactive visualizations"},
            {"category": "Python Library", "component": "streamlit", "version": st.__version__, "licence": "Apache-2.0", "role": "8-view offline web dashboard"},
            {"category": "Python Library", "component": "pytest", "version": _pkg_version_safe("pytest"), "licence": "MIT", "role": "Automated sanity, DDL/FK, backwards-compat & AppTest verification"},
            {"category": "AI Tool (Round 1)", "component": "Google Gemini", "version": "2026", "licence": "Commercial Tool (Disclosed)", "role": "Illustrative conceptual diagrams (Figs. 1-5 in Round 1 report only; zero fabricated numbers)"},
            {"category": "AI Tool (Round 2)", "component": "Antigravity AI Coding Assistant", "version": "2026", "licence": "Commercial Tool (Disclosed)", "role": "Code scaffolding, schema validator, test suite & documentation assistance under Energy Spartans audit"},
            {"category": "Open Datasets", "component": "22 Public Indian & Open Literature Sources", "version": "2015-2025", "licence": "GoI Open Data / CC-BY-4.0 / Open Access", "role": "CEA v21.0, CEA NEP, MoS G.S.R. 763(E), MoEFCC ELV 2025, CPCB BWM 2022, MHI PM E-DRIVE, TIFAC, CEEW, ASI, SIAM/ARAI, ICCT, ITF, TERI, India GHG, CSIR-NEERI/UNEP (ZERO ecoinvent rows)"},
        ]
    )


def _build_rule6_disclosure_md(rule6_df: pd.DataFrame) -> str:
    lines = [
        "# Competition Rule 6 — Software, Datasets & AI Tool Disclosure",
        "",
        "**Team:** ENERGY SPARTANS (`TM-A555B9C660D`, IIPE Visakhapatnam)  ",
        "**Event:** Techfest 2026–27 (IIT Bombay, MHI & ICAT) — Challenge 2: Green Auto India",
        "",
        "| Category | Component | Version | Licence | Role |",
        "|---|---|---|---|---|",
    ]
    for _, r in rule6_df.iterrows():
        lines.append(
            f"| {r['category']} | {r['component']} | {r['version']} | {r['licence']} | {r['role']} |"
        )
    lines.extend(
        [
            "",
            "- **Zero Proprietary Redistribution:** No ecoinvent or proprietary LCA database rows are redistributed.",
            "- **Synthetic Data Transparency:** All synthetic / `quality <= 2` estimates are explicitly tagged (`TEAM_ESTIMATE_2026` / `CPCB_BWM_2022`) and flagged across every dashboard view.",
        ]
    )
    return "\n".join(lines) + "\n"


def render_view_6_export(db: dict[str, pd.DataFrame], db_path_str: str) -> None:
    st.header("6. Export Results, Rule 6 Disclosures & GLAD JSON-LD")
    st.caption(
        "Generate 100% offline CSV exports for deck tables (Slide 3 counts, Slide 12 validation), "
        "Competition Rule 6 Disclosures (CSV & Markdown), and GLAD / ILCD-aligned JSON-LD "
        "for CSIR-NEERI / UNEP National LCA Database interoperability."
    )

    states = db["grid"]["state"].tolist()
    veh_df = db["vehicles"]
    ev_options = veh_df[veh_df["powertrain"] == "EV"]["vehicle_id"].tolist()
    ref_options = _reference_vehicle_options(db)
    label_map = _vehicle_label_map(db)

    if not ev_options or not ref_options:
        st.warning("Database requires at least one EV and one ICE/HEV vehicle.")
        return

    c1, c2, c3 = st.columns(3)
    with c1:
        exp_state = st.selectbox(
            "Grid Scenario for Comparison & Uncertainty Export",
            options=states,
            index=_default_index(states, "India Average"),
            key="exp_state",
        )
    with c2:
        exp_ev = st.selectbox(
            "EV Model for State & Sensitivity Export",
            options=ev_options,
            index=_default_index(ev_options, "ev_car_in"),
            format_func=lambda v: label_map[v],
            key="exp_ev",
        )
    exp_ev_class = str(engine.get_vehicle_row(exp_ev, db)["vehicle_class"])
    with c3:
        default_ice = _default_ice_for_ev(exp_ev, ref_options, db)
        exp_ice = st.selectbox(
            "Reference ICE / HEV Model for Export",
            options=ref_options,
            index=_default_index(ref_options, default_ice),
            format_func=lambda v: label_map[v],
            key=f"exp_ice_{exp_ev_class}",
        )

    _check_cross_class_warning(exp_ev, exp_ice, db)
    exp_dyn = st.checkbox(
        "Use Dynamic 15-Year Grid (CEA NEP) in Exports",
        value=False,
        key="exp_dyn",
    )

    p_exp = Params(state=exp_state, dynamic_grid=exp_dyn)
    all_vids = veh_df["vehicle_id"].tolist()
    _render_flag_banner(db, all_vids, p_exp)

    comp_df = engine.compare(all_vids, p_exp, db)
    state_df = _compute_state_summary(
        db, exp_ev, exp_ice, include_non_states=True, battery_replacements=0, dynamic_grid=exp_dyn
    )
    val_df = cached_benchmarks(db_path_str)
    sens_df = analysis.sensitivity(exp_ev, exp_ice, p_exp, pct=0.2, db=db)
    mc_dict = cached_monte_carlo(
        db_path_str,
        tuple(all_vids),
        exp_state,
        None,
        None,
        None,
        0.0,
        0,
        None,
        1000,
        None,
        None,
        exp_dyn,
    )
    mc_df = pd.DataFrame(
        [
            {
                "vehicle_id": vid,
                "state": exp_state,
                "n_runs": res["n"],
                "deterministic_t_co2e": round(res["deterministic_total"] / 1000.0, 3),
                "mean_t_co2e": round(res["mean"] / 1000.0, 3),
                "std_t_co2e": round(res["std"] / 1000.0, 3),
                "p5_t_co2e": round(res["p5_t_co2e"], 3),
                "p50_t_co2e": round(res["p50_t_co2e"], 3),
                "p95_t_co2e": round(res["p95_t_co2e"], 3),
                "per_km_p5_g": round(res["per_km_p5_g"], 2),
                "per_km_p50_g": round(res["per_km_p50_g"], 2),
                "per_km_p95_g": round(res["per_km_p95_g"], 2),
            }
            for vid, res in mc_dict.items()
        ]
    )
    prov_df = cached_all_data_points(db_path_str)
    summary = build_db.compute_summary_counts(db)
    slide3_df = pd.DataFrame(
        [
            {"metric": "LCI inventory rows (9 core tables)", "count": summary["lci_inventory_rows"]},
            {"metric": "Validation benchmarks (Slide 12)", "count": summary["benchmarks"]},
            {"metric": "Total data rows (LCI + benchmarks)", "count": summary["total_data_points"]},
            {"metric": "Materials", "count": summary["materials"]},
            {"metric": "Manufacturing processes", "count": summary["processes"]},
            {"metric": "Materials + Processes", "count": summary["materials_and_processes"]},
            {"metric": "Vehicles", "count": summary["vehicles"]},
            {"metric": "Grid states", "count": summary["grid_states"]},
            {"metric": "Grid projected scenarios", "count": summary["grid_projected"]},
            {"metric": "Grid rows total", "count": summary["grid_total"]},
            {"metric": "Unique open sources", "count": summary["sources"]},
            {"metric": "LCI provenance: primary", "count": summary["lci_type_counts"]["primary"]},
            {"metric": "LCI provenance: adapted", "count": summary["lci_type_counts"]["adapted"]},
            {"metric": "LCI provenance: synthetic", "count": summary["lci_type_counts"]["synthetic"]},
            {
                "metric": "Flagged (synthetic or quality <= 2)",
                "count": summary["flagged_low_quality_or_synthetic"],
            },
        ]
    )
    rule6_df = _build_rule6_disclosure_df()
    rule6_md = _build_rule6_disclosure_md(rule6_df)
    glad_json = json.dumps(
        engine.export_glad_jsonld(all_vids, p_exp, db), indent=2
    )

    st.subheader("One-Click Offline Downloads")
    b1, b2, b3 = st.columns(3)
    with b1:
        st.download_button(
            "Download Vehicle Comparison CSV",
            data=comp_df.to_csv(index=False).encode("utf-8"),
            file_name=f"vehicle_comparison_{exp_state.lower().replace(' ', '_')}.csv",
            mime="text/csv",
        )
        st.download_button(
            "Download Slide 3 Summary Counts CSV",
            data=slide3_df.to_csv(index=False).encode("utf-8"),
            file_name="slide3_database_summary_counts.csv",
            mime="text/csv",
        )
        st.download_button(
            "Download Slide 12 Validation CSV",
            data=val_df.to_csv(index=False).encode("utf-8"),
            file_name="slide12_benchmark_validation.csv",
            mime="text/csv",
        )
        st.download_button(
            "Download GLAD / ILCD JSON-LD Dataset",
            data=glad_json.encode("utf-8"),
            file_name=f"green_auto_india_glad_ilcd_{exp_state.lower().replace(' ', '_')}.jsonld",
            mime="application/ld+json",
        )
    with b2:
        st.download_button(
            "Download State-by-State Summary CSV",
            data=state_df.to_csv(index=False).encode("utf-8"),
            file_name=f"state_comparison_{exp_ev}_vs_{exp_ice}.csv",
            mime="text/csv",
        )
        st.download_button(
            "Download Sensitivity Tornado CSV",
            data=sens_df.to_csv(index=False).encode("utf-8"),
            file_name=f"sensitivity_tornado_{exp_ev}_vs_{exp_ice}.csv",
            mime="text/csv",
        )
        st.download_button(
            "Download Rule 6 Disclosure CSV",
            data=rule6_df.to_csv(index=False).encode("utf-8"),
            file_name="competition_rule6_disclosure.csv",
            mime="text/csv",
        )
    with b3:
        st.download_button(
            "Download Monte Carlo Uncertainty CSV",
            data=mc_df.to_csv(index=False).encode("utf-8"),
            file_name=f"monte_carlo_{exp_state.lower().replace(' ', '_')}.csv",
            mime="text/csv",
        )
        st.download_button(
            "Download Full Provenance Inventory CSV",
            data=prov_df.to_csv(index=False).encode("utf-8"),
            file_name="green_auto_india_provenance_inventory.csv",
            mime="text/csv",
        )
        st.download_button(
            "Download Rule 6 Disclosure Markdown",
            data=rule6_md.encode("utf-8"),
            file_name="competition_rule6_disclosure.md",
            mime="text/markdown",
        )

    st.subheader("Preview: Vehicle Comparison Export")
    st.dataframe(comp_df, width="stretch", hide_index=True)


def render_view_7_policy_studio(db: dict[str, pd.DataFrame]) -> None:
    st.header("7. Policy & Decarbonization Optimization Studio")
    st.caption(
        "Translates Green Auto India LCA mathematics directly into MHI / ICAT policy decisions: "
        "inverse decarbonization target solving (Grid EF, MoS G.S.R. 763(E) Green Steel Star Tier, "
        "Battery EF) and MHI PM E-DRIVE state-wise carbon-abatement fiscal ROI."
    )

    veh_df = db["vehicles"]
    ev_options = veh_df[veh_df["powertrain"] == "EV"]["vehicle_id"].tolist()
    ref_options = _reference_vehicle_options(db)
    label_map = _vehicle_label_map(db)
    states = db["grid"]["state"].tolist()

    if not ev_options or not ref_options:
        st.warning("Database requires at least one EV and one ICE/HEV reference vehicle.")
        return

    tab_solver, tab_pm = st.tabs(
        [
            "Inverse Decarbonization Target Solver",
            "MHI PM E-DRIVE Carbon-Abatement ROI Allocator",
        ]
    )

    with tab_solver:
        st.subheader("Inverse Decarbonization Target Solver")
        st.caption(
            "Specify a maximum EV lifecycle carbon intensity (g CO₂e/km) and/or target break-even "
            "distance (km) to analytically solve the exact grid, green-steel, and battery-supply thresholds required."
        )
        c1, c2, c3 = st.columns(3)
        with c1:
            s_ev = st.selectbox(
                "EV Model",
                options=ev_options,
                index=_default_index(ev_options, "ev_car_in"),
                format_func=lambda v: label_map[v],
                key="pol_ev",
            )
        s_ev_cls = str(engine.get_vehicle_row(s_ev, db)["vehicle_class"])
        with c2:
            def_ref = (
                "petrol_suv_in"
                if (s_ev_cls == "passenger_car" and "petrol_suv_in" in ref_options)
                else _default_ice_for_ev(s_ev, ref_options, db)
            )
            s_ref = st.selectbox(
                "Reference ICE / HEV Model",
                options=ref_options,
                index=_default_index(ref_options, def_ref),
                format_func=lambda v: label_map[v],
                key=f"pol_ref_{s_ev_cls}",
            )
        with c3:
            s_state = st.selectbox(
                "Starting Grid Scenario",
                options=states,
                index=_default_index(states, "India Average"),
                key="pol_state",
            )

        t1, t2 = st.columns(2)
        default_g = 120.0 if s_ev_cls == "passenger_car" else 30.0
        max_g = 260.0 if s_ev_cls == "passenger_car" else 80.0
        default_be = 30000 if s_ev_cls == "passenger_car" else 5000
        max_be = 150000 if s_ev_cls == "passenger_car" else 40000
        with t1:
            target_g = float(
                st.slider(
                    "Target Max EV Intensity (g CO₂e/km)",
                    min_value=20.0,
                    max_value=float(max_g),
                    value=float(default_g),
                    step=5.0,
                    key=f"pol_tg_{s_ev_cls}",
                )
            )
        with t2:
            target_be = float(
                st.slider(
                    "Target Max Break-Even Distance (km)",
                    min_value=2000,
                    max_value=int(max_be),
                    value=int(default_be),
                    step=1000,
                    key=f"pol_tbe_{s_ev_cls}",
                )
            )

        _check_cross_class_warning(s_ev, s_ref, db)

        sol = analysis.solve_decarbonization_targets(
            s_ev,
            s_ref,
            Params(state=s_state),
            target_ev_g_per_km=target_g,
            target_break_even_km=target_be,
            db=db,
        )
        it = sol["intensity_target"]
        bt = sol["break_even_target"]

        st.markdown(
            f"**Current Baseline ({s_state}):** EV Intensity = **`{sol['current_ev_g_per_km']:.1f} g CO₂e/km`**  |  "
            f"Break-Even = **`{f'{sol['current_break_even_km']:,.0f} km' if sol['current_break_even_km'] is not None else 'Never'}`**  |  "
            f"Grid Gen EF = **`{sol['current_grid_gen_ef']:.3f} kg/kWh`**  |  Battery EF = **`{sol['current_battery_ef']:.0f} kg/kWh`**"
        )

        col_l, col_r = st.columns(2)
        with col_l:
            st.markdown(f"#### Levers to Reach ≤ `{target_g:.0f} g CO₂e/km`")
            if it["already_met"]:
                st.success("Baseline already meets this intensity target!")
            rows_it = [
                {
                    "Single Policy Lever": "Electricity Grid Gen EF (alone)",
                    "Required Threshold": (
                        f"≤ {it['max_grid_gen_ef']:.3f} kg CO₂/kWh"
                        if it["grid_alone_achievable"]
                        else "Not achievable via grid alone (< 0)"
                    ),
                    "Status": "✓ Achievable alone" if it["grid_alone_achievable"] else "Combine levers",
                },
                {
                    "Single Policy Lever": "MoS Green Steel Taxonomy (G.S.R. 763(E))",
                    "Required Threshold": f"{it['required_green_steel_tier']} (max steel cut: -{it['max_steel_saving_g_per_km']:.1f} g/km)",
                    "Status": "✓ Achievable alone" if it["steel_alone_achievable"] else "Partial lever",
                },
                {
                    "Single Policy Lever": "Battery Production EF (alone)",
                    "Required Threshold": (
                        f"≤ {it['max_battery_ef_kg_kwh']:.1f} kg CO₂e/kWh"
                        if it["battery_alone_achievable"]
                        else "Not achievable via battery EF alone"
                    ),
                    "Status": "✓ Achievable alone" if it["battery_alone_achievable"] else "Combine levers",
                },
                {
                    "Single Policy Lever": "Combined Package: CEA 2030 + 5-Star Steel + RE Gigafactory",
                    "Required Threshold": f"Yields {it['combined_2030_re_g_per_km']:.1f} g CO₂e/km",
                    "Status": "✓ Meets target" if it["combined_2030_meets_target"] else "Needs cleaner grid",
                },
                {
                    "Single Policy Lever": "Combined Package: Rooftop Solar + 5-Star Steel + RE Gigafactory",
                    "Required Threshold": f"Yields {it['combined_solar_re_g_per_km']:.1f} g CO₂e/km",
                    "Status": "✓ Meets target" if it["combined_solar_meets_target"] else "Below deep floor",
                },
            ]
            st.dataframe(pd.DataFrame(rows_it), width="stretch", hide_index=True)

        with col_r:
            st.markdown(f"#### Levers to Reach Break-Even ≤ `{target_be:,.0f} km`")
            if bt["already_met"]:
                st.success("Baseline already achieves break-even within this distance!")
            rows_bt = [
                {
                    "Single Policy Lever": "Max Grid Gen EF (alone)",
                    "Required Threshold": (
                        f"≤ {bt['max_grid_gen_ef']:.3f} kg CO₂/kWh"
                        if bt["grid_alone_achievable"]
                        else "Not achievable via grid alone"
                    ),
                    "Status": "✓ Achievable alone" if bt["grid_alone_achievable"] else "Combine levers",
                },
                {
                    "Single Policy Lever": "Max Battery Production EF (alone)",
                    "Required Threshold": (
                        f"≤ {bt['max_battery_ef_kg_kwh']:.1f} kg CO₂e/kWh"
                        if bt["battery_alone_achievable"]
                        else "Not achievable via battery EF alone"
                    ),
                    "Status": "✓ Achievable alone" if bt["battery_alone_achievable"] else "Combine levers",
                },
                {
                    "Single Policy Lever": "100% 5-Star Green Steel (both vehicles)",
                    "Required Threshold": (
                        f"Break-even = {bt['be_at_100pct_green_steel_km']:,.0f} km"
                        if bt["be_at_100pct_green_steel_km"] is not None
                        else "No break-even"
                    ),
                    "Status": "Informational",
                },
                {
                    "Single Policy Lever": "Combined: Rooftop Solar + 5-Star Steel + RE Gigafactory",
                    "Required Threshold": (
                        f"Break-even = {bt['combined_solar_re_be_km']:,.0f} km"
                        if bt["combined_solar_re_be_km"] is not None
                        else "No break-even"
                    ),
                    "Status": "✓ Meets target" if bt["combined_solar_meets_target"] else "Exceeds target",
                },
            ]
            st.dataframe(pd.DataFrame(rows_bt), width="stretch", hide_index=True)

    with tab_pm:
        st.subheader("MHI PM E-DRIVE Carbon-Abatement ROI Allocator")
        st.caption(
            "Quantifies exact fiscal abatement cost (₹/t CO₂e) and tonnes CO₂e abated per ₹1 Crore "
            "of public subsidy across Indian states under MHI's revised PM E-DRIVE framework "
            "(₹11,900 Cr total outlay through March 2028; ₹2,767 Cr e-2W allocation; ₹5,000 e-2W cap)."
        )
        pm_preset = st.selectbox(
            "Policy Allocation Preset",
            [
                "MHI PM E-DRIVE e-2W Cap (₹5,000/veh, ₹2,767 Cr outlay)",
                "Hypothetical 4W Compact EV Incentive vs. Petrol SUV (₹50,000/veh, ₹2,000 Cr)",
                "Custom Subsidy & Budget",
            ],
            index=0,
            key="pm_preset",
        )
        def _pick_pair_by_class(
            v_cls: str, pref_ev: str, pref_refs: tuple[str, ...]
        ) -> tuple[str, str]:
            cls_evs = veh_df[
                (veh_df["powertrain"] == "EV") & (veh_df["vehicle_class"] == v_cls)
            ]["vehicle_id"].tolist()
            ev_pick = (
                pref_ev
                if pref_ev in ev_options
                else (cls_evs[0] if cls_evs else ev_options[0])
            )
            ref_pick = next((r for r in pref_refs if r in ref_options), None)
            if ref_pick is None:
                ref_pick = _default_ice_for_ev(ev_pick, ref_options, db)
            return ev_pick, ref_pick

        p1, p2, p3, p4 = st.columns(4)
        if pm_preset.startswith("MHI PM E-DRIVE"):
            pm_ev, pm_ref = _pick_pair_by_class("two_wheeler", "ev_2w_in", ("petrol_2w_in",))
            sub_inr, bud_cr = 5000.0, 2767.0
        elif pm_preset.startswith("Hypothetical 4W"):
            pm_ev, pm_ref = _pick_pair_by_class(
                "passenger_car", "ev_car_in", ("petrol_suv_in", "petrol_car_in")
            )
            sub_inr, bud_cr = 50000.0, 2000.0
        else:
            with p1:
                pm_ev = st.selectbox("EV", ev_options, format_func=lambda v: label_map[v], key="pm_custom_ev")
            with p2:
                pm_ref = st.selectbox(
                    "Ref ICE/HEV",
                    ref_options,
                    index=_default_index(ref_options, _default_ice_for_ev(pm_ev, ref_options, db)),
                    format_func=lambda v: label_map[v],
                    key="pm_custom_ref",
                )
            with p3:
                sub_inr = float(st.number_input("Subsidy per Vehicle (₹)", min_value=500, max_value=500000, value=10000, step=500))
            with p4:
                bud_cr = float(st.number_input("Scheme Budget (₹ Crore)", min_value=10, max_value=20000, value=2767, step=100))

        _check_cross_class_warning(pm_ev, pm_ref, db)
        pm_dyn = st.checkbox("Evaluate under Dynamic 15-Year Grid (CEA NEP)", value=False, key="pm_dyn")

        pm_df = analysis.pm_edrive_abatement_analysis(
            pm_ev,
            pm_ref,
            subsidy_inr=sub_inr,
            budget_crore=bud_cr,
            include_non_states=True,
            dynamic_grid=pm_dyn,
            db=db,
        )
        states_only_pm = pm_df[pm_df["scenario_type"] == "state"]
        rank_pool = states_only_pm if not states_only_pm.empty else pm_df
        best_st = rank_pool.iloc[0]
        worst_st = rank_pool.iloc[-1]
        nat_matches = pm_df[pm_df["state"] == "India Average"]
        nat_row = nat_matches.iloc[0] if not nat_matches.empty else pm_df.iloc[0]

        pk1, pk2, pk3, pk4 = st.columns(4)
        pk1.metric(
            "India Avg Abatement Cost",
            f"₹{nat_row['inr_per_tco2e']:,.0f} / tCO₂e" if pd.notna(nat_row["inr_per_tco2e"]) else "Penalty",
            f"{nat_row['tco2e_per_crore_inr']:,.0f} t / ₹ Cr",
            delta_color="off",
        )
        pk2.metric(
            f"Best ROI State ({best_st['state']})",
            f"₹{best_st['inr_per_tco2e']:,.0f} / tCO₂e" if pd.notna(best_st["inr_per_tco2e"]) else "Penalty",
            f"{best_st['tco2e_per_crore_inr']:,.0f} t / ₹ Cr",
            delta_color="off",
        )
        pk3.metric(
            f"Lowest ROI State ({worst_st['state']})",
            f"₹{worst_st['inr_per_tco2e']:,.0f} / tCO₂e" if pd.notna(worst_st["inr_per_tco2e"]) else "Net Penalty",
            f"{worst_st['tco2e_per_crore_inr']:,.0f} t / ₹ Cr",
            delta_color="off",
        )
        pk4.metric(
            "Vehicles Funded by Outlay",
            f"{int(nat_row['vehicles_funded']):,}",
            f"{nat_row['fleet_abated_mt_co2e']:.2f} Mt CO₂e @ India Avg",
            delta_color="off",
        )

        plot_pm = pm_df.sort_values("tco2e_per_crore_inr", ascending=True)
        fig_pm = go.Figure(
            go.Bar(
                y=plot_pm["state"],
                x=plot_pm["tco2e_per_crore_inr"],
                orientation="h",
                marker_color=[
                    "#2A9D8F" if v > 0 else "#D1495B" for v in plot_pm["tco2e_per_crore_inr"]
                ],
                text=[f"{v:,.0f} t/Cr" for v in plot_pm["tco2e_per_crore_inr"]],
                textposition="outside",
                cliponaxis=False,
            )
        )
        fig_pm.add_vline(x=0, line_width=1.5, line_color="#1B263B")
        max_pm = max(float(plot_pm["tco2e_per_crore_inr"].max()), 100.0)
        min_pm = min(float(plot_pm["tco2e_per_crore_inr"].min()), 0.0)
        fig_pm.update_layout(
            title=f"Carbon Abated per ₹1 Crore Public Subsidy ({label_map[pm_ev]} vs {label_map[pm_ref]}, ₹{sub_inr:,.0f}/veh)",
            template="plotly_white",
            xaxis_title="Lifetime CO₂e Abated per ₹1 Crore Subsidy (tonnes CO₂e / ₹ Cr)",
            xaxis=dict(range=[min_pm * 1.18 if min_pm < 0 else 0.0, max_pm * 1.18]),
            yaxis=dict(automargin=True),
            height=max(480, 28 * len(plot_pm) + 110),
            margin=dict(t=55, b=45, l=25, r=95),
        )
        st.plotly_chart(fig_pm, width="stretch")
        st.dataframe(pm_df, width="stretch", hide_index=True)


def main() -> None:
    _configure_page()
    st.sidebar.title("🌿 Green Auto India")
    st.sidebar.caption("India-Specific Automotive LCA Prototype\nTeam Energy Spartans (IIPE)")

    db_path = DEFAULT_DB_PATH
    if not db_path.exists():
        st.error(f"SQLite database not found at `{db_path}`.")
        if st.button("Build SQLite Database Now (build_db.py)"):
            build_db.build_database(DATA_DIR, db_path, verbose=False)
            st.rerun()
        return

    db_path_str = str(db_path)
    db = load_cached_db(db_path_str)
    summary = build_db.compute_summary_counts(db)

    view = st.sidebar.radio(
        "Navigate Views",
        options=[
            "1. Vehicle comparison",
            "2. Scenario lab",
            "3. State map",
            "4. Break-even chart",
            "5. Data explorer",
            "6. Export",
            "7. Policy & target studio",
        ],
    )

    st.sidebar.divider()
    st.sidebar.subheader("Database Snapshot (Slide 3)")
    sb1, sb2 = st.sidebar.columns(2)
    sb1.metric("LCI Rows", summary["lci_inventory_rows"])
    sb2.metric("Benchmarks", summary["benchmarks"])
    sb1.metric("Vehicles", summary["vehicles"])
    sb2.metric("Grid States", f"{summary['grid_states']}/{summary['grid_total']}")
    sb1.metric("Open Sources", summary["sources"])
    sb2.metric("Flagged (Q≤2)", summary["flagged_low_quality_or_synthetic"])
    st.sidebar.caption("100% local offline execution • Open data only (zero ecoinvent)")

    if view == "1. Vehicle comparison":
        render_view_1_comparison(db, db_path_str)
    elif view == "2. Scenario lab":
        render_view_2_scenario_lab(db, db_path_str)
    elif view == "3. State map":
        render_view_3_state_map(db)
    elif view == "4. Break-even chart":
        render_view_4_break_even(db)
    elif view == "5. Data explorer":
        render_view_5_data_explorer(db, db_path_str)
    elif view == "6. Export":
        render_view_6_export(db, db_path_str)
    elif view == "7. Policy & target studio":
        render_view_7_policy_studio(db)


if __name__ == "__main__":
    main()
