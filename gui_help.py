"""Hover help (tooltips) for the GUI; texts follow manual.html (Help > Manual)."""

from __future__ import annotations

from PySide6.QtWidgets import QAbstractButton, QFormLayout, QLabel, QTableWidget, QWidget

HELP = {
    # map list
    "Control:": ("Control condition", "The condition used as control. It is listed first and drawn in the same colour "
                 "in reports. Any number of other conditions is allowed.", "Map list and conditions"),
    "Set condition of selected…": ("Set condition of selected", "Assigns one condition to all selected maps "
                                   "(Shift / Ctrl / Cmd-click to select several).", "Map list and conditions"),
    "Guess conditions…": ("Guess conditions", "Proposes conditions from file names: automatic (text before '-data-' "
                          "without the shared prefix), n-th token after splitting by a separator, or a regular "
                          "expression. Shows a preview first; with several maps selected only those are changed.",
                          "Map list and conditions"),
    "time": ("time", "Acquisition time from the JPK file; used to assign tips.", "Map list and conditions"),
    "file": ("file", "Map file name. Drag the column border or the grey bar to widen.", "Map list and conditions"),
    "condition": ("condition", "Treatment group of the map. Double-click to edit.", "Map list and conditions"),
    "control": ("control", "'yes' for maps of the control condition.", "Map list and conditions"),
    "tip": ("tip", "Tip assigned by the time stamp; '– none –' means the Tips table must be completed.", "Tips"),
    "setpoint (nN)": ("setpoint", "Maximum force of the curve, from the JPK file. Moduli measured at different "
                      "setpoints (depths) are not fully comparable.", "Map list and conditions"),
    "speed (µm/s)": ("speed", "Approach speed from the JPK file; the modulus of living cells depends on rate.",
                     "Map list and conditions"),
    "step (µm)": ("step", "Distance between neighbouring indentation points = scan size / number of points. "
                  "Operators keep 16 × 16 points and change the scan size to fit the cell, so the step varies "
                  "(2–6 µm); closely spaced indentations may influence each other.", "Map list and conditions"),
    "nominal k (N/m)": ("nominal k", "Manufacturer's spring constant of the cantilever (e.g. 0.25 N/m for Bruker "
                        "SAA-SPH-5UM, 0.08 N/m for qp-BioT). Optional. Maps whose calibrated k differs more than 2× "
                        "are flagged in the assignment table: the tip record is probably wrong.", "Tips"),
    "ROI": ("ROI", "Cell outlines drawn and saved for this map.", "Annotate"),
    "status": ("status", "no ROI: not annotated; to process: not fitted with the current settings or ROI changed; "
               "fitted: results exist.", "Run / Report"),
    # tips
    "Add tip": ("Add tip", "Adds an empty row to the tip table.", "Tips"),
    "Add from library": ("Add from library", "Adds a tip from the tip list stored on this computer.", "Tips"),
    "Remove selected": ("Remove selected", "Removes the selected rows from the table (Apply to save).", "Tips"),
    "Save selected to library": ("Save selected to library", "Stores the selected tips in the tip list of this "
                                 "computer for later projects (time ranges are not stored).", "Tips"),
    "Apply": ("Apply", "Validates the tip table and saves it to the project; updates the assignment of maps.",
              "Tips"),
    "name": ("name", "Free text, e.g. cantilever type.", "Tips"),
    "radius (µm)": ("radius", "Sphere radius R from the box. Enters every fit (E ∝ R^-1/2) and h_min.", "Tips"),
    "batch": ("batch", "Free text, e.g. batch number.", "Tips"),
    "note": ("note", "Free text.", "Tips"),
    "valid from (ISO)": ("valid from", "Start of the tip's use, e.g. 2026-11-03T12:30. Empty = from the beginning.",
                         "Tips"),
    "valid to (ISO)": ("valid to", "End of the tip's use (exclusive). Empty = until the end. Each map must fall into "
                       "exactly one tip.", "Tips"),
    # annotate
    "Save ROI": ("Save ROI", "Writes the cell polygons of this map to afm_project/roi/. Only this button writes ROI.",
                 "Annotate"),
    "Remove last cell": ("Remove last cell", "Removes the last polygon (not saved until Save ROI).", "Annotate"),
    "Remove all cells": ("Remove all cells", "Removes all polygons of this map (not saved until Save ROI).",
                         "Annotate"),
    # settings
    "Load into form": ("Load into form", "Fills the form with the selected preset. Nothing is saved until 'Save "
                       "settings to project'.", "Settings and presets"),
    "Save form as preset…": ("Save form as preset", "Stores the current form under a new name on this computer. "
                             "Built-in presets cannot be overwritten.", "Settings and presets"),
    "Delete preset": ("Delete preset", "Deletes the selected user preset. Built-in presets cannot be deleted.",
                      "Settings and presets"),
    "Copy from another project…": ("Copy from another project", "Loads the settings of another data folder into "
                                   "the form.", "Settings and presets"),
    "Save settings to project": ("Save settings to project", "Applies the form. Process annotated maps saves "
                                 "the form automatically. Fit settings define the results folder (hash): changing "
                                 "them requires processing, old results stay.",
                                 "Settings and presets"),
    "Segment": ("Segment", "Branch fitted: approach (recommended) or retract (withdraw). The retract of living cells "
                "is hysteretic and gave 2.4–3.2× higher moduli on test data.", "Settings › Fit settings"),
    "Models": ("Models", "Contact models fitted to every pixel: Hertz; Hertz_BEC (Hertz with the Garcia 2018 "
               "bottom-effect correction for the local thickness h, recommended); Hertz_BEC_Dimitriadis (the same "
               "with the Dimitriadis 2002 correction, for comparison; Garcia was more accurate in FEM tests); DMT "
               "and JKR (adhesive; equal to Hertz on the approach).", "Mathematics › Contact models"),
    "Contact method": ("Contact method", "crossing (recommended): last point inside the 3σ noise band of the "
                       "baseline, refined by the fit within the contact window. grid: AtomicJ-like search over the "
                       "whole branch minimising pre- plus post-contact L2 residual (window not used). derivative: "
                       "first sustained slope increase (older, tends to be early).", "Mathematics › Contact point"),
    "Baseline degree": ("Baseline degree", "Degree of the polynomial describing the force before contact (drift, "
                        "hydrodynamic drag). 2 recommended; 3 for strongly curved baselines; 0 (offset) and 1 (offset + tilt) "
                        "as in JPK DP and AtomicJ, for comparison.",
                        "Mathematics › Indentation"),
    "Loss": ("Loss", "L1 soft (recommended; soft_l1 in the project file): robust least squares, spikes count "
             "less. L2 linear (linear): ordinary least squares, as in AtomicJ.", "Mathematics › Loss"),
    "Contact window before candidate (µm)": ("Contact window before", "How far before the contact candidate the "
                                             "fitted contact may lie (crossing, derivative). Not used by grid. A "
                                             "contact at the window bound marks the fit as bad.",
                                             "Mathematics › Contact point"),
    "Contact window after candidate (µm)": ("Contact window after", "How far after the contact candidate the fitted "
                                            "contact may lie (crossing, derivative). Not used by grid.",
                                            "Mathematics › Contact point"),
    "Area": ("Area", "evaluable region: pixels with local thickness h ≥ h_min (bottom-effect correction "
             "valid; formerly called thick_zone; default). whole cell: all pixels of the ROI. Used for box plots and "
             "the condition summary, and split into nucleus and cytoplasm (area = nucleus + cytoplasm) when the "
             "nucleus zone estimate is on. The cell tables list all regions; the evaluable region is always "
             "computed, so δ_ref applies with both choices.", "Settings › Evaluation settings"),
    "Primary model (decides exclusions)": ("Primary model", "Its fit quality decides automatic exclusions (applied to "
                                           "all models) and its thickness defines the zone.",
                                           "Mathematics › Exclusion categories"),
    "Max RMSE / noise for a good fit": ("Max RMSE / noise", "Limit of the fit residual in contact divided by the "
                                        "baseline noise σ. 1 = residual at noise level; default 3. Unlike R², it does "
                                        "not penalise soft pixels with a small force rise.",
                                        "Mathematics › Noise and fit quality"),
    "Min pixels per cell": ("Min pixels per cell", "Cells with fewer kept pixels in the area are reported as not "
                            "evaluated.", "Mathematics › Cell values"),
    "Nucleus zone estimate": ("Nucleus zone estimate", "On: the nucleus position is estimated from the height "
                              "and the cell tables list the nucleus and the cytoplasm besides whole cell and "
                              "evaluable region. Off (e.g. tissue, homogeneous samples): only whole cell and "
                              "evaluable region.", "Settings › Nucleus zone"),
    "Export report to…": ("Export report", "Copies the written report to a chosen folder and name: name.html, "
                          "name_cells.csv, name_cells.xlsx, name_pixels.csv. The report in afm_project/report/ "
                          "stays.", "Run / Report"),
    "Nucleus zone diameter (µm)": ("Nucleus zone diameter", "Diameter of the circle around the nucleus centre "
                                   "(default 12 µm), clipped to the cell. Centre = highest point of the smoothed local "
                                   "thickness within half of the equivalent cell radius of the ROI centroid, so a "
                                   "single tall pixel or a high margin is not chosen.", "Settings › Nucleus zone"),
    "Evaluable region: typical indentation δ_ref (µm)": ("Typical indentation δ_ref", "Defines which part of a cell is thick enough to evaluate. "
                                                     "A pixel is in the zone if pressing the tip δ_ref deep there "
                                                     "keeps the contact radius √(R·δ_ref) below 0.4 of the local "
                                                     "thickness h, i.e. h ≥ h_min = √(R·δ_ref)/0.4 (R = tip "
                                                     "radius). Larger δ_ref = stricter, smaller zone. 0.75 µm "
                                                     "(median indentation of the test data) gives 4.8 µm for "
                                                     "R = 5 µm.<table border=1 cellspacing=0 cellpadding=3>"
                                                     "<tr><th>δ_ref</th><th>h_min (R = 5 µm)</th><th>meaning</th></tr>"
                                                     "<tr><td>0.5 µm</td><td>3.95 µm</td><td>operators' target "
                                                     "indentation 400–500 nm; more permissive</td></tr>"
                                                     "<tr><td>0.75 µm</td><td>4.84 µm</td><td>default; median "
                                                     "indentation of the test data</td></tr>"
                                                     "<tr><td>1.0 µm</td><td>5.59 µm</td><td>stricter; a third of "
                                                     "the cells lost in the flattest condition</td></tr></table>",
                                                     "Settings › Evaluable region"),
    # run / report
    "Process annotated maps": ("Process", "Fits annotated maps that are not fitted with the current settings or whose "
                               "ROI changed; runs in parallel and resumes after interruption.", "Run / Report"),
    "refit all": ("refit all", "Fits all annotated maps again with the current settings.", "Run / Report"),
    "Write report after processing (CSV, XLSX, HTML)": ("Write report", "After processing (also when nothing was "
                                                        "left to process) creates cells.csv, cells.xlsx, pixels.csv "
                                                        "and report.html in afm_project/report/<hash>/.",
                                                        "Run / Report"),
    "Snap to map border": ("Snap to map border", "Vertices closer than half a pixel to the border of the map (or "
                           "outside it) are placed on the border; corners included. A cell cut by the scan border "
                           "can then be outlined exactly along it.", "Annotate"),
    "Draw as excluded object": ("Excluded object", "The next polygons mark objects that are not analysed but must "
                                "not count as background for the substrate plane: debris, small parts of cells at the "
                                "map border. Drawn grey and dashed.", "Annotate"),
    "Open report": ("Open report", "Opens report.html in the web browser.", "Run / Report"),
    # curves
    "Map:": ("Map", "Modulus of any fitted model (kept pixels; exclusions are decided on the primary model), "
             "end-of-approach height or local thickness h. Click a pixel to show its curves.", "Curves"),
    "show other segment": ("show other segment", "Also draws the segment that is not fitted (grey).", "Curves"),
    "Exclude pixel": ("Exclude pixel", "Records a manual exclusion of the selected pixel for all models; press again "
                      "to include it.", "Mathematics › Exclusion categories"),
    "Include pixel again": ("Include pixel again", "Removes the manual exclusion of the selected pixel.", "Curves"),
    "Save figure…": ("Save figure", "Saves this plot as PNG, PDF or SVG with a descriptive file name in "
                     "afm_project/report/figures/.", "Curves"),
}


