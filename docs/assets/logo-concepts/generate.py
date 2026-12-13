"""Generate locutus-lob logo concepts as self-contained SVGs (fonts embedded, subset)."""

import base64
import math
import sys
from pathlib import Path

FONTS = Path(sys.argv[1])
OUT = Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)

BG = "#0c0d0c"
GREEN = "#3ddc84"
GREEN_DIM = "#2a7d4f"
CREAM = "#ebe6d9"
GRID = "#163322"
RED = "#ff3b30"
STEEL = "#3a3e3b"


def font_face(family, file, weight="400"):
    data = base64.b64encode((FONTS / file).read_bytes()).decode()
    return (f"@font-face{{font-family:'{family}';font-weight:{weight};"
            f"src:url(data:font/woff2;base64,{data}) format('woff2');}}")


FONT_CSS = "".join([
    font_face("Exo 2", "Exo2.woff2", "100 900"),
    font_face("Orbitron", "Orbitron.woff2", "400 900"),
    font_face("Rajdhani", "Rajdhani-SemiBold.woff2", "600"),
    font_face("Rajdhani", "Rajdhani-Medium.woff2", "500"),
    font_face("Share Tech Mono", "ShareTechMono-Regular.woff2", "400"),
])


class Emblem:
    """Coordinates in units of the ring radius R around (cx, cy)."""

    def __init__(self, cx, cy, R):
        self.cx, self.cy, self.R = cx, cy, R

    def p(self, x, y):
        return f"{self.cx + x * self.R:.1f},{self.cy + y * self.R:.1f}"

    def X(self, x):
        return self.cx + x * self.R

    def Y(self, y):
        return self.cy + y * self.R

    def s(self, v):
        return v * self.R

    def arc(self, r, a1, a2, **attrs):
        """Arc of radius r (units of R) from angle a1 to a2 in degrees, clockwise, 0 = east, 90 = south."""
        x1, y1 = math.cos(math.radians(a1)) * r, math.sin(math.radians(a1)) * r
        x2, y2 = math.cos(math.radians(a2)) * r, math.sin(math.radians(a2)) * r
        sweep = (a2 - a1) % 360
        large = 1 if sweep > 180 else 0
        a = " ".join(f'{k.replace("_", "-")}="{v}"' for k, v in attrs.items())
        return (f'<path d="M{self.p(x1, y1)} A{self.s(r):.1f},{self.s(r):.1f} 0 {large} 1 {self.p(x2, y2)}" '
                f'fill="none" {a}/>')


def defs(e, extra=""):
    return f"""<defs>
<style>{FONT_CSS}</style>
<radialGradient id="glow" cx="50%" cy="45%" r="55%">
  <stop offset="0" stop-color="#143a24"/><stop offset="0.7" stop-color="#0e1d14"/><stop offset="1" stop-color="{BG}"/>
</radialGradient>
<radialGradient id="redglow"><stop offset="0" stop-color="{RED}" stop-opacity="0.75"/>
  <stop offset="0.35" stop-color="{RED}" stop-opacity="0.25"/><stop offset="1" stop-color="{RED}" stop-opacity="0"/></radialGradient>
<linearGradient id="bidfill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{GREEN}" stop-opacity="0.32"/>
  <stop offset="1" stop-color="{GREEN}" stop-opacity="0.08"/></linearGradient>
<linearGradient id="askfill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{CREAM}" stop-opacity="0.16"/>
  <stop offset="1" stop-color="{CREAM}" stop-opacity="0.04"/></linearGradient>
<linearGradient id="laser" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{RED}" stop-opacity="0"/>
  <stop offset="0.5" stop-color="{RED}" stop-opacity="0.95"/><stop offset="1" stop-color="{RED}" stop-opacity="0"/></linearGradient>
<filter id="soft" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="3" result="b"/>
  <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
<radialGradient id="fadeg"><stop offset="0.55" stop-color="#fff"/><stop offset="1" stop-color="#000"/></radialGradient>
<mask id="fade" maskUnits="userSpaceOnUse" x="0" y="0" width="1000" height="1000"><circle cx="{e.cx}" cy="{e.cy}" r="{e.s(0.95):.1f}" fill="url(#fadeg)"/></mask>
<clipPath id="inner"><circle cx="{e.cx}" cy="{e.cy}" r="{e.s(0.89):.1f}"/></clipPath>
{extra}
</defs>"""


