# Test Images

Reference camera photos used for calibration and image-processing development.

Images in this directory were captured either at full sensor resolution (`3040 × 4032` W×H after rotation) or using the calibrated sensor crop (`3040 × 3040`) centered on the imaging circle (the inner circle of the ring LEDs). Illumination is provided either by the **ring LEDs** at the imaging plane or the **top lights** illuminating from above. All photos use the existing calibrated camera gain and white-balance settings.

## File Naming Convention

Each image file is named by its exposure duration in microseconds (`<exposure_us>.jpeg`):

- `12500.jpeg` — 12.5 ms
- `25000.jpeg` — 25 ms
- `50000.jpeg` — 50 ms
- `100000.jpeg` — 100 ms
- `200000.jpeg` — 200 ms

## Folders

| Folder | Resolution (W×H) | Illumination | Subject / Description | Exposures (µs) |
| --- | --- | --- | --- | --- |
| `uncropped_ring/` | `3040 × 4032` | Ring LEDs | Full sensor capture of the empty dark stage without diffuser (individual LED hotspots visible along the ring perimeter). | `12500`, `25000`, `50000`, `100000`, `200000` |
| `uncropped_ring_diffuser/` | `3040 × 4032` | Ring LEDs | Full sensor capture of the empty dark stage with the diffuser ring installed (smooth, evenly lit inner ring). | `12500`, `25000`, `50000`, `100000`, `200000` |
| `cropped_top/` | `3040 × 3040` | Top lights | Calibrated sensor crop centered on the imaging circle, containing a tilted white square target card on the dark stage. | `12500`, `25000`, `50000`, `100000`, `200000` |
| `uncropped_settleplate/` | `3040 × 3040` | Ring LEDs | Calibrated sensor crop centered on the imaging circle (before software auto-cropping), showing a circular agar settleplate inside the diffused ring. | `25000`, `50000`, `100000`, `200000` |
| `cropped_settleplate/` | `2596 × 2596` | Ring LEDs | Ring-LED settleplate capture after circular masking and auto-cropping tightly around the plate. | `25000`, `50000`, `100000`, `200000` |
