"""
ui_attitude_3d.py — 3D Attitude Indicator with Smooth Procedural Airplane

Smooth tube fuselage, airfoil-profiled wings with minimum thickness,
solid-box control surfaces. All parts physically connected.
Interactive orbit/zoom camera, default tail-behind view.
"""
import sys, math
import numpy as np
from pathlib import Path
_vendor = str(Path(__file__).resolve().parent / ".vendor")
if _vendor not in sys.path:
    sys.path.insert(0, _vendor)

from OpenGL.GL import *
from OpenGL.GLU import *
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QPushButton
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtCore import Qt, QTimer, QPointF, QRectF
from PyQt6.QtGui import (QPainter, QColor, QPen, QBrush, QFont, QPolygonF, QFontMetrics)
from joystick_worker import JoystickState

# ═══════════════════════════════════════════════════════════════
# GEOMETRY HELPERS
# ═══════════════════════════════════════════════════════════════
def _merge(*meshes):
    v, n, c = [], [], []
    for mv, mn, mc in meshes:
        v.extend(mv); n.extend(mn); c.extend(mc)
    return v, n, c

def _quad(v0, v1, v2, v3, color):
    all_v, all_n, all_c = [], [], []
    for tri in [(v0,v1,v2), (v0,v2,v3)]:
        e1 = np.array(tri[1]) - np.array(tri[0])
        e2 = np.array(tri[2]) - np.array(tri[0])
        nn = np.cross(e1, e2)
        ln = np.linalg.norm(nn)
        nn = (nn / ln).tolist() if ln > 0 else [0,1,0]
        all_v.extend(tri); all_n.extend([nn]*3); all_c.extend([color]*3)
    return all_v, all_n, all_c

def _box(cx, cy, cz, sx, sy, sz, color):
    x0,x1 = cx-sx,cx+sx; y0,y1 = cy-sy,cy+sy; z0,z1 = cz-sz,cz+sz
    faces = [
        ([x0,y0,z1],[x1,y0,z1],[x1,y1,z1],[x0,y1,z1]),
        ([x1,y0,z0],[x0,y0,z0],[x0,y1,z0],[x1,y1,z0]),
        ([x0,y1,z1],[x1,y1,z1],[x1,y1,z0],[x0,y1,z0]),
        ([x0,y0,z0],[x1,y0,z0],[x1,y0,z1],[x0,y0,z1]),
        ([x1,y0,z1],[x1,y0,z0],[x1,y1,z0],[x1,y1,z1]),
        ([x0,y0,z0],[x0,y0,z1],[x0,y1,z1],[x0,y1,z0]),
    ]
    return _merge(*[_quad(*f, color) for f in faces])

def _tube(stations, n_seg=12, color=None):
    if color is None: color = [0.40,0.42,0.46]
    all_v,all_n,all_c = [],[],[]
    rings = []
    for z, rx, ry, cy in stations:
        ring = []
        for j in range(n_seg):
            t = 2*math.pi*j/n_seg
            ct,st = math.cos(t),math.sin(t)
            ring.append(([rx*ct, cy+ry*st, z], [ct,st,0.0]))
        rings.append(ring)
    for i in range(len(rings)-1):
        for j in range(n_seg):
            jn = (j+1)%n_seg
            p0,n0 = rings[i][j];   p1,n1 = rings[i][jn]
            p2,n2 = rings[i+1][j]; p3,n3 = rings[i+1][jn]
            all_v.extend([p0,p1,p3,p0,p3,p2])
            all_n.extend([n0,n1,n3,n0,n3,n2])
            all_c.extend([color]*6)
    z0,_,_,cy0 = stations[0]; cn=[0,cy0,z0]; nn=[0,0,-1]
    for j in range(n_seg):
        jn=(j+1)%n_seg
        all_v.extend([cn,rings[0][jn][0],rings[0][j][0]])
        all_n.extend([nn]*3); all_c.extend([color]*3)
    zL,_,_,cyL = stations[-1]; ct_=[0,cyL,zL]; nt=[0,0,1]
    for j in range(n_seg):
        jn=(j+1)%n_seg
        all_v.extend([ct_,rings[-1][j][0],rings[-1][jn][0]])
        all_n.extend([nt]*3); all_c.extend([color]*3)
    return all_v,all_n,all_c

