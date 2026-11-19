# AFM elasticity GUI

Desktop tool for AFM operators: evaluate the force maps of one measurement day
(annotate cells, fit, inspect curves, exclude pixels, export). Separate from the
research code in `../elasticity/`, which stays unchanged and keeps serving the
CytD notebooks. Requirements and decisions: `../docs/gui_requirements.md`.

## Start

- Windows: double-click `run_gui.bat` in the repository root.
- macOS: `run_gui.command` in the repository root (first start: right-click → Open).
- Or: `uv run python afm_gui/gui_app.py [day folder]`.

Requires [uv](https://docs.astral.sh/uv/); the first start installs the
environment from `pyproject.toml`.

Command line without GUI:

```
uv run python afm_gui/project.py init    <day folder>   # creates <day>/afm_project/, scans maps
uv run python afm_gui/project.py add-tip <day> --name "CP-PNPL-BSG-A" --radius 5.0
uv run python afm_gui/project.py info    <day>
uv run python afm_gui/project.py process <day>          # annotated maps only
uv run python afm_gui/project.py report  <day>
```

## Modules

| Module | Content |
|---|---|
| `fitting.py` | fitting engine: Hertz, Hertz + BEC (Garcia), DMT, JKR; contact `crossing` (default), `derivative`, `grid` (AtomicJ-like); baseline degree 2/3; loss soft_l1/L2; approach/retract; substrate plane; ROI geometry. Independent copy of the fitting code of `elasticity/afm_cytd.py` without CytD-specific parts |
| `project.py` | `afm_project/` in the day folder: settings, map metadata, conditions, tips, CLI |
| `pipeline.py` | parallel processing with resume, results per settings hash, exclusion categories, cell summary, viewer helpers |
| `day_report.py` | cells.csv, cells.xlsx, pixels.csv, report.html |
| `gui_app.py`, `gui_widgets.py` | PySide6 GUI |
| `test_*.py` | `uv run python -m unittest test_fitting test_project test_pipeline test_gui` from this folder |

The tests need `../data/TEMP_test_SW` (not in git) for the integration parts;
without it they are skipped.
