"""Road-network text layout optimizer with:
- OSMnx/Shapely consolidated road graph support (full curved LineString fidelity)
- Per-glyph elastic block alignment (independent position/width/height/angle per char)
- Curved arc & bent-shoreline auto layout modes
- Viterbi multi-candidate joint intersection snapping
- Multi-sample aperture-guarded corridor A*
- Honest 4-dimension quality scoring (shape, detour, efficiency, aperture clarity)
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Sequence, Tuple
from xml.sax.saxutils import escape

import networkx as nx
import numpy as np
from scipy.spatial import cKDTree

from .glyphs import (
    CharBox,
    PlannedGlyphLayout,
    Point,
    StrokeSegment,
    assemble_layout_from_boxes,
    build_text_layout,
    glyph_canonical_samples_norm,
    glyph_key_corners_norm,
    sample_glyph_polylines_dedup,
    sanitize_text,
)
from .osm import RoadNetwork, edge_coords_directed


@dataclass
class CandidateScore:
    layout: PlannedGlyphLayout
    score: float
    mean_dist_m: float
    coverage_ratio: float
    road_density_ok: bool


def detect_dominant_orientations(net: RoadNetwork, top_k: int = 3) -> List[float]:
    """Detect dominant street grid orientations in [-45, 45) degrees along cleaned centerlines."""
    bins = np.zeros(30, dtype=np.float64)
    for _, _, data in net.graph.edges(data=True):
        if data["weight_mul"] > 1.22:
            continue
        coords = data.get("coords_xy") or []
        for a, b in zip(coords[:-1], coords[1:]):
            seg_len = math.hypot(b[0] - a[0], b[1] - a[1])
            if seg_len < 5.0:
                continue
            ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 90.0
            bins[int(ang // 3.0) % 30] += seg_len

    smooth = (np.roll(bins, -1) + 2.0 * bins + np.roll(bins, 1)) / 4.0
    chosen: List[float] = []
    for b in np.argsort(-smooth):
        if smooth[b] <= 0:
            break
        deg = float(b * 3.0 + 1.5)
        if deg >= 45.0:
            deg -= 90.0
        if all(min(abs(deg - c), 90.0 - abs(deg - c)) >= 12.0 for c in chosen):
            chosen.append(round(deg, 1))
        if len(chosen) >= top_k:
            break

    if 0.0 not in chosen and all(abs(c) > 6.0 for c in chosen):
        chosen.append(0.0)
    return chosen[:top_k]


def _score_layout(net: RoadNetwork, layout: PlannedGlyphLayout) -> CandidateScore:
    pts = sample_glyph_polylines_dedup(layout.ideal_polylines, step_m=35.0)
    if not pts:
        return CandidateScore(layout=layout, score=0.0, mean_dist_m=9999.0, coverage_ratio=0.0, road_density_ok=False)

    arr = np.asarray(pts, dtype=np.float64)
    dists, _ = net.sample_tree.query(arr, k=1)

    tol = max(40.0, min(78.0, layout.char_width * 0.18))
    mean_d = float(np.mean(dists))
    p85_d = float(np.percentile(dists, 85))
    max_d = float(np.max(dists))
    coverage = float(np.mean(dists <= tol))

    water_penalty = max(0.0, (p85_d - tol * 1.05) * 0.48) + max(0.0, (max_d - tol * 1.9) * 0.22)

    rel_err = mean_d / max(150.0, layout.char_width)
    fit_part = max(0.0, 100.0 * math.exp(-mean_d / 65.0) * math.exp(-rel_err / 0.24))
    cov_part = 100.0 * coverage
    raw_score = 0.58 * fit_part + 0.42 * cov_part - water_penalty
    score = max(0.0, min(100.0, raw_score))
    return CandidateScore(
        layout=layout,
        score=score,
        mean_dist_m=mean_d,
        coverage_ratio=coverage,
        road_density_ok=(coverage >= 0.72),
    )


def _score_single_box(
    net: RoadNetwork,
    cand: CharBox,
    base: CharBox,
    norm_samples: np.ndarray,
    norm_corners: np.ndarray,
    prev_box: CharBox | None,
    next_box: CharBox | None,
) -> float:
    """Evaluate how tightly a single elastic CharBox snaps onto real street block lines & junctions."""
    rad = math.radians(cand.angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    # Vectorized map of normalized stroke samples to world XY
    lx = (norm_samples[:, 0] - 0.5) * cand.width
    ly = (norm_samples[:, 1] - 0.5) * cand.height
    wx = cand.cx + lx * cos_a - ly * sin_a
    wy = cand.cy + lx * sin_a + ly * cos_a
    pts = np.column_stack((wx, wy))
    dists, _ = net.sample_tree.query(pts, k=1)

    mean_d = float(np.mean(dists))
    p85_d = float(np.percentile(dists, 85))

    # Reward corners landing near real street intersections
    clx = (norm_corners[:, 0] - 0.5) * cand.width
    cly = (norm_corners[:, 1] - 0.5) * cand.height
    cwx = cand.cx + clx * cos_a - cly * sin_a
    cwy = cand.cy + clx * sin_a + cly * cos_a
    j_dists, _ = net.junction_tree.query(np.column_stack((cwx, cwy)), k=1)
    j_mean = float(np.mean(j_dists))

    # Elastic spring regularization: keep overall typography cohesive & prevent collisions
    disp = math.hypot(cand.cx - base.cx, cand.cy - base.cy)
    w_ratio = cand.width / max(50.0, base.width)
    h_ratio = cand.height / max(50.0, base.height)
    d_ang = abs(cand.angle_deg - base.angle_deg)

    spring_pen = (
        0.10 * disp
        + 42.0 * abs(w_ratio - 1.0)
        + 48.0 * abs(h_ratio - 1.0)
        + 1.3 * d_ang
    )

    # Hard clearance check against same-row adjacent characters to prevent overlap/merging
    overlap_pen = 0.0
    for nb in (prev_box, next_box):
        if nb is None or nb.row != cand.row:
            continue
        sep = math.hypot(cand.cx - nb.cx, cand.cy - nb.cy)
        min_sep = 0.5 * (cand.width + nb.width) + 0.16 * min(cand.width, nb.width)
        max_sep = 0.5 * (cand.width + nb.width) + 0.95 * max(cand.width, nb.width)
        if sep < min_sep:
            overlap_pen += (min_sep - sep) * 4.5
        elif sep > max_sep:
            overlap_pen += (sep - max_sep) * 0.8

    # Lower cost is better
    return mean_d * 1.05 + p85_d * 0.35 + j_mean * 0.28 + spring_pen + overlap_pen


def elastic_align_layout(net: RoadNetwork, layout: PlannedGlyphLayout) -> PlannedGlyphLayout:
    """Per-glyph elastic block alignment: independently refine each character's
    (cx, cy, width, height, angle_deg) to lock onto real local street blocks and intersections.
    """
    base_boxes = [b.copy() for b in layout.boxes]
    cur_boxes = [b.copy() for b in layout.boxes]
    n = len(cur_boxes)
    if n == 0:
        return layout

    samples_cache = {
        ch: np.asarray(glyph_canonical_samples_norm(ch, steps_per_seg=4), dtype=np.float64)
        for ch in {b.char for b in cur_boxes}
    }
    corners_cache = {
        ch: np.asarray(glyph_key_corners_norm(ch), dtype=np.float64)
        for ch in {b.char for b in cur_boxes}
    }

    # Two Gauss-Seidel passes across the character sequence
    for _pass in range(2):
        for i in range(n):
            b0 = base_boxes[i]
            cur = cur_boxes[i]
            prev_b = cur_boxes[i - 1] if i > 0 else None
            next_b = cur_boxes[i + 1] if i + 1 < n else None
            s_arr = samples_cache[cur.char]
            c_arr = corners_cache[cur.char]

            rad = math.radians(cur.angle_deg)
            tx, ty = math.cos(rad), math.sin(rad)
            nx_v, ny_v = -sin_v if False else -math.sin(rad), math.cos(rad)

            best_box = cur
            best_cost = _score_single_box(net, cur, b0, s_arr, c_arr, prev_b, next_b)

            # Pass A: Position (tangent + normal) and local street tangent angle
            t_steps = (-0.22, -0.11, 0.0, 0.11, 0.22) if cur.char != "-" else (-0.18, 0.0, 0.18)
            n_steps = (-0.16, -0.08, 0.0, 0.08, 0.16)
            a_steps = (-8.0, -4.0, 0.0, 4.0, 8.0) if cur.char != "-" else (-10.0, 0.0, 10.0)

            for dt in t_steps:
                for dn in n_steps:
                    cand_cx = cur.cx + dt * b0.width * tx + dn * b0.height * nx_v
                    cand_cy = cur.cy + dt * b0.width * ty + dn * b0.height * ny_v
                    for da in a_steps:
                        cand_ang = max(b0.angle_deg - 12.0, min(b0.angle_deg + 12.0, cur.angle_deg + da))
                        cand = CharBox(
                            index=cur.index,
                            char=cur.char,
                            cx=cand_cx,
                            cy=cand_cy,
                            width=cur.width,
                            height=cur.height,
                            angle_deg=cand_ang,
                            row=cur.row,
                        )
                        c_val = _score_single_box(net, cand, b0, s_arr, c_arr, prev_b, next_b)
                        if c_val < best_cost:
                            best_cost = c_val
                            best_box = cand

            # Pass B: Independent per-glyph width & height scaling to fit real block dimensions
            cur = best_box
            if cur.char != "-":
                for sw in (0.82, 0.91, 1.0, 1.10, 1.22):
                    nw = max(b0.width * 0.78, min(b0.width * 1.26, b0.width * sw))
                    for sh in (0.86, 0.93, 1.0, 1.07, 1.15):
                        nh = max(b0.height * 0.84, min(b0.height * 1.18, b0.height * sh))
                        cand = CharBox(
                            index=cur.index,
                            char=cur.char,
                            cx=cur.cx,
                            cy=cur.cy,
                            width=nw,
                            height=nh,
                            angle_deg=cur.angle_deg,
                            row=cur.row,
                        )
                        c_val = _score_single_box(net, cand, b0, s_arr, c_arr, prev_b, next_b)
                        if c_val < best_cost:
                            best_cost = c_val
                            best_box = cand

            cur_boxes[i] = best_box

    return assemble_layout_from_boxes(
        text=layout.text,
        mode=layout.mode,
        boxes=cur_boxes,
        anchor_center=layout.anchor_center,
        char_width=layout.char_width,
        char_height=layout.char_height,
        angle_deg=layout.angle_deg,
        bend_angle_deg=layout.bend_angle_deg,
    )


def _point_to_segment_distance(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx = bx - ax
    vy = by - ay
    wx = px - ax
    wy = py - ay
    seg_len_sq = vx * vx + vy * vy
    if seg_len_sq < 1e-6:
        return math.hypot(wx, wy)
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / seg_len_sq))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _candidate_nodes_for_point(
    net: RoadNetwork,
    pt: Point,
    search_radius: float,
    k: int = 5,
) -> List[Tuple[int, float]]:
    """Return up to K spatially distinct candidate graph intersections near `pt`."""
    out: List[Tuple[int, float]] = []
    seen: set[int] = set()

    kq = min(14, len(net.junction_ids))
    if kq > 0:
        dists, idxs = net.junction_tree.query(pt, k=kq)
        if np.isscalar(dists):
            dists = [float(dists)]
            idxs = [int(idxs)]
        for d, idx in zip(dists, idxs):
            d_f = float(d)
            if d_f > search_radius and out:
                break
            nid = net.junction_ids[int(idx)]
            if nid in seen:
                continue
            nx_p, ny_p = net.graph.nodes[nid]["x"], net.graph.nodes[nid]["y"]
            if any(
                math.hypot(nx_p - net.graph.nodes[o]["x"], ny_p - net.graph.nodes[o]["y"]) < 25.0
                for o, _ in out
            ):
                continue
            seen.add(nid)
            out.append((nid, d_f))
            if len(out) >= k:
                break

    d0, idx0 = net.node_tree.query(pt, k=1)
    nid0 = net.node_ids[int(idx0)]
    if nid0 not in seen:
        if len(out) < k or float(d0) + 18.0 < out[-1][1]:
            out.append((nid0, float(d0)))
            out.sort(key=lambda item: item[1])
            out = out[:k]

    return out


def _corridor_shortest_path(
    net: RoadNetwork,
    start_node: int,
    end_node: int,
    seg: StrokeSegment,
    corridor_width: float,
    aperture_radius: float,
    max_path_len: float | None = None,
) -> Tuple[List[int], float, float]:
    """Aperture-guarded corridor A* evaluating full Shapely edge sample points."""
    if start_node == end_node:
        return [start_node], 0.0, 0.0

    g = net.graph
    ax, ay = seg.start
    bx, by = seg.end
    ex, ey = g.nodes[end_node]["x"], g.nodes[end_node]["y"]
    sx, sy = g.nodes[start_node]["x"], g.nodes[start_node]["y"]

    dev_strength = 4.6 if seg.kind == "glyph" else 1.8
    cw = max(35.0, corridor_width)
    forbidden = seg.forbidden_world
    ap_r = max(32.0, aperture_radius)

    margin = max(340.0, cw * 4.5)
    min_x = min(ax, bx, sx, ex) - margin
    max_x = max(ax, bx, sx, ex) + margin
    min_y = min(ay, by, sy, ey) - margin
    max_y = max(ay, by, sy, ey) + margin

    open_heap: List[Tuple[float, float, float, int]] = [(0.0, 0.0, 0.0, start_node)]
    came_from: Dict[int, int] = {}
    g_cost: Dict[int, float] = {start_node: 0.0}
    g_len: Dict[int, float] = {start_node: 0.0}

    while open_heap:
        _, cur_cost, cur_len, cur = heapq.heappop(open_heap)
        if cur == end_node:
            path = [cur]
            while cur in came_from:
                cur = came_from[cur]
                path.append(cur)
            path.reverse()
            return path, cur_len, cur_cost
        if cur_cost > g_cost.get(cur, float("inf")) + 1e-6:
            continue
        if max_path_len is not None and cur_len > max_path_len:
            continue

        for nb in g.neighbors(cur):
            nx_nb = g.nodes[nb]["x"]
            ny_nb = g.nodes[nb]["y"]
            if nx_nb < min_x or nx_nb > max_x or ny_nb < min_y or ny_nb > max_y:
                continue
            ed = g[cur][nb]
            spts = ed.get("sample_pts") or [(ed["mx"], ed["my"])]

            # Evaluate deviation & aperture penetration along the entire simplified curved edge
            dev_sum = 0.0
            ap_pen = 0.0
            for px, py in spts:
                d_seg = _point_to_segment_distance(px, py, ax, ay, bx, by)
                dev_sum += (d_seg / cw) ** 2
                if forbidden:
                    for fx, fy in forbidden:
                        fd = math.hypot(px - fx, py - fy)
                        if fd < ap_r:
                            ratio = (ap_r - fd) / ap_r
                            ap_pen = max(ap_pen, 22.0 * (ratio ** 2))

            mean_dev_sq = dev_sum / len(spts)
            penalty = 1.0 + dev_strength * mean_dev_sq + ap_pen

            step_len = ed["length"]
            step_cost = step_len * ed["weight_mul"] * penalty
            tentative = cur_cost + step_cost
            if tentative < g_cost.get(nb, float("inf")):
                g_cost[nb] = tentative
                g_len[nb] = cur_len + step_len
                came_from[nb] = cur
                h = math.hypot(ex - nx_nb, ey - ny_nb)
                heapq.heappush(open_heap, (tentative + h, tentative, cur_len + step_len, nb))

    try:
        path = nx.shortest_path(g, start_node, end_node, weight="length")
        plen = sum(g[a][b]["length"] for a, b in zip(path[:-1], path[1:]))
        return path, plen, plen * 6.0
    except nx.NetworkXNoPath:
        return [start_node, end_node], 99999.0, 999999.0


def _viterbi_snap_segments(
    net: RoadNetwork,
    layout: PlannedGlyphLayout,
) -> List[Tuple[StrokeSegment, List[int], float]]:
    """Jointly optimize snapped intersection nodes across the whole text via Viterbi DP."""
    segs = layout.segments
    if not segs:
        return []

    search_rad = max(85.0, min(165.0, layout.char_width * 0.36))
    corridor_w = max(42.0, layout.char_width * 0.19)
    ap_r = max(45.0, min(layout.char_width, layout.char_height) * 0.24)

    vertices: List[Point] = [segs[0].start] + [s.end for s in segs]
    cand_lists: List[List[Tuple[int, float]]] = [
        _candidate_nodes_for_point(net, pt, search_rad, k=5) for pt in vertices
    ]

    path_cache: Dict[Tuple[int, int, int], Tuple[List[int], float, float]] = {}

    def get_edge(u: int, v: int, s_idx: int) -> Tuple[List[int], float, float]:
        key = (u, v, s_idx)
        if key not in path_cache:
            seg = segs[s_idx]
            ideal_len = max(35.0, math.hypot(seg.end[0] - seg.start[0], seg.end[1] - seg.start[1]))
            cap = max(900.0, ideal_len * 3.6)
            path_cache[key] = _corridor_shortest_path(net, u, v, seg, corridor_w, ap_r, max_path_len=cap)
        return path_cache[key]

    n_v = len(vertices)
    dp: List[List[float]] = []
    parent: List[List[int]] = []

    dp.append([d * 2.2 for _, d in cand_lists[0]])
    parent.append([-1] * len(cand_lists[0]))

    for s_idx, seg in enumerate(segs):
        ideal_len = max(40.0, math.hypot(seg.end[0] - seg.start[0], seg.end[1] - seg.start[1]))
        prev_cands = cand_lists[s_idx]
        cur_cands = cand_lists[s_idx + 1]
        cur_dp = [float("inf")] * len(cur_cands)
        cur_par = [0] * len(cur_cands)

        for j, (v_node, v_emit_d) in enumerate(cur_cands):
            best_val = float("inf")
            best_i = 0
            for i, (u_node, _) in enumerate(prev_cands):
                prev_cost = dp[s_idx][i]
                if prev_cost >= float("inf"):
                    continue
                _, actual_len, corr_cost = get_edge(u_node, v_node, s_idx)

                collapse_pen = 0.0
                if ideal_len >= 120.0 and actual_len < ideal_len * 0.28:
                    collapse_pen = (ideal_len - actual_len) * 3.5

                detour_ratio = actual_len / ideal_len
                detour_pen = 0.0
                if detour_ratio > 1.32:
                    detour_pen = ((detour_ratio - 1.32) ** 2) * ideal_len * 5.0

                trans = corr_cost + detour_pen + collapse_pen + v_emit_d * 2.2
                total = prev_cost + trans
                if total < best_val:
                    best_val = total
                    best_i = i
            cur_dp[j] = best_val
            cur_par[j] = best_i
        dp.append(cur_dp)
        parent.append(cur_par)

    best_end = min(range(len(dp[-1])), key=lambda j: dp[-1][j])
    chosen_idx = [0] * n_v
    chosen_idx[-1] = best_end
    for k in range(n_v - 1, 0, -1):
        chosen_idx[k - 1] = parent[k][chosen_idx[k]]

    snapped_segments: List[Tuple[StrokeSegment, List[int], float]] = []
    for s_idx, seg in enumerate(segs):
        u_node = cand_lists[s_idx][chosen_idx[s_idx]][0]
        v_node = cand_lists[s_idx + 1][chosen_idx[s_idx + 1]][0]
        path, plen, _ = get_edge(u_node, v_node, s_idx)
        snapped_segments.append((seg, path, plen))

    return snapped_segments


def _prune_tiny_spurs(net: RoadNetwork, nodes: List[int], max_spur_m: float = 55.0) -> List[int]:
    if len(nodes) < 3:
        return nodes
    cleaned = list(nodes)
    changed = True
    while changed and len(cleaned) >= 3:
        changed = False
        i = 1
        while i < len(cleaned) - 1:
            if cleaned[i - 1] == cleaned[i + 1] and cleaned[i] != cleaned[i - 1]:
                u, x = cleaned[i - 1], cleaned[i]
                if net.graph.has_edge(u, x) and net.graph[u][x]["length"] <= max_spur_m:
                    del cleaned[i : i + 2]
                    changed = True
                    continue
            i += 1
    return cleaned


def snap_layout_to_roads(
    net: RoadNetwork,
    layout: PlannedGlyphLayout,
    apply_elastic: bool = False,
) -> Dict[str, Any]:
    """Snap a PlannedGlyphLayout onto the consolidated road network, expanding full Shapely geometries."""
    if apply_elastic:
        layout = elastic_align_layout(net, layout)

    snapped_segs = _viterbi_snap_segments(net, layout)

    full_nodes: List[int] = []
    char_distance_m: Dict[int, float] = {}
    char_labels: Dict[int, str] = {}
    detour_ratios: List[float] = []
    worst_detour = 1.0
    worst_detour_char = ""
    waypoints: List[Dict[str, Any]] = []

    for seg_i, (seg, path, seg_len) in enumerate(snapped_segs):
        if not full_nodes:
            full_nodes.extend(path)
            s_nd = net.graph.nodes[path[0]]
            waypoints.append(
                {
                    "node_id": int(path[0]),
                    "lat": round(s_nd["lat"], 6),
                    "lon": round(s_nd["lon"], 6),
                    "char": seg.char,
                    "kind": seg.kind,
                }
            )
        else:
            full_nodes.extend(path[1:])

        e_nd = net.graph.nodes[path[-1]]
        if not waypoints or waypoints[-1]["node_id"] != int(path[-1]):
            waypoints.append(
                {
                    "node_id": int(path[-1]),
                    "lat": round(e_nd["lat"], 6),
                    "lon": round(e_nd["lon"], 6),
                    "char": seg.char,
                    "kind": seg.kind,
                }
            )

        ideal_len = max(40.0, math.hypot(seg.end[0] - seg.start[0], seg.end[1] - seg.start[1]))
        ratio = seg_len / ideal_len
        detour_ratios.append(ratio)
        if ratio > worst_detour:
            worst_detour = ratio
            worst_detour_char = seg.char

        if seg.kind == "glyph":
            char_distance_m[seg.char_index] = char_distance_m.get(seg.char_index, 0.0) + seg_len
            char_labels[seg.char_index] = seg.char

    full_nodes = _prune_tiny_spurs(net, full_nodes, max_spur_m=55.0)

    # Expand simplified edges along their full Shapely LineString coordinates for curved-road accuracy
    total_length_m = 0.0
    unique_edges: set[Tuple[int, int]] = set()
    unique_length_m = 0.0
    coords_xy: List[Point] = []

    for idx_e, (a, b) in enumerate(zip(full_nodes[:-1], full_nodes[1:])):
        if net.graph.has_edge(a, b):
            el = net.graph[a][b]["length"]
            seg_xy = edge_coords_directed(net.graph, a, b)
        else:
            p_a = (net.graph.nodes[a]["x"], net.graph.nodes[a]["y"])
            p_b = (net.graph.nodes[b]["x"], net.graph.nodes[b]["y"])
            el = math.hypot(p_b[0] - p_a[0], p_b[1] - p_a[1])
            seg_xy = [p_a, p_b]

        total_length_m += el
        ek = (min(a, b), max(a, b))
        if ek not in unique_edges:
            unique_edges.add(ek)
            unique_length_m += el

        if idx_e == 0:
            coords_xy.extend(seg_xy)
        else:
            coords_xy.extend(seg_xy[1:])

    if not coords_xy and full_nodes:
        nd = net.graph.nodes[full_nodes[0]]
        coords_xy = [(nd["x"], nd["y"])]

    coords_latlon: List[List[float]] = []
    for px, py in coords_xy:
        la, lo = net.proj.to_latlon(px, py)
        coords_latlon.append([round(la, 6), round(lo, 6)])

    repeat_pct = (
        max(0.0, (total_length_m - unique_length_m) / total_length_m * 100.0)
        if total_length_m > 1.0
        else 0.0
    )

    milestones = _build_milestones(coords_latlon, coords_xy)
    metrics = _compute_four_dim_score(
        layout=layout,
        route_xy=coords_xy,
        detour_ratios=detour_ratios,
        worst_detour=worst_detour,
        repeat_pct=repeat_pct,
    )

    ideal_latlon: List[List[List[float]]] = [
        [
            [round(lat, 6), round(lon, 6)]
            for lat, lon in (net.proj.to_latlon(px, py) for px, py in poly)
        ]
        for poly in layout.ideal_polylines
    ]

    center_lat, center_lon = net.proj.to_latlon(layout.anchor_center[0], layout.anchor_center[1])
    char_breakdown = [
        {
            "index": idx,
            "char": char_labels[idx],
            "length_km": round(char_distance_m[idx] / 1000.0, 2),
        }
        for idx in sorted(char_distance_m.keys())
    ]

    boxes_out = []
    for b in layout.boxes:
        blat, blon = net.proj.to_latlon(b.cx, b.cy)
        boxes_out.append(
            {
                "index": b.index,
                "char": b.char,
                "lat": round(blat, 6),
                "lon": round(blon, 6),
                "width_m": round(b.width, 1),
                "height_m": round(b.height, 1),
                "angle_deg": round(b.angle_deg, 1),
                "row": b.row,
            }
        )

    return {
        "text": layout.text,
        "mode": layout.mode,
        "score": round(metrics["score"], 1),
        "shape_score": round(metrics["shape_score"], 1),
        "detour_score": round(metrics["detour_score"], 1),
        "mean_error_m": round(metrics["mean_error_m"], 1),
        "coverage_pct": round(metrics["coverage_pct"], 1),
        "max_detour_ratio": round(worst_detour, 2),
        "worst_detour_char": worst_detour_char,
        "repeat_pct": round(repeat_pct, 1),
        "aperture_violations": int(metrics["aperture_violations"]),
        "total_km": round(total_length_m / 1000.0, 2),
        "unique_km": round(unique_length_m / 1000.0, 2),
        "total_m": round(total_length_m, 1),
        "estimated_run_min": round(total_length_m / 1000.0 * 6.0),
        "center": {"lat": round(center_lat, 6), "lon": round(center_lon, 6)},
        "params": {
            "center_lat": round(center_lat, 6),
            "center_lon": round(center_lon, 6),
            "char_width_m": round(layout.char_width, 1),
            "char_height_m": round(layout.char_height, 1),
            "angle_deg": round(layout.angle_deg, 1),
            "bend_angle_deg": round(layout.bend_angle_deg, 1),
            "mode": layout.mode,
        },
        "boxes": boxes_out,
        "waypoints": waypoints,
        "route_latlon": coords_latlon,
        "ideal_latlon": ideal_latlon,
        "milestones": milestones,
        "char_breakdown": char_breakdown,
    }


def reroute_from_waypoints(
    net: RoadNetwork,
    waypoints_latlon: Sequence[Dict[str, Any]],
    text: str = "",
    base_route_meta: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Rebuild a continuous walkable road route passing strictly through user-edited waypoints.

    Each waypoint is snapped to the nearest road intersection/node, and consecutive waypoints
    are connected by street shortest paths along real Shapely road geometries.
    """
    if len(waypoints_latlon) < 2:
        raise ValueError("至少需要保留 2 个路线拐点")

    snapped_wps: List[Dict[str, Any]] = []
    for wp in waypoints_latlon:
        lat_w = float(wp["lat"])
        lon_w = float(wp["lon"])
        wx, wy = net.proj.to_xy(lat_w, lon_w)
        # Prefer nearby real intersection within 45m, otherwise nearest graph node
        d_j, idx_j = net.junction_tree.query((wx, wy), k=1)
        if float(d_j) <= 45.0:
            nid = net.junction_ids[int(idx_j)]
        else:
            _, idx_n = net.node_tree.query((wx, wy), k=1)
            nid = net.node_ids[int(idx_n)]
        nd = net.graph.nodes[nid]
        snapped_wps.append(
            {
                "node_id": int(nid),
                "lat": round(nd["lat"], 6),
                "lon": round(nd["lon"], 6),
                "char": str(wp.get("char", "•")),
                "kind": str(wp.get("kind", "manual")),
            }
        )

    def _edge_weight(u: int, v: int, d: Dict[str, Any]) -> float:
        return float(d["length"]) * float(d["weight_mul"])

    full_nodes: List[int] = []
    for a_wp, b_wp in zip(snapped_wps[:-1], snapped_wps[1:]):
        u = a_wp["node_id"]
        v = b_wp["node_id"]
        if u == v:
            path = [u]
        else:
            path = nx.shortest_path(net.graph, u, v, weight=_edge_weight)
        if not full_nodes:
            full_nodes.extend(path)
        else:
            full_nodes.extend(path[1:])

    total_length_m = 0.0
    unique_edges: set[Tuple[int, int]] = set()
    unique_length_m = 0.0
    coords_xy: List[Point] = []

    for idx_e, (a, b) in enumerate(zip(full_nodes[:-1], full_nodes[1:])):
        if net.graph.has_edge(a, b):
            el = net.graph[a][b]["length"]
            seg_xy = edge_coords_directed(net.graph, a, b)
        else:
            p_a = (net.graph.nodes[a]["x"], net.graph.nodes[a]["y"])
            p_b = (net.graph.nodes[b]["x"], net.graph.nodes[b]["y"])
            el = math.hypot(p_b[0] - p_a[0], p_b[1] - p_a[1])
            seg_xy = [p_a, p_b]

        total_length_m += el
        ek = (min(a, b), max(a, b))
        if ek not in unique_edges:
            unique_edges.add(ek)
            unique_length_m += el
        if idx_e == 0:
            coords_xy.extend(seg_xy)
        else:
            coords_xy.extend(seg_xy[1:])

    coords_latlon: List[List[float]] = []
    for px, py in coords_xy:
        la, lo = net.proj.to_latlon(px, py)
        coords_latlon.append([round(la, 6), round(lo, 6)])

    repeat_pct = (
        max(0.0, (total_length_m - unique_length_m) / total_length_m * 100.0)
        if total_length_m > 1.0
        else 0.0
    )
    milestones = _build_milestones(coords_latlon, coords_xy)

    meta = base_route_meta or {}
    return {
        "text": text or meta.get("text", ""),
        "mode": meta.get("mode", "manual"),
        "score": meta.get("score", 0.0),
        "shape_score": meta.get("shape_score", 0.0),
        "detour_score": meta.get("detour_score", 0.0),
        "mean_error_m": meta.get("mean_error_m", 0.0),
        "coverage_pct": meta.get("coverage_pct", 0.0),
        "max_detour_ratio": meta.get("max_detour_ratio", 1.0),
        "repeat_pct": round(repeat_pct, 1),
        "aperture_violations": meta.get("aperture_violations", 0),
        "total_km": round(total_length_m / 1000.0, 2),
        "unique_km": round(unique_length_m / 1000.0, 2),
        "total_m": round(total_length_m, 1),
        "estimated_run_min": round(total_length_m / 1000.0 * 6.0),
        "center": meta.get("center") or {"lat": snapped_wps[0]["lat"], "lon": snapped_wps[0]["lon"]},
        "params": meta.get("params", {}),
        "boxes": meta.get("boxes", []),
        "waypoints": snapped_wps,
        "route_latlon": coords_latlon,
        "ideal_latlon": meta.get("ideal_latlon", []),
        "milestones": milestones,
        "char_breakdown": meta.get("char_breakdown", []),
    }


