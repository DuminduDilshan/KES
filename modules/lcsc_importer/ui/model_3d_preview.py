"""Interactive multi-shape 3D STEP/WRL shaded + wireframe preview widget (KES v2.1)."""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from integrations.sexpr import find_children, head, parse_sexpr, serialize_sexpr

_WRL_POINT_BLOCK_RE = re.compile(r"point\s*\[([^\]]+)\]", re.DOTALL | re.IGNORECASE)
_WRL_INDEX_BLOCK_RE = re.compile(r"coordIndex\s*\[([^\]]+)\]", re.DOTALL | re.IGNORECASE)
_WRL_DIFFUSE_RE = re.compile(
    r"diffuseColor\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s+([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)",
    re.IGNORECASE,
)
_STEP_POINT_RE = re.compile(
    r"CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*([-+0-9.Ee]+)\s*,\s*([-+0-9.Ee]+)\s*,\s*([-+0-9.Ee]+)\s*\)\s*\)",
    re.IGNORECASE,
)

Vec3 = tuple[float, float, float]
TriItem = tuple[Vec3, Vec3, Vec3, tuple[int, int, int]]
MAX_RENDER_TRIS = 5000
MAX_RENDER_EDGES = 6000


@dataclass
class Parsed3DModelInfo:
    valid: bool
    fmt: str
    file_path: Path | None = None
    size_bytes: int = 0
    vertices: list[Vec3] = field(default_factory=list)
    edges: list[tuple[int, int]] = field(default_factory=list)
    triangles: list[TriItem] = field(default_factory=list)
    shape_count: int = 0
    bbox_mm: Vec3 | None = None
    error: str = ""


def _iter_vrml_shapes(text: str) -> list[str]:
    """Extract all brace-balanced ``Shape { ... }`` blocks from a VRML file."""
    blocks: list[str] = []
    pos = 0
    n = len(text)
    for match in re.finditer(r"\bShape\s*\{", text):
        start = match.start()
        if start < pos:
            continue
        brace_idx = text.find("{", start)
        if brace_idx < 0:
            continue
        depth = 0
        i = brace_idx
        while i < n:
            ch = text[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    blocks.append(text[start : i + 1])
                    pos = i + 1
                    break
            i += 1
    return blocks if blocks else [text]


def _box_triangles(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float, rgb: tuple[int, int, int]) -> tuple[list[Vec3], list[tuple[int, int]], list[TriItem]]:
    verts: list[Vec3] = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    edges = [
        (0, 1), (1, 2), (2, 3), (3, 0),
        (4, 5), (5, 6), (6, 7), (7, 4),
        (0, 4), (1, 5), (2, 6), (3, 7),
    ]
    quads = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (2, 3, 7, 6),
        (1, 2, 6, 5),
        (3, 0, 4, 7),
    ]
    tris: list[TriItem] = []
    for a, b, c, d in quads:
        tris.append((verts[a], verts[b], verts[c], rgb))
        tris.append((verts[a], verts[c], verts[d], rgb))
    return verts, edges, tris


