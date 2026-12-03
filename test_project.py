import json
import os
import shutil
import tempfile
import unittest
from unittest import mock
from datetime import datetime
from pathlib import Path

import pandas as pd

import project as pj

# Example map: uv run python example_data/get_example_data.py
TEST_FOLDER = Path(__file__).resolve().parent / "example_data"


def fake_project(tmp, files, acquired, springs=None):
    """Project with a hand-written maps.csv (no JPK files needed)."""
    root = Path(tmp) / pj.PROJECT_DIR
    root.mkdir()
    springs = springs or [0.215] * len(files)
    pd.DataFrame({"file": files, "acquired": acquired, "spring_n_m": springs,
                  "sensitivity_nm_v": [9.5] * len(files)}).to_csv(root / pj.MAPS_FILE, index=False)
    settings = json.loads(json.dumps(pj.DEFAULT_SETTINGS))
    settings["maps"] = pj.propose_conditions(files)
    return pj.Project(root, settings)


class ConditionTests(unittest.TestCase):
    def test_common_prefix_is_removed(self):
        files = ["PC3_Blebistan-data-2026.11.03-14.07.16.078.jpk-force-map",
                 "PC3_cyt-D-data-2026.11.03-11.47.38.374.jpk-force-map",
                 "PC3_DMSO-data-2026.11.03-17.07.43.420.jpk-force-map"]
        self.assertEqual(list(pj.propose_conditions(files).values()), ["Blebistan", "cyt-D", "DMSO"])

    def test_numbered_prefixes_are_kept_when_not_shared(self):
        files = ["01_cytochD-data-2021.05.27-12.18.15.610.jpk-force-map",
                 "02_CTLR-data-2021.05.27-16.33.41.509.jpk-force-map"]
        self.assertEqual(list(pj.propose_conditions(files).values()), ["01_cytochD", "02_CTLR"])

    def test_control_proposed_only_if_unique(self):
        self.assertEqual(pj.propose_control({"DMSO", "CytD"}), "DMSO")
        self.assertIsNone(pj.propose_control({"DMSO", "CTRL"}))
        self.assertIsNone(pj.propose_control({"A", "B"}))


class ConditionModeTests(unittest.TestCase):
    FILES = ["PC3_Bleb_10uM-data-2026.11.03-14.07.16.078.jpk-force-map",
             "PC3_DMSO_0uM-data-2026.11.03-17.07.43.420.jpk-force-map"]

    def test_token_and_regex_modes(self):
        self.assertEqual(list(pj.propose_conditions(self.FILES, "token", "_", 2).values()), ["Bleb", "DMSO"])
        self.assertEqual(list(pj.propose_conditions(self.FILES, "token", "_", -1).values()), ["10uM", "0uM"])
        self.assertEqual(list(pj.propose_conditions(self.FILES, "regex", pattern=r"_([^_]+)-data-").values()),
                         ["10uM", "0uM"])
        # Out-of-range token or no match keeps the full name before '-data-'.
        self.assertEqual(list(pj.propose_conditions(self.FILES, "token", "_", 9).values()),
                         ["PC3_Bleb_10uM", "PC3_DMSO_0uM"])
        with self.assertRaises(ValueError):
            pj.propose_conditions(self.FILES, "token", "", 1)


class PresetTests(unittest.TestCase):
    def test_builtin_and_user_presets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "presets.json"
            presets = pj.load_presets(path)
            self.assertIn(pj.RECOMMENDED, presets)
            self.assertEqual(presets[pj.RECOMMENDED]["fit"]["contact_method"], "crossing")
            self.assertEqual(presets[pj.ATOMICJ_LIKE]["fit"]["segment"], "retract")
            self.assertEqual(presets[pj.ATOMICJ_RECOMMENDED]["fit"]["baseline_degree"], 0)
            settings = json.loads(json.dumps(pj.DEFAULT_SETTINGS))
            settings["fit"]["baseline_degree"] = 3
            pj.save_preset("mine", settings, path)
            self.assertEqual(pj.load_presets(path)["mine"]["fit"]["baseline_degree"], 3)
            with self.assertRaises(ValueError):
                pj.save_preset(pj.RECOMMENDED, settings, path)
            with self.assertRaises(ValueError):
                pj.delete_preset(pj.RECOMMENDED, path)
            pj.delete_preset("mine", path)
            self.assertNotIn("mine", pj.load_presets(path))


