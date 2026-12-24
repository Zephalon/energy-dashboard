"""Regenerates the `house` macro in app/templates/_macros.html from a small 3D model.

Model axes: x along the facade, y into the depth, z up, in metres (estimated from photos).
Axonometric projection; shapes are emitted back to front, filled ones hide what lies behind them.

Usage: python tools/house_svg.py
"""
import math
import re
import sys
from pathlib import Path

MACROS = Path(__file__).resolve().parent.parent / "app" / "templates" / "_macros.html"

AZ, EL = math.radians(-25), math.radians(32)  # view direction: rotation around z, tilt from above
W, H = 360, 270  # view box
BOX = (40, 16, 350, 264)  # area the scene is fitted into

def proj(p):
    x, y, z = p
    sx = x * math.cos(AZ) + y * math.sin(AZ)
    d = -x * math.sin(AZ) + y * math.cos(AZ)
    return (sx, -(z * math.cos(EL) + d * math.sin(EL)))

groups = []  # (class, [(points3d, closed)])
def group(cls): groups.append((cls, [])); return groups[-1][1]
def poly(g, pts, closed=True): g.append((pts, closed))
def rect_y(g, y, x0, x1, z0, z1): poly(g, [(x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)])
def rect_x(g, x, y0, y1, z0, z1): poly(g, [(x, y0, z0), (x, y1, z0), (x, y1, z1), (x, y0, z1)])
def line(g, a, b): poly(g, [a, b], False)

def gable_house(g, x0, x1, y0, y1, zb, wall, rise):
    """Visible faces of a gable-roofed box: left gable, front wall, front roof. Returns roof(x, t) -> point."""
    ym, ze = (y0 + y1) / 2, zb + wall
    poly(g, [(x0, y0, zb), (x0, y0, ze), (x0, ym, ze + rise), (x0, y1, ze), (x0, y1, zb)])
    rect_y(g, y0, x0, x1, zb, ze)
    roof = lambda x, t: (x, y0 + (ym - y0) * t, ze + rise * t)
    poly(g, [roof(x0, 0), roof(x1, 0), roof(x1, 1), roof(x0, 1)])
    return roof

def pv(g, roof, x0, x1, t0, t1, rows, cols):
    poly(g, [roof(x0, t0), roof(x1, t0), roof(x1, t1), roof(x0, t1)])
    for r in range(1, rows):
        t = t0 + (t1 - t0) * r / rows; line(g, roof(x0, t), roof(x1, t))
    for c in range(1, cols):
        x = x0 + (x1 - x0) * c / cols; line(g, roof(x, t0), roof(x, t1))

# ---- House on the terrace (z = 0) ----
WALL, RISE, DEPTH = 5.5, 5.0, 9.0
body = group("house-line house-solid")
roof = gable_house(body, 0, 12, 0, DEPTH, 0, WALL, RISE)
back = lambda z: (z - WALL) / RISE * DEPTH / 2  # y where a dormer at height z meets the roof

win = group("house-line house-thin")
for x in (1.3, 9.1): rect_y(win, 0, x, x + 1.6, 3.3, 4.8)          # upper floor
rect_y(win, 0, 4.9, 7.1, 3.0, 5.0); line(win, (6, 0, 3.0), (6, 0, 5.0))  # balcony door
rect_y(win, 0, 1.5, 2.6, 0, 2.1)                                     # entrance
for x in (5.0, 6.3): rect_y(win, 0, x, x + 0.9, 0.9, 2.1)            # ground floor
rect_x(win, 0, 3.9, 5.1, 1.0, 2.2); rect_x(win, 0, 4.1, 4.9, 6.2, 7.6)  # gable side

panels = group("house-accent"); pv(panels, roof, 0.5, 11.5, 0.58, 0.95, 3, 7)

