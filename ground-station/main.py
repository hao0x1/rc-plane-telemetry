"""
main.py — Glass Cockpit Avionics Display

Layout:
  ┌─────────────────────────────────────────────────┐
  │  GLASS COCKPIT │ SRC │ ● STATUS │ Hz │ [BLE] │  │
  ├─────────────────────────────────────────────────┤
  │  [ Flight ]  [ Attitude ]                       │
  ├────────────────────────────────┬─────────────────┤
  │                                │  [Zero ALT]     │
  │    PRIMARY FLIGHT DISPLAY      │    SIDEBAR      │
  │       (Attitude + Tapes)       │   (Data Panels) │
  │                                │                 │
  └────────────────────────────────┴─────────────────┘

Tabs:
  Flight   — BLE-driven PFD + avionics sidebar (existing)
  Attitude — 3D airplane model + joystick control surfaces + heading compass

BLE behavior:
- Auto-connect on launch
- Manual disconnect → stays off until Connect pressed
- Clean shutdown on Ctrl+C / window close
"""

import sys
import asyncio
import signal
import logging
from pathlib import Path
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QDialog, QTabWidget,
    QHBoxLayout, QVBoxLayout, QLabel, QFrame, QPushButton, QComboBox,
)
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPixmap, QPainter, QColor, QBrush, QPen
from qasync import QEventLoop

from ui_primary_flight_display import PrimaryFlightDisplay
from sidebar import AvionicsSidebar
from ble_worker import BLEWorker
from demo import start_demo
from filters import FlightState
from display_config import FieldThrottle, THROTTLE_CONFIG
from ui_attitude_3d import AttitudeDisplayWidget
from attitude_sidebar import AttitudeSidebar
from joystick_worker import JoystickWorker
from input_manager import InputManager, MODE_AUTO, MODE_JOYSTICK, MODE_KEYBOARD
from calibration_overlay import CalibrationOverlay

log = logging.getLogger("COCKPIT")
logging.basicConfig(level=logging.INFO, format="%(name)-8s │ %(message)s")


# ─── Avionics Button Style ──────────────────────────────────────────
_BTN_STYLE_BASE = """
    QPushButton {{
        background-color: {bg};
        color: {fg};
        font-family: 'Menlo', monospace;
        font-size: 10px;
        font-weight: bold;
        border: 1px solid {border};
        border-radius: 4px;
        padding: 3px 10px;
        min-width: 70px;
    }}
    QPushButton:hover {{
        background-color: {hover};
    }}
    QPushButton:pressed {{
        background-color: {pressed};
    }}
    QPushButton:disabled {{
        background-color: #1a1a2a;
        color: #333;
        border-color: #222;
    }}
"""

CONNECT_BTN_STYLE = _BTN_STYLE_BASE.format(
    bg="#0a2a15", fg="#00ff64", border="#00ff64",
    hover="#0d3d1e", pressed="#064010"
)
DISCONNECT_BTN_STYLE = _BTN_STYLE_BASE.format(
    bg="#2a0a0a", fg="#ff4444", border="#ff4444",
    hover="#3d0d0d", pressed="#400606"
)
ZERO_ALT_BTN_STYLE = _BTN_STYLE_BASE.format(
    bg="#1a1a30", fg="#66bbff", border="#3366aa",
    hover="#252540", pressed="#111125"
)
SET_LEVEL_BTN_STYLE = _BTN_STYLE_BASE.format(
    bg="#1a1a30", fg="#ffcc00", border="#cc9900",
    hover="#252540", pressed="#111125"
)

# ─── Tab Widget Style ───────────────────────────────────────────────
TAB_STYLE = """
    QTabWidget::pane {
        border: none;
        background-color: #0d0d1a;
    }
    QTabBar::tab {
        background-color: #1a1a30;
        color: #448866;
        font-family: 'Menlo', monospace;
        font-size: 11px;
        font-weight: bold;
        padding: 6px 20px;
        border: 1px solid rgba(0, 255, 100, 30);
        border-bottom: none;
        border-top-left-radius: 4px;
        border-top-right-radius: 4px;
        min-width: 80px;
    }
    QTabBar::tab:selected {
        background-color: #0d0d1a;
        color: #66ffaa;
        border-bottom: 2px solid #00ff64;
    }
    QTabBar::tab:hover:!selected {
        background-color: #252540;
        color: #66ffaa;
    }
"""


