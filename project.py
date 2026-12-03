"""Project layer for one data set (maps that belong together): settings, maps, conditions and tips.

A project lives in ``<data folder>/afm_project/`` next to the raw JPK maps; all
paths inside are relative, so the whole data folder can be copied between a
local disk and the network drive. Layout::

    <folder>/                    raw *.jpk-force-map, never modified
    <folder>/afm_project/
        project.json             settings (this module)
        maps.csv                 metadata scanned from the JPK files
        roi/<map stem>.json      hand-drawn cell polygons (human input)
        results/<fit hash>/...   fit results, one folder per fit settings
        report/                  exports and HTML report

ROI are human input and are never rewritten by the program. Results are
written to a folder named by a hash of the settings that affect fitting, so
old results stay next to new ones.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

PROJECT_DIR = "afm_project"
SETTINGS_FILE = "project.json"
MAPS_FILE = "maps.csv"
SCHEMA_VERSION = 1
CODE_VERSION = "0.4.0"
CODE_VERSION_NOTE = ("pre-release for testing, 2026-12-03: cell tables per region (whole cell, evaluable, nucleus, "
                     "cytoplasm), nucleus zone estimate can be switched off, mean indentation and R², export report "
                     "to a chosen folder, settings saved when processing; fitting unchanged")
HERTZ_MODELS = ("Hertz", "Hertz_BEC", "Hertz_BEC_Dimitriadis")
CONTROL_NAMES = ("dmso", "ctrl", "ctlr", "control", "kontrola", "untreated")
MODELS = ("DMT", "JKR", "Hertz", "Hertz_BEC", "Hertz_BEC_Dimitriadis")
# Fitted by default; Hertz_BEC_Dimitriadis is optional (comparison with Garcia).
DEFAULT_MODELS = ("DMT", "JKR", "Hertz", "Hertz_BEC")
# Names shown in the GUI; projects and result tables keep the identifiers.
MODEL_LABELS = {"DMT": "DMT", "JKR": "JKR", "Hertz": "Hertz", "Hertz_BEC": "Hertz BEC Garcia",
                "Hertz_BEC_Dimitriadis": "Hertz BEC Dimitriadis"}
LOSS_LABELS = {"soft_l1": "L1 soft", "linear": "L2 linear"}


def model_label(model: str) -> str:
    return MODEL_LABELS.get(model, model)
# Informational limit of indentation / local thickness ("about 10 % of the height", Hertz rule of thumb).
DEPTH_RATIO_WARN = 0.10
# Calibrated / nominal spring constant outside this range suggests a wrong tip record.
SPRING_RATIO_RANGE = (0.5, 2.0)
AREAS = ("evaluable", "whole_cell")
# Regions summarised per cell (order of the rows in cells.csv); cytoplasm = evaluable region minus nucleus zone.
REGIONS = ("whole_cell", "evaluable", "nucleus", "cytoplasm")
# Older names of settings values, translated when projects or presets are loaded.
# nucleus and cytoplasm were areas up to 0.3.0; they are now regions listed in the cell tables.
RENAMED_AREAS = {"thick_zone": "evaluable", "nucleus": "evaluable", "cytoplasm": "evaluable"}

DEFAULT_SETTINGS = {
    "schema_version": SCHEMA_VERSION,
    "raw_dir": "..",
    "tips": [],
    "maps": {},
    "control": None,
    "fit": {
        "segment": "approach",
        "models": list(DEFAULT_MODELS),
        "contact_method": "crossing",
        "contact_window_um": [1.5, 0.3],
        "baseline_degree": 2,
        "loss": "soft_l1",
        "max_indentation_um": None,
        "chi_limit": None,
    },
    "evaluation": {
        "area": "evaluable",
        "nucleus_zone": True,
        "nucleus_diameter_um": 12.0,
        "primary_model": "Hertz_BEC",
        "rmse_noise_max": 3.0,
        "min_cell_pixels": 5,
        "reference_depth_um": 0.75,
        "chi_max": 0.4,
    },
    "manual_exclusions": {},
}
# Keys of "fit" that change fit results; evaluation settings are applied at load time.
FIT_KEYS = ("segment", "models", "contact_method", "contact_window_um", "baseline_degree", "loss",
            "max_indentation_um", "chi_limit")


@dataclass
class Tip:
    """A cantilever with a spherical tip; radius from the box label."""
    name: str
    radius_um: float
    geometry: str = "sphere"
    batch: str = ""
    note: str = ""
    valid_from: str | None = None   # ISO datetime; None = open interval
    valid_to: str | None = None
    nominal_k_n_m: float | None = None  # manufacturer's spring constant, for checking the tip record

    def validate(self):
        if not self.name.strip():
            raise ValueError("Tip name is empty")
        if not (self.radius_um > 0):
            raise ValueError(f"Tip {self.name}: radius must be positive")
        if self.geometry != "sphere":
            raise ValueError(f"Tip {self.name}: only spherical tips are supported")
        start, end = _parse_time(self.valid_from), _parse_time(self.valid_to)
        if start and end and end <= start:
            raise ValueError(f"Tip {self.name}: valid_to must be after valid_from")
        if self.nominal_k_n_m is not None and not (self.nominal_k_n_m > 0):
            raise ValueError(f"Tip {self.name}: nominal spring constant must be positive")

    def covers(self, when: datetime) -> bool:
        start, end = _parse_time(self.valid_from), _parse_time(self.valid_to)
        return (start is None or when >= start) and (end is None or when < end)


def _parse_time(value):
    return None if value in (None, "") else datetime.fromisoformat(value)


# --- settings file ---------------------------------------------------------------------------

def project_root(folder) -> Path:
    return Path(folder) / PROJECT_DIR


def _write_json(path: Path, data):
    """Write atomically: a crash never leaves a half-written settings file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _merge_defaults(settings, defaults=DEFAULT_SETTINGS):
    """Fill keys missing in older project files with current defaults."""
    merged = copy.deepcopy(defaults)
    for key, value in settings.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict) and key not in ("maps", "manual_exclusions"):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


