"""Mesures d'un point de vue : champ de vision (°), profondeur (m) et dénivelé (m).

Le relief vient de l'IGN (WMS), en quatre dalles de plus en plus larges autour du point :
LiDAR HD avec arbres et bâti jusqu'à 10 km, puis terrain nu jusqu'à 200 km.
"""
from __future__ import annotations

import io
import math
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
from PIL import Image

WMS_URL = "https://data.geopf.fr/wms-r/wms"
LIDAR_SURFACE = "IGNF_LIDAR-HD_MNS_ELEVATION.ELEVATIONGRIDCOVERAGE.LAMB93"
LIDAR_GROUND = "IGNF_LIDAR-HD_MNT_ELEVATION.ELEVATIONGRIDCOVERAGE.LAMB93"
TERRAIN = "ELEVATION.ELEVATIONGRIDCOVERAGE.HIGHRES"

EARTH_M = 6371000.0
REFRACTION = 0.13
M_PER_DEG = math.pi * EARTH_M / 180
EYE_M = 1.6
NEAR_IGNORE_M = 3.0
OPEN_DEPTH_M = 5000.0     # une direction est « dégagée » si on y voit au moins à cette distance
MAX_GAP_DEG = 3.0         # un obstacle plus étroit ne coupe pas un secteur
RELIEF_RADIUS_M = 10000.0  # rayon dans lequel on mesure le dénivelé
# (demi-largeur en m, pixels, couche avec arbres et bâti ou None)
LEVELS = ((500, 1000, LIDAR_SURFACE), (10000, 2000, LIDAR_SURFACE),
          (40000, 2000, None), (200000, 2000, None))
COMPASS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO")


@dataclass
class Grid:
    """Dalle d'altitudes en lon/lat, ligne 0 au nord. NaN = pas de donnée."""
    z: np.ndarray
    west: float
    south: float
    east: float
    north: float
    half_m: float

    @property
    def step_m(self) -> float:
        return 2 * self.half_m / self.z.shape[0]

    def sample(self, lon, lat):
        rows, cols = self.z.shape
        col = np.floor((np.asarray(lon) - self.west) / (self.east - self.west) * cols).astype(int)
        row = np.floor((self.north - np.asarray(lat)) / (self.north - self.south) * rows).astype(int)
        inside = (col >= 0) & (col < cols) & (row >= 0) & (row < rows)
        out = self.z[row.clip(0, rows - 1), col.clip(0, cols - 1)]
        return np.where(inside, out, np.nan)


def cardinal(azimuth: float) -> str:
    return COMPASS[int(azimuth % 360 / 22.5 + 0.5) % 16]


def destination(lon: float, lat: float, azimuth, distance):
    """Point d'arrivée sur la sphère. Accepte des tableaux."""
    a, b = np.asarray(distance) / EARTH_M, np.radians(azimuth)
    la = math.radians(lat)
    la2 = np.arcsin(math.sin(la) * np.cos(a) + math.cos(la) * np.sin(a) * np.cos(b))
    dlo = np.arctan2(np.sin(b) * np.sin(a) * math.cos(la), np.cos(a) - math.sin(la) * np.sin(la2))
    return lon + np.degrees(dlo), np.degrees(la2)


def fetch_grid(layer: str, lon: float, lat: float, half_m: float, px: int) -> Grid:
    dlat = half_m / M_PER_DEG
    dlon = dlat / math.cos(math.radians(lat))
    west, south, east, north = lon - dlon, lat - dlat, lon + dlon, lat + dlat
    query = urllib.parse.urlencode({
        "SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": layer, "STYLES": "",
        "CRS": "EPSG:4326", "BBOX": f"{south},{west},{north},{east}",
        "WIDTH": px, "HEIGHT": px, "FORMAT": "image/geotiff"})
    request = urllib.request.Request(f"{WMS_URL}?{query}", headers={"User-Agent": "ObjectifFoudre"})
    with urllib.request.urlopen(request, timeout=90) as response:
        z = np.array(Image.open(io.BytesIO(response.read())), dtype="float32")
    z[(z < -100) | (z > 5000)] = np.nan
    return Grid(z, west, south, east, north, half_m)