# ---------------------------------------------------------------- shared parts

BID_X = [-0.73, -0.61, -0.49, -0.37, -0.27, -0.17, -0.07]
BID_Y = [-0.324, -0.231, -0.140, -0.037, 0.050, 0.134]
ASK_X = [0.07, 0.17, 0.27, 0.38, 0.49, 0.61, 0.73]
ASK_Y = [0.14, 0.06, -0.04, -0.12, -0.25, -0.31]
BASE = 0.233


def stair(e, xs, ys, base, mirror=False, dx=0.0, dy=0.0):
    if not mirror:  # bid: outermost level first
        pts = [(xs[0], base), (xs[0], ys[0])]
        for i in range(1, len(xs) - 1):
            pts += [(xs[i], ys[i - 1]), (xs[i], ys[i])]
        pts += [(xs[-1], ys[-1]), (xs[-1], base)]
    else:  # ask: innermost level first
        pts = [(xs[0], base), (xs[0], ys[0])]
        for i in range(1, len(xs) - 1):
            pts += [(xs[i], ys[i - 1]), (xs[i], ys[i])]
        pts += [(xs[-1], ys[-1]), (xs[-1], base)]
    return "M" + " L".join(e.p(x + dx, y + dy) for x, y in pts) + " Z"


def grid(e, step=0.125, color=GRID):
    out = [f'<g clip-path="url(#inner)" mask="url(#fade)" stroke="{color}" stroke-width="1.2">']
    n = int(1 / step) + 1
    for i in range(-n, n + 1):
        v = i * step
        out.append(f'<line x1="{e.X(v):.1f}" y1="{e.Y(-1):.1f}" x2="{e.X(v):.1f}" y2="{e.Y(1):.1f}"/>')
        out.append(f'<line x1="{e.X(-1):.1f}" y1="{e.Y(v):.1f}" x2="{e.X(1):.1f}" y2="{e.Y(v):.1f}"/>')
    out.append("</g>")
    return "\n".join(out)


def ruler(e, y=-0.70, half=0.36):
    out = [f'<g stroke="{GREEN}" stroke-width="{e.s(0.006):.1f}" opacity="0.9">']
    n = 22
    for i in range(n + 1):
        x = -half + 2 * half * i / n
        h = 0.045 if i == n // 2 else (0.032 if i % 4 == 3 else 0.016)
        out.append(f'<line x1="{e.X(x):.1f}" y1="{e.Y(y):.1f}" x2="{e.X(x):.1f}" y2="{e.Y(y - h):.1f}"/>')
    out.append("</g>")
    return "\n".join(out)


def connectors(e, y_node=-0.27):
    out = []
    for sgn, col in ((-1, GREEN), (1, GREEN)):
        pts = [(0.89 * sgn, y_node), (0.72 * sgn, y_node), (0.59 * sgn, y_node - 0.12), (0.41 * sgn, y_node - 0.12)]
        out.append(f'<polyline points="{" ".join(e.p(*q) for q in pts)}" fill="none" stroke="{col}" '
                   f'stroke-width="{e.s(0.007):.1f}"/>')
        out.append(f'<circle cx="{e.X(0.89 * sgn):.1f}" cy="{e.Y(y_node):.1f}" r="{e.s(0.012):.1f}" fill="{col}"/>')
        out.append(f'<circle cx="{e.X(0.41 * sgn):.1f}" cy="{e.Y(y_node - 0.12):.1f}" r="{e.s(0.016):.1f}" fill="{col}"/>')
    return "\n".join(out)