class Project:
    """One data set. Construct with ``Project.create`` or ``Project.open``."""

    def __init__(self, root: Path, settings: dict):
        self.root = Path(root)
        self.settings = settings

    # paths
    @property
    def raw_dir(self) -> Path:
        return (self.root / self.settings["raw_dir"]).resolve()

    @property
    def roi_dir(self) -> Path:
        return self.root / "roi"

    @property
    def results_dir(self) -> Path:
        return self.root / "results"

    @property
    def report_dir(self) -> Path:
        return self.root / "report"

    # lifecycle
    @classmethod
    def create(cls, folder, jobs=None):
        folder = Path(folder)
        if not any(folder.glob("*.jpk-force-map")):
            raise FileNotFoundError(f"No JPK force maps in {folder}")
        root = project_root(folder)
        if (root / SETTINGS_FILE).exists():
            raise FileExistsError(f"Project already exists: {root}")
        project = cls(root, copy.deepcopy(DEFAULT_SETTINGS))
        maps = project.scan(jobs=jobs)
        conditions = propose_conditions(maps["file"].tolist())
        project.settings["maps"] = conditions
        project.settings["control"] = propose_control(set(conditions.values()))
        project.save()
        return project

    @classmethod
    def open(cls, path):
        """Open from the data folder or from the afm_project folder."""
        path = Path(path)
        root = path if (path / SETTINGS_FILE).exists() else project_root(path)
        settings_path = root / SETTINGS_FILE
        if not settings_path.exists():
            raise FileNotFoundError(f"No project in {path}")
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        if settings.get("schema_version", 0) > SCHEMA_VERSION:
            raise ValueError(f"Project was written by a newer version (schema {settings['schema_version']})")
        merged = _merge_defaults(settings)
        merged["evaluation"]["area"] = RENAMED_AREAS.get(merged["evaluation"]["area"], merged["evaluation"]["area"])
        merged["evaluation"].pop("subregions_from", None)  # short-lived separate setting, now given by the area
        return cls(root, merged)

    def save(self):
        self.validate()
        _write_json(self.root / SETTINGS_FILE, self.settings)

    def validate(self):
        fit = self.settings["fit"]
        if fit["segment"] not in ("approach", "retract"):
            raise ValueError(f"Unknown segment: {fit['segment']}")
        unknown = set(fit["models"]) - set(MODELS)
        if unknown or not fit["models"]:
            raise ValueError(f"Unknown or no models: {sorted(unknown)}")
        if fit["baseline_degree"] not in (0, 1, 2, 3):
            raise ValueError("Baseline degree must be 0, 1, 2 or 3")
        if fit["loss"] not in ("soft_l1", "linear"):
            raise ValueError("Loss must be soft_l1 or linear (L2)")
        if fit["contact_method"] not in ("crossing", "derivative", "grid"):
            raise ValueError(f"Unknown contact method: {fit['contact_method']}")
        evaluation = self.settings["evaluation"]
        if evaluation["area"] not in AREAS:
            raise ValueError(f"Area must be one of {AREAS}")
        if evaluation["primary_model"] not in fit["models"]:
            raise ValueError(f"Primary model {evaluation['primary_model']} is not among the fitted models")
        for tip in self.tips():
            tip.validate()
        conditions = set(self.settings["maps"].values())
        control = self.settings["control"]
        if control is not None and control not in conditions:
            raise ValueError(f"Control {control!r} is not one of the conditions {sorted(conditions)}")

    # maps
    def scan(self, jobs=None) -> pd.DataFrame:
        """Read metadata of all maps in the data folder (parallel) and store maps.csv."""
        files = sorted(self.raw_dir.glob("*.jpk-force-map"))
        if not files:
            raise FileNotFoundError(f"No JPK force maps in {self.raw_dir}")
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            rows = list(pool.map(read_map_metadata, files))
        maps = pd.DataFrame(rows).sort_values("acquired").reset_index(drop=True)
        self.root.mkdir(parents=True, exist_ok=True)
        maps.to_csv(self.root / MAPS_FILE, index=False)
        return maps

    def maps(self) -> pd.DataFrame:
        path = self.root / MAPS_FILE
        maps = pd.read_csv(path, parse_dates=["acquired"]) if path.exists() else self.scan()
        maps["condition"] = maps["file"].map(self.settings["maps"])
        maps["control"] = maps["condition"].eq(self.settings["control"])
        # Distance between neighbouring indentation points; changes with the scan size.
        if {"size_x_um", "nx", "size_y_um", "ny"} <= set(maps.columns):
            maps["step_x_um"] = maps["size_x_um"] / maps["nx"]
            maps["step_y_um"] = maps["size_y_um"] / maps["ny"]
        return maps

    def set_condition(self, file, condition):
        if file not in self.settings["maps"]:
            raise KeyError(f"Unknown map: {file}")
        if not condition.strip():
            raise ValueError("Condition is empty")
        self.settings["maps"][file] = condition.strip()

    # tips
    def tips(self) -> list[Tip]:
        return [Tip(**tip) for tip in self.settings["tips"]]

    def set_tips(self, tips: list[Tip]):
        for tip in tips:
            tip.validate()
        self.settings["tips"] = [asdict(tip) for tip in tips]

    def tip_assignment(self) -> pd.DataFrame:
        """Assign each map to the tip whose time range contains the map timestamp.

        ``problem`` flags maps without a tip or with more than one. ``recalibrated``
        marks maps whose spring constant or sensitivity differs from the previous
        map: a hint to check whether the tip was changed, not an error (thermal
        tune before each measurement also updates the calibration). ``k_check``
        compares the calibrated spring constant with the tip's nominal value: a
        ratio outside SPRING_RATIO_RANGE suggests a wrong tip record (e.g. a
        0.08 N/m cantilever recorded as a 0.25 N/m one).
        """
        maps = self.maps().sort_values("acquired")
        tips = self.tips()
        rows = []
        previous = None
        for item in maps.itertuples():
            matching = [tip for tip in tips if tip.covers(item.acquired.to_pydatetime())]
            calibration = (round(item.spring_n_m, 4), round(item.sensitivity_nm_v, 3))
            nominal = matching[0].nominal_k_n_m if len(matching) == 1 else None
            ratio = item.spring_n_m / nominal if nominal else None
            low, high = SPRING_RATIO_RANGE
            k_check = ("" if ratio is None else "ok" if low <= ratio <= high else
                       f"k = {item.spring_n_m:.3g} N/m is {ratio:.2g}× the nominal {nominal:g} N/m: check the tip")
            rows.append({
                "file": item.file, "acquired": item.acquired,
                "tip": matching[0].name if len(matching) == 1 else None,
                "radius_um": matching[0].radius_um if len(matching) == 1 else None,
                "spring_n_m": item.spring_n_m, "sensitivity_nm_v": item.sensitivity_nm_v,
                "nominal_k_n_m": nominal, "k_check": k_check,
                "recalibrated": previous is not None and calibration != previous,
                "problem": ("no tip" if not matching else
                            "several tips: " + ", ".join(t.name for t in matching) if len(matching) > 1 else ""),
            })
            previous = calibration
        return pd.DataFrame(rows)

    def radius_for(self, file) -> float:
        table = self.tip_assignment().set_index("file")
        if file not in table.index:
            raise KeyError(f"Unknown map: {file}")
        row = table.loc[file]
        if pd.isna(row["radius_um"]):
            raise ValueError(f"{file}: {row['problem'] or 'no tip assigned'}")
        return float(row["radius_um"])

    # results versioning
    def fit_hash(self) -> str:
        """Short hash of everything that changes fit results (fit settings and tip radii per map)."""
        fit = {key: self.settings["fit"][key] for key in FIT_KEYS}
        radii = self.tip_assignment().set_index("file")["radius_um"].to_dict()
        payload = json.dumps({"fit": fit, "radii": radii}, sort_keys=True, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:10]

    def manual_exclusions(self, file) -> set[int]:
        return set(self.settings["manual_exclusions"].get(file, []))

    def set_manual_exclusion(self, file, pixel, excluded=True):
        pixels = self.manual_exclusions(file)
        pixels.add(int(pixel)) if excluded else pixels.discard(int(pixel))
        if pixels:
            self.settings["manual_exclusions"][file] = sorted(pixels)
        else:
            self.settings["manual_exclusions"].pop(file, None)


