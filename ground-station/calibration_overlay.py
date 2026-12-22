"""
calibration_overlay.py — Semi-transparent calibration wizard overlay.

Shown on top of the 3D attitude view during joystick calibration.
Two-step flow:
  Step 1: Center sticks → click START
  Step 2: Move all sticks to extremes → live bars update → click FINISH
"""

from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPainter, QColor, QPen, QBrush, QFont, QFontMetrics


# ── Button style ────────────────────────────────────────────────────
_CAL_BTN = """
    QPushButton {{
        background-color: {bg};
        color: {fg};
        font-family: 'Menlo', monospace;
        font-size: 11px;
        font-weight: bold;
        border: 1px solid {border};
        border-radius: 4px;
        padding: 6px 20px;
        min-width: 100px;
    }}
    QPushButton:hover {{ background-color: {hover}; }}
    QPushButton:pressed {{ background-color: {pressed}; }}
"""

START_STYLE = _CAL_BTN.format(
    bg="#0a2a15", fg="#00ff64", border="#00ff64",
    hover="#0d3d1e", pressed="#064010"
)
FINISH_STYLE = _CAL_BTN.format(
    bg="#0a1a2a", fg="#66bbff", border="#3388cc",
    hover="#0d2540", pressed="#061830"
)
CANCEL_STYLE = _CAL_BTN.format(
    bg="#1a1a30", fg="#888899", border="#444455",
    hover="#252540", pressed="#111125"
)

AXIS_NAMES = ["Roll", "Pitch", "Throttle", "Yaw"]
AXIS_COLORS = [
    QColor(0, 200, 100),   # Roll - green
    QColor(100, 150, 255),  # Pitch - blue
    QColor(255, 180, 50),   # Throttle - amber
    QColor(255, 100, 100),  # Yaw - red
]