def bar(e, y=0.28, handles=True, handle_to=0.47):

    out = []
    if handles:
        for sgn in (-1, 1):
            out.append(f'<path d="M{e.p(0.70 * sgn, y)} Q{e.p(0.86 * sgn, y)} {e.p(0.86 * sgn, handle_to)}" '
                       f'fill="none" stroke="{STEEL}" stroke-width="{e.s(0.03):.1f}" stroke-linecap="round"/>')
    out.append(f'<rect x="{e.X(-0.72):.1f}" y="{e.Y(y - 0.036):.1f}" width="{e.s(1.44):.1f}" height="{e.s(0.072):.1f}" '
               f'rx="{e.s(0.022):.1f}" fill="#191b19" stroke="#2d302d" stroke-width="{e.s(0.006):.1f}"/>')
    for sgn in (-1, 1):
        for k, x in enumerate((0.60, 0.47, 0.34)):
            op = 1.0 if k < 2 else 0.35
            out.append(f'<rect x="{e.X(sgn * x - 0.045):.1f}" y="{e.Y(y - 0.009):.1f}" width="{e.s(0.09):.1f}" '
                       f'height="{e.s(0.018):.1f}" rx="{e.s(0.006):.1f}" fill="{GREEN}" opacity="{op}"/>')
    out.append(f'<rect x="{e.X(-0.07):.1f}" y="{e.Y(y - 0.07):.1f}" width="{e.s(0.14):.1f}" height="{e.s(0.14):.1f}" '
               f'rx="{e.s(0.022):.1f}" fill="#141614" stroke="{CREAM}" stroke-width="{e.s(0.008):.1f}"/>')
    out.append(f'<rect x="{e.X(-0.03):.1f}" y="{e.Y(y - 0.03):.1f}" width="{e.s(0.06):.1f}" height="{e.s(0.06):.1f}" '
               f'rx="{e.s(0.008):.1f}" fill="{GREEN}"/>')
    return "\n".join(out)


def book(e, ghost=0):
    out = []
    for g in range(ghost, 0, -1):  # replay: earlier snapshots behind
        d = 0.035 * g
        op = 0.55 - 0.12 * g
        out.append(f'<path d="{stair(e, BID_X, BID_Y, BASE, dx=d, dy=-d)}" fill="none" stroke="{GREEN}" '
                   f'stroke-width="{e.s(0.004):.1f}" opacity="{op:.2f}"/>')
        out.append(f'<path d="{stair(e, ASK_X, ASK_Y, BASE, mirror=True, dx=d, dy=-d)}" fill="none" stroke="{CREAM}" '
                   f'stroke-width="{e.s(0.004):.1f}" opacity="{op * 0.8:.2f}"/>')
    out.append(f'<path d="{stair(e, BID_X, BID_Y, BASE)}" fill="url(#bidfill)" stroke="{GREEN}" '
               f'stroke-width="{e.s(0.008):.1f}" stroke-linejoin="miter"/>')
    out.append(f'<path d="{stair(e, ASK_X, ASK_Y, BASE, mirror=True)}" fill="url(#askfill)" stroke="{CREAM}" '
               f'stroke-width="{e.s(0.008):.1f}" stroke-linejoin="miter"/>')
    return "\n".join(out)


def queue_book(e):
    """Each price level drawn as a stack of resting orders; one of them is ours."""
    out = []
    gap = 0.012

    def level(x0, x1, top, colour, fill_op, ours_at=None):
        h = BASE - top
        # split the level's quantity into orders of uneven size (deterministic)
        fracs = [0.34, 0.22, 0.27, 0.17] if h > 0.25 else ([0.45, 0.3, 0.25] if h > 0.14 else [0.6, 0.4])
        y = top
        for k, f in enumerate(fracs):
            hh = h * f
            ours = ours_at == k
            c = CREAM if ours else colour
            op = 0.95 if ours else fill_op
            out.append(f'<rect x="{e.X(x0 + gap / 2):.1f}" y="{e.Y(y + gap / 2):.1f}" width="{e.s(x1 - x0 - gap):.1f}" '
                       f'height="{e.s(hh - gap):.1f}" rx="{e.s(0.008):.1f}" fill="{c}" fill-opacity="{op * 0.35 if not ours else 0.9}" '
                       f'stroke="{c}" stroke-width="{e.s(0.005):.1f}" stroke-opacity="{op}"'
                       f'{" filter=\"url(#soft)\"" if ours else ""}/>')
            y += hh

    for i in range(6):
        level(BID_X[i], BID_X[i + 1], BID_Y[i], GREEN, 0.9 - 0.1 * i, ours_at=(0 if i == 5 else None))
        level(ASK_X[i], ASK_X[i + 1], ASK_Y[i], CREAM, 0.85 - 0.08 * i)
    return "\n".join(out)


