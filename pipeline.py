"""Processing and evaluation of a project (one data set).

Results are written to ``afm_project/results/<fit hash>/<segment>/<model>/<map>.csv``
with ``run.json`` recording the code version, the fit settings, the tip per map
and a hash of each ROI file. A map is refitted only when it is missing or its
ROI changed; other fit settings produce a new hash folder, so old results stay
for comparison. Evaluation settings (filters, zone) are applied when loading
and never require refitting.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import uuid
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import fitting
import project as pj

EXCLUSION_LABELS = {"": "kept", "nonsense": "automatic: nonsense", "bad_fit": "automatic: bad fit",
                    "manual": "manual"}


def code_version() -> str:
    """Package version plus the git commit when the code runs from a repository."""
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                                cwd=Path(__file__).parent, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = ""
    return f"{pj.CODE_VERSION}+{commit}" if commit else pj.CODE_VERSION


def roi_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def run_dir(project: pj.Project) -> Path:
    return project.results_dir / project.fit_hash()


def _fit_job(job):
    path, roi_dir, radius, models, segment, condition, options, out_dir, cache = job
    context = fitting.map_context(Path(path), Path(roi_dir))
    # The height preview is computed here anyway; storing it spares the GUI reading the raw map
    # again when the results are loaded (minutes for a large map, issue #8).
    if not Path(cache).exists():
        store_preview(Path(cache), context["height"], context["acquired"])
    rows = fitting.fit_map(Path(path), Path(roi_dir), radius, tuple(models), segment=segment,
                           condition_name=condition, context=context, **options)
    warning = ""
    for model, model_rows in rows.items():
        folder = Path(out_dir) / segment / model
        folder.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(model_rows).to_csv(folder / f"{Path(path).stem}.csv", index=False)
        warning = warning or next((r.get("substrate_warning", "") for r in model_rows), "")
    return Path(path).name, warning


def fit_options(project: pj.Project) -> dict:
    fit = project.settings["fit"]
    return {"contact_method": fit["contact_method"], "contact_window_um": tuple(fit["contact_window_um"]),
            "baseline_degree": fit["baseline_degree"], "loss": fit["loss"],
            "max_indentation_um": fit["max_indentation_um"], "chi_limit": fit["chi_limit"]}


def pending_maps(project: pj.Project) -> tuple[list[str], list[str]]:
    """Annotated maps that need fitting in the current run folder, and maps without ROI."""
    run = run_dir(project)
    state = json.loads((run / "run.json").read_text(encoding="utf-8")) if (run / "run.json").exists() else {}
    done = state.get("maps", {})
    pending, unannotated = [], []
    for file in project.settings["maps"]:
        roi = project.roi_dir / f"{Path(file).stem}.json"
        if not roi.exists():
            unannotated.append(file)
        elif done.get(file, {}).get("roi_hash") != roi_hash(roi):
            pending.append(file)
    return pending, unannotated


def process(project: pj.Project, jobs=None, force=False, progress=None) -> Path:
    """Fit all annotated maps that are missing or whose ROI changed.

    ``progress(done, total, map_name)`` is called after each map. Raises if a
    map has no tip assigned. A map that fails does not stop the others: its
    error, and warnings such as too few background pixels, are stored in
    run.json (``map_errors``, ``map_warnings``; see ``run_messages``). Returns
    the run folder.
    """
    project.validate()
    run = run_dir(project)
    pending, unannotated = pending_maps(project)
    if force:
        pending = [f for f in project.settings["maps"] if f not in unannotated]
    tips = project.tip_assignment().set_index("file")
    problems = tips.loc[[f for f in pending if tips.loc[f, "problem"]], "problem"]
    if len(problems):
        raise ValueError("Tip assignment problems: " + "; ".join(f"{f}: {p}" for f, p in problems.items()))
    fit = project.settings["fit"]
    options = fit_options(project)
    state_path = run / "run.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {
        "created": datetime.now().isoformat(timespec="seconds"), "maps": {}}
    state.update({"code_version": code_version(), "fit": {k: fit[k] for k in pj.FIT_KEYS}})
    run.mkdir(parents=True, exist_ok=True)
    job_list = [(str(project.raw_dir / f), str(project.roi_dir), float(tips.loc[f, "radius_um"]), fit["models"],
                 fit["segment"], project.settings["maps"][f], options, str(run),
                 str(preview_cache_path(project, f))) for f in pending]
    state.setdefault("map_errors", {})
    state.setdefault("map_warnings", {})
    for f in pending:
        state["map_errors"].pop(f, None)
        state["map_warnings"].pop(f, None)
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(_fit_job, job): Path(job[0]).name for job in job_list}
        for done, future in enumerate(as_completed(futures), start=1):
            try:
                name, warning = future.result()
            except Exception as exc:  # one bad map must not stop the run
                name = futures[future]
                state["map_errors"][name] = f"{type(exc).__name__}: {exc}"
                state["maps"].pop(name, None)
                pj._write_json(state_path, state)
                if progress:
                    progress(done, len(job_list), name)
                continue
            if warning:
                state["map_warnings"][name] = warning
            state["maps"][name] = {"roi_hash": roi_hash(project.roi_dir / f"{Path(name).stem}.json"),
                                   "code_version": pj.CODE_VERSION,
                                   "tip": tips.loc[name, "tip"], "radius_um": float(tips.loc[name, "radius_um"]),
                                   "fitted": datetime.now().isoformat(timespec="seconds")}
            pj._write_json(state_path, state)  # after each map: an interrupted run resumes
            if progress:
                progress(done, len(job_list), name)
    return run


def fitted_versions(project: pj.Project) -> dict[str, str]:
    """Release version that fitted each map of the current run ('before 0.2.0' if not recorded).

    Results are kept when the program is updated; maps fitted by another version
    are only reported (``outdated_maps``) and refitted with 'refit all'.
    """
    path = run_dir(project) / "run.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {name: entry.get("code_version", "before 0.2.0") for name, entry in state.get("maps", {}).items()}


def outdated_maps(project: pj.Project) -> dict[str, str]:
    """Maps of the current run fitted by a release other than this one: {map: version}."""
    return {name: version for name, version in fitted_versions(project).items() if version != pj.CODE_VERSION}


def run_messages(run: Path) -> list[str]:
    """Errors and warnings per map of a run folder, one line each (empty if none)."""
    path = Path(run) / "run.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return ([f"ERROR {name}: {text}" for name, text in sorted(state.get("map_errors", {}).items())]
            + [f"WARNING {name}: {text}" for name, text in sorted(state.get("map_warnings", {}).items())])


# Leading columns of the cell table: identifiers, then modulus and indentation (median and mean) and R².
CELL_COLUMNS = ["condition", "map", "cell_id", "region", "model", "modulus_median_pa", "modulus_mean_pa",
                "indentation_median_um", "indentation_mean_um", "r2_median", "modulus_sd_pa", "pixels",
                "pixels_total", "excluded_nonsense", "excluded_bad_fit", "excluded_manual", "height_median_um",
                "indentation_ratio_median", "deep_indentation_share", "setpoint_nn", "step_um", "tip", "radius_um",
                "primary", "evaluated"]


def load(project: pj.Project) -> pd.DataFrame:
    """All fitted pixels of the current run with exclusion categories and zone.

    Exclusions are decided on the primary model and apply to all models:
    ``nonsense`` (failed fit, nonpositive or zero modulus), ``bad_fit``
    (residual over the noise limit or contact at the search window bound) and
    ``manual``. Maps with fewer than 25 % acquired positions are dropped.
    """
    run = run_dir(project)
    fit, evaluation = project.settings["fit"], project.settings["evaluation"]
    frames = []
    for model in fit["models"]:
        files = sorted((run / fit["segment"] / model).glob("*.csv"))
        if files:
            frames.append(pd.concat([pd.read_csv(f) for f in files], ignore_index=True).assign(model=model))
    if not frames:
        raise FileNotFoundError(f"No results in {run}; run processing first")
    data = pd.concat(frames, ignore_index=True)
    data["flags"] = data["flags"].fillna("")
    data["error"] = data["error"].fillna("")
    data["condition"] = data["map"].map(project.settings["maps"])
    data["control"] = data["condition"].eq(project.settings["control"])
    data = data.loc[data["map_acquired_fraction"] >= 0.25].copy()
    success = (data["error"].eq("") & np.isfinite(data["young_pa"]) & data["young_pa"].gt(0)
               & ~data["flags"].str.contains("zero_modulus"))
    good = (success & data["rmse_over_noise"].le(evaluation["rmse_noise_max"])
            & ~data["flags"].str.contains("contact_at_search_bound"))
    data["category"] = np.where(~success, "nonsense", np.where(~good, "bad_fit", ""))
    keys = ["map", "pixel"]
    primary = evaluation.get("primary_model", "Hertz_BEC")
    if primary not in fit["models"]:
        primary = fit["models"][0]
    reference = data.loc[data["model"] == primary, keys + ["category", "sample_height_um"]].rename(
        columns={"category": "primary_category", "sample_height_um": "primary_height_um"})
    data = data.merge(reference, on=keys, how="left", validate="many_to_one")
    manual = {(f, p) for f, pixels in project.settings["manual_exclusions"].items() for p in pixels}
    is_manual = pd.Series([(m, p) in manual for m, p in zip(data["map"], data["pixel"])], index=data.index)
    data["exclusion"] = np.where(is_manual, "manual", data["primary_category"].fillna("nonsense"))
    radius = data["radius_um"]
    data["h_min_um"] = np.sqrt(radius * evaluation["reference_depth_um"]) / evaluation["chi_max"]
    data["evaluable"] = data["primary_height_um"].ge(data["h_min_um"])
    # Informational only (does not exclude pixels): indentation relative to the local thickness.
    with np.errstate(divide="ignore", invalid="ignore"):
        data["indentation_ratio"] = data["fit_depth_um"] / data["sample_height_um"].where(data["sample_height_um"] > 0)
    data["deep_indentation"] = data["indentation_ratio"].gt(pj.DEPTH_RATIO_WARN)
    data["primary_model"] = primary
    zones = ([nucleus_zone(project, file, evaluation["nucleus_diameter_um"]) for file in data["map"].unique()]
             if evaluation.get("nucleus_zone", True) else [])
    zones = pd.concat(zones, ignore_index=True) if zones else pd.DataFrame(
        columns=["map", "grid_x", "grid_y", "cell_id", "nucleus", "nucleus_x_um", "nucleus_y_um"])
    data = data.merge(zones, on=["map", "grid_x", "grid_y", "cell_id"], how="left", validate="many_to_one")
    data["nucleus_zone"] = data["nucleus"].fillna(False).astype(bool)
    # Nucleus and cytoplasm split the area: the evaluable region (finite-thickness correction holds;
    # evaluable = nucleus + cytoplasm) or the whole cell.
    base = data["evaluable"] if evaluation["area"] == "evaluable" else True
    data["nucleus"] = data["nucleus_zone"] & base
    data["cytoplasm"] = ~data["nucleus_zone"] & base & bool(evaluation.get("nucleus_zone", True))
    return data


def regions(evaluation: dict) -> list[str]:
    """Regions summarised per cell; nucleus and cytoplasm only with the nucleus zone switched on."""
    return [r for r in pj.REGIONS if evaluation.get("nucleus_zone", True) or r not in ("nucleus", "cytoplasm")]


def cell_summary(project: pj.Project, data: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per cell, region and model: modulus and indentation median and mean, R², pixel counts, setpoint, height.

    Regions: whole cell, evaluable region, nucleus zone and cytoplasm (evaluable region minus
    nucleus zone); ``primary`` marks the area chosen in the settings. Uses kept pixels; cells
    with fewer than ``min_cell_pixels`` pixels in a region are reported with ``evaluated`` = False.
    """
    data = load(project) if data is None else data
    evaluation = project.settings["evaluation"]
    kept = data.loc[data["exclusion"].eq("")]
    maps = project.maps().set_index("file")
    tips = project.tip_assignment().set_index("file")
    frames = []
    for region in regions(evaluation):
        selected = kept if region == "whole_cell" else kept.loc[kept[region]]
        frames.append(selected.groupby(["condition", "map", "cell_id", "model"], as_index=False).agg(
            modulus_median_pa=("young_pa", "median"), modulus_mean_pa=("young_pa", "mean"),
            indentation_median_um=("fit_depth_um", "median"), indentation_mean_um=("fit_depth_um", "mean"),
            r2_median=("r2_contact", "median"), modulus_sd_pa=("young_pa", "std"), pixels=("young_pa", "size"),
            height_median_um=("sample_height_um", "median"),
            indentation_ratio_median=("indentation_ratio", "median"),
            deep_indentation_share=("deep_indentation", "mean"),
            contact_rmse_noise_median=("rmse_over_noise", "median")).assign(region=region))
    summary = pd.concat(frames, ignore_index=True)
    totals = data.loc[data["model"] == data["primary_model"]].groupby(["map", "cell_id"]).agg(
        pixels_total=("pixel", "size"),
        excluded_nonsense=("exclusion", lambda e: int((e == "nonsense").sum())),
        excluded_bad_fit=("exclusion", lambda e: int((e == "bad_fit").sum())),
        excluded_manual=("exclusion", lambda e: int((e == "manual").sum())))
    summary = summary.merge(totals.reset_index(), on=["map", "cell_id"], how="left")
    summary["setpoint_nn"] = summary["map"].map(maps["setpoint_nn"])
    summary["step_um"] = summary["map"].map(maps["step_x_um"])
    summary["speed_um_s"] = summary["map"].map(maps["speed_approach_um_s" if project.settings["fit"]["segment"]
                                                     == "approach" else "speed_retract_um_s"])
    summary["tip"] = summary["map"].map(tips["tip"])
    summary["radius_um"] = summary["map"].map(tips["radius_um"])
    summary["primary"] = summary["region"].eq(evaluation["area"])
    summary["segment"] = project.settings["fit"]["segment"]
    summary["evaluated"] = summary["pixels"] >= evaluation["min_cell_pixels"]
    summary["control"] = summary["condition"].eq(project.settings["control"])
    summary["region"] = pd.Categorical(summary["region"], categories=pj.REGIONS, ordered=True)
    summary = summary.sort_values(["condition", "map", "cell_id", "region", "model"]).reset_index(drop=True)
    summary["region"] = summary["region"].astype(str)
    first = [c for c in CELL_COLUMNS if c in summary.columns]
    return summary[first + [c for c in summary.columns if c not in first]]


