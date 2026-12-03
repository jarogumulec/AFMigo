"""Exports (CSV, XLSX) and a self-contained HTML report for one data set."""

from __future__ import annotations

import base64
import html
import io
import json
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import colormaps  # noqa: E402
from matplotlib import patheffects  # noqa: E402
from matplotlib.colors import PowerNorm  # noqa: E402
from matplotlib.ticker import MaxNLocator  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import fitting  # noqa: E402
import pipeline  # noqa: E402
import project as pj  # noqa: E402

MARKERS = {"bad_fit": ("x", "black"), "nonsense": ("x", "red"), "manual": ("s", "blue")}


def condition_order(conditions, control):
    present = list(dict.fromkeys(conditions))
    return ([control] if control in present else []) + sorted(c for c in present if c != control)


def condition_colors(order):
    cmap = colormaps["viridis"]
    return {c: cmap(v) for c, v in zip(order, np.linspace(0.15, 0.85, max(len(order), 2)))}


def _png(fig) -> str:
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=100, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _map_figure(job):
    """Height map and primary-model modulus map of one map, ROI and exclusions drawn."""
    path, roi_dir, pixels, vmax, title = job
    import afmformats as af

    group = af.AFMGroup(str(path))
    info = fitting.map_info(group)
    roi = json.loads((Path(roi_dir) / f"{Path(path).stem}.json").read_text(encoding="utf-8"))
    fitting.validate_roi(roi, Path(path), info)
    cells = {int(c["id"]): c for c in fitting.unique_cells(roi["cells"])[0]}
    height, _ = fitting.preview(group, info)
    shape = (info["ny"], info["nx"])
    modulus = np.full(shape, np.nan)
    zone = np.zeros(shape)
    nucleus = np.zeros(shape)
    for row in pixels.itertuples():
        if row.exclusion == "":
            modulus[int(row.grid_y), int(row.grid_x)] = row.young_pa
        if row.evaluable:
            zone[int(row.grid_y), int(row.grid_x)] = 1
        if row.nucleus:
            nucleus[int(row.grid_y), int(row.grid_x)] = 1
    extent = [0, info["size_x_um"], 0, info["size_y_um"]]
    xs = (np.arange(info["nx"]) + 0.5) * info["size_x_um"] / info["nx"]
    ys = (np.arange(info["ny"]) + 0.5) * info["size_y_um"] / info["ny"]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.4), constrained_layout=True)
    panels = [(height, "End-of-approach height (µm)", "viridis", None),
              (modulus, "Modulus (Pa)", "afmhot", PowerNorm(0.5, vmin=0, vmax=vmax, clip=True))]
    for ax, (values, label, cmap, norm) in zip(axes, panels):
        ax.set_facecolor("#bcbcbc")
        image = ax.imshow(values, origin="lower", extent=extent, interpolation="nearest", cmap=cmap, norm=norm)
        colorbar = fig.colorbar(image, ax=ax, shrink=0.85, label=label)
        if norm is not None:
            colorbar.set_ticks([t for t in MaxNLocator(6).tick_values(0, vmax) if t <= vmax])
        for cell_id, cell in cells.items():
            box = ax.get_window_extent()
            point = ax.figure.dpi / 72  # 1 point: the outline just touches the inner edge of the frame
            inset = (point * info["size_x_um"] / max(box.width, 1), point * info["size_y_um"] / max(box.height, 1))
            vertices = fitting.display_vertices(cell["vertices_um"], info, inset)
            if cell.get("exclude"):  # excluded object: not analysed
                ax.plot(*np.vstack([vertices, vertices[0]]).T, color="#9e9e9e", lw=1, ls="--")
                continue
            ax.plot(*np.vstack([vertices, vertices[0]]).T, color="cyan", lw=1)
            ax.text(*vertices.mean(axis=0), str(cell_id), color="white", fontsize=12, fontweight="bold", ha="center",
                    va="center", path_effects=[patheffects.withStroke(linewidth=3, foreground="black")])
        if zone.min() < 0.5 < zone.max():
            ax.contour(xs, ys, zone, levels=[0.5], colors=["white"], linestyles="--", linewidths=1)
        if nucleus.max() > 0.5:
            ax.contour(xs, ys, nucleus, levels=[0.5], colors=["#00e5ff"], linestyles=":", linewidths=1.5)
        ax.set(xlabel="x (µm)", ylabel="y (µm)")
    for category, (marker, color) in MARKERS.items():
        chosen = pixels.loc[pixels["exclusion"] == category]
        style = {"facecolors": "none", "edgecolors": color} if marker == "s" else {"c": color}
        axes[1].scatter(chosen["x_um"], chosen["y_um"], marker=marker, s=25,
                        label=pipeline.EXCLUSION_LABELS[category], **style)
    handles, labels = axes[1].get_legend_handles_labels()
    if zone.min() < 0.5 < zone.max():
        handles.append(plt.Line2D([], [], color="white", ls="--", lw=1.5))
        labels.append("evaluable region (h ≥ h_min)")
    if nucleus.max() > 0.5:
        handles.append(plt.Line2D([], [], color="#00e5ff", ls=":", lw=1.5))
        labels.append("nucleus zone")
    axes[1].legend(handles, labels, loc="upper right", fontsize=7, framealpha=0.9, facecolor="#9a9a9a")
    fig.suptitle(title, fontsize=10)
    return Path(path).name, _png(fig)