def mid(e, y=0.165, ocular=False):
    out = [f'<circle cx="{e.X(0):.1f}" cy="{e.Y(y):.1f}" r="{e.s(0.14 if ocular else 0.11):.1f}" fill="url(#redglow)"/>']
    if ocular:
        out.append(f'<rect x="{e.X(-0.80):.1f}" y="{e.Y(y) - 1.5:.1f}" width="{e.s(1.60):.1f}" height="3" fill="url(#laser)"/>')
        out.append(f'<circle cx="{e.X(0):.1f}" cy="{e.Y(y):.1f}" r="{e.s(0.045):.1f}" fill="none" stroke="{RED}" '
                   f'stroke-width="{e.s(0.005):.1f}" opacity="0.9"/>')
        for a in (0, 90, 180, 270):
            ca, sa = math.cos(math.radians(a)), math.sin(math.radians(a))
            out.append(f'<line x1="{e.X(0.058 * ca):.1f}" y1="{e.Y(y + 0.058 * sa):.1f}" '
                       f'x2="{e.X(0.08 * ca):.1f}" y2="{e.Y(y + 0.08 * sa):.1f}" stroke="{RED}" stroke-width="{e.s(0.005):.1f}"/>')
    out.append(f'<circle cx="{e.X(0):.1f}" cy="{e.Y(y):.1f}" r="{e.s(0.026):.1f}" fill="{RED}"/>')
    out.append(f'<circle cx="{e.X(0):.1f}" cy="{e.Y(y):.1f}" r="{e.s(0.01):.1f}" fill="#ffd9d4"/>')
    return "\n".join(out)


def node(e, x, y, ring=True, r=0.03):
    out = []
    if ring:
        out.append(f'<circle cx="{e.X(x):.1f}" cy="{e.Y(y):.1f}" r="{e.s(r * 1.6):.1f}" fill="{BG}" stroke="{CREAM}" '
                   f'stroke-width="{e.s(0.007):.1f}"/>')
    out.append(f'<circle cx="{e.X(x):.1f}" cy="{e.Y(y):.1f}" r="{e.s(r):.1f}" fill="{GREEN}"/>')
    return "\n".join(out)


def rings(e, open_bottom=None, segmented=False):
    """Outer grey hairline, cream ring, inner green ring, dotted ring and the three nodes."""
    out = [f'<circle cx="{e.cx}" cy="{e.cy}" r="{e.s(0.9):.1f}" fill="url(#glow)"/>']
    gap_top = 3.0
    if open_bottom is None:
        spans = [(-90 + gap_top, 270 - gap_top)]
    else:  # open between the two bottom angles (degrees from south), plus a short bottom arc
        a = open_bottom
        spans = [(90 + a, 270 - gap_top), (-90 + gap_top, 90 - a)]
    for a1, a2 in spans:
        out.append(e.arc(1.06, a1, a2, stroke="#4a4d4a", stroke_width=f"{e.s(0.005):.1f}"))
        if segmented:
            seg = 2 * math.pi * e.s(1.0) / 120
            out.append(e.arc(1.0, a1, a2, stroke=CREAM, stroke_width=f"{e.s(0.045):.1f}",
                             stroke_dasharray=f"{seg * 0.78:.1f} {seg * 0.22:.1f}"))
        else:
            out.append(e.arc(1.0, a1, a2, stroke=CREAM, stroke_width=f"{e.s(0.045):.1f}"))
    out.append(f'<circle cx="{e.cx}" cy="{e.cy}" r="{e.s(0.905):.1f}" fill="none" stroke="{GREEN}" stroke-width="{e.s(0.006):.1f}"/>')
    out.append(f'<circle cx="{e.cx}" cy="{e.cy}" r="{e.s(0.80):.1f}" fill="none" stroke="{GREEN}" stroke-width="{e.s(0.006):.1f}" '
               f'stroke-dasharray="1.5 {e.s(0.03):.1f}" opacity="0.55"/>')
    # top node with a stem
    out.append(f'<line x1="{e.X(0):.1f}" y1="{e.Y(-1.07):.1f}" x2="{e.X(0):.1f}" y2="{e.Y(-0.98):.1f}" '
               f'stroke="{GREEN}" stroke-width="{e.s(0.008):.1f}"/>')
    out.append(node(e, 0, -1.08))
    for sgn in (-1, 1):
        out.append(f'<line x1="{e.X(1.0 * sgn):.1f}" y1="{e.Y(0):.1f}" x2="{e.X(0.92 * sgn):.1f}" y2="{e.Y(0):.1f}" '
                   f'stroke="{GREEN}" stroke-width="{e.s(0.008):.1f}"/>')
        out.append(node(e, 1.04 * sgn, 0))
    return "\n".join(out)