def tooltip(key: str) -> str | None:
    if key not in HELP:
        return None
    title, text, section = HELP[key]
    return f"<b>{title}</b><br>{text}<br><i>Manual: {section}</i>"


def install(root: QWidget):
    """Attach tooltips to buttons, labels, form fields and table headers under ``root``."""
    for widget in root.findChildren(QAbstractButton) + root.findChildren(QLabel):
        text = tooltip(widget.text().strip())
        if text:
            widget.setToolTip(text)
    for form in root.findChildren(QFormLayout):
        for row in range(form.rowCount()):
            label = form.itemAt(row, QFormLayout.LabelRole)
            field = form.itemAt(row, QFormLayout.FieldRole)
            if label is None or label.widget() is None:
                continue
            text = tooltip(label.widget().text().strip())
            if not text:
                continue
            label.widget().setToolTip(text)
            widgets = [field.widget()] if field and field.widget() else (
                [field.layout().itemAt(i).widget() for i in range(field.layout().count())]
                if field and field.layout() else [])
            for widget in widgets:
                if widget is not None and not widget.toolTip():
                    widget.setToolTip(text)
    for table in root.findChildren(QTableWidget):
        for column in range(table.columnCount()):
            header = table.horizontalHeaderItem(column)
            if header is not None:
                text = tooltip(header.text())
                if text:
                    header.setToolTip(text)
