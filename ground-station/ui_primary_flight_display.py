"""
ui_primary_flight_display.py — Professional aviation-style Primary Flight Display

Renders: artificial horizon with sky/ground, pitch ladder (5° intervals),
bank angle arc with ticks, roll pointer, fixed aircraft symbol,
heading compass tape, and altitude tape.

Anti-flicker: text readouts (altitude box, heading box) are throttled
via FieldThrottle so they only redraw when the displayed string actually
changes. Graphical motion (horizon, pitch ladder, bank pointer, tape
scrolling) still updates every frame for smooth animation.

V/S indicator removed from altitude tape — displayed only in sidebar.
"""

import math
import time
from PyQt6.QtWidgets import QWidget
from PyQt6.QtCore import Qt, QPointF, QRectF, QTimer
from PyQt6.QtGui import (
    QPainter, QColor, QPen, QBrush, QPolygonF, QFont,
    QLinearGradient, QPainterPath, QFontMetrics, QRadialGradient,
)

from filters import FlightState
from display_config import FieldThrottle, THROTTLE_CONFIG


# ─── Color Palette ───────────────────────────────────────────────────
SKY_TOP       = QColor(0, 30, 80)
SKY_BOTTOM    = QColor(0, 100, 200)
GROUND_TOP    = QColor(100, 60, 10)
GROUND_BOTTOM = QColor(50, 25, 5)
HORIZON_LINE  = QColor(255, 255, 255)
PITCH_LINE    = QColor(255, 255, 255, 200)
PITCH_TEXT    = QColor(255, 255, 255, 220)
BANK_TICK     = QColor(255, 255, 255, 200)
AIRCRAFT_SYM  = QColor(255, 200, 0)
HEADING_BG    = QColor(0, 0, 0, 180)
HEADING_TEXT  = QColor(0, 255, 100)
ALT_TAPE_BG  = QColor(0, 0, 0, 160)
ALT_TEXT      = QColor(0, 255, 100)
BEZEL_COLOR   = QColor(30, 30, 40)
SPEED_TAPE_BG = QColor(0, 0, 0, 160)


# ─── Fonts ───────────────────────────────────────────────────────────
def _font(size: int, bold: bool = False):
    f = QFont("Menlo", size)
    if bold:
        f.setWeight(QFont.Weight.Bold)
    return f


