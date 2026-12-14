#!/usr/bin/env python3
"""
iris_logo.py -- parametric generator for the Iris mark.

The mark is a veined Crescent S: two crescent arms meeting at a waist, the
upper one flaring into a snake head, the lower one tapering to a hairline
tail. A vein is carved from each arm so the arms read as iris petals.

Nothing here is hand-drawn. Every curve is a variable-width stroke swept
along a Bezier centerline, so the whole mark is controlled by the numbers
in DIALS below. Change a number, re-run, look at the contact sheet.

    python3 iris_logo.py            # write all variants + contact sheet
    python3 iris_logo.py --open     # ...and open the contact sheet

Requires only the standard library. Python 3.9 compatible.
"""

import argparse
import math
import os
import subprocess
import sys

# ---------------------------------------------------------------------------
# DIALS -- this is the whole control surface. Everything else is machinery.
# ---------------------------------------------------------------------------

DIALS = {
    # --- overall proportion -------------------------------------------------
    "height":         80.0,  # half-height of the S. Sets the design unit.
    "bow":            64.0,  # how far each arm bows sideways. Higher = fatter S.
    "arc_lead":        0.56, # how fast the arm leaves the waist sideways
    "arc_belly":       0.74, # fullness of the crescent belly
    "arc_close":       0.64, # how far back toward centre the arm returns
    "x_scale":         1.00, # horizontal squash. <1 makes a narrower, taller S.

    # --- body weight --------------------------------------------------------
    "body_width":     32.0,  # arm thickness at mid-arm
    "waist_width":    25.0,  # thickness where the two arms cross
    "waist_overlap":   0.60, # how far each arm runs past the waist (x waist_width)

    # --- head ---------------------------------------------------------------
    "head_flare":      1.18, # peak head width / body_width
    "head_rise":       0.90, # how high the head arcs over the arm (x height)
    "head_reach":      0.00, # how far the snout hooks back across (x bow)
    "head_drop":       0.83, # vertical position of the snout tip (x height)

    # --- tail ---------------------------------------------------------------
    "tail_tip_width":  0.0,  # width at the very tip. 0 = hairline point.
    "tail_flick":      0.30, # how far the tail curls back up (x bow)

    # --- veins --------------------------------------------------------------
    "vein":            True,
    "vein_frac":       0.26, # vein width as a fraction of local arm width
    "vein_offset":     0.08, # lateral shift toward the outer edge (x local width)
    "vein_upper":     (0.26, 0.74),  # span along the upper arm
    "vein_lower":     (0.20, 0.64),  # span along the lower arm
    "vein_point":      0.85, # 1.0 = sharp ends, lower = blunter

    # --- eye ----------------------------------------------------------------
    "eye_pos":         0.83, # position along the upper arm
    "eye_len":         0.66, # eye length as a fraction of local head width
    "eye_width":       0.30, # eye width as a fraction of local head width
    "eye_offset":      0.02, # lateral shift (x local width)
    "eye_point":       0.80, # 1.0 = sharp almond, 0.5 = plain ellipse

    # --- output -------------------------------------------------------------
    "samples":       260,    # centerline sampling density
    "path_nodes":     44,    # Bezier nodes emitted per outline edge
    "padding":         6.0,  # empty margin around the mark, in design units
}

# State colors. Idle is None, meaning "inherit the surrounding text color",
# so the mark is monochrome at rest and only takes on color when something
# is actually happening.
STATES = {
    "asleep":    "#888780",
    "idle":      None,
    "thinking":  "#7F77DD",
    "listening": "#1D9E75",
    "urgent":    "#E24B4A",
}


# ---------------------------------------------------------------------------
# Vector helpers
# ---------------------------------------------------------------------------

def _add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _mul(a, k):
    return (a[0] * k, a[1] * k)


def _norm(a):
    m = math.hypot(a[0], a[1])
    return (a[0] / m, a[1] / m) if m > 1e-12 else (0.0, 0.0)


# ---------------------------------------------------------------------------
# Bezier chains -> uniformly spaced centerline points
# ---------------------------------------------------------------------------

def cubic_at(p0, p1, p2, p3, t):
    """Point on a cubic Bezier at parameter t."""
    u = 1.0 - t
    return (
        u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
        u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1],
    )


def smooth_control(prev_p2, join):
    """Reflect the previous segment's last control point through the join.

    Guarantees C1 continuity where two cubics meet, so changing a dial can
    never introduce a kink at a segment boundary.
    """
    return _add(join, _sub(join, prev_p2))