def _wing_grid(corners, n_span=4, n_chord=4, thick_root=0.018, thick_tip=0.006,
               y_base=0.06, min_thick=0.005, color=None, color_btm=None):
    """
    Wing surface from planform quad with airfoil Y shaping + minimum thickness.
    corners: (tip_le, root_le, root_te, tip_te)
    All edges are closed (LE, TE, tip caps) so the wing is a solid volume.
    """
    if color is None: color = [0.48,0.52,0.57]
    if color_btm is None: color_btm = [c*0.82 for c in color]
    tip_le, root_le, root_te, tip_te = [np.array(c) for c in corners]
    all_v,all_n,all_c = [],[],[]

    grid_t, grid_b = [], []
    for si in range(n_span+1):
        s = si / n_span
        le = root_le*(1-s) + tip_le*s
        te = root_te*(1-s) + tip_te*s
        thick = thick_root*(1-s) + thick_tip*s
        row_t, row_b = [], []
        for ci in range(n_chord+1):
            f = ci / n_chord
            p = le*(1-f) + te*f
            # Airfoil thickness: parabolic + minimum base thickness
            yt = thick * 4*f*(1-f) + min_thick
            row_t.append([p[0], y_base+yt, p[2]])
            row_b.append([p[0], y_base-yt*0.35, p[2]])
        grid_t.append(row_t)
        grid_b.append(row_b)

    # Top surface quads
    for si in range(n_span):
        for ci in range(n_chord):
            q = _quad(grid_t[si][ci], grid_t[si][ci+1], grid_t[si+1][ci+1], grid_t[si+1][ci], color)
            all_v.extend(q[0]); all_n.extend(q[1]); all_c.extend(q[2])
    # Bottom surface quads (flipped winding)
    for si in range(n_span):
        for ci in range(n_chord):
            q = _quad(grid_b[si][ci], grid_b[si+1][ci], grid_b[si+1][ci+1], grid_b[si][ci+1], color_btm)
            all_v.extend(q[0]); all_n.extend(q[1]); all_c.extend(q[2])
    # Tip cap (close wing tip)
    for ci in range(n_chord):
        q = _quad(grid_t[-1][ci], grid_b[-1][ci], grid_b[-1][ci+1], grid_t[-1][ci+1], color)
        all_v.extend(q[0]); all_n.extend(q[1]); all_c.extend(q[2])
    # LE cap (close leading edge)
    for si in range(n_span):
        q = _quad(grid_t[si][0], grid_t[si+1][0], grid_b[si+1][0], grid_b[si][0], color)
        all_v.extend(q[0]); all_n.extend(q[1]); all_c.extend(q[2])
    # TE cap (close trailing edge — prevents paper-thin TE)
    for si in range(n_span):
        q = _quad(grid_t[si][-1], grid_b[si][-1], grid_b[si+1][-1], grid_t[si+1][-1], color)
        all_v.extend(q[0]); all_n.extend(q[1]); all_c.extend(q[2])
    return all_v, all_n, all_c

# ═══════════════════════════════════════════════════════════════
# PLANE GEOMETRY — all coords carefully aligned, no gaps
# ═══════════════════════════════════════════════════════════════
WY = 0.06