# ─── Primary Flight Display Widget ──────────────────────────────────
class PrimaryFlightDisplay(QWidget):
    """Full-featured glass cockpit Primary Flight Display."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(500, 500)

        # Flight state
        self._state = FlightState()

        # Scaling
        self._px_per_deg = 6.0

        # ── Throttled text readouts ──
        # These cache the displayed text string and only update at
        # controlled rates, preventing flicker on fast data streams.
        cfg = THROTTLE_CONFIG
        interval, deadband = cfg.get("alt_readout", (0.1, 0.1))
        self._alt_throttle = FieldThrottle(interval, deadband)
        self._alt_display_text = "0.0m"

        interval, deadband = cfg.get("hdg_readout", (0.1, 0.5))
        self._hdg_throttle = FieldThrottle(interval, deadband)
        self._hdg_display_text = "000°"

    def update_state(self, state: FlightState):
        """Set new flight state and trigger repaint."""
        self._state = state

        # ── Update throttled text readouts ──
        alt_text = f"{state.altitude_smooth:.1f}m"
        if self._alt_throttle.should_update(alt_text, state.altitude_smooth):
            self._alt_display_text = alt_text

        hdg_text = f"{int(state.heading) % 360:03d}°"
        if self._hdg_throttle.should_update(hdg_text, state.heading):
            self._hdg_display_text = hdg_text

        self.update()

    # ─── Main paint ──────────────────────────────────────────────
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        w = self.width()
        h = self.height()
        cx = w / 2
        cy = h / 2

        pfd_size = min(w, h) - 20
        radius = pfd_size / 2

        # Fill background
        p.fillRect(self.rect(), QColor(13, 13, 26))

        # ── Attitude Indicator (clipped to circle) ──
        self._draw_attitude(p, cx, cy, radius)

        # ── Fixed Overlay (bezel, ticks, aircraft symbol) ──
        self._draw_bank_arc(p, cx, cy, radius)
        self._draw_aircraft_symbol(p, cx, cy, radius)

        # ── Heading Tape (bottom strip) ──
        self._draw_heading_tape(p, cx, cy, radius)

        # ── Altitude Tape (right strip) ──
        self._draw_altitude_tape(p, cx, cy, radius)

        # ── Speed Tape placeholder (left strip) ──
        self._draw_speed_tape_placeholder(p, cx, cy, radius)

        # ── Bezel Ring ──
        pen = QPen(BEZEL_COLOR, 5)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), radius, radius)

        p.end()

    # ─── Attitude (sky/ground + pitch ladder) ────────────────────
    def _draw_attitude(self, p: QPainter, cx, cy, radius):
        s = self._state
        p.save()

        clip = QPainterPath()
        clip.addEllipse(QPointF(cx, cy), radius, radius)
        p.setClipPath(clip)

        p.translate(cx, cy)
        p.rotate(-s.roll)
        pitch_offset = s.pitch * self._px_per_deg
        p.translate(0, pitch_offset)

        huge = 3000

        # Sky gradient
        sky_grad = QLinearGradient(0, -huge, 0, 0)
        sky_grad.setColorAt(0.0, SKY_TOP)
        sky_grad.setColorAt(1.0, SKY_BOTTOM)
        p.fillRect(QRectF(-huge, -huge, 2 * huge, huge), sky_grad)

        # Ground gradient
        gnd_grad = QLinearGradient(0, 0, 0, huge)
        gnd_grad.setColorAt(0.0, GROUND_TOP)
        gnd_grad.setColorAt(1.0, GROUND_BOTTOM)
        p.fillRect(QRectF(-huge, 0, 2 * huge, huge), gnd_grad)

        # Horizon line
        p.setPen(QPen(HORIZON_LINE, 2.5))
        p.drawLine(QPointF(-huge, 0), QPointF(huge, 0))

        # Pitch ladder
        self._draw_pitch_ladder(p)

        p.restore()

    def _draw_pitch_ladder(self, p: QPainter):
        font = _font(9, bold=True)
        p.setFont(font)
        fm = p.fontMetrics()

        for deg in range(-90, 91, 5):
            if deg == 0:
                continue

            y = -deg * self._px_per_deg
            is_major = (deg % 10 == 0)
            half_w = 50 if is_major else 25

            if abs(deg) >= 30 and is_major:
                half_w = 65

            p.setPen(QPen(PITCH_LINE, 2 if is_major else 1.2))
            p.drawLine(QPointF(-half_w, y), QPointF(half_w, y))

            tick_dir = 1 if deg > 0 else -1
            tick_len = 8 if is_major else 5
            p.drawLine(QPointF(-half_w, y), QPointF(-half_w, y + tick_dir * tick_len))
            p.drawLine(QPointF(half_w, y), QPointF(half_w, y + tick_dir * tick_len))

            if is_major:
                label = str(abs(deg))
                tw = fm.horizontalAdvance(label)
                th = fm.ascent()
                p.setPen(QPen(PITCH_TEXT, 1))
                p.drawText(QPointF(-half_w - tw - 8, y + th / 3), label)
                p.drawText(QPointF(half_w + 8, y + th / 3), label)

    # ─── Bank Angle Arc ──────────────────────────────────────────
    def _draw_bank_arc(self, p: QPainter, cx, cy, radius):
        s = self._state
        p.save()

        tick_angles = {10: 10, 20: 10, 30: 15, 45: 12, 60: 15}

        p.setPen(QPen(BANK_TICK, 2))
        for deg, tick_len in tick_angles.items():
            for sign in (-1, 1):
                angle = sign * deg
                rad = math.radians(angle - 90)
                x1 = cx + radius * math.cos(rad)
                y1 = cy + radius * math.sin(rad)
                x2 = cx + (radius - tick_len) * math.cos(rad)
                y2 = cy + (radius - tick_len) * math.sin(rad)
                p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        # Zero mark (top triangle — fixed)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255)))
        tri_h = 14
        tri_w = 10
        top_y = cy - radius
        zero_tri = QPolygonF([
            QPointF(cx, top_y + 2),
            QPointF(cx - tri_w / 2, top_y + 2 + tri_h),
            QPointF(cx + tri_w / 2, top_y + 2 + tri_h),
        ])
        p.drawPolygon(zero_tri)

        # Roll pointer (rotating triangle — follows roll)
        p.save()
        p.translate(cx, cy)
        p.rotate(-s.roll)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(AIRCRAFT_SYM))
        ptr_h = 14
        ptr_w = 10
        ptr_y = -radius + 2 + tri_h + 3
        roll_ptr = QPolygonF([
            QPointF(0, ptr_y),
            QPointF(-ptr_w / 2, ptr_y + ptr_h),
            QPointF(ptr_w / 2, ptr_y + ptr_h),
        ])
        p.drawPolygon(roll_ptr)

        p.restore()
        p.restore()

    # ─── Aircraft Symbol ─────────────────────────────────────────
    def _draw_aircraft_symbol(self, p: QPainter, cx, cy, radius):
        p.save()

        pen = QPen(AIRCRAFT_SYM, 3.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        wing_span = 55
        wing_drop = 12
        inner_gap = 8

        path = QPainterPath()
        path.moveTo(cx - wing_span, cy + wing_drop)
        path.lineTo(cx - wing_span, cy)
        path.lineTo(cx - inner_gap, cy)
        path.moveTo(cx + inner_gap, cy)
        path.lineTo(cx + wing_span, cy)
        path.lineTo(cx + wing_span, cy + wing_drop)

        p.drawPath(path)

        # Center dot
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(AIRCRAFT_SYM))
        p.drawEllipse(QPointF(cx, cy), 4, 4)

        p.restore()

    # ─── Heading Tape ────────────────────────────────────────────
    def _draw_heading_tape(self, p: QPainter, cx, cy, radius):
        s = self._state
        p.save()

        tape_w = radius * 1.3
        tape_h = 32
        tape_x = cx - tape_w / 2
        tape_y = cy + radius - tape_h - 8

        # Background
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(0, 0, 0, 180)))
        p.drawRoundedRect(QRectF(tape_x, tape_y, tape_w, tape_h), 4, 4)

        # Clip to tape
        p.setClipRect(QRectF(tape_x + 2, tape_y, tape_w - 4, tape_h))

        heading = s.heading
        px_per_hdg_deg = 3.0

        compass_labels = {0: 'N', 90: 'E', 180: 'S', 270: 'W'}

        font_major = _font(10, bold=True)
        font_minor = _font(8)
        p.setFont(font_minor)

        for hdg_deg in range(-10, 370 + 10):
            actual_deg = hdg_deg % 360
            diff = hdg_deg - heading
            if diff > 180:
                diff -= 360
            elif diff < -180:
                diff += 360

            px = cx + diff * px_per_hdg_deg

            if abs(px - cx) > tape_w / 2:
                continue

            is_major = (actual_deg % 30 == 0)
            is_minor = (actual_deg % 10 == 0)

            if is_major:
                p.setPen(QPen(QColor(255, 255, 255), 1.5))
                p.drawLine(QPointF(px, tape_y + tape_h),
                           QPointF(px, tape_y + tape_h - 10))

                label = compass_labels.get(actual_deg, str(actual_deg))
                p.setFont(font_major if actual_deg in compass_labels else font_minor)
                fm2 = p.fontMetrics()
                tw = fm2.horizontalAdvance(label)
                p.setPen(QPen(HEADING_TEXT, 1))
                p.drawText(QPointF(px - tw / 2, tape_y + tape_h - 14), label)

            elif is_minor:
                p.setPen(QPen(QColor(255, 255, 255, 150), 1))
                p.drawLine(QPointF(px, tape_y + tape_h),
                           QPointF(px, tape_y + tape_h - 6))

        # Center marker (triangle)
        p.setClipping(False)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(AIRCRAFT_SYM))
        tri = QPolygonF([
            QPointF(cx, tape_y),
            QPointF(cx - 5, tape_y - 6),
            QPointF(cx + 5, tape_y - 6),
        ])
        p.drawPolygon(tri)

        # ── Heading readout (THROTTLED — uses cached text) ──
        hdg_text = self._hdg_display_text
        p.setFont(_font(11, bold=True))
        fm3 = p.fontMetrics()
        htw = fm3.horizontalAdvance(hdg_text)

        box_w = htw + 12
        box_h = 20
        box_x = cx - box_w / 2
        box_y = tape_y - 6 - box_h - 2

        p.setPen(QPen(HEADING_TEXT, 1.5))
        p.setBrush(QBrush(QColor(0, 0, 0, 200)))
        p.drawRoundedRect(QRectF(box_x, box_y, box_w, box_h), 3, 3)
        p.drawText(QPointF(cx - htw / 2, box_y + box_h - 5), hdg_text)

        p.restore()

    # ─── Altitude Tape ───────────────────────────────────────────
    def _draw_altitude_tape(self, p: QPainter, cx, cy, radius):
        s = self._state
        p.save()

        tape_w = 68
        tape_h = radius * 1.4
        tape_x = cx + radius + 12
        tape_y = cy - tape_h / 2

        # Background
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(ALT_TAPE_BG))
        p.drawRoundedRect(QRectF(tape_x, tape_y, tape_w, tape_h), 5, 5)

        # Clip
        p.setClipRect(QRectF(tape_x, tape_y + 2, tape_w, tape_h - 4))

        # Tape scrolling uses raw smoothed altitude (smooth animation)
        alt_m = s.altitude_smooth
        px_per_m = 1.5
        font = _font(9)
        p.setFont(font)
        fm = p.fontMetrics()

        range_m = int(tape_h / px_per_m / 2) + 20

        for alt_val in range(int(alt_m) - range_m, int(alt_m) + range_m, 5):
            rounded = (alt_val // 5) * 5
            diff = rounded - alt_m
            py = cy - diff * px_per_m

            if py < tape_y or py > tape_y + tape_h:
                continue

            is_major = (rounded % 10 == 0)

            if is_major:
                p.setPen(QPen(QColor(255, 255, 255, 180), 1))
                p.drawLine(QPointF(tape_x, py), QPointF(tape_x + 8, py))
                label = f"{rounded}"
                p.setPen(QPen(ALT_TEXT, 1))
                p.drawText(QPointF(tape_x + 12, py + fm.ascent() / 3), label)
            else:
                p.setPen(QPen(QColor(255, 255, 255, 100), 0.5))
                p.drawLine(QPointF(tape_x, py), QPointF(tape_x + 5, py))

        # ── Center readout box (THROTTLED — uses cached text) ──
        p.setClipping(False)
        alt_text = self._alt_display_text
        p.setFont(_font(11, bold=True))
        fm2 = p.fontMetrics()
        atw = fm2.horizontalAdvance(alt_text)

        box_w = max(tape_w - 4, atw + 12)
        box_h = 22
        box_x = tape_x + 2
        box_y = cy - box_h / 2

        p.setPen(QPen(ALT_TEXT, 1.5))
        p.setBrush(QBrush(QColor(0, 0, 0, 220)))
        p.drawRoundedRect(QRectF(box_x, box_y, box_w, box_h), 3, 3)
        p.drawText(QPointF(box_x + (box_w - atw) / 2, box_y + box_h - 6),
                   alt_text)

        # NOTE: V/S indicator removed from here — shown only in sidebar

        p.restore()

    # ─── Speed Tape Placeholder ──────────────────────────────────
    def _draw_speed_tape_placeholder(self, p: QPainter, cx, cy, radius):
        p.save()

        tape_w = 68
        tape_h = radius * 1.4
        tape_x = cx - radius - 12 - tape_w
        tape_y = cy - tape_h / 2

        # Background
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(SPEED_TAPE_BG))
        p.drawRoundedRect(QRectF(tape_x, tape_y, tape_w, tape_h), 5, 5)

        # Placeholder Text
        p.setPen(QPen(QColor(255, 255, 255, 80), 1))
        p.setFont(_font(9))
        p.drawText(QRectF(tape_x, tape_y, tape_w, tape_h),
                   Qt.AlignmentFlag.AlignCenter, "SPD\n---\nN/A\n\nGPS:\nDISCONN")

        p.restore()