def _boxplot(summary, order, colors, model):
    data = summary.loc[(summary["model"] == model) & summary["evaluated"] & summary["primary"]]
    fig, ax = plt.subplots(figsize=(1.6 + 1.3 * len(order), 4.2), constrained_layout=True)
    values = [data.loc[data["condition"] == c, "modulus_median_pa"].to_numpy() for c in order]
    box = ax.boxplot(values, positions=range(len(order)), widths=0.55, showfliers=False, patch_artist=True)
    for patch, condition in zip(box["boxes"], order):
        patch.set(facecolor=colors[condition], alpha=0.35)
    rng = np.random.default_rng(0)
    for i, (condition, vals) in enumerate(zip(order, values)):
        ax.scatter(i + rng.uniform(-0.12, 0.12, len(vals)), vals, color=colors[condition], s=22, zorder=3)
        ax.text(i, 0.02, f"n = {len(vals)}", transform=ax.get_xaxis_transform(), ha="center", fontsize=8)
    ax.set_xticks(range(len(order)), order)
    ax.set_yscale("log")
    ax.set_ylabel("Cell median modulus (Pa)")
    ax.set_title(f"{pj.model_label(model)}, {data['region'].iloc[0] if len(data) else ''}")
    return _png(fig)


def check_writable(out: Path, names=None):
    """Refuse early (before minutes of plotting) if a report file is locked, e.g. cells.xlsx open in Excel."""
    for name in names or REPORT_FILES:
        path = Path(out) / name
        if path.exists():
            try:
                with open(path, "r+b"):
                    pass
            except PermissionError:
                raise PermissionError(f"{path.name} is open in another program (e.g. Excel); close it and write the "
                                      f"report again ({path.parent})") from None