class AxisBar(QWidget):
    """Horizontal bar showing axis value with min/max markers."""

    def __init__(self, name, color, parent=None):
        super().__init__(parent)
        self._name = name
        self._color = color
        self._raw = 0.0
        self._min = 0.0
        self._max = 0.0
        self._center = 0.0
        self.setFixedHeight(32)
        self.setMinimumWidth(280)

    def set_data(self, raw, mn, mx, center):
        self._raw = raw
        self._min = mn
        self._max = mx
        self._center = center
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()

        # Label area
        label_w = 70
        bar_x = label_w + 4
        bar_w = w - bar_x - 8
        bar_y = 4
        bar_h = h - 8

        # Label
        p.setPen(QPen(self._color, 1))
        p.setFont(QFont("Menlo", 10, QFont.Weight.Bold))
        p.drawText(0, 0, label_w, h, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   self._name)

        # Bar background
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(30, 30, 50)))
        p.drawRoundedRect(bar_x, bar_y, bar_w, bar_h, 3, 3)

        # Center line
        cx = bar_x + bar_w / 2
        p.setPen(QPen(QColor(80, 80, 100), 1))
        p.drawLine(int(cx), bar_y, int(cx), bar_y + bar_h)

        def val_to_x(v):
            return bar_x + (v + 1.0) / 2.0 * bar_w

        # Min/Max markers (filled region)
        if self._max > self._min:
            mn_x = val_to_x(self._min)
            mx_x = val_to_x(self._max)
            fill_color = QColor(self._color)
            fill_color.setAlpha(40)
            p.setBrush(QBrush(fill_color))
            p.drawRect(int(mn_x), bar_y + 1, int(mx_x - mn_x), bar_h - 2)

            # Min/Max edge lines
            p.setPen(QPen(self._color, 2))
            p.drawLine(int(mn_x), bar_y, int(mn_x), bar_y + bar_h)
            p.drawLine(int(mx_x), bar_y, int(mx_x), bar_y + bar_h)

        # Center marker (triangle)
        ct_x = val_to_x(self._center)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 0, 150)))
        size = 4
        from PyQt6.QtGui import QPolygonF
        from PyQt6.QtCore import QPointF
        p.drawPolygon(QPolygonF([
            QPointF(ct_x, bar_y + bar_h),
            QPointF(ct_x - size, bar_y + bar_h + size),
            QPointF(ct_x + size, bar_y + bar_h + size),
        ]))

        # Current value indicator (bright dot)
        raw_x = val_to_x(self._raw)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255)))
        p.drawEllipse(int(raw_x) - 4, bar_y + bar_h // 2 - 4, 8, 8)

        # Value text
        p.setPen(QPen(QColor(200, 200, 200), 1))
        p.setFont(QFont("Menlo", 8))
        txt = f"{self._raw:+.2f}"
        p.drawText(bar_x + bar_w + 2, 0, 50, h,
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, txt)

        p.end()


class CalibrationOverlay(QWidget):
    """Semi-transparent overlay for joystick calibration wizard."""

    start_recording = pyqtSignal()    # User clicked START (center recorded)
    finish_recording = pyqtSignal(object)   # User clicked FINISH, sends [axis_mapping]
    cancel_requested = pyqtSignal()   # User clicked CANCEL
    reset_detection = pyqtSignal()    # Request to reset motion detection

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.setStyleSheet("background: transparent;")
        self._step = 0
        self._mapping = [-1, -1, -1, -1]  # Roll, Pitch, Throttle, Yaw
        self._detected_axis = -1
        self._build_ui()
        self.hide()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(12)

        # Title
        self._title = QLabel("JOYSTICK CALIBRATION")
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title.setStyleSheet(
            "color: #66ffaa; font-family: 'Menlo', monospace; "
            "font-size: 16px; font-weight: bold; background: transparent;"
        )
        layout.addWidget(self._title)

        # Instructions
        self._instr = QLabel()
        self._instr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._instr.setWordWrap(True)
        self._instr.setStyleSheet(
            "color: #ccddee; font-family: 'Menlo', monospace; "
            "font-size: 12px; background: transparent; padding: 8px;"
        )
        layout.addWidget(self._instr)

        # Step indicator
        self._step_lbl = QLabel()
        self._step_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._step_lbl.setStyleSheet(
            "color: #ffcc00; font-family: 'Menlo', monospace; "
            "font-size: 11px; font-weight: bold; background: transparent;"
        )
        layout.addWidget(self._step_lbl)

        # Axis bars (hidden during step 1)
        self._bars_container = QWidget()
        bars_layout = QVBoxLayout(self._bars_container)
        bars_layout.setContentsMargins(20, 8, 20, 8)
        bars_layout.setSpacing(4)
        self._bars = []
        for i, name in enumerate(AXIS_NAMES):
            bar = AxisBar(name, AXIS_COLORS[i])
            bars_layout.addWidget(bar)
            self._bars.append(bar)
        self._bars_container.setStyleSheet("background: transparent;")
        layout.addWidget(self._bars_container)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)

        self._cancel_btn = QPushButton("CANCEL")
        self._cancel_btn.setStyleSheet(CANCEL_STYLE)
        self._cancel_btn.clicked.connect(self._on_cancel)
        btn_row.addWidget(self._cancel_btn)

        btn_row.addStretch()

        self._action_btn = QPushButton("START")
        self._action_btn.setStyleSheet(START_STYLE)
        self._action_btn.clicked.connect(self._on_action)
        btn_row.addWidget(self._action_btn)

        layout.addLayout(btn_row)
        layout.addStretch()

        self._set_step(1)

    def _set_step(self, step):
        self._step = step
        self._detected_axis = -1  # Reset detected axis for this step
        
        # Hide bars by default, show in specific steps
        self._bars_container.hide()
        
        if step == 1:
            # ── Step 1: Center ──
            self._step_lbl.setText("STEP 1: CENTER")
            self._instr.setText(
                "Leave all sticks at CENTER position.\n"
                "Do not touch the joystick.\n\n"
                "Click START to begin."
            )
            self._action_btn.setText("START")
            self._action_btn.setStyleSheet(START_STYLE)
            self._action_btn.setEnabled(True)

        elif 2 <= step <= 5:
            # ── Steps 2-5: Axis Detection ──
            axis_idx = step - 2
            axis_name = AXIS_NAMES[axis_idx]
            self._step_lbl.setText(f"STEP {step}: DETECT {axis_name.upper()}")
            
            # Reset motion detection in worker
            self.reset_detection.emit()
            
            self._instr.setText(
                f"Move the {axis_name.upper()} control.\n"
                "• Roll/Pitch: move stick full extent.\n"
                "• Throttle: move min to max.\n\n"
                "Detected Axis: WAIT..."
            )
            self._action_btn.setText("NEXT")
            self._action_btn.setStyleSheet(START_STYLE)
            self._action_btn.setEnabled(False) # Wait for detection
            
            # Show bars container but maybe only one bar?
            # We'll re-purpose the bars to show the candidate
            self._bars_container.show()
            for b in self._bars: b.hide()
            
        elif step == 6:
            # ── Step 6: Range Calibration ──
            self._step_lbl.setText("STEP 6: CALIBRATE LIMITS")
            self._instr.setText(
                "Move ALL sticks to their FULL RANGE:\n"
                "• Circles: Roll / Pitch\n"
                "• Sliders: Throttle / Yaw\n\n"
                "Watch the bars expand, then click FINISH."
            )
            self._action_btn.setText("FINISH")
            self._action_btn.setStyleSheet(FINISH_STYLE)
            self._action_btn.setEnabled(True)
            
            self._bars_container.show()
            for i, b in enumerate(self._bars):
                b.show()
                # Update label to show mapping
                raw_idx = self._mapping[i]
                b._name = f"{AXIS_NAMES[i]} (Ax{raw_idx})" if raw_idx >= 0 else AXIS_NAMES[i]

    def _on_action(self):
        if self._step == 1:
            self.start_recording.emit()
            self._set_step(2)
        elif 2 <= self._step <= 5:
            # Confirm detected axis
            axis_idx = self._step - 2
            if self._detected_axis >= 0:
                self._mapping[axis_idx] = self._detected_axis
                self._set_step(self._step + 1)
        elif self._step == 6:
            self.finish_recording.emit(self._mapping)
            self.hide()
            self._set_step(1)

    def _on_cancel(self):
        self.cancel_requested.emit()
        self.hide()
        self._set_step(1)

    def update_bars(self, data: dict):
        """Update axis bars with live calibration data."""
        raw = data.get("raw", [])
        mins = data.get("mins", [])
        maxs = data.get("maxs", [])
        center = data.get("center", [])
        deltas = data.get("deltas", [])  # New debug info
        
        # Determine used axes (exclude current step's slot if we were re-doing it, but usually we fill sequentially)
        # _mapping is [-1, -1, -1, -1] initially.
        used_axes = set(filter(lambda x: x >= 0, self._mapping))
        
        if self._step == 1:
            return  # No bars shown

        elif 2 <= self._step <= 5:
            # ── Detection mode ──
            
            # Find best candidate manually to exclude used axes
            best_axis = -1
            best_delta = -1.0
            threshold = 0.25
            
            # Simple debug string
            debug_info = []
            
            for i, delta in enumerate(deltas):
                # Sort descending for debug display
                debug_info.append((i, delta))
                
                if i in used_axes:
                    continue  # Skip already mapped axes
                
                if delta > best_delta:
                    best_delta = delta
                    best_axis = i
            
            # Sort debug info by delta descending
            debug_info.sort(key=lambda x: x[1], reverse=True)
            top_3 = debug_info[:3]
            debug_str = "\n".join([f"Ax{i}: {d:.2f}" + (" (Used)" if i in used_axes else "") 
                                   for i, d in top_3])

            if best_delta >= threshold and best_axis >= 0:
                self._detected_axis = best_axis
                self._action_btn.setEnabled(True)
                self._instr.setText(
                    f"Detected Axis: {best_axis}\n"
                    "Click NEXT to confirm.\n\n"
                    f"-- Candidates --\n{debug_str}"
                )
                
                # Show the candidate bar
                bar = self._bars[self._step - 2]
                bar.show()
                bar._name = f"Avg (Ax{best_axis})"
                if best_axis < len(raw):
                    bar.set_data(raw[best_axis], mins[best_axis], maxs[best_axis], center[best_axis])
            else:
                self._detected_axis = -1
                self._action_btn.setEnabled(False)
                self._instr.setText(
                    "Move control...\n"
                    "Waiting for valid input.\n\n"
                    f"-- Candidates --\n{debug_str}"
                )
                for b in self._bars: b.hide()

        elif self._step == 6:
            # Calibration mode - show all mapped axes
            for i, bar in enumerate(self._bars):
                # Map logical index i -> raw index
                raw_idx = self._mapping[i]
                if raw_idx >= 0 and raw_idx < len(raw):
                    bar.set_data(raw[raw_idx], mins[raw_idx], maxs[raw_idx], center[raw_idx])
                else:
                    bar.set_data(0, -1, 1, 0) # Invalid mapping

    def begin(self):
        """Show the overlay and start from step 1."""
        self._set_step(1)
        self.show()
        self.raise_()

    def paintEvent(self, event):
        """Draw semi-transparent dark background."""
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(10, 10, 25, 200))
        p.end()
