"""
filters.py — Flight data processing: complementary filter, baro variometer,
              G-force, heading integration, smoothing.

Baro Variometer Pipeline:
  1. Startup calibration: average first N samples → alt0 (reference)
  2. Relative altitude: rel_alt = raw_alt - alt0
  3. EMA low-pass on altitude FIRST
  4. V/S via time-window differentiation (ring buffer, ~250ms lookback)
  5. EMA low-pass on V/S
  6. Deadband (±0.05 m/s → 0) + clamp (±20 m/s)

Designed for easy BNO080 swap: when bno080_available is True, roll/pitch/heading
come from quaternions instead of MPU fusion.
"""

import math
import time
import json
import logging
from dataclasses import dataclass
from collections import deque
from pathlib import Path

from sensor_parser import SensorData

log = logging.getLogger("FILTERS")

_CONFIG_DIR = Path.home() / ".config" / "glass_cockpit"

def load_trim() -> tuple[float, float]:
    path = _CONFIG_DIR / "trim_config.json"
    if path.exists():
        try:
            data = json.loads(path.read_text())
            return data.get("trim_roll", 0.0), data.get("trim_pitch", 0.0)
        except Exception as e:
            log.warning(f"Failed to load trim config: {e}")
    return 0.0, 0.0

def save_trim(roll: float, pitch: float):
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    path = _CONFIG_DIR / "trim_config.json"
    try:
        path.write_text(json.dumps({"trim_roll": roll, "trim_pitch": pitch}, indent=2))
        log.info(f"Saved trim config: roll={roll:.1f} pitch={pitch:.1f}")
    except Exception as e:
        log.warning(f"Failed to save trim config: {e}")


RAD_TO_DEG = 180.0 / math.pi

# ═══════════════════════════════════════════════════════════════════
# VARIOMETER TUNING CONSTANTS
# ═══════════════════════════════════════════════════════════════════
VARIO_CFG = {
    "cal_samples":       50,      # samples to average for alt0 calibration
    "alt_ema_alpha":     0.10,    # altitude EMA — moderate (regression does main smoothing)
    "vs_window_s":       0.60,    # regression window — wider = smoother slope estimate
    "vs_buffer_s":       2.0,     # ring buffer retention
    "vs_ema_alpha":      0.12,    # V/S output EMA
    "vs_deadband":       0.10,    # m/s — values below this → 0
    "vs_clamp":          20.0,    # m/s — absolute max V/S
    "vs_decay_thresh":   0.15,    # m/s — below this triggers stationary decay
    "vs_decay_hold_s":   0.15,    # seconds near-stationary before decay kicks in
    "vs_decay_factor":   0.80,    # multiplicative decay per tick when near-stationary
}


@dataclass
class FlightState:
    """All derived flight parameters for one frame."""
    # Attitude (degrees)
    roll: float = 0.0
    pitch: float = 0.0
    heading: float = 0.0

    # Rates
    yaw_rate: float = 0.0

    # Altitude & vertical
    altitude_m: float = 0.0        # relative, filtered
    altitude_ft: float = 0.0       # relative, filtered
    altitude_smooth: float = 0.0   # same as altitude_m (for PFD tape)
    altitude_raw: float = 0.0      # raw from sensor (absolute)
    vertical_speed: float = 0.0    # m/s, filtered + deadbanded
    max_altitude: float = 0.0      # relative

    # Pressure & temperature
    pressure_pa: float = 0.0
    pressure_hpa: float = 0.0
    temperature_c: float = 0.0

    # G-force
    g_force: float = 1.0

    # Raw sensor (for sidebar)
    ax_raw: int = 0
    ay_raw: int = 0
    az_raw: int = 0
    gx_raw: int = 0
    gy_raw: int = 0
    gz_raw: int = 0

    # BNO055 Calibration
    sys_cal: int = 0
    gyro_cal: int = 0
    accel_cal: int = 0
    mag_cal: int = 0

    # Linear Acceleration
    lin_acc_x: float = 0.0
    lin_acc_y: float = 0.0
    lin_acc_z: float = 0.0

    # System
    dt_ms: int = 10
    loop_hz: float = 0.0

    # Validity
    valid: bool = True
    source: str = "BNO055"


class MovingAverage:
    """Simple moving average filter."""

    def __init__(self, window: int = 10):
        self.window = window
        self._buf: deque = deque(maxlen=window)
        self.value: float = 0.0

    def update(self, v: float) -> float:
        self._buf.append(v)
        self.value = sum(self._buf) / len(self._buf)
        return self.value

    def reset(self):
        self._buf.clear()
        self.value = 0.0