def assimilated(e):
    """Cybernetic plating, cables and circuit traces on the left half of the ring (half-assimilated)."""
    out = []
    # plates riding on the cream ring
    for a in (148, 162, 198, 212, 226):
        ar = math.radians(a)
        x, y = math.cos(ar), math.sin(ar)
        out.append(f'<rect x="{e.X(x) - e.s(0.035):.1f}" y="{e.Y(y) - e.s(0.018):.1f}" width="{e.s(0.07):.1f}" '
                   f'height="{e.s(0.036):.1f}" rx="{e.s(0.006):.1f}" fill="#202320" stroke="{STEEL}" stroke-width="1.5" '
                   f'transform="rotate({a + 90} {e.X(x):.1f} {e.Y(y):.1f})"/>')
        out.append(f'<rect x="{e.X(x) - e.s(0.012):.1f}" y="{e.Y(y) - e.s(0.005):.1f}" width="{e.s(0.024):.1f}" '
                   f'height="{e.s(0.01):.1f}" fill="{GREEN}" transform="rotate({a + 90} {e.X(x):.1f} {e.Y(y):.1f})"/>')
    # cables hugging the inside of the ring
    for r, w in ((0.955, 0.016), (0.935, 0.01)):
        out.append(e.arc(r, 150, 222, stroke="#2b2f2c", stroke_width=f"{e.s(w):.1f}", stroke_linecap="round"))
    out.append(e.arc(0.955, 152, 220, stroke=GREEN, stroke_width=f"{e.s(0.004):.1f}",
                     stroke_dasharray=f"{e.s(0.02):.1f} {e.s(0.05):.1f}", opacity="0.8"))
    # circuit traces into the book area
    traces = [[(-0.86, 0.12), (-0.78, 0.12), (-0.74, 0.08), (-0.74, -0.02)],
              [(-0.84, 0.36), (-0.76, 0.36), (-0.72, 0.32)],
              [(-0.80, -0.48), (-0.70, -0.48), (-0.64, -0.54), (-0.52, -0.54)]]
    for t in traces:
        out.append(f'<polyline points="{" ".join(e.p(*q) for q in t)}" fill="none" stroke="{GREEN}" '
                   f'stroke-width="{e.s(0.005):.1f}" opacity="0.85"/>')
        out.append(f'<circle cx="{e.X(t[-1][0]):.1f}" cy="{e.Y(t[-1][1]):.1f}" r="{e.s(0.01):.1f}" fill="{GREEN}"/>')
    return "\n".join(out)


def cover(y):
    """Hide ring parts below the name plate, where the text goes."""
    return f'<rect x="0" y="{y:.1f}" width="1000" height="{1000 - y:.1f}" fill="{BG}"/>'