def _cell_median(values, labels, cell_id):
    """3 x 3 median of ``values`` using only pixels of the same cell (suppresses single spikes)."""
    ny, nx = values.shape
    masked = np.where(labels == cell_id, values, np.nan)
    padded = np.pad(masked, 1, constant_values=np.nan)
    stack = np.stack([padded[dy:dy + ny, dx:dx + nx] for dy in range(3) for dx in range(3)])
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN windows outside the cell
        smooth = np.nanmedian(stack, axis=0) if np.isfinite(stack).any() else masked
    return np.where(labels == cell_id, smooth, np.nan)


def nucleus_zone(project: pj.Project, file: str, diameter_um: float) -> pd.DataFrame:
    """Nucleus zone of every cell of a map: pixels within ``diameter_um``/2 of the nucleus centre.

    The centre is the highest point of the smoothed local thickness (end-of-approach
    height minus the substrate plane, 3 x 3 median within the cell) searched only
    near the geometric centre of the ROI: within half of the equivalent cell radius
    sqrt(area/pi) of the polygon centroid (at least 1.5 pixel spacings). A single
    tall pixel or a high cell margin therefore cannot become the centre. If no
    candidate has a valid height, the pixel nearest to the centroid is used.
    """
    roi = json.loads((project.roi_dir / f"{Path(file).stem}.json").read_text(encoding="utf-8"))
    info = roi["grid"]
    cells, _ = fitting.unique_cells(roi["cells"])
    labels = fitting.labels_for(info, {"source": file, "cells": cells})
    height, acquired = cached_preview(project, file)
    plane, _, _ = fitting.substrate_plane(height, acquired, labels, info)
    thickness = height - plane
    yy, xx = np.indices(labels.shape)
    px = (xx + 0.5) * info["size_x_um"] / info["nx"]
    py = (yy + 0.5) * info["size_y_um"] / info["ny"]
    spacing = max(info["size_x_um"] / info["nx"], info["size_y_um"] / info["ny"])
    rows = []
    for cell in cells:
        if cell.get("exclude"):
            continue
        cell_id = int(cell["id"])
        mask = labels == cell_id
        if not mask.any():
            continue
        vertices = np.asarray(cell["vertices_um"], dtype=float)
        following = np.roll(vertices, -1, axis=0)
        area = abs(np.sum(vertices[:, 0] * following[:, 1] - following[:, 0] * vertices[:, 1])) / 2
        cx, cy = fitting.polygon_centroid(vertices)
        search = max(0.5 * np.sqrt(area / np.pi), 1.5 * spacing)
        smooth = _cell_median(thickness, labels, cell_id)
        distance = np.hypot(px - cx, py - cy)
        candidates = mask & (distance <= search) & np.isfinite(smooth)
        if candidates.any():
            y0, x0 = np.unravel_index(np.nanargmax(np.where(candidates, smooth, np.nan)), labels.shape)
        else:
            y0, x0 = np.unravel_index(np.argmin(np.where(mask, distance, np.inf)), labels.shape)
        centre_x, centre_y = px[y0, x0], py[y0, x0]
        inside = mask & (np.hypot(px - centre_x, py - centre_y) <= diameter_um / 2)
        for y, x in zip(*np.nonzero(mask)):
            rows.append({"map": file, "grid_x": int(x), "grid_y": int(y), "cell_id": cell_id,
                         "nucleus": bool(inside[y, x]), "nucleus_x_um": centre_x, "nucleus_y_um": centre_y})
    return pd.DataFrame(rows)


