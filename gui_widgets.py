"""Reusable GUI parts: background worker, pandas table model, matplotlib canvas,
annotation and curve-viewer tabs. All computation goes through project/pipeline."""

from __future__ import annotations

import json
import traceback
from pathlib import Path

import numpy as np
import pandas as pd
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.colors import Normalize, PowerNorm
from matplotlib.figure import Figure
from matplotlib import patheffects
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QSizePolicy, QSplitter, QTextEdit, QVBoxLayout, QWidget)

import fitting
import gui_help
import pipeline
import project as pj

MODEL_STYLES = {"DMT": ("tab:blue", "-", 3.0), "JKR": ("tab:green", "--", 2.0),
                "Hertz": ("tab:purple", ":", 2.0), "Hertz_BEC": ("tab:red", "-", 1.5),
                "Hertz_BEC_Dimitriadis": ("tab:brown", "-.", 1.5)}
EXCLUSION_MARKERS = {"bad_fit": ("x", "black"), "nonsense": ("x", "red"), "manual": ("s", "blue")}


# --- background work -------------------------------------------------------------------------

class WorkerSignals(QObject):
    progress = Signal(int, int, str)
    finished = Signal(object)
    failed = Signal(str)


class Worker(QRunnable):
    """Run ``function(*args, progress=..., **kwargs)`` in the thread pool; the GUI stays responsive."""

    def __init__(self, function, *args, with_progress=False, **kwargs):
        super().__init__()
        self.function, self.args, self.kwargs = function, args, kwargs
        self.with_progress = with_progress
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            if self.with_progress:
                self.kwargs["progress"] = lambda done, total, name: self.signals.progress.emit(done, total, name)
            result = self.function(*self.args, **self.kwargs)
        except Exception as exc:  # reported in the GUI, never swallowed
            self.signals.failed.emit(f"{exc}\n\n{traceback.format_exc()}")
        else:
            self.signals.finished.emit(result)


_RUNNING = set()  # keep Python references: otherwise the worker and its signals are garbage-collected


def run_in_background(function, *args, on_done=None, on_error=None, on_progress=None, **kwargs):
    worker = Worker(function, *args, with_progress=on_progress is not None, **kwargs)
    worker.setAutoDelete(False)
    _RUNNING.add(worker)
    release = lambda *_: _RUNNING.discard(worker)
    if on_done:
        worker.signals.finished.connect(on_done)
    if on_progress:
        worker.signals.progress.connect(on_progress)
    worker.signals.failed.connect(on_error or (lambda message: QMessageBox.critical(None, "Error", message)))
    worker.signals.finished.connect(release)
    worker.signals.failed.connect(release)
    QThreadPool.globalInstance().start(worker)
    return worker


# --- tables and canvas -----------------------------------------------------------------------

class PandasModel(QAbstractTableModel):
    def __init__(self, frame: pd.DataFrame | None = None):
        super().__init__()
        self.frame = pd.DataFrame() if frame is None else frame

    def set_frame(self, frame):
        self.beginResetModel()
        self.frame = frame.reset_index(drop=True)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return len(self.frame)

    def columnCount(self, parent=QModelIndex()):
        return len(self.frame.columns)

    def data(self, index, role=Qt.DisplayRole):
        if role != Qt.DisplayRole or not index.isValid():
            return None
        value = self.frame.iat[index.row(), index.column()]
        if isinstance(value, (float, np.floating)):
            return "" if np.isnan(value) else f"{value:.4g}"
        return str(value)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            return str(self.frame.columns[section]) if orientation == Qt.Horizontal else str(section + 1)
        return None


class Canvas(QWidget):
    """Matplotlib figure with a "Save figure…" button.

    ``name_hint()`` returns (folder, file name without suffix) proposed in the save
    dialog, e.g. (afm_project/report/figures, "<map>_modulus_Hertz_BEC").
    """

    def __init__(self, figsize=(5, 4), name_hint=None):
        super().__init__()
        self.figure = Figure(figsize=figsize, constrained_layout=True)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setFocusPolicy(Qt.StrongFocus)
        self.canvas.setMinimumSize(200, 180)
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.name_hint = name_hint
        save = QPushButton("Save figure…")
        save.clicked.connect(self.save)
        top = QHBoxLayout()
        top.addStretch()
        top.addWidget(save)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(top)
        layout.addWidget(self.canvas)

    def save(self):
        folder, name = self.name_hint() if self.name_hint else (Path.home(), "figure")
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(self, "Save figure", str(folder / f"{name}.png"),
                                              "PNG (*.png);;PDF (*.pdf);;SVG (*.svg)")
        if path:
            self.figure.savefig(path, dpi=200, bbox_inches="tight")


