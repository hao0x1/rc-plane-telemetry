"""
joystick_worker.py — macOS joystick/gamepad input via IOKit HID (ctypes).

Polls at ~60 FPS, normalizes axes, applies deadband + exponential smoothing,
integrates heading from yaw axis, and emits JoystickState via Qt signal.

Axis mapping (Mode 2 RC):
  Axis 0: Right stick L/R  → Roll / Ailerons
  Axis 1: Right stick U/D  → Pitch / Elevator
  Axis 2: Left  stick U/D  → Throttle
  Axis 3: Left  stick L/R  → Yaw / Rudder
"""

import ctypes
import ctypes.util
import time
import logging
from dataclasses import dataclass, field

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from joystick_calibration import (
    CalibrationProfile, CalibrationSession, make_device_key,
    load_profile, save_profile, has_profile, apply_calibration, delete_profile,
)

log = logging.getLogger("JOYSTICK")


# ═══════════════════════════════════════════════════════════════════
# DATA
# ═══════════════════════════════════════════════════════════════════

@dataclass
class JoystickState:
    """Processed joystick state for one frame."""
    # Smoothed, conditioned values [-1, +1]
    roll: float = 0.0       # Axis 0
    pitch: float = 0.0      # Axis 1
    throttle: float = 0.0   # Axis 2
    yaw: float = 0.0        # Axis 3

    # Integrated heading (0–360°)
    heading: float = 0.0

    # Raw axis values [-1, +1]
    raw_axes: list = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])

    # Connection state
    connected: bool = False

    # Device identity
    device_name: str = ""
    device_key: str = ""
    has_calibration: bool = False
    calibrating: bool = False


# ═══════════════════════════════════════════════════════════════════
# INPUT CONDITIONING
# ═══════════════════════════════════════════════════════════════════

DEADBAND = 0.03
SMOOTHING_ALPHA = 0.20        # EMA: lower = smoother, higher = snappier
YAW_RATE_DPS = 90.0           # degrees per second at full yaw input


def apply_deadband(value: float, db: float = DEADBAND) -> float:
    """Zero out values within deadband, rescale the rest."""
    if abs(value) < db:
        return 0.0
    sign = 1.0 if value > 0 else -1.0
    return sign * (abs(value) - db) / (1.0 - db)