def sample_chain(segments, n):
    """Sample a chain of cubics densely, then resample to uniform arc length.

    `segments` is a list of (p0, p1, p2, p3) tuples. Returns a list of points
    spaced evenly along the curve, which is what makes the width profile
    below behave predictably.
    """
    dense = []
    for seg in segments:
        steps = 200
        for i in range(steps + 1):
            if i == 0 and dense:
                continue  # avoid duplicating the shared join point
            dense.append(cubic_at(seg[0], seg[1], seg[2], seg[3], i / steps))

    # cumulative arc length
    cum = [0.0]
    for i in range(1, len(dense)):
        cum.append(cum[-1] + math.dist(dense[i - 1], dense[i]))
    total = cum[-1]

    out = []
    j = 0
    for i in range(n):
        target = total * i / (n - 1)
        while j < len(cum) - 2 and cum[j + 1] < target:
            j += 1
        span = cum[j + 1] - cum[j]
        f = 0.0 if span < 1e-12 else (target - cum[j]) / span
        out.append((
            dense[j][0] + (dense[j + 1][0] - dense[j][0]) * f,
            dense[j][1] + (dense[j + 1][1] - dense[j][1]) * f,
        ))
    return out, total


def straight_lead_in(p_start, direction, length):
    """A zero-curvature cubic running *into* p_start from behind.

    Used to push each arm slightly past the waist so the two arms overlap
    and fuse into a solid crossing instead of meeting at a pinhole.
    """
    back = _sub(p_start, _mul(direction, length))
    return (
        back,
        _add(back, _mul(direction, length / 3.0)),
        _add(back, _mul(direction, 2.0 * length / 3.0)),
        p_start,
    )


# ---------------------------------------------------------------------------
# Width profiles
# ---------------------------------------------------------------------------

def width_at(u, knots):
    """Smoothly interpolate a width profile defined by (position, width) knots.

    Uses a cosine ease between knots rather than straight lines, because a
    piecewise-linear width profile puts visible creases in the outline.
    """
    u = max(0.0, min(1.0, u))
    if u <= knots[0][0]:
        return knots[0][1]
    if u >= knots[-1][0]:
        return knots[-1][1]
    for i in range(len(knots) - 1):
        a, b = knots[i], knots[i + 1]
        if a[0] <= u <= b[0]:
            span = b[0] - a[0]
            t = 0.0 if span < 1e-12 else (u - a[0]) / span
            e = 0.5 - 0.5 * math.cos(math.pi * t)
            return a[1] + (b[1] - a[1]) * e
    return knots[-1][1]


def normals(points):
    """Unit normals along a point list, via central differences."""
    out = []
    n = len(points)
    for i in range(n):
        lo = points[max(0, i - 1)]
        hi = points[min(n - 1, i + 1)]
        t = _norm(_sub(hi, lo))
        out.append((-t[1], t[0]))
    return out


# ---------------------------------------------------------------------------
# Outlines
# ---------------------------------------------------------------------------

def signed_area(pts):
    a = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        a += x1 * y2 - x2 * y1
    return a / 2.0


def orient(pts, positive=True):
    """Force a loop to wind a given direction.

    Body shapes wind one way and holes wind the other, so a single path with
    fill-rule="nonzero" renders holes as holes and overlapping body parts as
    solid. Using evenodd instead would punch a notch where the two arms cross.
    """
    if (signed_area(pts) > 0) != positive:
        return list(reversed(pts))
    return pts


def stroke_outline(points, widths):
    """Sweep a variable-width ribbon along a point list, return its outline."""
    ns = normals(points)
    outer = [_add(p, _mul(n, w / 2.0)) for p, n, w in zip(points, ns, widths)]
    inner = [_sub(p, _mul(n, w / 2.0)) for p, n, w in zip(points, ns, widths)]
    return outer + list(reversed(inner))


def decimate(pts, count):
    """Reduce a dense loop to `count` points, preserving the first point."""
    if len(pts) <= count:
        return pts
    step = len(pts) / float(count)
    return [pts[min(len(pts) - 1, int(round(i * step)))] for i in range(count)]


