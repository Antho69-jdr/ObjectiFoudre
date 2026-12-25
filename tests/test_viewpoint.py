import math
import unittest

import numpy as np

import viewpoint as v

LON, LAT = 4.7, 45.9


def terrain(height):
    """Terrain fictif. height(est_m, nord_m) -> altitude."""
    levels = []
    for half, px, _ in v.LEVELS:
        dlat = half / v.M_PER_DEG
        dlon = dlat / math.cos(math.radians(LAT))
        c = (np.arange(px) + 0.5) / px * 2 * half - half
        x, y = np.meshgrid(c, -c)
        z = np.broadcast_to(np.asarray(height(x, y), dtype="float32"), (px, px)).copy()
        levels.append(v.Grid(z, LON - dlon, LAT - dlat, LON + dlon, LAT + dlat, half))
    return {"levels": levels, "ground": levels[0], "lidar_coverage": 1.0}


class ViewpointTest(unittest.TestCase):
    def test_flat_ground_stops_at_geometric_horizon(self):
        m = v.measure(terrain(lambda x, y: 100), LON, LAT, 5)
        expected = math.sqrt(2 * v.EARTH_M * v.EYE_M / (1 - v.REFRACTION))
        self.assertAlmostEqual(m["depth_median_m"], expected, delta=100)
        self.assertAlmostEqual(m["height_above_mean_m"], 0, delta=0.1)

    def test_wall_leaves_half_the_view(self):
        # butte de 300 m, mur au nord à 100 m
        def h(x, y):
            r = np.hypot(x, y)
            return np.where((y > 100) & (y < 130), 600, np.where(r < 50, 400, 100))
        m = v.measure(terrain(h), LON, LAT, 1)
        start, width = m["sectors"][0]
        self.assertAlmostEqual(width, 180, delta=25)
        self.assertAlmostEqual((start + width / 2) % 360, 180, delta=3)

    def test_narrow_ridge_is_seen(self):
        m = v.measure(terrain(lambda x, y: np.where((y > 1050) & (y < 1150), 250, 100)), LON, LAT, 5)
        self.assertLess(m["ray"]["depth"][0], 1200)

    def test_height_above_surrounding_plain(self):
        m = v.measure(terrain(lambda x, y: np.where(np.hypot(x, y) < 50, 400, 100)), LON, LAT, 5)
        self.assertAlmostEqual(m["height_above_mean_m"], 300, delta=5)
        self.assertAlmostEqual(m["drop_m"], 300, delta=5)

    def test_sectors_wrap_north_and_ignore_thin_gaps(self):
        ok = np.zeros(360, bool)
        ok[350:] = ok[:20] = True
        ok[5:7] = False
        self.assertEqual(v.open_sectors(ok, 1), [(350, 30)])
        self.assertEqual(v.open_sectors(np.ones(360, bool), 1), [(0.0, 360.0)])
        self.assertEqual(v.open_sectors(np.zeros(360, bool), 1), [])


if __name__ == "__main__":
    unittest.main()
