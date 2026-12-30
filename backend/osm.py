"""OpenStreetMap Nominatim geocoding, Overpass fetching, and OSMnx + Shapely road cleaning."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple

import networkx as nx
import numpy as np
import osmnx as ox
import requests
from scipy.spatial import cKDTree
from shapely.geometry import LineString

CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

USER_AGENT = "gps-text-route/2.0 (local-personal-tool)"

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

# Preference multiplier by highway class: strongly prefer clean urban street grids
# over winding park footpaths/alleys so GPS art letters stay crisp and runnable.
HIGHWAY_WEIGHT: Dict[str, float] = {
    "residential": 1.0,
    "tertiary": 1.0,
    "tertiary_link": 1.05,
    "secondary": 1.02,
    "secondary_link": 1.08,
    "unclassified": 1.02,
    "living_street": 1.05,
    "primary": 1.08,
    "primary_link": 1.15,
    "pedestrian": 1.35,
    "cycleway": 1.45,
    "service": 1.65,
    "footway": 1.85,
    "path": 2.10,
    "track": 2.20,
}

PRIMARY_GRID_HIGHWAYS = {
    "residential",
    "tertiary",
    "tertiary_link",
    "secondary",
    "secondary_link",
    "unclassified",
    "living_street",
    "primary",
    "primary_link",
}

ALLOWED_HIGHWAYS_REGEX = "^(" + "|".join(HIGHWAY_WEIGHT.keys()) + ")$"

PRESET_PLACES: List[Dict[str, Any]] = [
    {
        "name": "郑州北龙湖（原图同款区域）",
        "query": "郑州北龙湖",
        "lat": 34.8235,
        "lon": 113.7335,
        "default_text": "2026-2027",
        "radius_m": 3200,
    },
    {
        "name": "北京奥林匹克公园 / 亚运村",
        "query": "北京奥林匹克公园",
        "lat": 39.9929,
        "lon": 116.3965,
        "default_text": "2026",
        "radius_m": 2800,
    },
    {
        "name": "上海世纪公园 / 联洋",
        "query": "上海世纪公园",
        "lat": 31.2210,
        "lon": 121.5530,
        "default_text": "2026",
        "radius_m": 2800,
    },
    {
        "name": "成都金融城 / 锦城湖",
        "query": "成都金融城",
        "lat": 30.5785,
        "lon": 104.0695,
        "default_text": "2026",
        "radius_m": 2800,
    },
    {
        "name": "纽约曼哈顿中城",
        "query": "Midtown Manhattan",
        "lat": 40.7549,
        "lon": -73.9840,
        "default_text": "2026",
        "radius_m": 2500,
    },
]


@dataclass
class LocalProjection:
    lat0: float
    lon0: float

    def to_xy(self, lat: float, lon: float) -> Tuple[float, float]:
        x = (lon - self.lon0) * math.cos(math.radians(self.lat0)) * 111320.0
        y = (lat - self.lat0) * 110540.0
        return (x, y)

    def to_latlon(self, x: float, y: float) -> Tuple[float, float]:
        lat = self.lat0 + y / 110540.0
        lon = self.lon0 + x / (math.cos(math.radians(self.lat0)) * 111320.0)
        return (lat, lon)


@dataclass
class RoadNetwork:
    proj: LocalProjection
    graph: nx.Graph
    node_ids: List[int]
    node_xy: np.ndarray
    node_tree: cKDTree
    junction_ids: List[int]
    junction_xy: np.ndarray
    junction_tree: cKDTree
    sample_xy: np.ndarray
    sample_tree: cKDTree
    bbox_latlon: Tuple[float, float, float, float]
    radius_m: float
    cached: bool
    consolidated: bool = True


def geocode_place(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    q = query.strip()
    if not q:
        return []

    preset_hits = []
    for p in PRESET_PLACES:
        if q in p["name"] or q in p["query"] or p["query"] in q:
            preset_hits.append(
                {
                    "display_name": p["name"],
                    "lat": p["lat"],
                    "lon": p["lon"],
                    "source": "preset",
                }
            )

    cache_key = hashlib.sha1(f"geo:{q}:{limit}".encode("utf-8")).hexdigest()[:16]
    cache_file = CACHE_DIR / f"geo_{cache_key}.json"
    if cache_file.exists():
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        return _merge_geocode_results(preset_hits, data, limit)

    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": q, "format": "json", "limit": limit, "accept-language": "zh-CN,en"},
            headers={"User-Agent": USER_AGENT},
            timeout=12,
        )
        resp.raise_for_status()
        raw = resp.json()
        parsed = [
            {
                "display_name": item.get("display_name", q),
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
                "source": "nominatim",
            }
            for item in raw
        ]
        cache_file.write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
        return _merge_geocode_results(preset_hits, parsed, limit)
    except Exception:
        if preset_hits:
            return preset_hits
        raise


def _merge_geocode_results(
    presets: List[Dict[str, Any]],
    remote: List[Dict[str, Any]],
    limit: int,
) -> List[Dict[str, Any]]:
    merged = list(presets)
    for item in remote:
        if not any(
            math.hypot(item["lat"] - m["lat"], item["lon"] - m["lon"]) < 0.005
            for m in merged
        ):
            merged.append(item)
    return merged[:limit]


def _compute_bbox(lat: float, lon: float, radius_m: float) -> Tuple[float, float, float, float]:
    dlat = radius_m / 110540.0
    dlon = radius_m / (math.cos(math.radians(lat)) * 111320.0)
    return (lat - dlat, lon - dlon, lat + dlat, lon + dlon)


def fetch_overpass_roads(
    lat: float,
    lon: float,
    radius_m: float = 3000.0,
) -> Tuple[Dict[str, Any], Tuple[float, float, float, float], bool]:
    lat_r = round(lat, 3)
    lon_r = round(lon, 3)
    rad_r = int(round(radius_m / 200.0) * 200)
    bbox = _compute_bbox(lat_r, lon_r, rad_r)
    cache_key = hashlib.sha1(f"osm:{lat_r}:{lon_r}:{rad_r}".encode("utf-8")).hexdigest()[:16]
    cache_file = CACHE_DIR / f"osm_{cache_key}.json"

    if cache_file.exists():
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        return data, bbox, True

    south, west, north, east = bbox
    query = (
        f"[out:json][timeout:25];"
        f'way["highway"~"{ALLOWED_HIGHWAYS_REGEX}"]["access"!~"^(private|no)$"]'
        f"({south:.5f},{west:.5f},{north:.5f},{east:.5f});"
        f"(._;>;);out body;"
    )

    last_err: Exception | None = None
    for endpoint in OVERPASS_ENDPOINTS:
        try:
            resp = requests.post(
                endpoint,
                data={"data": query},
                headers={"User-Agent": USER_AGENT},
                timeout=28,
            )
            if resp.status_code == 200 and resp.text.lstrip().startswith("{"):
                data = resp.json()
                if data.get("elements"):
                    cache_file.write_text(json.dumps(data), encoding="utf-8")
                    return data, bbox, False
        except Exception as exc:
            last_err = exc
            continue

    raise RuntimeError(f"无法从 OpenStreetMap Overpass 拉取路网数据，请稍后重试（{last_err}）")


def _extract_edge_attr(val: Any, default: Any) -> Any:
    if isinstance(val, list):
        return val[0] if val else default
    return val if val is not None else default


def _orient_coords_uv(
    coords: List[Tuple[float, float]],
    ux: float,
    uy: float,
    vx: float,
    vy: float,
) -> List[Tuple[float, float]]:
    """Ensure edge coordinate polyline starts near u and ends near v."""
    if len(coords) < 2:
        return [(ux, uy), (vx, vy)]
    d_fwd = math.hypot(coords[0][0] - ux, coords[0][1] - uy) + math.hypot(coords[-1][0] - vx, coords[-1][1] - vy)
    d_rev = math.hypot(coords[0][0] - vx, coords[0][1] - vy) + math.hypot(coords[-1][0] - ux, coords[-1][1] - uy)
    ordered = list(coords) if d_fwd <= d_rev else list(reversed(coords))
    ordered[0] = (ux, uy)
    ordered[-1] = (vx, vy)
    return ordered


def _sample_polyline(coords: List[Tuple[float, float]], step_m: float = 35.0) -> List[Tuple[float, float]]:
    """Sample interior points along a polyline for accurate corridor & aperture evaluation."""
    if len(coords) < 2:
        return list(coords)
    line = LineString(coords)
    total = line.length
    if total < 1.0:
        return [coords[0]]
    n = max(2, int(math.ceil(total / step_m)))
    return [(float(p.x), float(p.y)) for p in (line.interpolate(i / n, normalized=True) for i in range(n + 1))]


def build_road_network(
    lat: float,
    lon: float,
    radius_m: float = 3000.0,
    raw_osm: Dict[str, Any] | None = None,
) -> RoadNetwork:
    """Build a topology-cleaned, dual-carriageway-consolidated road graph via OSMnx + Shapely."""
    if raw_osm is None:
        raw_osm, bbox, cached = fetch_overpass_roads(lat, lon, radius_m)
    else:
        bbox = _compute_bbox(lat, lon, radius_m)
        cached = True

    proj = LocalProjection(lat0=lat, lon0=lon)
    nodes_raw: Dict[int, Tuple[float, float]] = {}
    ways_raw: List[Dict[str, Any]] = []

    for el in raw_osm.get("elements", []):
        if el.get("type") == "node":
            lat_n, lon_n = float(el["lat"]), float(el["lon"])
            nodes_raw[el["id"]] = proj.to_xy(lat_n, lon_n)
        elif el.get("type") == "way":
            ways_raw.append(el)

    # 1. Build a projected MultiDiGraph compatible with osmnx.simplify_graph & consolidate_intersections
    mdg = nx.MultiDiGraph(crs="EPSG:3857")
    for way in ways_raw:
        tags = way.get("tags", {})
        hw = tags.get("highway", "unclassified")
        if hw not in HIGHWAY_WEIGHT or tags.get("area") == "yes" or tags.get("foot") == "no":
            continue
        w_mul = HIGHWAY_WEIGHT[hw]
        road_name = tags.get("name", "")
        nds = way.get("nodes", [])
        for u, v in zip(nds[:-1], nds[1:]):
            if u not in nodes_raw or v not in nodes_raw or u == v:
                continue
            xu, yu = nodes_raw[u]
            xv, yv = nodes_raw[v]
            length = math.hypot(xv - xu, yv - yu)
            if length < 0.5:
                continue
            if u not in mdg:
                mdg.add_node(u, x=xu, y=yu)
            if v not in mdg:
                mdg.add_node(v, x=xv, y=yv)
            geom_uv = LineString([(xu, yu), (xv, yv)])
            geom_vu = LineString([(xv, yv), (xu, yu)])
            mdg.add_edge(u, v, length=length, highway=hw, weight_mul=w_mul, name=road_name, geometry=geom_uv)
            mdg.add_edge(v, u, length=length, highway=hw, weight_mul=w_mul, name=road_name, geometry=geom_vu)

    if mdg.number_of_nodes() == 0:
        raise RuntimeError("该位置附近未找到可用步行/骑行道路，请尝试扩大半径或换一个城区位置。")

    # Keep largest connected component prior to topological simplification
    largest_cc = max(nx.weakly_connected_components(mdg), key=len)
    mdg = mdg.subgraph(largest_cc).copy()

    # 2. OSMnx topological simplification (collapses degree-2 shape nodes into LineString geometries)
    #    followed by Shapely buffer intersection consolidation (merges dual-carriageway crossings
    #    within 28m and trims dead-end stubs!).
    consolidated_ok = True
    try:
        gs = ox.simplify_graph(mdg)
        gc = ox.consolidate_intersections(
            gs,
            tolerance=28.0,
            rebuild_graph=True,
            dead_ends=False,
            reconnect_edges=True,
        )
    except Exception:
        consolidated_ok = False
        gc = mdg

    # 3. Convert consolidated MultiDiGraph into a clean, deduplicated undirected Graph
    #    preserving full Shapely LineString geometry for curved-road fidelity.
    g = nx.Graph()
    for nid, attrs in gc.nodes(data=True):
        nx_x = float(attrs["x"])
        nx_y = float(attrs["y"])
        nlat, nlon = proj.to_latlon(nx_x, nx_y)
        g.add_node(nid, x=nx_x, y=nx_y, lat=nlat, lon=nlon)

    for u, v, data in gc.edges(data=True):
        if u == v:
            continue
        ux, uy = g.nodes[u]["x"], g.nodes[u]["y"]
        vx, vy = g.nodes[v]["x"], g.nodes[v]["y"]

        geom = data.get("geometry")
        if isinstance(geom, LineString) and len(geom.coords) >= 2:
            raw_coords = [(float(c[0]), float(c[1])) for c in geom.coords]
        else:
            raw_coords = [(ux, uy), (vx, vy)]
        coords_uv = _orient_coords_uv(raw_coords, ux, uy, vx, vy)
        line = LineString(coords_uv)
        length = float(line.length)
        if length < 1.0:
            continue

        hw_val = _extract_edge_attr(data.get("highway"), "unclassified")
        # When simplify_graph aggregates multiple segments, prefer the best (lowest weight_mul) street class
        raw_hws = data.get("highway")
        if isinstance(raw_hws, list) and raw_hws:
            hw_val = min(raw_hws, key=lambda h: HIGHWAY_WEIGHT.get(str(h), 1.5))
        weight_mul = HIGHWAY_WEIGHT.get(str(hw_val), 1.2)
        name_val = str(_extract_edge_attr(data.get("name"), ""))

        # Parallel-edge deduplication: when dual-carriageway lanes collapse onto the same (u, v),
        # keep the cleaner, straighter primary centerline edge.
        if g.has_edge(u, v):
            ex = g[u][v]
            # Prefer better road class, or shorter/straighter edge among same class
            if (weight_mul < ex["weight_mul"] - 0.05) or (
                abs(weight_mul - ex["weight_mul"]) <= 0.05 and length < ex["length"]
            ):
                sample_pts = _sample_polyline(coords_uv, step_m=35.0)
                mid = line.interpolate(0.5, normalized=True)
                g[u][v].update(
                    length=length,
                    weight_mul=weight_mul,
                    highway=str(hw_val),
                    name=name_val,
                    u_ref=u,
                    coords_xy=coords_uv,
                    sample_pts=sample_pts,
                    mx=float(mid.x),
                    my=float(mid.y),
                )
        else:
            sample_pts = _sample_polyline(coords_uv, step_m=35.0)
            mid = line.interpolate(0.5, normalized=True)
            g.add_edge(
                u,
                v,
                length=length,
                weight_mul=weight_mul,
                highway=str(hw_val),
                name=name_val,
                u_ref=u,
                coords_xy=coords_uv,
                sample_pts=sample_pts,
                mx=float(mid.x),
                my=float(mid.y),
            )

    if g.number_of_nodes() == 0:
        raise RuntimeError("路网清洗后无可用连通道路，请扩大搜索半径或更换区域。")

    largest_clean = max(nx.connected_components(g), key=len)
    g = g.subgraph(largest_clean).copy()

    node_ids = list(g.nodes())
    node_xy = np.array([[g.nodes[n]["x"], g.nodes[n]["y"]] for n in node_ids], dtype=np.float64)
    node_tree = cKDTree(node_xy)

    junction_ids = [n for n in node_ids if g.degree(n) >= 3]
    if len(junction_ids) < 10:
        junction_ids = node_ids
    junction_xy = np.array(
        [[g.nodes[n]["x"], g.nodes[n]["y"]] for n in junction_ids], dtype=np.float64
    )
    junction_tree = cKDTree(junction_xy)

    # Dense street-grid point cloud sampled strictly along real Shapely street geometries
    samples: List[Tuple[float, float]] = []
    for _, _, data in g.edges(data=True):
        if data["highway"] not in PRIMARY_GRID_HIGHWAYS:
            continue
        samples.extend(_sample_polyline(data["coords_xy"], step_m=22.0))

    if len(samples) < 80:
        for _, _, data in g.edges(data=True):
            samples.extend(_sample_polyline(data["coords_xy"], step_m=22.0))

    sample_xy = np.array(samples, dtype=np.float64)
    sample_tree = cKDTree(sample_xy)

    return RoadNetwork(
        proj=proj,
        graph=g,
        node_ids=node_ids,
        node_xy=node_xy,
        node_tree=node_tree,
        junction_ids=junction_ids,
        junction_xy=junction_xy,
        junction_tree=junction_tree,
        sample_xy=sample_xy,
        sample_tree=sample_tree,
        bbox_latlon=bbox,
        radius_m=radius_m,
        cached=cached,
        consolidated=consolidated_ok,
    )


def edge_coords_directed(g: nx.Graph, u: int, v: int) -> List[Tuple[float, float]]:
    """Return the Shapely-preserved XY coordinate polyline of edge (u, v) oriented from u -> v."""
    ed = g[u][v]
    coords = ed.get("coords_xy")
    if not coords:
        return [(g.nodes[u]["x"], g.nodes[u]["y"]), (g.nodes[v]["x"], g.nodes[v]["y"])]
    if ed.get("u_ref") == u:
        return list(coords)
    return list(reversed(coords))