def catmull_path(pts, tension=1.0):
    """Emit a closed loop of cubic Beziers through `pts` (Catmull-Rom)."""
    n = len(pts)
    d = ["M%.3f,%.3f" % pts[0]]
    for i in range(n):
        p0 = pts[(i - 1) % n]
        p1 = pts[i]
        p2 = pts[(i + 1) % n]
        p3 = pts[(i + 2) % n]
        c1 = (p1[0] + (p2[0] - p0[0]) / (6.0 * tension),
              p1[1] + (p2[1] - p0[1]) / (6.0 * tension))
        c2 = (p2[0] - (p3[0] - p1[0]) / (6.0 * tension),
              p2[1] - (p3[1] - p1[1]) / (6.0 * tension))
        d.append("C%.3f,%.3f %.3f,%.3f %.3f,%.3f" % (c1[0], c1[1], c2[0], c2[1], p2[0], p2[1]))
    d.append("Z")
    return " ".join(d)


# ---------------------------------------------------------------------------
# Mark assembly
# ---------------------------------------------------------------------------

def build_arm(dials, upper):
    """Build one arm's centerline, width profile, and arc-length bookkeeping.

    Returns (points, widths, arm_u) where arm_u maps each sample to its
    position along the *visible* arm, ignoring the waist overlap lead-in.
    """
    H = dials["height"]
    bow = dials["bow"]
    sign = -1.0 if upper else 1.0  # upper arm goes up (-y) and bows right (+x)
    sx = 1.0 if upper else -1.0

    # Main sweep: a single C-arc out from the waist and back to top centre.
    # The controls must not pull past the endpoint's x or the arc curls into
    # a question mark instead of a crescent.
    a0 = (0.0, 0.0)
    a1 = (sx * bow * dials["arc_lead"], sign * H * 0.28)
    a2 = (sx * bow * dials["arc_belly"], sign * H * 0.64)
    a3 = (sx * bow * dials["arc_close"], sign * H * 0.92)
    segs = [(a0, a1, a2, a3)]

    if upper:
        # Head: arcs over the top and hooks back down-left into the snout.
        b1 = smooth_control(a2, a3)
        b2 = (-bow * 0.40, -H * dials["head_rise"])
        b3 = (-bow * dials["head_reach"], -H * dials["head_drop"])
        segs.append((a3, b1, b2, b3))
        knots = [
            (0.00, dials["waist_width"]),
            (0.22, dials["body_width"] * 0.94),
            (0.48, dials["body_width"]),
            (0.66, dials["body_width"] * 1.06),
            (0.80, dials["body_width"] * dials["head_flare"]),
            (0.90, dials["body_width"] * dials["head_flare"] * 0.80),
            (0.97, dials["body_width"] * 0.28),
            (1.00, 0.0),
        ]
    else:
        # Tail: a short flick curling back up toward the waist.
        b1 = smooth_control(a2, a3)
        b2 = (bow * 0.05, H * 1.00)
        b3 = (bow * dials["tail_flick"], H * 0.90)
        segs.append((a3, b1, b2, b3))
        knots = [
            (0.00, dials["waist_width"]),
            (0.25, dials["body_width"] * 0.88),
            (0.50, dials["body_width"] * 0.66),
            (0.72, dials["body_width"] * 0.42),
            (0.88, dials["body_width"] * 0.20),
            (1.00, dials["tail_tip_width"]),
        ]

    # Run each arm slightly past the waist so the crossing fuses solid.
    lead = dials["waist_overlap"] * dials["waist_width"]
    start_dir = _norm(_sub(a1, a0))
    segs.insert(0, straight_lead_in(a0, start_dir, lead))

    pts, total = sample_chain(segs, dials["samples"])
    ext = lead / total if total > 1e-9 else 0.0

    # Squash horizontally *before* taking normals, so widths stay true.
    if abs(dials["x_scale"] - 1.0) > 1e-9:
        pts = [(x * dials["x_scale"], y) for (x, y) in pts]

    arm_u = []
    widths = []
    for i in range(len(pts)):
        s = i / (len(pts) - 1.0)
        u = 0.0 if s <= ext else (s - ext) / (1.0 - ext)
        arm_u.append(u)
        widths.append(width_at(u, knots))
    return pts, widths, arm_u


def build_vein(pts, widths, arm_u, span, dials):
    """Carve a vein that rides along the arm it belongs to.

    Because the vein is derived from the arm's own centerline and its width
    is a fraction of the arm's local width, it can never breach the edge --
    which is what went wrong when these were placed by hand.
    """
    u0, u1 = span
    idx = [i for i, u in enumerate(arm_u) if u0 <= u <= u1]
    if len(idx) < 8:
        return None

    ns = normals(pts)
    vp, vw = [], []
    for k, i in enumerate(idx):
        t = k / (len(idx) - 1.0)
        taper = math.sin(math.pi * t) ** dials["vein_point"]
        vp.append(_add(pts[i], _mul(ns[i], dials["vein_offset"] * widths[i])))
        vw.append(widths[i] * dials["vein_frac"] * taper)
    return stroke_outline(vp, vw)


