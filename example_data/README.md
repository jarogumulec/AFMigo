# Example data

One JPK force map with two annotated cells, used by the tests and by the
comparison with JPK Data Processing and AtomicJ in `validation/`.

| Item | Value |
|---|---|
| File | `02_CTLR-data-2021.05.27-16.42.59.150.jpk-force-map` (55 MB, not in git) |
| SHA-256 | `84f0f04fe58cb14021d1d66a8b17ad27f7be88fd76d982b7ec5c3e69ad3e69be` |
| Sample | PC-3 cells, untreated control, live, 2021-05-27 |
| Instrument | JPK NanoWizard, force map 16 × 16 points, 70 × 70 µm |
| Probe | qp-BioT cantilever, calibrated k = 0.108 N/m, melamine sphere of diameter 5.73 µm (R = 2.865 µm) |
| ROI | `roi/02_CTLR-data-2021.05.27-16.42.59.150.json`: cell 1 flat (median local thickness about 2.5 µm), cell 2 tall (about 5 µm) |

Download the map (from the release `example-data` of this repository):

```
uv run python example_data/get_example_data.py
```

The map is placed in this folder; the tests then use it, otherwise they skip
the parts that need measured data.
