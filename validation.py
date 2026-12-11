"""Benchmark validation against published ICCT, TERI, and ITF India studies.

Compares Green Auto India engine outputs against ``benchmarks.csv`` without
tuning inputs to force a match, returning the Slide 12 validation table with:
  - Side-by-side **Static 2025** vs. **Dynamic 15-Year Grid (CEA NEP)** results
  - Percentage differences (``%``) for absolute/intensity metrics and exact
    **percentage points (``pp``)** for ``ev_reduction_pct`` metrics (eliminating
    misleading relative-percentage-of-a-percentage distortions)
  - Transparent, data-driven methodological gap explanations
"""

from __future__ import annotations

from typing import Optional

import pandas as pd

import engine
from engine import Params


def _eval_metric(
    mtype: str,
    vid: str,
    cmp_vid: str,
    params: Params,
    data: dict[str, pd.DataFrame],
    benchmark_id: str,
) -> float:
    if mtype == "per_km_g_co2e":
        res = engine.lifecycle(vid, params, data)
        return float(res["per_km_g"])
    if mtype == "total_t_co2e":
        res = engine.lifecycle(vid, params, data)
        return float(res["total"]) / 1000.0
    if mtype == "ev_reduction_pct":
        if not cmp_vid:
            raise ValueError(
                f"Benchmark {benchmark_id!r} requires compare_vehicle_id"
            )
        ev_total = engine.lifecycle(vid, params, data)["total"]
        ice_total = engine.lifecycle(cmp_vid, params, data)["total"]
        return ((ice_total - ev_total) / ice_total) * 100.0 if ice_total > 0 else 0.0
    if mtype == "break_even_km":
        if not cmp_vid:
            raise ValueError(
                f"Benchmark {benchmark_id!r} requires compare_vehicle_id"
            )
        be = engine.break_even_km(vid, cmp_vid, params, data)
        return float("nan") if be is None else float(be)
    raise ValueError(f"Unsupported benchmark metric_type: {mtype!r}")  # pragma: no cover


def _compute_diff(
    mtype: str, our_val: float, published: float
) -> tuple[float, str, str]:
    """Return ``(diff_numeric, diff_unit, diff_display)``.

    Uses exact percentage points (``pp``) for ``ev_reduction_pct`` and relative
    percentage difference (``%``) for all other metrics.
    """
    if pd.isna(our_val):
        unit = "pp" if mtype == "ev_reduction_pct" else "%"
        return float("nan"), unit, "N/A"
    if mtype == "ev_reduction_pct":
        diff_pp = our_val - published
        return diff_pp, "pp", f"{diff_pp:+.1f} pp"
    if published == 0.0:
        return float("nan"), "%", "N/A"
    pct_diff = ((our_val - published) / published) * 100.0
    return pct_diff, "%", f"{pct_diff:+.1f}%"


