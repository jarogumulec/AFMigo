"""AFMigo – desktop GUI for one data set (a folder of JPK maps that belong together).

Start: ``uv run python gui_app.py [data folder]`` (or the launchers of a release). The GUI drives the same functions as the CLI
(``project.py``): settings and ROI are stored in ``<folder>/afm_project/``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QGridLayout, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QRadioButton, QScrollArea, QSpinBox, QSplitter, QTableView,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

import gui_help
import pipeline
import project as pj
import report
from gui_widgets import AnnotateTab, CurvesTab, PandasModel, run_in_background

APP_NAME = "AFMigo"
# The standalone manual works offline (equations as SVG); manual.html needs internet for MathJax.
# Manual and website live in docs/ (GitHub Pages: https://jarogumulec.github.io/AFMigo/).
MANUAL = next(p for p in (Path(__file__).resolve().parent / "docs" / name for name in
                          ("manual_standalone.html", "manual.html")) if p.exists())


def splitter(orientation=Qt.Horizontal):
    """Splitter with a visible, easy-to-grab handle (thin handles are invisible on macOS)."""
    widget = QSplitter(orientation)
    widget.setHandleWidth(8)
    widget.setStyleSheet("QSplitter::handle { background: #c8c8c8; }")
    return widget


# --- conditions ------------------------------------------------------------------------------

class ConditionDialog(QDialog):
    """Propose conditions from file names with a live preview."""

    def __init__(self, parent, files):
        super().__init__(parent)
        self.setWindowTitle("Guess conditions from file names")
        self.files = files
        self.auto = QRadioButton("Automatic: text before '-data-' without the prefix shared by all maps")
        self.token = QRadioButton("Token: split the text before '-data-' by a separator and take token number")
        self.regex = QRadioButton("Regular expression: first group (or the whole match) in the file name")
        self.auto.setChecked(True)
        self.separator = QLineEdit("_")
        self.separator.setMaximumWidth(60)
        self.index = QSpinBox(minimum=-10, maximum=20, value=2)
        self.pattern = QLineEdit(r"_([^_]+)-data-")
        token_row = QHBoxLayout()
        token_row.addWidget(QLabel("separator"))
        token_row.addWidget(self.separator)
        token_row.addWidget(QLabel("token (1 = first, -1 = last)"))
        token_row.addWidget(self.index)
        token_row.addStretch()
        self.preview = QTableWidget(0, 2)
        self.preview.setHorizontalHeaderLabels(["file", "proposed condition"])
        self.preview.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.error = QLabel()
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        for widget in (self.auto, self.token):
            layout.addWidget(widget)
        layout.addLayout(token_row)
        layout.addWidget(self.regex)
        layout.addWidget(self.pattern)
        layout.addWidget(self.error)
        layout.addWidget(self.preview, stretch=1)
        layout.addWidget(buttons)
        for widget in (self.auto, self.token, self.regex):
            widget.toggled.connect(self.update_preview)
        self.separator.textChanged.connect(self.update_preview)
        self.index.valueChanged.connect(self.update_preview)
        self.pattern.textChanged.connect(self.update_preview)
        self.resize(820, 520)
        self.result = {}
        self.update_preview()
        gui_help.install(self)

    def update_preview(self):
        mode = "auto" if self.auto.isChecked() else "token" if self.token.isChecked() else "regex"
        try:
            self.result = pj.propose_conditions(self.files, mode, self.separator.text(), self.index.value(),
                                                self.pattern.text())
            self.error.setText("")
        except Exception as exc:  # invalid regular expression or empty separator
            self.error.setText(f"<span style='color:#b00'>{exc}</span>")
            return
        self.preview.setRowCount(len(self.result))
        for row, (file, name) in enumerate(self.result.items()):
            self.preview.setItem(row, 0, QTableWidgetItem(file))
            self.preview.setItem(row, 1, QTableWidgetItem(name))


# --- tips ------------------------------------------------------------------------------------

class TipsTab(QWidget):
    def __init__(self, on_change):
        super().__init__()
        self.project = None
        self.on_change = on_change
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["name", "radius (µm)", "nominal k (N/m)", "batch", "note",
                                              "valid from (ISO)", "valid to (ISO)"])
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
        note = QLabel("Tips used for these maps (sphere radius from the box). Leave the time range empty for a "
                      "single tip; with several tips set the ranges so that each map falls into exactly one "
                      "(format 2026-11-03T12:30). Spring constant and sensitivity are read from each JPK file; "
                      "with the nominal k of the cantilever filled in, maps whose calibrated k differs more "
                      "than 2× are flagged (wrong tip record).")
        note.setWordWrap(True)
        layout.addWidget(note)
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
        nominal = "" if tip.nominal_k_n_m is None else tip.nominal_k_n_m
        for column, value in enumerate([tip.name, tip.radius_um, nominal, tip.batch, tip.note,
                                        tip.valid_from or "", tip.valid_to or ""]):
            self.table.setItem(row, column, QTableWidgetItem(str(value)))

    def _tips(self):
        tips = []
        for row in range(self.table.rowCount()):
            cell = [self.table.item(row, c).text().strip() if self.table.item(row, c) else "" for c in range(7)]
            nominal = float(cell[2].replace(",", ".")) if cell[2] else None
            tips.append(pj.Tip(cell[0], float(cell[1].replace(",", ".")), batch=cell[3], note=cell[4],
                               valid_from=cell[5] or None, valid_to=cell[6] or None, nominal_k_n_m=nominal))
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
        self.preset = QComboBox()
        self.segment = QComboBox()
        self.segment.addItems(["approach", "retract"])
        self.models = {m: QCheckBox(pj.model_label(m)) for m in pj.MODELS}
        self.contact = QComboBox()
        self.contact.addItems(["crossing", "grid", "derivative"])
        self.degree = QComboBox()
        self.degree.addItems(["0", "1", "2", "3"])
        self.loss = QComboBox()
        for value, label in pj.LOSS_LABELS.items():
            self.loss.addItem(label, value)
        self.window_before = QDoubleSpinBox(decimals=2, minimum=0.1, maximum=5, singleStep=0.1)
        self.window_after = QDoubleSpinBox(decimals=2, minimum=0.0, maximum=5, singleStep=0.1)
        self.area = QComboBox()
        for value, label in (("evaluable", "evaluable region (h ≥ h_min)"), ("whole_cell", "whole cell")):
            self.area.addItem(label, value)
        self.nucleus = QDoubleSpinBox(decimals=1, minimum=2, maximum=40, singleStep=1)
        self.nucleus_on = QCheckBox("Nucleus zone estimate")
        self.nucleus_on.toggled.connect(self.nucleus.setEnabled)
        self.primary = QComboBox()
        for model in pj.MODELS:
            self.primary.addItem(pj.model_label(model), model)
        self.rmse = QDoubleSpinBox(decimals=2, minimum=1, maximum=20, singleStep=0.5)
        self.min_pixels = QSpinBox(minimum=1, maximum=1000)
        self.depth = QDoubleSpinBox(decimals=2, minimum=0.1, maximum=5, singleStep=0.05)
        self.hash_label = QLabel()
        self.hash_label.setWordWrap(True)
        self.hmin_label = QLabel()
        self.hmin_label.setWordWrap(True)

        # Rows reflow when the window is narrow (macOS keeps form fields at their size hint by default).
        preset_box = QGroupBox("Presets (stored on this computer)")
        preset_grid = QGridLayout(preset_box)
        preset_grid.addWidget(self.preset, 0, 0, 1, 2)
        for i, (label, slot) in enumerate((("Load into form", self.load_preset), ("Save form as preset…", self.save_preset),
                                           ("Delete preset", self.delete_preset),
                                           ("Copy from another project…", self.copy_project))):
            button = QPushButton(label)
            button.clicked.connect(slot)
            preset_grid.addWidget(button, 1 + i // 2, i % 2)

        fit_box = QGroupBox("Fit")
        form = QFormLayout(fit_box)
        fit_note = QLabel("Changes require processing; results go to a new folder.")
        fit_note.setWordWrap(True)
        form.addRow(fit_note)
        form.addRow("Segment", self.segment)
        models = QGridLayout()
        for i, box in enumerate(self.models.values()):
            models.addWidget(box, i // 2, i % 2)
        form.addRow("Models", models)
        form.addRow("Contact method", self.contact)
        form.addRow("Baseline degree", self.degree)
        form.addRow("Loss", self.loss)
        form.addRow("Contact window before candidate (µm)", self.window_before)
        form.addRow("Contact window after candidate (µm)", self.window_after)
        eval_box = QGroupBox("Evaluation")
        eform = QFormLayout(eval_box)
        eval_note = QLabel("Applied when results are loaded; no refitting.")
        eval_note.setWordWrap(True)
        eform.addRow(eval_note)
        eform.addRow("Area", self.area)
        eform.addRow("Primary model (decides exclusions)", self.primary)
        eform.addRow("Max RMSE / noise for a good fit", self.rmse)
        eform.addRow("Min pixels per cell", self.min_pixels)
        depth_row = QHBoxLayout()
        depth_row.addWidget(self.depth)
        depth_row.addWidget(self.hmin_label, stretch=1)
        eform.addRow("Evaluable region: typical indentation δ_ref (µm)", depth_row)
        eform.addRow(self.nucleus_on)
        eform.addRow("Nucleus zone diameter (µm)", self.nucleus)
        for combo in (self.preset, self.area, self.primary):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(16)
        for layout_ in (form, eform):
            layout_.setRowWrapPolicy(QFormLayout.WrapLongRows)
            layout_.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            for row in range(layout_.rowCount()):
                item = layout_.itemAt(row, QFormLayout.LabelRole)
                if item is not None and isinstance(item.widget(), QLabel):
                    item.widget().setWordWrap(True)
        self.depth.valueChanged.connect(self.update_hmin)
        self.contact.currentTextChanged.connect(self.update_window_state)
        save = QPushButton("Save settings to project")
        save.clicked.connect(self.save)
        help_label = QLabel("Help > Manual explains every setting and the mathematics behind it.")
        help_label.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(preset_box)
        layout.addWidget(fit_box)
        layout.addWidget(eval_box)
        layout.addWidget(self.hash_label)
        layout.addWidget(save)
        layout.addWidget(help_label)
        layout.addStretch()

    def refresh_presets(self, select=None):
        self.preset.clear()
        self.preset.addItems(list(pj.load_presets()))
        if select:
            self.preset.setCurrentText(select)

    def show_project(self, project):
        self.project = project
        self.refresh_presets()
        self.fill(project.settings)

    def fill(self, settings):
        fit, evaluation = settings["fit"], settings["evaluation"]
        self.segment.setCurrentText(fit["segment"])
        for model, box in self.models.items():
            box.setChecked(model in fit["models"])
        self.contact.setCurrentText(fit["contact_method"])
        self.degree.setCurrentText(str(fit["baseline_degree"]))
        self.loss.setCurrentIndex(max(self.loss.findData(fit["loss"]), 0))
        self.window_before.setValue(fit["contact_window_um"][0])
        self.window_after.setValue(fit["contact_window_um"][1])
        self.area.setCurrentIndex(max(self.area.findData(pj.RENAMED_AREAS.get(evaluation["area"],
                                                                             evaluation["area"])), 0))
        self.nucleus.setValue(evaluation.get("nucleus_diameter_um", 12.0))
        self.nucleus_on.setChecked(evaluation.get("nucleus_zone", True))
        self.nucleus.setEnabled(self.nucleus_on.isChecked())
        self.primary.setCurrentIndex(max(self.primary.findData(evaluation["primary_model"]), 0))
        self.rmse.setValue(evaluation["rmse_noise_max"])
        self.min_pixels.setValue(evaluation["min_cell_pixels"])
        self.depth.setValue(evaluation["reference_depth_um"])
        self.update_hash()
        self.update_hmin()
        self.update_window_state()

    def update_hmin(self):
        """h_min = sqrt(R * reference depth) / chi_max for the tip radii of this project."""
        if self.project is None:
            return
        chi_max = self.project.settings["evaluation"]["chi_max"]
        radii = sorted({tip.radius_um for tip in self.project.tips()}) or [5.0]
        values = ", ".join(f"{(r * self.depth.value()) ** 0.5 / chi_max:.2f} µm for R = {r:g} µm" for r in radii)
        self.hmin_label.setText(f"h_min = {values} (χ_max = {chi_max:g})")

    def update_window_state(self):
        uses_window = self.contact.currentText() != "grid"
        self.window_before.setEnabled(uses_window)
        self.window_after.setEnabled(uses_window)

    def form(self):
        """Settings currently shown in the form (fit and evaluation parts)."""
        fit = dict(self.project.settings["fit"])
        evaluation = dict(self.project.settings["evaluation"])
        fit.update(segment=self.segment.currentText(), models=[m for m, b in self.models.items() if b.isChecked()],
                   contact_method=self.contact.currentText(), baseline_degree=int(self.degree.currentText()),
                   loss=self.loss.currentData(),
                   contact_window_um=[self.window_before.value(), self.window_after.value()])
        evaluation.update(area=self.area.currentData(), nucleus_zone=self.nucleus_on.isChecked(),
                          nucleus_diameter_um=self.nucleus.value(),
                          primary_model=self.primary.currentData(),
                          rmse_noise_max=self.rmse.value(), min_cell_pixels=self.min_pixels.value(),
                          reference_depth_um=self.depth.value())
        return {"fit": fit, "evaluation": evaluation}

    def update_hash(self):
        try:
            run = pipeline.run_dir(self.project)
            state = "results exist" if (run / "run.json").exists() else "no results yet"
            self.hash_label.setText(f"Results folder for the saved settings: results/{run.name} ({state})")
        except Exception as exc:  # e.g. tip assignment incomplete
            self.hash_label.setText(f"Results folder: unavailable ({exc})")

    def load_preset(self):
        name = self.preset.currentText()
        presets = pj.load_presets()
        if name in presets:
            self.fill({"fit": {**self.project.settings["fit"], **presets[name]["fit"]},
                       "evaluation": {**self.project.settings["evaluation"], **presets[name]["evaluation"]}})
            self.hash_label.setText(f"Loaded preset {name!r} into the form; used when processing or after Save settings.")

    def save_preset(self):
        name, ok = QInputDialog.getText(self, "Save preset", "Preset name:")
        if not ok:
            return
        try:
            pj.save_preset(name, self.form())
        except ValueError as exc:
            QMessageBox.warning(self, "Presets", str(exc))
            return
        self.refresh_presets(select=name.strip())

    def delete_preset(self):
        name = self.preset.currentText()
        try:
            pj.delete_preset(name)
        except (ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Presets", str(exc))
            return
        self.refresh_presets()

    def copy_project(self):
        folder = QFileDialog.getExistingDirectory(self, "Copy settings from the project in folder")
        if not folder:
            return
        try:
            other = pj.Project.open(folder)
        except (FileNotFoundError, ValueError) as exc:
            QMessageBox.warning(self, "Copy settings", str(exc))
            return
        self.fill({"fit": other.settings["fit"], "evaluation": other.settings["evaluation"]})
        self.hash_label.setText(f"Copied settings of {other.root.parent.name} into the form; used when processing "
                                f"or after Save settings.")

    def unsaved(self) -> bool:
        """The form differs from the settings stored in the project."""
        form = self.form()
        return any(form[part] != self.project.settings[part] for part in ("fit", "evaluation"))

    def save(self) -> bool:
        backup = {"fit": dict(self.project.settings["fit"]), "evaluation": dict(self.project.settings["evaluation"])}
        pj.apply_preset(self.project, self.form())
        try:
            self.project.save()
        except ValueError as exc:
            pj.apply_preset(self.project, backup)
            QMessageBox.warning(self, "Settings", str(exc))
            return False
        self.update_hash()
        for warning in pj.settings_warnings(self.project.settings):
            QMessageBox.information(self, "Settings", warning)
        self.on_change()
        return True


# --- run and report --------------------------------------------------------------------------

class RunTab(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.process_button = QPushButton("Process annotated maps")
        self.force = QCheckBox("refit all")
        self.write_report = QCheckBox("Write report after processing (CSV, XLSX, HTML)")
        self.write_report.setChecked(True)
        self.open_button = QPushButton("Open report")
        self.open_button.setEnabled(False)
        self.export_button = QPushButton("Export report to…")
        self.export_button.setEnabled(False)
        self.progress = QProgressBar()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.version_note = QLabel()
        self.version_note.setWordWrap(True)
        self.version_note.setStyleSheet("color: #a05000;")
        self.version_note.hide()
        self.summary = QTableView()
        self.summary_model = PandasModel()
        self.summary.setModel(self.summary_model)
        buttons = QHBoxLayout()
        for widget in (self.process_button, self.force, self.write_report, self.open_button, self.export_button):
            buttons.addWidget(widget)
        buttons.addStretch()
        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.progress)
        layout.addWidget(self.log, stretch=1)
        layout.addWidget(self.version_note)
        layout.addWidget(QLabel("Cells (primary model, kept pixels per region):"))
        layout.addWidget(self.summary, stretch=3)
        self.process_button.clicked.connect(self.process)
        self.open_button.clicked.connect(self.open_report)
        self.export_button.clicked.connect(self.export_report)
        self.report_path = None

    def busy(self, state):
        for widget in (self.process_button, self.write_report):
            widget.setEnabled(not state)

    def on_progress(self, done, total, name):
        self.progress.setMaximum(total)
        self.progress.setValue(done)
        self.log.appendPlainText(f"[{done}/{total}] {name}")

    def process(self):
        settings = self.window.settings
        if settings.unsaved():  # the form is what the user sees; process with it
            if not settings.save():
                return
            self.log.appendPlainText("Settings from the Settings tab saved to the project.")
        project = self.window.project
        pending, unannotated = pipeline.pending_maps(project)
        if unannotated:
            self.log.appendPlainText(f"Not annotated, skipped: {len(unannotated)} maps")
        count = len(pending) if not self.force.isChecked() else len(project.settings["maps"]) - len(unannotated)
        if count == 0:
            self.log.appendPlainText("Nothing to process: all annotated maps are fitted with these settings.")
            self.refresh_summary()
            if self.write_report.isChecked():
                self.report()
            return
        self.busy(True)
        self.progress.setValue(0)
        self.log.appendPlainText(f"Processing {count} maps …")

        def done(run):
            self.busy(False)
            messages = pipeline.run_messages(run)
            for line in messages:
                self.log.appendPlainText(line)
            self.log.appendPlainText(f"Done: {run}")
            self.window.results_changed()
            if self.write_report.isChecked():
                self.report()
            if messages:
                errors = sum(line.startswith("ERROR") for line in messages)
                QMessageBox.warning(self, "Processing", f"{errors} maps failed, {len(messages) - errors} maps "
                                    "with warnings (see the log). Maps with warnings were evaluated.")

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
            self.export_button.setEnabled(True)
            self.log.appendPlainText(f"Report: {self.report_path}")

        def failed(message):
            self.busy(False)
            self.log.appendPlainText("ERROR: " + message)
            QMessageBox.critical(self, "Report", message.split("\n")[0])

        run_in_background(report.export, self.window.project, on_done=done, on_error=failed,
                          on_progress=self.on_progress)

    def export_report(self):
        """Copy the written report (HTML, CSV, XLSX) to a chosen folder under a chosen name."""
        if not (self.report_path and self.report_path.exists()):
            return
        suggested = Path.home() / f"{self.window.project.root.parent.name}_report.html"
        target, _ = QFileDialog.getSaveFileName(self, "Export report to", str(suggested), "HTML report (*.html)")
        if not target:
            return
        try:
            written = report.copy_report(self.report_path.parent, Path(target))
        except OSError as exc:
            QMessageBox.critical(self, "Export report", str(exc))
            return
        self.log.appendPlainText("Exported: " + ", ".join(str(p) for p in written))

    def open_report(self):
        if self.report_path and self.report_path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.report_path)))

    def refresh_version_note(self):
        outdated = pipeline.outdated_maps(self.window.project)
        if not outdated:
            self.version_note.hide()
            return
        versions = ", ".join(sorted(set(outdated.values())))
        self.version_note.setText(
            f"{len(outdated)} maps were fitted by an older version ({versions}); their results are kept and shown. "
            f"To recompute them with {pj.CODE_VERSION}, tick 'refit all' and process (results can differ, "
            "see Help > About).")
        self.version_note.show()

    def refresh_summary(self):
        self.refresh_version_note()
        project, results = self.window.project, self.window.results
        if results is None:
            self.summary_model.set_frame(pd.DataFrame({"": ["No results for the current settings."]}))
            return
        summary = pipeline.cell_summary(project, results)
        summary = summary.loc[summary["model"] == results["primary_model"].iloc[0]]
        columns = ["condition", "map", "cell_id", "region", "modulus_median_pa", "modulus_mean_pa",
                   "indentation_median_um", "indentation_mean_um", "r2_median", "modulus_sd_pa", "pixels",
                   "pixels_total", "excluded_nonsense", "excluded_bad_fit", "excluded_manual", "height_median_um",
                   "setpoint_nn", "evaluated"]
        self.summary_model.set_frame(summary[columns])
        self.summary.resizeColumnsToContents()


# --- main window -----------------------------------------------------------------------------

class MainWindow(QMainWindow):
    MAP_COLUMNS = ["time", "file", "condition", "control", "tip", "setpoint (nN)", "speed (µm/s)", "step (µm)",
                   "ROI", "status"]
    FILE, CONDITION = 1, 2

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {pj.CODE_VERSION}")
        self.project = None
        self.results = None
        self.results_request = 0  # only the latest background load of results is shown
        self.map_cache = {}
        self.current_file = None
        self.maps = QTableWidget(0, len(self.MAP_COLUMNS))
        self.maps.setHorizontalHeaderLabels(self.MAP_COLUMNS)
        self.maps.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.maps.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.maps.verticalHeader().setVisible(False)
        self.maps.setMinimumWidth(160)
        self.control = QComboBox()
        self.annotate = AnnotateTab()
        self.curves = CurvesTab()
        self.tips = TipsTab(self.project_changed)
        self.settings = SettingsTab(self.project_changed)
        self.run = RunTab(self)
        self.tabs = QTabWidget()
        self.tabs.setMinimumWidth(300)
        for widget, name in ((self.tips, "Tips"), (self.annotate, "Annotate"), (self.settings, "Settings"),
                             (self.run, "Run / Report"), (self.curves, "Curves")):
            # Scroll area: a tab never forces a minimum window width; narrow windows scroll instead.
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(widget)
            self.tabs.addTab(scroll, name)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        control_row = QHBoxLayout()
        control_row.addWidget(QLabel("Control:"))
        control_row.addWidget(self.control, stretch=1)
        condition_row = QVBoxLayout()
        for label, slot in (("Set condition of selected…", self.set_selected_condition),
                            ("Guess conditions…", self.guess_conditions)):
            button = QPushButton(label)
            button.clicked.connect(slot)
            condition_row.addWidget(button)
        left_layout.addLayout(control_row)
        left_layout.addLayout(condition_row)
        left_layout.addWidget(self.maps)
        hint = QLabel("Double-click a condition to rename it; select several rows (Shift/Ctrl/Cmd) to set them "
                      "together. Drag the grey bar to resize this panel.")
        hint.setWordWrap(True)
        left_layout.addWidget(hint)
        main = splitter()
        main.addWidget(left)
        main.addWidget(self.tabs)
        main.setStretchFactor(0, 0)
        main.setStretchFactor(1, 1)
        main.setSizes([480, 920])
        left.setMinimumWidth(150)
        self.setCentralWidget(main)
        self.status = self.statusBar()
        file_menu = self.menuBar().addMenu("File")
        file_menu.addAction(QAction("Open data folder…", self, shortcut=QKeySequence.Open, triggered=self.open_dialog))
        help_menu = self.menuBar().addMenu("Help")
        help_menu.addAction(QAction("Manual", self, shortcut=QKeySequence.HelpContents, triggered=self.open_manual))
        help_menu.addAction(QAction("About", self, triggered=self.about))
        self.maps.currentCellChanged.connect(self.current_changed)
        self.maps.itemChanged.connect(self.map_edited)
        self.control.currentTextChanged.connect(self.control_changed)
        self.annotate.saved.connect(self.roi_saved)
        self.tabs.setEnabled(False)
        gui_help.install(self)
        self._filling = False

    def show_tab(self, widget):
        for index in range(self.tabs.count()):
            if self.tabs.widget(index).widget() is widget:
                self.tabs.setCurrentIndex(index)

    # help
    def open_manual(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(MANUAL)))

    def about(self):
        QMessageBox.about(self, APP_NAME, f"{APP_NAME} {pj.CODE_VERSION} ({pj.CODE_VERSION_NOTE}).\n\n"
                          f"Code {pipeline.code_version()}, project format {pj.SCHEMA_VERSION}.\n"
                          "Changes between versions: CHANGELOG.md next to the program. Results of maps fitted by "
                          "an older version are kept; the Run tab lists them and 'refit all' recomputes them.")

    # project
    def open_dialog(self):
        folder = QFileDialog.getExistingDirectory(self, "Open data folder (with .jpk-force-map files)")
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
            self.show_tab(self.tips)
            QMessageBox.information(self, APP_NAME, "Project created. Enter the tip (radius from the box) "
                                                    "and check the conditions of the maps.")

        def failed(message):
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, APP_NAME, message.split("\n")[0])

        run_in_background(pj.Project.create, folder, on_done=done, on_error=failed)

    def set_project(self, project):
        self.project = project
        self.results = None
        self.map_cache.clear()
        self.current_file = None
        self.setWindowTitle(f"{APP_NAME} {pj.CODE_VERSION} – {project.root.parent}")
        self.tabs.setEnabled(True)
        self.tips.show_project(project)
        self.settings.show_project(project)
        self.fill_maps()
        self.results_changed()

    def project_changed(self):
        self.fill_maps()
        self.results_changed()
        self.settings.update_hmin()

    def results_changed(self):
        """Load the results in the background: a map without cached preview is read from the raw file,
        minutes for a large map on a slow PC (issue #8). Results of an older request are discarded."""
        self.results_request += 1
        request, project = self.results_request, self.project
        self.status.showMessage("Loading results …")

        def current():
            return request == self.results_request and project is self.project

        def done(results):
            if current():
                self.show_results(results)

        def failed(message):
            if current():
                self.show_results(None)
                QMessageBox.critical(self, APP_NAME, "Results could not be loaded: " + message.split("\n")[0])

        run_in_background(load_results, project, on_done=done, on_error=failed)

    def show_results(self, results):
        self.results = results
        self.status.clearMessage()
        self.fill_maps()
        self.run.refresh_summary()
        self.settings.update_hash()
        if self.current_file and self.current_file in self.map_cache:
            self.curves.show_map(self.project, self.map_cache[self.current_file], self.results)

    def file_at(self, row):
        return self.maps.item(row, self.FILE).text()

    def fill_maps(self):
        project = self.project
        self._filling = True
        self.maps.blockSignals(True)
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
            values = [f"{item.acquired:%H:%M}", item.file, item.condition, "yes" if item.control else "",
                      tip or "– none –", f"{item.setpoint_nn:.2f}", f"{item.speed_approach_um_s:.0f}",
                      f"{item.step_x_um:.2f}", "yes" if annotated else "", status]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column != self.CONDITION:
                    cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                self.maps.setItem(row, column, cell)
            if item.file == self.current_file:
                self.maps.setCurrentCell(row, 0)
        self.maps.resizeColumnsToContents()
        gui_help.install(self.maps)
        self.maps.horizontalHeader().setSectionResizeMode(self.FILE, QHeaderView.Interactive)
        self.maps.setColumnWidth(self.FILE, min(self.maps.columnWidth(self.FILE), 260))
        conditions = sorted(set(maps["condition"]))
        self.control.blockSignals(True)
        self.control.clear()
        self.control.addItems(["– none –"] + conditions)
        self.control.setCurrentText(project.settings["control"] or "– none –")
        self.control.blockSignals(False)
        self.maps.blockSignals(False)
        self._filling = False

    def selected_files(self):
        return [self.file_at(r) for r in sorted({i.row() for i in self.maps.selectedIndexes()})]

    def set_selected_condition(self):
        files = self.selected_files()
        if not files:
            QMessageBox.information(self, APP_NAME, "Select one or more maps first.")
            return
        conditions = sorted(set(self.project.settings["maps"].values()))
        name, ok = QInputDialog.getItem(self, "Set condition", f"Condition for {len(files)} map(s):", conditions,
                                        0, True)
        if ok and name.strip():
            for file in files:
                self.project.set_condition(file, name)
            self.project.save()
            self.project_changed()

    def guess_conditions(self):
        files = list(self.project.settings["maps"])
        dialog = ConditionDialog(self, files)
        if dialog.exec() != QDialog.Accepted:
            return
        selected = self.selected_files()
        target = selected if len(selected) > 1 else files
        for file in target:
            self.project.set_condition(file, dialog.result[file])
        if self.project.settings["control"] not in set(self.project.settings["maps"].values()):
            self.project.settings["control"] = pj.propose_control(set(self.project.settings["maps"].values()))
        self.project.save()
        self.project_changed()

    def map_edited(self, item):
        if self._filling or item.column() != self.CONDITION:
            return
        file = self.file_at(item.row())
        try:
            self.project.set_condition(file, item.text())
            if self.project.settings["control"] not in set(self.project.settings["maps"].values()):
                self.project.settings["control"] = None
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

    def current_changed(self, row, column, previous_row, previous_column):
        if self._filling or row < 0 or self.maps.item(row, self.FILE) is None:
            return
        file = self.file_at(row)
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


def load_results(project):
    """Results of the current settings, or None when there are none yet."""
    try:
        return pipeline.load(project)
    except (FileNotFoundError, ValueError):
        return None


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    window = MainWindow()
    # Size from the available screen (macOS reports logical points, e.g. 1440 x 900 on a 2560 x 1600 display).
    screen = app.primaryScreen().availableGeometry()
    window.resize(int(min(1500, screen.width() * 0.95)), int(min(950, screen.height() * 0.92)))
    window.move(screen.left() + (screen.width() - window.width()) // 2, screen.top() + 10)
    window.show()
    if len(sys.argv) > 1:
        window.open_folder(sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
