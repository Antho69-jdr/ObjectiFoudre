import os
import tempfile
import unittest
from unittest import mock

os.environ["DATA_DIR"] = tempfile.mkdtemp()

import numpy as np
from fastapi.testclient import TestClient

import app
import viewpoint
from tests.test_viewpoint import LAT, LON, terrain


class AppTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app.app)

    def get(self, lon, lat=LAT):
        return self.client.get("/api/viewpoint", params={"lon": lon, "lat": lat})

    def test_point_is_computed_once_then_remembered(self):
        with mock.patch.object(viewpoint, "load_terrain", return_value=terrain(lambda x, y: 100)) as load:
            first, second = self.get(LON), self.get(LON)
        self.assertEqual(load.call_count, 1)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(first.json()["field_deg"], 0)    # à 1,6 m du sol, l'horizon est à 4,8 km
        image = self.client.get(f"/api/viewpoint/{first.json()['id']}/visible.png")
        self.assertTrue(image.content.startswith(b"\x89PNG"))

    def test_covered_place_is_refused(self):
        covered = terrain(lambda x, y: 100)
        covered["ground"] = viewpoint.Grid(**{**vars(covered["ground"]), "z": covered["ground"].z - 20})
        with mock.patch.object(viewpoint, "load_terrain", return_value=covered):
            answer = self.get(LON + 0.001)
        self.assertEqual(answer.status_code, 422)
        self.assertIn("arbres", answer.json()["detail"])

    def test_sea_is_refused_with_its_own_message(self):
        with mock.patch.object(viewpoint, "load_terrain", return_value=terrain(lambda x, y: np.nan * x)):
            answer = self.get(LON + 0.003)
        self.assertEqual(answer.status_code, 422)
        self.assertIn("relief", answer.json()["detail"])

    def test_ign_failure_is_explained_and_not_remembered(self):
        with mock.patch.object(viewpoint, "load_terrain", side_effect=OSError):
            self.assertEqual(self.get(LON + 0.002).status_code, 502)
        with mock.patch.object(viewpoint, "load_terrain", return_value=terrain(lambda x, y: 100)):
            self.assertEqual(self.get(LON + 0.002).status_code, 200)

    def test_outside_france_and_pages(self):
        self.assertEqual(self.get(20).status_code, 422)
        for path in ("/", "/sw.js", "/static/app.js", "/api/health"):
            self.assertEqual(self.client.get(path).status_code, 200)


class LidarHolesTest(unittest.TestCase):
    def test_missing_lidar_is_filled_with_bare_terrain(self):
        def fetch(layer, lon, lat, half, px):
            z = np.full((px, px), 100, dtype="float32")
            if layer == viewpoint.LIDAR_SURFACE:
                z[: px // 2] = np.nan
            return viewpoint.Grid(z, lon - 1, lat - 1, lon + 1, lat + 1, half)
        with mock.patch.object(viewpoint, "fetch_grid", side_effect=fetch):
            result = viewpoint.load_terrain(LON, LAT)
        self.assertAlmostEqual(result["lidar_coverage"], 0.5)
        self.assertFalse(any(np.isnan(g.z).any() for g in result["levels"]))


if __name__ == "__main__":
    unittest.main()
