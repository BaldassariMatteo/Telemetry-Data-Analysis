# Telemetry Studio

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Qt6 / PySide6](https://img.shields.io/badge/UI-PySide6%20%2F%20Qt6-41CD52?logo=qt&logoColor=white)
![PyQtGraph](https://img.shields.io/badge/Plotting-PyQtGraph-00E5FF)
![Motorsport Telemetry](https://img.shields.io/badge/Domain-Real%20Motorsport%20Telemetry-B388FF)

**Telemetry Studio** is a standalone, all-in-one Desktop telemetry analysis suite designed for **real-world motorsport engineering** (trackside data acquisition, ECU logs, CAN bus captures, and GPS lap timers).

Instead of juggling separate vendor-specific tools for each data logger, Telemetry Studio ingests heterogeneous motorsport file formats through a **Universal Plugin Importer Architecture** and normalizes them into a high-performance in-memory canonical model for multi-lap comparison, continuous Delta-T analysis, automatic track segmentation, theoretical best lap calculation, and custom mathematical signal processing.

---

## Preview

### Multi-Lap Comparison, Automatic Track Segmentation & Theoretical Best Lap
![Driver Workspace & Automatic Sectors](docs/assets/driver_workspace.png)

### Interactive Corner / Sector Zoom & Map-to-Chart Synchronization
![Interactive Corner Zoom](docs/assets/sector_zoom_analysis.png)

### Custom Split Gate Placement on the Circuit Map
![Custom Map Sectors](docs/assets/custom_map_sectors.png)

---

## Key Features

### 1. Universal Multi-Format Telemetry Importer
Every file format is parsed into a unified `TelemetrySession` representation with automatic sensor taxonomy detection (`Speed`, `Throttle`, `Brake`, `RPM`, `Gear`, `Steer`, `Lat_G`, `Lon_G`, `Yaw_Rate`, 4-corner Suspension Potentiometers, Engine/Brake Temperatures, and GPS):

| Format | Extensions | Typical Hardware / Ecosystem | Implementation |
| :--- | :--- | :--- | :--- |
| **Smart CSV / TSV** | `.csv`, `.tsv`, `.txt` | **AiM Race Studio CSV**, **MoTeC CSV**, generic loggers | Auto-detects metadata headers, units row, `.`/`,` decimals, `;`/`,`/`\t` delimiters, and beacon markers |
| **Racelogic VBOX** | `.vbo` | Racelogic VBOX Video HD2 / VBOX 3i / LapTimer | Native parser for `[header]`, `[channel units]`, `[column names]`, `[data]`, and arc-minute GPS conversion |
| **MoTeC i2 Binary** | `.ld` (+ `.ldx`) | MoTeC C125 / C185 / M1 Series ECUs & Loggers | Pure-Python binary linked-list channel decoder (`int16`/`int32`/`float16`/`float32` + scaling) & `.ldx` XML lap beacons |
| **ASAM MDF / MDF4** | `.mf4`, `.mdf`, `.dat` | Bosch Motorsport, Vector, ETAS, automotive ECUs | Powered by `asammdf` |
| **Raw CAN Bus Logs** | `.blf`, `.asc` (+ `.dbc`) | Vector CANalyzer / CANoe, Peak PCAN, Kvaser | Decodes raw CAN frames into physical signals using a companion `.dbc` database (`python-can` + `cantools`) |
| **High-Speed Tabular** | `.parquet`, `.json`, `.xlsx` | Modern data pipelines, custom DAQ, spreadsheets | Zero-copy columnar ingestion via `Polars` & `fastexcel` |
| **AiM Binary Bridge** | `.xrk`, `.drk` | AiM EVO4S / EVO5 / MXS / MXG / Solo 2 DL | `ctypes` bridge ready for the official 64-bit AiM `MatLabXRK` SDK DLL (`plugins/dlls/`) |

### 2. Distance & Time Alignment + Continuous Delta-T
- **Spatial (`Distance [m]`) & Temporal (`Time [s]`) X-Axis**: Switch with a single click between integrated lap distance (essential for comparing braking points and apex speeds on identical pieces of tarmac) and elapsed lap time.
- **Automatic Lap Splitting**: Extracts laps from native logger beacons (`.ldx`, AiM markers), `Lap`/`Beacon` channels, or a sub-sample **Virtual GPS Start/Finish Gate** with automatic Out-Lap / In-Lap filtering.
- **Continuous Delta-T**: Live time-gain / time-loss trace against any user-selected Reference Lap (`REF`).

### 3. Bidirectional Interactive Circuit Map & G-G Friction Circle
- **GPS & Inertial Dead-Reckoning**: Projects GPS (`Lat`/`Lon`) into local flat-Earth ENU meters, or automatically reconstructs the closed circuit trajectory via **Inertial Dead-Reckoning** (`Speed + Yaw Rate / Lateral G` with loop-closure drift correction) when GPS is unavailable.
- **Heatmap Coloring**: Color the track by **Speed**, **Throttle / Brake**, or **Lateral G**.
- **Bidirectional Map ↔ Chart Cursor & Section Selection**:
  - **Double-Click on Any Chart**: Progressively zooms (~3.3x per double-click) all linked telemetry plots around the clicked point while highlighting the visible track arc on the Circuit Map (Right Double-Click resets back to full-lap view).
  - **Single Click on Track**: Snaps the shared crosshair across all strip charts, G-G diagram, and channel readouts to that exact track location.
  - **Click & Drag along a Corner/Section**: Highlights the selected track arc on the map, shades and auto-zooms the corresponding `[start .. end]` region across all telemetry plots, and computes live section metrics (`Length`, `Vmin`, `Vmax`, and per-lap section `ΔT`).
- **G-G Diagram (Friction Circle)**: Plots `Lateral G` vs `Longitudinal G` against `0.5g–2.0g` concentric grip rings with live cursor vector tracking.

### 4. Automatic Micro-Sectors (`Corners & Straights`) & Theoretical Best Lap
- **Physics-Based Track Segmentation**: Combines braking entry zones and adaptive lateral acceleration thresholds to segment any circuit into **Corners (`C1, C2...`)** and **Straights (`R1, R2...`)**, drawing perpendicular gate ticks and labels directly on the circuit map.
- **Interactive Custom Map Splits**: Toggle **`Piazza/Rimuovi Tagli su Mappa`** to click anywhere along the circuit and place or remove custom split gates (`S1, S2, S3...`).
- **Theoretical Best Lap (Optimal Lap)**: Calculates the best achievable lap time by summing the fastest valid split of every sector across the session, highlighting purple record splits and potential time gain. Clicking any sector header or cell in the split matrix immediately highlights and zooms that sector on both the map and telemetry charts.

### 5. Vectorized Math Channels & Digital Signal Filtering
- Built-in **Math Channel & Filter Builder** supporting safe AST-validated `NumPy`/`SciPy` expressions across all channels:
  - Functions: `sqrt(x)`, `abs(x)`, `sin(x)`, `cos(x)`, `tan(x)`, `atan2(y, x)`, `clip(x, min, max)`, `where(cond, a, b)`
  - Calculus & Filtering: `derivative(x)`, `integral(x)`, `moving_avg(x, N)`, and zero-phase 4th-order Butterworth low-pass filtering `lowpass(x, cutoff_hz)`
  - Motorsport Presets: `G_Combined`, `Damper_Vel_FL` / `Damper_Vel_FR`, `Front_Roll_mm`, `Pitch_Rake_mm`.

---

## System Architecture

```mermaid
flowchart LR
    subgraph Importers["Universal Importer Plugins"]
        CSV["Smart CSV / AiM CSV"]
        VBO["Racelogic VBOX (.vbo)"]
        LD["MoTeC Binary (.ld / .ldx)"]
        MDF["ASAM MDF4 (.mf4 / .mdf)"]
        CAN["CAN Bus (.blf / .asc + .dbc)"]
        TAB["Parquet / Excel / JSON"]
        XRK["AiM SDK DLL Bridge (.xrk)"]
    end

    subgraph Core["Core Telemetry Engine (NumPy / SciPy / Polars)"]
        REG["ImporterRegistry"]
        MOD["TelemetrySession (Canonical Model)"]
        LAP["Lap Splitter, GPS Gate & Delta-T"]
        SEC["Corner/Straight Sectors & Theoretical Best"]
        MATH["Math Channels & Butterworth Filters"]
    end

    subgraph UI["Desktop Workspace (PySide6 + PyQtGraph)"]
        MW["MainWindow (Dockable Panels)"]
        BRW["Lap Table & Channel Browser"]
        PLT["Synced Strip Charts & Section Highlight"]
        MAP["Interactive Track Map & Split Editor"]
        GG["G-G Friction Circle"]
        SD["Sector Split Matrix & Optimal Lap"]
    end

    CSV & VBO & LD & MDF & CAN & TAB & XRK --> REG
    REG --> MOD
    MOD --> LAP & SEC & MATH
    MATH --> MOD
    LAP & SEC --> PLT & MAP & SD
    MOD --> BRW & GG
    BRW & PLT & MAP & GG & SD --> MW
```

---

## Getting Started

### Prerequisites
- **Python 3.11+** (tested on Python 3.12)
- Windows, macOS, or Linux

### Installation

```bash
# 1. Clone the repository
git clone https://github.com/<your-username>/telemetry-studio.git
cd telemetry-studio

# 2. Create and activate a virtual environment
python -m venv .venv

# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

# 3. Install Telemetry Studio with development/test dependencies
pip install -e ".[dev]"
```

### Launching the Application

```bash
python -m telemetry_studio.main
```
*(On Windows, you can also double-click `Avvia Telemetry Studio.bat` once `.venv` is created).*

On startup, Telemetry Studio loads a built-in **5-lap GT3 physics simulation** (`100 Hz`) so you can explore every feature immediately. You can also click **"Genera File Campione"** in the toolbar to export ready-to-open `.csv` (AiM), `.vbo` (VBOX), `.ld`+`.ldx` (MoTeC binary), and `.parquet` files into `sample_data/`, or drag-and-drop any real telemetry file directly into the window.

### Enabling Native AiM `.xrk` / `.drk` Binary Decoding (Optional, Windows)
Due to vendor licensing, proprietary AiM SDK binaries are not distributed in this repository. To enable direct `.xrk` / `.drk` opening:
1. Obtain the 64-bit AiM XRK shared library (`MatLabXRK-2017-64-ReleaseU.dll`) from AiM's official software/SDK page.
2. Place the `.dll` inside `plugins/dlls/` (or set the `AIM_XRK_DLL_PATH` environment variable).
*(Alternatively, AiM Race Studio CSV exports are supported out of the box with full metadata and beacon parsing).*

---

## Running Automated Tests

```bash
pytest -v
```

The test suite (`tests/test_importers_and_core.py`) validates:
- Multi-lap splitting, cumulative distance integration, and continuous Delta-T accuracy.
- Round-trip export and re-import across `.csv` (AiM), `.vbo` (Racelogic VBOX), `.ld`/`.ldx` (MoTeC binary), `.parquet`, and `.mf4` (ASAM MDF4).
- Vectorized Math Channels, zero-phase Butterworth filtering, AST sandboxing, and GPS-less inertial dead-reckoning track reconstruction.
- Automatic Corner/Straight (`C`/`R`) segmentation, custom map split gates, exact lap-time additivity, and Theoretical Best Lap calculation.
- Headless Qt6 (`pytest-qt`) UI workflows, color consistency, and bidirectional map-to-chart cursor/section selection.

---

## Project Structure

```text
telemetry-studio/
├── pyproject.toml                  # Package metadata & dependencies
├── README.md                       # Project documentation
├── docs/assets/                    # UI screenshots
├── src/telemetry_studio/
│   ├── main.py                     # Application entry point
│   ├── core/
│   │   ├── models.py               # Canonical Channel, Lap & TelemetrySession models
│   │   ├── lap_analyzer.py         # Distance integration, GPS gate & Delta-T engine
│   │   ├── sector_analyzer.py      # Automatic Corner/Straight & Theoretical Best engine
│   │   ├── math_engine.py          # Safe AST formula evaluator, filters & dead-reckoning
│   │   └── demo_generator.py       # 5-lap GT3 simulator & multi-format sample exporters
│   ├── importers/
│   │   ├── base.py                 # BaseImporter plugin contract
│   │   ├── registry.py             # Extension router & universal loader
│   │   ├── csv_importer.py         # Generic, AiM & MoTeC CSV importer
│   │   ├── vbo_importer.py         # Racelogic VBOX (.vbo) importer
│   │   ├── motec_ld_importer.py    # Pure-Python MoTeC (.ld + .ldx) binary importer
│   │   ├── mdf_importer.py         # Automotive ASAM MDF4 (.mf4 / .mdf) importer
│   │   ├── can_importer.py         # Raw CAN (.blf / .asc) + .dbc decoder
│   │   ├── tabular_importer.py     # Polars Parquet / JSON / Excel importer
│   │   └── xrk_importer.py         # AiM (.xrk / .drk) ctypes DLL bridge
│   └── ui/
│       ├── main_window.py          # Dockable main window & workspace presets
│       ├── theme.py                # High-contrast dark motorsport stylesheet & palette
│       ├── lap_channel_dock.py     # Lap comparison table & searchable channel tree
│       ├── plot_workspace.py       # Synced PyQtGraph strip charts & section region
│       ├── track_map_widget.py     # Interactive 2D track map, section & split editor
│       ├── sector_dock.py          # Sector split matrix & Theoretical Best Lap panel
│       ├── gg_diagram_widget.py    # Lateral vs Longitudinal G friction circle
│       └── math_dialog.py          # Interactive Math Channel & filter builder
└── tests/
    └── test_importers_and_core.py  # Core, importer & headless Qt UI test suite
```