def export(project: pj.Project, jobs=None, progress=None) -> Path:
    """Write cells.csv, cells.xlsx, pixels.csv and report.html into report/<fit hash>/."""
    data = pipeline.load(project)
    summary = pipeline.cell_summary(project, data)
    maps = project.maps()
    tips = project.tip_assignment()
    fit, evaluation = project.settings["fit"], project.settings["evaluation"]
    out = project.report_dir / project.fit_hash()
    out.mkdir(parents=True, exist_ok=True)
    check_writable(out)
    pixel_columns = ["condition", "map", "cell_id", "pixel", "grid_x", "grid_y", "x_um", "y_um", "model",
                     "young_pa", "exclusion", "evaluable", "nucleus", "cytoplasm", "sample_height_um", "fit_depth_um",
                     "indentation_ratio", "deep_indentation",
                     "contact_height_um", "rmse_over_noise", "r2_contact", "flags", "error"]
    data[pixel_columns].to_csv(out / "pixels.csv", index=False)
    summary.to_csv(out / "cells.csv", index=False)
    settings = pd.DataFrame([{"section": s, "key": k, "value": json.dumps(v)}
                             for s in ("fit", "evaluation") for k, v in project.settings[s].items()])
    with pd.ExcelWriter(out / "cells.xlsx") as writer:
        summary.to_excel(writer, sheet_name="cells", index=False)
        maps.to_excel(writer, sheet_name="maps", index=False)
        tips.to_excel(writer, sheet_name="tips", index=False)
        settings.to_excel(writer, sheet_name="settings", index=False)

    primary = data["primary_model"].iloc[0]
    order = condition_order(maps["condition"], project.settings["control"])
    colors = condition_colors(order)
    boxplots = [_boxplot(summary, order, colors, model) for model in fit["models"]]
    reference = data.loc[data["model"] == primary]
    vmax = float(reference.loc[reference["exclusion"].eq(""), "young_pa"].quantile(0.98))
    jobs_list = []
    for item in maps.itertuples():
        pixels = reference.loc[reference["map"] == item.file]
        if pixels.empty:
            continue
        title = f"{item.condition} – {item.file} – {item.acquired:%H:%M} – setpoint {item.setpoint_nn:.2f} nN"
        jobs_list.append((str(project.raw_dir / item.file), str(project.roi_dir), pixels, vmax, title))
    figures = {}
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for done, (name, png) in enumerate(pool.map(_map_figure, jobs_list), start=1):
            figures[name] = png
            if progress:
                progress(done, len(jobs_list), name)

    condition_table = summary.loc[summary["evaluated"]].groupby(["model", "region", "condition"]).agg(
        cells=("modulus_median_pa", "size"), median_of_cell_medians_pa=("modulus_median_pa", "median"),
        q1_pa=("modulus_median_pa", lambda v: v.quantile(0.25)),
        q3_pa=("modulus_median_pa", lambda v: v.quantile(0.75))).round(1).reset_index()
    condition_table["region"] = pd.Categorical(condition_table["region"], categories=pj.REGIONS, ordered=True)
    condition_table = condition_table.sort_values(["model", "region", "condition"])
    unannotated = [f for f in project.settings["maps"] if not (project.roi_dir / f"{Path(f).stem}.json").exists()]

    def table(frame):
        return frame.to_html(index=False, border=0, classes="t", float_format=lambda v: f"{v:.3g}")

    def kv(d):
        return "".join(f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(json.dumps(v))}</td></tr>"
                       for k, v in d.items())

    dataset = project.root.parent.name
    body = [
        f"<h1>AFMigo – {html.escape(dataset)}</h1>",
        f"<p>Generated {datetime.now():%Y-%m-%d %H:%M}, code {html.escape(pipeline.code_version())}, "
        f"results {project.fit_hash()}, maps fitted by "
        f"{html.escape(', '.join(f'{v} ({n})' for v, n in pd.Series(pipeline.fitted_versions(project)).value_counts().items()) or '-')}. "
        f"Unit of a box-plot point: cell (median of its kept pixels). "
        f"Exclusions are decided on {primary} and apply to all models. Regions per cell: "
        f"{', '.join(pipeline.regions(evaluation))}; nucleus and cytoplasm split the "
        f"area ({evaluation['area']}). "
        f"Box plots use the area {evaluation['area']}; "
        f"cells with fewer than {evaluation['min_cell_pixels']} pixels in a region are not evaluated.</p>",
        "<h2>Settings</h2><table class='t'><tr><th colspan=2>fit</th></tr>" + kv(fit)
        + "<tr><th colspan=2>evaluation</th></tr>" + kv(evaluation) + "</table>",
        "<h2>Tips and maps</h2>" + table(tips[["file", "acquired", "tip", "radius_um", "spring_n_m",
                                               "nominal_k_n_m", "k_check", "sensitivity_nm_v", "recalibrated",
                                               "problem"]]),
        table(maps[["file", "condition", "control", "acquired", "setpoint_nn", "speed_approach_um_s",
                    "speed_retract_um_s", "size_x_um", "nx", "step_x_um", "acquired_fraction"]]),
        (f"<p>Not annotated ({len(unannotated)}): {html.escape(', '.join(unannotated))}</p>" if unannotated else ""),
        "<h2>Cells by condition</h2>" + "".join(f"<img src='data:image/png;base64,{b}'>" for b in boxplots),
        table(condition_table),
        "<h2>Cells</h2>" + table(summary[pipeline.CELL_COLUMNS]),
        "<h2>Maps</h2>" + "".join(f"<img src='data:image/png;base64,{figures[n]}'>" for n in figures),
    ]
    style = ("body{font-family:sans-serif;max-width:1400px;margin:auto;font-size:13px}"
             "table.t{border-collapse:collapse;margin:8px 0}table.t td,table.t th{padding:2px 8px;"
             "border-bottom:1px solid #ddd;text-align:right}img{margin:4px;max-width:100%}")
    (out / "report.html").write_text(f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(dataset)}"
                                     f"</title><style>{style}</style></head><body>{''.join(body)}</body></html>",
                                     encoding="utf-8")
    return out


REPORT_FILES = ("report.html", "cells.csv", "cells.xlsx", "pixels.csv")


def copy_report(out: Path, target: Path) -> list[Path]:
    """Copy a written report to ``target`` (any folder and name): name.html, name_cells.csv,
    name_cells.xlsx, name_pixels.csv. The report folder in afm_project stays unchanged."""
    import shutil

    out, target = Path(out), Path(target)
    stem = target.stem if target.suffix.lower() == ".html" else target.name
    written = []
    for name in REPORT_FILES:
        source = out / name
        if not source.exists():
            raise FileNotFoundError(f"{name} missing in {out}; write the report first")
        destination = target.parent / (f"{stem}.html" if name == "report.html" else f"{stem}_{name}")
        check_writable(destination.parent, [destination.name])
        shutil.copy2(source, destination)
        written.append(destination)
    return written