def plate(cx, cy, w, h, chamfer, inset=7, stroke=5):
    def octagon(x0, y0, x1, y1, c):
        return (f"M{x0 + c},{y0} L{x1 - c},{y0} L{x1},{y0 + c} L{x1},{y1 - c} L{x1 - c},{y1} "
                f"L{x0 + c},{y1} L{x0},{y1 - c} L{x0},{y0 + c} Z")
    x0, y0, x1, y1 = cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
    return (f'<path d="{octagon(x0, y0, x1, y1, chamfer)}" fill="{BG}" stroke="{CREAM}" stroke-width="{stroke}"/>'
            f'<path d="{octagon(x0 + inset, y0 + inset, x1 - inset, y1 - inset, chamfer - inset * 0.4)}" '
            f'fill="none" stroke="{GREEN}" stroke-width="1.6"/>')


def text(x, y, s, size, family, weight=400, fill=CREAM, spacing=0, extra=""):
    return (f'<text x="{x}" y="{y}" text-anchor="middle" font-family="&apos;{family}&apos;, sans-serif" font-weight="{weight}" '
            f'font-size="{size}" letter-spacing="{spacing}" fill="{fill}" {extra}>{s}</text>')


def svg(body, e, extra_defs=""):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000" width="1000" height="1000">\n'
            f'{defs(e, extra_defs)}\n<rect width="1000" height="1000" fill="{BG}"/>\n{body}\n</svg>\n')


TAG = "HIGH-FREQUENCY SIGNALS · MARKET MAKING · EXECUTION"
MOTTO = "EVERY TICK. EVERY QUEUE. ONE MIND."

# ---------------------------------------------------------------- A: breathing room


def concept_a():
    e = Emblem(500, 440, 288)
    body = [rings(e, open_bottom=50), grid(e), ruler(e), connectors(e), book(e), mid(e), bar(e, handle_to=0.50)]
    py = e.Y(0.62)
    body.append(cover(py))
    body.append(plate(500, py, 560, 92, 26))
    body.append(text(500, py + 20, "locutus-lob", 56, "Exo 2", 500, spacing=1.5))
    body.append(text(500, py + 92, "ai lab37", 28, "Exo 2", 300, spacing=5))
    body.append(text(500, py + 132, TAG, 14, "Rajdhani", 600, spacing=4.2, extra='opacity="0.85"'))
    body.append(text(500, py + 166, MOTTO, 15, "Rajdhani", 600, fill=GREEN, spacing=6.5))
    body.append(f'<line x1="500" y1="{py + 196}" x2="500" y2="{py + 214}" stroke="{GREEN}" stroke-width="2.5"/>')
    body.append(f'<circle cx="500" cy="{py + 222}" r="7" fill="{GREEN}"/>')
    return svg("\n".join(body), e)


# ---------------------------------------------------------------- B: ocular (half-assimilated)


def concept_b():
    e = Emblem(500, 450, 350)
    body = [rings(e, open_bottom=50), grid(e), ruler(e, y=-0.68), connectors(e, y_node=-0.30),
            assimilated(e), book(e), mid(e, ocular=True), bar(e, handle_to=0.44)]
    py = e.Y(0.545)
    body.append(cover(py))
    body.append(plate(500, py, 740, 84, 30))
    body.append(text(500, py + 17, "locutus-lob", 50, "Orbitron", 600, spacing=2))
    body.append(text(500, py + 78, "ai lab37", 26, "Orbitron", 400, spacing=3))
    body.append(text(500, py + 108, TAG, 12, "Rajdhani", 600, spacing=3.0, extra='opacity="0.85"'))
    body.append(text(500, py + 134, MOTTO, 14, "Rajdhani", 600, fill=GREEN, spacing=4.5))
    body.append(f'<line x1="500" y1="{py + 166}" x2="500" y2="{py + 184}" stroke="{GREEN}" stroke-width="2.5"/>')
    body.append(f'<circle cx="500" cy="{py + 192}" r="7" fill="{GREEN}"/>')
    return svg("\n".join(body), e)


# ---------------------------------------------------------------- C: queue


