# AFMigo

**AFM Integrated Graph Outcomes: your friend for AFM data analysis.**

![AFMigo: modulus map of a cell and the force curve of the selected pixel with fits of all models](docs/screen.png)

Open source Python-based desktop tool for evaluating JPK force maps of living cells: annotate cells,
fit the Young's modulus per pixel, inspect curves, exclude pixels and export
tables and a report, for one data set (a folder of maps that belong together).

- Models for spherical tips: Hertz, Hertz with bottom-effect correction for
  the finite thickness of the cell (Garcia 2018; Dimitriadis 2002), DMT, JKR.
- Local cell thickness from the substrate plane under the cell; evaluable
  region by the validity of the correction.
- Contact detection: crossing (default), derivative, AtomicJ-like grid;
  polynomial baseline of degree 0–3; approach or retract.
- Project folder per data set: tips with time ranges, conditions, cell
  outlines, settings and results per settings hash; results of older versions
  are kept.
- Output: cells.csv, cells.xlsx, pixels.csv, report.html.

Website and manual (every setting, the mathematics):
**https://jarogumulec.github.io/AFMigo/** (source in `docs/`; in the program
under Help › Manual). Changes between versions: `CHANGELOG.md`.

Status: test releases (0.x). Results must be checked by the user.

> **Use of generative AI.** Most of the code was generated with an AI coding
> assistant (Claude Code, Anthropic) from specifications, decisions and
> reviews of the author, who is responsible for the design, the validation and
> the results. Validation is based on the outputs rather than on line-by-line
> review of the code: unit tests on synthetic curves, comparison with JPK Data
> Processing and AtomicJ on the same curves (`validation/`) and fits of
> finite-element simulations of a cell with a known modulus (to be published
> with a collaborator). Check the results on your own data.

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
| `docs/` | website (GitHub Pages): `index.html`, manual `manual.html` with `manual_images/`; `manual_standalone.html` (offline, used by the program) is built by `build_manual.py` |
| `build_release.py` | release zips for Windows and macOS |
| `example_data/`, `validation/`, `test_*.py` | example map (download), validation, tests |

## Relation to AtomicJ

[AtomicJ](https://github.com/pawelHerm/AtomicJ) (P. Hermanowicz et al., Rev Sci
Instrum 2014; 85: 063703, doi:10.1063/1.4881683; GPL-3.0) was the starting
point: it is the program the AFM facility used for these data, and AFMigo was
written to reproduce and extend that evaluation.

- Implemented in Python following the published AtomicJ source code (GPL-3.0):
  the contact search "classical focused grid" (`ClassicalFlexibleEstimator`,
  `FocusedGridIntegerSearch`) and the parameterization of the JKR contact
  model (Johnson, Kendall and Roberts 1971) by the load at zero indentation
  (`JKRLikeContact`). Equality of results with AtomicJ is not guaranteed; see
  `validation/`.
- Inspired by AtomicJ: the selectable degree of the polynomial baseline, the
  presets that mimic its settings (AtomicJ-like, facility setting) and the
  per-pixel export of moduli.
- Added in AFMigo: bottom-effect correction for the finite cell thickness with
  the local thickness from the substrate plane, the evaluable region, contact
  detection by crossing, cell outlines and projects per data set, exclusion
  categories, results per settings and version.

## License

GPL-3.0-or-later (`LICENSE`). Developed at the Department of Pathological
Physiology, Faculty of Medicine, Masaryk University, Brno.
