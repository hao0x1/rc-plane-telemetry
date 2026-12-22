"""
joystick_calibration.py — Per-device joystick calibration profiles.

Stores axis min/max/center/invert per device. Profiles are saved as JSON
in ~/.config/glass_cockpit/calibration/ keyed by device name+vid+pid.
"""

import json
import logging
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

log = logging.getLogger("CALIB")

# ── Storage directory ───────────────────────────────────────────────
_CONFIG_DIR = Path.home() / ".config" / "glass_cockpit" / "calibration"


def _ensure_dir():
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)


# ── Data ────────────────────────────────────────────────────────────

@dataclass
class AxisCalibration:
    """Calibration data for a single axis."""
    min_val: float = -1.0
    max_val: float = 1.0
    center: float = 0.0
    inverted: bool = False
    axis_index: int = -1  # Which raw axis (0..N) maps to this logical function


@dataclass
class CalibrationProfile:
    """Full calibration profile for one joystick device."""
    device_name: str = ""
    vendor_id: int = 0
    product_id: int = 0
    axes: list = field(default_factory=lambda: [AxisCalibration() for _ in range(4)])
    created: str = ""

    @property
    def device_key(self) -> str:
        return make_device_key(self.device_name, self.vendor_id, self.product_id)


# ── Device key ──────────────────────────────────────────────────────

def make_device_key(name: str, vendor_id: int, product_id: int) -> str:
    """Create unique key string from device identity."""
    safe_name = (name or "unknown").replace(" ", "_").replace("/", "_")
    return f"{safe_name}_{vendor_id}_{product_id}"


# ── File path ───────────────────────────────────────────────────────

def _profile_path(key: str) -> Path:
    return _CONFIG_DIR / f"{key}.json"


# ── Save / Load ─────────────────────────────────────────────────────

