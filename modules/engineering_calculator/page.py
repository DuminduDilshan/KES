"""Engineering Calculator UI page (spec §11)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_helpers import make_card, make_page_header
from core.exceptions import KESError
from core.services.calculator_service import (
    CalculationResult,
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


def _spin(val: float, lo: float = 0.0001, hi: float = 1e9, dec: int = 3, suffix: str = "") -> QDoubleSpinBox:
    sb = QDoubleSpinBox()
    sb.setDecimals(dec)
    sb.setRange(lo, hi)
    sb.setValue(val)
    if suffix:
        sb.setSuffix(f" {suffix}")
    return sb


class EngineeringCalculatorPage(QWidget):
    def __init__(self, ctx: ApplicationContext):
        super().__init__()
        self.ctx = ctx
        self.history = CalculatorHistoryService(ctx.db)
        self._last_result: CalculationResult | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(
            make_page_header(
                "Engineering Calculator",
                "Calculations display explicit units, equations, tolerances and assumptions — never a substitute for thermal/stability validation.",
            )
        )

        split = QSplitter()
        lcard, llay = make_card("Inputs")
        self.calc_combo = QComboBox()
        self.forms = QStackedWidget()
        self._runners = []
        self._setup_calculators()
        self.calc_combo.currentIndexChanged.connect(self.forms.setCurrentIndex)
        llay.addWidget(self.calc_combo)
        llay.addWidget(self.forms)

        btns = QHBoxLayout()
        run_btn = QPushButton("Compute")
        run_btn.setObjectName("Primary")
        run_btn.clicked.connect(self.compute)
        save_btn = QPushButton("Save Result...")
        save_btn.clicked.connect(self._save_current)
        btns.addWidget(run_btn)
        btns.addWidget(save_btn)
        llay.addLayout(btns)
        llay.addStretch()
        split.addWidget(lcard)

        rcard, rlay = make_card("Results, Equation & Assumptions")
        self.out_box = QPlainTextEdit()
        self.out_box.setReadOnly(True)
        rlay.addWidget(self.out_box, 2)
        self.saved_table = QTableWidget(0, 3)
        self.saved_table.setHorizontalHeaderLabels(["Saved Title", "Calculator", "Equation"])
        self.saved_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.saved_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        rlay.addWidget(self.saved_table, 1)
        split.addWidget(rcard)
        split.setSizes([400, 620])
        lay.addWidget(split, 1)

        self.refresh_saved()
        self.compute()

    def _add_calc(self, name: str, fields: list[tuple[str, QWidget]], runner) -> None:
        w = QWidget()
        f = QFormLayout(w)
        for label, widget in fields:
            f.addRow(label, widget)
        self.calc_combo.addItem(name)
        self.forms.addWidget(w)
        self._runners.append(runner)

    def _setup_calculators(self) -> None:
        vin, r1, r2, tol = _spin(5.0, 0, 1e4, 3, "V"), _spin(10000, 1, 1e9, 1, "ohm"), _spin(20000, 1, 1e9, 1, "ohm"), _spin(1.0, 0, 20, 2, "%")
        self._add_calc("Voltage Divider", [("Vin:", vin), ("R1 (top):", r1), ("R2 (bottom):", r2), ("Tolerance:", tol)], lambda: calc_voltage_divider(vin.value(), r1.value(), r2.value(), tol.value()))

        vs, vf, iled, pr = _spin(5.0, 0.1, 1000, 2, "V"), _spin(2.0, 0, 100, 2, "V"), _spin(10.0, 0.01, 5000, 2, "mA"), _spin(0.125, 0.01, 100, 3, "W")
        self._add_calc("LED Current-Limiting Resistor", [("Vsupply:", vs), ("LED Vf:", vf), ("Target current:", iled), ("Resistor rating:", pr)], lambda: calc_led_resistor(vs.value(), vf.value(), iled.value(), pr.value()))

        lvin, lvout, liout, lth, lta = _spin(5.0, 0.5, 100, 2, "V"), _spin(3.3, 0.5, 100, 2, "V"), _spin(0.25, 0.001, 20, 3, "A"), _spin(55.0, 1, 500, 1, "C/W"), _spin(25.0, -40, 125, 1, "C")
        self._add_calc("LDO Dissipation & Thermal", [("Vin:", lvin), ("Vout:", lvout), ("Iout:", liout), ("RthetaJA:", lth), ("Ambient Ta:", lta)], lambda: calc_ldo_thermal(lvin.value(), lvout.value(), liout.value(), theta_ja_c_per_w=lth.value(), t_ambient_c=lta.value()))

        mid, mrds, mvgs, mvth, mqg, mfsw = _spin(5.0, 0.01, 500, 2, "A"), _spin(12.0, 0.1, 1e5, 2, "mOhm"), _spin(5.0, 0.5, 30, 2, "V"), _spin(2.2, 0.1, 20, 2, "V"), _spin(15.0, 0, 1000, 1, "nC"), _spin(100.0, 0, 5000, 1, "kHz")
        self._add_calc("MOSFET Loss & Gate Check", [("Id:", mid), ("Rds(on):", mrds), ("Vgs drive:", mvgs), ("Vgs(th,max):", mvth), ("Qg:", mqg), ("fsw:", mfsw)], lambda: calc_mosfet_loss(mid.value(), mrds.value(), mvgs.value(), mvth.value(), mqg.value(), mfsw.value()))

        bvin, bvout, biout, bfsw = _spin(24.0, 1, 200, 2, "V"), _spin(5.0, 0.5, 100, 2, "V"), _spin(2.0, 0.01, 50, 2, "A"), _spin(500.0, 10, 5000, 1, "kHz")
        self._add_calc("Buck Converter Estimator", [("Vin:", bvin), ("Vout:", bvout), ("Iout:", biout), ("fsw:", bfsw)], lambda: calc_buck_estimator(bvin.value(), bvout.value(), biout.value(), bfsw.value()))

        ti, tdt, toz = _spin(2.0, 0.01, 100, 2, "A"), _spin(10.0, 1, 150, 1, "C"), _spin(1.0, 0.25, 10, 2, "oz")
        tstd = QComboBox()
        tstd.addItems(["IPC-2221 External", "IPC-2221 Internal"])
        self._add_calc("PCB Trace Width", [("Current:", ti), ("Temp rise dT:", tdt), ("Copper weight:", toz), ("Standard:", tstd)], lambda: calc_pcb_trace_width(ti.value(), tdt.value(), toz.value(), tstd.currentText()))  # type: ignore[arg-type]

        rc_r, rc_c = _spin(1000.0, 0.1, 1e9, 2, "ohm"), _spin(0.1, 1e-6, 1e6, 4, "uF")
        self._add_calc("RC Timing / Low-Pass Filter", [("R:", rc_r), ("C:", rc_c)], lambda: calc_rc_filter(rc_r.value(), rc_c.value()))

        bcap, bvnom, bcur = _spin(2000.0, 1, 1e6, 1, "mAh"), _spin(3.7, 0.5, 100, 2, "V"), _spin(50.0, 0.01, 1e5, 2, "mA")
        self._add_calc("Battery Runtime", [("Capacity:", bcap), ("Nominal voltage:", bvnom), ("Average load:", bcur)], lambda: calc_battery_runtime(bcap.value(), bvnom.value(), bcur.value()))

    def compute(self) -> None:
        idx = self.calc_combo.currentIndex()
        try:
            res = self._runners[idx]()
        except KESError as exc:
            self.out_box.setPlainText(f"Input validation error:\n{exc}")
            self._last_result = None
            return
        self._last_result = res
        kind = "ENGINEERING ESTIMATE" if res.is_estimate else "ANALYTICAL RESULT (with stated idealizations)"
        lines = [f"Classification: {kind}", f"Equation: {res.equation}", "", "Outputs:"]
        for o in res.outputs:
            lines.append(f"  - {o.label}: {o.value:.4g} {o.unit}")
        lines += ["", "Assumptions:"] + [f"  * {a}" for a in res.assumptions]
        if res.warnings:
            lines += ["", "Warnings:"] + [f"  ! {w}" for w in res.warnings]
        self.out_box.setPlainText("\n".join(lines))

    def _save_current(self) -> None:
        if self._last_result is None:
            return
        title, ok = QInputDialog.getText(self, "Save Calculation", "Record title:", text=self.calc_combo.currentText())
        if not ok:
            return
        self.history.save(title, self._last_result)
        self.refresh_saved()

    def refresh_saved(self) -> None:
        rows = self.history.list_saved()
        self.saved_table.setRowCount(len(rows))
        for r, rec in enumerate(rows):
            self.saved_table.setItem(r, 0, QTableWidgetItem(rec.title))
            self.saved_table.setItem(r, 1, QTableWidgetItem(rec.calculator))
            self.saved_table.setItem(r, 2, QTableWidgetItem(rec.equation))