# --- map metadata ----------------------------------------------------------------------------

def read_map_metadata(path) -> dict:
    """Metadata of one JPK force map from its first curve (calibration is per file)."""
    import afmformats as af  # imported here: heavy, and needed only in worker processes

    path = Path(path)
    group = af.AFMGroup(str(path))
    md = group[0].metadata
    nx, ny = int(md["grid shape x"]), int(md["grid shape y"])
    return {
        "file": path.name,
        "acquired": datetime.fromisoformat(f"{md['date']}T{md['time']}"),
        "nx": nx, "ny": ny,
        "size_x_um": float(md["grid size x"]) * 1e6,
        "size_y_um": float(md["grid size y"]) * 1e6,
        "curves": len(group),
        "acquired_fraction": len(group) / (nx * ny),
        "spring_n_m": float(md["spring constant"]),
        "sensitivity_nm_v": float(md["sensitivity"]) * 1e9,
        "setpoint_nn": float(md["setpoint"]) * 1e9,
        "speed_approach_um_s": float(md["speed approach"]) * 1e6,
        "speed_retract_um_s": float(md["speed retract"]) * 1e6,
        "segments": int(md["segment count"]),
        "instrument": md.get("instrument", ""),
        "software_version": md.get("software version", ""),
    }


CONDITION_MODES = ("auto", "token", "regex")