def load_terrain(lon: float, lat: float) -> dict:
    """Télécharge les dalles. Là où le LiDAR HD manque, on complète avec le terrain nu."""
    jobs = {"ground": (LIDAR_GROUND, 500, 1000)}
    for i, (half, px, surface) in enumerate(LEVELS):
        if surface:
            jobs[f"surface{i}"] = (surface, half, px)
        jobs[f"terrain{i}"] = (TERRAIN, half, px)
    with ThreadPoolExecutor(3) as pool:
        futures = {k: pool.submit(fetch_grid, v[0], lon, lat, v[1], v[2]) for k, v in jobs.items()}
        got = {k: f.result() for k, f in futures.items()}

    def filled(top: Grid, base: Grid) -> Grid:
        top.z = np.where(np.isnan(top.z), base.z, top.z)
        return top

    levels, coverage = [], 1.0
    for i, (_, _, surface) in enumerate(LEVELS):
        base = got[f"terrain{i}"]
        if surface:
            top = got[f"surface{i}"]
            coverage = min(coverage, float(np.mean(~np.isnan(top.z))))
            base = filled(top, base)
        levels.append(base)
    return {"levels": levels, "ground": filled(got["ground"], got["terrain0"]),
            "lidar_coverage": coverage}


def trace(terrain: dict, lon: float, lat: float, azimuths, thin: int = 1) -> dict:
    """Lance un rayon par azimut. Renvoie les échantillons, ce qui est visible et l'horizon."""
    azimuths = np.asarray(azimuths, dtype=float)
    ground = float(terrain["ground"].sample(lon, lat))
    if math.isnan(ground):
        raise ValueError("Altitude inconnue à cet endroit.")
    eye, start = ground + EYE_M, NEAR_IGNORE_M
    ds, zs = [], []
    for grid in terrain["levels"]:
        d = np.arange(start, grid.half_m * 0.98, grid.step_m * thin)
        lo, la = destination(lon, lat, azimuths[:, None], d[None, :])
        ds.append(d)
        zs.append(grid.sample(lo, la))
        start = grid.half_m * 0.98
    d, z = np.concatenate(ds), np.concatenate(zs, axis=1)
    slope = (z - eye - (1 - REFRACTION) * d * d / (2 * EARTH_M)) / d
    slope = np.where(np.isnan(slope), -np.inf, slope)
    top = np.maximum.accumulate(slope, axis=1)
    visible = (slope >= top) & np.isfinite(slope)
    last = visible.shape[1] - 1 - np.argmax(visible[:, ::-1], axis=1)
    return {"azimuths": azimuths, "d": d, "z": z, "visible": visible, "ground": ground,
            "depth": np.where(visible.any(axis=1), d[last], 0.0),
            "horizon_deg": np.degrees(np.arctan(top[:, -1]))}


def open_sectors(is_open, step: float, max_gap_deg: float = MAX_GAP_DEG) -> list[tuple[float, float]]:
    """Secteurs dégagés (azimut de départ, largeur en °), du plus large au plus étroit."""
    ok = np.asarray(is_open, dtype=bool).copy()
    n = len(ok)
    if ok.all():
        return [(0.0, 360.0)]
    if not ok.any():
        return []

    def runs(mask):
        starts = [i for i in range(n) if mask[i] and not mask[i - 1]]
        return [(s, next(k for k in range(1, n + 1) if not mask[(s + k) % n])) for s in starts]

    for s, length in runs(~ok):
        if length * step <= max_gap_deg:
            ok[[(s + k) % n for k in range(length)]] = True
    if ok.all():
        return [(0.0, 360.0)]
    return sorted(((s * step, length * step) for s, length in runs(ok)), key=lambda r: -r[1])


