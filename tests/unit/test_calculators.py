"""Unit & UI tests for KES v0.5 Engineering Calculators vs hand calculations."""

from __future__ import annotations

import math

import pytest

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from core.exceptions import KESError
from core.services.calculator_service import (
    CalculatorHistoryService,
    calc_battery_runtime,
    calc_buck_estimator,
    calc_ldo_thermal,
    calc_led_resistor,
    calc_mosfet_loss,
    calc_pcb_trace_width,
    calc_rc_filter,
    calc_voltage_divider,
)
from database.database import Database
from modules.engineering_calculator.page import EngineeringCalculatorPage


def test_voltage_divider_hand_calc():
    # 12 V into 20k + 10k -> 4.0 V, 0.4 mA; +/-1% -> min = 12*9.9/(20.2+9.9) = 3.94684 V
    r = calc_voltage_divider(12.0, 20_000.0, 10_000.0, tol_pct=1.0)
    assert math.isclose(r.value_of("Vout (nominal)"), 4.0, rel_tol=1e-9)
    assert math.isclose(r.value_of("Divider current"), 0.4, rel_tol=1e-9)
    assert math.isclose(r.value_of("Vout (min, worst-case tol)"), 12 * 9.9 / 30.1, rel_tol=1e-6)


def test_led_resistor_and_derating_warning():
    # (5 - 2) / 0.01 = 300 ohm exact (300 is in E24!) -> P = 0.03 W = 30 mW
    r = calc_led_resistor(5.0, 2.0, 10.0, resistor_rating_w=0.05)
    assert math.isclose(r.value_of("Exact resistance"), 300.0)
    assert math.isclose(r.value_of("Nearest E24 resistor"), 300.0)
    assert math.isclose(r.value_of("Resistor power"), 30.0)
    assert r.warnings  # 30 mW > 50% of 50 mW


def test_ldo_thermal_hand_calc():
    # Pd = (12 - 3.3)*0.2 + 12*0.001 = 1.752 W; Tj = 25 + 1.752*60 = 130.12 C -> thermal warning!
    r = calc_ldo_thermal(12.0, 3.3, 0.2, iq_ma=1.0, theta_ja_c_per_w=60.0, t_ambient_c=25.0)
    assert r.is_estimate
    assert math.isclose(r.value_of("Power dissipation"), 1.752, rel_tol=1e-9)
    assert math.isclose(r.value_of("Estimated junction temp"), 130.12, rel_tol=1e-9)
    assert r.warnings


def test_mosfet_loss_and_low_gate_drive_warning():
    # Id=10 A, Rds=10 mOhm -> Pcond = 100 * 0.01 = 1.0 W; Qg=20 nC, Vgs=3.3 V, 100 kHz -> 6.6 mW
    r = calc_mosfet_loss(10.0, 10.0, vgs_drive_v=3.3, vgs_th_max_v=2.5, qg_nc=20.0, fsw_khz=100.0)
    assert math.isclose(r.value_of("Conduction loss"), 1.0, rel_tol=1e-9)
    assert math.isclose(r.value_of("Gate-drive power"), 6.6, rel_tol=1e-6)
    assert r.warnings  # 3.3 V < 1.8 * 2.5 V


def test_buck_estimator_hand_calc():
    # 24 V -> 5 V @ 2 A, 500 kHz, dI = 0.6 A -> L = 5*19 / (0.6 * 5e5 * 24) = 13.1944 uH
    r = calc_buck_estimator(24.0, 5.0, 2.0, fsw_khz=500.0, ripple_ratio=0.3, vout_ripple_mv=30.0)
    assert math.isclose(r.value_of("Inductance (min)"), 95.0 / (0.6 * 0.5 * 24.0), rel_tol=1e-6)
    assert math.isclose(r.value_of("Inductor peak current"), 2.3, rel_tol=1e-9)


def test_pcb_trace_internal_wider_than_external():
    ext = calc_pcb_trace_width(3.0, 10.0, 1.0, "IPC-2221 External")
    internal = calc_pcb_trace_width(3.0, 10.0, 1.0, "IPC-2221 Internal")
    # Internal layer k=0.024 is half external k=0.048 -> strictly wider trace
    assert internal.value_of("Estimated trace width") > ext.value_of("Estimated trace width") * 2.0
    assert math.isclose(ext.value_of("Estimated trace width"), 1.34, rel_tol=0.03)


def test_rc_and_battery_hand_calc():
    rc = calc_rc_filter(1_000.0, 0.1)  # tau = 0.1 ms, fc = 1591.55 Hz
    assert math.isclose(rc.value_of("Time constant tau"), 0.1, rel_tol=1e-9)
    assert math.isclose(rc.value_of("-3 dB cutoff fc"), 10_000 / (2 * math.pi), rel_tol=1e-6)

    bat = calc_battery_runtime(2000.0, 3.7, 100.0, usable_fraction=0.85)
    assert math.isclose(bat.value_of("Estimated runtime"), 17.0, rel_tol=1e-9)
    assert math.isclose(bat.value_of("Nominal energy"), 7.4, rel_tol=1e-9)


@pytest.mark.parametrize(
    "fn,args",
    [
        (calc_voltage_divider, (5.0, -10.0, 10.0)),
        (calc_led_resistor, (1.8, 2.1, 10.0)),
        (calc_ldo_thermal, (3.3, 5.0, 0.1)),
        (calc_buck_estimator, (5.0, 12.0, 1.0)),
        (calc_pcb_trace_width, (0.0, 10.0, 1.0)),
    ],
)
def test_invalid_inputs_rejected(fn, args):
    with pytest.raises(KESError):
        fn(*args)


def test_save_history_and_ui(qtbot):
    db = Database()
    db.migrate()
    hist = CalculatorHistoryService(db)
    hist.save("3V3 Rail", calc_voltage_divider(5.0, 10_000, 20_000))
    assert len(hist.list_saved()) == 1
    db.close()

    ctx = ApplicationContext()
    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    win.open_module("Engineering Calculator")
    page = win._pages_by_name["Engineering Calculator"]
    assert isinstance(page, EngineeringCalculatorPage)
    for i in range(page.calc_combo.count()):
        page.calc_combo.setCurrentIndex(i)
        page.compute()
        assert "Equation:" in page.out_box.toPlainText()
