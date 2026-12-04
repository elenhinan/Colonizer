# Colonizer Documentation

Colonizer is an automated settleplate registration, imaging, and colony-forming unit (CFU) counting system designed for GxP / GAMP5-aligned microbiology workflows.

## Architecture Overview

```mermaid
flowchart LR
    Browser["Operator Browser"] -->|HTTP/HTTPS :80| Nginx["colonizer-nginx\n(nginx:1.27-alpine)"]
    Nginx -->|/static/*| StaticVol[("static_files\nvolume")]
    Nginx -->|proxy :8000| Web["colonizer-webdaemon\n(Gunicorn + Flask + ONNX)"]
    Web -->|startup sync| StaticVol
    Web -->|sessions| Redis["colonizer-redis\n(redis:7-alpine)"]
    Web -->|SQLAlchemy| DB[("External MSSQL / PostgreSQL\nor local-db colonizer-postgres")]
    Web -->|CIFS mount /mnt/data| SMB[("Windows / SMB File Share")]
    Web -->|ZeroMQ TCP :3117 + Token| HW["hwlayer.server\n(Native on Raspberry Pi Host)"]
    HW --> Cam["Pi HQ Camera\n(picamera2)"]
    HW --> LED["NeoPixel LED Ring & Top\n(SPI)"]
```

## Guides

- **[Raspberry Pi + Docker Compose Installation](installation-rpi-docker.md)** — Setting up native `hwlayer` on the Raspberry Pi host, Docker Compose (`webdaemon`, `nginx`, `redis`, optional `postgres`), and HTTPS certificates.
- **[Hardware Assembly & 3D Printing](hardware-assembly.md)** — Template for BOM, 3D printed parts, wiring/SPI pinout, and mechanical assembly.
- **[Debug & Development Guide](debug-and-development.md)** — Running a local debug server with the `local-db` PostgreSQL profile, syncing read-only data from a production server, running tests, and cutting releases.
- **[User Guide](user-guide.md)** — Day-to-day operation (Register, Positive Control, Scan & CFU editing, List, Settleplate review, Camera, HiScore, PETRA LIMS integration) and Administrator Settings.

See also [../todo-documentation.md](../todo-documentation.md) for the planned screenshot checklist.