class BaroVariometer:
    """
    Proper baro variometer pipeline with regression-based V/S.

    1. Startup calibration → alt0
    2. Light EMA altitude filter (α=0.15 — minimal lag)
    3. Least-squares regression V/S over sliding window
    4. EMA V/S filter
    5. Near-stationary decay (pulls V/S → 0 when nearly still)
    6. Deadband + clamp
    """

    def __init__(self):
        cfg = VARIO_CFG

        # ── Calibration ──
        self._cal_samples = cfg["cal_samples"]
        self._cal_buf: list = []
        self._alt0: float = 0.0
        self._calibrated: bool = False

        # ── Altitude EMA (light — most smoothing happens in regression) ──
        self._alt_alpha = cfg["alt_ema_alpha"]
        self._alt_f: float = None

        # ── Ring buffer: (monotonic_time, filtered_alt) ──
        self._vs_window = cfg["vs_window_s"]
        max_samples = int(cfg["vs_buffer_s"] * 200)
        self._ring: deque = deque(maxlen=max(max_samples, 100))

        # ── V/S EMA ──
        self._vs_alpha = cfg["vs_ema_alpha"]
        self._vs_f: float = 0.0

        # ── Deadband + clamp ──
        self._vs_deadband = cfg["vs_deadband"]
        self._vs_clamp = cfg["vs_clamp"]

        # ── Near-stationary decay ──
        self._decay_thresh = cfg["vs_decay_thresh"]
        self._decay_hold = cfg["vs_decay_hold_s"]
        self._decay_factor = cfg["vs_decay_factor"]
        self._near_stationary_since: float = None  # timestamp when entered near-stationary

        # ── Max altitude ──
        self.max_altitude: float = 0.0

        # ── Deferred zero flag (set by UI, consumed on next update tick) ──
        self.pending_zero: bool = False

    def zero_now(self):
        """Re-zero altitude so current filtered position becomes 0.0 m.

        Safe to call from any thread — only mutates vario state.
        Clears ring buffer and V/S so nothing spikes after the reset.
        """
        if self._alt_f is not None:
            self._alt0 += self._alt_f
            self._alt_f = 0.0
            self.max_altitude = 0.0
            self._ring.clear()
            self._vs_f = 0.0
            self._near_stationary_since = None

    def _regression_slope(self, now: float) -> float:
        """
        Compute V/S as slope of least-squares line fit over the
        most recent `vs_window` seconds of (time, altitude) samples.

        slope = Σ((ti - t̄)(ai - ā)) / Σ((ti - t̄)²)

        This is much more robust than a single-point delta:
        - Rejects noise by averaging across many samples
        - No "coast then rebound" artifact because it fits the trend
        - Naturally returns 0 when altitude is flat (even if noisy)
        """
        cutoff = now - self._vs_window

        # Collect samples within window
        times = []
        alts = []
        for t, a in self._ring:
            if t >= cutoff:
                times.append(t)
                alts.append(a)

        n = len(times)
        if n < 3:
            return 0.0

        # Means
        t_mean = sum(times) / n
        a_mean = sum(alts) / n

        # Covariance and variance
        cov_ta = 0.0
        var_t = 0.0
        for i in range(n):
            dt = times[i] - t_mean
            cov_ta += dt * (alts[i] - a_mean)
            var_t += dt * dt

        if var_t < 1e-12:
            return 0.0

        return cov_ta / var_t

    def update(self, raw_alt_m: float) -> tuple:
        """
        Process one altitude sample.

        Returns: (rel_alt_filtered, vertical_speed, is_calibrated)
        """
        now = time.monotonic()

        # ── Step 1: Startup calibration ──
        if not self._calibrated:
            self._cal_buf.append(raw_alt_m)
            if len(self._cal_buf) >= self._cal_samples:
                self._alt0 = sum(self._cal_buf) / len(self._cal_buf)
                self._calibrated = True
                self._cal_buf.clear()
            else:
                return (0.0, 0.0, False)

        # ── Step 2: Relative altitude ──
        rel_alt = raw_alt_m - self._alt0

        # ── Step 3: Light EMA on altitude ──
        if self._alt_f is None:
            self._alt_f = rel_alt
        else:
            self._alt_f += self._alt_alpha * (rel_alt - self._alt_f)

        alt_filtered = self._alt_f

        # ── Step 4: Add to ring buffer ──
        self._ring.append((now, alt_filtered))

        # ── Step 5: Regression-based V/S ──
        vs_raw = self._regression_slope(now)

        # ── Step 6: EMA filter on V/S ──
        self._vs_f += self._vs_alpha * (vs_raw - self._vs_f)

        # ── Step 7: Near-stationary decay ──
        if abs(self._vs_f) < self._decay_thresh:
            if self._near_stationary_since is None:
                self._near_stationary_since = now
            elif (now - self._near_stationary_since) >= self._decay_hold:
                # Been near-stationary long enough → decay toward 0
                self._vs_f *= self._decay_factor
        else:
            self._near_stationary_since = None

        # ── Step 8: Clamp ──
        vs_out = max(-self._vs_clamp, min(self._vs_clamp, self._vs_f))

        # ── Step 9: Deadband ──
        if abs(vs_out) < self._vs_deadband:
            vs_out = 0.0

        # ── Max altitude ──
        if alt_filtered > self.max_altitude:
            self.max_altitude = alt_filtered

        return (alt_filtered, vs_out, True)

    def reset(self):
        """Reset all state including calibration."""
        self._cal_buf.clear()
        self._calibrated = False
        self._alt0 = 0.0
        self._alt_f = None
        self._ring.clear()
        self._vs_f = 0.0
        self._near_stationary_since = None
        self.max_altitude = 0.0