def _build_milestones(
    coords_latlon: Sequence[Sequence[float]],
    coords_xy: Sequence[Point],
) -> List[Dict[str, Any]]:
    if not coords_latlon:
        return []
    milestones: List[Dict[str, Any]] = [
        {"label": "起点", "km": 0.0, "lat": coords_latlon[0][0], "lon": coords_latlon[0][1]}
    ]
    cum = 0.0
    next_km = 1000.0
    for i in range(1, len(coords_xy)):
        x0, y0 = coords_xy[i - 1]
        x1, y1 = coords_xy[i]
        seg = math.hypot(x1 - x0, y1 - y0)
        if seg < 1e-6:
            continue
        while cum + seg >= next_km:
            t = (next_km - cum) / seg
            lat = coords_latlon[i - 1][0] + (coords_latlon[i][0] - coords_latlon[i - 1][0]) * t
            lon = coords_latlon[i - 1][1] + (coords_latlon[i][1] - coords_latlon[i - 1][1]) * t
            km_val = round(next_km / 1000.0, 1)
            milestones.append(
                {"label": f"{int(km_val)}km", "km": km_val, "lat": round(lat, 6), "lon": round(lon, 6)}
            )
            next_km += 1000.0
        cum += seg

    end_km = round(cum / 1000.0, 2)
    milestones.append(
        {
            "label": f"终点 {end_km}km",
            "km": end_km,
            "lat": coords_latlon[-1][0],
            "lon": coords_latlon[-1][1],
        }
    )
    return milestones


