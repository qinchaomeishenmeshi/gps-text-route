"""Single-stroke vector font library with multi-entry DP routing, aperture guard zones,
and per-glyph elastic CharBox support (single, stacked, bent, curved).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Sequence, Tuple

Point = Tuple[float, float]


@dataclass(frozen=True)
class GlyphVariant:
    points: Tuple[Point, ...]
    backtrack_penalty: float = 0.0

    @property
    def entry(self) -> Point:
        return self.points[0]

    @property
    def exit(self) -> Point:
        return self.points[-1]


@dataclass
class CharBox:
    """Independent per-character oriented bounding box in local meter coordinates.

    `(cx, cy)` is the world center of the character box; `angle_deg` rotates local
    x/y axes around `(cx, cy)` so every character can elastically align to its own
    local street block width, height, position, and tangent angle.
    """

    index: int
    char: str
    cx: float
    cy: float
    width: float
    height: float
    angle_deg: float
    row: int = 0

    def map_norm(self, norm_pt: Point) -> Point:
        lx = (norm_pt[0] - 0.5) * self.width
        ly = (norm_pt[1] - 0.5) * self.height
        rad = math.radians(self.angle_deg)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        return (self.cx + lx * cos_a - ly * sin_a, self.cy + lx * sin_a + ly * cos_a)

    def copy(self) -> "CharBox":
        return CharBox(
            index=self.index,
            char=self.char,
            cx=self.cx,
            cy=self.cy,
            width=self.width,
            height=self.height,
            angle_deg=self.angle_deg,
            row=self.row,
        )


@dataclass
class StrokeSegment:
    start: Point
    end: Point
    kind: str  # "glyph" or "connector"
    char_index: int
    char: str
    forbidden_world: List[Point] = field(default_factory=list)


@dataclass
class PlannedGlyphLayout:
    text: str
    mode: str  # "single" | "stacked" | "bent" | "curved"
    segments: List[StrokeSegment]
    ideal_polylines: List[List[Point]]
    forbidden_zones: List[Tuple[int, str, List[Point]]]
    boxes: List[CharBox]
    bbox: Tuple[float, float, float, float]
    anchor_center: Point
    char_width: float
    char_height: float
    angle_deg: float
    bend_angle_deg: float = 0.0


# Low-backtrack traversal variants in normalized [0, 1] x [0, 1].
GLYPH_VARIANTS: Dict[str, List[GlyphVariant]] = {
    "0": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)), 0.0),
        GlyphVariant(((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0)), 0.0),
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0), (1.0, 0.0)), 0.8),
        GlyphVariant(((0.0, 1.0), (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1.0, 1.0)), 0.8),
        GlyphVariant(((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0), (0.0, 1.0), (1.0, 1.0)), 1.4),
    ],
    "1": [
        GlyphVariant(((0.5, 0.0), (0.5, 1.0)), 0.0),
        GlyphVariant(((0.5, 1.0), (0.5, 0.0)), 0.0),
        GlyphVariant(((0.5, 0.0), (0.5, 1.0), (0.5, 0.0)), 0.9),
    ],
    "2": [
        GlyphVariant(((0.0, 1.0), (1.0, 1.0), (1.0, 0.5), (0.0, 0.5), (0.0, 0.0), (1.0, 0.0)), 0.0),
        GlyphVariant(((1.0, 0.0), (0.0, 0.0), (0.0, 0.5), (1.0, 0.5), (1.0, 1.0), (0.0, 1.0)), 0.0),
        GlyphVariant(((0.0, 0.0), (1.0, 0.0), (0.0, 0.0), (0.0, 0.5), (1.0, 0.5), (1.0, 1.0), (0.0, 1.0), (1.0, 1.0)), 1.4),
        GlyphVariant(((0.0, 0.5), (1.0, 0.5), (1.0, 1.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.5), (0.0, 0.5), (0.0, 0.0), (1.0, 0.0)), 1.9),
        GlyphVariant(
            ((0.0, 0.0), (0.0, 0.5), (1.0, 0.5), (1.0, 1.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.5), (0.0, 0.5), (0.0, 0.0), (1.0, 0.0)),
            3.2,
        ),
    ],
    "3": [
        GlyphVariant(((0.0, 1.0), (1.0, 1.0), (1.0, 0.5), (0.0, 0.5), (1.0, 0.5), (1.0, 0.0), (0.0, 0.0), (1.0, 0.0)), 1.4),
        GlyphVariant(((0.0, 0.0), (1.0, 0.0), (1.0, 0.5), (0.0, 0.5), (1.0, 0.5), (1.0, 1.0), (0.0, 1.0), (1.0, 1.0)), 1.4),
    ],
    "4": [
        GlyphVariant(((0.0, 1.0), (0.0, 0.5), (1.0, 0.5), (1.0, 1.0), (1.0, 0.0)), 0.4),
        GlyphVariant(((1.0, 0.0), (1.0, 1.0), (1.0, 0.5), (0.0, 0.5), (0.0, 1.0)), 0.4),
    ],
    "5": [
        GlyphVariant(((1.0, 1.0), (0.0, 1.0), (0.0, 0.5), (1.0, 0.5), (1.0, 0.0), (0.0, 0.0)), 0.0),
        GlyphVariant(((0.0, 0.0), (1.0, 0.0), (1.0, 0.5), (0.0, 0.5), (0.0, 1.0), (1.0, 1.0)), 0.0),
    ],
    "6": [
        GlyphVariant(((1.0, 1.0), (0.0, 1.0), (0.0, 0.0), (1.0, 0.0), (1.0, 0.5), (0.0, 0.5), (1.0, 0.5)), 0.7),
        GlyphVariant(((0.0, 1.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0), (1.0, 0.0), (1.0, 0.5), (0.0, 0.5), (1.0, 0.5), (1.0, 0.0)), 1.6),
        GlyphVariant(((0.0, 0.0), (1.0, 0.0), (1.0, 0.5), (0.0, 0.5), (0.0, 0.0), (0.0, 1.0), (1.0, 1.0)), 1.1),
        GlyphVariant(((0.0, 0.0), (0.0, 0.5), (1.0, 0.5), (1.0, 0.0), (0.0, 0.0), (0.0, 1.0), (1.0, 1.0)), 0.6),
    ],
    "7": [
        GlyphVariant(((0.0, 1.0), (1.0, 1.0), (1.0, 0.0)), 0.0),
        GlyphVariant(((1.0, 0.0), (1.0, 1.0), (0.0, 1.0)), 0.0),
        GlyphVariant(((1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0)), 1.5),
    ],
    "8": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0), (0.0, 0.5), (1.0, 0.5)), 0.4),
        GlyphVariant(((0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0), (0.0, 1.0), (0.0, 0.5), (1.0, 0.5), (1.0, 0.0)), 0.8),
    ],
    "9": [
        GlyphVariant(((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.5), (1.0, 0.5)), 0.0),
        GlyphVariant(((1.0, 0.5), (0.0, 0.5), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)), 0.0),
        GlyphVariant(((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.5), (1.0, 0.5), (1.0, 0.0)), 0.5),
    ],
    "-": [
        GlyphVariant(((0.0, 0.5), (1.0, 0.5)), 0.0),
    ],
    "A": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (1.0, 0.5), (0.0, 0.5), (1.0, 0.5), (1.0, 0.0)), 1.2),
    ],
    "B": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (0.9, 1.0), (0.9, 0.5), (0.0, 0.5), (1.0, 0.5), (1.0, 0.0), (0.0, 0.0), (1.0, 0.0)), 1.0),
    ],
    "C": [
        GlyphVariant(((1.0, 1.0), (0.0, 1.0), (0.0, 0.0), (1.0, 0.0)), 0.0),
        GlyphVariant(((1.0, 0.0), (0.0, 0.0), (0.0, 1.0), (1.0, 1.0)), 0.0),
    ],
    "D": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (0.85, 1.0), (1.0, 0.75), (1.0, 0.25), (0.85, 0.0), (0.0, 0.0), (0.85, 0.0)), 0.8),
    ],
    "E": [
        GlyphVariant(((1.0, 1.0), (0.0, 1.0), (0.0, 0.5), (0.85, 0.5), (0.0, 0.5), (0.0, 0.0), (1.0, 0.0)), 0.8),
        GlyphVariant(((1.0, 0.0), (0.0, 0.0), (0.0, 0.5), (0.85, 0.5), (0.0, 0.5), (0.0, 1.0), (1.0, 1.0)), 0.8),
    ],
    "F": [
        GlyphVariant(((0.0, 0.0), (0.0, 0.5), (0.85, 0.5), (0.0, 0.5), (0.0, 1.0), (1.0, 1.0)), 0.8),
        GlyphVariant(((1.0, 1.0), (0.0, 1.0), (0.0, 0.5), (0.85, 0.5), (0.0, 0.5), (0.0, 0.0)), 0.8),
    ],
    "G": [
        GlyphVariant(((1.0, 1.0), (0.0, 1.0), (0.0, 0.0), (1.0, 0.0), (1.0, 0.5), (0.5, 0.5)), 0.0),
    ],
    "H": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (0.0, 0.5), (1.0, 0.5), (1.0, 1.0), (1.0, 0.0)), 0.9),
        GlyphVariant(((0.0, 1.0), (0.0, 0.0), (0.0, 0.5), (1.0, 0.5), (1.0, 0.0), (1.0, 1.0)), 0.9),
    ],
    "I": [
        GlyphVariant(((0.0, 1.0), (1.0, 1.0), (0.5, 1.0), (0.5, 0.0), (0.0, 0.0), (1.0, 0.0)), 0.9),
        GlyphVariant(((0.5, 0.0), (0.5, 1.0)), 0.0),
    ],
    "J": [
        GlyphVariant(((1.0, 1.0), (1.0, 0.0), (0.0, 0.0), (0.0, 0.35)), 0.0),
        GlyphVariant(((0.0, 0.35), (0.0, 0.0), (1.0, 0.0), (1.0, 1.0)), 0.0),
    ],
    "K": [
        GlyphVariant(((0.0, 1.0), (0.0, 0.0), (0.0, 0.5), (1.0, 1.0), (0.0, 0.5), (1.0, 0.0)), 1.0),
    ],
    "L": [
        GlyphVariant(((0.0, 1.0), (0.0, 0.0), (1.0, 0.0)), 0.0),
        GlyphVariant(((1.0, 0.0), (0.0, 0.0), (0.0, 1.0)), 0.0),
    ],
    "M": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (0.5, 0.45), (1.0, 1.0), (1.0, 0.0)), 0.0),
    ],
    "N": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (1.0, 0.0), (1.0, 1.0)), 0.0),
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (1.0, 0.0), (1.0, 1.0), (1.0, 0.0)), 0.9),
    ],
    "O": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0), (1.0, 0.0)), 0.8),
        GlyphVariant(((0.0, 1.0), (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (1.0, 1.0)), 0.8),
    ],
    "P": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.5), (0.0, 0.5)), 0.0),
    ],
    "Q": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0), (0.65, 0.35), (1.15, -0.1)), 0.4),
    ],
    "R": [
        GlyphVariant(((0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.5), (0.0, 0.5), (1.0, 0.0)), 0.0),
    ],
    "S": [
        GlyphVariant(((1.0, 1.0), (0.0, 1.0), (0.0, 0.5), (1.0, 0.5), (1.0, 0.0), (0.0, 0.0)), 0.0),
        GlyphVariant(((0.0, 0.0), (1.0, 0.0), (1.0, 0.5), (0.0, 0.5), (0.0, 1.0), (1.0, 1.0)), 0.0),
    ],
    "T": [
        GlyphVariant(((0.0, 1.0), (1.0, 1.0), (0.5, 1.0), (0.5, 0.0)), 0.5),
        GlyphVariant(((0.5, 0.0), (0.5, 1.0), (0.0, 1.0), (1.0, 1.0)), 0.5),
    ],
    "U": [
        GlyphVariant(((0.0, 1.0), (0.0, 0.0), (1.0, 0.0), (1.0, 1.0)), 0.0),
        GlyphVariant(((0.0, 1.0), (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (1.0, 0.0)), 0.9),
    ],
    "V": [
        GlyphVariant(((0.0, 1.0), (0.5, 0.0), (1.0, 1.0)), 0.0),
    ],
    "W": [
        GlyphVariant(((0.0, 1.0), (0.25, 0.0), (0.5, 0.6), (0.75, 0.0), (1.0, 1.0)), 0.0),
    ],
    "X": [
        GlyphVariant(((0.0, 0.0), (1.0, 1.0), (0.5, 0.5), (0.0, 1.0), (1.0, 0.0)), 0.5),
    ],
    "Y": [
        GlyphVariant(((0.0, 1.0), (0.5, 0.5), (1.0, 1.0), (0.5, 0.5), (0.5, 0.0)), 0.5),
    ],
    "Z": [
        GlyphVariant(((0.0, 1.0), (1.0, 1.0), (0.0, 0.0), (1.0, 0.0)), 0.0),
    ],
    "♥": [
        GlyphVariant(((0.5, 0.0), (0.0, 0.6), (0.25, 1.0), (0.5, 0.72), (0.75, 1.0), (1.0, 0.6), (0.5, 0.0)), 0.0),
    ],
    "♡": [
        GlyphVariant(((0.5, 0.0), (0.0, 0.6), (0.25, 1.0), (0.5, 0.72), (0.75, 1.0), (1.0, 0.6), (0.5, 0.0)), 0.0),
    ],
}

# Normalized centers of open apertures / hollow interiors that real routes MUST NOT cross!
GLYPH_FORBIDDEN_ZONES: Dict[str, List[Point]] = {
    "0": [(0.5, 0.5)],
    "2": [(0.0, 0.78), (1.0, 0.22)],
    "3": [(0.0, 0.78), (0.0, 0.22)],
    "4": [(0.5, 0.94), (0.12, 0.18)],
    "5": [(1.0, 0.78), (0.0, 0.22)],
    "6": [(1.0, 0.78), (0.5, 0.25)],
    "7": [(0.15, 0.45), (0.25, 0.15)],
    "8": [(0.5, 0.75), (0.5, 0.25)],
    "9": [(0.0, 0.22), (0.5, 0.75)],
    "C": [(1.0, 0.5)],
    "E": [(1.0, 0.78), (1.0, 0.22)],
    "F": [(1.0, 0.78), (0.85, 0.18)],
    "L": [(0.8, 0.75)],
    "O": [(0.5, 0.5)],
    "S": [(1.0, 0.78), (0.0, 0.22)],
    "U": [(0.5, 0.85)],
}


def sanitize_text(raw: str) -> str:
    cleaned = raw.strip().upper().replace("—", "-").replace("–", "-").replace("~", "-")
    supported = [ch for ch in cleaned if ch in GLYPH_VARIANTS or ch == " "]
    result = "".join(supported).strip()
    if not result:
        raise ValueError("文案不包含可绘制字符（目前支持 0-9、A-Z、-、空格、♡）")
    return result


def _rotate_translate(pt: Point, cx: float, cy: float, angle_deg: float) -> Point:
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    x, y = pt
    return (cx + x * cos_a - y * sin_a, cy + x * sin_a + y * cos_a)


def _split_two_parts(text: str) -> Tuple[str, str] | None:
    for sep in ("-", " "):
        if sep in text:
            parts = [p.strip() for p in text.split(sep, 1)]
            if parts[0] and parts[1]:
                return parts[0], parts[1]
    if len(text) >= 6:
        mid = len(text) // 2
        return text[:mid], text[mid:]
    return None


def glyph_canonical_samples_norm(ch: str, steps_per_seg: int = 4) -> List[Point]:
    """Return deduplicated normalized stroke sample points for fast per-glyph alignment."""
    pts = GLYPH_VARIANTS[ch][0].points
    seen: set[Tuple[int, int, int, int]] = set()
    samples: List[Point] = []
    for a, b in zip(pts[:-1], pts[1:]):
        k1 = (round(a[0] * 100), round(a[1] * 100), round(b[0] * 100), round(b[1] * 100))
        k2 = (round(b[0] * 100), round(b[1] * 100), round(a[0] * 100), round(a[1] * 100))
        if k1 in seen or k2 in seen:
            continue
        seen.add(k1)
        for s in range(steps_per_seg + 1):
            t = s / steps_per_seg
            samples.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return samples


def glyph_key_corners_norm(ch: str) -> List[Point]:
    """Unique normalized vertices of a character (used to reward snapping corners to real junctions)."""
    pts = GLYPH_VARIANTS[ch][0].points
    uniq: List[Point] = []
    for p in pts:
        if all(math.hypot(p[0] - q[0], p[1] - q[1]) > 0.05 for q in uniq):
            uniq.append(p)
    return uniq


def _pt_to_seg_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    l2 = vx * vx + vy * vy
    if l2 < 1e-6:
        return math.hypot(wx, wy)
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / l2))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _select_min_cost_variants(boxes: List[CharBox]) -> List[GlyphVariant]:
    """Dynamic programming over per-character variants to minimize backtracking,
    cross-jumps, AND prevent inter-character connectors from crossing any glyph's open aperture.
    """
    n = len(boxes)
    if n == 0:
        return []

    variant_lists = [GLYPH_VARIANTS[b.char] for b in boxes]
    forbid_world_list = [
        [b.map_norm(fp) for fp in GLYPH_FORBIDDEN_ZONES.get(b.char, [])]
        for b in boxes
    ]
    avg_w = max(100.0, sum(b.width for b in boxes) / n)

    dp: List[List[float]] = []
    parent: List[List[int]] = []

    for i, box in enumerate(boxes):
        vs = variant_lists[i]
        cur_dp = [float("inf")] * len(vs)
        cur_par = [-1] * len(vs)
        if i == 0:
            for k, v in enumerate(vs):
                cur_dp[k] = v.backtrack_penalty * avg_w
        else:
            prev_box = boxes[i - 1]
            prev_vs = variant_lists[i - 1]
            near_forbids = forbid_world_list[i - 1] + forbid_world_list[i]
            guard_r = max(35.0, min(box.width, box.height) * 0.28)
            for k, v in enumerate(vs):
                ent = box.map_norm(v.entry)
                best_c = float("inf")
                best_p = 0
                for j, pv in enumerate(prev_vs):
                    ex = prev_box.map_norm(pv.exit)
                    conn_d = math.hypot(ent[0] - ex[0], ent[1] - ex[1])
                    dy_norm = abs(v.entry[1] - pv.exit[1])
                    cross_pen = 0.55 * avg_w * dy_norm
                    top_bridge_pen = 0.0
                    if (
                        pv.exit[1] >= 0.9
                        and v.entry[1] >= 0.9
                        and box.char not in ("7", "-")
                        and prev_box.char != "-"
                    ):
                        top_bridge_pen = 1.05 * avg_w

                    # Heavy penalty if the straight connector (or L-shaped street corner) cuts
                    # through either neighbor's open aperture (e.g. climbing the top-left of '2').
                    aperture_pen = 0.0
                    for fx, fy in near_forbids:
                        d_direct = _pt_to_seg_dist(fx, fy, ex[0], ex[1], ent[0], ent[1])
                        if d_direct < guard_r:
                            aperture_pen += 3.2 * avg_w * ((guard_r - d_direct) / guard_r)

                    c = (
                        dp[i - 1][j]
                        + conn_d * 1.35
                        + cross_pen
                        + top_bridge_pen
                        + aperture_pen
                        + v.backtrack_penalty * avg_w
                    )
                    if c < best_c:
                        best_c = c
                        best_p = j
                cur_dp[k] = best_c
                cur_par[k] = best_p
        dp.append(cur_dp)
        parent.append(cur_par)

    best_last = min(range(len(dp[-1])), key=lambda k: dp[-1][k])
    chosen_idx = [0] * n
    chosen_idx[-1] = best_last
    for i in range(n - 1, 0, -1):
        chosen_idx[i - 1] = parent[i][chosen_idx[i]]

    return [variant_lists[i][chosen_idx[i]] for i in range(n)]


def generate_initial_boxes(
    text: str,
    center: Point,
    char_width: float,
    char_height: float,
    angle_deg: float = 0.0,
    mode: str = "single",
    bend_angle_deg: float = 0.0,
    spacing_ratio: float = 0.44,
) -> Tuple[str, List[CharBox]]:
    """Generate initial independent CharBoxes for single, stacked, bent, or curved layouts."""
    clean = sanitize_text(text)
    cx, cy = center
    gap = char_width * spacing_ratio
    boxes: List[CharBox] = []

    if mode == "stacked":
        split = _split_two_parts(clean)
        if not split:
            mode = "single"
        else:
            top_str, bot_str = split
            row_gap = char_height * 0.50
            rows = [
                (0, top_str, (char_height + row_gap) * 0.5),
                (1, bot_str, -(char_height + row_gap) * 0.5),
            ]
            idx = 0
            for r_id, row_text, y_mid in rows:
                chars = [c for c in row_text if c != " "]
                total_w = len(chars) * char_width + max(0, len(chars) - 1) * gap
                x_cur = -total_w / 2.0
                for ch in chars:
                    bx, by = _rotate_translate((x_cur + char_width * 0.5, y_mid), cx, cy, angle_deg)
                    boxes.append(
                        CharBox(
                            index=idx,
                            char=ch,
                            cx=bx,
                            cy=by,
                            width=char_width,
                            height=char_height,
                            angle_deg=angle_deg,
                            row=r_id,
                        )
                    )
                    idx += 1
                    x_cur += char_width + gap

    if mode == "bent":
        split = _split_two_parts(clean)
        if not split:
            mode = "single"
        else:
            left_str, right_str = split
            left_chars = [c for c in left_str if c != " "]
            right_chars = [c for c in right_str if c != " "]
            has_dash = "-" in clean

            left_w = len(left_chars) * char_width + max(0, len(left_chars) - 1) * gap
            dash_w = char_width * 0.95 if has_dash else gap * 1.3
            x_cur = -(left_w + dash_w * 0.55)
            idx = 0
            for ch in left_chars:
                bx, by = _rotate_translate((x_cur + char_width * 0.5, 0.0), cx, cy, angle_deg)
                boxes.append(
                    CharBox(
                        index=idx,
                        char=ch,
                        cx=bx,
                        cy=by,
                        width=char_width,
                        height=char_height,
                        angle_deg=angle_deg,
                        row=0,
                    )
                )
                idx += 1
                x_cur += char_width + gap

            if has_dash:
                d_ang = angle_deg + bend_angle_deg * 0.45
                bx, by = _rotate_translate((0.0, 0.0), cx, cy, d_ang)
                boxes.append(
                    CharBox(
                        index=idx,
                        char="-",
                        cx=bx,
                        cy=by,
                        width=dash_w * 0.70,
                        height=char_height,
                        angle_deg=d_ang,
                        row=0,
                    )
                )
                idx += 1

            right_angle = angle_deg + bend_angle_deg
            x_cur = dash_w * 0.55
            for ch in right_chars:
                bx, by = _rotate_translate((x_cur + char_width * 0.5, 0.0), cx, cy, right_angle)
                boxes.append(
                    CharBox(
                        index=idx,
                        char=ch,
                        cx=bx,
                        cy=by,
                        width=char_width,
                        height=char_height,
                        angle_deg=right_angle,
                        row=0,
                    )
                )
                idx += 1
                x_cur += char_width + gap

    if mode == "curved":
        # Smoothly distribute characters along a circular arc whose total sweep is `bend_angle_deg`
        tokens = [ch for ch in clean if ch != " "]
        if len(tokens) < 3 or abs(bend_angle_deg) < 8.0:
            mode = "single"
        else:
            widths = [char_width * 0.65 if ch == "-" else char_width for ch in tokens]
            total_arc = sum(widths) + max(0, len(tokens) - 1) * gap
            sweep_rad = math.radians(bend_angle_deg)
            # Signed radius: negative bend curves downward-right (clockwise, like north-to-east Beilonghu)
            radius = total_arc / sweep_rad
            # Arc center lies perpendicular to chord midpoint
            mid_ang = math.radians(angle_deg + bend_angle_deg * 0.5)
            # Point at arc midpoint is (cx, cy); circle center is offset by -radius along normal
            norm_x = -math.sin(mid_ang)
            norm_y = math.cos(mid_ang)
            arc_ox = cx + norm_x * radius
            arc_oy = cy + norm_y * radius

            s_cur = -total_arc * 0.5
            for idx, (ch, cw) in enumerate(zip(tokens, widths)):
                s_mid = s_cur + cw * 0.5
                phi = s_mid / radius  # angle delta from mid_ang
                tang_rad = mid_ang + phi
                bx = arc_ox - (-math.sin(tang_rad)) * radius
                by = arc_oy - math.cos(tang_rad) * radius
                boxes.append(
                    CharBox(
                        index=idx,
                        char=ch,
                        cx=bx,
                        cy=by,
                        width=cw,
                        height=char_height,
                        angle_deg=math.degrees(tang_rad),
                        row=0,
                    )
                )
                s_cur += cw + gap

    if mode == "single":
        tokens = list(clean)
        widths = [char_width * 0.65 if ch in ("-", " ") else char_width for ch in tokens]
        total_w = sum(widths) + max(0, len(tokens) - 1) * gap
        x_cur = -total_w / 2.0
        idx = 0
        for i, ch in enumerate(tokens):
            cw = widths[i]
            if ch != " ":
                bx, by = _rotate_translate((x_cur + cw * 0.5, 0.0), cx, cy, angle_deg)
                boxes.append(
                    CharBox(
                        index=idx,
                        char=ch,
                        cx=bx,
                        cy=by,
                        width=cw,
                        height=char_height,
                        angle_deg=angle_deg,
                        row=0,
                    )
                )
                idx += 1
            x_cur += cw + gap

    return mode, boxes


def assemble_layout_from_boxes(
    text: str,
    mode: str,
    boxes: List[CharBox],
    anchor_center: Point,
    char_width: float,
    char_height: float,
    angle_deg: float,
    bend_angle_deg: float = 0.0,
) -> PlannedGlyphLayout:
    """Assemble full stroke segments, ideal polylines, and aperture guard zones from CharBoxes."""
    chosen_variants = _select_min_cost_variants(boxes)
    segments: List[StrokeSegment] = []
    ideal_polylines: List[List[Point]] = []
    forbidden_zones: List[Tuple[int, str, List[Point]]] = []
    all_pts: List[Point] = []
    prev_end: Point | None = None
    prev_forbid: List[Point] = []

    for box, variant in zip(boxes, chosen_variants):
        w_pts = [box.map_norm(pt) for pt in variant.points]
        f_pts = [box.map_norm(fp) for fp in GLYPH_FORBIDDEN_ZONES.get(box.char, [])]
        ideal_polylines.append(w_pts)
        forbidden_zones.append((box.index, box.char, f_pts))
        all_pts.extend(w_pts)

        if prev_end is not None:
            if math.hypot(w_pts[0][0] - prev_end[0], w_pts[0][1] - prev_end[1]) > 1e-3:
                segments.append(
                    StrokeSegment(
                        start=prev_end,
                        end=w_pts[0],
                        kind="connector",
                        char_index=box.index,
                        char="→",
                        forbidden_world=list(prev_forbid) + list(f_pts),
                    )
                )
        for a, b in zip(w_pts[:-1], w_pts[1:]):
            if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-3:
                segments.append(
                    StrokeSegment(
                        start=a,
                        end=b,
                        kind="glyph",
                        char_index=box.index,
                        char=box.char,
                        forbidden_world=list(f_pts),
                    )
                )
        prev_end = w_pts[-1]
        prev_forbid = f_pts

    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    return PlannedGlyphLayout(
        text=sanitize_text(text),
        mode=mode,
        segments=segments,
        ideal_polylines=ideal_polylines,
        forbidden_zones=forbidden_zones,
        boxes=boxes,
        bbox=(min(xs), min(ys), max(xs), max(ys)),
        anchor_center=anchor_center,
        char_width=char_width,
        char_height=char_height,
        angle_deg=angle_deg,
        bend_angle_deg=bend_angle_deg if mode in ("bent", "curved") else 0.0,
    )


def build_text_layout(
    text: str,
    center: Point,
    char_width: float,
    char_height: float,
    angle_deg: float = 0.0,
    mode: str = "single",
    bend_angle_deg: float = 0.0,
    spacing_ratio: float = 0.44,
) -> PlannedGlyphLayout:
    """Convenience wrapper building a rigid layout before optional per-glyph elastic alignment."""
    clean = sanitize_text(text)
    actual_mode, boxes = generate_initial_boxes(
        clean,
        center=center,
        char_width=char_width,
        char_height=char_height,
        angle_deg=angle_deg,
        mode=mode,
        bend_angle_deg=bend_angle_deg,
        spacing_ratio=spacing_ratio,
    )
    return assemble_layout_from_boxes(
        text=clean,
        mode=actual_mode,
        boxes=boxes,
        anchor_center=center,
        char_width=char_width,
        char_height=char_height,
        angle_deg=angle_deg,
        bend_angle_deg=bend_angle_deg,
    )


def sample_glyph_polylines_dedup(polylines: Sequence[Sequence[Point]], step_m: float = 40.0) -> List[Point]:
    """Sample points along ideal polylines deduplicating backtracked segments."""
    seen: set[Tuple[int, int, int, int]] = set()
    samples: List[Point] = []
    for poly in polylines:
        for a, b in zip(poly[:-1], poly[1:]):
            k1 = (round(a[0]), round(a[1]), round(b[0]), round(b[1]))
            k2 = (round(b[0]), round(b[1]), round(a[0]), round(a[1]))
            if k1 in seen or k2 in seen:
                continue
            seen.add(k1)
            dx = b[0] - a[0]
            dy = b[1] - a[1]
            dist = math.hypot(dx, dy)
            steps = max(2, int(math.ceil(dist / step_m)))
            for s in range(steps + 1):
                t = s / steps
                samples.append((a[0] + dx * t, a[1] + dy * t))
    return samples
