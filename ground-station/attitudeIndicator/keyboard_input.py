"""
keyboard_input.py — Keyboard-driven virtual axes for flight control.

Provides smooth ramp-up when keys are held and spring-back to center
on release.  Emits JoystickState at ~60 FPS so the rest of the pipeline
(3D display, sidebar, heading compass) works unchanged.

Key bindings (standard aircraft controls):
    A / D  → Roll   (aileron)    A = left, D = right
    W / S  → Pitch  (elevator)   W = nose down, S = nose up
    Q / E  → Yaw    (rudder)     Q = left, E = right
"""

import time
import logging

from PyQt6.QtCore import Qt, QObject, QTimer, pyqtSignal

from joystick_worker import JoystickState, DEADBAND, SMOOTHING_ALPHA, YAW_RATE_DPS, apply_deadband, clamp

log = logging.getLogger("KEYBOARD")

# ── Tuning constants ────────────────────────────────────────────
RAMP_RATE   = 2.0    # units/sec toward ±1 when key held
SPRING_RATE = 3.0    # units/sec toward 0 when key released
TICK_MS     = 16     # ~60 FPS, matches joystick polling


class KeyboardInputManager(QObject):
    """
    Virtual-axis controller driven by keyboard keys.

    Maintains roll_cmd / pitch_cmd / yaw_cmd in [-1, +1], ramps
    smoothly toward target while held and damps back toward 0 when
    released.  Heading is integrated from yaw just like joystick.
    """

    state_updated = pyqtSignal(object)   # JoystickState

    def __init__(self, parent=None):
        super().__init__(parent)

        # Currently-held keys (set of Qt.Key values)
        self._pressed: set[int] = set()

        # Virtual axes [-1, +1]
        self._roll_cmd  = 0.0
        self._pitch_cmd = 0.0
        self._yaw_cmd   = 0.0

        # Smoothed output (EMA, same style as joystick)
        self._smooth = [0.0, 0.0, 0.0]   # roll, pitch, yaw

        # Heading integration
        self._heading   = 0.0
        self._last_time = time.monotonic()

        # Tick timer
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

    # ── Public API ──────────────────────────────────────────────

    def start(self):
        self._last_time = time.monotonic()
        self._timer.start()
        log.info("KeyboardInputManager started")

    def stop(self):
        self._timer.stop()
        log.info("KeyboardInputManager stopped")

    def key_pressed(self, key: int):
        """Call from the window's keyPressEvent."""
        self._pressed.add(key)

    def key_released(self, key: int):
        """Call from the window's keyReleaseEvent."""
        self._pressed.discard(key)

    def reset_heading(self):
        self._heading = 0.0

    def sync_state(self, state: JoystickState):
        """Adopt the flight state (heading/attitude) from another source."""
        # Note: state.roll is likely inverted by InputManager for display.
        # We need to un-invert it to match our internal logic (A/D -> -1/+1).
        # Internal: Right(D) = +1.  Output: Right = -1 (rolled right).
        # So internal = -output.
        internal_roll = -state.roll
        
        self._heading = state.heading
        
        # Preset smoothing buffers to avoid jumps
        self._smooth[0] = internal_roll
        self._smooth[1] = state.pitch
        self._smooth[2] = state.yaw
        
        # Preset command targets so we decay from here instead of snapping
        self._roll_cmd  = internal_roll
        self._pitch_cmd = state.pitch
        self._yaw_cmd   = state.yaw
        
        log.info(f"Synced state: Hdg={self._heading:.1f}, R={internal_roll:.2f}, P={state.pitch:.2f}")

    @property
    def has_active_input(self) -> bool:
        """True if any control key is held or axes are significantly non-zero."""
        if self._pressed & _CONTROL_KEYS:
            return True
        return (abs(self._roll_cmd) > 0.01
                or abs(self._pitch_cmd) > 0.01
                or abs(self._yaw_cmd) > 0.01)

    # ── Internal ────────────────────────────────────────────────

    def _tick(self):
        now = time.monotonic()
        dt = now - self._last_time
        self._last_time = now

        # Determine target for each axis based on held keys
        roll_target  = _axis_target(self._pressed, Qt.Key.Key_A, Qt.Key.Key_D)
        pitch_target = _axis_target(self._pressed, Qt.Key.Key_W, Qt.Key.Key_S)
        yaw_target   = _axis_target(self._pressed, Qt.Key.Key_Q, Qt.Key.Key_E)

        # Ramp / spring each virtual axis
        self._roll_cmd  = _move_axis(self._roll_cmd,  roll_target,  dt)
        self._pitch_cmd = _move_axis(self._pitch_cmd, pitch_target, dt)
        self._yaw_cmd   = _move_axis(self._yaw_cmd,   yaw_target,  dt)

        # Apply deadband (same as joystick path)
        cond = [
            apply_deadband(self._roll_cmd),
            apply_deadband(self._pitch_cmd),
            apply_deadband(self._yaw_cmd),
        ]

        # EMA smoothing (same alpha as joystick)
        alpha = SMOOTHING_ALPHA
        for i in range(3):
            self._smooth[i] += alpha * (cond[i] - self._smooth[i])

        roll  = clamp(self._smooth[0])
        pitch = clamp(self._smooth[1])
        yaw   = clamp(self._smooth[2])

        # Heading integration
        self._heading += yaw * YAW_RATE_DPS * dt
        self._heading %= 360.0

        state = JoystickState(
            roll=roll,
            pitch=pitch,
            throttle=0.0,
            yaw=yaw,
            heading=self._heading,
            raw_axes=[self._roll_cmd, self._pitch_cmd, 0.0, self._yaw_cmd],
            connected=False,          # Not a joystick
            device_name="Keyboard",
            device_key="keyboard",
            has_calibration=False,
            calibrating=False,
        )
        self.state_updated.emit(state)


# ── Helpers ─────────────────────────────────────────────────────

_CONTROL_KEYS = {
    Qt.Key.Key_A, Qt.Key.Key_D,
    Qt.Key.Key_W, Qt.Key.Key_S,
    Qt.Key.Key_Q, Qt.Key.Key_E,
}


def _axis_target(pressed: set, neg_key, pos_key) -> float:
    """Return -1, 0, or +1 based on which key(s) are held."""
    val = 0.0
    if neg_key in pressed:
        val -= 1.0
    if pos_key in pressed:
        val += 1.0
    return val


def _move_axis(current: float, target: float, dt: float) -> float:
    """
    Smoothly move *current* toward *target*.

    - If target is non-zero (key held): ramp at RAMP_RATE
    - If target is zero (key released): spring back at SPRING_RATE
    """
    if abs(target) > 0.01:
        # Ramp toward target
        rate = RAMP_RATE
    else:
        # Spring back to center
        rate = SPRING_RATE

    diff = target - current
    max_step = rate * dt

    if abs(diff) <= max_step:
        return target
    return current + (max_step if diff > 0 else -max_step)
