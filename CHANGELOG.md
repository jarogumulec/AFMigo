# Changelog – AFMigo

AFMigo was called "AFM elasticity" up to 0.2.0 and was developed in a private research repository.

Versions follow semantic versioning (major.minor.patch): patch = fixes, minor =
new functions. The version is set in `pyproject.toml` and `project.py`
(`CODE_VERSION`); `build_release.py` refuses to build if they differ.

## 0.4.1 – 2026-12-16 (pre-release, testing)

Fitting of curves unchanged; results unchanged.

- Results are loaded in the background; the status bar shows "Loading results …". Before, loading ran in the GUI
  thread when a project was opened, after processing and after a change of settings. A map without a stored height
  preview was read again from the raw file: for maps of hundreds of MB on a slow PC the window stopped responding for
  minutes to tens of minutes, and a processed project seemed broken (issue #8). Projects processed by older versions
  open at once; missing previews are computed once in the background and stored.
- Processing stores the height preview of each map in `afm_project/cache/`. Cache files are written atomically.

## 0.4.0 – 2026-12-03 (pre-release, testing)

Fitting of curves unchanged; cell values of the chosen area unchanged.

- Cell tables (`cells.csv`, XLSX, report, Run tab) list every cell for four regions: whole cell, evaluable region,
  nucleus and cytoplasm; column `region`, column `primary` marks the area chosen in Settings. Area is evaluable
  region (default) or whole cell; it is used for box plots and split into nucleus and cytoplasm (area = nucleus +
  cytoplasm). Projects with area nucleus open with evaluable region (issue #7).
- Nucleus zone estimate can be switched off (e.g. tissue, homogeneous samples); then only whole cell and
  evaluable region. On by default.
- Cell table columns: identifiers, modulus median and mean, indentation median and mean (new), R² median (new),
  then counts and conditions. Column `area` replaced by `region` and `primary`.
- Run / Report: Export report to… copies the report to a chosen folder and name.
- Manual: approach or retract.
- Process annotated maps saves the Settings form first; unsaved changes were ignored before.
- Report: a locked file (cells.xlsx open in Excel) is reported at the start with a clear message.

## 0.3.0 – 2026-12-03 (pre-release, testing)

Fitting of curves unchanged from 0.2.0; results change only where objects are drawn as excluded.

- Settings reflow when the window is narrow (minimum width about half of before); macOS kept form fields at
  their size hint and cropped them (issue #5).
- Display names: Hertz BEC Garcia, Hertz BEC Dimitriadis; loss L1 soft and L2 linear. Project files and result
  tables keep the identifiers (`Hertz_BEC`, `soft_l1`, …). h_min is shown next to δ_ref (issue #6).
- Run / Report: the report is written after processing (tick mark, on by default) instead of a separate button.
- Annotate: snap vertices to the map border (default on; outlines on the border are drawn 1 point inside,
  stored on the border; cell numbers larger, white with a black outline); objects drawn as excluded are kept out of the
  background for the substrate plane but not analysed (ROI key `"exclude": true`).
- Manual moved to `docs/`, which is also the website (GitHub Pages, https://jarogumulec.github.io/AFMigo/);
  in the release zips under `app/docs/`.

## 0.2.1 – 2026-11-30 (pre-release, testing)

Fitting and results unchanged from 0.2.0.

- Renamed to AFMigo (AFM Integrated Graph Outcomes); public repository, license GPL-3.0-or-later.
- Release zips `afmigo-<version>-windows.zip` and `-macos.zip`, launchers `AFMigo.bat` and `AFMigo.command`.
- Tip library and presets in the settings folder `afmigo`; the former folder `afm-elasticity` is taken over
  at the first start.
- Public example map (`example_data/`, downloaded from the release `example-data`); tests use it.
- Validation against JPK Data Processing and AtomicJ on the example map (`validation/`).
- Manual: references to unpublished notebooks removed.

## 0.2.0 – 2026-11-25 (pre-release, testing)

Results differ from 0.1.0 (full resolution: moduli 2–5 % lower). Projects of 0.1.0 open unchanged; their
results are kept and marked as fitted by an older version until refitted with 'refit all'.

- Release version stored per fitted map (run.json); the Run tab names maps fitted by an older version, the
  report lists the versions. Version shown in the window title and in Help › About.
- Settings: warning when the retract is evaluated with a Hertz model as primary (not meaningful when the
  retract shows adhesion).
- Release for Windows and macOS (separate zips, launcher `AFM elasticity.command` on macOS).
- Manual: baseline under the contact part (crossing extrapolates the polynomial, grid keeps the constant level,
  as AtomicJ) and fitting the retract when the curves show adhesion (Mathematics › Contact point).
- Maps with fewer than 10 background pixels are processed instead of failing: horizontal substrate plane
  (no background pixel: no substrate, Hertz_BEC not fitted), warning in the log, in Curves and per pixel
  (`substrate_warning`). A map that fails no longer stops processing of the others; errors and warnings per
  map are stored in run.json and shown after processing.
- New model Hertz_BEC_Dimitriadis: Hertz with the Dimitriadis 2002 bottom-effect correction (chi^4 sign
  corrected), off by default, for comparison with Hertz_BEC (Garcia 2018, recommended).
- Map step (scan size / number of points) stored per map and shown in the map list, cells table and report:
  the facility changes the scan size per cell, so the step varies (about 2–6 µm).
- Indentation relative to the local thickness (delta/h) per pixel, flag deep_indentation above 10 %
  (information only, no exclusion); shown in Curves, pixels.csv and per cell (median, share above 10 %).
- Tips: optional nominal spring constant; maps whose calibrated k differs more than 2× are flagged
  (k_check), e.g. a 0.08 N/m qp-BioT recorded as a 0.25 N/m Bruker probe.
- Default fitted models listed explicitly (DMT, JKR, Hertz, Hertz_BEC); Dimitriadis is not fitted unless selected.
- Fitting at the full recorded resolution (about 1 nm between points) instead of downsampling the approach
  to 400 and the retract to 1000 points. Contact detection parameters are lengths in µm
  (`DERIVATIVE_WINDOW_UM`, `SLOPE_RUN_UM`, `SLOPE_MIN_NN_PER_UM`, `CROSSING_SMOOTH_UM`, `END_GUARD_UM`,
  `MIN_CONTACT_UM`; manual, Mathematics › Contact point). Moduli 2–5 % lower (median per pixel, two test
  days); processing 2–4× slower (about 60–75 s per 1000 curves and 3 models on 24 cores, grid about 260 s).
  Minimum contact travel 0.1 µm on the retract (0.2 µm approach). Times: `docs/computational_cost.md`.
- Baseline degree 0 (offset) and 1 (offset + tilt) selectable, as in JPK DP and AtomicJ.
- Manual: baseline treatment compared with JPK DP and AtomicJ (Mathematics › Contact point).
- Preset "AtomicJ recommended by the facility": approach, Hertz_BEC + Hertz, grid contact, soft_l1,
  baseline degree 0, whole cell.
- Curves: warnings in the text below the plot when the pixel lies outside all
  cells (not evaluated) or on the bare dish (height above substrate < 0.5 µm:
  no measurable indentation, modulus meaningless); per model a verdict "good
  fit" or "would be excluded (reason)" by the project's criteria.

## 0.1.0 – 2026-11-20 (pre-release, testing)

First test release for Windows: GitHub pre-release `v0.1.0` (commit 144af17),
`afm-elasticity-0.1.0-windows.zip` (zip with uv; environment installed on the
first start).

- Project per data folder (`afm_project/`): tips with time ranges, conditions
  (automatic, token, regular expression; bulk assignment), control, ROI,
  settings, results per fit-settings hash, manual exclusions.
- Fitting: Hertz, Hertz + bottom-effect correction (Garcia), DMT, JKR; approach
  or retract; contact crossing (default), derivative, grid (AtomicJ-like);
  baseline degree 2/3; loss soft_l1/L2; parallel processing with resume.
- Evaluation: exclusion categories (nonsense, bad fit, manual) decided on the
  primary model; areas evaluable region (h ≥ h_min), nucleus zone (12 µm) and
  whole cell.
- Curves viewer with modulus map of any model, height, thickness; manual
  exclusion; Save figure with descriptive names.
- Report: cells.csv, cells.xlsx, pixels.csv, report.html.
- Presets (recommended, AtomicJ-like, user presets), hover help, manual
  (`manual.html`, offline `manual_standalone.html`).

Status of 0.1.0:

| Item | Status |
|---|---|
| Windows | works (user test 2026-11-20: install from zip, processing, report) |
| macOS | GUI tested by running through uv; release zip is Windows only |
| Equivalence with JPK Data Processing / AtomicJ | not verified; per-pixel JPK exports of the example data with the settings used were requested from the operators (2026-11-20) |
| Operator feedback | requested (2026-11-20), with video guide, manual and example data |