def inspect_3d_model(path: Path | None) -> Parsed3DModelInfo:
    """Parse STEP or multi-shape VRML 3D model and extract mesh geometry & bounds."""
    if path is None or not path.is_file():
        return Parsed3DModelInfo(valid=False, fmt="", error="No 3D model available.")
    size = path.stat().st_size
    if size == 0:
        return Parsed3DModelInfo(
            valid=False,
            fmt=path.suffix.upper().lstrip("."),
            file_path=path,
            error="3D model file is empty.",
        )

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return Parsed3DModelInfo(
            valid=False,
            fmt=path.suffix.upper().lstrip("."),
            file_path=path,
            size_bytes=size,
            error=str(exc),
        )

    ext = path.suffix.lower()
    all_verts: list[Vec3] = []
    all_edges: list[tuple[int, int]] = []
    all_tris_by_shape: list[list[TriItem]] = []
    shape_count = 0

    if ext == ".wrl":
        if "#vrml" not in text[:128].lower():
            return Parsed3DModelInfo(
                valid=False, fmt="WRL", file_path=path, size_bytes=size, error="Invalid VRML header."
            )
        blocks = _iter_vrml_shapes(text)
        for blk in blocks:
            pm = _WRL_POINT_BLOCK_RE.search(blk)
            if not pm:
                continue
            nums = [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", pm.group(1))]
            local_verts: list[Vec3] = [
                (nums[i], nums[i + 1], nums[i + 2]) for i in range(0, len(nums) - 2, 3)
            ]
            if not local_verts:
                continue
            shape_count += 1
            base_idx = len(all_verts)
            all_verts.extend(local_verts)

            dm = _WRL_DIFFUSE_RE.search(blk)
            if dm:
                rgb = (
                    max(25, min(255, int(float(dm.group(1)) * 255))),
                    max(25, min(255, int(float(dm.group(2)) * 255))),
                    max(25, min(255, int(float(dm.group(3)) * 255))),
                )
            else:
                rgb = (165, 184, 200)

            shape_tris: list[TriItem] = []
            im = _WRL_INDEX_BLOCK_RE.search(blk)
            if im:
                edge_set: set[tuple[int, int]] = set()
                face: list[int] = []
                for tok in re.findall(r"-?\d+", im.group(1)):
                    idx = int(tok)
                    if idx == -1:
                        if len(face) >= 3:
                            v0 = face[0]
                            for k in range(1, len(face) - 1):
                                v1, v2 = face[k], face[k + 1]
                                if 0 <= v0 < len(local_verts) and 0 <= v1 < len(local_verts) and 0 <= v2 < len(local_verts):
                                    shape_tris.append((local_verts[v0], local_verts[v1], local_verts[v2], rgb))
                        for j in range(len(face)):
                            a, b = face[j], face[(j + 1) % len(face)]
                            if 0 <= a < len(local_verts) and 0 <= b < len(local_verts) and a != b:
                                ga, gb = base_idx + a, base_idx + b
                                edge_set.add((min(ga, gb), max(ga, gb)))
                        face.clear()
                    else:
                        face.append(idx)
                all_edges.extend(sorted(edge_set))
            all_tris_by_shape.append(shape_tris)
    else:
        if "ISO-10303-21" not in text[:256].upper():
            return Parsed3DModelInfo(
                valid=False,
                fmt="STEP",
                file_path=path,
                size_bytes=size,
                error="Invalid STEP header (missing ISO-10303-21).",
            )
        for m in _STEP_POINT_RE.finditer(text):
            try:
                all_verts.append((float(m.group(1)), float(m.group(2)), float(m.group(3))))
            except ValueError:
                continue
            if len(all_verts) >= 4000:
                break
        if all_verts:
            shape_count = 1

    # Proportionally cap triangles per shape so every component part renders cleanly
    total_raw_tris = sum(len(t) for t in all_tris_by_shape)
    triangles: list[TriItem] = []
    if total_raw_tris <= MAX_RENDER_TRIS:
        for tlist in all_tris_by_shape:
            triangles.extend(tlist)
    elif total_raw_tris > 0:
        for tlist in all_tris_by_shape:
            if not tlist:
                continue
            step = max(1, math.ceil(total_raw_tris / MAX_RENDER_TRIS))
            triangles.extend(tlist[::step])

    if len(all_edges) > MAX_RENDER_EDGES:
        estep = max(1, math.ceil(len(all_edges) / MAX_RENDER_EDGES))
        all_edges = all_edges[::estep]

    bbox: Vec3 | None = None
    if all_verts:
        xs = [v[0] for v in all_verts]
        ys = [v[1] for v in all_verts]
        zs = [v[2] for v in all_verts]
        bbox = (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
        if not triangles and not all_edges:
            all_verts, all_edges, triangles = _box_triangles(
                min(xs), max(xs), min(ys), max(ys), min(zs), max(zs), (110, 175, 195)
            )

    return Parsed3DModelInfo(
        valid=True,
        fmt=ext.upper().lstrip("."),
        file_path=path,
        size_bytes=size,
        vertices=all_verts,
        edges=all_edges,
        triangles=triangles,
        shape_count=shape_count,
        bbox_mm=bbox,
    )


class _WireframeCanvas(QWidget):
    """Shaded solid + optional wireframe 3D canvas with drag-orbit and wheel zoom."""

    def __init__(self):
        super().__init__()
        self._info: Parsed3DModelInfo | None = None
        self._yaw = 0.65
        self._pitch = 0.45
        self._zoom = 1.0
        self._extra_yaw = 0.0
        self._wireframe = False
        self._drag_pos = None
        self.setMinimumHeight(210)

    def set_extra_yaw_deg(self, deg: float) -> None:
        self._extra_yaw = math.radians(deg)
        self.update()

    def set_info(self, info: Parsed3DModelInfo | None) -> None:
        self._info = info
        self.update()

    def set_wireframe(self, enabled: bool) -> None:
        self._wireframe = enabled
        self.update()

    def reset_view(self) -> None:
        self._yaw = 0.65
        self._pitch = 0.45
        self._zoom = 1.0
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._drag_pos = event.position()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is None:
            return
        delta = event.position() - self._drag_pos
        self._drag_pos = event.position()
        self._yaw += delta.x() * 0.015
        self._pitch = max(-1.45, min(1.45, self._pitch + delta.y() * 0.015))
        self.update()

    def mouseReleaseEvent(self, _event) -> None:  # noqa: N802
        self._drag_pos = None

    def wheelEvent(self, event) -> None:  # noqa: N802
        step = event.angleDelta().y()
        if step:
            factor = 1.12 if step > 0 else (1.0 / 1.12)
            self._zoom = max(0.4, min(4.0, self._zoom * factor))
            self.update()

    def _rotate_point(self, v: Vec3, center: Vec3, cyaw: float, syaw: float, cp: float, sp: float) -> Vec3:
        x = v[0] - center[0]
        y = v[1] - center[1]
        z = v[2] - center[2]
        rx = x * cyaw - y * syaw
        ry = x * syaw + y * cyaw
        # Pitch rotates around screen X axis: camera looks along rotated +Y depth
        ry_p = ry * cp + z * sp
        rz_p = z * cp - ry * sp
        return (rx, ry_p, rz_p)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outer = self.rect().adjusted(2, 2, -2, -2)
        painter.fillRect(outer, QColor("#161b22"))
        painter.setPen(QPen(QColor("#30363d"), 1.0))
        painter.drawRect(outer)
        rect = outer.adjusted(8, 8, -8, -8)

        if self._info is None or not self._info.valid:
            painter.setPen(QColor("#9aa0a6"))
            msg = self._info.error if self._info and self._info.error else "No 3D model available."
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, msg)
            return

        if not self._info.vertices:
            painter.setPen(QColor("#9aa0a6"))
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                f"Valid {self._info.fmt} model ({self._info.size_bytes:,} B)",
            )
            return

        verts = self._info.vertices
        xs = [v[0] for v in verts]
        ys = [v[1] for v in verts]
        zs = [v[2] for v in verts]
        center = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2)
        span = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 1e-6)
        scale = min(rect.width(), rect.height()) * 0.78 * self._zoom / span

        total_yaw = self._yaw + self._extra_yaw
        cyaw, syaw = math.cos(total_yaw), math.sin(total_yaw)
        cp, sp = math.cos(self._pitch), math.sin(self._pitch)
        ox, oy = rect.center().x(), rect.center().y()

        if not self._wireframe and self._info.triangles:
            # Directional light vector (normalized approx)
            lx, ly, lz = -0.35, -0.55, 0.75
            projected_tris: list[tuple[float, QPolygonF, QColor]] = []
            for p0, p1, p2, base_rgb in self._info.triangles:
                r0 = self._rotate_point(p0, center, cyaw, syaw, cp, sp)
                r1 = self._rotate_point(p1, center, cyaw, syaw, cp, sp)
                r2 = self._rotate_point(p2, center, cyaw, syaw, cp, sp)
                ux, uy, uz = r1[0] - r0[0], r1[1] - r0[1], r1[2] - r0[2]
                vx, vy, vz = r2[0] - r0[0], r2[1] - r0[1], r2[2] - r0[2]
                nx = uy * vz - uz * vy
                ny = uz * vx - ux * vz
                nz = ux * vy - uy * vx
                nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
                if nlen <= 1e-12:
                    continue
                ndotl = abs((nx * lx + ny * ly + nz * lz) / nlen)
                shade = 0.35 + 0.65 * ndotl
                col = QColor(
                    min(255, int(base_rgb[0] * shade)),
                    min(255, int(base_rgb[1] * shade)),
                    min(255, int(base_rgb[2] * shade)),
                )
                depth = (r0[1] + r1[1] + r2[1]) / 3.0
                poly = QPolygonF(
                    [
                        QPointF(ox + r0[0] * scale, oy - r0[2] * scale),
                        QPointF(ox + r1[0] * scale, oy - r1[2] * scale),
                        QPointF(ox + r2[0] * scale, oy - r2[2] * scale),
                    ]
                )
                projected_tris.append((depth, poly, col))

            # Painter's algorithm: farthest depth (+y) first -> nearest (-y) last
            projected_tris.sort(key=lambda item: item[0], reverse=True)
            for _depth, poly, col in projected_tris:
                painter.setBrush(col)
                painter.setPen(QPen(col.darker(118), 0.5))
                painter.drawPolygon(poly)
            return

        if not self._info.edges:
            painter.setPen(QColor("#9aa0a6"))
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                f"Valid {self._info.fmt} model ({self._info.size_bytes:,} B)",
            )
            return

        projected: list[tuple[float, float]] = []
        for v in verts:
            rv = self._rotate_point(v, center, cyaw, syaw, cp, sp)
            projected.append((ox + rv[0] * scale, oy - rv[2] * scale))

        painter.setPen(QPen(QColor("#4ec9b0"), 1.1))
        for a, b in self._info.edges:
            pa, pb = projected[a], projected[b]
            painter.drawLine(int(pa[0]), int(pa[1]), int(pb[0]), int(pb[1]))