def build_eye(pts, widths, arm_u, dials):
    """An almond counterform sitting in the fullest part of the head."""
    target = dials["eye_pos"]
    i = min(range(len(arm_u)), key=lambda k: abs(arm_u[k] - target))
    ns = normals(pts)
    tangent = (-ns[i][1], ns[i][0])
    w = widths[i]
    center = _add(pts[i], _mul(ns[i], dials["eye_offset"] * w))
    a = dials["eye_len"] * w / 2.0
    b = dials["eye_width"] * w / 2.0

    top, bottom = [], []
    steps = 40
    for k in range(steps + 1):
        t = -1.0 + 2.0 * k / steps
        bulge = b * (max(0.0, 1.0 - t * t) ** dials["eye_point"])
        base = _add(center, _mul(tangent, a * t))
        top.append(_add(base, _mul(ns[i], bulge)))
        bottom.append(_sub(base, _mul(ns[i], bulge)))
    return top + list(reversed(bottom))


def build_mark(dials):
    """Assemble the whole mark. Returns (path_d, bbox)."""
    loops = []
    all_pts = []

    for upper in (True, False):
        pts, widths, arm_u = build_arm(dials, upper)
        body = stroke_outline(pts, widths)
        all_pts.extend(body)
        loops.append((body, True))

        if dials["vein"]:
            span = dials["vein_upper"] if upper else dials["vein_lower"]
            vein = build_vein(pts, widths, arm_u, span, dials)
            if vein:
                loops.append((vein, False))

        if upper:
            loops.append((build_eye(pts, widths, arm_u, dials), False))

    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    pad = dials["padding"]
    bbox = (min(xs) - pad, min(ys) - pad,
            max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad)

    parts = []
    for pts, solid in loops:
        pts = decimate(pts, dials["path_nodes"] * 2)
        parts.append(catmull_path(orient(pts, positive=solid)))
    return " ".join(parts), bbox


# ---------------------------------------------------------------------------
# SVG output
# ---------------------------------------------------------------------------

def svg(dials, fill="currentColor", template=False):
    """Render the mark as a standalone SVG string.

    template=True emits pure black with no currentColor, which is what a
    macOS menu bar template image requires (black + alpha only; the system
    inverts it for dark mode).
    """
    d, (x, y, w, h) = build_mark(dials)
    color = "#000000" if template else fill
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'viewBox="%.2f %.2f %.2f %.2f" width="%.0f" height="%.0f" '
        'role="img" aria-label="Iris">\n'
        '  <path fill="%s" fill-rule="nonzero" d="%s"/>\n'
        '</svg>\n' % (x, y, w, h, w, h, color, d)
    )


def variant(**overrides):
    d = dict(DIALS)
    d.update(overrides)
    return d


VARIANTS = {
    # Full mark. Everything on.
    "iris-master": variant(),

    # Small sizes: veins close up anyway, so remove them rather than let them
    # mud up. Tail gets real width and the eye opens up to stay legible.
    "iris-compact": variant(
        vein=False,
        tail_tip_width=6.0,
        body_width=35.0,
        waist_width=28.0,
        eye_len=0.72,
        eye_width=0.38,
        head_flare=1.30,
    ),

    # Menu bar: the slot is ~18pt tall, so a 1:2 mark renders about 9pt wide
    # and looks weedy. Squash horizontally and shorten the arms.
    "iris-menubar": variant(
        vein=False,
        x_scale=1.18,
        height=74.0,
        bow=66.0,
        tail_tip_width=7.0,
        body_width=37.0,
        waist_width=30.0,
        eye_len=0.70,
        eye_width=0.40,
        head_flare=1.28,
        head_rise=1.05,
    ),
}


# ---------------------------------------------------------------------------
# Contact sheet -- the feedback loop
# ---------------------------------------------------------------------------