def concept_c():
    e = Emblem(500, 440, 288)
    body = [rings(e, open_bottom=50, segmented=True), grid(e), ruler(e), connectors(e), queue_book(e), mid(e), bar(e, handle_to=0.50)]
    # a label pointing at our order
    ox, oy = e.X(-0.12), e.Y(0.20)
    py = e.Y(0.62)
    body.append(cover(py))
    body.append(plate(500, py, 600, 92, 26))
    body.append(text(500, py + 18, "LOCUTUS·LOB", 54, "Rajdhani", 600, spacing=9))
    body.append(text(500, py + 90, "ai lab37", 24, "Share Tech Mono", 400, spacing=6))
    body.append(text(500, py + 128, TAG, 14, "Rajdhani", 600, spacing=4.2, extra='opacity="0.85"'))
    body.append(text(500, py + 162, MOTTO, 15, "Rajdhani", 600, fill=GREEN, spacing=6.5))
    body.append(f'<circle cx="500" cy="{py + 214}" r="7" fill="{GREEN}"/>')
    del ox, oy
    return svg("\n".join(body), e)


# ---------------------------------------------------------------- D: replay (octagon frame, minimal type)


def concept_d():
    e = Emblem(500, 400, 300)
    c = 0.40  # chamfer, units of R

    def octa(r, cc):
        pts = [(-r + cc, -r), (r - cc, -r), (r, -r + cc), (r, r - cc), (r - cc, r), (-r + cc, r), (-r, r - cc), (-r, -r + cc)]
        return "M" + " L".join(e.p(*q) for q in pts) + " Z"

    clip = f'<clipPath id="octclip"><path d="{octa(0.86, c * 0.86)}"/></clipPath>'
    body = [f'<path d="{octa(0.88, c * 0.88)}" fill="url(#glow)"/>']
    body.append(f'<g clip-path="url(#octclip)">{grid(e).replace("url(#inner)", "url(#octclip)")}</g>')
    body.append(f'<path d="{octa(1.06, c * 1.06)}" fill="none" stroke="#4a4d4a" stroke-width="{e.s(0.005):.1f}"/>')
    body.append(f'<path d="{octa(1.0, c)}" fill="none" stroke="{CREAM}" stroke-width="{e.s(0.04):.1f}" stroke-linejoin="miter"/>')
    body.append(f'<path d="{octa(0.9, c * 0.9)}" fill="none" stroke="{GREEN}" stroke-width="{e.s(0.006):.1f}"/>')
    for x, y in ((0, -1.0), (-1.0, 0), (1.0, 0), (0, 1.0)):
        body.append(node(e, x * 1.0, y * 1.0))
    # corner brackets
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        k = 0.66
        pts = [(sx * k, sy * (k - 0.12)), (sx * k, sy * k), (sx * (k - 0.12), sy * k)]
        body.append(f'<polyline points="{" ".join(e.p(*q) for q in pts)}" fill="none" stroke="{GREEN}" '
                    f'stroke-width="{e.s(0.006):.1f}" opacity="0.7" transform="rotate(0)"/>')
    body += [ruler(e, y=-0.64, half=0.30), book(e, ghost=4), mid(e), bar(e, handles=False)]
    ty = 865
    body.append(text(500, ty - 12, "locutus-lob", 64, "Exo 2", 400, spacing=3))
    body.append(f'<line x1="250" y1="{ty + 14}" x2="750" y2="{ty + 14}" stroke="{GREEN}" stroke-width="1.5" opacity="0.6"/>')
    body.append(f'<text x="250" y="{ty + 50}" font-family="Share Tech Mono" font-size="20" letter-spacing="3" fill="{CREAM}">ai lab37</text>')
    body.append(f'<text x="750" y="{ty + 50}" text-anchor="end" font-family="Rajdhani" font-weight="600" font-size="15" letter-spacing="3.5" fill="{GREEN}">EVERY TICK. EVERY QUEUE. ONE MIND.</text>')
    return svg("\n".join(body), e, clip)


for name, fn in [("a-breathing-room", concept_a), ("b-ocular", concept_b), ("c-queue", concept_c), ("d-replay", concept_d)]:
    (OUT / f"logo-{name}.svg").write_text(fn())
    print("wrote", name)
