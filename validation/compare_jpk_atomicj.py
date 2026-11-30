"""AFMigo against JPK Data Processing and AtomicJ on the example map, per pixel.

    uv run python example_data/get_example_data.py
    uv run python validation/compare_jpk_atomicj.py

Same curves, same model (Hertz, paraboloid; R = 2.865 µm, ν = 0.5), no
substrate correction. AFMigo is fitted three times: with JPK's baseline
treatment (line over the far 60 % of the height range subtracted, then a
constant baseline, L2), with the recommended settings (quadratic baseline
fitted together with contact and modulus, crossing contact, soft_l1) and with
the AtomicJ-like grid contact (quadratic baseline, L2). Only ROI pixels with a
good recommended fit enter. Output: ``validation/jpk_atomicj_example.png`` and
``validation/jpk_atomicj_example.csv`` (summary).
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.ticker import NullFormatter, ScalarFormatter  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import fitting  # noqa: E402

MAP = ROOT / "example_data" / "02_CTLR-data-2021.05.27-16.42.59.150.jpk-force-map"
ROI_DIR = ROOT / "example_data" / "roi"
RADIUS_UM = 2.865
VARIANTS = {
    "JPK baseline treatment": dict(contact_method="crossing", loss="linear", baseline_degree=0, tilt=0.6),
    "recommended": dict(contact_method="crossing", loss="soft_l1", baseline_degree=2),
    "grid (AtomicJ-like)": dict(contact_method="grid", loss="linear", baseline_degree=2),
}
PAIRS = [("JPK DP", "JPK baseline treatment"), ("JPK DP", "recommended"), ("AtomicJ", "grid (AtomicJ-like)")]
REFERENCES = {"JPK DP": HERE / "reference" / "jpk_dp_paraboloid_tilt40-100.csv",
              "AtomicJ": HERE / "reference" / "atomicj_paraboloid_focusedgrid_L2_b2.csv"}


def fit_all():
    context = fitting.map_context(MAP, ROI_DIR)
    group, info, labels = context["group"], context["info"], context["labels"]
    rows = []
    for index, curve in enumerate(group):
        x, y = int(curve.metadata["grid index x"]), int(curve.metadata["grid index y"])
        cell = int(labels[y, x])
        if not cell:
            continue
        z, force = fitting.curve_arrays(curve, segment="approach")
        for name, options in VARIANTS.items():
            options = dict(options)
            tilt = options.pop("tilt", None)
            f = force
            if tilt:
                far = z >= z.max() - tilt * (z.max() - z.min())
                f = force - np.polyval(np.polyfit(z[far], force[far], 1), z)
            row = {"pixel": index, "cell_id": cell, "variant": name, "young_pa": np.nan}
            try:
                fit = fitting.fit_curve(z, f, info["spring_n_m"], radius_um=RADIUS_UM, model="Hertz", **options)
                row.update(young_pa=fit["young_pa"], rmse_over_noise=fit["rmse_over_noise"], flags=fit["flags"])
            except ValueError as exc:
                row["error"] = str(exc)
            rows.append(row)
    return pd.DataFrame(rows)


def main():
    fits = fit_all()
    rec = fits[fits.variant == "recommended"]
    good = rec[rec.young_pa.gt(0) & rec.rmse_over_noise.le(3)
               & ~rec["flags"].fillna("").str.contains("contact_at_search_bound")][["pixel", "cell_id"]]
    fig, axes = plt.subplots(1, len(PAIRS), figsize=(5 * len(PAIRS), 4.6), constrained_layout=True)
    summary = []
    for ax, (reference, variant) in zip(axes, PAIRS):
        ref = pd.read_csv(REFERENCES[reference])
        q = fits[fits.variant == variant][["pixel", "young_pa"]].merge(ref, on="pixel", suffixes=("", "_ref"))
        q = q.merge(good, on="pixel")
        q = q[q.young_pa.gt(0) & q.young_pa_ref.gt(0)]
        ratio = q.young_pa_ref / q.young_pa
        cells = q.groupby("cell_id")[["young_pa", "young_pa_ref"]].median()
        summary.append({"reference": reference, "AFMigo": variant, "pixels": len(q),
                        "median ratio reference / AFMigo": ratio.median(),
                        "share within ±10 %": ratio.sub(1).abs().le(0.1).mean(),
                        **{f"cell {c}: reference / AFMigo (medians)": cells.loc[c, "young_pa_ref"] / cells.loc[c, "young_pa"]
                           for c in cells.index}})
        for k, (cell, part) in enumerate(q.groupby("cell_id")):
            ax.scatter(part.young_pa, part.young_pa_ref, s=16, color=plt.cm.viridis(0.25 + 0.5 * k), label=f"cell {cell}")
        lim = [q[["young_pa", "young_pa_ref"]].min().min() * 0.7, q[["young_pa", "young_pa_ref"]].max().max() * 1.4]
        ax.plot(lim, lim, color="black", lw=1)
        for factor in (0.9, 1.1):
            ax.plot(lim, [v * factor for v in lim], color="grey", lw=0.8, ls="--")
        ax.set(xscale="log", yscale="log", xlim=lim, ylim=lim, xlabel=f"AFMigo, {variant} (Pa)",
               ylabel=f"{reference} (Pa)", title=f"{reference} vs AFMigo ({variant})\nmedian ratio {ratio.median():.2f}, n = {len(q)} pixels")
        ax.title.set_fontsize(9)
        for axis in (ax.xaxis, ax.yaxis):
            axis.set_major_formatter(ScalarFormatter())
            axis.set_minor_formatter(NullFormatter())
        ax.legend(loc="upper left", fontsize=8)
    fig.suptitle("Example map 02_CTLR 2021-05-27 (Hertz, R = 2.865 µm); dashed: ±10 %", fontsize=10)
    fig.savefig(HERE / "jpk_atomicj_example.png", dpi=110)
    table = pd.DataFrame(summary)
    table.round(3).to_csv(HERE / "jpk_atomicj_example.csv", index=False)
    print(table.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