def measure(terrain: dict, lon: float, lat: float, step_deg: float = 0.5) -> dict:
    ray = trace(terrain, lon, lat, np.arange(0, 360, step_deg))
    is_open = ray["depth"] >= OPEN_DEPTH_M
    sectors = open_sectors(is_open, step_deg)
    d = ray["d"]
    near = d <= RELIEF_RADIUS_M
    # chaque échantillon représente une surface proportionnelle à distance × pas
    area = np.where(ray["visible"][:, near], (d * np.gradient(d))[near], 0.0)
    z = np.nan_to_num(ray["z"][:, near])
    mean_seen = low_seen = ray["ground"]
    if area.sum():
        mean_seen = float((area * z).sum() / area.sum())
        # point bas : 5 % de la surface vue est plus basse, pour ignorer les creux isolés
        order = np.argsort(z, axis=None)
        share = np.cumsum(area.ravel()[order]) / area.sum()
        low_seen = float(z.ravel()[order][np.searchsorted(share, 0.05)])
    return {"lon": lon, "lat": lat, "altitude_m": ray["ground"],
            "open_total_deg": float(is_open.sum() * step_deg),
            "sectors": sectors,
            "depth_median_m": float(np.median(ray["depth"])),
            "depth_max_m": float(ray["depth"].max()),
            "depth_max_azimuth": float(ray["azimuths"][ray["depth"].argmax()]),
            "drop_m": ray["ground"] - low_seen,
            "height_above_mean_m": ray["ground"] - mean_seen,
            "lidar_coverage": terrain["lidar_coverage"], "ray": ray}


def best_spot(terrain: dict, lon: float, lat: float, radius_m: float = 60.0, step_m: float = 5.0):
    """Meilleur emplacement à pied autour du point, hors arbres et bâtiments."""
    best, k = None, int(radius_m / step_m)
    for i in range(-k, k + 1):
        for j in range(-k, k + 1):
            dist = math.hypot(i, j) * step_m
            if dist > radius_m:
                continue
            lo, la = destination(lon, lat, math.degrees(math.atan2(i, j)), dist)
            lo, la = float(lo), float(la)
            clutter = terrain["levels"][0].sample(lo, la) - terrain["ground"].sample(lo, la)
            if not clutter < 0.5:
                continue
            depth = trace(terrain, lo, la, np.arange(0, 360, 5), thin=4)["depth"]
            score = ((depth >= OPEN_DEPTH_M).sum(), np.log(np.maximum(depth, 1)).mean())
            if best is None or score > best[0]:
                best = (score, lo, la, dist)
    return None if best is None else best[1:]


def landmark_visible(terrain: dict, lon: float, lat: float, target_lon: float, target_lat: float,
                     target_alt_m: float) -> dict:
    """Un sommet connu est-il visible ? Marge en degrés au-dessus de ce qui le masque."""
    p1, p2, dl = math.radians(lat), math.radians(target_lat), math.radians(target_lon - lon)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    dist = 2 * EARTH_M * math.asin(math.sqrt(a))
    azimuth = math.degrees(math.atan2(math.sin(dl) * math.cos(p2),
                                      math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl))) % 360
    ray = trace(terrain, lon, lat, [azimuth])
    d, eye = ray["d"], ray["ground"] + EYE_M
    before = d < dist * 0.97
    slope = (ray["z"][0] - eye - (1 - REFRACTION) * d * d / (2 * EARTH_M)) / d
    mask = math.degrees(math.atan(np.nanmax(slope[before])))
    angle = math.degrees(math.atan((target_alt_m - eye - (1 - REFRACTION) * dist ** 2 / (2 * EARTH_M)) / dist))
    return {"visible": angle > mask, "margin_deg": angle - mask, "azimuth": azimuth, "distance_m": dist}
