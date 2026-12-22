"""
sidebar.py — Right-side avionics data sidebar with dark neon-green panels.

Displays: Altitude, Pressure, IMU, and System data in professional
aviation-style rounded panels with monospace text.

Anti-flicker: per-field throttling with deadbands + text caching.
QLabel.setText() is only called when the display string actually changes
AND the throttle gate passes. Stylesheet is set once at init, not per-frame.
"""

from PyQt6.QtWidgets import QWidget, QVBoxLayout, QLabel, QFrame, QSizePolicy, QGridLayout
from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QPainter, QColor, QFont, QPen, QBrush, QPainterPath

from filters import FlightState
from display_config import FieldThrottle, make_throttles, THROTTLE_CONFIG


# ─── Styles ──────────────────────────────────────────────────────────
PANEL_BG = "rgba(20, 20, 40, 220)"
PANEL_BORDER = "rgba(0, 255, 100, 40)"
LABEL_COLOR = "#00ff64"        # Neon green
HEADER_COLOR = "#66ffaa"       # Lighter green for headers
VALUE_COLOR = "#00ff64"
DIM_COLOR = "#448866"          # Dimmed green
WARN_COLOR = "#ffaa00"         # Amber
ERR_COLOR = "#ff4444"          # Red

SIDEBAR_STYLE = f"""
    QWidget#sidebar {{
        background-color: rgba(13, 13, 26, 255);
    }}
"""

def _panel_style():
    return f"""
        QFrame {{
            background-color: {PANEL_BG};
            border: 1px solid {PANEL_BORDER};
            border-radius: 8px;
            padding: 6px 8px;
        }}
    """

def _header_style():
    return f"""
        QLabel {{
            color: {HEADER_COLOR};
            font-family: 'Menlo', 'Courier New', monospace;
            font-size: 11px;
            font-weight: bold;
            padding: 0px;
            margin: 0px;
            border: none;
            background: transparent;
        }}
    """

# Pre-built stylesheets — cached once, never rebuilt per-frame
_STYLE_CACHE = {}

def _get_style(color: str = VALUE_COLOR, size: int = 12) -> str:
    """Return cached stylesheet string. Avoids re-creating CSS per frame."""
    cache_key = (color, size)
    if cache_key not in _STYLE_CACHE:
        _STYLE_CACHE[cache_key] = f"""
            QLabel {{
                color: {color};
                font-family: 'Menlo', 'Courier New', monospace;
                font-size: {size}px;
                padding: 0px;
                margin: 0px;
                border: none;
                background: transparent;
            }}
        """
    return _STYLE_CACHE[cache_key]


class DataPanel(QFrame):
    """A single rounded data panel with header and value labels."""

    def __init__(self, title: str, fields: list, parent=None):
        super().__init__(parent)
        self.setStyleSheet(_panel_style())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 6, 20, 6)
        layout.setSpacing(2)

        # Header
        header = QLabel(f"── {title} ──")
        header.setStyleSheet(_header_style())
        header.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(header)

        # 2-Column Grid
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(2)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        # Value labels — stored by key
        self._labels = {}
        self._current_styles = {}  # Track current style to skip redundant calls
        for i, (key, label_text) in enumerate(fields):
            title_lbl = QLabel(label_text)
            title_lbl.setStyleSheet(_get_style(color=DIM_COLOR))
            title_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(title_lbl, i, 0)

            val_lbl = QLabel("---")
            style = _get_style()
            val_lbl.setStyleSheet(style)
            val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(val_lbl, i, 1)
            
            self._labels[key] = val_lbl
            self._current_styles[key] = style

    def set_value(self, key: str, text: str, color: str = None):
        """
        Update label text. Only actually calls setText/setStyleSheet
        when the value differs from what's currently displayed.
        """
        if key not in self._labels:
            return

        lbl = self._labels[key]

        # Only update text if it changed
        if lbl.text() != text:
            lbl.setText(text)

        # Only update style if color changed
        if color:
            new_style = _get_style(color=color)
            if self._current_styles.get(key) != new_style:
                lbl.setStyleSheet(new_style)
                self._current_styles[key] = new_style


