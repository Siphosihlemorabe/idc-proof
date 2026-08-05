"""Signature strokes -> image.

Signatures are stored as raw stroke data, not as a bitmap:

    [[[x, y, t], [x, y, t], ...], ...]   # one inner list per pen-down

That is a few kilobytes instead of a few hundred, it re-renders crisply at
whatever resolution the export needs, and the per-point timestamps are
evidence that a hand drew it live rather than an image being pasted in.
"""
import json
from io import BytesIO
from typing import List, Optional

from PIL import Image, ImageDraw

SUPERSAMPLE = 3
INK = (24, 26, 32)


def parse_strokes(raw: str) -> List[List[List[float]]]:
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    clean = []
    for stroke in data:
        if not isinstance(stroke, list):
            continue
        points = [
            [float(p[0]), float(p[1])]
            for p in stroke
            if isinstance(p, (list, tuple)) and len(p) >= 2
        ]
        if points:
            clean.append(points)
    return clean


def stroke_stats(raw: str) -> dict:
    """Used by the tutor-facing UI to show that something was actually drawn."""
    strokes = parse_strokes(raw)
    return {
        "strokes": len(strokes),
        "points": sum(len(s) for s in strokes),
    }


# --------------------------------------------------------------------------
# how a signature was collected
# --------------------------------------------------------------------------
# Three mutually exclusive paths, strongest evidence first. This is derived,
# never stored: a session is either in a room or on a call, and the tutor says
# which when they start it. Deriving it from the session is what stops a
# student passing a remote signature off as one given in person — there is no
# per-signature flag for them to strip.
IN_PERSON = "in_person"
REMOTE = "remote"
TUTOR_DEVICE = "tutor_device"


def signature_channel(session_mode: str, on_tutor_device) -> str:
    if on_tutor_device:
        return TUTOR_DEVICE
    return REMOTE if session_mode == REMOTE else IN_PERSON


def render_png(
    raw: str,
    pad_w: int,
    pad_h: int,
    out_w: int = 220,
    out_h: int = 70,
    background: Optional[tuple] = (255, 255, 255),
) -> Optional[bytes]:
    """Render strokes into a PNG sized for one table cell.

    Returns None when there is nothing to draw, so callers can fall back to
    a placeholder instead of embedding a blank box.
    """
    strokes = parse_strokes(raw)
    if not strokes:
        return None

    pad_w = max(int(pad_w or 0), 1)
    pad_h = max(int(pad_h or 0), 1)

    # Crop to what was actually drawn — most people sign in the left half of
    # the pad, and a full-width render would waste the cell.
    xs = [p[0] for s in strokes for p in s]
    ys = [p[1] for s in strokes for p in s]
    margin = 6
    min_x, max_x = max(min(xs) - margin, 0), min(max(xs) + margin, pad_w)
    min_y, max_y = max(min(ys) - margin, 0), min(max(ys) + margin, pad_h)
    box_w = max(max_x - min_x, 1)
    box_h = max(max_y - min_y, 1)

    # Fit the crop into the output box without distorting the handwriting.
    scale = min(out_w / box_w, out_h / box_h) * SUPERSAMPLE
    canvas_w, canvas_h = out_w * SUPERSAMPLE, out_h * SUPERSAMPLE
    draw_w, draw_h = box_w * scale, box_h * scale
    offset_x = (canvas_w - draw_w) / 2
    offset_y = (canvas_h - draw_h) / 2

    mode = "RGB" if background else "RGBA"
    fill = background if background else (255, 255, 255, 0)
    img = Image.new(mode, (canvas_w, canvas_h), fill)
    pen = ImageDraw.Draw(img)
    width = max(int(1.6 * SUPERSAMPLE), 2)

    for stroke in strokes:
        pts = [
            (
                (p[0] - min_x) * scale + offset_x,
                (p[1] - min_y) * scale + offset_y,
            )
            for p in stroke
        ]
        if len(pts) == 1:
            x, y = pts[0]
            r = width / 2
            pen.ellipse([x - r, y - r, x + r, y + r], fill=INK)
        else:
            pen.line(pts, fill=INK, width=width, joint="curve")

    img = img.resize((out_w, out_h), Image.LANCZOS)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