def preview_cache_path(project: pj.Project, file: str) -> Path:
    return project.root / "cache" / f"{Path(file).stem}_preview.npz"


def store_preview(cache: Path, height, acquired):
    """Write atomically: a crash or a killed program never leaves a half-written cache file."""
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_name(f"{cache.stem}.{uuid.uuid4().hex}.tmp.npz")  # unique: two loads may write at once
    np.savez_compressed(tmp, height=height, acquired=acquired)
    try:
        tmp.replace(cache)
    except PermissionError:  # Windows: another thread stored and opened the same preview meanwhile
        tmp.unlink(missing_ok=True)
        if not cache.exists():
            raise


def cached_preview(project: pj.Project, file: str, group=None):
    """End-of-approach height preview, cached in afm_project/cache/ (reading all curves takes seconds,
    minutes for a large map); written by ``process`` or when first needed."""
    import afmformats as af

    cache = preview_cache_path(project, file)
    if cache.exists():
        with np.load(cache) as stored:  # closed at once: an open file cannot be replaced on Windows
            return stored["height"], stored["acquired"]
    own_group = group is None
    group = af.AFMGroup(str(project.raw_dir / file)) if own_group else group
    height, acquired = fitting.preview(group, fitting.map_info(group))
    if own_group:
        import gc
        del group
        gc.collect()  # afmformats keeps the JPK file open until collected; Windows would lock it
    store_preview(cache, height, acquired)
    return height, acquired