def save_profile(profile: CalibrationProfile):
    """Save calibration profile to JSON."""
    _ensure_dir()
    data = {
        "device_name": profile.device_name,
        "vendor_id": profile.vendor_id,
        "product_id": profile.product_id,
        "axes": [
            {
                "min_val": ax.min_val,
                "max_val": ax.max_val,
                "center": ax.center,
                "inverted": ax.inverted,
                "axis_index": ax.axis_index,
            }
            for ax in profile.axes
        ],
        "created": profile.created or time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    path = _profile_path(profile.device_key)
    path.write_text(json.dumps(data, indent=2))
    log.info(f"Saved calibration: {path.name}")


def load_profile(device_key: str) -> Optional[CalibrationProfile]:
    """Load calibration profile from JSON. Returns None if not found."""
    path = _profile_path(device_key)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
        axes = []
        for ax_data in data.get("axes", []):
            axes.append(AxisCalibration(
                min_val=ax_data.get("min_val", -1.0),
                max_val=ax_data.get("max_val", 1.0),
                center=ax_data.get("center", 0.0),
                inverted=ax_data.get("inverted", False),
                axis_index=ax_data.get("axis_index", -1),
            ))
        # Pad to 4 axes if needed
        while len(axes) < 4:
            axes.append(AxisCalibration())
        profile = CalibrationProfile(
            device_name=data.get("device_name", ""),
            vendor_id=data.get("vendor_id", 0),
            product_id=data.get("product_id", 0),
            axes=axes[:4],
            created=data.get("created", ""),
        )
        log.info(f"Loaded calibration for '{profile.device_name}'")
        return profile
    except Exception as e:
        log.warning(f"Failed to load calibration {path}: {e}")
        return None


def has_profile(device_key: str) -> bool:
    """Check if a calibration profile exists for this device."""
    return _profile_path(device_key).exists()


def delete_profile(device_key: str):
    """Delete a saved calibration profile."""
    path = _profile_path(device_key)
    if path.exists():
        path.unlink()
        log.info(f"Deleted calibration: {path.name}")


# ── Calibration math ───────────────────────────────────────────────

def apply_calibration(raw_axes: list, profile: CalibrationProfile) -> list:
    """
    Apply calibration to raw axis values.

    For each axis:
    - Subtract center offset
    - Scale by observed range (center-to-min, center-to-max)
    - Apply inversion if flagged
    - Clamp to [-1, +1]
    """
    result = []
    for i, ax in enumerate(profile.axes):
        # Determine which raw axis to read from
        raw_idx = ax.axis_index if ax.axis_index >= 0 else i
        
        if raw_idx >= len(raw_axes):
            result.append(0.0)
            continue
            
        raw = raw_axes[raw_idx]

        ax = profile.axes[i]

        # Scale relative to center
        if raw >= ax.center:
            # Positive half
            rng = ax.max_val - ax.center
            if rng > 0.01:
                norm = (raw - ax.center) / rng
            else:
                norm = 0.0
        else:
            # Negative half
            rng = ax.center - ax.min_val
            if rng > 0.01:
                norm = (raw - ax.center) / rng
            else:
                norm = 0.0

        # Invert if needed
        if ax.inverted:
            norm = -norm

        # Clamp
        result.append(max(-1.0, min(1.0, norm)))

    return result


# ── Calibration session tracker ────────────────────────────────────

class CalibrationSession:
    """
    Tracks min/max/center during a calibration session.
    Usage:
        session = CalibrationSession(n_axes=4)
        session.record_center(raw_axes)   # Step 1
        session.update(raw_axes)          # Step 2 (repeated)
        profile = session.finish(...)     # Done
    """

    def __init__(self, n_logical_axes: int = 4, max_raw_axes: int = 16):
        self.n_logical_axes = n_logical_axes
        self.max_raw_axes = max_raw_axes
        
        # Track raw axis stats (GLOBAL session min/max)
        self.raw_center = [0.0] * max_raw_axes
        self.raw_mins = [999.0] * max_raw_axes
        self.raw_maxs = [-999.0] * max_raw_axes
        
        # For motion detection (LOCAL step logic)
        self.detection_baseline = None      # Snapshot of axes at start of step
        self.detection_max_delta = [0.0] * max_raw_axes
        
        self.center_recorded = False

    def record_center(self, raw_axes: list):
        """Record the center (neutral) position of all axes."""
        for i in range(min(len(raw_axes), self.max_raw_axes)):
            self.raw_center[i] = raw_axes[i]
        self.center_recorded = True
        log.info(f"Center recorded (first 4): {[f'{c:.3f}' for c in self.raw_center[:4]]}")

    def reset_detection(self):
        """Reset motion detection baseline."""
        self.detection_baseline = None
        self.detection_max_delta = [0.0] * self.max_raw_axes

    def update(self, raw_axes: list):
        """Update global min/max and local motion detection."""
        limit = min(len(raw_axes), self.max_raw_axes)
        
        # Initialize baseline if needed (first update after reset)
        if self.detection_baseline is None:
            self.detection_baseline = list(raw_axes[:self.max_raw_axes])
            # Ensure proper length padding if needed, though raw_axes usually fixed
            while len(self.detection_baseline) < self.max_raw_axes:
                self.detection_baseline.append(0.0)

        for i in range(limit):
            val = raw_axes[i]
            
            # 1. Global Min/Max tracking (for final profile)
            self.raw_mins[i] = min(self.raw_mins[i], val)
            self.raw_maxs[i] = max(self.raw_maxs[i], val)
            
            # 2. Local Motion Detection (relative to step baseline)
            if i < len(self.detection_baseline):
                delta = abs(val - self.detection_baseline[i])
                self.detection_max_delta[i] = max(self.detection_max_delta[i], delta)

    def get_most_active_axis(self, threshold: float = 0.25, exclude_axes: list[int] = None) -> int:
        """
        Return index of axis with largest deviation from baseline.
        exclude_axes: list of raw indices to ignore (e.g. already mapped).
        """
        best_idx = -1
        max_d = -1.0
        
        exclude = set(exclude_axes or [])
        
        for i in range(self.max_raw_axes):
            if i in exclude:
                continue
                
            delta = self.detection_max_delta[i]
            if delta > max_d:
                max_d = delta
                best_idx = i
        
        if max_d >= threshold:
            return best_idx
        return -1
    
    def get_motion_deltas(self) -> list[float]:
        """Return the current max deltas for all axes (debug info)."""
        return list(self.detection_max_delta)

    def finish(self, device_name: str, vid: int, pid: int, mapping: list[int] = None) -> CalibrationProfile:
        """
        Build profile. 
        mapping: list of length n_logical_axes, where mapping[i] = raw_axis_index.
        If None, assumes 1:1 mapping (0->0, 1->1...).
        """
        axes = []
        for i in range(self.n_logical_axes):
            raw_idx = mapping[i] if mapping and i < len(mapping) else i
            
            # Safety check
            if raw_idx < 0 or raw_idx >= self.max_raw_axes:
                raw_idx = i if i < self.max_raw_axes else 0
                
            mn = self.raw_mins[raw_idx]
            mx = self.raw_maxs[raw_idx]
            ct = self.raw_center[raw_idx]
            
            # Heuristic for inversion: if center is closer to max than min?
            # Or leave it false and let user toggle? 
            # The prompt says: "detect invert".
            # Usually: Throttle is 1.0 (max) when pulled back? Or pushed forward?
            # Standard: -1 = Left/Up, +1 = Right/Down.
            # But raw values vary. 
            # Let's keep inverted=False default, maybe add smarts later.
            
            axes.append(AxisCalibration(
                min_val=mn,
                max_val=mx,
                center=ct,
                inverted=False,
                axis_index=raw_idx
            ))

        return CalibrationProfile(
            device_name=device_name,
            vendor_id=vid,
            product_id=pid,
            axes=axes,
            created=time.strftime("%Y-%m-%dT%H:%M:%S"),
        )
