"""
demo.py: moves the display without the plane (python main.py --demo)

Sends the same text lines as the ESP32: straight and level, a right turn,
a left turn, then level again, while climbing to 30 m and coming back down.
"""

import math
import time

from PyQt6.QtCore import QTimer

RATE_HZ = 40
LEVEL_S = 2.0    # straight and level before the turns
TURNS_S = 10.0   # one right turn and one left turn


def demo_line(t: float) -> str:
    """One line in the ESP32 format for time t (seconds)."""
    s = max(0.0, t % (LEVEL_S + TURNS_S) - LEVEL_S)
    w = 2 * math.pi / TURNS_S
    ease = min(1.0, s, TURNS_S - s)

    roll = 35 * math.sin(w * s)
    heading = 25 * (1 - math.cos(w * s))
    pitch = 10 * math.sin(w * s) * ease
    turn_rate = -25 * w * math.sin(w * s)  # deg/s, the sensor counts a right turn as negative
    altitude_m = 15 * (1 - math.cos(w * s))
    pressure = 101325 * (1 - altitude_m / 44330) ** 5.255

    # The firmware sends pitch in the roll field, and roll in the pitch field
    # with a right bank as negative.
    return (f"{heading % 360:.2f},{pitch:.2f},{-roll:.2f},0,0,{turn_rate:.3f},0,0,0,"
            f"{pressure:.0f},2900,{altitude_m * 100:.0f},3,3,3,3,{1000 // RATE_HZ}")


def start_demo(worker):
    """Feed demo lines to the BLE worker instead of connecting."""
    worker.processor.source = "DEMO"
    worker.processor.trim_roll = 0.0
    worker.processor.trim_pitch = 0.0
    worker._set_connected(True)
    worker.status_changed.emit("Connected")

    start = time.monotonic()
    timer = QTimer(worker)
    timer.timeout.connect(lambda: worker._process_line(demo_line(time.monotonic() - start)))
    timer.start(1000 // RATE_HZ)