class PlaneGeometry:
    @staticmethod
    def build_fuselage():
        return _tube([
            (-0.70, 0.010,0.010, 0.02),
            (-0.60, 0.030,0.035, 0.02),
            (-0.45, 0.060,0.060, 0.01),
            (-0.20, 0.078,0.072, 0.00),
            ( 0.10, 0.078,0.072, 0.00),
            ( 0.40, 0.065,0.060, 0.01),
            ( 0.60, 0.045,0.045, 0.02),
            ( 0.75, 0.030,0.030, 0.03),
            ( 0.85, 0.018,0.018, 0.04),
        ], n_seg=12, color=[0.40,0.42,0.46])

    @staticmethod
    def build_main_wing():
        """Airfoil wings. Root at x=±0.02 overlaps deeply into fuselage."""
        left = _wing_grid(
            corners=([-1.0,WY,-0.20], [-0.02,WY,-0.15], [-0.02,WY,0.09], [-1.0,WY,0.07]),
            n_span=4, n_chord=4, thick_root=0.020, thick_tip=0.008, min_thick=0.005)
        right = _wing_grid(
            corners=([ 1.0,WY,-0.20], [ 0.02,WY,-0.15], [ 0.02,WY,0.09], [ 1.0,WY,0.07]),
            n_span=4, n_chord=4, thick_root=0.020, thick_tip=0.008, min_thick=0.005)
        return _merge(left, right)

    @staticmethod
    def build_left_aileron():
        """Solid 3D box aileron. Front face at z=0.07 = wing TE hinge."""
        return _box(-0.625, WY, 0.12, 0.375, 0.012, 0.050, [0.20,0.70,0.30])

    @staticmethod
    def build_right_aileron():
        return _box(0.625, WY, 0.12, 0.375, 0.012, 0.050, [0.20,0.70,0.30])

    @staticmethod
    def build_horizontal_stabilizer():
        """Airfoil h-stab. Root at x=±0.02 overlaps fuselage. TE at z=0.72."""
        y = 0.05
        left = _wing_grid(
            corners=([-0.40,y,0.60], [-0.02,y,0.57], [-0.02,y,0.72], [-0.40,y,0.72]),
            n_span=3, n_chord=3, thick_root=0.012, thick_tip=0.005, y_base=y,
            min_thick=0.004, color=[0.44,0.48,0.52])
        right = _wing_grid(
            corners=([ 0.40,y,0.60], [ 0.02,y,0.57], [ 0.02,y,0.72], [ 0.40,y,0.72]),
            n_span=3, n_chord=3, thick_root=0.012, thick_tip=0.005, y_base=y,
            min_thick=0.004, color=[0.44,0.48,0.52])
        return _merge(left, right)

    @staticmethod
    def build_elevator():
        """Solid 3D box elevator. Front face at z=0.72 = h-stab TE hinge."""
        return _box(0.0, 0.046, 0.77, 0.39, 0.010, 0.050, [0.80,0.50,0.10])

    @staticmethod
    def build_vertical_stabilizer():
        cy = (0.07+0.40)/2; sy = (0.40-0.07)/2
        cz = (0.55+0.75)/2; sz = (0.75-0.55)/2
        return _box(0.0, cy, cz, 0.015, sy, sz, [0.44,0.48,0.52])

    @staticmethod
    def build_rudder():
        cy = (0.07+0.40)/2; sy = (0.40-0.07)/2
        cz = (0.75+0.93)/2; sz = (0.93-0.75)/2
        return _box(0.0, cy, cz, 0.018, sy, sz, [0.90,0.22,0.22])

# ═══════════════════════════════════════════════════════════════
# DRAW
# ═══════════════════════════════════════════════════════════════
def _draw_mesh(verts, normals, colors):
    glBegin(GL_TRIANGLES)
    for v,n,c in zip(verts, normals, colors):
        glColor3f(*c); glNormal3f(*n); glVertex3f(*v)
    glEnd()

def _draw_edges(verts, color, width=1.5):
    glDisable(GL_LIGHTING); glLineWidth(width); glColor3f(*color)
    glBegin(GL_LINES)
    for i in range(0, len(verts), 3):
        for a,b in [(0,1),(1,2),(2,0)]:
            glVertex3f(*verts[i+a]); glVertex3f(*verts[i+b])
    glEnd()
    glEnable(GL_LIGHTING)

# ═══════════════════════════════════════════════════════════════
# 3D WIDGET with orbit camera
# ═══════════════════════════════════════════════════════════════
AILERON_MAX_DEG = 30.0
ELEVATOR_MAX_DEG = 25.0
RUDDER_MAX_DEG = 25.0
DEFAULT_AZ = 180.0; DEFAULT_EL = 20.0; DEFAULT_DIST = 3.0
CAM_MIN = 1.5; CAM_MAX = 8.0; CAM_TGT = (0.0,0.08,0.15)

