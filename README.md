# AFMigo

**AFM Integrated Graph Outcomes: your friend for AFM data analysis.**

Desktop tool for evaluating JPK force maps of living cells: annotate cells,
fit the Young's modulus per pixel, inspect curves, exclude pixels and export
tables and a report, for one data set (a folder of maps that belong together).

- Models for spherical tips: Hertz, Hertz with bottom-effect correction for
  the finite thickness of the cell (Garcia 2018, recommended; Dimitriadis 2002
  for comparison), DMT, JKR.
- Local cell thickness from the substrate plane under the cell; evaluable
  region by the validity of the correction.
- Contact detection: crossing (default), derivative, AtomicJ-like grid;
  polynomial baseline of degree 0–3; approach or retract.
- Project folder per data set: tips with time ranges, conditions, cell
  outlines, settings and results per settings hash; results of older versions
  are kept.
- Output: cells.csv, cells.xlsx, pixels.csv, report.html.

Manual with every setting and the mathematics: `manual.html` (in the program
under Help › Manual). Changes between versions: `CHANGELOG.md`.

Status: test releases (0.x). Results must be checked by the user.

## Install

Download the zip for Windows or macOS from
[Releases](https://github.com/jarogumulec/AFMigo/releases), unzip it and start
`AFMigo.bat` (Windows) or `AFMigo.command` (macOS; first start: right-click ›
Open). The first start installs Python and the libraries with
[uv](https://docs.astral.sh/uv/) (about 300 MB, internet once).

From source (requires uv):

```
uv sync
uv run python gui_app.py [data folder]
```

Command line without GUI:

```
uv run python project.py init    <folder>        # creates <folder>/afm_project/, scans maps
uv run python project.py add-tip <folder> --name "SAA-SPH-5UM" --radius 5.0
uv run python project.py info    <folder>
uv run python project.py process <folder>          # annotated maps only
uv run python project.py report  <folder>
```

## Example data, tests and validation

```
uv run python example_data/get_example_data.py     # example map, 55 MB
uv run python -m unittest test_fitting test_project test_pipeline test_gui
uv run python validation/compare_jpk_atomicj.py    # AFMigo vs JPK DP and AtomicJ
```

Without the example map the tests that need measured data are skipped.
Validation results: `validation/README.md`.

## Files

| File | Content |
|---|---|
| `fitting.py` | fitting engine: contact models, bottom-effect correction, contact detection, baseline, substrate plane, ROI geometry |
| `project.py` | project folder: settings, map metadata, conditions, tips, presets, command line |
| `pipeline.py` | parallel processing with resume, exclusion categories, cell summary |
| `report.py` | tables and HTML report |
| `gui_app.py`, `gui_widgets.py`, `gui_help.py` | PySide6 GUI and hover help |
| `manual.html`, `manual_images/`, `build_manual.py` | manual; `manual_standalone.html` is built from it |
| `build_release.py` | release zips for Windows and macOS |
| `example_data/`, `validation/`, `test_*.py` | example map (download), validation, tests |

## License

GPL-3.0-or-later (`LICENSE`). Developed at the Department of Pathological
Physiology, Faculty of Medicine, Masaryk University, Brno.