def clamp(value: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


# ═══════════════════════════════════════════════════════════════════
# IOKit HID via ctypes (macOS native — no external deps)
# ═══════════════════════════════════════════════════════════════════

# Load frameworks
_iokit = ctypes.cdll.LoadLibrary(ctypes.util.find_library("IOKit"))
_cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation"))

# CoreFoundation types
CFIndex = ctypes.c_long
CFTypeRef = ctypes.c_void_p
CFStringRef = ctypes.c_void_p
CFNumberRef = ctypes.c_void_p
CFDictionaryRef = ctypes.c_void_p
CFMutableDictionaryRef = ctypes.c_void_p
CFAllocatorRef = ctypes.c_void_p
CFArrayRef = ctypes.c_void_p

# IOKit types
IOHIDManagerRef = ctypes.c_void_p
IOHIDDeviceRef = ctypes.c_void_p
IOHIDElementRef = ctypes.c_void_p
IOHIDValueRef = ctypes.c_void_p
IOReturn = ctypes.c_int

# kCFAllocatorDefault
kCFAllocatorDefault = CFAllocatorRef.in_dll(_cf, "kCFAllocatorDefault") if hasattr(_cf, "kCFAllocatorDefault") else None

# kIOHIDOptionsTypeNone
kIOHIDOptionsTypeNone = 0

# HID usage pages/usages (for joystick/gamepad)
kHIDPage_GenericDesktop = 0x01
kHIDUsage_GD_Joystick = 0x04
kHIDUsage_GD_GamePad = 0x05
kHIDUsage_GD_MultiAxisController = 0x08

# Element types
kIOHIDElementTypeInput_Misc = 1
kIOHIDElementTypeInput_Button = 2
kIOHIDElementTypeInput_Axis = 3

# HID usage page for axes
kHIDUsage_GD_X = 0x30
kHIDUsage_GD_Y = 0x31
kHIDUsage_GD_Z = 0x32
kHIDUsage_GD_Rx = 0x33
kHIDUsage_GD_Ry = 0x34
kHIDUsage_GD_Rz = 0x35

# CF function prototypes
_cf.CFNumberCreate.restype = CFNumberRef
_cf.CFNumberCreate.argtypes = [CFAllocatorRef, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]

_cf.CFDictionaryCreateMutable.restype = CFMutableDictionaryRef
_cf.CFDictionaryCreateMutable.argtypes = [CFAllocatorRef, CFIndex, ctypes.c_void_p, ctypes.c_void_p]

_cf.CFDictionarySetValue.restype = None
_cf.CFDictionarySetValue.argtypes = [CFMutableDictionaryRef, ctypes.c_void_p, ctypes.c_void_p]

_cf.CFArrayGetCount.restype = CFIndex
_cf.CFArrayGetCount.argtypes = [CFArrayRef]

_cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
_cf.CFArrayGetValueAtIndex.argtypes = [CFArrayRef, CFIndex]

_cf.CFRelease.restype = None
_cf.CFRelease.argtypes = [CFTypeRef]

_cf.CFStringCreateWithCString.restype = CFStringRef
_cf.CFStringCreateWithCString.argtypes = [CFAllocatorRef, ctypes.c_char_p, ctypes.c_uint32]

kCFStringEncodingUTF8 = 0x08000100
kCFNumberIntType = 9  # kCFNumberSInt32Type

# IOKit HID function prototypes
_iokit.IOHIDManagerCreate.restype = IOHIDManagerRef
_iokit.IOHIDManagerCreate.argtypes = [CFAllocatorRef, ctypes.c_uint32]

_iokit.IOHIDManagerSetDeviceMatchingMultiple.restype = None
_iokit.IOHIDManagerSetDeviceMatchingMultiple.argtypes = [IOHIDManagerRef, CFArrayRef]

_iokit.IOHIDManagerOpen.restype = IOReturn
_iokit.IOHIDManagerOpen.argtypes = [IOHIDManagerRef, ctypes.c_uint32]

_iokit.IOHIDManagerClose.restype = IOReturn
_iokit.IOHIDManagerClose.argtypes = [IOHIDManagerRef, ctypes.c_uint32]

_iokit.IOHIDManagerCopyDevices.restype = ctypes.c_void_p  # CFSetRef
_iokit.IOHIDManagerCopyDevices.argtypes = [IOHIDManagerRef]

_iokit.IOHIDDeviceCopyMatchingElements.restype = CFArrayRef
_iokit.IOHIDDeviceCopyMatchingElements.argtypes = [IOHIDDeviceRef, CFDictionaryRef, ctypes.c_uint32]

# Device property reading
_iokit.IOHIDDeviceGetProperty.restype = CFTypeRef
_iokit.IOHIDDeviceGetProperty.argtypes = [IOHIDDeviceRef, CFStringRef]

_cf.CFStringGetLength.restype = CFIndex
_cf.CFStringGetLength.argtypes = [CFStringRef]

_cf.CFStringGetCString.restype = ctypes.c_bool
_cf.CFStringGetCString.argtypes = [CFStringRef, ctypes.c_char_p, CFIndex, ctypes.c_uint32]

_cf.CFNumberGetValue.restype = ctypes.c_bool
_cf.CFNumberGetValue.argtypes = [CFNumberRef, ctypes.c_int, ctypes.c_void_p]

_cf.CFGetTypeID.restype = ctypes.c_ulong
_cf.CFGetTypeID.argtypes = [CFTypeRef]

_cf.CFStringGetTypeID.restype = ctypes.c_ulong
_cf.CFStringGetTypeID.argtypes = []

_cf.CFNumberGetTypeID.restype = ctypes.c_ulong
_cf.CFNumberGetTypeID.argtypes = []

_iokit.IOHIDDeviceGetValue.restype = IOReturn
_iokit.IOHIDDeviceGetValue.argtypes = [IOHIDDeviceRef, IOHIDElementRef, ctypes.POINTER(IOHIDValueRef)]

_iokit.IOHIDValueGetIntegerValue.restype = CFIndex
_iokit.IOHIDValueGetIntegerValue.argtypes = [IOHIDValueRef]

_iokit.IOHIDElementGetUsagePage.restype = ctypes.c_uint32
_iokit.IOHIDElementGetUsagePage.argtypes = [IOHIDElementRef]

_iokit.IOHIDElementGetUsage.restype = ctypes.c_uint32
_iokit.IOHIDElementGetUsage.argtypes = [IOHIDElementRef]

_iokit.IOHIDElementGetType.restype = ctypes.c_int
_iokit.IOHIDElementGetType.argtypes = [IOHIDElementRef]

_iokit.IOHIDElementGetLogicalMin.restype = CFIndex
_iokit.IOHIDElementGetLogicalMin.argtypes = [IOHIDElementRef]

_iokit.IOHIDElementGetLogicalMax.restype = CFIndex
_iokit.IOHIDElementGetLogicalMax.argtypes = [IOHIDElementRef]

# CFSet → CFArray conversion
_cf.CFArrayCreateMutable.restype = CFArrayRef
_cf.CFArrayCreateMutable.argtypes = [CFAllocatorRef, CFIndex, ctypes.c_void_p]

_cf.CFArrayAppendValue.restype = None
_cf.CFArrayAppendValue.argtypes = [CFArrayRef, ctypes.c_void_p]

_cf.CFSetGetCount.restype = CFIndex
_cf.CFSetGetCount.argtypes = [ctypes.c_void_p]

_cf.CFSetGetValues.restype = None
_cf.CFSetGetValues.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]


