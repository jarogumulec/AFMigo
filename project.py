"""Project layer for one measurement day: settings, maps, conditions and tips.

A project lives in ``<day folder>/afm_project/`` next to the raw JPK maps; all
paths inside are relative, so the whole day folder can be copied between a
local disk and the network drive. Layout::

    <day>/                       raw *.jpk-force-map, never modified
    <day>/afm_project/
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
CODE_VERSION = "0.1.0"
CONTROL_NAMES = ("dmso", "ctrl", "ctlr", "control", "kontrola", "untreated")
MODELS = ("DMT", "JKR", "Hertz", "Hertz_BEC")

DEFAULT_SETTINGS = {
    "schema_version": SCHEMA_VERSION,
    "raw_dir": "..",
    "tips": [],
    "maps": {},
    "control": None,
    "fit": {
        "segment": "approach",
        "models": list(MODELS),
        "contact_method": "crossing",
        "contact_window_um": [1.5, 0.3],
        "baseline_degree": 2,
        "loss": "soft_l1",
        "max_indentation_um": None,
        "chi_limit": None,
    },
    "evaluation": {
        "area": "thick_zone",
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

    def covers(self, when: datetime) -> bool:
        start, end = _parse_time(self.valid_from), _parse_time(self.valid_to)
        return (start is None or when >= start) and (end is None or when < end)


def _parse_time(value):
    return None if value in (None, "") else datetime.fromisoformat(value)


# --- settings file ---------------------------------------------------------------------------

def project_root(day_dir) -> Path:
    return Path(day_dir) / PROJECT_DIR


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
    """One measurement day. Construct with ``Project.create`` or ``Project.open``."""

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
    def create(cls, day_dir, jobs=None):
        day_dir = Path(day_dir)
        if not any(day_dir.glob("*.jpk-force-map")):
            raise FileNotFoundError(f"No JPK force maps in {day_dir}")
        root = project_root(day_dir)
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
        """Open from the day folder or from the afm_project folder."""
        path = Path(path)
        root = path if (path / SETTINGS_FILE).exists() else project_root(path)
        settings_path = root / SETTINGS_FILE
        if not settings_path.exists():
            raise FileNotFoundError(f"No project in {path}")
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        if settings.get("schema_version", 0) > SCHEMA_VERSION:
            raise ValueError(f"Project was written by a newer version (schema {settings['schema_version']})")
        return cls(root, _merge_defaults(settings))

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
        if fit["baseline_degree"] not in (2, 3):
            raise ValueError("Baseline degree must be 2 or 3")
        if fit["loss"] not in ("soft_l1", "linear"):
            raise ValueError("Loss must be soft_l1 or linear (L2)")
        if fit["contact_method"] not in ("crossing", "derivative", "grid"):
            raise ValueError(f"Unknown contact method: {fit['contact_method']}")
        evaluation = self.settings["evaluation"]
        if evaluation["area"] not in ("whole_cell", "thick_zone"):
            raise ValueError("Area must be whole_cell or thick_zone")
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
        """Read metadata of all maps in the day folder (parallel) and store maps.csv."""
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
        tune before each measurement also updates the calibration).
        """
        maps = self.maps().sort_values("acquired")
        tips = self.tips()
        rows = []
        previous = None
        for item in maps.itertuples():
            matching = [tip for tip in tips if tip.covers(item.acquired.to_pydatetime())]
            calibration = (round(item.spring_n_m, 4), round(item.sensitivity_nm_v, 3))
            rows.append({
                "file": item.file, "acquired": item.acquired,
                "tip": matching[0].name if len(matching) == 1 else None,
                "radius_um": matching[0].radius_um if len(matching) == 1 else None,
                "spring_n_m": item.spring_n_m, "sensitivity_nm_v": item.sensitivity_nm_v,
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


def propose_conditions(files) -> dict:
    """Condition per map from the file name: the part before '-data-' without the
    prefix shared by all maps (typically the cell line), e.g. PC3_DMSO-data-... -> DMSO."""
    stems = [re.split(r"-data-", Path(f).name, maxsplit=1)[0] for f in files]
    prefix = os.path.commonprefix(stems)
    prefix = prefix[:prefix.rfind("_") + 1] if "_" in prefix else ""
    names = {}
    for file, stem in zip(files, stems):
        name = stem[len(prefix):] if len(stems) > 1 else stem
        names[Path(file).name] = name.strip("_- ") or stem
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
    return base / "afm-elasticity"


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


# --- CLI -------------------------------------------------------------------------------------

def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="AFM elasticity project for one measurement day")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="Create afm_project/ in a day folder and scan maps")
    init.add_argument("day")
    info = sub.add_parser("info", help="Show maps, conditions and tip assignment")
    info.add_argument("day")
    tip = sub.add_parser("add-tip", help="Add a tip to the project")
    tip.add_argument("day")
    tip.add_argument("--name", required=True)
    tip.add_argument("--radius", type=float, required=True, help="Sphere radius (µm)")
    tip.add_argument("--note", default="")
    tip.add_argument("--from", dest="valid_from", help="ISO datetime, e.g. 2026-11-03T12:00")
    tip.add_argument("--to", dest="valid_to")
    cond = sub.add_parser("set-condition", help="Assign a map (file name substring) to a condition")
    cond.add_argument("day")
    cond.add_argument("map")
    cond.add_argument("condition")
    ctrl = sub.add_parser("set-control", help="Mark a condition as control")
    ctrl.add_argument("day")
    ctrl.add_argument("condition")
    run = sub.add_parser("process", help="Fit annotated maps (only missing or changed ROI)")
    run.add_argument("day")
    run.add_argument("--jobs", type=int, default=None)
    run.add_argument("--force", action="store_true", help="Refit all annotated maps")
    summ = sub.add_parser("summary", help="Print per-cell summary of the current results")
    summ.add_argument("day")
    rep = sub.add_parser("report", help="Write CSV, XLSX and HTML report of the current results")
    rep.add_argument("day")
    args = parser.parse_args(argv)

    if args.command == "init":
        project = Project.create(args.day)
        print(f"Created {project.root} with {len(project.settings['maps'])} maps")
        return
    project = Project.open(args.day)
    if args.command == "report":
        import day_report
        out = day_report.export(project, progress=lambda d, t, n: print(f"[{d}/{t}] {n}", flush=True))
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
        columns = ["condition", "map", "cell_id", "model", "pixels", "modulus_median_pa", "modulus_mean_pa",
                   "modulus_sd_pa", "indentation_median_um", "setpoint_nn", "evaluated"]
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
