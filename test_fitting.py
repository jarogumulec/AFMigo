"""Tests of the GUI fitting engine (fitting.py)."""

import unittest

import numpy as np

import fitting as afm


class ContactFitTests(unittest.TestCase):
    def test_dmt_with_tilted_quadratic_baseline(self):
        x = np.linspace(0, 2, 400)
        contact, young, adhesion = 0.72, 500.0, 0.018
        spring = 0.215
        factor = (4 / 3) * np.sqrt(5) * 1e-3 / (1 - 0.5**2)
        contact_force = np.where(x >= contact, young * factor * np.maximum(x - contact, 0)**1.5 - adhesion, 0)
        sensor_motion = x + contact_force * 0.001 / spring
        t = sensor_motion / sensor_motion.max()
        force = 0.015 + 0.11 * t - 0.07 * t**2 + contact_force
        fit = afm.fit_curve(10 - sensor_motion, force, spring, model="DMT")
        self.assertAlmostEqual(fit["young_pa"], young, delta=5)
        self.assertAlmostEqual(fit["contact_height_um"], 10 - contact, delta=0.02)
        self.assertAlmostEqual(fit["adhesion_nn"], adhesion, delta=0.005)

    def test_no_contact_is_rejected(self):
        z = np.linspace(5, 0, 400)
        with self.assertRaisesRegex(ValueError, "No sustained force slope"):
            afm.fit_curve(z, np.full_like(z, 0.2), 0.215, model="Hertz")

    def test_jkr_satisfies_contact_equations_and_hertz_limit(self):
        radius, young, poisson, work = 5.0, 500.0, 0.5, 0.0004
        effective = young * 0.001 / (1 - poisson**2)
        coefficient = (4 / 3) * np.sqrt(radius) * effective
        adhesion = 4 * np.pi * work * radius / 3
        a0 = (2 * np.pi * work * radius**2 / effective)**(1 / 3)
        a = a0 * np.array([1.0, 1.5, 2.0, 3.0])
        indentation = a**2 / radius - np.sqrt(2 * np.pi * work * a / effective)
        expected = 4 * effective * a**3 / (3 * radius) - np.sqrt(8 * np.pi * work * effective * a**3)
        np.testing.assert_allclose(
            afm.contact_force(indentation, coefficient, adhesion, radius, poisson, "JKR"),
            expected, rtol=1e-10, atol=1e-12,
        )
        np.testing.assert_allclose(
            afm.contact_force(indentation, coefficient, 0, radius, poisson, "JKR"),
            coefficient * indentation**1.5,
        )

    def test_jkr_synthetic_fit_recovers_modulus(self):
        x = np.linspace(0, 2, 400)
        contact, young, adhesion, spring = 0.72, 500.0, 0.018, 0.215
        factor = (4 / 3) * np.sqrt(5) * 1e-3 / (1 - 0.5**2)
        contact_force = np.where(x >= contact, afm.contact_force(
            np.maximum(x - contact, 0), young * factor, adhesion, 5, 0.5, "JKR"), 0)
        sensor_motion = x + contact_force * 0.001 / spring
        t = sensor_motion / sensor_motion.max()
        force = 0.015 + 0.11 * t - 0.07 * t**2 + contact_force
        fit = afm.fit_curve(10 - sensor_motion, force, spring, model="JKR")
        self.assertAlmostEqual(fit["young_pa"], young, delta=10)
        self.assertAlmostEqual(fit["contact_height_um"], 10 - contact, delta=0.03)

    def test_hertz_has_no_adhesion_and_recovers_synthetic_modulus(self):
        x = np.linspace(0, 2, 400)
        contact, young, spring = 0.72, 500.0, 0.215
        factor = (4 / 3) * np.sqrt(5) * 1e-3 / (1 - 0.5**2)
        contact_force = young * factor * np.maximum(x - contact, 0)**1.5
        sensor_motion = x + contact_force * 0.001 / spring
        t = sensor_motion / sensor_motion.max()
        force = 0.015 + 0.11 * t - 0.07 * t**2 + contact_force
        fit = afm.fit_curve(10 - sensor_motion, force, spring, model="Hertz")
        self.assertAlmostEqual(fit["young_pa"], young, delta=5)
        self.assertEqual(fit["adhesion_nn"], 0)

    def test_dimitriadis_bec_values_and_fit(self):
        self.assertEqual(afm.bec_dimitriadis(0.0), 1.0)
        # Corrected sign of the chi**4 term (Garcia & Garcia 2018).
        self.assertAlmostEqual(afm.bec_dimitriadis(0.4), 1 + 0.4532 + 0.20528 + 0.049216 - 0.002496)
        self.assertLess(afm.bec_dimitriadis(0.4), afm.bec_garcia(0.4))
        x = np.linspace(0, 2, 400)
        contact, young, spring, radius, thickness = 0.72, 500.0, 0.215, 5.0, 6.0
        factor = (4 / 3) * np.sqrt(radius) * 1e-3 / (1 - 0.5**2)
        contact_force = afm.contact_force(np.maximum(x - contact, 0), young * factor, 0, radius, 0.5,
                                          "Hertz_BEC_Dimitriadis", thickness)
        sensor_motion = x + contact_force * 0.001 / spring
        t = sensor_motion / sensor_motion.max()
        force = 0.015 + 0.11 * t - 0.07 * t**2 + contact_force
        substrate = 10 - contact - thickness
        fit = afm.fit_curve(10 - sensor_motion, force, spring, model="Hertz_BEC_Dimitriadis", substrate_um=substrate)
        self.assertAlmostEqual(fit["young_pa"], young, delta=10)
        with self.assertRaisesRegex(ValueError, "substrate"):
            afm.fit_curve(10 - sensor_motion, force, spring, model="Hertz_BEC_Dimitriadis")

    def test_garcia_bec_values(self):
        self.assertEqual(afm.bec_garcia(0.0), 1.0)
        self.assertAlmostEqual(afm.bec_garcia(0.4), 1 + 0.4532 + 0.23952 + 0.094016 + 0.019328)

    def test_bec_fit_recovers_modulus_on_thin_layer_and_hertz_overestimates(self):
        x = np.linspace(0, 2, 400)
        contact, young, spring, radius, thickness = 0.72, 500.0, 0.215, 5.0, 6.0
        factor = (4 / 3) * np.sqrt(radius) * 1e-3 / (1 - 0.5**2)
        indentation = np.maximum(x - contact, 0)
        contact_force = afm.contact_force(indentation, young * factor, 0, radius, 0.5, "Hertz_BEC",
                                          thickness)
        sensor_motion = x + contact_force * 0.001 / spring
        t = sensor_motion / sensor_motion.max()
        force = 0.015 + 0.11 * t - 0.07 * t**2 + contact_force
        substrate = 10 - contact - thickness
        bec = afm.fit_curve(10 - sensor_motion, force, spring, model="Hertz_BEC", substrate_um=substrate)
        hertz = afm.fit_curve(10 - sensor_motion, force, spring, model="Hertz", substrate_um=substrate)
        self.assertAlmostEqual(bec["young_pa"], young, delta=10)
        self.assertAlmostEqual(bec["sample_height_um"], thickness, delta=0.05)
        self.assertGreater(hertz["young_pa"], 1.2 * young)
        limited = afm.fit_curve(10 - sensor_motion, force, spring, model="Hertz_BEC", substrate_um=substrate,
                                max_indentation_um=1.0)
        self.assertAlmostEqual(limited["young_pa"], young, delta=10)
        self.assertLessEqual(limited["fit_depth_um"], 1.0 + 1e-9)
        self.assertLess(limited["fit_end_index"], len(x))
        self.assertAlmostEqual(bec["chi_max"], np.sqrt(radius * bec["fit_depth_um"]) / thickness, places=3)

    def test_chi_limit_caps_fit_depth_per_pixel(self):
        x = np.linspace(0, 3, 400)
        contact, young, spring, radius, thickness = 0.72, 300.0, 0.215, 5.0, 3.0
        factor = (4 / 3) * np.sqrt(radius) * 1e-3 / (1 - 0.5**2)
        contact_force = afm.contact_force(np.maximum(x - contact, 0), young * factor, 0, radius, 0.5,
                                          "Hertz_BEC", thickness)
        sensor_motion = x + contact_force * 0.001 / spring
        force = contact_force
        substrate = 10 - contact - thickness
        fit = afm.fit_curve(10 - sensor_motion, force, spring, model="Hertz_BEC", substrate_um=substrate,
                            chi_limit=0.4)
        self.assertLessEqual(fit["chi_max"], 0.4 + 0.02)
        self.assertAlmostEqual(fit["fit_depth_um"], (0.4 * thickness) ** 2 / radius, delta=0.03)
        self.assertAlmostEqual(fit["young_pa"], young, delta=10)

    def _synthetic(self, model="Hertz", adhesion=0.0, cubic=0.0, noise=0.0, seed=0, points=400):
        rng = np.random.default_rng(seed)
        x = np.linspace(0, 3, points)
        contact, young, spring = 2.0, 400.0, 0.215
        factor = (4 / 3) * np.sqrt(5) * 1e-3 / (1 - 0.5**2)
        indentation = np.maximum(x - contact, 0)
        contact_force = np.where(x >= contact, afm.contact_force(indentation, young * factor, adhesion, 5, 0.5, model), 0)
        sensor_motion = x + contact_force * 0.001 / spring
        t = sensor_motion / sensor_motion.max()
        baseline = 0.015 + 0.05 * t - 0.03 * t**2 + cubic * t**3
        force = baseline + contact_force + rng.normal(0, noise, len(x)) if noise else baseline + contact_force
        return 10 - sensor_motion, force, spring, young, contact

    def test_full_resolution_matches_downsampled(self):
        # 1 nm spacing as in the raw JPK curves; contact detection works in µm, not in points.
        for method in ("crossing", "grid"):
            fits = []
            for points in (400, 3001):
                z, force, spring, young, contact = self._synthetic(noise=0.003, points=points)
                fit = afm.fit_curve(z, force, spring, model="Hertz", contact_method=method, loss="linear")
                self.assertAlmostEqual(fit["young_pa"], young, delta=0.05 * young, msg=(method, points))
                self.assertAlmostEqual(fit["contact_height_um"], 10 - contact, delta=0.03, msg=(method, points))
                fits.append(fit["young_pa"])
            self.assertAlmostEqual(fits[0], fits[1], delta=0.03 * young, msg=method)

    def test_focused_grid_finds_integer_minimum(self):
        calls = []
        f = lambda i: calls.append(i) or (i - 137) ** 2
        self.assertEqual(afm.focused_grid_minimum(f, 30, 395), 137)
        self.assertLess(len(set(calls)), 200)

    def test_grid_contact_recovers_hertz_and_jkr(self):
        for model, adhesion in (("Hertz", 0.0), ("JKR", 0.01)):
            z, force, spring, young, contact = self._synthetic(model, adhesion)
            fit = afm.fit_curve(z, force, spring, model=model, contact_method="grid", baseline_degree=2)
            self.assertAlmostEqual(fit["young_pa"], young, delta=0.05 * young, msg=model)
            self.assertAlmostEqual(fit["contact_height_um"], 10 - contact, delta=0.03, msg=model)
            self.assertEqual(fit["contact_method"], "grid")

    def test_cubic_baseline_and_l2_loss(self):
        z, force, spring, young, contact = self._synthetic(cubic=0.04)
        fit = afm.fit_curve(z, force, spring, model="Hertz", baseline_degree=3, loss="linear")
        self.assertAlmostEqual(fit["young_pa"], young, delta=10)
        self.assertTrue(np.isfinite(fit["baseline_b3_nn"]))
        quadratic = afm.fit_curve(z, force, spring, model="Hertz")
        self.assertTrue(np.isnan(quadratic["baseline_b3_nn"]))
        with self.assertRaises(ValueError):
            afm.fit_curve(z, force, spring, model="Hertz", baseline_degree=4)

    def test_constant_and_linear_baseline(self):
        z, force, spring, young, contact = self._synthetic()
        t = (10 - z) / (10 - z).max()
        quadratic = 0.015 + 0.05 * t - 0.03 * t**2
        for degree, baseline in ((0, 0.015 + 0 * t), (1, 0.015 + 0.05 * t)):
            for method in ("crossing", "grid"):
                fit = afm.fit_curve(z, force - quadratic + baseline, spring, model="Hertz",
                                    baseline_degree=degree, contact_method=method, loss="linear")
                self.assertAlmostEqual(fit["young_pa"], young, delta=0.05 * young, msg=(degree, method))
                self.assertAlmostEqual(fit["contact_height_um"], 10 - contact, delta=0.03, msg=(degree, method))
                self.assertTrue(np.isnan(fit["baseline_b2_nn"]))
        with self.assertRaises(ValueError):
            afm.fit_curve(z, force, spring, model="Hertz", loss="huber")

    def test_bec_requires_substrate(self):
        z = np.linspace(5, 0, 400)
        with self.assertRaisesRegex(ValueError, "substrate"):
            afm.fit_curve(z, np.full_like(z, 0.2), 0.215, model="Hertz_BEC")

    def test_crossing_contact_ignores_transient_spike(self):
        rng = np.random.default_rng(1)
        x = np.linspace(0, 3, 400)
        contact, young, spring = 2.0, 300.0, 0.215
        factor = (4 / 3) * np.sqrt(5) * 1e-3 / (1 - 0.5**2)
        contact_force = young * factor * np.maximum(x - contact, 0)**1.5
        force = contact_force + rng.normal(0, 0.005, len(x))
        force[150:156] += 0.15
        sensor_motion = x + contact_force * 0.001 / spring
        fit = afm.fit_curve(10 - sensor_motion, force, spring, model="Hertz")
        self.assertAlmostEqual(fit["contact_height_um"], 10 - contact, delta=0.08)
        self.assertNotIn("contact_at_search_bound", fit["flags"])

    def test_substrate_plane_ignores_cells_and_debris(self):
        info = {"nx": 10, "ny": 10, "size_x_um": 50, "size_y_um": 50}
        yy, xx = np.indices((10, 10))
        plane = 2 + 0.01 * (xx + 0.5) * 5 - 0.02 * (yy + 0.5) * 5
        height = plane.copy()
        labels = np.zeros((10, 10), dtype=int)
        labels[3:7, 3:7] = 1
        height[3:7, 3:7] += 6
        height[0, 9] += 3
        fitted, used, mad = afm.substrate_plane(height, np.ones_like(labels, dtype=bool), labels, info)
        np.testing.assert_allclose(fitted, plane, atol=1e-9)
        self.assertEqual(used, 100 - 16 - 1)
        self.assertEqual(afm.substrate_warning(used), "")

    def test_substrate_plane_with_few_or_no_background_pixels(self):
        info = {"nx": 10, "ny": 10, "size_x_um": 50, "size_y_um": 50}
        height = np.full((10, 10), 8.0)
        labels = np.ones((10, 10), dtype=int)
        labels[0, :4] = 0                       # 4 background pixels: two on the dish, two on debris
        height[0, :4] = [2.0, 2.1, 3.5, 4.0]
        plane, used, _ = afm.substrate_plane(height, np.ones_like(labels, dtype=bool), labels, info)
        np.testing.assert_allclose(plane, 2.05)  # horizontal, median of the lower half
        self.assertEqual(used, 4)
        self.assertIn("only 4 background pixels", afm.substrate_warning(used))
        labels[:] = 1
        plane, used, _ = afm.substrate_plane(height, np.ones_like(labels, dtype=bool), labels, info)
        self.assertTrue(np.isnan(plane).all())
        self.assertEqual(used, 0)
        self.assertIn("no background pixels", afm.substrate_warning(used))

    def test_snap_to_border_and_excluded_ids(self):
        info = {"nx": 10, "ny": 10, "size_x_um": 50, "size_y_um": 50}   # pixel 5 µm, tolerance 2.5 µm
        snapped = afm.snap_to_border([[2.0, 3.0], [48.0, 49.0], [-1.0, 25.0], [10.0, 52.0], [25.0, 25.0]], info)
        self.assertEqual(snapped, [[0.0, 3.0], [50, 50], [0.0, 25.0], [10.0, 50], [25.0, 25.0]])
        cells = [{"id": 1, "vertices_um": []}, {"id": 2, "vertices_um": [], "exclude": True}]
        self.assertEqual(afm.excluded_ids(cells), {2})
        shown = afm.display_vertices([[0.0, 50.0], [25.0, 0.0], [50.0, 20.0]], info, (0.1, 0.2))
        np.testing.assert_allclose(shown, [[0.1, 49.8], [25.0, 0.2], [49.9, 20.0]])

    def test_non_overlapping_cells_and_centroid(self):
        info = {"nx": 4, "ny": 2, "size_x_um": 20, "size_y_um": 10}
        roi = {"cells": [
            {"id": 1, "vertices_um": [[0, 0], [10, 0], [10, 10], [0, 10]]},
            {"id": 2, "vertices_um": [[10, 0], [20, 0], [20, 10], [10, 10]]},
        ]}
        np.testing.assert_array_equal(afm.labels_for(info, roi), [[1, 1, 2, 2], [1, 1, 2, 2]])
        np.testing.assert_allclose(afm.polygon_centroid(roi["cells"][0]["vertices_um"]), [5, 5])
        roi["cells"][1]["vertices_um"] = roi["cells"][0]["vertices_um"]
        labels, overlap = afm.labels_for(info, roi, return_overlap=True)
        self.assertEqual(overlap, 4)
        self.assertTrue(np.isin(labels[:, :2], [1, 2]).all())
        np.testing.assert_array_equal(labels, afm.labels_for(info, roi))
        roi["cells"].reverse()
        np.testing.assert_array_equal(labels, afm.labels_for(info, roi))

    def test_exact_duplicates_are_reported_without_changing_original(self):
        vertices = [[0, 0], [3, 0], [3, 3], [0, 3]]
        cells = [
            {"id": 1, "vertices_um": vertices},
            {"id": 2, "vertices_um": [vertex[:] for vertex in vertices]},
            {"id": 3, "vertices_um": [[4, 4], [6, 4], [6, 6], [4, 6]]},
        ]
        unique, duplicates = afm.unique_cells(cells)
        self.assertEqual([cell["id"] for cell in unique], [1, 3])
        self.assertEqual(duplicates, [(2, 1)])
        self.assertEqual(len(cells), 3)




if __name__ == "__main__":
    unittest.main()
