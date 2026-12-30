"""Automated tests for glyphs, road snapping, GPX export, and Zhengzhou Beilonghu 2026-2027."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from backend.app import app
from backend.glyphs import build_text_layout, sanitize_text
from backend.matcher import generate_gpx


def test_sanitize_and_glyph_openings() -> None:
    assert sanitize_text(" 2026—2027 ") == "2026-2027"
    layout = build_text_layout("2026-2027", center=(0.0, 0.0), char_width=400, char_height=560, mode="bent", bend_angle_deg=-36)
    assert layout.mode == "bent"
    assert len(layout.ideal_polylines) == 9
    assert any(seg.kind == "glyph" and seg.char == "7" for seg in layout.segments)


def test_generate_gpx_valid_xml() -> None:
    xml_str = generate_gpx("Beilonghu 2026-2027", [[34.83, 113.72], [34.83, 113.73], [34.82, 113.74]])
    root = ET.fromstring(xml_str)
    assert root.tag.endswith("gpx")
    trkpts = [el for el in root.iter() if el.tag.endswith("trkpt")]
    assert len(trkpts) == 3


def test_api_zhengzhou_beilonghu_2026_2027() -> None:
    client = TestClient(app)

    # 1. Presets endpoint
    r_pre = client.get("/api/presets")
    assert r_pre.status_code == 200
    assert len(r_pre.json()["presets"]) >= 3

    # 2. Plan 2026-2027 on real Zhengzhou Beilonghu road network
    r_plan = client.post(
        "/api/plan",
        json={
            "lat": 34.8235,
            "lon": 113.7335,
            "text": "2026-2027",
            "radius_m": 3200,
            "layout_mode": "auto",
            "top_k": 3,
        },
    )
    assert r_plan.status_code == 200
    data = r_plan.json()
    assert data["network"]["nodes"] >= 200
    assert len(data["routes"]) == 3
    best = data["routes"][0]
    assert best["score"] >= 82.0
    assert best["repeat_pct"] <= 26.0
    assert best["max_detour_ratio"] <= 2.2
    assert 14.0 <= best["total_km"] <= 26.0
    assert len(best["route_latlon"]) > 50

    # 3. Interactive resnap endpoint (with elastic alignment enabled)
    p = best["params"]
    r_snap = client.post(
        "/api/snap",
        json={
            "origin_lat": 34.8235,
            "origin_lon": 113.7335,
            "radius_m": 3200,
            "text": "2026-2027",
            "center_lat": p["center_lat"],
            "center_lon": p["center_lon"],
            "char_width_m": p["char_width_m"],
            "char_height_m": p["char_height_m"],
            "angle_deg": p["angle_deg"],
            "bend_angle_deg": p["bend_angle_deg"],
            "mode": p["mode"],
            "elastic": True,
        },
    )
    assert r_snap.status_code == 200
    assert r_snap.json()["route"]["score"] >= 80.0

    # 4. Per-glyph box drag resnap endpoint (/api/snap-boxes)
    assert len(best["boxes"]) == 9
    moved_boxes = [dict(b) for b in best["boxes"]]
    moved_boxes[-1]["lon"] += 0.0012  # nudge the trailing '7' slightly east
    r_boxes = client.post(
        "/api/snap-boxes",
        json={
            "origin_lat": 34.8235,
            "origin_lon": 113.7335,
            "radius_m": 3200,
            "text": "2026-2027",
            "mode": p["mode"],
            "params": p,
            "boxes": moved_boxes,
        },
    )
    assert r_boxes.status_code == 200
    assert len(r_boxes.json()["route"]["route_latlon"]) > 50

    # 5. Waypoint drag / reroute endpoint (/api/reroute-waypoints)
    assert len(best["waypoints"]) >= 10
    edited_wps = [dict(w) for w in best["waypoints"]]
    edited_wps[3]["lat"] += 0.0008
    r_wp = client.post(
        "/api/reroute-waypoints",
        json={
            "origin_lat": 34.8235,
            "origin_lon": 113.7335,
            "radius_m": 3200,
            "text": "2026-2027",
            "waypoints": edited_wps,
            "base_meta": {"text": "2026-2027", "mode": p["mode"]},
        },
    )
    assert r_wp.status_code == 200
    wp_route = r_wp.json()["route"]
    assert wp_route["total_km"] > 5.0
    assert len(wp_route["waypoints"]) == len(edited_wps)

    # 6. GPX export endpoint
    r_gpx = client.post(
        "/api/export-gpx",
        json={"name": "zhengzhou_2026_2027", "route_latlon": best["route_latlon"]},
    )
    assert r_gpx.status_code == 200
    assert "<gpx" in r_gpx.text