def _cf_number(value: int) -> CFNumberRef:
    """Create a CFNumber from an integer."""
    v = ctypes.c_int(value)
    return _cf.CFNumberCreate(None, kCFNumberIntType, ctypes.byref(v))


def _cf_string(s: str) -> CFStringRef:
    """Create a CFString from a Python string."""
    return _cf.CFStringCreateWithCString(None, s.encode("utf-8"), kCFStringEncodingUTF8)


# IOKit HID matching keys
_kIOHIDDeviceUsagePageKey = _cf_string("DeviceUsagePage")
_kIOHIDDeviceUsageKey = _cf_string("DeviceUsage")


def _create_matching_dict(usage_page: int, usage: int) -> CFDictionaryRef:
    """Create a matching dictionary for HID device discovery."""
    d = _cf.CFDictionaryCreateMutable(None, 2, None, None)
    _cf.CFDictionarySetValue(d, _kIOHIDDeviceUsagePageKey, _cf_number(usage_page))
    _cf.CFDictionarySetValue(d, _kIOHIDDeviceUsageKey, _cf_number(usage))
    return d


def _read_cf_string(ref) -> str:
    """Read a CFStringRef into a Python string."""
    if not ref:
        return ""
    try:
        if _cf.CFGetTypeID(ref) != _cf.CFStringGetTypeID():
            return ""
        length = _cf.CFStringGetLength(ref)
        buf_size = length * 4 + 1
        buf = ctypes.create_string_buffer(buf_size)
        if _cf.CFStringGetCString(ref, buf, buf_size, kCFStringEncodingUTF8):
            return buf.value.decode("utf-8", errors="replace")
    except Exception:
        pass
    return ""


def _read_cf_number(ref) -> int:
    """Read a CFNumberRef into a Python int."""
    if not ref:
        return 0
    try:
        if _cf.CFGetTypeID(ref) != _cf.CFNumberGetTypeID():
            return 0
        val = ctypes.c_int(0)
        if _cf.CFNumberGetValue(ref, kCFNumberIntType, ctypes.byref(val)):
            return val.value
    except Exception:
        pass
    return 0