class FlightDataProcessor:
    """
    Main flight data processing pipeline.

    Uses complementary filter for attitude (MPU path).
    Uses BaroVariometer for proper altitude/V/S processing.
    """

    def __init__(self, alpha: float = 0.98):
        self.roll = 0.0
        self.pitch = 0.0
        self.heading = 0.0
        
        # Trim offsets
        self.source = "BNO055"
        self.trim_roll, self.trim_pitch = load_trim()
        self._last_raw_roll = 0.0
        self._last_raw_pitch = 0.0
        
        # BNO055 Calibration states
        self.sys_cal = 0
        self.gyro_cal = 0
        self.accel_cal = 0
        self.mag_cal = 0
        self.lin_acc_x = 0.0
        self.lin_acc_y = 0.0
        self.lin_acc_z = 0.0

        # Baro variometer (replaces old naive V/S)
        self.vario = BaroVariometer()

        # Loop rate smoothing
        self._hz_avg = MovingAverage(window=20)

    def update(self, sd: SensorData) -> FlightState:
        """Process one sensor sample and return the full flight state."""
        dt = sd.dt_s

        # ── Attitude (BNO055 Euler) ──
        ui_heading = sd.heading_deg % 360.0
        
        # ESP32 maps roll=e.y() and pitch=e.z(), but Adafruit vectors actually
        # output physical Pitch on Y and Roll on Z. 
        # So they arrive swapped through the CSV.
        ui_pitch = sd.roll_deg
        ui_roll = sd.pitch_deg

        # If the PFD horizon moves backwards during physical nose-up/down, 
        # uncomment the minus sign below:
        # ui_pitch = -ui_pitch
        
        # If bank angle leans the wrong way, uncomment:
        # ui_roll = -ui_roll

        # Save raw values for trim calibration
        self._last_raw_pitch = ui_pitch
        self._last_raw_roll = ui_roll

        # Apply trim and safety clamp for PFD
        trimmed_pitch = ui_pitch - self.trim_pitch
        self.pitch = max(-89.9, min(89.9, trimmed_pitch))
        
        # Apply trim and wrap roll to [-180, 180]
        trimmed_roll = ui_roll - self.trim_roll
        self.roll = (trimmed_roll + 180.0) % 360.0 - 180.0
        
        self.heading = ui_heading
        
        # ── Yaw rate ──
        yaw_rate = sd.gz_dps

        # ── G-force ──
        g_force = math.sqrt(sd.linx_mps2 ** 2 + sd.liny_mps2 ** 2 + sd.linz_mps2 ** 2) / 9.80665

        # ── Baro variometer ──
        alt_filtered, vs, calibrated = self.vario.update(sd.altitude_m)

        # ── Loop rate ──
        loop_hz = self._hz_avg.update(1.0 / dt if dt > 0 else 0.0)

        return FlightState(
            roll=self.roll,
            pitch=self.pitch,
            heading=self.heading,
            yaw_rate=yaw_rate,
            altitude_m=alt_filtered,
            altitude_ft=alt_filtered * 3.28084,
            altitude_smooth=alt_filtered,
            altitude_raw=sd.altitude_m,
            vertical_speed=vs,
            max_altitude=self.vario.max_altitude,
            pressure_pa=sd.pressure_pa,
            pressure_hpa=sd.pressure_hpa,
            temperature_c=sd.temperature_c,
            g_force=g_force,
            ax_raw=sd.ax_raw,
            ay_raw=sd.ay_raw,
            az_raw=sd.az_raw,
            gx_raw=sd.gx_raw,
            gy_raw=sd.gy_raw,
            gz_raw=sd.gz_raw,
            
            sys_cal=sd.sys_cal,
            gyro_cal=sd.gyro_cal,
            accel_cal=sd.accel_cal,
            mag_cal=sd.mag_cal,
            
            lin_acc_x=sd.linx_mps2,
            lin_acc_y=sd.liny_mps2,
            lin_acc_z=sd.linz_mps2,
            
            dt_ms=sd.dt_ms,
            loop_hz=loop_hz,
            valid=sd.valid,
            source=self.source,
        )

    def set_trim(self):
        """Capture current raw roll and pitch as zero offsets."""
        self.trim_roll = self._last_raw_roll
        self.trim_pitch = self._last_raw_pitch
        save_trim(self.trim_roll, self.trim_pitch)

    def reset(self):
        """Reset all filter state."""
        self.roll = 0.0
        self.pitch = 0.0
        self.heading = 0.0
        self.vario.reset()
        self._hz_avg.reset()