dorm = group("house-line house-solid")
dwin = group("house-line house-thin")
for x0 in (1.0, 8.8):  # barrel dormers
    x1, zs, rise, n = x0 + 2.2, 6.7, 0.75, 8
    arc = [(x0 + (x1 - x0) * i / n, zs + rise * math.sin(math.pi * i / n)) for i in range(n + 1)]
    poly(dorm, [(x0, 0, WALL), (x0, 0, zs), (x0, back(zs), zs)])                       # cheek
    poly(dorm, [(x0, 0, WALL)] + [(x, 0, z) for x, z in arc] + [(x1, 0, WALL)])        # front
    poly(dorm, [(x, 0, z) for x, z in arc] + [(x, back(z), z) for x, z in reversed(arc)])  # barrel
    rect_y(dwin, 0, x0 + 0.45, x1 - 0.45, WALL + 0.15, zs + 0.1)
x0, x1, zt = 4.5, 7.5, 8.0  # flat-roofed central dormer
poly(dorm, [(x0, 0, WALL), (x0, 0, zt), (x0, back(zt), zt)])
rect_y(dorm, 0, x0, x1, WALL, zt)
poly(dorm, [(x0, 0, zt), (x1, 0, zt), (x1, back(zt), zt), (x0, back(zt), zt)])
rect_y(dwin, 0, x0 + 0.5, x1 - 0.5, WALL + 0.3, zt - 0.4); line(dwin, (6, 0, WALL + 0.3), (6, 0, zt - 0.4))

# Balcony: slab on two columns, railing
bx0, bx1, by, bz = 3.6, 8.4, -1.6, 2.7
bal = group("house-line house-solid")
poly(bal, [(bx0, 0, bz), (bx0, by, bz), (bx1, by, bz), (bx1, 0, bz)])
rail = group("house-line house-thin")
poly(rail, [(bx0, 0, bz), (bx0, 0, bz + 1), (bx0, by, bz + 1), (bx1, by, bz + 1), (bx1, 0, bz + 1)], False)
for x in (bx0, bx1): line(rail, (x, by, bz), (x, by, bz + 1))
for x in (bx0 + 0.3, bx1 - 0.3): line(rail, (x, by + 0.2, bz), (x, by + 0.2, 0))

# Heat pump outdoor unit next to the left gable
hx0, hx1, hy0, hy1, hz = -2.6, -1.2, 5.0, 5.9, 1.2
hp = group("house-line house-thin house-solid")
rect_x(hp, hx0, hy0, hy1, 0, hz); rect_y(hp, hy0, hx0, hx1, 0, hz)
poly(hp, [(hx0, hy0, hz), (hx1, hy0, hz), (hx1, hy1, hz), (hx0, hy1, hz)])
fan = group("house-accent")
poly(fan, [((hx0 + hx1) / 2 + 0.4 * math.cos(a), hy0, hz / 2 + 0.4 * math.sin(a)) for a in (math.tau * i / 16 for i in range(16))])

# ---- Terrain: terrace edge, stairs, street ----
ZS, TY, GY0, GY1 = -3.6, -2.6, -8.8, -4.6  # street level, terrace edge, garage front/back
dim = group("house-dim")
line(dim, (-4.6, TY, 0), (12.6, TY, 0))
line(dim, (-9.5, GY0 - 0.8, ZS), (13.5, GY0 - 0.8, ZS))
stairs = group("house-line house-thin")
steps = 10
for x in (-5.6, -4.8):
    pts = [(x, TY, 0)]
    for i in range(steps):
        y, z = TY + (GY0 - TY) * (i + 1) / steps, ZS * i / steps
        pts += [(x, y, z), (x, y, ZS * (i + 1) / steps)]
    poly(stairs, pts, False)
for i in range(steps + 1):
    y, z = TY + (GY0 - TY) * i / steps, ZS * i / steps
    line(stairs, (-5.6, y, z), (-4.8, y, z))

# ---- Garage at the street ----
gar = group("house-line house-solid")
groof = gable_house(gar, -3.8, 12, GY0, GY1, ZS, 2.4, 1.8)
gwin = group("house-line house-thin")
rect_x(gwin, -3.8, GY0 + 0.7, GY0 + 1.6, ZS, ZS + 2.0); rect_x(gwin, -3.8, GY0 + 2.0, GY0 + 2.7, ZS + 2.6, ZS + 3.3)
rect_y(gwin, GY0, 6.2, 10.8, ZS, ZS + 2.0)
for z in (0.5, 1.0, 1.5): line(gwin, (6.2, GY0, ZS + z), (10.8, GY0, ZS + z))
gpanels = group("house-accent"); pv(gpanels, groof, -3.4, 4.9, 0.1, 0.9, 3, 5)

