"""
input_manager.py — Input source arbitration for the Attitude tab.

Owns both JoystickWorker and KeyboardInputManager, and forwards the
active source's JoystickState to the rest of the UI.

Modes:
    auto      — joystick if connected, else keyboard  (default)
    joystick  — joystick only (keyboard ignored)
    keyboard  — keyboard only (joystick ignored)
"""

import logging
from PyQt6.QtCore import QObject, pyqtSignal

from joystick_worker import JoystickWorker, JoystickState
from keyboard_input import KeyboardInputManager

log = logging.getLogger("INPUT")

MODE_AUTO     = "auto"
MODE_JOYSTICK = "joystick"
MODE_KEYBOARD = "keyboard"


class InputManager(QObject):
    """
    Central hub that decides which input source (joystick vs keyboard)
    drives the Attitude tab, based on the current mode and connection.
    """

    # Unified output — same JoystickState consumed by 3D display / sidebar
    state_updated = pyqtSignal(object)

    # Forwarded calibration signals from JoystickWorker
    calibration_started  = pyqtSignal()
    calibration_finished = pyqtSignal(object)
    calibration_data     = pyqtSignal(object)
    new_device_detected  = pyqtSignal(str)

    # Emitted when input mode or effective source changes
    mode_changed = pyqtSignal(str)            # "auto" / "joystick" / "keyboard"
    source_changed = pyqtSignal(str)          # "JOY" / "KBD" / "---"

    def __init__(self, parent=None):
        super().__init__(parent)

        self._mode = MODE_AUTO
        self._joystick_connected = False
        self._last_source = "---"

        # ── Joystick worker ──
        self.joystick = JoystickWorker(self)
        self.joystick.state_updated.connect(self._on_joystick_state)

        # Forward calibration signals
        self.joystick.calibration_started.connect(self.calibration_started.emit)
        self.joystick.calibration_finished.connect(self.calibration_finished.emit)
        self.joystick.calibration_data.connect(self.calibration_data.emit)
        self.joystick.new_device_detected.connect(self.new_device_detected.emit)

        # ── Keyboard input ──
        self.keyboard = KeyboardInputManager(self)
        self.keyboard.state_updated.connect(self._on_keyboard_state)
        
        # State tracking for smooth transitions
        self._last_state = JoystickState()

    # ── Lifecycle ───────────────────────────────────────────────

    def start(self):
        self.joystick.start()
        self.keyboard.start()
        log.info(f"InputManager started (mode={self._mode})")

    def stop(self):
        self.joystick.stop()
        self.keyboard.stop()
        log.info("InputManager stopped")

    # ── Mode control ────────────────────────────────────────────

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str):
        mode = mode.lower()
        if mode not in (MODE_AUTO, MODE_JOYSTICK, MODE_KEYBOARD):
            return
        self._mode = mode
        log.info(f"Input mode → {mode}")
        self.mode_changed.emit(mode)
        self._update_source_label()

    # ── Forwarding from joystick ────────────────────────────────

    # Calibration pass-through (for main.py wiring)
    def start_calibration(self):
        self.joystick.start_calibration()

    def record_center(self):
        self.joystick.record_center()

    def finish_calibration(self, mapping=None):
        self.joystick.finish_calibration(mapping)

    def cancel_calibration(self):
        self.joystick.cancel_calibration()

    def reset_calibration(self):
        self.joystick.reset_calibration()

    def reset_heading(self):
        self.joystick.reset_heading()
        self.keyboard.reset_heading()

    def reset_motion_detection(self):
        self.joystick.reset_motion_detection()

    @property
    def current_profile(self):
        return self.joystick.current_profile

    @property
    def device_name(self):
        return self.joystick.device_name

    # ── Key event forwarding (called by main window) ────────────

    def key_pressed(self, key: int):
        self.keyboard.key_pressed(key)

    def key_released(self, key: int):
        self.keyboard.key_released(key)

    # ── Internal routing ────────────────────────────────────────

    def _on_joystick_state(self, state: JoystickState):
        self._joystick_connected = state.connected
        self._update_source_label()

        if self._mode == MODE_KEYBOARD:
            return   # ignore joystick
        if self._mode == MODE_AUTO and not state.connected:
            return   # let keyboard handle it
        # Joystick is active — forward
        self._emit_state(state)

    def _on_keyboard_state(self, state: JoystickState):
        if self._mode == MODE_JOYSTICK:
            return   # ignore keyboard

        if self._mode == MODE_AUTO and self._joystick_connected:
            return   # joystick takes priority

        # Keyboard is active — mark source and forward
        # Inject current mode info into state for sidebar display
        self._emit_state(state)

    def _emit_state(self, state: JoystickState):
        """Final output processing before sending to UI."""
        # GLOBAL INVERSION FIX:
        # User reported roll is inverted for both KBD and JOY.
        # Stick Left (negative) should correspond to Left Roll (negative)
        # but 3D model/code likely expects opposite or axis was mapped wrong.
        # Since it's wrong for BOTH, we invert here centrally.
        state.roll = -state.roll
        
        self._last_state = state
        self.state_updated.emit(state)

    def _update_source_label(self):
        if self._mode == MODE_JOYSTICK:
            src = "JOY"
        elif self._mode == MODE_KEYBOARD:
            src = "KBD"
        elif self._joystick_connected:
            src = "JOY"
        else:
            src = "KBD"

        if src != self._last_source:
            log.info(f"Source switching: {self._last_source} -> {src}")
            
            # Perform state handover to preserve persistence
            try:
                if src == "JOY":
                    if hasattr(self.joystick, "sync_state"):
                        self.joystick.sync_state(self._last_state)
                elif src == "KBD":
                    self.keyboard.sync_state(self._last_state)
            except Exception as e:
                log.warning(f"Failed to sync state to {src}: {e}")

            self._last_source = src
            self.source_changed.emit(src)
