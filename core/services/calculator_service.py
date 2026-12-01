"""Engineering calculators with explicit units, equations, tolerances, margins & assumptions (spec §11)."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import select

from core.exceptions import KESError
from database.database import Database
from database.models import CalculationRecord

E24_SERIES = (
    1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0,
    3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1,
)


@dataclass
class QuantityOut:
    label: str
    value: float
    unit: str


@dataclass
class CalculationResult:
    calculator: str
    is_estimate: bool
    equation: str
    outputs: list[QuantityOut]
    assumptions: list[str]
    warnings: list[str] = field(default_factory=list)
    inputs: dict[str, float | str] = field(default_factory=dict)

    def value_of(self, label: str) -> float:
        for o in self.outputs:
            if o.label == label:
                return o.value
        raise KeyError(label)


def _pos(name: str, val: float) -> None:
    if not math.isfinite(val) or val <= 0:
        raise KESError(f"{name} must be a positive finite number (got {val})")


def _nonneg(name: str, val: float) -> None:
    if not math.isfinite(val) or val < 0:
        raise KESError(f"{name} must be >= 0 (got {val})")


def nearest_e24(ohms: float) -> float:
    _pos("Resistance", ohms)
    exp = math.floor(math.log10(ohms))
    candidates = []
    for d in (exp - 1, exp, exp + 1):
        scale = 10**d
        for m in E24_SERIES:
            candidates.append(m * scale)
    return min(candidates, key=lambda c: abs(c - ohms))


def calc_voltage_divider(vin_v: float, r1_ohm: float, r2_ohm: float, tol_pct: float = 1.0) -> CalculationResult:
    _nonneg("Vin", vin_v)
    _pos("R1", r1_ohm)
    _pos("R2", r2_ohm)
    if not (0 <= tol_pct < 100):
        raise KESError("Tolerance (%) must be in [0, 100)")

    vout = vin_v * r2_ohm / (r1_ohm + r2_ohm)
    current_a = vin_v / (r1_ohm + r2_ohm)
    p_r1 = (current_a**2) * r1_ohm
    p_r2 = (current_a**2) * r2_ohm
    t = tol_pct / 100.0
    r1_min, r1_max = r1_ohm * (1 - t), r1_ohm * (1 + t)
    r2_min, r2_max = r2_ohm * (1 - t), r2_ohm * (1 + t)
    vout_min = vin_v * r2_min / (r1_max + r2_min)
    vout_max = vin_v * r2_max / (r1_min + r2_max)

    warnings = []
    if current_a < 1e-5 and vin_v > 0:
        warnings.append("Divider current < 10 uA: ADC leakage or input bias current may load Vout.")
    return CalculationResult(
        calculator="voltage_divider",
        is_estimate=False,
        equation="Vout = Vin * R2 / (R1 + R2);  I = Vin / (R1 + R2)",
        outputs=[
            QuantityOut("Vout (nominal)", vout, "V"),
            QuantityOut("Vout (min, worst-case tol)", vout_min, "V"),
            QuantityOut("Vout (max, worst-case tol)", vout_max, "V"),
            QuantityOut("Divider current", current_a * 1e3, "mA"),
            QuantityOut("P(R1)", p_r1 * 1e3, "mW"),
            QuantityOut("P(R2)", p_r2 * 1e3, "mW"),
        ],
        assumptions=[
            "Unloaded output node (load impedance >> R1 || R2).",
            f"Independent +/-{tol_pct:g}% resistor tolerances at DC.",
        ],
        warnings=warnings,
        inputs={"vin_v": vin_v, "r1_ohm": r1_ohm, "r2_ohm": r2_ohm, "tol_pct": tol_pct},
    )


def calc_led_resistor(
    vsupply_v: float, vforward_v: float, current_ma: float, resistor_rating_w: float = 0.125
) -> CalculationResult:
    _pos("Vsupply", vsupply_v)
    _nonneg("Vf", vforward_v)
    _pos("LED current (mA)", current_ma)
    _pos("Resistor power rating (W)", resistor_rating_w)
    if vsupply_v <= vforward_v:
        raise KESError("Supply voltage must exceed LED forward voltage Vf")

    i_a = current_ma / 1e3
    r_exact = (vsupply_v - vforward_v) / i_a
    r_e24 = nearest_e24(r_exact)
    i_actual_a = (vsupply_v - vforward_v) / r_e24
    p_diss = (i_actual_a**2) * r_e24
    margin_pct = (1.0 - p_diss / resistor_rating_w) * 100.0

    warnings = []
    if p_diss > 0.5 * resistor_rating_w:
        warnings.append(
            f"Resistor dissipation ({p_diss*1e3:.1f} mW) exceeds 50% derating of {resistor_rating_w*1e3:.0f} mW package."
        )
    return CalculationResult(
        calculator="led_resistor",
        is_estimate=False,
        equation="R = (Vsupply - Vf) / I;  P = I^2 * R",
        outputs=[
            QuantityOut("Exact resistance", r_exact, "ohm"),
            QuantityOut("Nearest E24 resistor", r_e24, "ohm"),
            QuantityOut("Current with E24", i_actual_a * 1e3, "mA"),
            QuantityOut("Resistor power", p_diss * 1e3, "mW"),
            QuantityOut("Power rating margin", margin_pct, "%"),
        ],
        assumptions=["Constant LED Vf over temperature and current; verify Vf spread in LED datasheet."],
        warnings=warnings,
        inputs={
            "vsupply_v": vsupply_v,
            "vforward_v": vforward_v,
            "current_ma": current_ma,
            "resistor_rating_w": resistor_rating_w,
        },
    )


def calc_ldo_thermal(
    vin_v: float,
    vout_v: float,
    iout_a: float,
    iq_ma: float = 1.0,
    theta_ja_c_per_w: float = 50.0,
    t_ambient_c: float = 25.0,
    tj_max_c: float = 125.0,
) -> CalculationResult:
    _pos("Vin", vin_v)
    _pos("Vout", vout_v)
    _pos("Iout", iout_a)
    _nonneg("Iq", iq_ma)
    _pos("RthetaJA", theta_ja_c_per_w)
    if vin_v <= vout_v:
        raise KESError("Vin must be greater than Vout for an LDO")

    pd = (vin_v - vout_v) * iout_a + vin_v * (iq_ma / 1e3)
    tj = t_ambient_c + pd * theta_ja_c_per_w
    eff = (vout_v * iout_a) / (vin_v * (iout_a + iq_ma / 1e3)) * 100.0
    warnings = []
    if tj > tj_max_c - 15.0:
        warnings.append(
            f"Estimated Tj ({tj:.1f} C) is within 15 C of or above Tj,max ({tj_max_c:.0f} C) — use a buck converter or larger copper area."
        )
    return CalculationResult(
        calculator="ldo_thermal",
        is_estimate=True,
        equation="Pd = (Vin - Vout) * Iout + Vin * Iq;  Tj = Ta + Pd * RthetaJA",
        outputs=[
            QuantityOut("Power dissipation", pd, "W"),
            QuantityOut("Estimated junction temp", tj, "C"),
            QuantityOut("Thermal margin to Tj,max", tj_max_c - tj, "C"),
            QuantityOut("Efficiency", eff, "%"),
        ],
        assumptions=[
            "Steady-state DC load; datasheet RthetaJA depends strongly on PCB copper pour area.",
            "Estimate only — check dropout voltage Vdo across full temperature range.",
        ],
        warnings=warnings,
        inputs={
            "vin_v": vin_v,
            "vout_v": vout_v,
            "iout_a": iout_a,
            "iq_ma": iq_ma,
            "theta_ja_c_per_w": theta_ja_c_per_w,
            "t_ambient_c": t_ambient_c,
        },
    )


def calc_mosfet_loss(
    id_a: float,
    rdson_mohm: float,
    vgs_drive_v: float,
    vgs_th_max_v: float,
    qg_nc: float = 15.0,
    fsw_khz: float = 0.0,
) -> CalculationResult:
    _pos("Drain current Id", id_a)
    _pos("Rds(on) (mOhm)", rdson_mohm)
    _pos("Gate drive Vgs", vgs_drive_v)
    _pos("Max threshold Vgs(th)", vgs_th_max_v)
    _nonneg("Total gate charge Qg (nC)", qg_nc)
    _nonneg("Switching frequency (kHz)", fsw_khz)

    rdson_ohm = rdson_mohm / 1e3
    p_cond = (id_a**2) * rdson_ohm
    p_gate = (qg_nc * 1e-9) * vgs_drive_v * (fsw_khz * 1e3)
    warnings = []
    if vgs_drive_v < vgs_th_max_v * 1.8:
        warnings.append(
            f"Gate drive ({vgs_drive_v:g} V) has low margin over Vgs(th,max) ({vgs_th_max_v:g} V); "
            "verify Rds(on) is specified at or below your Vgs in the datasheet."
        )
    return CalculationResult(
        calculator="mosfet_loss",
        is_estimate=True,
        equation="Pcond = Id^2 * Rds(on);  Pgate = Qg * Vgs * fsw",
        outputs=[
            QuantityOut("Conduction loss", p_cond, "W"),
            QuantityOut("Gate-drive power", p_gate * 1e3, "mW"),
            QuantityOut("Vds drop (on)", id_a * rdson_ohm * 1e3, "mV"),
        ],
        assumptions=[
            "Excludes Vds-Id overlap switching losses; hot Rds(on) at Tj=125 C is typically 1.4x-1.8x 25 C value.",
        ],
        warnings=warnings,
        inputs={
            "id_a": id_a,
            "rdson_mohm": rdson_mohm,
            "vgs_drive_v": vgs_drive_v,
            "vgs_th_max_v": vgs_th_max_v,
            "qg_nc": qg_nc,
            "fsw_khz": fsw_khz,
        },
    )


def calc_buck_estimator(
    vin_v: float,
    vout_v: float,
    iout_a: float,
    fsw_khz: float = 500.0,
    ripple_ratio: float = 0.3,
    vout_ripple_mv: float = 30.0,
    efficiency: float = 0.9,
) -> CalculationResult:
    _pos("Vin", vin_v)
    _pos("Vout", vout_v)
    _pos("Iout", iout_a)
    _pos("Switching frequency (kHz)", fsw_khz)
    _pos("Inductor ripple ratio", ripple_ratio)
    _pos("Target output ripple (mV)", vout_ripple_mv)
    if not (0.5 <= efficiency <= 1.0):
        raise KESError("Efficiency must be in [0.5, 1.0]")
    if vin_v <= vout_v:
        raise KESError("Vin must exceed Vout for a step-down buck converter")

    fsw = fsw_khz * 1e3
    duty = vout_v / (vin_v * efficiency)
    delta_i = ripple_ratio * iout_a
    l_h = vout_v * (vin_v - vout_v) / (delta_i * fsw * vin_v)
    i_peak = iout_a + delta_i / 2.0
    cout_f = delta_i / (8.0 * fsw * (vout_ripple_mv / 1e3))

    warnings = ["Initial component sizing only — verify loop compensation, inductor saturation Isat and MLCC DC-bias derating against IC datasheet."]
    if duty > 0.85:
        warnings.append(f"High duty cycle ({duty*100:.1f}%): check regulator minimum off-time.")
    return CalculationResult(
        calculator="buck_estimator",
        is_estimate=True,
        equation="D = Vout / (Vin * eff);  L = Vout*(Vin - Vout) / (dI * fsw * Vin);  Cout >= dI / (8 * fsw * dVout)",
        outputs=[
            QuantityOut("Duty cycle", duty * 100.0, "%"),
            QuantityOut("Inductance (min)", l_h * 1e6, "uH"),
            QuantityOut("Inductor peak current", i_peak, "A"),
            QuantityOut("Effective Cout (min)", cout_f * 1e6, "uF"),
        ],
        assumptions=[
            "Continuous conduction mode (CCM), zero capacitor ESR ripple term.",
            "MLCC effective capacitance at Vout is often 40%-70% lower than nominal — oversize accordingly.",
        ],
        warnings=warnings,
        inputs={
            "vin_v": vin_v,
            "vout_v": vout_v,
            "iout_a": iout_a,
            "fsw_khz": fsw_khz,
            "ripple_ratio": ripple_ratio,
            "vout_ripple_mv": vout_ripple_mv,
        },
    )


def calc_pcb_trace_width(
    current_a: float,
    temp_rise_c: float = 10.0,
    copper_oz: float = 1.0,
    standard: Literal["IPC-2221 External", "IPC-2221 Internal"] = "IPC-2221 External",
) -> CalculationResult:
    _pos("Current (A)", current_a)
    _pos("Temperature rise (C)", temp_rise_c)
    _pos("Copper weight (oz)", copper_oz)
    if standard not in ("IPC-2221 External", "IPC-2221 Internal"):
        raise KESError(f"Unsupported PCB trace standard: {standard}")

    k = 0.048 if standard == "IPC-2221 External" else 0.024
    area_mils2 = (current_a / (k * (temp_rise_c**0.44))) ** (1.0 / 0.725)
    thickness_mils = copper_oz * 1.378
    width_mils = area_mils2 / thickness_mils
    width_mm = width_mils * 0.0254

    warnings = []
    if current_a > 35 or temp_rise_c < 10 or temp_rise_c > 100:
        warnings.append("Outside empirical IPC-2221 chart bounds (I <= 35 A, 10 C <= dT <= 100 C); prefer IPC-2152 thermal analysis.")
    return CalculationResult(
        calculator="pcb_trace_width",
        is_estimate=True,
        equation=f"A[mil^2] = (I / ({k} * dT^0.44))^(1/0.725);  W = A / (1.378 * oz)  [{standard}]",
        outputs=[
            QuantityOut("Estimated trace width", width_mm, "mm"),
            QuantityOut("Estimated trace width (mils)", width_mils, "mil"),
            QuantityOut("Cross-sectional area", area_mils2, "mil^2"),
        ],
        assumptions=[
            f"Standard: {standard}, isolated conductor in still air, no adjacent heat sources or planes.",
            "Does not account for voltage drop over trace length.",
        ],
        warnings=warnings,
        inputs={"current_a": current_a, "temp_rise_c": temp_rise_c, "copper_oz": copper_oz, "standard": standard},
    )


def calc_rc_filter(r_ohm: float, c_uf: float) -> CalculationResult:
    _pos("Resistance (ohm)", r_ohm)
    _pos("Capacitance (uF)", c_uf)
    c_f = c_uf * 1e-6
    tau_s = r_ohm * c_f
    fc_hz = 1.0 / (2.0 * math.pi * tau_s)
    return CalculationResult(
        calculator="rc_filter",
        is_estimate=False,
        equation="tau = R * C;  fc = 1 / (2 * pi * R * C)",
        outputs=[
            QuantityOut("Time constant tau", tau_s * 1e3, "ms"),
            QuantityOut("-3 dB cutoff fc", fc_hz, "Hz"),
            QuantityOut("10%-90% rise time (~2.2 tau)", 2.197 * tau_s * 1e3, "ms"),
        ],
        assumptions=["First-order ideal RC section with zero source impedance and unloaded output."],
        inputs={"r_ohm": r_ohm, "c_uf": c_uf},
    )


def calc_battery_runtime(capacity_mah: float, v_nom_v: float, avg_current_ma: float, usable_fraction: float = 0.85) -> CalculationResult:
    _pos("Capacity (mAh)", capacity_mah)
    _pos("Nominal voltage (V)", v_nom_v)
    _pos("Average load current (mA)", avg_current_ma)
    if not (0.1 <= usable_fraction <= 1.0):
        raise KESError("Usable fraction must be in [0.1, 1.0]")
    hours = (capacity_mah * usable_fraction) / avg_current_ma
    energy_wh = v_nom_v * (capacity_mah / 1e3)
    return CalculationResult(
        calculator="battery_runtime",
        is_estimate=True,
        equation="t ~= (C_mAh * f_usable) / I_avg;  E ~= V_nom * C_Ah",
        outputs=[
            QuantityOut("Estimated runtime", hours, "h"),
            QuantityOut("Nominal energy", energy_wh, "Wh"),
        ],
        assumptions=[
            f"Assumes {usable_fraction*100:.0f}% usable capacity before cutoff, constant current draw, 25 C cell temperature.",
        ],
        inputs={
            "capacity_mah": capacity_mah,
            "v_nom_v": v_nom_v,
            "avg_current_ma": avg_current_ma,
            "usable_fraction": usable_fraction,
        },
    )


class CalculatorHistoryService:
    def __init__(self, db: Database):
        self.db = db

    def save(self, title: str, result: CalculationResult) -> int:
        with self.db.session() as s:
            rec = CalculationRecord(
                calculator=result.calculator,
                title=title.strip() or result.calculator,
                inputs_json=json.dumps(result.inputs),
                outputs_json=json.dumps(
                    [{"label": o.label, "value": o.value, "unit": o.unit} for o in result.outputs]
                ),
                equation=result.equation,
                assumptions="\n".join(result.assumptions),
            )
            s.add(rec)
            s.flush()
            return rec.id

    def list_saved(self) -> list[CalculationRecord]:
        with self.db.session() as s:
            return list(
                s.execute(select(CalculationRecord).order_by(CalculationRecord.id.desc())).scalars().all()
            )