def border_inset(ax, info, points=1.0):
    """``points`` of the screen in µm (x, y) for this axes: outlines on the map border are drawn this far
    inside, so that they just touch the inner edge of the frame."""
    box = ax.get_window_extent()
    pixels = points * ax.figure.dpi / 72
    return pixels * info["size_x_um"] / max(box.width, 1), pixels * info["size_y_um"] / max(box.height, 1)


# Cell numbers stay readable on light and dark map colours.
LABEL_OUTLINE = [patheffects.withStroke(linewidth=3, foreground="black")]


def draw_map(ax, values, info, cmap="viridis", norm=None, label="", cells=None, colorbar=True):
    extent = [0, info["size_x_um"], 0, info["size_y_um"]]
    ax.set_facecolor("#bcbcbc")
    image = ax.imshow(values, origin="lower", extent=extent, interpolation="nearest", cmap=cmap, norm=norm)
    if colorbar:
        bar = ax.figure.colorbar(image, ax=ax, shrink=0.85, label=label)
        if isinstance(norm, PowerNorm):
            bar.set_ticks([t for t in MaxNLocator(6).tick_values(0, norm.vmax) if t <= norm.vmax])
    for cell_id, cell in (cells or {}).items():
        vertices = fitting.display_vertices(cell["vertices_um"], info, border_inset(ax, info))
        if cell.get("exclude"):  # drawn only to keep it out of the background; not analysed
            ax.plot(*np.vstack([vertices, vertices[0]]).T, color="#9e9e9e", lw=1.2, ls="--")
            ax.text(*vertices.mean(axis=0), f"{cell_id} excl.", color="#e0e0e0", fontsize=10, ha="center",
                    va="center", path_effects=LABEL_OUTLINE)
            continue
        ax.plot(*np.vstack([vertices, vertices[0]]).T, color="cyan", lw=1.2)
        ax.text(*vertices.mean(axis=0), str(cell_id), color="white", fontsize=13, fontweight="bold", ha="center",
                va="center", path_effects=LABEL_OUTLINE)
    ax.set(xlabel="x (µm)", ylabel="y (µm)")
    return image



# --- annotation ------------------------------------------------------------------------------