class AvionicsSidebar(QWidget):
    """Right-side data sidebar for the glass cockpit display."""

    # All field keys used in this sidebar
    FIELD_KEYS = [
        "alt_m", "alt_ft", "vs", "max",
        "p_pa", "p_hpa", "temp",
        "roll", "pitch", "yaw_r", "gf", "raw_alt", "lin_acc", "calib",
        "hz", "dt", "conn", "valid",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setStyleSheet(SIDEBAR_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        # ── Altitude Panel ──
        self.alt_panel = DataPanel("ALTITUDE", [
            ("alt_m",  "ALT"),
            ("alt_ft", "ALT ft"),
            ("vs",     "V/S"),
            ("max",    "MAX ALT"),
        ])
        layout.addWidget(self.alt_panel)

        # ── Pressure Panel ──
        self.prs_panel = DataPanel("PRESSURE", [
            ("p_pa",   "PRESS"),
            ("p_hpa",  "hPa"),
            ("temp",   "TEMP"),
        ])
        layout.addWidget(self.prs_panel)

        # ── IMU Panel ──
        self.imu_panel = DataPanel("IMU", [
            ("roll",    "ROLL"),
            ("pitch",   "PITCH"),
            ("yaw_r",   "YAW RT"),
            ("gf",      "G-FORCE"),
            ("raw_alt", "RAW ALT"),
            ("lin_acc", "LIN ACC"),
            ("calib",   "CALIB"),
        ])
        layout.addWidget(self.imu_panel)

        # ── System Panel ──
        self.sys_panel = DataPanel("SYSTEM", [
            ("hz",     "LOOP"),
            ("dt",     "DELAY"),
            ("conn",   "CONN"),
            ("valid",  "DATA"),
        ])
        layout.addWidget(self.sys_panel)

        # Push panels to top
        layout.addStretch()

        # ── Per-field throttles ──
        self._throttles = make_throttles(self.FIELD_KEYS)

    def _throttled_set(self, panel: DataPanel, key: str,
                       text: str, numeric: float = None, color: str = None):
        """Set a panel value only if the throttle gate passes."""
        throttle = self._throttles.get(key)
        if throttle and not throttle.should_update(text, numeric):
            return
        panel.set_value(key, text, color=color)

    def update_state(self, state: FlightState, connection_status: str = ""):
        """Refresh all panel values from a FlightState (throttled)."""
        s = state

        # ── Altitude ──
        self._throttled_set(self.alt_panel, "alt_m",
            f"{s.altitude_smooth:8.1f} m", s.altitude_smooth)
        self._throttled_set(self.alt_panel, "alt_ft",
            f"{s.altitude_ft:8.1f} ft", s.altitude_ft)

        vs_arrow = "▲" if s.vertical_speed > 0.05 else "▼" if s.vertical_speed < -0.05 else "─"
        vs_color = VALUE_COLOR if abs(s.vertical_speed) < 5 else WARN_COLOR
        self._throttled_set(self.alt_panel, "vs",
            f"{vs_arrow} {s.vertical_speed:+5.1f} m/s",
            s.vertical_speed, color=vs_color)
        self._throttled_set(self.alt_panel, "max",
            f"{s.max_altitude:8.1f} m", s.max_altitude)

        # ── Pressure ──
        self._throttled_set(self.prs_panel, "p_pa",
            f"{s.pressure_pa:9.0f} Pa", s.pressure_pa)
        self._throttled_set(self.prs_panel, "p_hpa",
            f"{s.pressure_hpa:9.2f}", s.pressure_hpa)
        self._throttled_set(self.prs_panel, "temp",
            f"{s.temperature_c:8.1f} °C", s.temperature_c)

        # ── IMU ──
        self._throttled_set(self.imu_panel, "roll",
            f"{s.roll:+8.1f}°", s.roll)
        self._throttled_set(self.imu_panel, "pitch",
            f"{s.pitch:+8.1f}°", s.pitch)
        self._throttled_set(self.imu_panel, "yaw_r",
            f"{s.yaw_rate:+7.1f}°/s", s.yaw_rate)

        gf_color = VALUE_COLOR if 0.5 < s.g_force < 2.0 else WARN_COLOR
        self._throttled_set(self.imu_panel, "gf",
            f"{s.g_force:8.2f} g", s.g_force, color=gf_color)

        # RAW fields — update fast (labeled RAW)
        self._throttled_set(self.imu_panel, "raw_alt",
            f"{s.altitude_raw:8.1f} m (abs)", s.altitude_raw)
        self._throttled_set(self.imu_panel, "lin_acc",
            f"{s.lin_acc_x:+5.1f} {s.lin_acc_y:+5.1f} {s.lin_acc_z:+5.1f}")
        self._throttled_set(self.imu_panel, "calib",
            f"S:{s.sys_cal} G:{s.gyro_cal} A:{s.accel_cal} M:{s.mag_cal}")

        # ── System ──
        hz_color = VALUE_COLOR if s.loop_hz > 20 else WARN_COLOR if s.loop_hz > 10 else ERR_COLOR
        self._throttled_set(self.sys_panel, "hz",
            f"{s.loop_hz:8.1f} Hz", s.loop_hz, color=hz_color)
        self._throttled_set(self.sys_panel, "dt",
            f"{s.dt_ms:8d} ms", float(s.dt_ms))

        # Connection status (string field — no numeric deadband)
        conn_color = VALUE_COLOR
        if "Error" in connection_status or "not found" in connection_status:
            conn_color = ERR_COLOR
        elif "Scanning" in connection_status or "Connecting" in connection_status:
            conn_color = WARN_COLOR
        self._throttled_set(self.sys_panel, "conn",
            f"{connection_status[:14]}", color=conn_color)

        # Data validity
        valid_text = "VALID" if s.valid else "INVALID"
        valid_color = VALUE_COLOR if s.valid else ERR_COLOR
        self._throttled_set(self.sys_panel, "valid",
            f"{valid_text}", color=valid_color)
