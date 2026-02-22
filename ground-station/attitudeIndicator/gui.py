from PyQt6.QtWidgets import QWidget, QVBoxLayout, QLabel
from PyQt6.QtCore import Qt, QPointF, QRectF
from PyQt6.QtGui import QPainter, QColor, QPen, QBrush, QPolygonF, QFont

class AttitudeIndicatorWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.roll = 0.0
        self.pitch = 0.0
        self.setMinimumSize(400, 400)
        
        # Colors
        self.sky_color = QColor(0, 150, 255)      # Light Blue
        self.ground_color = QColor(139, 69, 19)   # Saddle Brown
        self.line_color = QColor(255, 255, 255)   # White
        self.overlay_color = QColor(255, 255, 0)  # Yellow for pointer
        self.bezel_color = QColor(50, 50, 50)     # Dark Gray

        # Scaling
        self.px_per_deg = 4.0 

    def set_attitude(self, roll, pitch):
        self.roll = roll
        self.pitch = pitch
        self.update() # Trigger repaint

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        width = self.width()
        height = self.height()
        center_x = width / 2
        center_y = height / 2
        radius = min(width, height) / 2 - 20

        # --- Layer 1: Moving Horizon (Sky/Ground + Pitch Ladder) ---
        painter.save()
        
        # Clip to circle
        from PyQt6.QtGui import QPainterPath
        clip_path = QPainterPath()
        clip_path.addEllipse(QPointF(center_x, center_y), radius, radius)
        painter.setClipPath(clip_path)

        # Transform: Rotate by -roll, Translate by -pitch
        painter.translate(center_x, center_y)
        painter.rotate(-self.roll)
        painter.translate(0, self.pitch * self.px_per_deg)

        # Draw Sky (Huge rect above) and Ground (Huge rect below)
        # We need them large enough to cover rotation and pitch travel
        huge_size = 2000 
        
        # Sky
        painter.fillRect(QRectF(-huge_size, -huge_size, 2*huge_size, huge_size), self.sky_color)
        
        # Ground
        painter.fillRect(QRectF(-huge_size, 0, 2*huge_size, huge_size), self.ground_color)
        
        # Horizon Line
        painter.setPen(QPen(self.line_color, 2))
        painter.drawLine(QPointF(-huge_size, 0), QPointF(huge_size, 0))

        # Pitch Ladder
        self.draw_pitch_ladder(painter)

        painter.restore() # Unclip, untransform

        # --- Layer 2: Fixed Overlay ---
        self.draw_overlay(painter, center_x, center_y, radius)

    def draw_pitch_ladder(self, painter):
        painter.setPen(QPen(self.line_color, 2))
        font = QFont("Arial", 10, QFont.Weight.Bold)
        painter.setFont(font)
        
        # Draw lines every 10 degrees, +/- 90
        for i in range(-90, 91, 10):
            if i == 0: continue # Horizon line already drawn

            y = -i * self.px_per_deg
            
            # Width of ladder lines based on angle magnitude (standard style)
            # 10, 20 long, 5 short etc. Let's keep it simple as per screenshot.
            w = 40 
            if i % 30 == 0: w = 60
            
            painter.drawLine(QPointF(-w, y), QPointF(w, y))
            
            # Text
            text = str(abs(i))
            fm = painter.fontMetrics()
            tw = fm.horizontalAdvance(text)
            th = fm.height()
            
            # Left number
            painter.drawText(QPointF(-w - tw - 5, y + th/3), text)
            # Right number
            painter.drawText(QPointF(w + 5, y + th/3), text)

    def draw_overlay(self, painter, cx, cy, r):
        # Draw Bezel Ring
        painter.setPen(QPen(self.bezel_color, 4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(cx, cy), r, r)

        # Top Triangle (Yellow)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.overlay_color)
        
        tri_h = 15
        tri_w = 12
        triangle = QPolygonF([
            QPointF(cx, cy - r + 5),
            QPointF(cx - tri_w/2, cy - r + 5 + tri_h),
            QPointF(cx + tri_w/2, cy - r + 5 + tri_h)
        ])
        painter.drawPolygon(triangle)

        # Aircraft Symbol (Center)
        # Orange/Yellow fixed wings
        painter.setPen(QPen(self.overlay_color, 3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        
        # Wings
        painter.drawLine(QPointF(cx - 40, cy), QPointF(cx - 10, cy)) # Left wing
        painter.drawLine(QPointF(cx + 10, cy), QPointF(cx + 40, cy)) # Right wing
        # Dot
        painter.setBrush(self.overlay_color)
        painter.drawEllipse(QPointF(cx, cy), 3, 3)
        
        # Bank Scale (Arc ticks at top)
        painter.setPen(QPen(self.line_color, 2))
        for angle in [-60, -45, -30, -20, -10, 10, 20, 30, 45, 60]:
            import math
            rad = math.radians(angle - 90) # -90 because 0 is right (3 o'clock)
            # Start point on ring
            p1_x = cx + r * math.cos(rad)
            p1_y = cy + r * math.sin(rad)
            # End point inward
            len_tick = 10
            if abs(angle) in [30, 60]: len_tick = 15
            p2_x = cx + (r - len_tick) * math.cos(rad)
            p2_y = cy + (r - len_tick) * math.sin(rad)
            
            painter.drawLine(QPointF(p1_x, p1_y), QPointF(p2_x, p2_y))