def _compute_four_dim_score(
    layout: PlannedGlyphLayout,
    route_xy: Sequence[Point],
    detour_ratios: Sequence[float],
    worst_detour: float,
    repeat_pct: float,
) -> Dict[str, float]:
    ideal_pts = sample_glyph_polylines_dedup(layout.ideal_polylines, step_m=30.0)
    if not ideal_pts or len(route_xy) < 2:
        return {
            "score": 0.0,
            "shape_score": 0.0,
            "detour_score": 0.0,
            "mean_error_m": 999.0,
            "coverage_pct": 0.0,
            "aperture_violations": 0,
        }

    snapped_samples: List[Point] = []
    for a, b in zip(route_xy[:-1], route_xy[1:]):
        dist = math.hypot(b[0] - a[0], b[1] - a[1])
        steps = max(1, int(math.ceil(dist / 22.0)))
        for s in range(steps + 1):
            t = s / steps
            snapped_samples.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))

    snapped_arr = np.asarray(snapped_samples, dtype=np.float64)
    route_tree = cKDTree(snapped_arr)
    ideal_arr = np.asarray(ideal_pts, dtype=np.float64)
    d_ideal_to_route, _ = route_tree.query(ideal_arr, k=1)

    ideal_tree = cKDTree(ideal_arr)
    d_route_to_ideal, _ = ideal_tree.query(snapped_arr, k=1)

    tol = max(45.0, min(95.0, layout.char_width * 0.22))
    mean_i2r = float(np.mean(d_ideal_to_route))
    mean_r2i = float(np.mean(d_route_to_ideal))
    mean_err = 0.62 * mean_i2r + 0.38 * mean_r2i
    cov = float(np.mean(d_ideal_to_route <= tol)) * 100.0
    shape_score = max(0.0, min(100.0, 0.55 * 100.0 * math.exp(-mean_err / (tol * 1.1)) + 0.45 * cov))

    mean_detour = float(np.mean(detour_ratios)) if detour_ratios else 1.0
    detour_pen = max(0.0, (mean_detour - 1.15) * 45.0) + max(0.0, (worst_detour - 1.7) * 28.0)
    detour_score = max(0.0, min(100.0, 100.0 - detour_pen))

    efficiency_score = max(0.0, min(100.0, 100.0 - repeat_pct * 1.5))

    ap_clear_r = max(28.0, min(layout.char_width, layout.char_height) * 0.12)
    violations = 0
    total_zones = 0
    for _, _, f_pts in layout.forbidden_zones:
        for fp in f_pts:
            total_zones += 1
            d_ap, _ = route_tree.query(fp, k=1)
            if float(d_ap) < ap_clear_r:
                violations += 1
    clarity_score = 100.0 if total_zones == 0 else max(0.0, 100.0 * (1.0 - violations / total_zones))

    total_score = (
        0.48 * shape_score
        + 0.24 * detour_score
        + 0.14 * efficiency_score
        + 0.14 * clarity_score
    )
    return {
        "score": max(0.0, min(100.0, total_score)),
        "shape_score": shape_score,
        "detour_score": detour_score,
        "mean_error_m": mean_err,
        "coverage_pct": cov,
        "aperture_violations": violations,
    }


