import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import pipeline
import project as pj

# Example map: uv run python example_data/get_example_data.py
TEST_FOLDER = Path(__file__).resolve().parent / "example_data"
ROI_SOURCE = TEST_FOLDER / "roi"
MAP = "02_CTLR-data-2021.05.27-16.42.59.150.jpk-force-map"


@unittest.skipUnless((TEST_FOLDER / MAP).exists() and (ROI_SOURCE / MAP.replace(".jpk-force-map", ".json")).exists(),
                     "test data not available")
class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        folder = Path(self.tmp.name)
        try:
            os.link(TEST_FOLDER / MAP, folder / MAP)
        except OSError:
            shutil.copy2(TEST_FOLDER / MAP, folder / MAP)
        self.project = pj.Project.create(folder, jobs=1)
        self.project.settings["fit"]["models"] = ["Hertz", "Hertz_BEC"]
        self.project.set_tips([pj.Tip("test", 5.0)])
        self.project.save()
        self.roi = self.project.roi_dir / MAP.replace(".jpk-force-map", ".json")
        self.roi.parent.mkdir(parents=True)
        shutil.copy2(ROI_SOURCE / self.roi.name, self.roi)

    def tearDown(self):
        self.tmp.cleanup()

    def test_process_resume_roi_change_and_settings_hash(self):
        run = pipeline.process(self.project, jobs=1)
        self.assertEqual(pipeline.pending_maps(self.project)[0], [])
        # Processing stores the height preview: loading the results does not read the raw map again (issue #8).
        cache = pipeline.preview_cache_path(self.project, MAP)
        self.assertTrue(cache.exists())
        with pipeline.np.load(cache) as stored:
            stored_height, stored_acquired = stored["height"], stored["acquired"]
        cache.unlink()
        height, acquired = pipeline.cached_preview(self.project, MAP)
        pipeline.np.testing.assert_array_equal(stored_height, height)
        pipeline.np.testing.assert_array_equal(stored_acquired, acquired)
        state = json.loads((run / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(state["maps"][MAP]["radius_um"], 5.0)
        self.assertIn("code_version", state)
        # Release version per map; results of an older version are kept and only reported.
        self.assertEqual(state["maps"][MAP]["code_version"], pipeline.pj.CODE_VERSION)
        self.assertEqual(pipeline.outdated_maps(self.project), {})
        old = json.loads((run / "run.json").read_text(encoding="utf-8"))
        del old["maps"][MAP]["code_version"]
        (run / "run.json").write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual(pipeline.outdated_maps(self.project), {MAP: "before 0.2.0"})
        self.assertEqual(pipeline.pending_maps(self.project)[0], [])
        # Changing the ROI marks the map for refitting; the ROI file itself is never written by the program.
        roi = json.loads(self.roi.read_text(encoding="utf-8"))
        self.roi.write_text(json.dumps(roi), encoding="utf-8")
        self.assertEqual(pipeline.pending_maps(self.project)[0], [MAP])
        # Another fit setting gives another results folder; the old one stays.
        self.project.settings["fit"]["loss"] = "linear"
        self.assertNotEqual(pipeline.run_dir(self.project), run)
        self.assertTrue(run.exists())

    def test_exclusions_apply_to_all_models_and_summary(self):
        pipeline.process(self.project, jobs=1)
        data = pipeline.load(self.project)
        kept = data.loc[(data["model"] == "Hertz_BEC") & data["exclusion"].eq("")]
        pixel = int(kept["pixel"].iloc[0])
        self.project.set_manual_exclusion(MAP, pixel)
        data = pipeline.load(self.project)
        rows = data.loc[data["pixel"] == pixel]
        self.assertEqual(set(rows["exclusion"]), {"manual"})
        self.assertEqual(len(rows), 2)  # both models
        ratio = data["fit_depth_um"] / data["sample_height_um"]
        valid = data["sample_height_um"] > 0
        self.assertTrue((data.loc[valid, "indentation_ratio"] - ratio[valid]).abs().max() < 1e-12)
        self.assertTrue((data["deep_indentation"] == data["indentation_ratio"].gt(0.10)).all())
        maps = self.project.maps()
        self.assertAlmostEqual(maps["step_x_um"].iloc[0], maps["size_x_um"].iloc[0] / maps["nx"].iloc[0])
        summary = pipeline.cell_summary(self.project, data)
        self.assertTrue({"indentation_ratio_median", "deep_indentation_share", "step_um"} <= set(summary.columns))
        self.assertTrue({"modulus_mean_pa", "modulus_median_pa", "modulus_sd_pa", "pixels",
                         "indentation_median_um", "setpoint_nn", "height_median_um"} <= set(summary.columns))
        cell = int(rows["cell_id"].iloc[0])
        cell_rows = summary.loc[summary["cell_id"] == cell]
        self.assertEqual(set(cell_rows["excluded_manual"]), {1})
        self.project.settings["evaluation"]["area"] = "whole_cell"
        whole = pipeline.cell_summary(self.project)
        self.assertGreaterEqual(whole["pixels"].sum(), summary["pixels"].sum())

    def test_report_files(self):
        import report
        pipeline.process(self.project, jobs=1)
        out = report.export(self.project, jobs=1)
        for name in ("cells.csv", "cells.xlsx", "pixels.csv", "report.html"):
            self.assertTrue((out / name).stat().st_size > 0, name)
        text = (out / "report.html").read_text(encoding="utf-8")
        self.assertIn("data:image/png;base64,", text)
        self.assertNotIn(str(self.project.raw_dir), text)  # no absolute paths in the report

    def test_nucleus_zone_near_centre_and_area_choice(self):
        pipeline.process(self.project, jobs=1)
        data = pipeline.load(self.project)
        ref = data.loc[data["model"] == "Hertz_BEC"]
        for cell_id, cell in ref.groupby("cell_id"):
            nucleus = cell.loc[cell["nucleus"]]
            self.assertGreater(len(nucleus), 0)
            radius = self.project.settings["evaluation"]["nucleus_diameter_um"] / 2
            distance = ((nucleus["x_um"] - nucleus["nucleus_x_um"]) ** 2
                        + (nucleus["y_um"] - nucleus["nucleus_y_um"]) ** 2) ** 0.5
            self.assertTrue((distance <= radius + 1e-9).all())
        summary = pipeline.cell_summary(self.project, data)
        pixels = summary.groupby("region")["pixels"].sum()
        self.assertLessEqual(pixels["nucleus"], pixels["whole_cell"])

    def test_regions_per_cell_and_nucleus_off(self):
        pipeline.process(self.project, jobs=1)
        data = pipeline.load(self.project)
        self.assertFalse((data["nucleus"] & data["cytoplasm"]).any())
        self.assertTrue((data["evaluable"] == (data["nucleus"] | data["cytoplasm"])).all())
        summary = pipeline.cell_summary(self.project, data)
        self.assertEqual(list(summary.columns[:10]), pipeline.CELL_COLUMNS[:10])
        self.assertEqual(set(summary["region"]), {"whole_cell", "evaluable", "nucleus", "cytoplasm"})
        self.assertTrue((summary.loc[summary["primary"], "region"] == "evaluable").all())
        kept = data.loc[data["exclusion"].eq("") & (data["model"] == "Hertz_BEC")]
        for region in ("whole_cell", "evaluable", "nucleus", "cytoplasm"):
            pixels = kept if region == "whole_cell" else kept.loc[kept[region]]
            expected = pixels.groupby("cell_id")["fit_depth_um"].mean()
            rows = summary.loc[(summary["region"] == region) & (summary["model"] == "Hertz_BEC")].set_index("cell_id")
            self.assertTrue(((rows["indentation_mean_um"] - expected).abs() < 1e-12).all(), region)
            self.assertTrue(((rows["pixels"] - pixels.groupby("cell_id").size()).abs() == 0).all(), region)
        self.project.settings["evaluation"]["area"] = "whole_cell"
        whole = pipeline.load(self.project)
        self.assertTrue((whole["nucleus"] == whole["nucleus_zone"]).all())
        self.assertTrue((whole["cytoplasm"] == ~whole["nucleus_zone"]).all())
        self.assertTrue(pipeline.cell_summary(self.project, whole).query("primary")["region"].eq("whole_cell").all())
        self.project.settings["evaluation"]["area"] = "evaluable"
        self.project.settings["evaluation"]["nucleus_zone"] = False
        off = pipeline.cell_summary(self.project)
        self.assertEqual(set(off["region"]), {"whole_cell", "evaluable"})
        self.project.settings["evaluation"]["area"] = "cytoplasm"
        with self.assertRaisesRegex(ValueError, "Area must be"):
            self.project.validate()

    def test_export_report_copy(self):
        import report
        pipeline.process(self.project, jobs=1)
        out = report.export(self.project, jobs=1)
        target = Path(self.tmp.name) / "exported"
        target.mkdir()
        written = report.copy_report(out, target / "PC3 run.html")
        self.assertEqual(sorted(p.name for p in written),
                         ["PC3 run.html", "PC3 run_cells.csv", "PC3 run_cells.xlsx", "PC3 run_pixels.csv"])
        self.assertEqual((target / "PC3 run_cells.csv").read_bytes(), (out / "cells.csv").read_bytes())

    def test_excluded_objects_are_not_background_and_not_fitted(self):
        import fitting
        path = self.project.raw_dir / MAP
        before = fitting.map_context(path, self.project.roi_dir)
        roi = json.loads(self.roi.read_text(encoding="utf-8"))
        corner = [[0, 0], [12, 0], [12, 12], [0, 12]]            # background corner of the 70 µm map
        tiny = [[69.0, 69.0], [69.5, 69.0], [69.5, 69.5]]        # contains no pixel centre: allowed
        roi["cells"] += [{"id": 98, "vertices_um": corner, "exclude": True},
                         {"id": 99, "vertices_um": tiny, "exclude": True}]
        self.roi.write_text(json.dumps(roi), encoding="utf-8")
        after = fitting.map_context(path, self.project.roi_dir)
        self.assertEqual(after["excluded_ids"], {98, 99})
        self.assertLess(int(((after["labels"] == 0) & after["acquired"]).sum()),
                        int(((before["labels"] == 0) & before["acquired"]).sum()))
        pipeline.process(self.project, jobs=1)
        data = pipeline.load(self.project)
        self.assertFalse(set(data["cell_id"]) & {98, 99})
        self.assertEqual(set(data["cell_id"]), {c["id"] for c in roi["cells"] if not c.get("exclude")})

    def test_missing_tip_is_refused(self):
        self.project.set_tips([pj.Tip("late", 5.0, valid_from="2030-01-01T00:00")])
        with self.assertRaisesRegex(ValueError, "no tip"):
            pipeline.process(self.project, jobs=1)


if __name__ == "__main__":
    unittest.main()