# ─── Status Bar ──────────────────────────────────────────────────────
class StatusBar(QFrame):
    """Top status bar with connection indicator and BLE buttons."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(38)
        self.setStyleSheet("""
            QFrame {
                background-color: rgba(15, 15, 30, 240);
                border-bottom: 1px solid rgba(0, 255, 100, 30);
            }
        """)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(8)

        # Title
        self.title_label = QLabel("GLASS COCKPIT")
        self.title_label.setStyleSheet("""
            QLabel {
                color: #66ffaa;
                font-family: 'Menlo', monospace;
                font-size: 13px;
                font-weight: bold;
                background: transparent;
                border: none;
            }
        """)
        layout.addWidget(self.title_label)

        layout.addStretch()

        # Sensor source
        self.source_label = QLabel("SRC: MPU6050")
        self.source_label.setStyleSheet(
            "QLabel { color: #448866; font-family: 'Menlo', monospace; "
            "font-size: 11px; background: transparent; border: none; }"
        )
        layout.addWidget(self.source_label)

        # Spacer
        self._add_spacer(layout)

        # Connection status
        self.conn_label = QLabel("● DISCONNECTED")
        self.conn_label.setStyleSheet(self._CONN_STYLES["red"])
        layout.addWidget(self.conn_label)

        # Spacer
        self._add_spacer(layout)

        # Loop rate
        self.hz_label = QLabel("0 Hz")
        self.hz_label.setStyleSheet(
            "QLabel { color: #448866; font-family: 'Menlo', monospace; "
            "font-size: 11px; background: transparent; border: none; }"
        )
        layout.addWidget(self.hz_label)

        # Spacer
        self._add_spacer(layout)

        # ── BLE Buttons ──
        self.connect_btn = QPushButton("CONNECT")
        self.connect_btn.setStyleSheet(CONNECT_BTN_STYLE)
        self.connect_btn.setVisible(False)  # Hidden initially (auto-connecting)
        layout.addWidget(self.connect_btn)

        self.disconnect_btn = QPushButton("DISCONNECT")
        self.disconnect_btn.setStyleSheet(DISCONNECT_BTN_STYLE)
        self.disconnect_btn.setVisible(False)  # Shown once connected
        layout.addWidget(self.disconnect_btn)

        # Throttles
        i, d = THROTTLE_CONFIG.get("status_conn", (0.5, 0))
        self._conn_throttle = FieldThrottle(i, d)
        i, d = THROTTLE_CONFIG.get("status_hz", (0.5, 0.5))
        self._hz_throttle = FieldThrottle(i, d)
        i, d = THROTTLE_CONFIG.get("status_src", (1.0, 0))
        self._src_throttle = FieldThrottle(i, d)
        self._conn_style_key = "red"

    def _add_spacer(self, layout):
        spacer = QLabel("│")
        spacer.setStyleSheet("color: #333; border: none; background: transparent;")
        layout.addWidget(spacer)

    # Pre-built styles
    _CONN_STYLES = {
        "green": "QLabel { color: #00ff64; font-family: 'Menlo', monospace; font-size: 11px; background: transparent; border: none; }",
        "amber": "QLabel { color: #ffaa00; font-family: 'Menlo', monospace; font-size: 11px; background: transparent; border: none; }",
        "red":   "QLabel { color: #ff4444; font-family: 'Menlo', monospace; font-size: 11px; background: transparent; border: none; }",
    }

    def update_buttons(self, connected: bool):
        """Update buttons based on connection state — always re-enable + reset text."""
        self.connect_btn.setVisible(not connected)
        self.connect_btn.setEnabled(True)
        self.connect_btn.setText("CONNECT")
        self.disconnect_btn.setVisible(connected)
        self.disconnect_btn.setEnabled(True)
        self.disconnect_btn.setText("DISCONNECT")
        log.info(f"Buttons updated: connected={connected}")

    def update_status(self, connection: str, flight_state: FlightState = None):
        """Update status text (throttled)."""
        if "Connected" in connection and "Dis" not in connection:
            conn_text = "● CONNECTED"
            style_key = "green"
        elif "Scanning" in connection or "Connecting" in connection:
            conn_text = f"● {connection.upper()[:20]}"
            style_key = "amber"
        else:
            conn_text = f"● {connection.upper()[:20]}"
            style_key = "red"

        if self._conn_throttle.should_update(conn_text):
            self.conn_label.setText(conn_text)
            if style_key != self._conn_style_key:
                self.conn_label.setStyleSheet(self._CONN_STYLES[style_key])
                self._conn_style_key = style_key

        if flight_state:
            hz_text = f"{flight_state.loop_hz:.0f} Hz"
            if self._hz_throttle.should_update(hz_text, flight_state.loop_hz):
                self.hz_label.setText(hz_text)

            src_text = f"SRC: {flight_state.source}"
            if self._src_throttle.should_update(src_text):
                self.source_label.setText(src_text)


# ─── Main Window ─────────────────────────────────────────────────────
class GlassCockpitWindow(QMainWindow):
    """Main avionics display window with tabbed interface."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Glass Cockpit — Avionics Display")
        self.resize(1200, 800)
        self.setMinimumSize(900, 600)
        self.setStyleSheet("background-color: #0d0d1a;")

        # Central widget
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # ── Top Status Bar ──
        self.status_bar = StatusBar()
        main_layout.addWidget(self.status_bar)

        # ── Tabbed Content Area ──
        self.tab_widget = QTabWidget()
        self.tab_widget.setStyleSheet(TAB_STYLE)
        main_layout.addWidget(self.tab_widget, stretch=1)

        # ── Tab 1: Flight (existing PFD + Sidebar) ──
        self._build_flight_tab()

        # ── Tab 2: Attitude (3D plane + Joystick) ──
        self._build_attitude_tab()

        # ── BLE Worker ──
        self._connection_status = "Initializing..."
        self.ble_worker = BLEWorker()
        self.ble_worker.flight_state_received.connect(self.on_flight_state)
        self.ble_worker.status_changed.connect(self.on_status_changed)
        self.ble_worker.connection_state_changed.connect(self._on_ble_state)

        # ── Button connections ──
        self.status_bar.connect_btn.clicked.connect(self._on_connect)
        self.status_bar.disconnect_btn.clicked.connect(self._on_disconnect)

        # ── Input Manager (joystick + keyboard) ──
        self.input_manager = InputManager(self)
        self.input_manager.state_updated.connect(self._on_joystick_state)
        self.input_manager.start()

        # Convenience alias so old calibration wiring doesn't break
        self.joystick_worker = self.input_manager.joystick

        # ── Calibration signals ──
        self._setup_calibration_signals()

    def _build_flight_tab(self):
        """Build the Flight tab (existing PFD + sidebar layout)."""
        flight_tab = QWidget()
        content_layout = QHBoxLayout(flight_tab)
        content_layout.setContentsMargins(8, 8, 8, 8)
        content_layout.setSpacing(24)

        # Primary Flight Display
        self.pfd = PrimaryFlightDisplay()
        content_layout.addWidget(self.pfd, stretch=2)

        # Right panel: Zero ALT button + Sidebar
        right_panel = QWidget()
        right_panel.setMinimumWidth(280)
        right_panel.setMaximumWidth(420)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(4)

        # Button row for zeroing
        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)

        # Zero ALT button
        self.zero_alt_btn = QPushButton("INITIALIZE ALT")
        self.zero_alt_btn.setStyleSheet(ZERO_ALT_BTN_STYLE)
        self.zero_alt_btn.setFixedHeight(28)
        self.zero_alt_btn.setEnabled(False)
        self.zero_alt_btn.setToolTip("Connect first")
        self.zero_alt_btn.clicked.connect(self._on_zero_alt)
        btn_row.addWidget(self.zero_alt_btn)

        # SET LEVEL button
        self.set_level_btn = QPushButton("SET LEVEL")
        self.set_level_btn.setStyleSheet(SET_LEVEL_BTN_STYLE)
        self.set_level_btn.setFixedHeight(28)
        self.set_level_btn.setEnabled(False)
        self.set_level_btn.setToolTip("Connect first")
        self.set_level_btn.clicked.connect(self._on_set_level)
        btn_row.addWidget(self.set_level_btn)

        right_layout.addLayout(btn_row)

        # Sidebar
        self.sidebar = AvionicsSidebar()
        right_layout.addWidget(self.sidebar, stretch=0)

        # 3D Plane Preview
        from ui_attitude_3d import PlanePreviewWidget
        self.plane_preview = PlanePreviewWidget()
        self.plane_preview.setMinimumHeight(180)
        right_layout.addWidget(self.plane_preview, stretch=1)

        flight_author = QLabel("Author: RoboWarriors")
        flight_author.setStyleSheet("color: #448866; font-family: 'Menlo', monospace; font-size: 10px; font-weight: bold;")
        flight_author.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        right_layout.addWidget(flight_author)

        content_layout.addWidget(right_panel, stretch=1)

        self.tab_widget.addTab(flight_tab, "Flight")

    def _build_attitude_tab(self):
        """Build the Attitude tab (3D plane + joystick sidebar + calibration overlay)."""
        attitude_tab = QWidget()
        att_outer = QVBoxLayout(attitude_tab)
        att_outer.setContentsMargins(8, 8, 8, 8)
        att_outer.setSpacing(4)

        # ── Input-source combo row ──
        src_row = QHBoxLayout()
        src_row.setContentsMargins(0, 0, 0, 0)
        src_row.setSpacing(6)

        src_label = QLabel("INPUT SOURCE")
        src_label.setStyleSheet(
            "QLabel { color: #448866; font-family: 'Menlo', monospace; "
            "font-size: 10px; font-weight: bold; background: transparent; border: none; }"
        )
        src_row.addWidget(src_label)

        self._input_combo = QComboBox()
        self._input_combo.addItems(["AUTO", "JOYSTICK", "KEYBOARD"])
        self._input_combo.setFixedWidth(120)
        self._input_combo.setStyleSheet("""
            QComboBox {
                background-color: #1a1a30;
                color: #66ffaa;
                font-family: 'Menlo', monospace;
                font-size: 10px;
                font-weight: bold;
                border: 1px solid rgba(0,255,100,60);
                border-radius: 4px;
                padding: 2px 8px;
            }
            QComboBox::drop-down {
                border: none;
            }
            QComboBox QAbstractItemView {
                background-color: #1a1a30;
                color: #66ffaa;
                selection-background-color: #252540;
                font-family: 'Menlo', monospace;
                font-size: 10px;
                border: 1px solid rgba(0,255,100,60);
            }
        """)
        self._input_combo.currentIndexChanged.connect(self._on_input_mode_changed)
        src_row.addWidget(self._input_combo)

        self._active_src_label = QLabel("SRC: ---")
        self._active_src_label.setStyleSheet(
            "QLabel { color: #66bbff; font-family: 'Menlo', monospace; "
            "font-size: 10px; font-weight: bold; background: transparent; border: none; }"
        )
        src_row.addWidget(self._active_src_label)
        src_row.addStretch()

        att_outer.addLayout(src_row)

        # ── Main content row ──
        att_layout = QHBoxLayout()
        att_layout.setContentsMargins(0, 0, 0, 0)
        att_layout.setSpacing(8)

        # 3D Attitude Display (center)
        self.attitude_display = AttitudeDisplayWidget()
        att_layout.addWidget(self.attitude_display, stretch=1)

        # Calibration overlay (child of attitude display, fills same area)
        self.calibration_overlay = CalibrationOverlay(self.attitude_display)

        # Attitude Sidebar (right)
        self.attitude_sidebar = AttitudeSidebar()
        
        att_right_layout = QVBoxLayout()
        att_right_layout.setContentsMargins(0, 0, 0, 0)
        att_right_layout.setSpacing(4)
        att_right_layout.addWidget(self.attitude_sidebar)
        att_right_layout.addStretch()
        
        att_author = QLabel("Author: RoboWarriors")
        att_author.setStyleSheet("color: #448866; font-family: 'Menlo', monospace; font-size: 10px; font-weight: bold;")
        att_author.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        att_right_layout.addWidget(att_author)

        att_layout.addLayout(att_right_layout, stretch=0)

        att_outer.addLayout(att_layout, stretch=1)

        self.tab_widget.addTab(attitude_tab, "Flight Dynamics")

    # ── Slots ────────────────────────────────────────────────────

    def _on_joystick_state(self, state):
        """Handle joystick/keyboard state update — update Attitude tab widgets."""
        self.attitude_display.update_state(state)
        self.attitude_sidebar.update_state(state, input_mode=self.input_manager.mode)

    def _setup_calibration_signals(self):
        """Connect all calibration-related signals."""
        im = self.input_manager
        sb = self.attitude_sidebar
        ov = self.calibration_overlay

        # Sidebar buttons → input manager/overlay
        sb.recalibrate_clicked.connect(self._on_recalibrate)
        sb.reset_calibration_clicked.connect(im.reset_calibration)

        # Overlay → input manager (forwards to joystick worker)
        ov.start_recording.connect(im.record_center)
        ov.finish_recording.connect(im.finish_calibration)
        ov.cancel_requested.connect(im.cancel_calibration)
        ov.reset_detection.connect(im.reset_motion_detection)

        # Input manager → overlay (live calibration data)
        im.calibration_data.connect(ov.update_bars)

        # Input manager → sidebar (new device notice)
        im.new_device_detected.connect(sb.show_new_device_notice)

        # Input manager → active source label
        im.source_changed.connect(self._on_source_changed)

    def _on_recalibrate(self):
        """Start calibration flow."""
        self.input_manager.start_calibration()
        # Resize overlay to fill attitude display area
        self.calibration_overlay.setGeometry(self.attitude_display.rect())
        self.calibration_overlay.begin()

    def _on_input_mode_changed(self, index: int):
        """Input Source combo changed."""
        modes = [MODE_AUTO, MODE_JOYSTICK, MODE_KEYBOARD]
        self.input_manager.set_mode(modes[index])

    def _on_source_changed(self, src: str):
        """Active source label update."""
        self._active_src_label.setText(f"SRC: {src}")

    def on_flight_state(self, state: FlightState):
        """Handle new flight state from BLE worker."""
        # Invert roll axis to correct IMU coordinate mapping
        state.roll = -state.roll
        
        # ── Deferred ALT zero (safe — runs on normal update tick) ──
        vario = self.ble_worker.processor.vario
        if vario.pending_zero:
            vario.zero_now()
            vario.pending_zero = False
            self.logger_msg("ALT zeroed")

        self.pfd.update_state(state)
        self.sidebar.update_state(state, self._connection_status)
        self.status_bar.update_status(self._connection_status, state)
        self.plane_preview.update_state(state, self._connection_status)

    def on_status_changed(self, status: str):
        """Handle BLE connection status change."""
        self._connection_status = status
        self.status_bar.update_status(status)
        if hasattr(self, 'plane_preview'):
            self.plane_preview.update_state(self.pfd._state, status)

    def _on_ble_state(self, connected: bool):
        """Handle connection state changes — update button visibility."""
        self.status_bar.update_buttons(connected)
        self.zero_alt_btn.setEnabled(connected)
        self.zero_alt_btn.setToolTip("" if connected else "Connect first")
        if hasattr(self, 'set_level_btn'):
            self.set_level_btn.setEnabled(connected)
            self.set_level_btn.setToolTip("" if connected else "Connect first")

    def _on_connect(self):
        """User pressed Connect button."""
        self.status_bar.connect_btn.setEnabled(False)
        self.status_bar.connect_btn.setText("SCANNING...")
        asyncio.ensure_future(self.ble_worker.connect())
        # Button state restored by connection_state_changed → update_buttons

    def _on_disconnect(self):
        """User pressed Disconnect button."""
        self.status_bar.disconnect_btn.setEnabled(False)
        self.status_bar.disconnect_btn.setText("STOPPING...")
        asyncio.ensure_future(self.ble_worker.disconnect())
        # Button state restored by connection_state_changed → update_buttons

    def _on_set_level(self):
        """Capture current pitch/roll as trim."""
        self.ble_worker.processor.set_trim()
        
        # UI feedback
        original_text = self.set_level_btn.text()
        self.set_level_btn.setText("LEVEL SET!")
        self.set_level_btn.setStyleSheet(SET_LEVEL_BTN_STYLE.replace("#1a1a30", "#332b00"))
        
        def restore():
            self.set_level_btn.setText(original_text)
            self.set_level_btn.setStyleSheet(SET_LEVEL_BTN_STYLE)
            
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(1000, restore)

    def _on_zero_alt(self):
        """Show custom confirmation dialog before re-zeroing altitude."""
        dlg = QDialog(self)
        dlg.setWindowTitle("Re-zero altitude?")
        dlg.setFixedWidth(320)
        dlg.setStyleSheet("background-color: #0d0d1a;")

        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(0)

        # ── Logo badge (centered) ──
        logo_path = Path(__file__).resolve().parent / "images" / "clubLogo(cc).png"
        badge_px = self._make_logo_badge(str(logo_path), size=72)
        logo_lbl = QLabel()
        logo_lbl.setPixmap(badge_px)
        logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_lbl.setStyleSheet("background: transparent; border: none;")
        layout.addWidget(logo_lbl)

        layout.addSpacing(8)

        # ── "RoboWarriors" team name ──
        team_lbl = QLabel("RoboWarriors")
        team_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        team_lbl.setStyleSheet(
            "color: #66bbff; font-family: 'Menlo', monospace; "
            "font-size: 13px; font-weight: bold; "
            "background: transparent; border: none;"
        )
        layout.addWidget(team_lbl)

        layout.addSpacing(16)

        # ── Confirmation text ──
        msg_lbl = QLabel(
            "This will set the current altitude as\n"
            "0.0 m (relative). Continue?"
        )
        msg_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        msg_lbl.setWordWrap(True)
        msg_lbl.setStyleSheet(
            "color: #66ffaa; font-family: 'Menlo', monospace; "
            "font-size: 12px; background: transparent; border: none;"
        )
        layout.addWidget(msg_lbl)

        layout.addSpacing(20)

        # ── Buttons ──
        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)

        _BTN_CSS = (
            "QPushButton { background-color: %s; color: %s; "
            "font-family: 'Menlo', monospace; font-size: 11px; font-weight: bold; "
            "border: 1px solid %s; border-radius: 4px; padding: 5px 18px; min-width: 80px; } "
            "QPushButton:hover { background-color: %s; }"
        )

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setStyleSheet(
            _BTN_CSS % ("#1a1a30", "#8899aa", "#334455", "#252540")
        )
        cancel_btn.clicked.connect(dlg.reject)
        cancel_btn.setDefault(True)
        btn_row.addWidget(cancel_btn)

        rezero_btn = QPushButton("Re-zero")
        rezero_btn.setStyleSheet(
            _BTN_CSS % ("#1a1a30", "#66bbff", "#3366aa", "#252540")
        )
        rezero_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(rezero_btn)

        layout.addLayout(btn_row)

        if dlg.exec() == QDialog.DialogCode.Accepted:
            # Defer actual reset to the next update tick (avoids BLE race)
            self.ble_worker.processor.vario.pending_zero = True

    @staticmethod
    def _make_logo_badge(logo_path: str, size: int = 72) -> QPixmap:
        """Render logo inside a circular badge with subtle glow for dark backgrounds."""
        pad = 8       # glow ring clearance
        total = size + pad * 2
        badge = QPixmap(total, total)
        badge.fill(QColor(0, 0, 0, 0))  # fully transparent canvas

        p = QPainter(badge)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx = total / 2.0
        cy = total / 2.0
        radius = size / 2.0

        # Outer glow ring (subtle cyan)
        p.setPen(QPen(QColor(100, 200, 255, 55), 2.5))
        p.setBrush(QBrush(QColor(12, 16, 35, 230)))  # dark navy fill
        p.drawEllipse(int(cx - radius), int(cy - radius),
                      int(radius * 2), int(radius * 2))

        # Load & draw the logo (centered, slight transparency)
        logo = QPixmap(logo_path)
        if not logo.isNull():
            inset = 8  # padding from circle edge
            logo_dim = int(radius * 2) - inset * 2
            scaled = logo.scaled(
                logo_dim, logo_dim,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.setOpacity(0.93)
            p.drawPixmap(
                int(cx - scaled.width() / 2.0),
                int(cy - scaled.height() / 2.0),
                scaled,
            )

        p.end()
        return badge

    def logger_msg(self, msg):
        """Log a message (could be displayed in status bar briefly)."""
        print(f"[COCKPIT] {msg}")

    # ── Clean shutdown ───────────────────────────────────────────

    # ── Keyboard event forwarding ─────────────────────────────────

    def keyPressEvent(self, event):
        """Forward key presses to InputManager for keyboard control."""
        if not event.isAutoRepeat():
            self.input_manager.key_pressed(event.key())
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        """Forward key releases to InputManager for keyboard control."""
        if not event.isAutoRepeat():
            self.input_manager.key_released(event.key())
        super().keyReleaseEvent(event)

    def closeEvent(self, event):
        """Window close → schedule clean BLE + joystick + keyboard shutdown."""
        log.info("Window closing — scheduling shutdown")
        self.input_manager.stop()
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.ensure_future(self._shutdown_and_stop(loop))
                event.ignore()
                return
        except RuntimeError:
            pass
        super().closeEvent(event)

    async def _shutdown_and_stop(self, loop):
        """Await full BLE shutdown, then stop the event loop."""
        await self.ble_worker.shutdown()
        log.info("BLE shutdown complete, stopping loop")
        loop.stop()


# ─── Entry Point ─────────────────────────────────────────────────────
def main():
    app = QApplication(sys.argv)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)

    window = GlassCockpitWindow()
    window.show()

    if "--demo" in sys.argv:
        start_demo(window.ble_worker)
    else:
        # Auto-connect on launch
        ble_task = asyncio.ensure_future(window.ble_worker.start())

    # Handle Ctrl+C gracefully
    def handle_sigint():
        asyncio.ensure_future(_clean_exit(window, loop))

    try:
        loop.add_signal_handler(signal.SIGINT, handle_sigint)
    except NotImplementedError:
        signal.signal(signal.SIGINT, lambda *_: handle_sigint())

    with loop:
        try:
            loop.run_forever()
        except KeyboardInterrupt:
            log.info("KeyboardInterrupt caught")
        finally:
            log.info("Final cleanup...")
            try:
                window.input_manager.stop()
                loop.run_until_complete(window.ble_worker.shutdown())
            except Exception as e:
                log.warning(f"Shutdown error: {e}")
            log.info("Exit complete")


async def _clean_exit(window, loop):
    """Clean exit helper for Ctrl+C signal handler."""
    log.info("SIGINT → clean exit")
    try:
        window.input_manager.stop()
        await window.ble_worker.shutdown()
    except Exception as e:
        log.warning(f"Shutdown error during SIGINT: {e}")
    loop.stop()


if __name__ == "__main__":
    main()