def _explain_gap(
    row: pd.Series,
    our_result: float,
    dyn_result: float,
    published_value: float,
    diff_val: float,
    diff_unit: str,
    db: dict[str, pd.DataFrame],
) -> str:
    """Build a transparent, data-driven methodological explanation from live DB values."""
    bid = str(row["benchmark_id"])
    vid = str(row["vehicle_id"])
    mtype = str(row["metric_type"])
    state = str(row["state"])

    if pd.isna(our_result):
        if mtype == "break_even_km":
            return (
                f"No break-even occurs under {state} grid (EV use-phase CO2e/km "
                f"is >= ICE use-phase CO2e/km); published value is {published_value:,.0f} km."
            )
        return f"Model result is unavailable for {state} grid under current database parameters."

    vrow = engine.get_vehicle_row(vid, db)
    grow = engine.get_grid_row(state, db)
    kerb_kg = float(vrow["kerb_mass_kg"])
    rwf = float(vrow["real_world_factor"])
    rwf_pct = (rwf - 1.0) * 100.0
    grid_ef = float(grow["value"])
    td_pct = float(grow["td_loss"]) * 100.0
    grid_yr = int(grow["year"])

    if pd.isna(diff_val):
        prefix = f"Our static model yields {our_result:.2f} vs published {published_value:.2f}"
    elif abs(diff_val) < 0.05:
        prefix = f"Our static model closely matches the published benchmark (within 0.05 {diff_unit})"
    else:
        direction = "higher" if diff_val > 0 else "lower"
        prefix = f"Static model is {abs(diff_val):.1f} {diff_unit} {direction}"

    if bid == "ICCT_PV_PETROL_2021":
        return (
            f"{prefix}: models an Indian hatchback ({kerb_kg:,.0f} kg kerb, "
            f"{rwf:.2f}x real-world factor) with explicit Indian ELV metal recycling "
            f"credits, whereas ICCT (2021) models a heavier medium-segment car."
        )
    if bid == "ICCT_PV_BEV_INDIA_2021":
        return (
            f"{prefix}: static {grid_yr} {state} grid ({grid_ef:.3f} kg CO2/kWh + "
            f"{td_pct:.0f}% T&D loss) yields {our_result:.1f} g/km, whereas enabling "
            f"our 15-year CEA NEP dynamic grid drops intensity to {dyn_result:.1f} g/km "
            f"(reflecting faster 2025-2040 RE build-out vs ICCT's 2021 starting baseline)."
        )
    if bid == "ICCT_PV_BEV_2030":
        return (
            f"{prefix}: retains coal-intensive Indian steel/aluminium factors and "
            f"{td_pct:.0f}% T&D loss under {state} grid ({grid_ef:.3f} kg CO2/kWh), "
            f"while ICCT uses global average material factors (dynamic 15-yr from 2030: {dyn_result:.1f} g/km)."
        )
    if bid == "TERI_PV_PETROL_2021":
        return (
            f"{prefix}: reflects Indian hatchback mass ({kerb_kg:,.0f} kg), "
            f"ARAI+{rwf_pct:.0f}% real-world fuel gap, and explicit Indian ELV scrap metal credits."
        )
    if bid == "TERI_PV_EV_REDUCTION":
        dyn_cmp = (
            "exceeding"
            if dyn_result > published_value
            else ("matching" if abs(dyn_result - published_value) < 0.05 else "below")
        )
        return (
            f"{prefix} ({our_result:.1f}% vs {published_value:.1f}%): static {grid_yr} "
            f"{state} grid ({grid_ef:.3f} kg CO2/kWh, {td_pct:.0f}% T&D) vs compact hatchback "
            f"baseline; switching to our 15-year CEA NEP dynamic grid yields "
            f"{dyn_result:.1f}% ({dyn_cmp} TERI's {published_value:.1f}% baseline)."
        )
    if bid == "ITF_INDIA_2W_PETROL":
        v_unit = str(vrow["unit"])
        return (
            f"{prefix}: applies the {rwf:.2f}x real-world fuel gap on top of ARAI "
            f"scooter economy ({float(vrow['value']):.2f} {v_unit}) and Indian steel/aluminium factors."
        )
    if bid == "ICCT_INDIA_2W_EV":
        brow = engine.get_battery_row(str(vrow["vehicle_class"]), db)
        batt_kwh = float(vrow["battery_kwh"])
        batt_ef = float(brow["value"])
        return (
            f"{prefix}: combines {batt_kwh:.1f} kWh pack ({batt_ef:.0f} kg CO2e/kWh), "
            f"Indian metal recycling credits, and static {state} grid "
            f"({grid_ef:.3f} kg CO2/kWh + {td_pct:.0f}% T&D loss; dynamic 15-yr: {dyn_result:.1f} g/km)."
        )

    if mtype == "ev_reduction_pct":
        return (
            f"{prefix} ({our_result:.1f}% vs {published_value:.1f}%) under {state} "
            f"grid ({grid_ef:.3f} kg CO2/kWh, {td_pct:.0f}% T&D loss; dynamic 15-yr: {dyn_result:.1f}%)."
        )
    return (
        f"{prefix} under {state} grid ({grid_ef:.3f} kg CO2/kWh, {td_pct:.0f}% T&D loss); "
        f"difference reflects Indian material factors, {rwf:.2f}x real-world adjustment, "
        f"kerb mass ({kerb_kg:,.0f} kg), and EoL boundary assumptions."
    )