def _stem(file) -> str:
    """File name without the JPK suffix ('-data-<timestamp>.jpk-force-map' or '.jpk-force-map')."""
    name = Path(file).name
    return re.split(r"-data-", name, maxsplit=1)[0] if "-data-" in name else name.replace(".jpk-force-map", "")


def propose_conditions(files, mode="auto", separator="_", index=1, pattern="") -> dict:
    """Propose a condition per map from its file name.

    ``auto``: the part before '-data-' without the prefix shared by all maps
    (cut at the last '_'), e.g. PC3_DMSO-data-... -> DMSO.
    ``token``: split the part before '-data-' by ``separator`` and take token
    ``index`` (1 = first, -1 = last), e.g. 'PC3_DMSO_10uM', '_', 2 -> DMSO.
    ``regex``: the first group of ``pattern`` searched in the whole file name
    (or the whole match if the pattern has no group), e.g. r'_(\\w+?)-data'.
    Maps where nothing matches keep their full name before '-data-'.
    """
    if mode not in CONDITION_MODES:
        raise ValueError(f"Unknown mode: {mode}")
    stems = [_stem(f) for f in files]
    names = {}
    if mode == "auto":
        prefix = os.path.commonprefix(stems)
        prefix = prefix[:prefix.rfind("_") + 1] if "_" in prefix else ""
        for file, stem in zip(files, stems):
            name = stem[len(prefix):] if len(stems) > 1 else stem
            names[Path(file).name] = name.strip("_- ") or stem
    elif mode == "token":
        if not separator:
            raise ValueError("Separator is empty")
        for file, stem in zip(files, stems):
            tokens = [t for t in stem.split(separator) if t]
            position = index - 1 if index > 0 else index
            names[Path(file).name] = tokens[position] if -len(tokens) <= position < len(tokens) else stem
    else:
        regex = re.compile(pattern)
        for file, stem in zip(files, stems):
            match = regex.search(Path(file).name)
            value = (match.group(1) if match and regex.groups else match.group(0) if match else "") or stem
            names[Path(file).name] = value.strip()
    return names


