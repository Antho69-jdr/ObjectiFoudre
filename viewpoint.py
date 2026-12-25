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
    jobs = [(LIDAR_GROUND, 500, 1000)] + [(surface or TERRAIN, half, px) for half, px, surface in LEVELS]
    with ThreadPoolExecutor(3) as pool:
        ground, *levels = pool.map(lambda j: fetch_grid(j[0], lon, lat, j[1], j[2]), jobs)

    def fill(top: Grid, half: float, px: int) -> float:
        holes = np.isnan(top.z)
        if holes.any():
            top.z[holes] = fetch_grid(TERRAIN, lon, lat, half, px).z[holes]
        return 1.0 - float(holes.mean())

    fill(ground, 500, 1000)
    coverage = min(fill(grid, half, px) for grid, (half, px, surface) in zip(levels, LEVELS) if surface)
    return {"levels": levels, "ground": ground, "lidar_coverage": coverage}


def trace(terrain: dict, lon: float, lat: float, azimuths, thin: int = 1) -> dict:
    """Lance un rayon par azimut. Renvoie les échantillons, ce qui est visible et l'horizon."""
    azimuths = np.asarray(azimuths, dtype=float)
    ground = float(terrain["ground"].sample(lon, lat))
    if math.isnan(ground):
        raise ValueError("Altitude inconnue à cet endroit.")
    eye, start = ground + EYE_M, NEAR_IGNORE_M
    legs = []
    for grid in terrain["levels"]:
        legs.append(np.arange(start, grid.half_m * 0.98, grid.step_m * thin))
        start = grid.half_m * 0.98
    d = np.concatenate(legs)
    drop = (1 - REFRACTION) * d * d / (2 * EARTH_M)
    zs, seen, tops = [], [], []
    for i in range(0, len(azimuths), 60):   # par paquets, pour limiter la mémoire
        az = azimuths[i:i + 60, None]
        z = np.concatenate([grid.sample(*destination(lon, lat, az, leg[None, :]))
                            for grid, leg in zip(terrain["levels"], legs)], axis=1).astype("float32")
        slope = (z - eye - drop) / d
        slope[np.isnan(slope)] = -np.inf
        top = np.maximum.accumulate(slope, axis=1)
        zs.append(z)
        seen.append((slope >= top) & np.isfinite(slope))
        tops.append(top[:, -1])
    visible = np.concatenate(seen)
    last = visible.shape[1] - 1 - np.argmax(visible[:, ::-1], axis=1)
    return {"azimuths": azimuths, "d": d, "z": np.concatenate(zs), "visible": visible, "ground": ground,
            "depth": np.where(visible.any(axis=1), d[last], 0.0),
            "horizon_deg": np.degrees(np.arctan(np.concatenate(tops)))}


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


def visible_overlay(ray: dict, lon: float, lat: float, half_m: float = 20000, px: int = 800) -> tuple[bytes, list]:
    """Image PNG transparente des zones visibles, avec ses coins [ouest, sud, est, nord]."""
    dlat = half_m / M_PER_DEG
    dlon = dlat / math.cos(math.radians(lat))
    c = (np.arange(px) + 0.5) / px * 2 * half_m - half_m
    x, y = np.meshgrid(c, -c)
    dist = np.hypot(x, y)
    n = len(ray["azimuths"])
    row = np.round(np.degrees(np.arctan2(x, y)) % 360 / 360 * n).astype(int) % n
    half_px = half_m / px
    lo = np.searchsorted(ray["d"], dist - half_px)
    hi = np.searchsorted(ray["d"], dist + half_px)
    # nombre d'échantillons visibles traversés par le pixel
    count = np.zeros((n, len(ray["d"]) + 1), dtype="int32")
    np.cumsum(ray["visible"], axis=1, out=count[:, 1:])
    seen = (count[row, hi] > count[row, lo]) & (dist <= half_m)
    image = Image.fromarray(seen.astype("uint8"), mode="P")
    image.putpalette([0, 0, 0, 196, 0, 122])
    out = io.BytesIO()
    image.save(out, "PNG", transparency=0, bits=1)
    return out.getvalue(), [lon - dlon, lat - dlat, lon + dlon, lat + dlat]
