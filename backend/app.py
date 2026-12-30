"""FastAPI backend for the GPS Text Route Planner."""

from __future__ import annotations

import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .glyphs import CharBox, assemble_layout_from_boxes, build_text_layout, sanitize_text
from .matcher import (
    detect_dominant_orientations,
    find_best_routes,
    generate_gpx,
    reroute_from_waypoints,
    snap_layout_to_roads,
)
from .osm import PRESET_PLACES, RoadNetwork, build_road_network, geocode_place

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(title="GPS Text Route Planner", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Small in-memory LRU cache of built RoadNetwork graphs for instant interactive re-snapping
_NET_CACHE: "OrderedDict[tuple[float, float, int], RoadNetwork]" = OrderedDict()
_MAX_NET_CACHE = 8


def _get_network(lat: float, lon: float, radius_m: float) -> RoadNetwork:
    key = (round(lat, 3), round(lon, 3), int(round(radius_m / 200.0) * 200))
    if key in _NET_CACHE:
        _NET_CACHE.move_to_end(key)
        return _NET_CACHE[key]
    net = build_road_network(lat, lon, radius_m=radius_m)
    _NET_CACHE[key] = net
    while len(_NET_CACHE) > _MAX_NET_CACHE:
        _NET_CACHE.popitem(last=False)
    return net


class PlanRequest(BaseModel):
    lat: float = Field(..., ge=-85.0, le=85.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    text: str = Field(..., min_length=1, max_length=20)
    radius_m: float = Field(3200.0, ge=800.0, le=7000.0)
    target_km: Optional[float] = Field(None, ge=1.0, le=100.0)
    layout_mode: str = Field("auto", pattern="^(auto|single|stacked|bent|curved)$")
    top_k: int = Field(3, ge=1, le=5)


class SnapRequest(BaseModel):
    origin_lat: float = Field(..., ge=-85.0, le=85.0)
    origin_lon: float = Field(..., ge=-180.0, le=180.0)
    radius_m: float = Field(3200.0, ge=800.0, le=7000.0)
    text: str = Field(..., min_length=1, max_length=20)
    center_lat: float = Field(..., ge=-85.0, le=85.0)
    center_lon: float = Field(..., ge=-180.0, le=180.0)
    char_width_m: float = Field(..., ge=80.0, le=1500.0)
    char_height_m: float = Field(..., ge=100.0, le=2000.0)
    angle_deg: float = Field(0.0, ge=-180.0, le=180.0)
    bend_angle_deg: float = Field(0.0, ge=-90.0, le=90.0)
    mode: str = Field("single", pattern="^(single|stacked|bent|curved)$")
    elastic: bool = Field(True)


class BoxItem(BaseModel):
    index: int
    char: str = Field(..., min_length=1, max_length=2)
    lat: float = Field(..., ge=-85.0, le=85.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    width_m: float = Field(..., ge=60.0, le=1500.0)
    height_m: float = Field(..., ge=80.0, le=2000.0)
    angle_deg: float = Field(0.0, ge=-180.0, le=180.0)
    row: int = 0


class SnapBoxesRequest(BaseModel):
    origin_lat: float = Field(..., ge=-85.0, le=85.0)
    origin_lon: float = Field(..., ge=-180.0, le=180.0)
    radius_m: float = Field(3200.0, ge=800.0, le=7000.0)
    text: str = Field(..., min_length=1, max_length=20)
    mode: str = Field("bent", pattern="^(single|stacked|bent|curved)$")
    params: Dict[str, Any] = Field(default_factory=dict)
    boxes: List[BoxItem] = Field(..., min_length=1)


class WaypointItem(BaseModel):
    lat: float = Field(..., ge=-85.0, le=85.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    char: str = "•"
    kind: str = "manual"


class RerouteWaypointsRequest(BaseModel):
    origin_lat: float = Field(..., ge=-85.0, le=85.0)
    origin_lon: float = Field(..., ge=-180.0, le=180.0)
    radius_m: float = Field(3200.0, ge=800.0, le=7000.0)
    text: str = Field("", max_length=20)
    waypoints: List[WaypointItem] = Field(..., min_length=2)
    base_meta: Dict[str, Any] = Field(default_factory=dict)


class ExportGpxRequest(BaseModel):
    name: str = Field("gps-text-route", max_length=80)
    route_latlon: List[List[float]] = Field(..., min_length=2)


@app.get("/api/presets")
def api_presets() -> Dict[str, Any]:
    return {"presets": PRESET_PLACES}


@app.get("/api/geocode")
def api_geocode(q: str = Query(..., min_length=1, max_length=120)) -> Dict[str, Any]:
    try:
        results = geocode_place(q, limit=6)
        return {"query": q, "results": results}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"地理编码服务暂不可用：{exc}") from exc


@app.post("/api/plan")
def api_plan(req: PlanRequest) -> Dict[str, Any]:
    try:
        clean_text = sanitize_text(req.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    t0 = time.time()
    try:
        net = _get_network(req.lat, req.lon, req.radius_m)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    t_net = time.time() - t0

    t1 = time.time()
    routes = find_best_routes(
        net,
        clean_text,
        target_km=req.target_km,
        layout_mode=req.layout_mode,
        top_k=req.top_k,
    )
    t_match = time.time() - t1

    return {
        "text": clean_text,
        "origin": {"lat": req.lat, "lon": req.lon, "radius_m": req.radius_m},
        "network": {
            "nodes": net.graph.number_of_nodes(),
            "edges": net.graph.number_of_edges(),
            "dominant_orientations": detect_dominant_orientations(net, top_k=3),
            "cached": net.cached,
            "bbox": {
                "south": net.bbox_latlon[0],
                "west": net.bbox_latlon[1],
                "north": net.bbox_latlon[2],
                "east": net.bbox_latlon[3],
            },
        },
        "timing_sec": {
            "network": round(t_net, 2),
            "matching": round(t_match, 2),
            "total": round(t_net + t_match, 2),
        },
        "routes": routes,
    }


@app.post("/api/snap")
def api_snap(req: SnapRequest) -> Dict[str, Any]:
    try:
        clean_text = sanitize_text(req.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        net = _get_network(req.origin_lat, req.origin_lon, req.radius_m)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    cx, cy = net.proj.to_xy(req.center_lat, req.center_lon)
    layout = build_text_layout(
        clean_text,
        center=(cx, cy),
        char_width=req.char_width_m,
        char_height=req.char_height_m,
        angle_deg=req.angle_deg,
        mode=req.mode,
        bend_angle_deg=req.bend_angle_deg,
    )
    snapped = snap_layout_to_roads(net, layout, apply_elastic=req.elastic)
    snapped["rank"] = 0
    snapped["title"] = "自定义微调方案"
    return {"route": snapped}


@app.post("/api/snap-boxes")
def api_snap_boxes(req: SnapBoxesRequest) -> Dict[str, Any]:
    try:
        clean_text = sanitize_text(req.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        net = _get_network(req.origin_lat, req.origin_lon, req.radius_m)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    char_boxes: List[CharBox] = []
    for b in req.boxes:
        bx, by = net.proj.to_xy(b.lat, b.lon)
        char_boxes.append(
            CharBox(
                index=b.index,
                char=b.char,
                cx=bx,
                cy=by,
                width=b.width_m,
                height=b.height_m,
                angle_deg=b.angle_deg,
                row=b.row,
            )
        )

    avg_cx = sum(cb.cx for cb in char_boxes) / len(char_boxes)
    avg_cy = sum(cb.cy for cb in char_boxes) / len(char_boxes)
    avg_w = sum(cb.width for cb in char_boxes) / len(char_boxes)
    avg_h = sum(cb.height for cb in char_boxes) / len(char_boxes)

    layout = assemble_layout_from_boxes(
        text=clean_text,
        mode=req.mode,
        boxes=char_boxes,
        anchor_center=(avg_cx, avg_cy),
        char_width=float(req.params.get("char_width_m", avg_w)),
        char_height=float(req.params.get("char_height_m", avg_h)),
        angle_deg=float(req.params.get("angle_deg", char_boxes[0].angle_deg)),
        bend_angle_deg=float(req.params.get("bend_angle_deg", 0.0)),
    )
    snapped = snap_layout_to_roads(net, layout, apply_elastic=False)
    snapped["rank"] = 0
    snapped["title"] = "单字拖拽微调"
    return {"route": snapped}


@app.post("/api/reroute-waypoints")
def api_reroute_waypoints(req: RerouteWaypointsRequest) -> Dict[str, Any]:
    try:
        net = _get_network(req.origin_lat, req.origin_lon, req.radius_m)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    try:
        route = reroute_from_waypoints(
            net,
            [wp.model_dump() for wp in req.waypoints],
            text=req.text,
            base_route_meta=req.base_meta,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    route["rank"] = 0
    route["title"] = "手动拐点微调"
    return {"route": route}


@app.post("/api/export-gpx")
def api_export_gpx(req: ExportGpxRequest) -> Response:
    xml_data = generate_gpx(req.name, req.route_latlon)
    safe_filename = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in req.name) or "route"
    return Response(
        content=xml_data,
        media_type="application/gpx+xml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe_filename}.gpx"'},
    )


@app.middleware("http")
async def add_no_cache_for_dev_assets(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, must-revalidate"
    return response


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "index.html"))
