"""
attitude_sidebar.py — Sidebar panel for the Attitude (3D joystick) tab.

Displays: Roll, Pitch, Heading, Control Surface deflections,
raw joystick axis values, throttle readout, and calibration status.

Uses the same DataPanel component and avionics styling as the main sidebar.
"""

from PyQt6.QtWidgets import QWidget, QVBoxLayout, QLabel, QPushButton
from PyQt6.QtCore import Qt, QTimer, pyqtSignal

from sidebar import DataPanel, SIDEBAR_STYLE, VALUE_COLOR, WARN_COLOR, DIM_COLOR
from joystick_worker import JoystickState

# ── Button style ────────────────────────────────────────────────────
_BTN_STYLE = """
    QPushButton {{
        background-color: {bg};
        color: {fg};
        font-family: 'Menlo', monospace;
        font-size: 10px;
        font-weight: bold;
        border: 1px solid {border};
        border-radius: 4px;
        padding: 4px 8px;
    }}
    QPushButton:hover {{ background-color: {hover}; }}
    QPushButton:pressed {{ background-color: {pressed}; }}
    QPushButton:disabled {{
        background-color: #1a1a2a; color: #333; border-color: #222;
    }}
"""

RECAL_STYLE = _BTN_STYLE.format(
    bg="#0a1a2a", fg="#66bbff", border="#3388cc",
    hover="#0d2540", pressed="#061830"
)
RESET_STYLE = _BTN_STYLE.format(
    bg="#1a1a30", fg="#888899", border="#444455",
    hover="#252540", pressed="#111125"
)


