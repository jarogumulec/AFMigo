# AFM elasticity GUI

Desktop tool for AFM operators: evaluate the force maps of one data set (a folder of maps that belong together)
(annotate cells, fit, inspect curves, exclude pixels, export). Separate from the
research code in `../elasticity/`, which stays unchanged and keeps serving the
CytD notebooks. Requirements and decisions: `../docs/gui_requirements.md`.

Manual (every button and setting, mathematics): `manual.html`, also under Help > Manual in the GUI.

Version history and status: `CHANGELOG.md`.

## Start

- Windows: double-click `run_gui.bat` in the repository root.
- macOS: `run_gui.command` in the repository root (first start: right-click → Open).
- Or: `uv run python afm_gui/gui_app.py [data folder]`.

Requires [uv](https://docs.astral.sh/uv/); the first start installs the
environment from `pyproject.toml`.

Command line without GUI:

```
uv run python afm_gui/project.py init    <folder>        # creates <folder>/afm_project/, scans maps
uv run python afm_gui/project.py add-tip <folder> --name "CP-PNPL-BSG-A" --radius 5.0
uv run python afm_gui/project.py info    <folder>
uv run python afm_gui/project.py process <folder>          # annotated maps only
uv run python afm_gui/project.py report  <folder>
```

## Modules

| Module | Content |
|---|---|
| `fitting.py` | fitting engine: Hertz, Hertz + BEC (Garcia), DMT, JKR; contact `crossing` (default), `derivative`, `grid` (AtomicJ-like); baseline degree 2/3; loss soft_l1/L2; approach/retract; substrate plane; ROI geometry. Independent copy of the fitting code of `elasticity/afm_cytd.py` without CytD-specific parts |
| `project.py` | `afm_project/` in the data folder: settings, map metadata, conditions, tips, CLI |
| `pipeline.py` | parallel processing with resume, results per settings hash, exclusion categories, cell summary, viewer helpers |
| `report.py` | cells.csv, cells.xlsx, pixels.csv, report.html |
| `gui_app.py`, `gui_widgets.py` | PySide6 GUI |
| `gui_help.py` | hover help (tooltips) for every control, texts follow the manual |
| `manual.html`, `manual_images/` | user manual with screenshots (macOS); source for editing |
| `manual_standalone.html` | the same manual as one file with embedded images; rebuild with `uv run python afm_gui/build_manual.py` |
| `test_*.py` | `uv run python -m unittest test_fitting test_project test_pipeline test_gui` from this folder |

The tests need `../data/TEMP_test_SW` (not in git) for the integration parts;
without it they are skipped.