def find_best_routes(
    net: RoadNetwork,
    text: str,
    target_km: float | None = None,
    layout_mode: str = "auto",
    top_k: int = 3,
) -> List[Dict[str, Any]]:
    """Multi-mode search -> per-glyph elastic block alignment -> Viterbi road snapping -> 4D ranking."""
    clean = sanitize_text(text)
    num_chars = sum(1 for c in clean if c != " ")
    orientations = detect_dominant_orientations(net, top_k=3)

    if target_km and target_km > 0:
        est_w = (target_km * 1000.0) / max(1.0, num_chars * 5.2)
        est_w = max(140.0, min(750.0, est_w))
        widths = [est_w * 0.85, est_w, est_w * 1.15]
    else:
        if num_chars <= 4:
            widths = [260.0, 380.0, 500.0]
        elif num_chars <= 6:
            widths = [240.0, 350.0, 460.0]
        else:
            widths = [280.0, 380.0, 460.0]

    def _collect_bends() -> List[float]:
        raw_b = [-36.0, -48.0, -28.0, 36.0]
        for i in range(len(orientations)):
            for j in range(i + 1, len(orientations)):
                diff = round(orientations[j] - orientations[i], 1)
                if 15.0 <= abs(diff) <= 60.0:
                    raw_b.insert(0, diff)
                    raw_b.insert(1, -diff)
        uniq: List[float] = []
        for b in raw_b:
            if all(abs(b - u) >= 6.0 for u in uniq):
                uniq.append(b)
        return uniq[:4]

    modes_to_try: List[Tuple[str, float]] = []
    if layout_mode == "single":
        modes_to_try.append(("single", 0.0))
    elif layout_mode == "stacked":
        modes_to_try.append(("stacked", 0.0))
    elif layout_mode == "bent":
        for b in _collect_bends():
            modes_to_try.append(("bent", b))
    elif layout_mode == "curved":
        for sweep in (-45.0, -65.0, -30.0, 45.0):
            modes_to_try.append(("curved", sweep))
    else:
        modes_to_try.append(("single", 0.0))
        if num_chars >= 4:
            modes_to_try.append(("curved", -42.0))
            modes_to_try.append(("curved", -62.0))
        if "-" in clean or " " in clean or num_chars >= 6:
            modes_to_try.append(("stacked", 0.0))
            for b in _collect_bends():
                modes_to_try.append(("bent", b))

    min_x, min_y = np.percentile(net.node_xy, 8, axis=0)
    max_x, max_y = np.percentile(net.node_xy, 92, axis=0)
    grid_n = 11
    xs = np.linspace(min_x, max_x, grid_n)
    ys = np.linspace(min_y, max_y, grid_n)
    centers: List[Point] = [(float(x), float(y)) for x in xs for y in ys]

    scored: List[CandidateScore] = []
    aspect = 1.38

    for mode, bend in modes_to_try:
        angles = orientations[:2] if mode in ("bent", "curved") else orientations
        for ang in angles:
            for cw in widths:
                ch = cw * aspect
                for cx, cy in centers:
                    layout = build_text_layout(
                        clean,
                        center=(cx, cy),
                        char_width=cw,
                        char_height=ch,
                        angle_deg=ang,
                        mode=mode,
                        bend_angle_deg=bend,
                    )
                    bx0, by0, bx1, by1 = layout.bbox
                    if (
                        bx0 < min_x - 350
                        or bx1 > max_x + 350
                        or by0 < min_y - 350
                        or by1 > max_y + 350
                    ):
                        continue
                    scored.append(_score_layout(net, layout))

    if not scored:
        fallback_w = min(280.0, net.radius_m * 0.25)
        layout = build_text_layout(
            clean,
            center=(0.0, 0.0),
            char_width=fallback_w,
            char_height=fallback_w * aspect,
            angle_deg=orientations[0] if orientations else 0.0,
            mode="single",
        )
        scored.append(_score_layout(net, layout))

    scored.sort(key=lambda c: c.score, reverse=True)

    # Local macro refinement around top diverse seeds
    refined: List[CandidateScore] = []
    seed_pool = _nms_candidates(scored, limit=8, min_sep_m=360.0, diversify_mode=True)
    for seed in seed_pool:
        best = seed
        scx, scy = seed.layout.anchor_center
        for dx in (-120.0, -60.0, 0.0, 60.0, 120.0):
            for dy in (-120.0, -60.0, 0.0, 60.0, 120.0):
                for da in (-3.0, 0.0, 3.0):
                    cand_layout = build_text_layout(
                        clean,
                        center=(scx + dx, scy + dy),
                        char_width=seed.layout.char_width,
                        char_height=seed.layout.char_height,
                        angle_deg=seed.layout.angle_deg + da,
                        mode=seed.layout.mode,
                        bend_angle_deg=seed.layout.bend_angle_deg,
                    )
                    cs = _score_layout(net, cand_layout)
                    if cs.score > best.score:
                        best = cs
        bcx, bcy = best.layout.anchor_center
        bw, bh = best.layout.char_width, best.layout.char_height
        ba, bb = best.layout.angle_deg, best.layout.bend_angle_deg
        bend_deltas = (-5.0, 0.0, 5.0) if best.layout.mode in ("bent", "curved") else (0.0,)
        for sw in (0.90, 1.0, 1.10):
            for sh in (0.88, 1.0, 1.12):
                for db in bend_deltas:
                    cand_layout = build_text_layout(
                        clean,
                        center=(bcx, bcy),
                        char_width=bw * sw,
                        char_height=bh * sh,
                        angle_deg=ba,
                        mode=best.layout.mode,
                        bend_angle_deg=bb + db,
                    )
                    cs = _score_layout(net, cand_layout)
                    if cs.score > best.score:
                        best = cs
        refined.append(best)

    refined.sort(key=lambda c: c.score, reverse=True)
    snap_pool = _nms_candidates(refined, limit=min(len(refined), top_k + 4), min_sep_m=260.0, diversify_mode=True)

    # Apply per-glyph elastic block alignment + real Viterbi road snapping, then rank by TRUE 4D quality!
    snapped_all: List[Dict[str, Any]] = []
    for cand in snap_pool:
        elastic_layout = elastic_align_layout(net, cand.layout)
        snapped_all.append(snap_layout_to_roads(net, elastic_layout, apply_elastic=False))

    snapped_all.sort(key=lambda r: r["score"], reverse=True)
    final_results = snapped_all[:top_k]
    for i, r in enumerate(final_results):
        r["rank"] = i + 1
        r["title"] = _mode_label(r["mode"], i + 1)
    return final_results