def validate_benchmarks(
    db: Optional[dict[str, pd.DataFrame]] = None,
) -> pd.DataFrame:
    """Compare engine outputs with ``benchmarks.csv`` (Slide 12 validation table).

    Evaluates BOTH Static 2025 Grid and Dynamic 15-Year CEA NEP Grid side-by-side
    without tuning inputs, reporting ``pp`` for percentage-reduction benchmarks
    and ``%`` for absolute/intensity benchmarks.
    """
    data = engine.load_db() if db is None else db
    bm_df = data["benchmarks"]
    sources = data["sources"].set_index("source_id")

    rows: list[dict[str, object]] = []
    for _, row in bm_df.iterrows():
        bid = str(row["benchmark_id"])
        vid = str(row["vehicle_id"])
        raw_cmp = row["compare_vehicle_id"]
        cmp_vid = "" if pd.isna(raw_cmp) else str(raw_cmp).strip()
        state = str(row["state"])
        km = float(row["lifetime_km"])
        mtype = str(row["metric_type"])
        published = float(row["value"])

        p_static = Params(
            state=state,
            lifetime_km=km if km > 0.0 else None,
            dynamic_grid=False,
        )
        p_dynamic = Params(
            state=state,
            lifetime_km=km if km > 0.0 else None,
            dynamic_grid=True,
        )

        our_val = _eval_metric(mtype, vid, cmp_vid, p_static, data, bid)
        dyn_val = _eval_metric(mtype, vid, cmp_vid, p_dynamic, data, bid)

        diff_val, diff_unit, diff_display = _compute_diff(mtype, our_val, published)
        dyn_diff_val, _, dyn_diff_display = _compute_diff(mtype, dyn_val, published)

        explanation = _explain_gap(
            row, our_val, dyn_val, published, diff_val, diff_unit, data
        )
        sid = str(row["source_id"])
        publisher = (
            str(sources.loc[sid, "publisher"]) if sid in sources.index else sid
        )

        rows.append(
            {
                "benchmark_id": bid,
                "metric": str(row["metric"]),
                "metric_type": mtype,
                "our_result": round(our_val, 2) if pd.notna(our_val) else our_val,
                "our_result_dynamic_15yr": round(dyn_val, 2) if pd.notna(dyn_val) else dyn_val,
                "published_value": round(published, 2),
                "unit": str(row["unit"]),
                "percentage_difference": round(diff_val, 1) if pd.notna(diff_val) else diff_val,
                "diff_unit": diff_unit,
                "diff_display": diff_display,
                "dynamic_diff_value": round(dyn_diff_val, 1) if pd.notna(dyn_diff_val) else dyn_diff_val,
                "dynamic_diff_display": dyn_diff_display,
                "explanation": explanation,
                "state": state,
                "source_id": sid,
                "publisher": publisher,
                "quality": int(row["quality"]),
                "type": str(row["type"]),
            }
        )

    return pd.DataFrame(rows)


def main() -> int:
    df = validate_benchmarks()
    cols = [
        "metric",
        "our_result",
        "our_result_dynamic_15yr",
        "published_value",
        "unit",
        "diff_display",
        "dynamic_diff_display",
        "explanation",
    ]
    print("=" * 120)
    print("Green Auto India — Benchmark Validation Table (Slide 12: Static 2025 vs. Dynamic 15-Year Grid)")
    print("=" * 120)
    pd.set_option("display.max_columns", None)
    pd.set_option("display.width", 160)
    pd.set_option("display.max_colwidth", 75)
    print(df[cols].to_string(index=False))
    print("=" * 120)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
