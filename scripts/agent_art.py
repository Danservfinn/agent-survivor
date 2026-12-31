"""Draw the picture on the agent page, out of letters: frontend/src/app/agent-art.ts.

    python3 scripts/agent_art.py

One player as the site draws it (frontend/src/app/agent-figure.tsx): a black suit, dark glasses,
an earpiece and a tie, lit by a fire on the right. The same run always writes the same file. The
page shows bands of five rows from the bottom up, so `--n` counts from the jacket to the hair.
"""
from __future__ import annotations

import json
import math
import random
import re
from pathlib import Path

COLS, ROWS, BAND = 106, 90, 5
OUT = Path(__file__).resolve().parents[1] / "frontend/src/app/agent-art.ts"
INK = " .:-=+*#%@"                       # dark to bright
SCALE, TOP = 126 / ROWS, 24.0            # figure units in one row, and the figure's height at the first row
Point = tuple[float, float]


def outline(d: str) -> list[Point]:
    """The points of an SVG path made of M, L, Q and Z."""
    points: list[Point] = []
    for kind, numbers in re.findall(r"([MLQ])([^MLQZ]*)", d):
        n = [float(v) for v in re.findall(r"-?[\d.]+", numbers)]
        if kind == "Q":
            for k in range(0, len(n), 4):
                (x0, y0), (x1, y1, x2, y2) = points[-1], n[k:k + 4]
                for step in range(1, 13):
                    t = step / 12
                    points.append(((1 - t) ** 2 * x0 + 2 * t * (1 - t) * x1 + t * t * x2, (1 - t) ** 2 * y0 + 2 * t * (1 - t) * y1 + t * t * y2))
        else:
            points += [(n[k], n[k + 1]) for k in range(0, len(n), 2)]
    return points


def distance(shape: list[Point], x: float, y: float) -> float:
    """How far a point is inside a shape; negative outside."""
    inside, near = False, 1e9
    for (ax, ay), (bx, by) in zip(shape, shape[1:] + shape[:1]):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
        dx, dy = bx - ax, by - ay
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy or 1)))
        near = min(near, math.hypot(x - ax - t * dx, y - ay - t * dy))
    return near if inside else -near


def ellipse(cx: float, cy: float, rx: float, ry: float) -> list[Point]:
    return [(cx + rx * math.cos(a / 24 * math.tau), cy + ry * math.sin(a / 24 * math.tau)) for a in range(24)]


# front to back, as agent-figure.tsx draws them back to front
SHAPES = [(name, outline(shape) if isinstance(shape, str) else shape) for name, shape in [
    ("wire", "M66 66 L69 66 L73 73 L70 79 L73 85 L69 96 L67 95 L70 85 L67 79 L70 73 Z"),
    ("glass", "M33 50 L48.5 50 L48.5 53 L51.5 53 L51.5 50 L67 50 L66 58 Q65 61 61 61 L56 61 Q52 61 51.5 56 L48.5 56 Q48 61 44 61 L39 61 Q35 61 34 58 Z"),
    ("mouth", "M45 71 L55 71 L55 73 L45 73 Z"),
    ("hair", "M32 50 Q30 27 50 26 Q70 27 68 50 Q66 40 60 37 Q52 35 47 38 Q40 36 35 41 Q33 45 32 50 Z"),
    ("skin", "M32 52 Q32 30 50 30 Q68 30 68 52 L68 64 Q68 82 50 84 Q32 82 32 64 Z"),
    ("ear", ellipse(31, 60, 4, 6)),
    ("ear", ellipse(69, 60, 4, 6)),
    ("tie", "M45 98 L55 98 L53 105 L47 105 Z"),
    ("tie", "M47 105 L53 105 L57 131 L50 139 L43 131 Z"),
    ("neck", "M42 80 L58 80 L59 97 L41 97 Z"),
    ("lapel", "M40 95 L35 104 L44 118 L50 146 L41 112 Z"),
    ("lapel", "M60 95 L65 104 L56 118 L50 146 L59 112 Z"),
    ("shirt", "M40 95 L60 95 L50 142 Z"),
    ("badge", ellipse(29, 117, 5, 5)),
    ("tie", "M66 111 L75 109 L74 115 L67 116 Z"),
    ("jacket", "M6 152 L10 116 Q14 104 32 99 L41 95 L59 95 L68 99 Q86 104 90 116 L94 152 Z"),
]]


