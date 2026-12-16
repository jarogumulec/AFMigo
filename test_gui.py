import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QThreadPool
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError:  # GUI dependencies not installed
    QApplication = None

import pipeline
import project as pj

# Example map: uv run python example_data/get_example_data.py
TEST_FOLDER = Path(__file__).resolve().parent / "example_data"
MAP = "02_CTLR-data-2021.05.27-16.42.59.150.jpk-force-map"


@unittest.skipUnless(QApplication is not None and (TEST_FOLDER / MAP).exists(), "PySide6 or test data not available")
class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
        for name in ("critical", "warning", "information"):
            setattr(QMessageBox, name, staticmethod(lambda *a, **k: None))

    def wait(self, condition, timeout=60):
        start = time.time()
        while not condition() and time.time() - start < timeout:
            self.app.processEvents()
            time.sleep(0.05)
        QThreadPool.globalInstance().waitForDone(1000)
        self.app.processEvents()

    def test_annotate_save_process_and_exclude(self):
        import gui_app
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            try:
                os.link(TEST_FOLDER / MAP, Path(tmp) / MAP)
            except OSError:
                shutil.copy2(TEST_FOLDER / MAP, Path(tmp) / MAP)
            project = pj.Project.create(tmp, jobs=1)
            project.settings["fit"]["models"] = ["Hertz_BEC"]
            project.set_tips([pj.Tip("test", 5.0)])
            project.save()
            window = gui_app.MainWindow()
            window.open_folder(tmp)
            window.maps.selectRow(0)
            self.wait(lambda: MAP in window.map_cache)
            self.assertIn(MAP, window.map_cache)
            # Draw a square cell in the centre and save it.
            window.annotate.add_cell([[25, 25], [50, 25], [50, 50], [25, 50]])  # contains pixel (8, 8) on 70 µm
            self.assertTrue(window.annotate.dirty)
            window.annotate.save()
            roi = json.loads((project.root / "roi" / MAP.replace(".jpk-force-map", ".json")).read_text())
            self.assertEqual(len(roi["cells"]), 1)
            self.assertEqual(pipeline.pending_maps(window.project)[0], [MAP])
            pipeline.process(window.project, jobs=1)
            window.results_changed()  # loads in the background (issue #8)
            self.wait(lambda: window.results is not None)
            self.assertIsNotNone(window.results)
            self.wait(lambda: MAP in window.map_cache)
            pixel = window.map_cache[MAP]["index"][(8, 8)]
            window.curves.show_map(window.project, window.map_cache[MAP], window.results)
            window.curves.select_pixel(pixel)
            self.assertIn("Hertz_BEC", window.curves.fit_result["fits"])
            window.curves.toggle_exclusion()
            self.assertIn(pixel, pj.Project.open(tmp).manual_exclusions(MAP))
            rows = window.results.loc[(window.results["map"] == MAP) & (window.results["pixel"] == pixel)]
            self.assertEqual(set(rows["exclusion"]), {"manual"})
            # Settings show display names but store identifiers.
            settings = window.settings
            settings.loss.setCurrentIndex(settings.loss.findData("linear"))
            settings.primary.setCurrentIndex(settings.primary.findData("Hertz_BEC"))
            self.assertEqual(settings.loss.currentText(), "L2 linear")
            self.assertEqual(settings.primary.currentText(), "Hertz BEC Garcia")
            form = settings.form()
            self.assertEqual((form["fit"]["loss"], form["evaluation"]["primary_model"]), ("linear", "Hertz_BEC"))
            self.assertEqual(settings.area.count(), 2)
            self.assertEqual(settings.area.currentData(), "evaluable")
            self.assertTrue(settings.nucleus_on.isChecked())
            self.assertTrue(settings.unsaved())  # Process saves the form first
            self.assertTrue(settings.save())
            self.assertFalse(settings.unsaved())
            self.assertEqual(pj.Project.open(tmp).settings["fit"]["loss"], "linear")
            self.assertTrue(window.annotate.snap.isChecked())
            self.assertTrue(window.run.write_report.isChecked())
            window.close()
            window.map_cache.clear()


if __name__ == "__main__":
    unittest.main()