def propose_control(conditions) -> str | None:
    matches = [c for c in conditions if c.lower() in CONTROL_NAMES]
    return matches[0] if len(matches) == 1 else None


# --- local tip library -----------------------------------------------------------------------

def config_dir() -> Path:
    """Per-user settings folder (Windows %APPDATA%, macOS Application Support, Linux ~/.config)."""
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    folder = base / "afmigo"
    old = base / "afm-elasticity"  # name before 0.2.1: tip library and presets are taken over once
    if not folder.exists() and old.is_dir():
        import shutil
        shutil.copytree(old, folder)
    return folder


def tip_library_path() -> Path:
    return config_dir() / "tips.json"


def load_tip_library(path=None) -> list[Tip]:
    path = Path(path) if path else tip_library_path()
    if not path.exists():
        return []
    return [Tip(**{**tip, "valid_from": None, "valid_to": None})
            for tip in json.loads(path.read_text(encoding="utf-8"))]


def save_tip_library(tips: list[Tip], path=None):
    """Library entries describe cantilevers; time ranges belong to projects and are not stored."""
    for tip in tips:
        tip.validate()
    entries = [{k: v for k, v in asdict(tip).items() if k not in ("valid_from", "valid_to")} for tip in tips]
    _write_json(Path(path) if path else tip_library_path(), entries)


# --- presets of fit and evaluation settings ---------------------------------------------------