def _fmt_xyz_num(val: float) -> str:
    return "0" if abs(val) < 1e-6 else f"{val:.4f}".rstrip("0").rstrip(".")


def apply_model_transform_to_footprint(
    fp_path: Path,
    offset_xyz: tuple[float, float, float],
    rotate_xyz: tuple[float, float, float],
) -> None:
    """Update `(offset (xyz ...))` and `(rotate (xyz ...))` inside every `(model ...)` node."""
    if not fp_path.is_file():
        return
    tree = parse_sexpr(fp_path.read_text(encoding="utf-8"))
    if head(tree) not in ("footprint", "module"):
        return
    off_node = ["offset", ["xyz", *(_fmt_xyz_num(v) for v in offset_xyz)]]
    rot_node = ["rotate", ["xyz", *(_fmt_xyz_num(v) for v in rotate_xyz)]]
    changed = False
    for m_node in find_children(tree, "model"):
        replaced_off = False
        replaced_rot = False
        for i, ch in enumerate(m_node):
            if isinstance(ch, list) and head(ch) == "offset":
                m_node[i] = list(off_node)
                replaced_off = True
            elif isinstance(ch, list) and head(ch) == "rotate":
                m_node[i] = list(rot_node)
                replaced_rot = True
        if not replaced_off:
            m_node.append(list(off_node))
        if not replaced_rot:
            m_node.append(list(rot_node))
        changed = True
    if changed:
        fp_path.write_text(serialize_sexpr(tree) + "\n", encoding="utf-8")