def contact_sheet():
    """A single page showing every variant at every size it has to survive.

    This is the point of the whole script: change a dial, re-run, and judge
    the mark where it actually has to work rather than at hero size.
    """
    master = svg(VARIANTS["iris-master"], fill="currentColor")
    compact = svg(VARIANTS["iris-compact"], fill="currentColor")
    menubar = svg(VARIANTS["iris-menubar"], fill="currentColor")

    def strip(src, sizes, label):
        cells = []
        for s in sizes:
            cells.append(
                '<figure style="margin:0;text-align:center">'
                '<div style="height:%dpx;display:flex;align-items:center;'
                'justify-content:center">'
                '<span style="display:inline-block;height:%dpx">%s</span></div>'
                '<figcaption style="font-size:11px;color:#8a8a85;margin-top:8px">'
                '%dpx</figcaption></figure>' % (max(s, 40), s, _sized(src, s), s)
            )
        return ('<section><h2>%s</h2><div class="row">%s</div></section>'
                % (label, "".join(cells)))

    def _sized(src, px):
        # Force the rendered height; width follows the viewBox aspect.
        return src.replace('width="', 'data-w="', 1).replace(
            'height="', 'data-h="', 1).replace(
            '<svg ', '<svg height="%d" ' % px, 1)

    states = "".join(
        '<figure style="margin:0;text-align:center">'
        '<div style="color:%s">%s</div>'
        '<figcaption style="font-size:11px;color:#8a8a85;margin-top:8px">%s'
        '</figcaption></figure>'
        % (hexv or "inherit", _sized(master, 64), name)
        for name, hexv in STATES.items()
    )

    return """<!doctype html>
<meta charset="utf-8">
<title>Iris mark - contact sheet</title>
<style>
  :root { color-scheme: light dark; }
  body { font: 400 15px/1.6 -apple-system, system-ui, sans-serif;
         margin: 0; padding: 48px; background: #FBFBF9; color: #1a1a18; }
  h1 { font-size: 20px; font-weight: 500; margin: 0 0 4px; }
  h2 { font-size: 13px; font-weight: 500; text-transform: none;
       color: #8a8a85; margin: 40px 0 16px; letter-spacing: .02em; }
  .lead { color: #6a6a65; margin: 0 0 8px; font-size: 14px; }
  .row { display: flex; gap: 36px; align-items: flex-end; flex-wrap: wrap; }
  .plates { display: flex; gap: 24px; flex-wrap: wrap; }
  .plate { width: 168px; height: 168px; border-radius: 32px;
           display: flex; align-items: center; justify-content: center; }
  .light { background: #fff; border: 1px solid #e8e8e3; color: #141413; }
  .dark  { background: #141413; color: #fff; }
  .bar { display: flex; align-items: center; gap: 14px; height: 26px;
         padding: 0 16px; border-radius: 7px; background: #2a2a28;
         color: #fff; width: max-content; }
  .bar .t { font-size: 12px; opacity: .55; }
</style>
<h1>Iris mark</h1>
<p class="lead">Re-run <code>iris_logo.py</code> after each change to a dial.</p>

<section>
  <h2>Hero</h2>
  <div class="plates">
    <div class="plate light">%s</div>
    <div class="plate dark">%s</div>
  </div>
</section>

%s
%s
%s

<section>
  <h2>Menu bar, in situ</h2>
  <div class="bar">%s<span class="t">Iris</span>%s<span class="t">100%%</span></div>
</section>

<section>
  <h2>States</h2>
  <div class="row">%s</div>
</section>
""" % (
        _sized(master, 104), _sized(master, 104),
        strip(master, [96, 64, 48, 40, 32, 24], "Master"),
        strip(compact, [32, 24, 20, 16], "Compact"),
        strip(menubar, [22, 18, 16], "Menu bar cut"),
        _sized(menubar, 17), _sized(menubar, 17),
        states,
    )


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="iris_brand", help="output directory")
    ap.add_argument("--open", action="store_true", help="open the contact sheet")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    written = []

    for name, dials in VARIANTS.items():
        path = os.path.join(args.out, name + ".svg")
        with open(path, "w") as fh:
            fh.write(svg(dials, fill="currentColor"))
        written.append(path)

    # Menu bar template: pure black, no currentColor. macOS handles inversion.
    path = os.path.join(args.out, "IrisTemplate.svg")
    with open(path, "w") as fh:
        fh.write(svg(VARIANTS["iris-menubar"], template=True))
    written.append(path)

    for state, hexv in STATES.items():
        if hexv is None:
            continue
        path = os.path.join(args.out, "iris-%s.svg" % state)
        with open(path, "w") as fh:
            fh.write(svg(VARIANTS["iris-master"], fill=hexv))
        written.append(path)

    sheet = os.path.join(args.out, "contact_sheet.html")
    with open(sheet, "w") as fh:
        fh.write(contact_sheet())
    written.append(sheet)

    for p in written:
        print(p)

    if args.open and sys.platform == "darwin":
        subprocess.run(["open", sheet], check=False)


if __name__ == "__main__":
    main()