RECOMMENDED = "Recommended (validated in this repository)"
ATOMICJ_LIKE = "AtomicJ-like (withdraw, JKR, grid contact, L2)"
ATOMICJ_RECOMMENDED = "AtomicJ recommended by the facility (approach, Hertz_BEC, grid contact, robust, baseline 0)"
BUILTIN_PRESETS = {
    RECOMMENDED: {
        "fit": {key: DEFAULT_SETTINGS["fit"][key] for key in FIT_KEYS},
        "evaluation": dict(DEFAULT_SETTINGS["evaluation"]),
    },
    ATOMICJ_LIKE: {
        "fit": {**{key: DEFAULT_SETTINGS["fit"][key] for key in FIT_KEYS}, "segment": "retract",
                "models": ["JKR", "Hertz_BEC"], "contact_method": "grid", "loss": "linear", "baseline_degree": 2},
        "evaluation": {**DEFAULT_SETTINGS["evaluation"], "primary_model": "JKR", "area": "whole_cell"},
    },
    # Nanobiotechnology Core Facility setting (2026-11-20): approach, Robust golden contact, Robust (HLTA) fit,
    # Sphere (Sneddon), baseline degree 0, substrate correction. Approximated by grid contact,
    # soft_l1, Hertz (Sneddon differs < 1 % for R = 5 µm, 0.5 µm) and Hertz_BEC (Garcia, not Dimitriadis).
    ATOMICJ_RECOMMENDED: {
        "fit": {**{key: DEFAULT_SETTINGS["fit"][key] for key in FIT_KEYS}, "segment": "approach",
                "models": ["Hertz_BEC", "Hertz"], "contact_method": "grid", "loss": "soft_l1", "baseline_degree": 0},
        "evaluation": {**DEFAULT_SETTINGS["evaluation"], "primary_model": "Hertz_BEC", "area": "whole_cell"},
    },
}


def presets_path() -> Path:
    return config_dir() / "presets.json"


def load_presets(path=None) -> dict:
    """Built-in presets followed by the user's presets (stored locally per PC)."""
    path = Path(path) if path else presets_path()
    user = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for preset in user.values():
        area = preset.get("evaluation", {}).get("area")
        if area in RENAMED_AREAS:
            preset["evaluation"]["area"] = RENAMED_AREAS[area]
    return {**copy.deepcopy(BUILTIN_PRESETS), **{k: v for k, v in user.items() if k not in BUILTIN_PRESETS}}


def save_preset(name, settings, path=None):
    """Store the fit and evaluation part of ``settings`` under ``name``; built-ins cannot be overwritten."""
    name = name.strip()
    if not name:
        raise ValueError("Preset name is empty")
    if name in BUILTIN_PRESETS:
        raise ValueError(f"{name!r} is a built-in preset; choose another name")
    path = Path(path) if path else presets_path()
    user = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    user[name] = {"fit": {key: settings["fit"][key] for key in FIT_KEYS},
                  "evaluation": dict(settings["evaluation"])}
    _write_json(path, user)


def delete_preset(name, path=None):
    if name in BUILTIN_PRESETS:
        raise ValueError(f"{name!r} is a built-in preset and cannot be deleted")
    path = Path(path) if path else presets_path()
    user = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if name not in user:
        raise KeyError(f"No preset {name!r}")
    del user[name]
    _write_json(path, user)


def settings_warnings(settings: dict) -> list[str]:
    """Settings that are allowed but usually not meaningful (shown when settings are saved)."""
    warnings = []
    fit, evaluation = settings["fit"], settings["evaluation"]
    if fit["segment"] == "retract" and evaluation["primary_model"] in HERTZ_MODELS:
        warnings.append(f"Retract with primary model {evaluation['primary_model']}: when the retract shows adhesion "
                        "(a dip below the baseline before the contact), Hertz cannot describe the negative force and "
                        "its modulus is too high; the contact on such a retract is not well defined. For the elastic "
                        "modulus use the approach (preset Recommended). Manual: Mathematics > Contact point.")
    return warnings


def apply_preset(project, preset: dict):
    """Copy a preset (or the settings of another project) into ``project`` (not saved)."""
    for section in ("fit", "evaluation"):
        project.settings[section].update(copy.deepcopy(preset[section]))


# --- CLI -------------------------------------------------------------------------------------