class HIDJoystick:
    """
    Low-level macOS HID joystick reader.
    Discovers joystick/gamepad devices and reads axis values.
    """

    def __init__(self):
        self._manager = None
        self._device = None
        self._axis_elements = []   # List of (element, min, max, usage)
        self._open = False
        self._device_name = ""
        self._vendor_id = 0
        self._product_id = 0

    def open(self) -> bool:
        """Open HID manager and find a joystick device."""
        try:
            self._manager = _iokit.IOHIDManagerCreate(None, kIOHIDOptionsTypeNone)
            if not self._manager:
                return False

            # Match joysticks, gamepads, and multi-axis controllers
            d1 = _create_matching_dict(kHIDPage_GenericDesktop, kHIDUsage_GD_Joystick)
            d2 = _create_matching_dict(kHIDPage_GenericDesktop, kHIDUsage_GD_GamePad)
            d3 = _create_matching_dict(kHIDPage_GenericDesktop, kHIDUsage_GD_MultiAxisController)

            # Create CFArray of matching dicts
            match_array = _cf.CFArrayCreateMutable(None, 3, None)
            _cf.CFArrayAppendValue(match_array, d1)
            _cf.CFArrayAppendValue(match_array, d2)
            _cf.CFArrayAppendValue(match_array, d3)

            _iokit.IOHIDManagerSetDeviceMatchingMultiple(self._manager, match_array)

            ret = _iokit.IOHIDManagerOpen(self._manager, kIOHIDOptionsTypeNone)
            if ret != 0:
                log.warning(f"IOHIDManagerOpen returned {ret}")
                return False

            self._open = True
            return self._find_device()

        except Exception as e:
            log.error(f"HID open error: {e}")
            return False

    def _find_device(self) -> bool:
        """Find the first joystick device and enumerate its axis elements."""
        if not self._manager:
            return False

        device_set = _iokit.IOHIDManagerCopyDevices(self._manager)
        if not device_set:
            return False

        count = _cf.CFSetGetCount(device_set)
        if count == 0:
            _cf.CFRelease(device_set)
            return False

        # Get all devices from the set
        devices = (ctypes.c_void_p * count)()
        _cf.CFSetGetValues(device_set, devices)

        # Use the first device
        self._device = devices[0]
        _cf.CFRelease(device_set)

        # Read device identity properties
        self._read_device_properties()

        # Enumerate axis elements
        self._axis_elements = []
        elements = _iokit.IOHIDDeviceCopyMatchingElements(self._device, None, 0)
        if not elements:
            return False

        elem_count = _cf.CFArrayGetCount(elements)
        for i in range(elem_count):
            elem = _cf.CFArrayGetValueAtIndex(elements, i)
            elem_type = _iokit.IOHIDElementGetType(elem)

            if elem_type not in (kIOHIDElementTypeInput_Misc, kIOHIDElementTypeInput_Axis):
                continue

            usage_page = _iokit.IOHIDElementGetUsagePage(elem)
            usage = _iokit.IOHIDElementGetUsage(elem)

            # Only accept GenericDesktop axis usages (X, Y, Z, Rx, Ry, Rz, etc.)
            if usage_page == kHIDPage_GenericDesktop and 0x30 <= usage <= 0x39:
                lmin = _iokit.IOHIDElementGetLogicalMin(elem)
                lmax = _iokit.IOHIDElementGetLogicalMax(elem)
                if lmax > lmin:
                    self._axis_elements.append((elem, lmin, lmax, usage))

        _cf.CFRelease(elements)

        # Sort by usage so axes are in a consistent order (X=0x30, Y=0x31, Z=0x32, Rz=0x35, ...)
        self._axis_elements.sort(key=lambda x: x[3])

        if self._axis_elements:
            log.info(f"Found joystick '{self._device_name}' "
                     f"(vid={self._vendor_id}, pid={self._product_id}) "
                     f"with {len(self._axis_elements)} axes")
            return True

        return False

    def _read_device_properties(self):
        """Read device name, vendor ID, product ID from IOKit properties."""
        if not self._device:
            return
        try:
            # Product name
            key = _cf_string("Product")
            prop = _iokit.IOHIDDeviceGetProperty(self._device, key)
            self._device_name = _read_cf_string(prop) if prop else ""

            # Vendor ID
            key = _cf_string("VendorID")
            prop = _iokit.IOHIDDeviceGetProperty(self._device, key)
            self._vendor_id = _read_cf_number(prop) if prop else 0

            # Product ID
            key = _cf_string("ProductID")
            prop = _iokit.IOHIDDeviceGetProperty(self._device, key)
            self._product_id = _read_cf_number(prop) if prop else 0
        except Exception as e:
            log.warning(f"Failed to read device properties: {e}")

    @property
    def device_name(self) -> str:
        return self._device_name or "Unknown Joystick"

    @property
    def vendor_id(self) -> int:
        return self._vendor_id

    @property
    def product_id(self) -> int:
        return self._product_id

    @property
    def device_key(self) -> str:
        return make_device_key(self._device_name, self._vendor_id, self._product_id)

    def read_axes(self) -> list:
        """Read all axis values, normalized to [-1, +1]. Returns empty list on failure."""
        if not self._device or not self._axis_elements:
            return []

        values = []
        for elem, lmin, lmax, usage in self._axis_elements:
            value_ref = IOHIDValueRef()
            ret = _iokit.IOHIDDeviceGetValue(self._device, elem, ctypes.byref(value_ref))
            
            # If read fails, assume device issue
            if ret != 0 or not value_ref:
                return []

            raw = _iokit.IOHIDValueGetIntegerValue(value_ref)
            # Normalize to [-1, +1]
            mid = (lmin + lmax) / 2.0
            half_range = (lmax - lmin) / 2.0
            if half_range > 0:
                normalized = (raw - mid) / half_range
                values.append(clamp(normalized))
            else:
                values.append(0.0)

        return values

    @property
    def connected(self) -> bool:
        return self._device is not None and len(self._axis_elements) > 0

    def try_reconnect(self) -> bool:
        """Try to find a device again (hot-plug)."""
        # Close and reopen the manager to force a fresh scan
        self.close()
        return self.open()

    def close(self):
        """Close the HID manager."""
        if self._manager and self._open:
            _iokit.IOHIDManagerClose(self._manager, kIOHIDOptionsTypeNone)
            _cf.CFRelease(self._manager)  # Release the manager ref
            self._manager = None
            self._open = False
        self._device = None
        self._axis_elements = []