class Model3DPreviewWidget(QWidget):
    """Displays validated 3D STEP/WRL shaded + wireframe preview, dimensions, transforms & actions."""

    transform_changed = Signal(tuple, tuple)

    def __init__(self):
        super().__init__()
        self._primary_path: Path | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)

        self.canvas = _WireframeCanvas()
        lay.addWidget(self.canvas, 1)

        # Compact inline 3D orientation / offset adjusters
        tfm = QHBoxLayout()
        tfm.setSpacing(6)
        tfm.addWidget(QLabel("Z-Rot:"))
        self.rot_z_combo = QComboBox()
        for deg in (0, 90, 180, 270):
            self.rot_z_combo.addItem(f"{deg}°", float(deg))
        self.rot_z_combo.currentIndexChanged.connect(lambda _i: self._on_transform_edited())
        tfm.addWidget(self.rot_z_combo)

        def _spin(tip: str) -> QDoubleSpinBox:
            sp = QDoubleSpinBox()
            sp.setRange(-100.0, 100.0)
            sp.setDecimals(2)
            sp.setSingleStep(0.25)
            sp.setToolTip(tip)
            sp.valueChanged.connect(lambda _v: self._on_transform_edited())
            return sp

        tfm.addWidget(QLabel("Offset (mm):"))
        self.offset_x_spin = _spin("X offset (mm)")
        self.offset_y_spin = _spin("Y offset (mm)")
        self.offset_z_spin = _spin("Z offset (mm)")
        tfm.addWidget(self.offset_x_spin)
        tfm.addWidget(self.offset_y_spin)
        tfm.addWidget(self.offset_z_spin)
        self.reset_tfm_btn = QPushButton("Reset Tfm")
        self.reset_tfm_btn.clicked.connect(self.reset_transform)
        tfm.addWidget(self.reset_tfm_btn)
        tfm.addStretch()
        lay.addLayout(tfm)

        bottom = QHBoxLayout()
        self.meta_lbl = QLabel("No 3D model")
        self.meta_lbl.setWordWrap(True)
        self.meta_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.meta_lbl.setStyleSheet("background: transparent; font-size: 11px;")

        self.wireframe_chk = QCheckBox("Wireframe")
        self.wireframe_chk.toggled.connect(self.canvas.set_wireframe)
        self.reset_view_btn = QPushButton("Reset View")
        self.reset_view_btn.setEnabled(False)
        self.reset_view_btn.clicked.connect(self.canvas.reset_view)
        self.open_btn = QPushButton("Open 3D File")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self._open_file)

        bottom.addWidget(self.meta_lbl, 1)
        bottom.addWidget(self.wireframe_chk)
        bottom.addWidget(self.reset_view_btn)
        bottom.addWidget(self.open_btn)
        lay.addLayout(bottom)

    def current_transform(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        off = (
            float(self.offset_x_spin.value()),
            float(self.offset_y_spin.value()),
            float(self.offset_z_spin.value()),
        )
        rz = float(self.rot_z_combo.currentData() or 0.0)
        return off, (0.0, 0.0, rz)

    def reset_transform(self) -> None:
        self.rot_z_combo.blockSignals(True)
        self.offset_x_spin.blockSignals(True)
        self.offset_y_spin.blockSignals(True)
        self.offset_z_spin.blockSignals(True)
        self.rot_z_combo.setCurrentIndex(0)
        self.offset_x_spin.setValue(0.0)
        self.offset_y_spin.setValue(0.0)
        self.offset_z_spin.setValue(0.0)
        self.rot_z_combo.blockSignals(False)
        self.offset_x_spin.blockSignals(False)
        self.offset_y_spin.blockSignals(False)
        self.offset_z_spin.blockSignals(False)
        self._on_transform_edited()

    def _on_transform_edited(self) -> None:
        off, rot = self.current_transform()
        self.canvas.set_extra_yaw_deg(rot[2])
        self.transform_changed.emit(off, rot)

    def set_models(self, model_paths: list[Path]) -> Parsed3DModelInfo:
        valid_paths = [p for p in model_paths if p.is_file()]
        if not valid_paths:
            self._primary_path = None
            info = Parsed3DModelInfo(valid=False, fmt="", error="No 3D model generated.")
            self.canvas.set_info(info)
            self.meta_lbl.setText("No 3D model available.")
            self.open_btn.setEnabled(False)
            self.reset_view_btn.setEnabled(False)
            return info

        wrl = next((p for p in valid_paths if p.suffix.lower() == ".wrl"), None)
        step = next((p for p in valid_paths if p.suffix.lower() in (".step", ".stp")), None)
        canvas_src = wrl or valid_paths[0]
        step_info = inspect_3d_model(step) if step else None
        canvas_info = inspect_3d_model(canvas_src)

        self._primary_path = step or valid_paths[0]
        self.canvas.reset_view()
        self.canvas.set_info(canvas_info)
        self.open_btn.setEnabled(True)
        self.reset_view_btn.setEnabled(True)

        fmt_names = ", ".join(p.name for p in valid_paths)
        dim_source = step_info if (step_info and step_info.bbox_mm) else canvas_info
        dim_txt = (
            f" | {dim_source.bbox_mm[0]:.2f} x {dim_source.bbox_mm[1]:.2f} x {dim_source.bbox_mm[2]:.2f} mm"
            if dim_source.bbox_mm
            else ""
        )
        shapes_txt = f" | {canvas_info.shape_count} shape(s)" if canvas_info.shape_count > 1 else ""
        self.meta_lbl.setText(
            f"{fmt_names} ({self._primary_path.stat().st_size:,} B{dim_txt}{shapes_txt}) — drag to rotate, scroll to zoom"
        )
        return step_info or canvas_info

    def _open_file(self) -> None:
        if self._primary_path and self._primary_path.is_file():
            if os.name == "nt":
                os.startfile(self._primary_path)  # type: ignore[attr-defined]
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._primary_path)))