class Attitude3DWidget(QOpenGLWidget):
    def __init__(self, parent=None, is_preview=False):
        super().__init__(parent)
        self._is_preview = is_preview
        if not self._is_preview:
            self.setMinimumSize(400,400)
        self._roll=0.0; self._pitch=0.0; self._yaw=0.0
        self._aileron=0.0; self._elevator=0.0; self._rudder=0.0
        self._t_roll=0.0; self._t_pitch=0.0; self._t_yaw=0.0
        self._t_aileron=0.0; self._t_elevator=0.0; self._t_rudder=0.0
        self._cam_az=0.0 if self._is_preview else DEFAULT_AZ; self._cam_el=DEFAULT_EL; self._cam_dist=DEFAULT_DIST
        self._cam_tgt=list(CAM_TGT)
        self._last_mp=None; self._mb=None; self._geo={}
        t=QTimer(self); t.setInterval(16); t.timeout.connect(self._on_tick); t.start()

    def _on_tick(self):
        f = 0.2
        self._roll += (self._t_roll - self._roll) * f
        self._pitch += (self._t_pitch - self._pitch) * f
        dy = (self._t_yaw - self._yaw) % 360
        if dy > 180: dy -= 360
        elif dy < -180: dy += 360
        self._yaw += dy * f
        self._aileron += (self._t_aileron - self._aileron) * f
        self._elevator += (self._t_elevator - self._elevator) * f
        self._rudder += (self._t_rudder - self._rudder) * f
        self.update()

    def set_targets(self, roll, pitch, yaw):
        self._t_roll = -roll
        self._t_pitch = pitch
        self._t_yaw = -yaw
        self._t_aileron = 0.0
        self._t_elevator = 0.0
        self._t_rudder = 0.0

    def update_from_joystick(self, s: JoystickState):
        self._t_roll=s.roll*60; self._t_pitch=-s.pitch*30; self._t_yaw=-s.heading
        self._t_aileron=s.roll; self._t_elevator=-s.pitch; self._t_rudder=s.yaw

    def mousePressEvent(self, e):
        if getattr(self, '_is_preview', False): return
        self._last_mp=e.position(); self._mb=e.button(); e.accept()
    def mouseReleaseEvent(self, e):
        if getattr(self, '_is_preview', False): return
        self._last_mp=None; self._mb=None; e.accept()
    def mouseMoveEvent(self, e):
        if getattr(self, '_is_preview', False): return
        if not self._last_mp: return
        p=e.position(); dx=p.x()-self._last_mp.x(); dy=p.y()-self._last_mp.y(); self._last_mp=p
        if self._mb==Qt.MouseButton.LeftButton:
            self._cam_az+=dx*0.4; self._cam_el=max(-85,min(85,self._cam_el+dy*0.4)); self.update()
        elif self._mb==Qt.MouseButton.RightButton:
            s=self._cam_dist*0.001; a=math.radians(self._cam_az)
            self._cam_tgt[0]-=dx*s*math.cos(a); self._cam_tgt[2]+=dx*s*math.sin(a)
            self._cam_tgt[1]+=dy*s; self.update()
        e.accept()
    def wheelEvent(self, e):
        if getattr(self, '_is_preview', False): return
        self._cam_dist*=1.0-e.angleDelta().y()*0.001
        self._cam_dist=max(CAM_MIN,min(CAM_MAX,self._cam_dist)); self.update(); e.accept()

    def _eye(self):
        a,e=math.radians(self._cam_az),math.radians(self._cam_el); ce=math.cos(e); t=self._cam_tgt
        return(t[0]+self._cam_dist*ce*math.sin(a), t[1]+self._cam_dist*math.sin(e),
               t[2]+self._cam_dist*ce*math.cos(a))

    def initializeGL(self):
        glClearColor(0.93,0.93,0.95,1.0)
        glEnable(GL_DEPTH_TEST); glDepthFunc(GL_LEQUAL)
        glDisable(GL_CULL_FACE)
        glEnable(GL_LIGHTING); glEnable(GL_LIGHT0)
        glEnable(GL_COLOR_MATERIAL); glColorMaterial(GL_FRONT_AND_BACK, GL_AMBIENT_AND_DIFFUSE)
        glEnable(GL_NORMALIZE)
        glEnable(GL_POLYGON_OFFSET_FILL); glPolygonOffset(1.0,1.0)
        glLightfv(GL_LIGHT0,GL_POSITION,[2,5,-3,0])
        glLightfv(GL_LIGHT0,GL_AMBIENT,[0.3,0.3,0.35,1])
        glLightfv(GL_LIGHT0,GL_DIFFUSE,[0.8,0.8,0.75,1])
        glEnable(GL_LIGHT1)
        glLightfv(GL_LIGHT1,GL_POSITION,[-1,-2,3,0])
        glLightfv(GL_LIGHT1,GL_AMBIENT,[0.15,0.15,0.18,1])
        glLightfv(GL_LIGHT1,GL_DIFFUSE,[0.35,0.35,0.40,1])
        G = PlaneGeometry
        for k,fn in [('fuse',G.build_fuselage),('wing',G.build_main_wing),
                      ('la',G.build_left_aileron),('ra',G.build_right_aileron),
                      ('hs',G.build_horizontal_stabilizer),('elev',G.build_elevator),
                      ('vs',G.build_vertical_stabilizer),('rud',G.build_rudder)]:
            self._geo[k] = fn()

    def resizeGL(self, w, h):
        glViewport(0,0,w,h); glMatrixMode(GL_PROJECTION); glLoadIdentity()
        gluPerspective(35,w/max(h,1),0.1,100); glMatrixMode(GL_MODELVIEW)
        if getattr(self, '_is_preview', False):
            radius = 0.90  # Tighter framing to zoom in and fill 70-85%
            fov_y_rad = math.radians(35)
            dist_y = radius / math.sin(fov_y_rad / 2)
            aspect = w / max(h, 1)
            tan_x_half = aspect * math.tan(fov_y_rad / 2)
            sin_x_half = tan_x_half / math.sqrt(1 + tan_x_half**2)
            dist_x = radius / sin_x_half if sin_x_half > 0.001 else dist_y
            self._cam_dist = max(dist_y, dist_x)

    def paintGL(self):
        glClear(GL_COLOR_BUFFER_BIT|GL_DEPTH_BUFFER_BIT)
        glMatrixMode(GL_MODELVIEW); glLoadIdentity()
        ex,ey,ez=self._eye(); tx,ty,tz=self._cam_tgt
        gluLookAt(ex,ey,ez,tx,ty,tz,0,1,0)
        glPushMatrix()
        glTranslatef(0,-0.05,0.1)
        glRotatef(self._yaw,0,1,0); glRotatef(self._pitch,1,0,0); glRotatef(self._roll,0,0,1)
        # Static parts
        for k in ('fuse','wing','hs','vs'): _draw_mesh(*self._geo[k])
        # Left aileron — hinge at z=0.07 (front face of box)
        d=self._aileron*AILERON_MAX_DEG
        glPushMatrix()
        glTranslatef(-0.625,WY,0.07); glRotatef(d,1,0,0); glTranslatef(0.625,-WY,-0.07)
        _draw_mesh(*self._geo['la']); _draw_edges(self._geo['la'][0],[0.1,0.4,0.15],1.2)
        glPopMatrix()
        # Right aileron
        glPushMatrix()
        glTranslatef(0.625,WY,0.07); glRotatef(-d,1,0,0); glTranslatef(-0.625,-WY,-0.07)
        _draw_mesh(*self._geo['ra']); _draw_edges(self._geo['ra'][0],[0.1,0.4,0.15],1.2)
        glPopMatrix()
        # Elevator — hinge at z=0.72 (front face of box)
        ed=self._elevator*ELEVATOR_MAX_DEG
        glPushMatrix()
        glTranslatef(0,0.046,0.72); glRotatef(ed,1,0,0); glTranslatef(0,-0.046,-0.72)
        _draw_mesh(*self._geo['elev']); _draw_edges(self._geo['elev'][0],[0.5,0.3,0.05],1.2)
        glPopMatrix()
        # Rudder — hinge at z=0.75
        rd=self._rudder*RUDDER_MAX_DEG
        glPushMatrix()
        glTranslatef(0,0.235,0.75); glRotatef(rd,0,1,0); glTranslatef(0,-0.235,-0.75)
        _draw_mesh(*self._geo['rud']); _draw_edges(self._geo['rud'][0],[0.55,0.1,0.1],1.2)
        glPopMatrix()
        glPopMatrix()