class AttitudeSidebar(QWidget):
    """Right-side data sidebar for the Attitude tab."""

    recalibrate_clicked = pyqtSignal()
    reset_calibration_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(240)
        self.setStyleSheet(SIDEBAR_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        # ── Attitude Panel ──
        self.att_panel = DataPanel("ATTITUDE", [
            ("roll",    "ROLL"),
            ("pitch",   "PITCH"),
            ("heading", "HDG"),
        ])
        layout.addWidget(self.att_panel)

        # ── Control Surfaces Panel ──
        self.ctrl_panel = DataPanel("CTRL SURFACES", [
            ("ail_l",   "AIL L"),
            ("ail_r",   "AIL R"),
            ("elev",    "ELEV"),
            ("rudder",  "RUDDER"),
        ])
        layout.addWidget(self.ctrl_panel)

        # ── Throttle Panel ──
        self.thr_panel = DataPanel("THROTTLE", [
            ("thr",     "THR"),
        ])
        layout.addWidget(self.thr_panel)

        # ── Raw Inputs Panel ──
        self.raw_panel = DataPanel("RAW INPUTS", [
            ("a0", "A0"),
            ("a1", "A1"),
            ("a2", "A2"),
            ("a3", "A3"),
        ])
        layout.addWidget(self.raw_panel)

        # ── Joystick + Calibration Panel ──
        self.conn_panel = DataPanel("JOYSTICK", [
            ("status",  "STATUS"),
            ("device",  "DEVICE"),
            ("profile", "PROFILE"),
        ])
        layout.addWidget(self.conn_panel)

        # Recalibrate button
        self._recal_btn = QPushButton("RECALIBRATE")
        self._recal_btn.setStyleSheet(RECAL_STYLE)
        self._recal_btn.setEnabled(False)
        self._recal_btn.clicked.connect(self.recalibrate_clicked.emit)
        layout.addWidget(self._recal_btn)

        # Reset calibration button
        self._reset_btn = QPushButton("RESET CAL")
        self._reset_btn.setStyleSheet(RESET_STYLE)
        self._reset_btn.setEnabled(False)
        self._reset_btn.clicked.connect(self.reset_calibration_clicked.emit)
        layout.addWidget(self._reset_btn)

        # New device notice
        self._notice = QLabel("")
        self._notice.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._notice.setWordWrap(True)
        self._notice.setStyleSheet(
            "QLabel { color: #ffcc00; font-family: 'Menlo', monospace; "
            "font-size: 10px; font-weight: bold; background: rgba(40,40,10,150); "
            "border: 1px solid #554400; border-radius: 4px; padding: 4px; }"
        )
        self._notice.setVisible(False)
        layout.addWidget(self._notice)

        # ── Keyboard Controls Reference ──
        self._kbd_panel = QLabel(
            "KEYBOARD CONTROLS\n"
            "──────────────────\n"
            "A / D   Roll  (Aileron)\n"
            "W / S   Pitch (Elevator)\n"
            "Q / E   Yaw   (Rudder)\n"
            "──────────────────\n"
            "Hold = deflect\n"
            "Release = center"
        )
        self._kbd_panel.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._kbd_panel.setStyleSheet(
            "QLabel { color: #558877; font-family: 'Menlo', monospace; "
            "font-size: 9px; background: rgba(20,30,25,180); "
            "border: 1px solid rgba(0,255,100,40); border-radius: 4px; padding: 6px; }"
        )
        layout.addWidget(self._kbd_panel)

        # Push panels to top
        layout.addStretch()

        # Auto-hide timer for notice
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.timeout.connect(lambda: self._notice.setVisible(False))

    def show_new_device_notice(self, device_name: str):
        """Show yellow notice when an uncalibrated joystick is detected."""
        self._notice.setText(f"New joystick detected:\n'{device_name}'\nCalibration recommended")
        self._notice.setVisible(True)
        self._notice_timer.start(10000)  # Hide after 10 seconds

    def update_state(self, state: JoystickState, input_mode: str = "auto"):
        """Refresh all panel values from a JoystickState."""

        # ── Attitude ──
        roll_deg = state.roll * 60.0
        pitch_deg = -state.pitch * 30.0
        heading = state.heading

        self.att_panel.set_value("roll",    f"ROLL  {roll_deg:+7.1f}°")
        self.att_panel.set_value("pitch",   f"PITCH {pitch_deg:+7.1f}°")
        self.att_panel.set_value("heading", f"HDG   {heading:5.1f}°")

        # ── Control Surfaces ──
        ail_l = state.roll * 20.0
        ail_r = -state.roll * 20.0
        elev = -state.pitch * 20.0
        rud = state.yaw * 25.0

        self.ctrl_panel.set_value("ail_l",  f"AIL L {ail_l:+6.1f}°")
        self.ctrl_panel.set_value("ail_r",  f"AIL R {ail_r:+6.1f}°")
        self.ctrl_panel.set_value("elev",   f"ELEV  {elev:+6.1f}°")
        self.ctrl_panel.set_value("rudder", f"RUDDR {rud:+6.1f}°")

        # ── Throttle ──
        thr_pct = (state.throttle + 1.0) / 2.0 * 100.0
        self.thr_panel.set_value("thr", f"THR   {thr_pct:5.1f}%")

        # ── Raw Inputs ──
        raw = state.raw_axes
        self.raw_panel.set_value("a0", f"A0   {raw[0]:+6.3f}")
        self.raw_panel.set_value("a1", f"A1   {raw[1]:+6.3f}")
        self.raw_panel.set_value("a2", f"A2   {raw[2]:+6.3f}")
        self.raw_panel.set_value("a3", f"A3   {raw[3]:+6.3f}")

        # ── Connection + Calibration ──
        # Determine active source label
        _MODE_LABELS = {"auto": "AUTO", "joystick": "JOY", "keyboard": "KBD"}
        mode_lbl = _MODE_LABELS.get(input_mode, "AUTO")

        is_keyboard = (state.device_name == "Keyboard")

        if state.connected or is_keyboard:
            if is_keyboard:
                self.conn_panel.set_value("status", f"STATUS KBD ({mode_lbl})",
                                           color="#66bbff")
                self.conn_panel.set_value("device", "DEV  Keyboard")
                self.conn_panel.set_value("profile", "PROF  n/a")
                self._recal_btn.setEnabled(False)
                self._reset_btn.setEnabled(False)
            else:
                self.conn_panel.set_value("status",
                    f"STATUS CONNECTED ({mode_lbl})", color=VALUE_COLOR)
                dev = state.device_name or "Unknown"
                if len(dev) > 18:
                    dev = dev[:17] + "…"
                self.conn_panel.set_value("device", f"DEV  {dev}")
                if state.calibrating:
                    self.conn_panel.set_value("profile", "PROF  CALIBRATING...",
                                               color="#ffcc00")
                elif state.has_calibration:
                    self.conn_panel.set_value("profile", "PROF  Loaded ✓",
                                               color=VALUE_COLOR)
                else:
                    self.conn_panel.set_value("profile", "PROF  No profile",
                                               color=WARN_COLOR)
                self._recal_btn.setEnabled(not state.calibrating)
                self._reset_btn.setEnabled(
                    state.has_calibration and not state.calibrating)
        else:
            self.conn_panel.set_value("status",
                f"STATUS DISCONNECTED ({mode_lbl})", color=WARN_COLOR)
            self.conn_panel.set_value("device", "DEV  ---")
            self.conn_panel.set_value("profile", "PROF  ---")
            self._recal_btn.setEnabled(False)
            self._reset_btn.setEnabled(False)
