# Validation

## JPK Data Processing and AtomicJ (example map)

`compare_jpk_atomicj.py` fits the example map (`example_data/`, 64 ROI pixels
with a good fit in two cells) with AFMigo and compares the moduli per pixel with
exports of JPK Data Processing 8.1 and AtomicJ 2.4 made by an operator on the
same curves. Model Hertz (paraboloid), R = 2.865 µm, ν = 0.5, no substrate
correction in any program.

![AFMigo against JPK DP and AtomicJ](jpk_atomicj_example.png)

| Reference | AFMigo settings | Median ratio reference / AFMigo | Pixels within ±10 % |
|---|---|---|---|
| JPK DP (line over 40–100 % of the curve subtracted, L2) | the same baseline treatment | 1.000 | 100 % |
| JPK DP | recommended (quadratic baseline fitted with contact and modulus, soft_l1) | 0.95 | 81 % |
| AtomicJ (classical focused grid, L2, baseline degree 2) | grid contact, L2, baseline degree 2 | 0.96 | 70 % |

With the same baseline treatment AFMigo reproduces JPK DP; the contact model and
the fit are therefore the same. The recommended settings differ from JPK DP in
the baseline: a quadratic baseline fitted together with the contact can take up
a slow force rise before the steep part, which JPK's fixed line leaves as
indentation (contact earlier, deeper indentation, lower modulus). Which
treatment is closer to the true modulus cannot be decided from these curves;
see the manual, Mathematics › Contact point. The AtomicJ grid search is
reimplemented from its description and source; differences of single pixels
come from a different choice of the contact index.

Reference files (`reference/`): pixel index and modulus only, reduced from the
program exports. Unit of a point: pixel (curve) of one map; this is a
comparison of programs, not a biological result.

Reproduce:

```
uv run python example_data/get_example_data.py
uv run python validation/compare_jpk_atomicj.py
```

## Finite-element simulations

Fits of synthetic curves from finite-element simulations with a known modulus
are being prepared with a collaborator and will be added when published.