def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="AFMigo project for one data set (a folder of JPK maps)")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="Create afm_project/ in a data folder and scan maps")
    init.add_argument("folder")
    info = sub.add_parser("info", help="Show maps, conditions and tip assignment")
    info.add_argument("folder")
    tip = sub.add_parser("add-tip", help="Add a tip to the project")
    tip.add_argument("folder")
    tip.add_argument("--name", required=True)
    tip.add_argument("--radius", type=float, required=True, help="Sphere radius (µm)")
    tip.add_argument("--note", default="")
    tip.add_argument("--from", dest="valid_from", help="ISO datetime, e.g. 2026-11-03T12:00")
    tip.add_argument("--to", dest="valid_to")
    cond = sub.add_parser("set-condition", help="Assign a map (file name substring) to a condition")
    cond.add_argument("folder")
    cond.add_argument("map")
    cond.add_argument("condition")
    ctrl = sub.add_parser("set-control", help="Mark a condition as control")
    ctrl.add_argument("folder")
    ctrl.add_argument("condition")
    run = sub.add_parser("process", help="Fit annotated maps (only missing or changed ROI)")
    run.add_argument("folder")
    run.add_argument("--jobs", type=int, default=None)
    run.add_argument("--force", action="store_true", help="Refit all annotated maps")
    summ = sub.add_parser("summary", help="Print per-cell summary of the current results")
    summ.add_argument("folder")
    rep = sub.add_parser("report", help="Write CSV, XLSX and HTML report of the current results")
    rep.add_argument("folder")
    args = parser.parse_args(argv)

    if args.command == "init":
        project = Project.create(args.folder)
        print(f"Created {project.root} with {len(project.settings['maps'])} maps")
        return
    project = Project.open(args.folder)
    if args.command == "report":
        import report
        out = report.export(project, progress=lambda d, t, n: print(f"[{d}/{t}] {n}", flush=True))
        print(f"Report: {out / 'report.html'}")
        return
    if args.command in ("process", "summary"):
        import pipeline
        if args.command == "process":
            pending, unannotated = pipeline.pending_maps(project)
            if unannotated:
                print(f"Not annotated, skipped: {len(unannotated)} maps")
            run = pipeline.process(project, jobs=args.jobs, force=args.force,
                                   progress=lambda done, total, name: print(f"[{done}/{total}] {name}", flush=True))
            print(f"Results: {run}")
            return
        summary = pipeline.cell_summary(project)
        summary = summary.loc[summary["primary"]]
        columns = ["condition", "map", "cell_id", "region", "model", "modulus_median_pa", "modulus_mean_pa",
                   "indentation_median_um", "indentation_mean_um", "r2_median", "pixels", "evaluated"]
        with pd.option_context("display.width", 200, "display.max_columns", 20, "display.max_colwidth", 45):
            print(summary[columns].round(2).to_string(index=False))
        return
    if args.command == "add-tip":
        tips = project.tips() + [Tip(args.name, args.radius, note=args.note,
                                     valid_from=args.valid_from, valid_to=args.valid_to)]
        project.set_tips(tips)
        project.save()
    elif args.command == "set-condition":
        matches = [f for f in project.settings["maps"] if args.map.lower() in f.lower()]
        if len(matches) != 1:
            parser.error(f"{args.map!r} matched {len(matches)} maps, expected one")
        project.set_condition(matches[0], args.condition)
        project.save()
    elif args.command == "set-control":
        project.settings["control"] = args.condition
        project.save()
    maps = project.maps()
    tips = project.tip_assignment().set_index("file")
    maps["tip"] = maps["file"].map(tips["tip"])
    maps["problem"] = maps["file"].map(tips["problem"])
    maps["recalibrated"] = maps["file"].map(tips["recalibrated"])
    columns = ["file", "acquired", "condition", "control", "tip", "spring_n_m", "sensitivity_nm_v",
               "recalibrated", "setpoint_nn", "speed_approach_um_s", "acquired_fraction", "problem"]
    with pd.option_context("display.width", 200, "display.max_columns", 20, "display.max_colwidth", 60):
        print(maps[columns].to_string(index=False))


if __name__ == "__main__":
    main()