# ---- Fit to the view box ----
pts2 = [proj(p) for _, items in groups for pts, _ in items for p in pts]
minx, maxx = min(p[0] for p in pts2), max(p[0] for p in pts2)
miny, maxy = min(p[1] for p in pts2), max(p[1] for p in pts2)
s = min((BOX[2] - BOX[0]) / (maxx - minx), (BOX[3] - BOX[1]) / (maxy - miny))
ox = BOX[0] + ((BOX[2] - BOX[0]) - (maxx - minx) * s) / 2 - minx * s
oy = BOX[1] + ((BOX[3] - BOX[1]) - (maxy - miny) * s) / 2 - miny * s
def scr(p):
    x, y = proj(p); return (round(x * s + ox, 1), round(y * s + oy, 1))
def d(items):
    return "".join("M" + " ".join(f"{x:g} {y:g}" for x, y in map(scr, pts)) + ("z" if closed else "") for pts, closed in items)

PV_GROUPS = {id(panels), id(gpanels)}
out = []
for cls, items in groups:
    path = f'  <path class="{cls}" d="{d(items)}"/>'
    out.append(f"  {{% if pv %}}\n{path}\n  {{% endif %}}" if id(items) in PV_GROUPS else path)

# Callouts: leader from an anchor to a label line
a_pv, a_area, a_hp = scr(roof(10.6, 0.8)), scr((0, 6.6, 3.2)), scr(((hx0 + hx1) / 2, (hy0 + hy1) / 2, hz))
LBL = dict(pv=(352, 30), area=(8, 70), hp=(8, 132))  # label line ends (x, y); text sits 4 px above
def leader(a, end, knee): return f"M{a[0]:g} {a[1]:g} {knee:g} {end[1]:g}H{end[0]:g}"
out.append(
    '  {# Callouts #}\n'
    f'  <path class="house-dim" d="{leader(a_hp, LBL["hp"], a_hp[0] - 14)}'
    f'{{% if pv %}}{leader(a_pv, LBL["pv"], a_pv[0] + 22)}{{% endif %}}'
    f'{{% if area %}}{leader(a_area, LBL["area"], a_area[0] - 20)}{{% endif %}}"/>\n'
    f'  <text x="{LBL["hp"][0]}" y="{LBL["hp"][1] - 4}">Wärmepumpe</text>\n'
    f'  {{% if pv %}}<text x="{LBL["pv"][0]}" y="{LBL["pv"][1] - 4}" text-anchor="end">Photovoltaik</text>{{% endif %}}\n'
    f'  {{% if area %}}<text x="{LBL["area"][0]}" y="{LBL["area"][1] - 4}">{{{{ area | fmt }}}} m²</text>{{% endif %}}'
)
macro = (
    "{# Stylised wireframe of our house seen from above the street: barrel dormers, flat central dormer, balcony,\n"
    "   garage at the street, PV on both roofs, heat pump; decorative. Callout texts are optional.\n"
    "   Generated by tools/house_svg.py from a 3D model: change the model there and rerun, do not edit the paths. #}\n"
    "{% macro house(area=none, pv=true) %}\n"
    f'<svg class="house" viewBox="0 0 {W} {H}" aria-hidden="true">\n' + "\n".join(out) + "\n</svg>\n{% endmacro %}"
)
src = MACROS.read_text(encoding="utf-8")
new, n = re.subn(r"\{# Stylised wireframe.*?\{% macro house.*?\{% endmacro %\}", lambda m: macro, src, flags=re.S)
if n != 1:
    sys.exit(f"house macro not found in {MACROS}")
MACROS.write_text(new, encoding="utf-8")
print(f"updated {MACROS}")