class AnnotateTab(QWidget):
    """Draw one polygon per cell on the height map; close a polygon by clicking its first vertex.

    The ROI file is written only by an explicit Save, in the same format as the CLI annotator.
    """
    saved = Signal(str)

    def __init__(self):
        super().__init__()
        self.project = None
        self.map_data = None
        self.cells = []
        self.selector = None
        self.canvas = Canvas((6, 5), name_hint=self.figure_name)
        self.status = QLabel("Select a map on the left.")
        self.save_button = QPushButton("Save ROI")
        self.undo_button = QPushButton("Remove last cell")
        self.clear_button = QPushButton("Remove all cells")
        self.snap = QCheckBox("Snap to map border")
        self.snap.setChecked(True)
        self.exclude = QCheckBox("Draw as excluded object")
        buttons = QHBoxLayout()
        for button in (self.save_button, self.undo_button, self.clear_button, self.snap, self.exclude):
            buttons.addWidget(button)
        buttons.addStretch()
        layout = QVBoxLayout(self)
        layout.addLayout(buttons)
        layout.addWidget(self.status)
        layout.addWidget(self.canvas, stretch=1)
        self.save_button.clicked.connect(self.save)
        self.undo_button.clicked.connect(self.undo)
        self.clear_button.clicked.connect(self.clear)
        self.dirty = False

    def figure_name(self):
        stem = Path(self.map_data["file"]).stem if self.map_data else "map"
        folder = self.project.report_dir / "figures" if self.project else Path.home()
        return folder, f"{stem.replace('.jpk-force-map', '')}_height_ROI"

    def show_map(self, project, map_data):
        self.project, self.map_data = project, map_data
        roi_file = project.roi_dir / f"{Path(map_data['file']).stem}.json"
        self.cells = json.loads(roi_file.read_text(encoding="utf-8"))["cells"] if roi_file.exists() else []
        self.dirty = False
        self.redraw()

    def redraw(self):
        figure = self.canvas.figure
        figure.clear()
        ax = figure.add_subplot()
        info = self.map_data["info"]
        draw_map(ax, self.map_data["height"], info, label="end-of-approach height (µm)",
                 cells={c["id"]: c for c in self.cells})
        missing = np.argwhere(~self.map_data["acquired"])
        if len(missing):
            xy = [fitting.pixel_center(x, y, info) for y, x in missing]
            ax.scatter(*np.asarray(xy).T, marker="x", s=18, color="red", label="not acquired")
            ax.legend(loc="upper right")
        ax.set_title(self.map_data["file"], fontsize=9)
        self.selector = fitting.CellPolygonSelector(ax, self.add_cell, useblit=False)
        self.canvas.canvas.draw_idle()
        state = " (unsaved changes)" if self.dirty else ""
        excluded = sum(bool(c.get("exclude")) for c in self.cells)
        objects = f" and {excluded} excluded objects" if excluded else ""
        self.status.setText(f"{len(self.cells) - excluded} cells{objects}{state}. Click vertices, close a polygon by "
                            f"clicking its first vertex; Esc discards the polygon being drawn.")

    def add_cell(self, vertices):
        if len(vertices) < 3:
            return
        next_id = max((c["id"] for c in self.cells), default=0) + 1
        vertices = [list(map(float, v)) for v in vertices]
        if self.snap.isChecked():
            vertices = fitting.snap_to_border(vertices, self.map_data["info"])
        cell = {"id": next_id, "vertices_um": vertices}
        if self.exclude.isChecked():
            cell["exclude"] = True
        self.cells.append(cell)
        self.dirty = True
        self.redraw()

    def undo(self):
        if self.cells:
            self.cells.pop()
            self.dirty = True
            self.redraw()

    def clear(self):
        if self.cells and QMessageBox.question(self, "Remove cells", "Remove all cells of this map?") == QMessageBox.Yes:
            self.cells = []
            self.dirty = True
            self.redraw()

    def save(self):
        if self.map_data is None:
            return
        roi_file = self.project.roi_dir / f"{Path(self.map_data['file']).stem}.json"
        if not self.cells:
            if roi_file.exists() and QMessageBox.question(
                    self, "Delete ROI", "No cells left. Delete the ROI file of this map?") == QMessageBox.Yes:
                roi_file.unlink()
            self.dirty = False
            self.saved.emit(self.map_data["file"])
            return
        roi = {"source": self.map_data["file"], "grid": self.map_data["info"], "cells": self.cells}
        fitting.validate_roi(roi, Path(self.map_data["file"]), self.map_data["info"])
        roi_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = roi_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(roi, indent=2), encoding="utf-8")
        tmp.replace(roi_file)
        self.dirty = False
        self.status.setText(f"Saved {len(self.cells)} cells to {roi_file.name}.")
        self.saved.emit(self.map_data["file"])


# --- curve viewer ----------------------------------------------------------------------------

