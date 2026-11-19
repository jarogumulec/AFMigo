"""AFM elasticity – desktop GUI for one measurement day.

Start: ``uv run python elasticity/gui_app.py [day folder]`` (or the launchers in
the repository root). The GUI drives the same functions as the CLI
(``project.py``): settings and ROI are stored in ``<day>/afm_project/``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QSpinBox, QSplitter, QTableView, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

import fitting
import day_report
import pipeline
import project as pj
from gui_widgets import AnnotateTab, CurvesTab, PandasModel, run_in_background

APP_NAME = "AFM elasticity"


# --- tips ------------------------------------------------------------------------------------

class TipsTab(QWidget):

    def __init__(self, on_change):
        super().__init__()
        self.project = None
        self.on_change = on_change
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["name", "radius (µm)", "batch", "note", "valid from (ISO)",
                                              "valid to (ISO)"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.assignment = QTableView()
        self.assignment_model = PandasModel()
        self.assignment.setModel(self.assignment_model)
        buttons = QHBoxLayout()
        for label, slot in (("Add tip", self.add_row), ("Add from library", self.add_from_library),
                            ("Remove selected", self.remove_rows), ("Save selected to library", self.to_library),
                            ("Apply", self.apply)):
            button = QPushButton(label)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        buttons.addStretch()
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Tips used this day. Leave the time range empty for a single tip; with several tips "
                                "set the range so that each map falls into exactly one. Spring constant and "
                                "sensitivity are read from each JPK file."))
        layout.addLayout(buttons)
        layout.addWidget(self.table, stretch=1)
        layout.addWidget(QLabel("Assignment of maps to tips (by the time stamp in the JPK file):"))
        layout.addWidget(self.assignment, stretch=2)

    def show_project(self, project):
        self.project = project
        self.table.setRowCount(0)
        for tip in project.tips():
            self._append(tip)
        self.refresh_assignment()

    def _append(self, tip):
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, value in enumerate([tip.name, tip.radius_um, tip.batch, tip.note, tip.valid_from or "",
                                        tip.valid_to or ""]):
            self.table.setItem(row, column, QTableWidgetItem(str(value)))

    def _tips(self):
        tips = []
        for row in range(self.table.rowCount()):
            cell = [self.table.item(row, c).text().strip() if self.table.item(row, c) else "" for c in range(6)]
            tips.append(pj.Tip(cell[0], float(cell[1].replace(",", ".")), batch=cell[2], note=cell[3],
                               valid_from=cell[4] or None, valid_to=cell[5] or None))
        return tips

    def add_row(self):
        self._append(pj.Tip("new tip", 5.0))

    def add_from_library(self):
        library = pj.load_tip_library()
        if not library:
            QMessageBox.information(self, "Tip library", f"The tip library is empty ({pj.tip_library_path()}).")
            return
        names = [f"{t.name} – R = {t.radius_um} µm {t.batch}" for t in library]
        choice, ok = QInputDialog.getItem(self, "Tip library", "Tip:", names, 0, False)
        if ok:
            self._append(library[names.index(choice)])

    def remove_rows(self):
        for row in sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(row)

    def to_library(self):
        try:
            tips = self._tips()
        except ValueError as exc:
            QMessageBox.warning(self, "Tips", str(exc))
            return
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        library = {t.name: t for t in pj.load_tip_library()}
        for row in rows:
            library[tips[row].name] = tips[row]
        pj.save_tip_library(list(library.values()))
        QMessageBox.information(self, "Tip library", f"Saved {len(rows)} tip(s) to {pj.tip_library_path()}.")

    def apply(self):
        try:
            self.project.set_tips(self._tips())
            self.project.save()
        except ValueError as exc:
            QMessageBox.warning(self, "Tips", str(exc))
            return
        self.refresh_assignment()
        self.on_change()

    def refresh_assignment(self):
        table = self.project.tip_assignment()
        table["acquired"] = table["acquired"].dt.strftime("%H:%M:%S")
        self.assignment_model.set_frame(table)
        self.assignment.resizeColumnsToContents()


# --- settings --------------------------------------------------------------------------------

class SettingsTab(QWidget):
    def __init__(self, on_change):
        super().__init__()
        self.project = None
        self.on_change = on_change
        self.segment = QComboBox()
        self.segment.addItems(["approach", "retract"])
        self.models = {m: QCheckBox(m) for m in pj.MODELS}
        self.contact = QComboBox()
        self.contact.addItems(["crossing", "grid", "derivative"])
        self.degree = QComboBox()
        self.degree.addItems(["2", "3"])
        self.loss = QComboBox()
        self.loss.addItems(["soft_l1", "linear"])
        self.window_before = QDoubleSpinBox(decimals=2, minimum=0.1, maximum=5, singleStep=0.1)
        self.window_after = QDoubleSpinBox(decimals=2, minimum=0.0, maximum=5, singleStep=0.1)
        self.area = QComboBox()
        self.area.addItems(["thick_zone", "whole_cell"])
        self.primary = QComboBox()
        self.primary.addItems(list(pj.MODELS))
        self.rmse = QDoubleSpinBox(decimals=2, minimum=1, maximum=20, singleStep=0.5)
        self.min_pixels = QSpinBox(minimum=1, maximum=1000)
        self.depth = QDoubleSpinBox(decimals=2, minimum=0.1, maximum=5, singleStep=0.05)
        self.hash_label = QLabel()
        fit_box = QGroupBox("Fit (changes require processing; results go to a new folder)")
        form = QFormLayout(fit_box)
        form.addRow("Segment", self.segment)
        models = QHBoxLayout()
        for box in self.models.values():
            models.addWidget(box)
        form.addRow("Models", models)
        form.addRow("Contact method", self.contact)
        form.addRow("Baseline degree", self.degree)
        form.addRow("Loss (linear = L2)", self.loss)
        form.addRow("Contact window before candidate (µm)", self.window_before)
        form.addRow("Contact window after candidate (µm)", self.window_after)
        eval_box = QGroupBox("Evaluation (applied when loading; no refitting)")
        eform = QFormLayout(eval_box)
        eform.addRow("Area", self.area)
        eform.addRow("Primary model (decides exclusions)", self.primary)
        eform.addRow("Max RMSE / noise for a good fit", self.rmse)
        eform.addRow("Min pixels per cell", self.min_pixels)
        eform.addRow("Reference depth for h_min (µm)", self.depth)
        presets = QHBoxLayout()
        for label, slot in (("Preset: this repository (default)", self.preset_default),
                            ("Preset: AtomicJ-like (withdraw, JKR, grid, L2)", self.preset_atomicj)):
            button = QPushButton(label)
            button.clicked.connect(slot)
            presets.addWidget(button)
        save = QPushButton("Save settings")
        save.clicked.connect(self.save)
        layout = QVBoxLayout(self)
        layout.addLayout(presets)
        layout.addWidget(fit_box)
        layout.addWidget(eval_box)
        layout.addWidget(self.hash_label)
        layout.addWidget(save)
        layout.addStretch()

    def show_project(self, project):
        self.project = project
        fit, evaluation = project.settings["fit"], project.settings["evaluation"]
        self.segment.setCurrentText(fit["segment"])
        for model, box in self.models.items():
            box.setChecked(model in fit["models"])
        self.contact.setCurrentText(fit["contact_method"])
        self.degree.setCurrentText(str(fit["baseline_degree"]))
        self.loss.setCurrentText(fit["loss"])
        self.window_before.setValue(fit["contact_window_um"][0])
        self.window_after.setValue(fit["contact_window_um"][1])
        self.area.setCurrentText(evaluation["area"])
        self.primary.setCurrentText(evaluation["primary_model"])
        self.rmse.setValue(evaluation["rmse_noise_max"])
        self.min_pixels.setValue(evaluation["min_cell_pixels"])
        self.depth.setValue(evaluation["reference_depth_um"])
        self.update_hash()

    def update_hash(self):
        try:
            run = pipeline.run_dir(self.project)
            state = "results exist" if (run / "run.json").exists() else "no results yet"
            self.hash_label.setText(f"Results folder for the saved settings: results/{run.name} ({state})")
        except Exception as exc:  # e.g. tip assignment incomplete
            self.hash_label.setText(f"Results folder: unavailable ({exc})")

    def preset_default(self):
        for widget, value in ((self.segment, "approach"), (self.contact, "crossing"), (self.degree, "2"),
                              (self.loss, "soft_l1"), (self.primary, "Hertz_BEC"), (self.area, "thick_zone")):
            widget.setCurrentText(value)
        for model, box in self.models.items():
            box.setChecked(True)
        self.window_before.setValue(1.5)
        self.window_after.setValue(0.3)

    def preset_atomicj(self):
        for widget, value in ((self.segment, "retract"), (self.contact, "grid"), (self.degree, "2"),
                              (self.loss, "linear"), (self.primary, "JKR"), (self.area, "whole_cell")):
            widget.setCurrentText(value)
        for model, box in self.models.items():
            box.setChecked(model in ("JKR", "Hertz_BEC"))

    def save(self):
        fit, evaluation = self.project.settings["fit"], self.project.settings["evaluation"]
        backup = {"fit": dict(fit), "evaluation": dict(evaluation)}
        fit.update(segment=self.segment.currentText(), models=[m for m, b in self.models.items() if b.isChecked()],
                   contact_method=self.contact.currentText(), baseline_degree=int(self.degree.currentText()),
                   loss=self.loss.currentText(),
                   contact_window_um=[self.window_before.value(), self.window_after.value()])
        evaluation.update(area=self.area.currentText(), primary_model=self.primary.currentText(),
                          rmse_noise_max=self.rmse.value(), min_cell_pixels=self.min_pixels.value(),
                          reference_depth_um=self.depth.value())
        try:
            self.project.save()
        except ValueError as exc:
            fit.clear(), fit.update(backup["fit"])
            evaluation.clear(), evaluation.update(backup["evaluation"])
            QMessageBox.warning(self, "Settings", str(exc))
            return
        self.update_hash()
        self.on_change()


# --- run and report --------------------------------------------------------------------------

class RunTab(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.process_button = QPushButton("Process annotated maps")
        self.force = QCheckBox("refit all")
        self.report_button = QPushButton("Write report (CSV, XLSX, HTML)")
        self.open_button = QPushButton("Open report")
        self.open_button.setEnabled(False)
        self.progress = QProgressBar()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.summary = QTableView()
        self.summary_model = PandasModel()
        self.summary.setModel(self.summary_model)
        self.summary.setSortingEnabled(False)
        buttons = QHBoxLayout()
        for widget in (self.process_button, self.force, self.report_button, self.open_button):
            buttons.addWidget(widget)
        buttons.addStretch()
        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.progress)
        layout.addWidget(self.log, stretch=1)
        layout.addWidget(QLabel("Cells (primary model, kept pixels in the evaluated area):"))
        layout.addWidget(self.summary, stretch=3)
        self.process_button.clicked.connect(self.process)
        self.report_button.clicked.connect(self.report)
        self.open_button.clicked.connect(self.open_report)
        self.report_path = None

    def busy(self, state):
        for widget in (self.process_button, self.report_button):
            widget.setEnabled(not state)

    def on_progress(self, done, total, name):
        self.progress.setMaximum(total)
        self.progress.setValue(done)
        self.log.appendPlainText(f"[{done}/{total}] {name}")

    def process(self):
        project = self.window.project
        pending, unannotated = pipeline.pending_maps(project)
        if unannotated:
            self.log.appendPlainText(f"Not annotated, skipped: {len(unannotated)} maps")
        count = len(pending) if not self.force.isChecked() else len(project.settings["maps"]) - len(unannotated)
        if count == 0:
            self.log.appendPlainText("Nothing to process: all annotated maps are fitted with these settings.")
            self.refresh_summary()
            return
        self.busy(True)
        self.progress.setValue(0)
        self.log.appendPlainText(f"Processing {count} maps …")

        def done(run):
            self.busy(False)
            self.log.appendPlainText(f"Done: {run}")
            self.window.results_changed()

        def failed(message):
            self.busy(False)
            self.log.appendPlainText("ERROR: " + message)
            QMessageBox.critical(self, "Processing", message.split("\n")[0])

        run_in_background(pipeline.process, project, force=self.force.isChecked(), on_done=done, on_error=failed,
                          on_progress=self.on_progress)

    def report(self):
        self.busy(True)
        self.log.appendPlainText("Writing report …")

        def done(out):
            self.busy(False)
            self.report_path = out / "report.html"
            self.open_button.setEnabled(True)
            self.log.appendPlainText(f"Report: {self.report_path}")

        def failed(message):
            self.busy(False)
            self.log.appendPlainText("ERROR: " + message)
            QMessageBox.critical(self, "Report", message.split("\n")[0])

        run_in_background(day_report.export, self.window.project, on_done=done, on_error=failed,
                          on_progress=self.on_progress)

    def open_report(self):
        if self.report_path and self.report_path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.report_path)))

    def refresh_summary(self):
        project, results = self.window.project, self.window.results
        if results is None:
            self.summary_model.set_frame(pd.DataFrame({"": ["No results for the current settings."]}))
            return
        summary = pipeline.cell_summary(project, results)
        summary = summary.loc[summary["model"] == results["primary_model"].iloc[0]]
        columns = ["condition", "map", "cell_id", "pixels", "pixels_total", "excluded_nonsense", "excluded_bad_fit",
                   "excluded_manual", "modulus_median_pa", "modulus_mean_pa", "modulus_sd_pa",
                   "indentation_median_um", "height_median_um", "setpoint_nn", "evaluated"]
        self.summary_model.set_frame(summary[columns])
        self.summary.resizeColumnsToContents()


# --- main window -----------------------------------------------------------------------------

class MainWindow(QMainWindow):
    MAP_COLUMNS = ["time", "condition", "control", "tip", "setpoint (nN)", "speed (µm/s)", "ROI", "status", "file"]

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1500, 900)
        self.project = None
        self.results = None
        self.map_cache = {}
        self.current_file = None
        self.maps = QTableWidget(0, len(self.MAP_COLUMNS))
        self.maps.setHorizontalHeaderLabels(self.MAP_COLUMNS)
        self.maps.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.maps.setSelectionMode(QAbstractItemView.SingleSelection)
        self.maps.verticalHeader().setVisible(False)
        self.control = QComboBox()
        self.annotate = AnnotateTab()
        self.curves = CurvesTab()
        self.tips = TipsTab(self.project_changed)
        self.settings = SettingsTab(self.project_changed)
        self.run = RunTab(self)
        self.tabs = QTabWidget()
        for widget, name in ((self.annotate, "Annotate"), (self.curves, "Curves"), (self.tips, "Tips"),
                             (self.settings, "Settings"), (self.run, "Run / Report")):
            self.tabs.addTab(widget, name)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        control_row = QHBoxLayout()
        control_row.addWidget(QLabel("Control condition:"))
        control_row.addWidget(self.control, stretch=1)
        left_layout.addLayout(control_row)
        left_layout.addWidget(self.maps)
        left_layout.addWidget(QLabel("Double-click a condition to rename it for that map."))
        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(self.tabs)
        splitter.setSizes([560, 940])
        self.setCentralWidget(splitter)
        self.status = self.statusBar()
        open_action = QAction("Open day folder…", self, shortcut=QKeySequence.Open, triggered=self.open_dialog)
        self.menuBar().addMenu("File").addAction(open_action)
        self.maps.itemSelectionChanged.connect(self.map_selected)
        self.maps.itemChanged.connect(self.map_edited)
        self.control.currentTextChanged.connect(self.control_changed)
        self.annotate.saved.connect(self.roi_saved)
        self.tabs.setEnabled(False)
        self._filling = False

    # project
    def open_dialog(self):
        folder = QFileDialog.getExistingDirectory(self, "Open day folder (with .jpk-force-map files)")
        if folder:
            self.open_folder(folder)

    def open_folder(self, folder):
        folder = Path(folder)
        if folder.name == pj.PROJECT_DIR:
            folder = folder.parent
        if (pj.project_root(folder) / pj.SETTINGS_FILE).exists():
            self.set_project(pj.Project.open(folder))
            return
        if not any(folder.glob("*.jpk-force-map")):
            QMessageBox.warning(self, APP_NAME, f"No .jpk-force-map files in {folder}")
            return
        if QMessageBox.question(self, APP_NAME, f"Create a new project in\n{folder / pj.PROJECT_DIR}?") != QMessageBox.Yes:
            return
        self.status.showMessage("Scanning maps …")
        QApplication.setOverrideCursor(Qt.WaitCursor)

        def done(project):
            QApplication.restoreOverrideCursor()
            self.set_project(project)
            self.tabs.setCurrentWidget(self.tips)
            QMessageBox.information(self, APP_NAME, "Project created. Enter the tip (radius from the box) "
                                                    "and check the conditions of the maps.")

        def failed(message):
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, APP_NAME, message.split("\n")[0])

        run_in_background(pj.Project.create, folder, on_done=done, on_error=failed)

    def set_project(self, project):
        self.project = project
        self.map_cache.clear()
        self.current_file = None
        self.setWindowTitle(f"{APP_NAME} – {project.root.parent}")
        self.tabs.setEnabled(True)
        self.tips.show_project(project)
        self.settings.show_project(project)
        self.fill_maps()
        self.results_changed()

    def project_changed(self):
        self.fill_maps()
        self.results_changed()

    def results_changed(self):
        try:
            self.results = pipeline.load(self.project)
        except (FileNotFoundError, ValueError):
            self.results = None
        self.fill_maps()
        self.run.refresh_summary()
        self.settings.update_hash()
        if self.current_file and self.current_file in self.map_cache:
            self.curves.show_map(self.project, self.map_cache[self.current_file], self.results)

    def fill_maps(self):
        project = self.project
        self._filling = True
        maps = project.maps()
        try:
            tips = project.tip_assignment().set_index("file")
        except Exception:
            tips = pd.DataFrame(columns=["tip", "problem"])
        try:
            pending, unannotated = pipeline.pending_maps(project)
        except Exception:
            pending, unannotated = [], []
        self.maps.setRowCount(len(maps))
        for row, item in enumerate(maps.itertuples()):
            annotated = item.file not in unannotated
            status = "no ROI" if not annotated else ("to process" if item.file in pending else "fitted")
            tip = tips["tip"].get(item.file) if item.file in tips.index else None
            values = [f"{item.acquired:%H:%M}", item.condition, "yes" if item.control else "", tip or "– none –",
                      f"{item.setpoint_nn:.2f}", f"{item.speed_approach_um_s:.0f}", "yes" if annotated else "",
                      status, item.file]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column != 1:
                    cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                self.maps.setItem(row, column, cell)
        self.maps.resizeColumnsToContents()
        conditions = sorted(set(maps["condition"]))
        self.control.blockSignals(True)
        self.control.clear()
        self.control.addItems(["– none –"] + conditions)
        self.control.setCurrentText(project.settings["control"] or "– none –")
        self.control.blockSignals(False)
        self._filling = False
        if self.current_file:
            for row in range(self.maps.rowCount()):
                if self.maps.item(row, len(self.MAP_COLUMNS) - 1).text() == self.current_file:
                    self.maps.blockSignals(True)
                    self.maps.selectRow(row)
                    self.maps.blockSignals(False)

    def map_edited(self, item):
        if self._filling or item.column() != 1:
            return
        file = self.maps.item(item.row(), len(self.MAP_COLUMNS) - 1).text()
        try:
            self.project.set_condition(file, item.text())
            self.project.save()
        except ValueError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
        self.project_changed()

    def control_changed(self, text):
        if self.project is None:
            return
        self.project.settings["control"] = None if text == "– none –" else text
        self.project.save()
        self.fill_maps()
        self.results_changed()

    def map_selected(self):
        rows = {index.row() for index in self.maps.selectedIndexes()}
        if not rows:
            return
        file = self.maps.item(rows.pop(), len(self.MAP_COLUMNS) - 1).text()
        if file == self.current_file:
            return
        if self.annotate.dirty and QMessageBox.question(
                self, APP_NAME, "The ROI of the current map has unsaved changes. Discard them?") != QMessageBox.Yes:
            return
        self.load_file(file)

    def load_file(self, file):
        """Show a map, loading it in the background unless cached."""
        self.current_file = file
        if file in self.map_cache:
            self.show_map(self.map_cache[file])
            return
        self.status.showMessage(f"Loading {file} …")
        QApplication.setOverrideCursor(Qt.WaitCursor)

        def done(map_data):
            QApplication.restoreOverrideCursor()
            self.map_cache[file] = map_data
            if self.current_file == file:
                self.show_map(map_data)
            self.status.clearMessage()

        def failed(message):
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, APP_NAME, message.split("\n")[0])

        run_in_background(pipeline.load_map, self.project, file, on_done=done, on_error=failed)

    def show_map(self, map_data):
        self.annotate.show_map(self.project, map_data)
        self.curves.show_map(self.project, map_data, self.results)

    def roi_saved(self, file):
        self.map_cache.pop(file, None)  # labels and substrate plane depend on the ROI
        self.fill_maps()
        self.load_file(file)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    window = MainWindow()
    window.show()
    if len(sys.argv) > 1:
        window.open_folder(sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