def _mode_label(mode: str, rank: int) -> str:
    names = {
        "single": "单行弹性贴路",
        "stacked": "双行弹性叠排",
        "bent": "折角弹性贴路",
        "curved": "弧线环路跟随",
    }
    return f"方案 {rank} · {names.get(mode, mode)}"


def _nms_candidates(
    candidates: Sequence[CandidateScore],
    limit: int,
    min_sep_m: float,
    diversify_mode: bool = False,
) -> List[CandidateScore]:
    chosen: List[CandidateScore] = []
    for cand in candidates:
        cx, cy = cand.layout.anchor_center
        too_close = False
        for ex in chosen:
            ex_x, ex_y = ex.layout.anchor_center
            same_mode = ex.layout.mode == cand.layout.mode
            dist = math.hypot(cx - ex_x, cy - ex_y)
            if same_mode and dist < min_sep_m:
                too_close = True
                break
            if not diversify_mode and dist < min_sep_m * 0.65:
                too_close = True
                break
        if not too_close:
            chosen.append(cand)
        if len(chosen) >= limit:
            break
    if not chosen and candidates:
        chosen.append(candidates[0])
    return chosen


def generate_gpx(name: str, route_latlon: Sequence[Sequence[float]]) -> str:
    """Export snapped route coordinates as a standard GPX 1.1 XML string."""
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    safe_name = escape(name)
    trkpts = "\n".join(
        f'      <trkpt lat="{lat:.6f}" lon="{lon:.6f}"></trkpt>'
        for lat, lon in route_latlon
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="GPS Text Route Planner" xmlns="http://www.topografix.com/GPX/1/1">
  <metadata>
    <name>{safe_name}</name>
    <time>{now_iso}</time>
  </metadata>
  <trk>
    <name>{safe_name}</name>
    <trkseg>
{trkpts}
    </trkseg>
  </trk>
</gpx>
"""