# ═══════════════════════════════════════════════════════════════════
# Qt WORKER — emits JoystickState at ~60 FPS
# ═══════════════════════════════════════════════════════════════════

class JoystickWorker(QObject):
    """
    Polls joystick at ~60 FPS and emits processed JoystickState.

    Features:
    - Deadband (0.03)
    - Exponential smoothing (α ≈ 0.20)
    - Heading integration from yaw axis
    - Auto-reconnect every ~2 seconds when disconnected
    - Per-device calibration with persistent profiles
    """

    state_updated = pyqtSignal(object)       # JoystickState
    calibration_started = pyqtSignal()        # Entered calibration mode
    calibration_finished = pyqtSignal(object) # CalibrationProfile
    calibration_data = pyqtSignal(object)     # Live {mins, maxs, center} during cal
    new_device_detected = pyqtSignal(str)     # Device name (no saved profile)

    POLL_MS = 16           # ~60 FPS
    RECONNECT_MS = 2000    # Try reconnect every 2 seconds
    FAILURE_THRESHOLD = 5  # ~80ms of missed reads triggers disconnect

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hid = HIDJoystick()

        # Smoothed axes (EMA state)
        self._smooth = [0.0, 0.0, 0.0, 0.0]

        # Heading integration
        self._heading = 0.0
        self._last_time = time.monotonic()
        
        # Connections health
        self._consecutive_failures = 0

        # Calibration state
        self._cal_session = None    # Active CalibrationSession or None
        self._cal_profile = None    # Loaded CalibrationProfile or None
        self._calibrating = False

        # Timers
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(self.POLL_MS)
        self._poll_timer.timeout.connect(self._poll)

        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setInterval(self.RECONNECT_MS)
        self._reconnect_timer.timeout.connect(self._try_reconnect)

    def start(self):
        """Begin joystick polling."""
        log.info("JoystickWorker starting")
        if self._hid.open():
            log.info("Joystick found — polling at ~60 FPS")
            self._try_load_profile()
            self._consecutive_failures = 0
            self._poll_timer.start()
        else:
            log.info("No joystick found — waiting for connection")
            self._reconnect_timer.start()
            self.state_updated.emit(JoystickState())

    def stop(self):
        """Stop polling and close HID."""
        self._poll_timer.stop()
        self._reconnect_timer.stop()
        self._hid.close()
        log.info("JoystickWorker stopped")

    def _try_reconnect(self):
        """Attempt to find a joystick device."""
        if self._hid.try_reconnect():
            # Device found!
            log.info("Joystick connected!")
            self._reconnect_timer.stop()
            self._last_time = time.monotonic()
            self._try_load_profile()
            self._consecutive_failures = 0
            self._poll_timer.start()
        else:
            # Still nothing
            self.state_updated.emit(JoystickState())

    def _handle_disconnection(self):
        """Transition to disconnected state and start looking for reconnect."""
        if self._poll_timer.isActive():
            log.info("Joystick disconnected — switching to RECONNECT monitor")
            self._poll_timer.stop()
            self._hid.close() # Important: invalidate old device handle
            self.state_updated.emit(JoystickState(connected=False))
            self._reconnect_timer.start()

    def _try_load_profile(self):
        """Try to load a saved calibration profile for the current device."""
        key = self._hid.device_key
        profile = load_profile(key)
        if profile:
            self._cal_profile = profile
            log.info(f"Auto-loaded calibration for '{profile.device_name}'")
        else:
            self._cal_profile = None
            name = self._hid.device_name
            log.info(f"No calibration profile for '{name}' — recommend calibration")
            self.new_device_detected.emit(name)

    # ── Calibration API ─────────────────────────────────────────

    def start_calibration(self):
        """Enter calibration mode. Raw axes are tracked for min/max."""
        self._cal_session = CalibrationSession(n_logical_axes=4)
        self._calibrating = True
        log.info("Calibration started")
        self.calibration_started.emit()

    def reset_motion_detection(self):
        """Reset motion detection in the active calibration session."""
        if self._cal_session:
            self._cal_session.reset_detection()

    def record_center(self):
        """Record current stick positions as center (neutral)."""
        if self._cal_session and self._hid.connected:
            raw = self._hid.read_axes()
            if raw and len(raw) >= 4:
                self._cal_session.record_center(raw[:4])

    def finish_calibration(self, mapping: list[int] = None):
        """Finish calibration, save profile, and apply."""
        if not self._cal_session:
            return
        profile = self._cal_session.finish(
            self._hid.device_name,
            self._hid.vendor_id,
            self._hid.product_id,
            mapping=mapping,
        )
        save_profile(profile)
        self._cal_profile = profile
        self._cal_session = None
        self._calibrating = False
        log.info("Calibration finished and saved")
        self.calibration_finished.emit(profile)

    def cancel_calibration(self):
        """Cancel calibration without saving."""
        self._cal_session = None
        self._calibrating = False
        log.info("Calibration cancelled")

    def reset_calibration(self):
        """Delete saved calibration for current device."""
        if self._hid.connected:
            delete_profile(self._hid.device_key)
        self._cal_profile = None
        log.info("Calibration reset")

    @property
    def current_profile(self):
        return self._cal_profile

    @property
    def device_name(self):
        return self._hid.device_name if self._hid.connected else ""

    def _poll(self):
        """Read axes → calibrate → condition → integrate heading → emit state."""
        try:
            raw = self._hid.read_axes()

            # Watchdog / Failure detection
            if not raw or len(raw) < 4:
                self._consecutive_failures += 1
                if self._consecutive_failures >= self.FAILURE_THRESHOLD:
                    self._handle_disconnection()
                return

            # Keep alive
            self._consecutive_failures = 0

            now = time.monotonic()
            dt = now - self._last_time
            self._last_time = now

            # Pad raw if fewer than 4 axes, but keep all available up to 16
            while len(raw) < 4:
                raw.append(0.0)

            # For calibration/mapping, we want all available axes
            raw_full = raw

            # ── Calibration tracking (if active) ────────────────────
            if self._calibrating and self._cal_session:
                self._cal_session.update(raw_full)
                # Emit live calibration data for the overlay
                self.calibration_data.emit({
                    "mins": list(self._cal_session.raw_mins),
                    "maxs": list(self._cal_session.raw_maxs),
                    "center": list(self._cal_session.raw_center),
                    "raw": list(raw_full),
                    "deltas": self._cal_session.get_motion_deltas(),
                    "active_axis": self._cal_session.get_most_active_axis(),
                })

            # ── Apply calibration profile (if loaded) ───────────────
            if self._cal_profile and not self._calibrating:
                cal_4 = apply_calibration(raw_full, self._cal_profile)
            else:
                # Default fallback: use first 4 axes uncalibrated
                cal_4 = raw_full[:4]

            # Apply deadband
            conditioned = [apply_deadband(v) for v in cal_4]

            # Exponential smoothing
            alpha = SMOOTHING_ALPHA
            for i in range(4):
                self._smooth[i] += alpha * (conditioned[i] - self._smooth[i])

            # Clamp
            roll     = clamp(self._smooth[0])
            pitch    = clamp(self._smooth[1])
            throttle = clamp(self._smooth[2])
            yaw      = clamp(self._smooth[3])

            # Heading integration from yaw axis
            self._heading += yaw * YAW_RATE_DPS * dt
            self._heading %= 360.0

            state = JoystickState(
                roll=roll,
                pitch=pitch,
                throttle=throttle,
                yaw=yaw,
                heading=self._heading,
                raw_axes=list(raw_full),  # Use raw_full
                connected=True,
                device_name=self._hid.device_name,
                device_key=self._hid.device_key,
                has_calibration=self._cal_profile is not None,
                calibrating=self._calibrating,
            )

            self.state_updated.emit(state)

        except Exception as e:
            log.warning(f"Poll error: {e}")
            self._consecutive_failures += 1
            if self._consecutive_failures >= self.FAILURE_THRESHOLD:
                self._handle_disconnection()

    def reset_heading(self):
        """Reset heading to 0°."""
        self._heading = 0.0