def load_map(project: pj.Project, file: str) -> dict:
    """Map data for viewers: curves, grid info, height preview, pixel index per grid
    position and, when annotated, ROI labels and the substrate plane."""
    import afmformats as af
    import json as _json

    path = project.raw_dir / file
    roi_file = project.roi_dir / f"{Path(file).stem}.json"
    group = af.AFMGroup(str(path))
    info = fitting.map_info(group)
    height, acquired = cached_preview(project, file, group)
    if roi_file.exists():
        context = fitting.map_context(path, project.roi_dir, preview_data=(height, acquired), group=group)
        cells = {int(c["id"]): c for c in fitting.unique_cells(_json.loads(roi_file.read_text(encoding="utf-8"))["cells"])[0]}
    else:
        context, cells = {"labels": None, "plane": None, "n_background": fitting.MIN_PLANE_PIXELS}, {}
    index = {(int(c.metadata["grid index x"]), int(c.metadata["grid index y"])): i for i, c in enumerate(group)}
    return {"file": file, "path": path, "group": group, "info": info, "height": height, "acquired": acquired,
            "index": index, "labels": context["labels"], "plane": context["plane"], "cells": cells,
            "substrate_warning": fitting.substrate_warning(context["n_background"])}


def fit_pixel(project: pj.Project, map_data: dict, pixel: int) -> dict:
    """Both segments of one curve and the fits of all project models on the fitted segment,
    with the current project settings (same options as ``process``)."""
    fit = project.settings["fit"]
    segment = fit["segment"]
    curve = map_data["group"][pixel]
    curves = {}
    for name in ("approach", "retract"):
        try:
            curves[name] = fitting.curve_arrays(curve, limit=fitting.SEGMENT_POINTS[name], segment=name)
        except ValueError:
            curves[name] = None
    x, y = int(curve.metadata["grid index x"]), int(curve.metadata["grid index y"])
    plane = map_data["plane"]
    substrate = float(plane[y, x]) if plane is not None else None
    radius = project.radius_for(map_data["file"])
    spring = map_data["info"]["spring_n_m"]
    fits = {}
    if curves[segment] is not None:
        z, force = curves[segment]
        options = {**fit_options(project), "contact_max_fraction": fitting.SEGMENT_CONTACT_MAX_FRACTION[segment],
                   "min_contact_um": fitting.SEGMENT_MIN_CONTACT_UM[segment]}
        for model in fit["models"]:
            try:
                fits[model] = fitting.fit_curve(z, force, spring, radius_um=radius, model=model,
                                            substrate_um=substrate, **options)
            except ValueError as exc:
                fits[model] = str(exc)
    return {"curves": curves, "segment": segment, "fits": fits, "grid": (x, y)}