class TipTests(unittest.TestCase):
    def test_settings_folder_takes_over_former_name(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"APPDATA": tmp, "XDG_CONFIG_HOME": tmp}),                 mock.patch.object(pj.Path, "home", return_value=Path(tmp)):
            base = pj.config_dir().parent  # the folder itself is not created by config_dir()
            self.assertFalse((base / "afmigo").exists())
            (base / "afm-elasticity").mkdir(parents=True)
            (base / "afm-elasticity" / "presets.json").write_text("{}", encoding="utf-8")
            folder = pj.config_dir()
            self.assertEqual(folder.name, "afmigo")
            self.assertTrue((folder / "presets.json").exists())

    def test_settings_warning_for_hertz_on_retract(self):
        settings = {"fit": {"segment": "approach"}, "evaluation": {"primary_model": "Hertz_BEC"}}
        self.assertEqual(pj.settings_warnings(settings), [])
        settings["fit"]["segment"] = "retract"
        self.assertEqual(len(pj.settings_warnings(settings)), 1)
        settings["evaluation"]["primary_model"] = "JKR"
        self.assertEqual(pj.settings_warnings(settings), [])

    def test_validation(self):
        with self.assertRaises(ValueError):
            pj.Tip("x", 0).validate()
        with self.assertRaises(ValueError):
            pj.Tip("x", 5, valid_from="2026-11-03T12:00", valid_to="2026-11-03T11:00").validate()
        with self.assertRaises(ValueError):
            pj.Tip("x", 5, geometry="cone").validate()

    def test_assignment_by_time_and_calibration_check(self):
        files = [f"PC3_DMSO-data-2026.11.03-1{h}.00.00.000.jpk-force-map" for h in range(4)]
        acquired = [datetime(2026, 11, 3, 10 + h) for h in range(4)]
        with tempfile.TemporaryDirectory() as tmp:
            project = fake_project(tmp, files, acquired, springs=[0.2, 0.2, 0.3, 0.3])
            project.set_tips([pj.Tip("A", 5.0, valid_to="2026-11-03T12:00"),
                              pj.Tip("B", 2.5, valid_from="2026-11-03T12:00")])
            table = project.tip_assignment()
            self.assertEqual(table["tip"].tolist(), ["A", "A", "B", "B"])
            self.assertTrue(table["problem"].eq("").all())
            self.assertEqual(project.radius_for(files[3]), 2.5)
            # Nominal spring constant: maps outside 0.5-2x of it are flagged (wrong tip record).
            project.set_tips([pj.Tip("A", 5.0, valid_to="2026-11-03T12:00", nominal_k_n_m=0.25),
                              pj.Tip("B", 2.5, valid_from="2026-11-03T12:00", nominal_k_n_m=0.08)])
            checks = project.tip_assignment()["k_check"].tolist()
            self.assertEqual(checks[:2], ["ok", "ok"])   # 0.2 vs 0.25
            self.assertTrue(checks[2].startswith("k = 0.3 N/m is 3.8"))   # 0.3 vs 0.08
            with self.assertRaises(ValueError):
                pj.Tip("x", 5.0, nominal_k_n_m=0).validate()
            # A calibration change is marked as a hint, not as a problem.
            self.assertEqual(table["recalibrated"].tolist(), [False, False, True, False])
            # Overlapping tips and missing tips are flagged.
            project.set_tips([pj.Tip("A", 5.0), pj.Tip("B", 2.5, valid_from="2026-11-03T13:00")])
            problems = project.tip_assignment()["problem"].tolist()
            self.assertTrue(problems[3].startswith("several tips"))
            project.set_tips([pj.Tip("B", 2.5, valid_from="2026-11-03T13:00")])
            with self.assertRaisesRegex(ValueError, "no tip"):
                project.radius_for(files[0])

    def test_library_roundtrip_drops_time_ranges(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tips.json"
            pj.save_tip_library([pj.Tip("CP-PNPL", 5.0, batch="B12", valid_from="2026-11-03T10:00")], path)
            tips = pj.load_tip_library(path)
            self.assertEqual(tips[0].name, "CP-PNPL")
            self.assertEqual(tips[0].batch, "B12")
            self.assertIsNone(tips[0].valid_from)


class SettingsTests(unittest.TestCase):
    def test_save_open_roundtrip_and_relative_raw_dir(self):
        files = ["PC3_DMSO-data-2026.11.03-10.00.00.000.jpk-force-map"]
        with tempfile.TemporaryDirectory() as tmp:
            project = fake_project(tmp, files, [datetime(2026, 11, 3, 10)])
            project.set_tips([pj.Tip("A", 5.0)])
            project.set_manual_exclusion(files[0], 17)
            project.save()
            text = (project.root / pj.SETTINGS_FILE).read_text(encoding="utf-8")
            self.assertNotIn(str(Path(tmp)), text)  # no absolute paths in the settings
            reopened = pj.Project.open(tmp)
            self.assertEqual(reopened.raw_dir, Path(tmp).resolve())
            self.assertEqual(reopened.manual_exclusions(files[0]), {17})
            reopened.set_manual_exclusion(files[0], 17, excluded=False)
            self.assertEqual(reopened.settings["manual_exclusions"], {})

    def test_older_file_gets_new_defaults_and_newer_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / pj.PROJECT_DIR
            root.mkdir()
            (root / pj.SETTINGS_FILE).write_text(json.dumps(
                {"schema_version": 1, "raw_dir": "..", "maps": {}, "fit": {"segment": "retract"}}))
            (root / pj.SETTINGS_FILE).write_text(json.dumps(
                {"schema_version": 1, "raw_dir": "..", "maps": {}, "fit": {"segment": "retract"},
                 "evaluation": {"area": "thick_zone"}}))
            project = pj.Project.open(tmp)
            self.assertEqual(project.settings["evaluation"]["area"], "evaluable")  # renamed value
            for old in ("nucleus", "cytoplasm"):  # areas up to 0.3.0
                self.assertEqual(pj.RENAMED_AREAS[old], "evaluable")
            self.assertEqual(project.settings["evaluation"]["nucleus_diameter_um"], 12.0)
            self.assertEqual(project.settings["fit"]["segment"], "retract")
            self.assertEqual(project.settings["fit"]["baseline_degree"], 2)
            (root / pj.SETTINGS_FILE).write_text(json.dumps({"schema_version": 99}))
            with self.assertRaisesRegex(ValueError, "newer version"):
                pj.Project.open(tmp)

    def test_fit_hash_ignores_evaluation_settings(self):
        files = ["PC3_DMSO-data-2026.11.03-10.00.00.000.jpk-force-map"]
        with tempfile.TemporaryDirectory() as tmp:
            project = fake_project(tmp, files, [datetime(2026, 11, 3, 10)])
            project.set_tips([pj.Tip("A", 5.0)])
            first = project.fit_hash()
            project.settings["evaluation"]["rmse_noise_max"] = 2.0
            self.assertEqual(project.fit_hash(), first)
            project.settings["fit"]["loss"] = "linear"
            self.assertNotEqual(project.fit_hash(), first)
            project.settings["fit"]["loss"] = "soft_l1"
            project.set_tips([pj.Tip("A", 4.0)])
            self.assertNotEqual(project.fit_hash(), first)

    def test_invalid_settings_are_refused(self):
        files = ["PC3_DMSO-data-2026.11.03-10.00.00.000.jpk-force-map"]
        with tempfile.TemporaryDirectory() as tmp:
            project = fake_project(tmp, files, [datetime(2026, 11, 3, 10)])
            project.settings["control"] = "Blebbistatin"
            with self.assertRaisesRegex(ValueError, "Control"):
                project.save()


@unittest.skipUnless(any(TEST_FOLDER.glob("*.jpk-force-map")), "example map not downloaded")
class RealFolderTests(unittest.TestCase):
    def test_create_project_on_test_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path in TEST_FOLDER.glob("*.jpk-force-map"):
                try:
                    os.link(path, Path(tmp) / path.name)
                except OSError:
                    shutil.copy2(path, Path(tmp) / path.name)
            project = pj.Project.create(tmp)
            maps = project.maps()
            self.assertEqual(len(maps), len(list(TEST_FOLDER.glob("*.jpk-force-map"))))
            self.assertEqual(len(maps), 1)
            self.assertAlmostEqual(maps["spring_n_m"].iloc[0], 0.108, places=3)
            self.assertEqual(maps["nx"].iloc[0], 16)
            self.assertTrue(maps["acquired"].is_monotonic_increasing)
            self.assertTrue((maps["spring_n_m"] > 0).all())
            with self.assertRaises(FileExistsError):
                pj.Project.create(tmp)


if __name__ == "__main__":
    unittest.main()