# ═══════════════════════════════════════════════════════════════
# HEADING COMPASS (2D)
# ═══════════════════════════════════════════════════════════════
class HeadingCompassWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent); self.setFixedHeight(60); self._hdg=0.0
    def set_heading(self, h): self._hdg=h%360; self.update()
    def set_rudder(self, r): pass
    def paintEvent(self, event):
        p=QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        w,h=self.width(),self.height(); cx=w/2
        p.fillRect(self.rect(),QColor(20,20,40))
        ty,th=8,h-16
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(QColor(0,0,0,180)))
        p.drawRoundedRect(QRectF(20,ty,w-40,th),4,4)
        p.setClipRect(QRectF(22,ty,w-44,th))
        hdg=self._hdg; ppd=3.0
        labs={0:'N',90:'E',180:'S',270:'W'}
        fm=QFont("Menlo",10); fm.setBold(True); fs=QFont("Menlo",8)
        for d in range(-10,371):
            ad=d%360; diff=d-hdg
            if diff>180: diff-=360
            elif diff<-180: diff+=360
            px=cx+diff*ppd
            if abs(px-cx)>w/2: continue
            if ad%30==0:
                p.setPen(QPen(QColor(255,255,255),1.5))
                p.drawLine(QPointF(px,ty+th),QPointF(px,ty+th-12))
                lbl=labs.get(ad,str(ad)); p.setFont(fm if ad in labs else fs)
                tw=p.fontMetrics().horizontalAdvance(lbl)
                clr=QColor(0,255,100) if ad in labs else QColor(200,200,200)
                p.setPen(QPen(clr,1)); p.drawText(QPointF(px-tw/2,ty+th-16),lbl)
            elif ad%10==0:
                p.setPen(QPen(QColor(255,255,255,100),1))
                p.drawLine(QPointF(px,ty+th),QPointF(px,ty+th-6))
        p.setClipping(False); p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(QColor(255,200,0)))
        p.drawPolygon(QPolygonF([QPointF(cx,ty+2),QPointF(cx-5,ty-4),QPointF(cx+5,ty-4)]))
        ht=f"{int(hdg)%360:03d}°"; p.setFont(QFont("Menlo",11,QFont.Weight.Bold))
        htw=p.fontMetrics().horizontalAdvance(ht)
        bw,bh=htw+12,18; bx,by=cx-bw/2,max(0,ty-4-bh-2)
        p.setPen(QPen(QColor(0,255,100),1.5)); p.setBrush(QBrush(QColor(0,0,0,220)))
        p.drawRoundedRect(QRectF(bx,by,bw,bh),3,3)
        p.drawText(QPointF(cx-htw/2,by+bh-4),ht); p.end()

