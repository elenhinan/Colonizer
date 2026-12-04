# Hardware Assembly & 3D Printing Guide (Template)

> **Status:** Template — fill in exact part numbers, print settings, wiring diagrams, and assembly photos.

---

## 1. Bill of Materials (BOM)

### Electronics
| Component | Specification / Model | Qty | Notes |
| :--- | :--- | :---: | :--- |
| Raspberry Pi | _e.g. Raspberry Pi 4B / 5 (64-bit)_ | 1 | _RAM / power supply details_ |
| Camera Module | Raspberry Pi HQ Camera (`IMX477`) | 1 | _CSI ribbon cable length_ |
| Camera Lens | _e.g. 6mm / 16mm C/CS-mount lens_ | 1 | _Focus / aperture notes_ |
| Illumination (Ring LED) | _NeoPixel / WS2812B ring (count, size)_ | 1 | _Driven via SPI_ |
| Illumination (Top LED) | _NeoPixel / WS2812B strip/ring_ | 1 | _Optional / chained_ |
| Power Supply | _5V / XA USB-C or dedicated 5V PSU for LEDs_ | 1 | |
| 2D Barcode Scanner | _USB keyboard-wedge 2D DataMatrix scanner_ | 1 | _Connected to operator client PC_ |

### Mechanical & Fasteners
| Component | Specification | Qty | Notes |
| :--- | :--- | :---: | :--- |
| Screws / Brass Inserts | _e.g. M3 heat-set inserts, M3x8 bolts_ | _TBD_ | |
| Diffuser / Plate Stage | _Material, thickness_ | _TBD_ | |

---

## 2. 3D Printed Parts

Source STL / CAD files are located in `3dmodel/`.

| Part Name | File | Material | Layer Height | Infill | Supports | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| _Base / Plate Holder_ | `3dmodel/...` | _PLA / PETG (matte black?)_ | _0.2 mm_ | _20%_ | _No_ | |
| _Light Box Enclosure_ | `3dmodel/...` | | | | | |
| _Camera Mount_ | `3dmodel/...` | | | | | |
| _LED Diffuser_ | `3dmodel/...` | _White / translucent_ | | | | |

---

## 3. Wiring & Pinout

### Raspberry Pi GPIO / SPI Connections
| Signal | Raspberry Pi Pin | Target | Notes |
| :--- | :--- | :--- | :--- |
| SPI MOSI (`GPIO 10`) | Pin 19 | NeoPixel Data In (`DIN`) | _Confirm level shifter / resistor if used_ |
| 5V Power | _Pin 2 / 4 or external PSU_ | NeoPixel `5V` | |
| GND | _Pin 6 / common ground_ | NeoPixel `GND` | |

<!-- Add wiring diagram image: docs/images/hardware-wiring.png -->

---

## 4. Mechanical Assembly Steps

1. **Prepare printed parts:** _Install heat-set inserts, clean support material._
2. **Mount camera & lens:** _Attach Pi HQ Camera to top mount, connect CSI ribbon cable._
3. **Install LED illumination:** _Mount ring/top LEDs and route wiring to Raspberry Pi SPI header._
4. **Assemble enclosure:** _Fasten base, walls, diffuser, and top cover._
5. **Optical focus & alignment:** _Place a settleplate in the holder, focus the lens, and lock focus/aperture rings._

<!-- Add assembly photos: docs/images/17-hardware-lightbox.jpg -->

---

## 5. Initial Hardware Verification & Calibration

1. Follow [Raspberry Pi Installation](installation-rpi-docker.md) to enable SPI, install `hwlayer`, and start Docker Compose.
2. Verify the **Camera** icon in the Colonizer navbar turns green.
3. Open **Settings → Camera (`/calibrate`)** and run the calibration wizard using a **~5 × 5 cm piece of white copy paper** placed on the plate stage.
4. Recalibrate **yearly** or whenever image quality degrades.