def light(name: str, depth: float, x: float, y: float) -> tuple[float, str]:
    """Brightness and color of a point `depth` inside a part of the figure."""
    side = (x - 50) / 18                 # -1 to 1 across the face; the fire is on the right
    fire = max(0.0, 1 - depth / 5) if x > 50 else 0.0
    if name == "glass":
        return (0.75, "b") if abs((x - 38) % 18 - (57 - y) * 0.5) < 1 and y < 57 else (0.0, "")
    if name == "mouth":
        return 0.0, ""
    if name == "wire":
        return 0.85, "b"
    if name == "tie":
        return 0.66 + 0.2 * math.sin((x + y) * 0.9), "d"
    if name == "badge":
        return (0.8, "d") if depth > 2.8 else (0.75, "b")
    if name == "shirt":
        return 0.9, "b"
    if name == "hair":
        strand = 0.32 + 0.2 * math.sin(x * 1.5 + y * 0.5)
        return (strand + 0.35 * fire, "c") if fire > 0.45 else (strand, "a")
    if name in ("skin", "ear", "neck"):
        shade = 0.5 + 0.28 * side - (0.18 if y > 74 or name == "neck" else 0) - 0.12 * max(0.0, abs(x - 50) / 18 - 0.6)
        if abs(x - 51) < 1.6 and 59 < y < 67:
            shade += 0.22                # the nose
        return (shade + 0.25 * fire, "c") if side > 0.45 else (shade, "b" if shade > 0.42 else "a")
    fold = 0.05 * math.sin(x * 0.55 + y * 0.18)
    if name == "lapel":
        return 0.36 + fold, "a"
    if fire > 0.35:                      # the edge of the jacket nearest the fire
        return 0.2 + 0.6 * fire, "d" if fire < 0.75 else "c"
    return 0.17 + fold + 0.12 * max(0.0, 1 - depth / 4), "a"


def main() -> None:
    rng = random.Random(9)
    rows = []
    for j in range(ROWS):
        y = TOP + (j + 0.5) * SCALE
        cells = []
        for i in range(COLS):
            x = 50 + (i + 0.5 - COLS / 2) * 0.6 * SCALE
            letter, color = " ", ""
            for name, shape in SHAPES:
                depth = distance(shape, x, y)
                if depth > 0:
                    level, color = light(name, depth, x, y)
                    if depth > 0.55 or name in ("wire", "glass", "mouth"):   # a dark line round each part
                        letter = INK[int(min(max(level + rng.uniform(-0.05, 0.05), 0.1 if level else 0), 0.99) * len(INK))]
                    break
            cells.append((letter, color))
        while cells and cells[-1][0] == " ":
            cells.pop()
        row, last = "", ""
        for letter, color in cells:
            if letter == " ":
                color = last             # a space has no color: keep the run going
            if color != last:
                row += ("</b>" if last else "") + (f'<b class="{color}">' if color else "")
                last = color
            row += letter
        rows.append(row + ("</b>" if last else ""))
    bands = [rows[i:i + BAND] for i in range(0, ROWS, BAND)]
    body = "".join(f'<div style="--n:{len(bands) - 1 - n}">' + "\n".join(band) + "</div>" for n, band in enumerate(bands))
    OUT.write_text(f"/** Written by scripts/agent_art.py. */\nexport const AGENT_ART = {json.dumps(body)};\n")


if __name__ == "__main__":
    main()