# ═══════════════════════════════════════════════════════════════
# COMPOSITE WIDGET
# ═══════════════════════════════════════════════════════════════
class AttitudeDisplayWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lo=QVBoxLayout(self); lo.setContentsMargins(8,8,8,8); lo.setSpacing(4)
        self._card=QFrame(self)
        self._card.setStyleSheet("QFrame{background-color:rgba(235,235,240,255);"
            "border:1px solid rgba(0,255,100,30);border-radius:12px;}")
        cl=QVBoxLayout(self._card); cl.setContentsMargins(2,2,2,2); cl.setSpacing(0)
        self._gl=Attitude3DWidget(self._card); cl.addWidget(self._gl,stretch=1)
        lo.addWidget(self._card,stretch=1)
        self._compass=HeadingCompassWidget(self); lo.addWidget(self._compass)
        self._conn=QLabel("Connect joystick or use A/D W/S Q/E keys",self)
        self._conn.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._conn.setStyleSheet("QLabel{color:#66ffaa;font-family:'Menlo',monospace;"
            "font-size:13px;font-weight:bold;background-color:rgba(13,13,26,200);"
            "border:1px solid rgba(0,255,100,40);border-radius:8px;padding:12px 28px;}")
        self._conn.setVisible(True)
        self._ever_received_input = False
    def update_state(self, s: JoystickState):
        is_keyboard = (s.device_name == "Keyboard")
        if is_keyboard:
            # Once keyboard sends any motion, hide overlay permanently
            # (user already sees KEYBOARD CONTROLS panel in sidebar)
            if not self._ever_received_input:
                any_motion = (abs(s.roll) > 0.01 or abs(s.pitch) > 0.01 or abs(s.yaw) > 0.01)
                if any_motion:
                    self._ever_received_input = True
                    self._conn.setVisible(False)
        else:
            # Joystick path: show overlay only when disconnected
            if s.connected:
                self._ever_received_input = True
            self._conn.setVisible(not s.connected)
        self._gl.update_from_joystick(s)
        self._compass.set_heading(s.heading)
    def _position_overlay(self):
        ow,oh=480,60
        cx=self._card.x()+self._card.width()//2-ow//2
        cy=self._card.y()+self._card.height()//2-oh//2
        self._conn.setGeometry(cx,cy,ow,oh); self._conn.raise_()
    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._conn.isVisible():
            self._position_overlay()
    def showEvent(self, e):
        super().showEvent(e)
        if self._conn.isVisible():
            self._position_overlay()


# ═══════════════════════════════════════════════════════════════
# PLANE PREVIEW WIDGET
# ═══════════════════════════════════════════════════════════════
from filters import FlightState

