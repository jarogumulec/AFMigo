"""Fitting engine of AFMigo; forces and lengths use nN and µm.

Hertz, Hertz with bottom-effect correction (Garcia 2018, Dimitriadis 2002), DMT
and JKR for spherical tips; contact detection (crossing, derivative, AtomicJ-like
grid), polynomial baseline of degree 0–3, soft_l1 or L2 loss, approach or
reversed retract. Developed from the research code of the authors' laboratory.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import afmformats as af
from matplotlib.path import Path as PolygonPath
from matplotlib.widgets import PolygonSelector
import numpy as np
from scipy.optimize import least_squares
from scipy.signal import savgol_filter


RADIUS_UM = 5.0
POISSON = 0.5


class CellPolygonSelector(PolygonSelector):
    """Avoid repeated Matplotlib modifier key events removing multiple vertices."""

    _pending_vertex_removed = False

    def _on_key_press(self, event):
        modifying = not self._selection_completed and bool(
            {"move_vertex", "move_all"} & self._state
        )
        if modifying and self._pending_vertex_removed:
            return
        if modifying:
            self._pending_vertex_removed = True
        super()._on_key_press(event)

    def _on_key_release(self, event):
        super()._on_key_release(event)
        if event.key in ("control", "shift"):
            self._pending_vertex_removed = False


SEGMENTS = {"approach": 0, "retract": 1}
# Both segments are fitted at the full recorded resolution (None = all points; a number
# downsamples by picking evenly spaced points, kept only for comparisons). Until 2026-11-23 the
# approach was downsampled to 400 and the retract to 1000 points.
SEGMENT_POINTS = {"approach": None, "retract": None}
# The retract unloads within a few hundred nm before the turnaround, so its contact lies at the
# very end of the reversed curve: no 95 % cap on the contact position.
SEGMENT_CONTACT_MAX_FRACTION = {"approach": 0.95, "retract": 1.0}

# Contact detection in physical units (µm of scanner travel), independent of the number of points.
# The values equal the former point-based settings at the typical spacing of the downsampled
# curves (16 nm; 12.5 nm on 2021 and 20 nm on 2026 data); the raw spacing is about 1 nm.
DERIVATIVE_WINDOW_UM = 0.6     # Savitzky-Golay window for the force slope (former 41 points)
SLOPE_RUN_UM = 0.08            # slope must stay above threshold over this travel (former 5 points)
SLOPE_MIN_NN_PER_UM = 0.03     # lower bound of the slope threshold (former 0.0005 nN per point)
CROSSING_SMOOTH_UM = 0.18      # smoothing of the baseline-corrected force for crossing (former 11 points)
END_GUARD_UM = 0.06            # travel at the end of the branch not used as contact (former 4 points)
MIN_CONTACT_UM = 0.2           # minimum travel after the contact that enters the fit (former 12 points)
# The retract unloads within a few hundred nm: 0.1 µm equals the former 12 of 1000 points.
SEGMENT_MIN_CONTACT_UM = {"approach": MIN_CONTACT_UM, "retract": 0.1}


def points_for(x, length_um, minimum=3, odd=False):
    """Number of points covering ``length_um`` of travel on the sampling of ``x`` (µm)."""
    spacing = (np.max(x) - np.min(x)) / max(len(x) - 1, 1)
    count = max(minimum, int(round(length_um / spacing)) if spacing > 0 else minimum)
    count = min(count, len(x) if not odd or len(x) % 2 else len(x) - 1)
    if odd and count % 2 == 0:
        count -= 1
    return count


def curve_arrays(curve, limit=None, segment="approach"):
    """Force (nN) and measured height (µm) of one segment at full resolution (``limit``: downsample).

    The retract is reversed in time, so that it runs from the free cantilever
    towards the maximum force like the approach and passes the same fit.
    """
    selected = np.asarray(curve["segment"]) == SEGMENTS[segment]
    z = np.asarray(curve["height (measured)"])[selected] * 1e6
    force = np.asarray(curve["force"])[selected] * 1e9
    if segment == "retract":
        z, force = z[::-1], force[::-1]
    if len(z) < 40 or not np.isfinite(z).all() or not np.isfinite(force).all():
        raise ValueError(f"Invalid or too short {segment} curve")
    if limit is None or limit >= len(z):
        return z, force
    indices = np.linspace(0, len(z) - 1, limit, dtype=int)
    return z[indices], force[indices]


def _baseline(t, force, end, degree=2):
    baseline = np.polyfit(t[:end], force[:end], degree)
    residual = force[:end] - np.polyval(baseline, t[:end])
    noise = 1.4826 * np.median(np.abs(residual - np.median(residual)))
    return baseline, noise


def initial_contact(z, force, method="crossing", baseline_degree=2):
    """Estimate a contact candidate.

    ``derivative``: first sustained increase of the smoothed force slope.
    ``crossing`` (default): starts from ``derivative``, then takes the last point
    where the smoothed baseline-corrected force is still inside the baseline
    noise band (3 sigma). Transient spikes return to the band and are skipped.
    The crossing lies slightly after the true contact; the fit refines it.
    Window lengths are given in µm of travel (constants above), so the result
    does not depend on the number of points of the curve.
    """
    x = z[0] - z
    if x[-1] <= 0:
        raise ValueError("Unexpected approach height direction")
    t = x / np.max(x)
    n = max(15, len(x) // 5)
    spacing = np.max(x) / max(len(x) - 1, 1)
    window = points_for(x, DERIVATIVE_WINDOW_UM, minimum=5, odd=True)
    derivative = savgol_filter(force, window, 2, deriv=1, delta=spacing)  # nN/µm
    slope = np.median(derivative[:n])
    slope_noise = 1.4826 * np.median(np.abs(derivative[:n] - slope))
    above = derivative > slope + max(4 * slope_noise, SLOPE_MIN_NN_PER_UM)
    length = points_for(x, SLOPE_RUN_UM, minimum=3)
    run = np.convolve(above.astype(int), np.ones(length, dtype=int), mode="valid")
    candidates = np.flatnonzero((run == length) & (np.arange(len(run)) >= n))
    if not len(candidates):
        raise ValueError("No sustained force slope increase above baseline noise")
    contact = int(candidates[0])
    baseline, noise = _baseline(t, force, max(n, int(contact * 0.8)), baseline_degree)
    if method == "derivative":
        return contact, baseline, noise
    if method != "crossing":
        raise ValueError(f"Unknown contact method: {method}")
    smooth_window = min(points_for(x, CROSSING_SMOOTH_UM, minimum=3, odd=True), window)
    guard = points_for(x, END_GUARD_UM, minimum=4)
    for _ in range(2):
        residual = savgol_filter(force - np.polyval(baseline, t), smooth_window, 1)
        inside = np.flatnonzero(residual[:len(x) - guard] <= 3 * max(noise, 1e-6))
        crossing = int(inside[-1]) + 1 if len(inside) else contact
        if crossing < n:
            break
        contact = crossing
        baseline, noise = _baseline(t, force, max(n, int(contact * 0.8)), baseline_degree)
    return contact, baseline, noise


def bec_garcia(chi):
    """Bottom-effect correction, sphere/paraboloid on a bonded layer, nu = 0.5.

    Garcia & Garcia 2018, doi:10.1016/j.bpj.2018.05.012; FEM-validated for
    chi <= 0.4 by Dal Fabbro et al., doi:10.48550/arXiv.2406.17157.
    """
    return 1 + 1.133 * chi + 1.497 * chi**2 + 1.469 * chi**3 + 0.755 * chi**4


def bec_dimitriadis(chi):
    """Bottom-effect correction of Dimitriadis et al. 2002, sphere on a bonded layer, nu = 0.5.

    doi:10.1016/S0006-3495(02)75620-8. The chi**4 coefficient is -0.0975: the
    published +0.0975 is a sign error (Garcia & Garcia 2018; Dal Fabbro et al.).
    Offered for comparison; Dal Fabbro et al. found Garcia more accurate.
    """
    return 1 + 1.133 * chi + 1.283 * chi**2 + 0.769 * chi**3 - 0.0975 * chi**4


BEC_MODELS = {"Hertz_BEC": bec_garcia, "Hertz_BEC_Dimitriadis": bec_dimitriadis}


def contact_force(indentation, coefficient, adhesion, radius_um, poisson, model, height_um=None):
    """Return contact force in nN for indentation in µm."""
    if model == "Hertz":
        return coefficient * indentation ** 1.5
    if model in BEC_MODELS:
        chi = np.sqrt(radius_um * indentation) / np.maximum(height_um, 0.05)
        return coefficient * indentation ** 1.5 * BEC_MODELS[model](chi)
    if model == "DMT":
        return coefficient * indentation ** 1.5 - adhesion
    if model != "JKR":
        raise ValueError(f"Unknown model: {model}")
    if coefficient <= 0 or adhesion <= 1e-14:
        return coefficient * indentation ** 1.5
    effective_modulus = coefficient / ((4 / 3) * np.sqrt(radius_um))
    work = 3 * adhesion / (4 * np.pi * radius_um)
    a0 = (2 * np.pi * work * radius_um**2 / effective_modulus) ** (1 / 3)
    v = indentation * radius_um / a0**2
    # For delta >= 0, the stable JKR branch has u = sqrt(a/a0) >= 1:
    # u**4 - u - v = 0. Start Newton iteration above the positive root.
    u = (1 + v) ** 0.25 + 1
    for _ in range(12):
        u -= (u**4 - u - v) / (4 * u**3 - 1)
    a = a0 * u**2
    return (4 * effective_modulus * a**3 / (3 * radius_um)
            - np.sqrt(8 * np.pi * work * effective_modulus * a**3))


MODELS = ("DMT", "JKR", "Hertz", "Hertz_BEC", "Hertz_BEC_Dimitriadis")
CONTACT_METHODS = ("crossing", "derivative", "grid")
LOSSES = ("soft_l1", "linear")
# 0 = constant offset and 1 = offset + tilt as in JPK DP (Baseline operation) and AtomicJ.
BASELINE_DEGREES = (0, 1, 2, 3)
MAX_INDENTATION_UM = None  # whole branch; limiting the depth gave no gain in tests on measured data
CHI_MAX = 0.4
# Contact search window around the candidate (µm before, µm after).
CONTACT_WINDOW_UM = (1.5, 0.3)


def _check_inputs(model, substrate_um, radius_um, poisson, spring_n_m, baseline_degree, loss, contact_method):
    if model not in MODELS:
        raise ValueError(f"Unknown model: {model}")
    if model in BEC_MODELS and (substrate_um is None or not np.isfinite(substrate_um)):
        raise ValueError(f"{model} requires the local substrate height")
    if not np.isfinite(radius_um) or radius_um <= 0 or not 0 <= poisson < 0.5 + 1e-12:
        raise ValueError("Invalid probe radius or Poisson ratio")
    if not np.isfinite(spring_n_m) or spring_n_m <= 0:
        raise ValueError("Invalid spring constant")
    if baseline_degree not in BASELINE_DEGREES:
        raise ValueError("Baseline degree must be 0, 1, 2 or 3")
    if loss not in LOSSES:
        raise ValueError(f"Unknown loss: {loss}")
    if contact_method not in CONTACT_METHODS:
        raise ValueError(f"Unknown contact method: {contact_method}")


def _summary(z, force, model, radius_um, poisson, substrate_um, coefficient, adhesion, contact_x,
             fitted_force, fitted_baseline, displacement, k, noise, baseline_coefs, flags, settings,
             contact_shift=np.nan):
    """Quality measures, flags and the result dictionary shared by all contact methods."""
    indentation = np.maximum(displacement, 0)
    in_contact = (displacement >= 0) & (np.arange(len(z)) < k)
    if in_contact.sum() < points_for(z, settings.get("min_contact_um", MIN_CONTACT_UM), minimum=12):
        raise ValueError("Insufficient contact points")
    residual = force - fitted_force
    sst = np.sum((force[in_contact] - force[in_contact].mean()) ** 2)
    r2 = 1 - np.sum(residual[in_contact] ** 2) / sst if sst > 0 else np.nan
    rmse_noise = np.sqrt(np.mean(residual[in_contact] ** 2)) / noise if noise > 0 else np.nan
    conversion = (4 / 3) * np.sqrt(radius_um) * 1e-3 / (1 - poisson ** 2)
    fit_depth = float(indentation[:k].max())
    contact_height = z[0] - contact_x
    sample_height = np.nan if substrate_um is None else float(contact_height - substrate_um)
    chi = (np.sqrt(radius_um * fit_depth) / sample_height
           if np.isfinite(sample_height) and sample_height > 0 else np.nan)
    if not np.isfinite(r2) or r2 < 0.7:
        flags.append("low_r2")
    if coefficient <= 1e-8:
        flags.append("zero_modulus")
    if np.isfinite(sample_height) and (sample_height <= 0 or chi > CHI_MAX):
        flags.append("chi_over_0.4")
    coefs = list(baseline_coefs) + [np.nan] * (4 - len(baseline_coefs))
    return {
        "young_pa": coefficient / conversion,
        "model": model,
        "radius_um": radius_um,
        **settings,
        "adhesion_nn": adhesion,
        "contact_height_um": contact_height,
        "contact_shift_um": float(contact_shift),
        "substrate_height_um": np.nan if substrate_um is None else float(substrate_um),
        "sample_height_um": sample_height,
        "chi_max": float(chi),
        "indentation_max_um": float(indentation.max()),
        "fit_depth_um": fit_depth,
        "r2_contact": float(r2),
        "rmse_over_noise": float(rmse_noise),
        "baseline_noise_nn": float(noise),
        "baseline_b0_nn": float(coefs[0]),
        "baseline_b1_nn": float(coefs[1]),
        "baseline_b2_nn": float(coefs[2]),
        "baseline_b3_nn": float(coefs[3]),
        "flags": ";".join(flags),
        "fit_end_index": k,
        "predicted_nn": fitted_force,
        "baseline_nn": fitted_baseline,
    }


def fit_curve(z, force, spring_n_m, radius_um=RADIUS_UM, poisson=POISSON, model="Hertz_BEC",
              max_indentation_um=MAX_INDENTATION_UM, substrate_um=None, contact_method="crossing",
              contact_window_um=CONTACT_WINDOW_UM, chi_limit=None, contact_max_fraction=0.95, min_contact_um=MIN_CONTACT_UM,
              baseline_degree=2, loss="soft_l1"):
    """Fit a polynomial baseline and a spherical contact model to one branch.

    Models: Hertz, Hertz_BEC (Hertz with Garcia bottom-effect correction; needs
    ``substrate_um``, the local substrate height in the same z coordinates),
    DMT (Hertz minus a fitted adhesive offset) and JKR.

    Contact methods: ``crossing`` (default) and ``derivative`` give a candidate
    that is refined together with baseline and modulus by least squares
    (``loss`` soft_l1 or linear = L2). ``grid`` follows AtomicJ's classical
    focused-grid estimator (see ``_fit_grid``).

    Only points up to ``max_indentation_um`` enter the fit (None = whole
    curve). With ``chi_limit`` (needs ``substrate_um``), the depth is also
    limited per pixel to (chi_limit * h)**2 / R. The cut is iterated because
    indentation and h depend on the fitted contact.
    """
    _check_inputs(model, substrate_um, radius_um, poisson, spring_n_m, baseline_degree, loss, contact_method)
    settings = {
        "max_indentation_limit_um": np.nan if max_indentation_um is None else max_indentation_um,
        "contact_method": contact_method,
        "chi_limit": np.nan if chi_limit is None else chi_limit,
        "baseline_degree": baseline_degree,
        "loss": loss,
        "min_contact_um": min_contact_um,
    }
    if contact_method == "grid":
        return _fit_grid(z, force, spring_n_m, radius_um, poisson, model, max_indentation_um,
                         substrate_um, chi_limit, baseline_degree, settings)
    contact, baseline, noise = initial_contact(z, force, contact_method, baseline_degree)
    x = z[0] - z
    t = x / np.max(x)
    if x[-1] <= 0 or contact >= len(x) - points_for(x, END_GUARD_UM, minimum=4):
        raise ValueError("Too few points after the contact candidate")
    x0 = float(x[contact])
    max_x = float(np.max(x))
    adhesive = model in ("DMT", "JKR")
    nb = baseline_degree + 1  # parameters: baseline b0..bd, contact, coefficient, [adhesion]
    powers = np.vstack([t ** i for i in range(nb)])

    def indentation_of(p):
        baseline_force = p[:nb] @ powers
        return x - p[nb] - (force - baseline_force) * 0.001 / spring_n_m, baseline_force

    def prediction(p, k=len(x)):
        displacement, baseline_force = indentation_of(p)
        displacement, baseline_force = displacement[:k], baseline_force[:k]
        height = None if substrate_um is None else z[0] - p[nb] - substrate_um
        return baseline_force + np.where(displacement >= 0, contact_force(
            np.maximum(displacement, 0), p[nb + 1], p[nb + 2] if adhesive else 0.0,
            radius_um, poisson, model, height), 0.0)

    # polyfit returns highest power first.
    p0 = list(baseline[::-1]) + [x0, 0.1, 0.01 if model == "JKR" else 0.0]
    before, after = contact_window_um
    lower = [-np.inf] * nb + [max(0.0, x0 - before), 0.0, 0.0]
    upper = [np.inf] * nb + [min(max_x * contact_max_fraction, x0 + after), np.inf, np.inf]
    if not adhesive:
        p0, lower, upper = p0[:nb + 2], lower[:nb + 2], upper[:nb + 2]
    if lower[nb] >= upper[nb]:
        raise ValueError("Contact candidate outside fit range")
    p0[nb] = np.clip(p0[nb], lower[nb] + 1e-9, upper[nb] - 1e-9)

    def cut(p):
        limit = np.inf if max_indentation_um is None else max_indentation_um
        if chi_limit is not None and substrate_um is not None:
            height = max(z[0] - p[nb] - substrate_um, 0.0)
            limit = min(limit, (chi_limit * height) ** 2 / radius_um)
        if not np.isfinite(limit):
            return len(x)
        displacement, _ = indentation_of(p)
        deep = np.flatnonzero(displacement > limit)
        return len(x) if not len(deep) else max(int(deep[0]), contact + points_for(x, min_contact_um, minimum=12))

    k = cut(np.asarray(p0, dtype=float))
    for _ in range(6):
        fitted = least_squares(
            lambda p: prediction(p, k) - force[:k],
            p0, bounds=(lower, upper), loss=loss,
            f_scale=max(noise * 2, 0.02), max_nfev=300,
        )
        if not fitted.success:
            raise ValueError(f"Fit failed: {fitted.message}")
        p0 = np.clip(fitted.x, np.asarray(lower) + 1e-12, np.asarray(upper) - 1e-12)
        new_k = cut(fitted.x)
        if new_k == k:
            break
        k = new_k
    p = fitted.x
    displacement, fitted_baseline = indentation_of(p)
    flags = []
    if contact <= len(z) * 0.22:
        flags.append("early_contact")
    if p[nb] >= upper[nb] - 0.01 or p[nb] <= lower[nb] + 0.01:
        flags.append("contact_at_search_bound")
    return _summary(z, force, model, radius_um, poisson, substrate_um, p[nb + 1],
                    p[nb + 2] if adhesive else 0.0, p[nb], prediction(p), fitted_baseline,
                    displacement, k, noise, p[:nb], flags, settings, contact_shift=p[nb] - x0)


def focused_grid_minimum(f, low, high):
    """Integer minimum of f on [low, high] by AtomicJ's focused grid search.

    Port of atomicJ.analysis.FocusedGridIntegerSearch: start with a step of
    max(4, L / log2 L), then repeatedly halve the step and narrow the interval
    to +-L/4 around the best point until the step is 1.
    """
    length = high - low
    space = max(4, int(np.floor(length / (np.log(length) / np.log(2))))) if length > 1 else 1
    cache = {}

    def value(i):
        if i not in cache:
            cache[i] = f(i)
        return cache[i]

    lo, hi = low, high
    while True:
        best = min(range(lo, hi, space), key=value) if hi > lo else lo
        if space <= 1:
            return best
        span = hi - lo
        lo, hi = max(lo, int(round(best - span / 4))), min(hi, int(round(best + span / 4)))
        space = max(1, int(round(space / 2)))


def _fit_grid(z, force, spring_n_m, radius_um, poisson, model, max_indentation_um, substrate_um,
              chi_limit, baseline_degree, settings):
    """AtomicJ-like fit: L2, contact index by focused grid search.

    For each trial contact index j the objective is the L2 residual of a
    polynomial baseline (``baseline_degree``) fitted before j plus the L2
    residual of the contact model fitted from j to the end of the branch, with
    force measured from the constant baseline level at the contact, as in
    AtomicJ (AtomicJ takes that level from its adhesion estimator; here the
    baseline polynomial at j is used). Trial indices span 7.5 % of the branch
    to five points before its end. Positive indentations only. This follows the
    AtomicJ source (ClassicalFlexibleEstimator, FocusedGridIntegerSearch,
    JKRLikeContact); equality of results with AtomicJ is not verified.
    """
    x = z[0] - z
    if x[-1] <= 0:
        raise ValueError("Unexpected approach height direction")
    t = x / np.max(x)
    n = len(x)
    adhesive = model in ("DMT", "JKR")
    low = max(int(np.ceil(0.075 * n)), baseline_degree + 2)
    high = n - 5
    if high - low < 4:
        raise ValueError("Branch too short for the grid contact search")

    def contact_fit(j):
        baseline = np.polyfit(t[:j], force[:j], baseline_degree)
        pre = force[:j] - np.polyval(baseline, t[:j])
        level = np.polyval(baseline, t[j])
        f = force[j:] - level
        delta = (x[j:] - x[j]) - f * 0.001 / spring_n_m
        if max_indentation_um is not None or chi_limit is not None:
            limit = np.inf if max_indentation_um is None else max_indentation_um
            if chi_limit is not None and substrate_um is not None:
                limit = min(limit, (chi_limit * max(z[j] - substrate_um, 0.0)) ** 2 / radius_um)
            keep = delta <= limit
            keep[:points_for(x, settings["min_contact_um"], minimum=12)] = True
            f, delta = f[keep], delta[keep]
        positive = np.maximum(delta, 0)
        height = None if substrate_um is None else z[j] - substrate_um
        shape = contact_force(positive, 1.0, 0.0, radius_um, poisson,
                              model if model in BEC_MODELS else "Hertz", height)
        if model == "Hertz" or model in BEC_MODELS:
            denom = np.dot(shape, shape)
            coef, adhesion = (max(np.dot(shape, f) / denom, 0.0) if denom > 0 else 0.0), 0.0
        elif model == "DMT":
            design = np.column_stack([shape, -np.ones_like(shape)])
            coef, adhesion = np.linalg.lstsq(design, f, rcond=None)[0]
            if adhesion < 0 or coef < 0:
                denom = np.dot(shape, shape)
                coef, adhesion = (max(np.dot(shape, f) / denom, 0.0) if denom > 0 else 0.0), 0.0
        else:
            denom = np.dot(shape, shape)
            start = max(np.dot(shape, f) / denom, 1e-6) if denom > 0 else 0.1
            jkr = least_squares(lambda q: contact_force(positive, q[0], q[1], radius_um, poisson, "JKR") - f,
                                [start, 0.01], bounds=([0, 0], [np.inf, np.inf]), max_nfev=200)
            coef, adhesion = jkr.x
        post = f - contact_force(positive, coef, adhesion, radius_um, poisson, model, height)
        return np.sum(pre ** 2) + np.sum(post ** 2), baseline, level, coef, adhesion, len(f)

    j = focused_grid_minimum(lambda i: contact_fit(i)[0], low, high)
    _, baseline, level, coef, adhesion, used = contact_fit(j)
    pre = force[:j] - np.polyval(baseline, t[:j])
    noise = 1.4826 * np.median(np.abs(pre - np.median(pre)))
    fitted_baseline = np.where(np.arange(n) < j, np.polyval(baseline, t), level)
    displacement = (x - x[j]) - (force - fitted_baseline) * 0.001 / spring_n_m
    displacement[:j] = np.minimum(displacement[:j], -1e-12)
    height = None if substrate_um is None else z[j] - substrate_um
    fitted = fitted_baseline + np.where(displacement >= 0, contact_force(
        np.maximum(displacement, 0), coef, adhesion, radius_um, poisson, model, height), 0.0)
    flags = []
    if j <= low + 1 or j >= high - 1:
        flags.append("contact_at_search_bound")
    return _summary(z, force, model, radius_um, poisson, substrate_um, coef,
                    adhesion if adhesive else 0.0, x[j], fitted, fitted_baseline, displacement,
                    j + used, noise, baseline[::-1], flags, settings)


def map_info(group):
    md = group[0].metadata
    return {
        "nx": int(md["grid shape x"]),
        "ny": int(md["grid shape y"]),
        "size_x_um": float(md["grid size x"]) * 1e6,
        "size_y_um": float(md["grid size y"]) * 1e6,
        "spring_n_m": float(md["spring constant"]),
        "sensitivity_nm_v": float(md["sensitivity"]) * 1e9,
    }


def pixel_center(x, y, info):
    return ((x + 0.5) * info["size_x_um"] / info["nx"],
            (y + 0.5) * info["size_y_um"] / info["ny"])


def preview(group, info):
    height = np.full((info["ny"], info["nx"]), np.nan)
    acquired = np.zeros_like(height, dtype=bool)
    for curve in group:
        md = curve.metadata
        x, y = int(md["grid index x"]), int(md["grid index y"])
        acquired[y, x] = True
        try:
            z, force = curve_arrays(curve)
            height[y, x] = np.median(z[-max(3, len(z) // 50):])
        except ValueError:
            continue
    return height, acquired


def roi_path(path, roi_dir):
    return Path(roi_dir) / f"{Path(path).stem}.json"


def validate_roi(roi, path, info):
    if roi["source"] != path.name or roi["grid"] != info:
        raise ValueError(f"ROI metadata does not match {path.name}")
    ids = set()
    for cell in roi["cells"]:
        if not isinstance(cell["id"], int) or cell["id"] <= 0 or cell["id"] in ids:
            raise ValueError(f"Invalid or duplicate cell ID in {roi_path(path)}")
        ids.add(cell["id"])
        vertices = np.asarray(cell["vertices_um"], dtype=float)
        if vertices.ndim != 2 or vertices.shape[1] != 2 or len(vertices) < 3 or not np.isfinite(vertices).all():
            raise ValueError(f"Invalid polygon in {roi_path(path)}")


def labels_for(info, roi, return_overlap=False):
    labels = np.zeros((info["ny"], info["nx"]), dtype=int)
    yy, xx = np.indices(labels.shape)
    points = np.column_stack(((xx.ravel() + 0.5) * info["size_x_um"] / info["nx"],
                              (yy.ravel() + 0.5) * info["size_y_um"] / info["ny"]))
    cells = sorted(roi["cells"], key=lambda cell: cell["id"])
    if not cells:
        return (labels, 0) if return_overlap else labels
    masks = np.stack([
        PolygonPath(cell["vertices_um"]).contains_points(points).reshape(labels.shape)
        for cell in cells
    ])
    counts = masks.sum(axis=0)
    seed = int.from_bytes(hashlib.sha256(roi.get("source", "").encode("utf-8")).digest()[:8], "big")
    scores = np.random.default_rng(seed).random(masks.shape)
    scores[~masks] = -1
    ids = np.asarray([int(cell["id"]) for cell in cells])
    labels[counts > 0] = ids[np.argmax(scores, axis=0)[counts > 0]]
    overlap = int(np.count_nonzero(counts > 1))
    return (labels, overlap) if return_overlap else labels


def excluded_ids(cells) -> set[int]:
    """IDs of ROI polygons marked ``"exclude": true``: objects drawn so that they do not count as
    background (substrate plane), but not analysed (debris, small cell parts at the map border)."""
    return {int(cell["id"]) for cell in cells if cell.get("exclude")}


def snap_to_border(vertices, info, fraction=0.5):
    """Move vertices closer than ``fraction`` of a pixel to the map border onto the border
    (corners included); vertices outside the map are moved onto it."""
    width, height = info["size_x_um"], info["size_y_um"]
    tol_x, tol_y = fraction * width / info["nx"], fraction * height / info["ny"]
    snapped = []
    for x, y in vertices:
        x = 0.0 if x < tol_x else width if x > width - tol_x else float(x)
        y = 0.0 if y < tol_y else height if y > height - tol_y else float(y)
        snapped.append([x, y])
    return snapped


def display_vertices(vertices, info, inset_um=(0.0, 0.0)):
    """Vertices for drawing only: points on the map border are moved ``inset_um`` (x, y) inwards,
    so that an outline along the border is not hidden by the frame of the plot."""
    width, height = info["size_x_um"], info["size_y_um"]
    dx, dy = inset_um
    out = np.array(vertices, dtype=float)
    out[np.isclose(out[:, 0], 0.0), 0] = dx
    out[np.isclose(out[:, 0], width), 0] = width - dx
    out[np.isclose(out[:, 1], 0.0), 1] = dy
    out[np.isclose(out[:, 1], height), 1] = height - dy
    return out


def unique_cells(cells):
    seen = {}
    unique = []
    duplicates = []
    for cell in cells:
        vertices = tuple(tuple(vertex) for vertex in cell["vertices_um"])
        if vertices in seen:
            duplicates.append((cell["id"], seen[vertices]))
        else:
            seen[vertices] = cell["id"]
            unique.append(cell)
    return unique, duplicates


def polygon_centroid(vertices):
    vertices = np.asarray(vertices, dtype=float)
    following = np.roll(vertices, -1, axis=0)
    cross = vertices[:, 0] * following[:, 1] - following[:, 0] * vertices[:, 1]
    area = cross.sum()
    if abs(area) < 1e-12:
        raise ValueError("Cell polygon has zero area")
    return np.sum((vertices + following) * cross[:, None], axis=0) / (3 * area)


MIN_PLANE_PIXELS = 10  # fewer background pixels: horizontal plane, with a warning


def substrate_warning(n_background):
    """Text stored with every pixel of a map whose substrate plane is unreliable ('' if fine)."""
    if n_background >= MIN_PLANE_PIXELS:
        return ""
    if n_background == 0:
        return "no background pixels: substrate unknown, no local thickness and no Hertz_BEC"
    return (f"only {n_background} background pixels: horizontal substrate plane, "
            "local thickness and Hertz_BEC less reliable")


def substrate_plane(height, acquired, labels, info, tolerance_um=0.3):
    """Plane through the substrate from end-of-approach heights of background pixels.

    Background = acquired pixels outside all ROIs. On the rigid dish the
    indentation is negligible, so the end-of-approach height approximates the
    substrate surface. Background also contains unannotated cells and cell
    margins, always above the substrate. The plane therefore starts from the
    lowest 30 % of background heights and then keeps pixels at most
    ``tolerance_um`` above it. Returns the plane on the grid (µm), the number of
    pixels used and the residual MAD of those pixels (µm).

    With fewer than MIN_PLANE_PIXELS background pixels a tilted plane is not
    determined reliably: the plane is horizontal at the median of the lower
    half of the background heights (see ``substrate_warning``). Without any
    background pixel the plane is NaN, so the local thickness and Hertz_BEC are
    not available while the other models are still fitted.
    """
    yy, xx = np.indices(height.shape)
    px = (xx + 0.5) * info["size_x_um"] / info["nx"]
    py = (yy + 0.5) * info["size_y_um"] / info["ny"]
    use = acquired & (labels == 0) & np.isfinite(height)
    if use.sum() == 0:
        return np.full(height.shape, np.nan), 0, np.nan
    if use.sum() < MIN_PLANE_PIXELS:
        values = height[use]
        low = values[values <= np.median(values)]
        level = float(np.median(low))
        mad = 1.4826 * float(np.median(np.abs(low - level)))
        return np.full(height.shape, level), int(use.sum()), mad
    design = np.column_stack([np.ones(use.sum()), px[use], py[use]])
    values = height[use]
    keep = values <= np.quantile(values, 0.3)
    if keep.sum() < 10:
        keep = values <= np.sort(values)[9]
    for _ in range(10):
        coef, *_ = np.linalg.lstsq(design[keep], values[keep], rcond=None)
        residual = values - design @ coef
        new_keep = residual <= tolerance_um
        if new_keep.sum() < 10 or np.array_equal(new_keep, keep):
            break
        keep = new_keep
    mad = 1.4826 * np.median(np.abs(residual[keep] - np.median(residual[keep])))
    plane = coef[0] + coef[1] * px + coef[2] * py
    return plane, int(keep.sum()), float(mad)


def map_context(path, roi_dir, preview_data=None, group=None):
    source = roi_path(path, roi_dir)
    if not source.exists():
        raise FileNotFoundError(f"Annotate the map first: {source}")
    group = af.AFMGroup(str(path)) if group is None else group
    info = map_info(group)
    roi = json.loads(source.read_text(encoding="utf-8"))
    validate_roi(roi, path, info)
    if not roi["cells"]:
        raise ValueError(f"No cells annotated in {source}")
    cells, duplicates = unique_cells(roi["cells"])
    if duplicates:
        print(f"{path.name}: excluding exact duplicate ROI IDs "
              f"{', '.join(f'{duplicate}={original}' for duplicate, original in duplicates)}; "
              "original ROI file is unchanged")
    roi = {**roi, "cells": cells}
    excluded = excluded_ids(cells)
    if not [cell for cell in cells if int(cell["id"]) not in excluded]:
        raise ValueError(f"No cells to analyse in {source} (only excluded objects)")
    labels, overlap = labels_for(info, roi, return_overlap=True)
    if overlap:
        print(f"{path.name}: randomly assigned {overlap} overlapping ROI pixels (reproducible seed)")
    for cell in roi["cells"]:
        if int(cell["id"]) not in excluded and not np.any(labels == cell["id"]):
            raise ValueError(f"Cell {cell['id']} contains no pixel centres")
    height, acquired = preview(group, info) if preview_data is None else preview_data
    plane, n_background, plane_mad = substrate_plane(height, acquired, labels, info)
    return {"group": group, "info": info, "labels": labels, "overlap": overlap,
            "duplicates": duplicates, "plane": plane, "n_background": n_background, "excluded_ids": excluded,
            "plane_mad_um": plane_mad, "height": height, "acquired": acquired}


def fit_map(path, roi_dir, radius_um=RADIUS_UM, models=MODELS, segment="approach", condition_name="",
            context=None, **fit_options):
    """Fit all annotated pixels of one map; returns {model: list of row dicts}.

    ``condition_name`` is stored in each row (the project supplies it).
    ``context`` is the result of ``map_context`` when the caller has it already.
    ``fit_options`` are passed to ``fit_curve`` (max_indentation_um,
    contact_method, contact_window_um, chi_limit, baseline_degree, loss)."""
    context = map_context(path, roi_dir) if context is None else context
    group, info, labels = context["group"], context["info"], context["labels"]
    rows = {model: [] for model in models}
    for index, curve in enumerate(group):
        md = curve.metadata
        x, y = int(md["grid index x"]), int(md["grid index y"])
        cell = int(labels[y, x])
        if not cell or cell in context["excluded_ids"]:
            continue
        px, py = pixel_center(x, y, info)
        common = {
            "map": path.name, "condition": condition_name, "cell_id": cell,
            "pixel": index, "grid_x": x, "grid_y": y, "x_um": px, "y_um": py,
            "spring_n_m": info["spring_n_m"], "sensitivity_nm_v": info["sensitivity_nm_v"],
            "map_acquired_fraction": len(group) / (info["nx"] * info["ny"]),
            "radius_um": radius_um, "overlapping_roi_pixels": context["overlap"],
            "substrate_background_px": context["n_background"],
            "substrate_plane_mad_um": context["plane_mad_um"],
            "substrate_warning": substrate_warning(context["n_background"]),
            "segment": segment, "young_pa": np.nan, "flags": "",
            "duplicate_roi_ids_removed": ";".join(
                f"{duplicate}={original}" for duplicate, original in context["duplicates"]
            ),
        }
        try:
            z, force = curve_arrays(curve, limit=SEGMENT_POINTS[segment], segment=segment)
        except ValueError as exc:
            for model in models:
                rows[model].append({**common, "model": model, "error": str(exc)})
            continue
        for model in models:
            row = {**common, "model": model}
            try:
                options = {"contact_max_fraction": SEGMENT_CONTACT_MAX_FRACTION[segment],
                           "min_contact_um": SEGMENT_MIN_CONTACT_UM[segment], **fit_options}
                result = fit_curve(z, force, info["spring_n_m"], radius_um=radius_um, model=model,
                                   substrate_um=float(context["plane"][y, x]), **options)
                row.update({k: v for k, v in result.items() if not isinstance(v, np.ndarray)})
                row["error"] = ""
            except ValueError as exc:
                row["error"] = str(exc)
            rows[model].append(row)
    return rows
