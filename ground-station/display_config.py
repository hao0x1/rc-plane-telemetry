"""
display_config.py — Per-field UI update rates, deadbands, and throttling.

Tune these values to control visual update frequency independently
of the sensor data rate (about 40 Hz).

The sensor pipeline always runs at full speed — this only controls
how often the *displayed text* changes on screen.
"""

import time


# ═══════════════════════════════════════════════════════════════════
# TUNABLE CONFIGURATION
# ═══════════════════════════════════════════════════════════════════

# Per-field maximum update intervals (seconds) and deadbands
# Format: { field_key: (min_interval_s, deadband_value) }

THROTTLE_CONFIG = {
    # ── Attitude / PFD (graphical elements update every frame) ──
    # These control only TEXT readout updates, not graphical motion
    "alt_readout":     (0.100, 0.1),    # 10 Hz, ±0.1 m deadband
    "hdg_readout":     (0.100, 0.5),    # 10 Hz, ±0.5° deadband

    # ── Sidebar: Altitude Panel ──
    "alt_m":           (0.100, 0.1),    # 10 Hz, ±0.1 m
    "alt_ft":          (0.100, 0.3),    # 10 Hz, ±0.3 ft
    "vs":              (0.100, 0.05),   # 10 Hz, ±0.05 m/s
    "max":             (0.250, 0.1),    # 4 Hz, ±0.1 m

    # ── Sidebar: Pressure Panel ──
    "p_pa":            (0.300, 5.0),    # ~3 Hz, ±5 Pa
    "p_hpa":           (0.300, 0.05),   # ~3 Hz, ±0.05 hPa
    "temp":            (0.500, 0.1),    # 2 Hz, ±0.1 °C

    # ── Sidebar: IMU Panel ──
    "roll":            (0.050, 0.1),    # 20 Hz, ±0.1°
    "pitch":           (0.050, 0.1),    # 20 Hz, ±0.1°
    "yaw_r":           (0.050, 0.5),    # 20 Hz, ±0.5 °/s
    "gf":              (0.100, 0.01),   # 10 Hz, ±0.01 g

    # RAW fields: allowed to update fast (every frame)
    "raw_alt":         (0.100, 0.1),     # 10 Hz, ±0.1 m (RAW absolute alt)
    "acc":             (0.033, 0),       # ~30 Hz, no deadband (RAW)
    "gyr":             (0.033, 0),       # ~30 Hz, no deadband (RAW)

    # ── Sidebar: System Panel ──
    "hz":              (0.250, 0.5),    # 4 Hz, ±0.5 Hz
    "dt":              (0.250, 1),      # 4 Hz, ±1 ms
    "conn":            (0.500, 0),      # 2 Hz (string, no numeric deadband)
    "valid":           (0.500, 0),      # 2 Hz

    # ── Status bar ──
    "status_hz":       (0.500, 0.5),    # 2 Hz
    "status_conn":     (0.500, 0),      # 2 Hz
    "status_src":      (1.000, 0),      # 1 Hz
}


class FieldThrottle:
    """
    Per-field throttle gate:  only allows updates through when
    either the minimum interval has elapsed OR the value changed
    by more than the deadband.

    Works for both numeric and string values.
    """

    def __init__(self, min_interval: float = 0.1, deadband: float = 0.0):
        self.min_interval = min_interval
        self.deadband = deadband
        self._last_time: float = 0.0
        self._last_value = None       # numeric for deadband
        self._last_text: str = None   # cached display text

    def should_update(self, new_text: str, numeric_value: float = None) -> bool:
        """
        Returns True if this field should be visually updated.

        Args:
            new_text:       The formatted string to display.
            numeric_value:  The underlying numeric value (for deadband check).
                           Pass None for string-only fields.
        """
        now = time.monotonic()

        # Fast path: text unchanged → never update
        if new_text == self._last_text:
            return False

        elapsed = now - self._last_time

        # Check deadband (numeric fields only)
        if numeric_value is not None and self._last_value is not None:
            delta = abs(numeric_value - self._last_value)
            if delta >= self.deadband:
                # Value jumped past deadband → update immediately
                self._last_time = now
                self._last_value = numeric_value
                self._last_text = new_text
                return True

        # Check minimum interval
        if elapsed >= self.min_interval:
            self._last_time = now
            self._last_value = numeric_value
            self._last_text = new_text
            return True

        return False

    def force_update(self, text: str, numeric_value: float = None):
        """Force an immediate update (e.g. on first frame)."""
        self._last_time = time.monotonic()
        self._last_value = numeric_value
        self._last_text = text


def make_throttles(keys: list) -> dict:
    """
    Create a dict of FieldThrottle instances from THROTTLE_CONFIG.
    Falls back to (0.1, 0) for keys not in config.
    """
    result = {}
    for key in keys:
        interval, deadband = THROTTLE_CONFIG.get(key, (0.1, 0))
        result[key] = FieldThrottle(min_interval=interval, deadband=deadband)
    return result
