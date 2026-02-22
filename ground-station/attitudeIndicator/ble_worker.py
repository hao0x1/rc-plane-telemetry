"""
ble_worker.py — BLE connection to ESP32 with 12-field CSV parsing.

Features:
- Auto-connect on launch
- Manual disconnect (stays off until user presses Connect)
- Manual reconnect via button
- Clean shutdown with proper BLE cleanup
- Diagnostic logging for scan/connect/disconnect
- MAC address caching for faster reconnect
"""

import asyncio
import logging
from bleak import BleakClient, BleakScanner
from PyQt6.QtCore import QObject, pyqtSignal

from sensor_parser import parse_line
from filters import FlightDataProcessor, FlightState

# BLE UUIDs
SERVICE_UUID = "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
CHARACTERISTIC_UUID_TX = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"
DEVICE_NAME = "ESP32_Attitude"

log = logging.getLogger("BLE")


class BLEWorker(QObject):
    """BLE worker with manual connect/disconnect control."""

    # Signals
    flight_state_received = pyqtSignal(object)  # FlightState
    status_changed = pyqtSignal(str)
    connection_state_changed = pyqtSignal(bool)  # True=connected, False=disconnected

    def __init__(self):
        super().__init__()
        self.processor = FlightDataProcessor()
        self._buffer = ""

        # ── Connection state (single source of truth) ──
        self._client: BleakClient = None
        self._connected = False
        self._running = False
        self._manual_disconnect = False
        self._run_task: asyncio.Task = None
        self._cached_address: str = None  # MAC address from last successful connection

    # ══════════════════════════════════════════════════════════════
    # Public API
    # ══════════════════════════════════════════════════════════════

    async def start(self):
        """Start auto-connect loop (called on app launch)."""
        self._manual_disconnect = False
        self._running = True
        self._run_task = asyncio.ensure_future(self._run_loop())

    async def connect(self):
        """Manual reconnect — clears manual disconnect flag and starts scan."""
        if self._connected:
            return
        log.info("Manual connect requested")
        self._manual_disconnect = False
        self._running = True
        # Cancel any lingering task
        await self._cancel_run_task()
        self._run_task = asyncio.ensure_future(self._run_loop())

    async def disconnect(self):
        """Manual disconnect — stays off until user presses Connect."""
        log.info("Manual disconnect requested")
        self._manual_disconnect = True
        self._running = False
        # Cancel the run loop first so it doesn't fight us
        await self._cancel_run_task()
        # Now cleanly disconnect
        await self._disconnect_client()
        self._set_connected(False)
        self.status_changed.emit("Disconnected")
        log.info("Manual disconnect complete")

    async def shutdown(self):
        """Clean shutdown — disconnect BLE, cancel tasks, cleanup."""
        log.info("Shutdown requested")
        self._running = False
        self._manual_disconnect = True
        await self._cancel_run_task()
        await self._disconnect_client()
        self._set_connected(False)
        self.status_changed.emit("Stopped")
        log.info("Shutdown complete")

    @property
    def is_connected(self) -> bool:
        return self._connected

    # ══════════════════════════════════════════════════════════════
    # Internal
    # ══════════════════════════════════════════════════════════════

    def _set_connected(self, state: bool):
        """Single source of truth for connection state → emits signal."""
        if state != self._connected:
            self._connected = state
            log.info(f"Connection state → {'CONNECTED' if state else 'DISCONNECTED'}")
            self.connection_state_changed.emit(state)

    async def _cancel_run_task(self):
        """Cancel the run loop task if it exists."""
        if self._run_task and not self._run_task.done():
            self._run_task.cancel()
            try:
                await self._run_task
            except (asyncio.CancelledError, Exception):
                pass
        self._run_task = None

    async def _disconnect_client(self):
        """
        Safely disconnect BLE client (called ONCE, no double-disconnect).
        Does NOT use 'async with' — manages lifecycle manually.
        """
        client = self._client
        self._client = None
        self._buffer = ""

        if client is None:
            return

        try:
            if client.is_connected:
                log.info("Stopping notifications...")
                try:
                    await client.stop_notify(CHARACTERISTIC_UUID_TX)
                except Exception as e:
                    log.warning(f"stop_notify error (non-fatal): {e}")

                log.info("Disconnecting BLE client...")
                await client.disconnect()
                log.info("BLE client disconnected")
            else:
                log.info("Client already disconnected")
        except Exception as e:
            log.warning(f"Disconnect error (non-fatal): {e}")

    async def _find_esp32(self, timeout: float = 6.0):
        """
        Scan for the ESP32 device.
        Strategy:
          1. Try cached MAC address first (fastest)
          2. Scan by name
          3. Scan by name OR service UUID filter
        Logs all discovered devices for diagnostics.
        """
        # ── Strategy 1: Try cached address ──
        if self._cached_address:
            log.info(f"Trying cached address: {self._cached_address}")
            try:
                device = await BleakScanner.find_device_by_address(
                    self._cached_address, timeout=3.0
                )
                if device:
                    log.info(f"✓ Found via cached address: {device.name} ({device.address})")
                    return device
                else:
                    log.info("✗ Cached address not found, falling back to scan")
            except Exception as e:
                log.warning(f"Cached address lookup failed: {e}")

        # ── Strategy 2: Full scan by name ──
        log.info(f"Scanning for '{DEVICE_NAME}' (timeout={timeout}s)...")
        try:
            devices = await BleakScanner.discover(timeout=timeout)
            log.info(f"Discovered {len(devices)} device(s):")
            matched = None
            for d in devices:
                rssi = getattr(d, 'rssi', '?')
                marker = ""
                if d.name == DEVICE_NAME:
                    marker = " ◄ MATCH"
                    if matched is None:
                        matched = d
                log.info(f"  {d.name or '(unnamed)':<25} {d.address}  RSSI={rssi}{marker}")
            if matched:
                return matched
        except Exception as e:
            log.warning(f"BleakScanner.discover failed: {e}")

        # ── Strategy 3: Filter by name OR service UUID ──
        log.info("Trying filter scan (name OR service UUID)...")
        try:
            device = await BleakScanner.find_device_by_filter(
                lambda d, ad: (ad and (
                    (ad.local_name == DEVICE_NAME) or
                    (d.name == DEVICE_NAME) or
                    (ad.service_uuids and SERVICE_UUID.lower()
                     in [u.lower() for u in ad.service_uuids])
                )),
                timeout=timeout
            )
            if device:
                log.info(f"✓ Found via filter: {device.name} ({device.address})")
            else:
                log.info("✗ Filter scan found nothing")
            return device
        except Exception as e:
            log.warning(f"Filter scan failed: {e}")
            return None

    async def _run_loop(self):
        """
        Main BLE connection loop.
        - Does NOT use 'async with BleakClient' (avoids double-disconnect)
        - Manages client lifecycle manually
        - Respects _manual_disconnect flag
        """
        while self._running and not self._manual_disconnect:
            try:
                self.status_changed.emit("Scanning...")
                device = await self._find_esp32(timeout=6.0)

                if not device:
                    self.status_changed.emit("Device not found")
                    self._set_connected(False)
                    for _ in range(3):
                        if not self._running or self._manual_disconnect:
                            break
                        await asyncio.sleep(0.5)
                    continue

                if not self._running or self._manual_disconnect:
                    break

                self.status_changed.emit(f"Connecting...")

                # ── Manual client lifecycle (no 'async with') ──
                client = BleakClient(device.address)
                try:
                    await client.connect()
                except Exception as e:
                    log.error(f"Connect failed: {e}")
                    self.status_changed.emit(f"Connect failed")
                    await asyncio.sleep(2)
                    continue

                self._client = client
                self._cached_address = device.address
                self.status_changed.emit("Connected")
                self._set_connected(True)
                log.info(f"Connected to {device.name} ({device.address})")

                try:
                    await client.start_notify(
                        CHARACTERISTIC_UUID_TX,
                        self._notification_handler,
                    )

                    # Data loop — poll connection + flags
                    while (client.is_connected
                           and self._running
                           and not self._manual_disconnect):
                        await asyncio.sleep(0.5)

                finally:
                    # Only disconnect if WE still own this client
                    if self._client is client:
                        self._client = None
                        try:
                            if client.is_connected:
                                await client.stop_notify(CHARACTERISTIC_UUID_TX)
                        except Exception:
                            pass
                        try:
                            if client.is_connected:
                                await client.disconnect()
                        except Exception:
                            pass

                self._set_connected(False)

                if self._manual_disconnect:
                    self.status_changed.emit("Disconnected")
                    break
                else:
                    log.info("Connection lost, will reconnect...")
                    self.status_changed.emit("Connection lost, reconnecting...")
                    await asyncio.sleep(1.0)

            except asyncio.CancelledError:
                log.info("Run loop cancelled")
                break
            except Exception as e:
                log.error(f"BLE error: {e}")
                self.status_changed.emit(f"Error: {str(e)[:30]}")
                self._set_connected(False)
                if self._manual_disconnect:
                    break
                await asyncio.sleep(2)

    def _notification_handler(self, sender, data):
        """Handle incoming BLE notification (may contain partial lines)."""
        try:
            text = data.decode('utf-8')
            self._buffer += text

            while '\n' in self._buffer:
                line, self._buffer = self._buffer.split('\n', 1)
                line = line.strip()
                if not line:
                    continue
                self._process_line(line)

            if self._buffer.count(',') >= 16:
                line = self._buffer.strip()
                self._buffer = ""
                if line:
                    self._process_line(line)

        except Exception as e:
            log.error(f"Notification handler error: {e}")

    def _process_line(self, line: str):
        """Parse a CSV line and emit FlightState."""
        sensor_data = parse_line(line)
        if sensor_data is None:
            return
        flight_state = self.processor.update(sensor_data)
        self.flight_state_received.emit(flight_state)