class PlanePreviewWidget(QFrame):
    """3D Plane Preview for the Flight tab."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("QFrame { background-color: rgba(20, 20, 40, 220); border: 1px solid rgba(0, 255, 100, 40); border-radius: 8px; }")
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 6, 20, 6)
        layout.setSpacing(2)
        
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        
        title = QLabel("── 3D PREVIEW ──")
        title.setStyleSheet("color: #66ffaa; font-family: 'Menlo', monospace; font-size: 11px; font-weight: bold; border: none; background: transparent;")
        
        self.reset_btn = QPushButton("Reset")
        self.reset_btn.setStyleSheet(
            "QPushButton {\n"
            "    background-color: #1a1a30; color: #66bbff; font-family: 'Menlo', monospace; font-size: 9px; font-weight: bold;\n"
            "    border: 1px solid #3366aa; border-radius: 4px; padding: 2px 8px;\n"
            "}\n"
            "QPushButton:hover { background-color: #252540; }"
        )
        self.reset_btn.clicked.connect(self.reset_attitude)
        
        top_bar.addWidget(title)
        top_bar.addStretch()
        top_bar.addWidget(self.reset_btn)
        
        layout.addLayout(top_bar)
        
        # 3D View area
        view_container = QWidget()
        view_container.setStyleSheet("background: transparent; border: none;")
        view_layout = QVBoxLayout(view_container)
        view_layout.setContentsMargins(0, 0, 0, 0)
        
        self.gl_widget = Attitude3DWidget(self, is_preview=True)
        self.gl_widget.setStyleSheet("border: none;")
        self.gl_widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        view_layout.addWidget(self.gl_widget, stretch=1)
        
        layout.addWidget(view_container, stretch=1)
        
        # N/A Overlay
        self.na_label = QLabel("IMU: N/A", self.gl_widget)
        self.na_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.na_label.setStyleSheet("QLabel{color:#ff4444;font-family:'Menlo',monospace;font-size:12px;font-weight:bold;background-color:rgba(13,13,26,200);border:1px solid rgba(255,68,68,40);border-radius:6px;padding:6px 16px;}")
        
        self._offset_roll = 0.0
        self._offset_pitch = 0.0
        self._offset_yaw = 0.0
        self._current_raw_roll = 0.0
        self._current_raw_pitch = 0.0
        self._current_raw_yaw = 0.0
        self._face_forward = True  # first reading becomes straight ahead
        
    def resizeEvent(self, e):
        super().resizeEvent(e)
        ow, oh = 100, 30
        cx = self.gl_widget.width() // 2 - ow // 2
        cy = self.gl_widget.height() // 2 - oh // 2
        self.na_label.setGeometry(cx, cy, ow, oh)

    def reset_attitude(self):
        self._offset_roll = self._current_raw_roll
        self._offset_pitch = self._current_raw_pitch
        self._offset_yaw = self._current_raw_yaw
        
        # Feedback animation
        original_text = self.reset_btn.text()
        self.reset_btn.setText("LEVEL SET")
        self.reset_btn.setStyleSheet(
            "QPushButton {\n"
            "    background-color: #254025; color: #88ffaa; font-family: 'Menlo', monospace; font-size: 9px; font-weight: bold;\n"
            "    border: 1px solid #44aa66; border-radius: 4px; padding: 2px 8px;\n"
            "}"
        )
        QTimer.singleShot(800, lambda: [
            self.reset_btn.setText("Reset"),
            self.reset_btn.setStyleSheet(
                "QPushButton {\n"
                "    background-color: #1a1a30; color: #66bbff; font-family: 'Menlo', monospace; font-size: 9px; font-weight: bold;\n"
                "    border: 1px solid #3366aa; border-radius: 4px; padding: 2px 8px;\n"
                "}\n"
                "QPushButton:hover { background-color: #252540; }"
            )
        ])

    def update_state(self, state: FlightState, status: str):
        is_connected = "Connected" in status and "Dis" not in status
        self.na_label.setVisible(not is_connected)
        if not is_connected:
            self._face_forward = True
        
        if is_connected:
            self._current_raw_roll = state.roll
            self._current_raw_pitch = state.pitch
            self._current_raw_yaw = state.heading
            if self._face_forward and state.loop_hz > 0:
                self._offset_yaw = state.heading
                self._face_forward = False
            r = state.roll - self._offset_roll
            p = state.pitch - self._offset_pitch
            h = state.heading - self._offset_yaw
            self.gl_widget.set_targets(r, p, h)