class CurvesTab(QWidget):
    """Map on the left (modulus of the primary model or height), curves of the clicked pixel on
    the right, with all model fits for the current settings and manual exclusion."""
    exclusion_changed = Signal()

    def __init__(self):
        super().__init__()
        self.project = None
        self.map_data = None
        self.results = None
        self.pixel = None
        self.map_canvas = Canvas((4.5, 4), name_hint=self.map_figure_name)
        self.curve_canvas = Canvas((5.5, 4), name_hint=self.curve_figure_name)
        self.view = QComboBox()
        self.view_keys = []  # ("modulus", model) for each fitted model, ("height",), ("thickness",)
        self.show_other = QCheckBox("show other segment")
        self.show_other.setChecked(True)
        self.exclude_button = QPushButton("Exclude pixel")
        self.exclude_button.setEnabled(False)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(170)
        top = QHBoxLayout()
        top.addWidget(QLabel("Map:"))
        top.addWidget(self.view)
        top.addWidget(self.show_other)
        top.addStretch()
        top.addWidget(self.exclude_button)
        splitter = QSplitter()
        splitter.addWidget(self.map_canvas)
        splitter.addWidget(self.curve_canvas)
        splitter.setSizes([450, 650])
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(splitter, stretch=1)
        layout.addWidget(self.details)
        self.view.currentIndexChanged.connect(self.draw_map)
        self.show_other.toggled.connect(self.draw_curves)
        self.exclude_button.clicked.connect(self.toggle_exclusion)
        self.map_canvas.canvas.mpl_connect("button_press_event", self.on_click)
        self.fit_result = None

    def _stem(self):
        return Path(self.map_data["file"]).name.replace(".jpk-force-map", "") if self.map_data else "map"

    def _figures(self):
        return self.project.report_dir / "figures" if self.project else Path.home()

    def current_view(self):
        index = self.view.currentIndex()
        return self.view_keys[index] if 0 <= index < len(self.view_keys) else ("height",)

    def map_figure_name(self):
        key = self.current_view()
        name = f"modulus_{key[1]}" if key[0] == "modulus" else key[0]
        return self._figures(), f"{self._stem()}_{name}"

    def fill_views(self):
        """Modulus of every fitted model (primary first), height and local thickness."""
        previous = self.current_view() if self.view_keys else None
        primary = self.project.settings["evaluation"]["primary_model"]
        models = list(self.results["model"].unique()) if self.results is not None else []
        models = sorted(models, key=lambda m: (m != primary, m))
        self.view_keys = [("modulus", m) for m in models] + [("height",), ("thickness",)]
        labels = [f"modulus {pj.model_label(m)}" + (" (primary)" if m == primary else "") for m in models] + [
            "height", "local thickness h"]
        self.view.blockSignals(True)
        self.view.clear()
        self.view.addItems(labels)
        if previous in self.view_keys:
            self.view.setCurrentIndex(self.view_keys.index(previous))
        self.view.blockSignals(False)

    def curve_figure_name(self):
        segment = self.project.settings["fit"]["segment"] if self.project else "curve"
        return self._figures(), f"{self._stem()}_pixel{self.pixel}_{segment}_fits"

    def show_map(self, project, map_data, results):
        self.project, self.map_data, self.results = project, map_data, results
        self.fill_views()
        self.pixel, self.fit_result = None, None
        self.exclude_button.setEnabled(False)
        self.details.clear()
        self.draw_map()
        self.curve_canvas.figure.clear()
        self.curve_canvas.canvas.draw_idle()

    def map_rows(self, model=None):
        """Result rows of the current map for ``model`` (default: primary model)."""
        if self.results is None or self.map_data is None:
            return pd.DataFrame()
        rows = self.results.loc[self.results["map"] == self.map_data["file"]]
        if rows.empty:
            return rows
        return rows.loc[rows["model"] == (model or rows["primary_model"].iloc[0])]

    def draw_map(self):
        if self.map_data is None:
            return
        figure = self.map_canvas.figure
        figure.clear()
        ax = figure.add_subplot()
        info = self.map_data["info"]
        shape = (info["ny"], info["nx"])
        rows = self.map_rows()
        key = self.current_view()
        if key[0] == "modulus" and not rows.empty:
            # Exclusions are decided on the primary model and apply to every model.
            model_rows = self.map_rows(key[1])
            values = np.full(shape, np.nan)
            kept = model_rows.loc[model_rows["exclusion"].eq("")]
            values[kept["grid_y"].astype(int), kept["grid_x"].astype(int)] = kept["young_pa"]
            vmax = float(np.nanquantile(values, 0.98)) if np.isfinite(values).any() else 1.0
            draw_map(ax, values, info, "afmhot", PowerNorm(0.5, vmin=0, vmax=max(vmax, 1e-9), clip=True),
                     f"modulus (Pa), {pj.model_label(key[1])}", self.map_data["cells"])
        elif key[0] == "thickness" and not rows.empty:
            values = np.full(shape, np.nan)
            values[rows["grid_y"].astype(int), rows["grid_x"].astype(int)] = rows["sample_height_um"]
            draw_map(ax, values, info, "viridis", None, "local thickness h (µm)", self.map_data["cells"])
        else:
            draw_map(ax, self.map_data["height"], info, "viridis", None, "end-of-approach height (µm)",
                     self.map_data["cells"])
            if key[0] != "height":
                ax.set_title("No results for this map yet: run processing", fontsize=9)
        zone_drawn = nucleus_drawn = False
        xs = (np.arange(info["nx"]) + 0.5) * info["size_x_um"] / info["nx"]
        ys = (np.arange(info["ny"]) + 0.5) * info["size_y_um"] / info["ny"]
        if not rows.empty and "nucleus" in rows:
            nucleus = np.zeros(shape)
            inside = rows.loc[rows["nucleus"].fillna(False).astype(bool)]
            nucleus[inside["grid_y"].astype(int), inside["grid_x"].astype(int)] = 1
            if nucleus.max() > 0.5:
                ax.contour(xs, ys, nucleus, levels=[0.5], colors=["#00e5ff"], linestyles=":", linewidths=1.5)
                nucleus_drawn = True
        if not rows.empty and "evaluable" in rows:
            zone = np.zeros(shape)
            inside = rows.loc[rows["evaluable"].fillna(False).astype(bool)]
            zone[inside["grid_y"].astype(int), inside["grid_x"].astype(int)] = 1
            if zone.min() < 0.5 < zone.max():
                xs = (np.arange(info["nx"]) + 0.5) * info["size_x_um"] / info["nx"]
                ys = (np.arange(info["ny"]) + 0.5) * info["size_y_um"] / info["ny"]
                ax.contour(xs, ys, zone, levels=[0.5], colors=["white"], linestyles="--", linewidths=1)
                zone_drawn = True
        for category, (marker, color) in EXCLUSION_MARKERS.items():
            chosen = rows.loc[rows["exclusion"] == category] if not rows.empty else rows
            if len(chosen):
                style = {"facecolors": "none", "edgecolors": color} if marker == "s" else {"c": color}
                ax.scatter(chosen["x_um"], chosen["y_um"], marker=marker, s=28, label=pipeline.EXCLUSION_LABELS[category],
                           **style)
        if self.pixel is not None:
            x, y = self.fit_result["grid"] if self.fit_result else (None, None)
            if x is not None:
                cx, cy = fitting.pixel_center(x, y, info)
                ax.scatter([cx], [cy], marker="o", s=120, facecolors="none", edgecolors="lime", linewidths=2)
        handles, labels = ax.get_legend_handles_labels()
        if zone_drawn:
            handles.append(Line2D([], [], color="white", ls="--", lw=1.5))
            labels.append("evaluable region (h ≥ h_min)")
        if nucleus_drawn:
            handles.append(Line2D([], [], color="#00e5ff", ls=":", lw=1.5))
            labels.append(f"nucleus zone ({self.project.settings['evaluation']['nucleus_diameter_um']:g} µm)")
        if handles:
            # grey legend background so that the white dashed line is visible
            ax.legend(handles, labels, loc="upper right", fontsize=7, framealpha=0.9, facecolor="#9a9a9a")
        self.map_canvas.canvas.draw_idle()

    def on_click(self, event):
        if event.inaxes is None or self.map_data is None or event.button != 1:
            return
        info = self.map_data["info"]
        x = int(event.xdata / info["size_x_um"] * info["nx"])
        y = int(event.ydata / info["size_y_um"] * info["ny"])
        pixel = self.map_data["index"].get((x, y))
        if pixel is not None:
            self.select_pixel(pixel)

    def select_pixel(self, pixel):
        self.pixel = pixel
        try:
            self.fit_result = pipeline.fit_pixel(self.project, self.map_data, pixel)
        except ValueError as exc:
            QMessageBox.warning(self, "Curve", str(exc))
            return
        self.exclude_button.setEnabled(True)
        self.update_exclusion_button()
        self.draw_map()
        self.draw_curves()

    def update_exclusion_button(self):
        excluded = self.pixel in self.project.manual_exclusions(self.map_data["file"])
        self.exclude_button.setText("Include pixel again" if excluded else "Exclude pixel")
        self.exclude_button.setToolTip(gui_help.tooltip(self.exclude_button.text()))

    def toggle_exclusion(self):
        file = self.map_data["file"]
        excluded = self.pixel in self.project.manual_exclusions(file)
        self.project.set_manual_exclusion(file, self.pixel, excluded=not excluded)
        self.project.save()
        if self.results is not None:
            rows = (self.results["map"] == file) & (self.results["pixel"] == self.pixel)
            self.results.loc[rows, "exclusion"] = (self.results.loc[rows, "primary_category"].fillna("nonsense")
                                                   if excluded else "manual")
        self.exclusion_changed.emit()
        self.update_exclusion_button()
        self.draw_map()
        self.draw_curves()

    def draw_curves(self):
        if self.fit_result is None:
            return
        figure = self.curve_canvas.figure
        figure.clear()
        ax = figure.add_subplot()
        result = self.fit_result
        segment = result["segment"]
        other = "retract" if segment == "approach" else "approach"
        if self.show_other.isChecked() and result["curves"][other] is not None:
            z, force = result["curves"][other]
            ax.plot(z, force, color="0.6", lw=0.8, label=other)
        if result["curves"][segment] is not None:
            z, force = result["curves"][segment]
            ax.plot(z, force, color="black", lw=1, label=segment)
        lines = []
        for model, fit in result["fits"].items():
            color, style, width = MODEL_STYLES[model]
            if isinstance(fit, str):
                lines.append(f"{pj.model_label(model)}: fit failed ({fit})")
                continue
            k = fit["fit_end_index"]
            ax.plot(z[:k], fit["predicted_nn"][:k], color=color, ls=style, lw=width,
                    label=f"{pj.model_label(model)}: {fit['young_pa']:.0f} Pa")
            if model == self.project.settings["evaluation"]["primary_model"]:
                ax.axvline(fit["contact_height_um"], color=color, ls="--", alpha=0.6)
                ax.plot(z, fit["baseline_nn"], color="tab:orange", lw=1, label="baseline")
            lines.append(f"{pj.model_label(model)}: E = {fit['young_pa']:.1f} Pa – {self.verdict(fit)}; R² = {fit['r2_contact']:.2f}, "
                         f"RMSE/noise = {fit['rmse_over_noise']:.2f}, indentation = {fit['fit_depth_um']:.2f} µm, "
                         f"h = {fit['sample_height_um']:.2f} µm, χ = {fit['chi_max']:.2f}, "
                         f"{self.depth_ratio(fit)}flags: {fit['flags'] or '-'}")
        ax.invert_xaxis()
        ax.set(xlabel="height (µm)", ylabel="force (nN)",
               title=f"{self.map_data['file'].split('.jpk')[0]}, pixel {self.pixel} (current settings)")
        ax.title.set_fontsize(9)
        ax.legend(fontsize=8)
        self.curve_canvas.canvas.draw_idle()
        rows = self.results.loc[(self.results["map"] == self.map_data["file"])
                                & (self.results["pixel"] == self.pixel)] if self.results is not None else pd.DataFrame()
        stored = ("stored result: " + pipeline.EXCLUSION_LABELS.get(rows["exclusion"].iloc[0], rows["exclusion"].iloc[0])
                  if not rows.empty else "stored result: none (pixel outside ROI or not processed)")
        manual = "yes" if self.pixel in self.project.manual_exclusions(self.map_data["file"]) else "no"
        self.details.setPlainText("\n".join(self.location_notes(result) + [stored + f"; manual exclusion: {manual}"]
                                            + lines))

    @staticmethod
    def depth_ratio(fit):
        """Indentation / local thickness, with a note above the informational 10 % limit."""
        height = fit["sample_height_um"]
        if not np.isfinite(height) or height <= 0:
            return ""
        ratio = fit["fit_depth_um"] / height
        return f"δ/h = {ratio:.0%}{' (> 10 %)' if ratio > pj.DEPTH_RATIO_WARN else ''}, "

    def verdict(self, fit):
        """Fit quality by the evaluation criteria of the project (as used for automatic exclusions)."""
        limit = self.project.settings["evaluation"]["rmse_noise_max"]
        reasons = []
        if fit["young_pa"] <= 0 or "zero_modulus" in fit["flags"]:
            reasons.append("nonpositive modulus")
        if fit["rmse_over_noise"] > limit:
            reasons.append(f"RMSE/noise > {limit:g}")
        if "contact_at_search_bound" in fit["flags"]:
            reasons.append("contact at window bound")
        return "good fit" if not reasons else "would be excluded (" + ", ".join(reasons) + ")"

    def location_notes(self, result):
        """Warnings about where the pixel lies: outside all ROI, or on the bare dish."""
        x, y = result["grid"]
        notes = []
        labels = self.map_data["labels"]
        if labels is not None and labels[y, x] == 0:
            notes.append("OUTSIDE ALL CELLS: this pixel is not evaluated; values are shown for inspection only.")
        elif labels is not None and self.map_data["cells"].get(int(labels[y, x]), {}).get("exclude"):
            notes.append("EXCLUDED OBJECT: this pixel is not evaluated (drawn only to keep it out of the "
                         "background); values are shown for inspection only.")
        if self.map_data.get("substrate_warning"):
            notes.append("SUBSTRATE: " + self.map_data["substrate_warning"] + ".")
        plane = self.map_data["plane"]
        if plane is not None and np.isfinite(self.map_data["height"][y, x]):
            thickness = self.map_data["height"][y, x] - plane[y, x]
            if thickness < 0.5:
                notes.append(f"ON THE DISH (height above substrate {thickness:.2f} µm): the tip presses on the rigid "
                             f"dish, only the cantilever bends and there is no measurable indentation – the modulus "
                             f"is meaningless here.")
        return notes
