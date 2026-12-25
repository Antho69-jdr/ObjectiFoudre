"""Objectif foudre : mesure d'un point de vue en touchant la carte."""
from __future__ import annotations

import ctypes
import threading
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import store
import viewpoint

STATIC = Path(__file__).parent / "static"
VERSION = 1          # à augmenter quand le calcul change : les anciens résultats sont ignorés
MAX_WAITING = 4      # au-delà, on refuse plutôt que de faire attendre plusieurs minutes

app = FastAPI(title="Objectif foudre", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

_compute = threading.Lock()   # un calcul à la fois : borne la mémoire et les requêtes à l'IGN
_waiting = threading.Semaphore(MAX_WAITING)


def _release_memory() -> None:
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def compute(lon: float, lat: float) -> tuple[dict, bytes]:
    terrain = viewpoint.load_terrain(lon, lat)
    if np.isnan(terrain["ground"].sample(lon, lat)):
        raise ValueError("Aucun relief connu ici. Touche un point sur la terre ferme, en France.")
    spot = viewpoint.best_spot(terrain, lon, lat)
    if spot is None:
        raise ValueError("Cet endroit est couvert d'arbres ou de bâtiments. Touche un point plus dégagé.")
    spot_lon, spot_lat, moved = spot
    m = viewpoint.measure(terrain, spot_lon, spot_lat)
    ray = m["ray"]
    overlay, bounds = viewpoint.visible_overlay(ray, spot_lon, spot_lat)
    result = {
        "lon": round(spot_lon, 6), "lat": round(spot_lat, 6), "moved_m": round(moved),
        "altitude_m": round(m["altitude_m"]),
        "field_deg": round(m["sectors"][0][1]) if m["sectors"] else 0,
        "field_from": m["sectors"][0][0] if m["sectors"] else None,
        "field_total_deg": round(m["open_total_deg"]),
        "depth_max_m": round(m["depth_max_m"]), "depth_max_azimuth": m["depth_max_azimuth"],
        "drop_m": round(m["drop_m"]),
        "lidar_coverage": round(m["lidar_coverage"], 2),
        "open_depth_m": viewpoint.OPEN_DEPTH_M,
        "horizon_deg": np.round(ray["horizon_deg"], 1).tolist(),
        "depth_m": np.round(ray["depth"]).astype(int).tolist(),
        "overlay_bounds": bounds,
    }
    return result, overlay


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/viewpoint")
def get_viewpoint(lon: float = Query(ge=-5.5, le=9.8), lat: float = Query(ge=41.2, le=51.3)) -> dict:
    point_id = f"v{VERSION}_{lon:.4f}_{lat:.4f}"
    lon, lat = round(lon, 4), round(lat, 4)
    if hit := store.get(point_id):
        return {"id": point_id, **hit}
    if not _waiting.acquire(blocking=False):
        raise HTTPException(503, "Trop de calculs en cours. Réessaie dans une minute.")
    try:
        with _compute:
            if hit := store.get(point_id):
                return {"id": point_id, **hit}
            try:
                result, overlay = compute(lon, lat)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            except OSError as error:
                raise HTTPException(502, "L'IGN ne répond pas. Réessaie dans quelques minutes.") from error
            finally:
                _release_memory()
            store.put(point_id, result, overlay)
            return {"id": point_id, **result}
    finally:
        _waiting.release()


@app.get("/api/viewpoint/{point_id}/visible.png")
def get_overlay(point_id: str) -> Response:
    overlay = store.get_overlay(point_id)
    if overlay is None:
        raise HTTPException(404, "Point inconnu.")
    return Response(overlay, media_type="image/png", headers={"Cache-Control": "public, max-age=31536000"})


@app.get("/sw.js")
def service_worker() -> FileResponse:
    return FileResponse(STATIC / "sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
