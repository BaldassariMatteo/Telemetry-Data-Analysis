# Telemetry Data Analysis — Telemetry Studio

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Qt6 / PySide6](https://img.shields.io/badge/UI-PySide6%20%2F%20Qt6-41CD52?logo=qt&logoColor=white)
![PyQtGraph](https://img.shields.io/badge/Plotting-PyQtGraph-00E5FF)
![Motorsport Telemetry](https://img.shields.io/badge/Domain-Real%20Motorsport%20Telemetry-B388FF)

**Telemetry Studio** is a standalone, all-in-one Desktop telemetry analysis suite built in Python and Qt6 for **real-world motorsport engineering** (trackside data acquisition, M1/automotive ECU logs, CAN bus captures, and GPS lap timers).

Instead of juggling separate vendor-specific tools for each data logger, Telemetry Studio ingests heterogeneous motorsport file formats through a **Universal Plugin Importer Architecture** and normalizes them into a high-performance in-memory canonical model for multi-lap comparison, continuous Delta-T & Track Dominance analysis, automatic track segmentation, Theoretical Best Lap calculation, engine-health statistics, and custom mathematical signal processing.

---

## Preview

### Multi-Lap Track Dominance (`Who Gains Where`), Automatic Sectors & Optimal Lap
![Track Dominance & Automatic Sectors](docs/assets/track_dominance.png)

### Dedicated Channel Statistics & Engine-Health Report Window (`Min / Mean / Max`)
![Channel Statistics Window](docs/assets/stats_window.png)

### Interactive Corner / Sector Zoom & Map-to-Chart Synchronization
![Interactive Corner Zoom](docs/assets/sector_zoom_analysis.png)

### Custom Split Gate Placement on the Circuit Map
![Custom Map Sectors](docs/assets/custom_map_sectors.png)

---

## Key Features

### 1. Universal Multi-Format Telemetry Importer
Every file format is decoded into a unified `TelemetrySession` representation with intelligent sensor taxonomy detection (`Speed`, `Throttle`, `Brake`, `RPM`, `Gear`, `Steer`, `Lat_G`, `Lon_G`, `Yaw_Rate`, 4-corner Suspension Potentiometers, Engine/Brake Temperatures, Pressures, Battery Voltage, and GPS) that automatically prioritizes physical sensors over auxiliary ECU target/limit/state channels on 200+ channel logs:

| Format | Extensions | Typical Hardware / Ecosystem | Implementation |
| :--- | :--- | :--- | :--- |
| **MoTeC i2 / M1 Binary** | `.ld` (+ `.ldx`) | MoTeC M1 Series ECUs, C125 / C185 / ADL Loggers | Pure-Python binary linked-list decoder (`int`/`uint` 8–64 bit, `float16`/`float32`/`float64` GPS, scaling), sub-ms `Lap Time Running` beacon extraction & `.ldx` XML metadata |
| **Smart CSV / TSV** | `.csv`, `.tsv`, `.txt` | **AiM Race Studio CSV**, **MoTeC CSV**, generic loggers | Auto-detects metadata headers, units row, `.`/`,` decimals, `;`/`,`/`\t` delimiters, and beacon markers |
| **Racelogic VBOX** | `.vbo` | Racelogic VBOX Video HD2 / VBOX 3i / LapTimer | Native parser for `[header]`, `[channel units]`, `[column names]`, `[data]`, and arc-minute GPS conversion |
| **ASAM MDF / MDF4** | `.mf4`, `.mdf`, `.dat` | Bosch Motorsport, Vector, ETAS, automotive ECUs | Powered by `asammdf` |
| **Raw CAN Bus Logs** | `.blf`, `.asc` (+ `.dbc`) | Vector CANalyzer / CANoe, Peak PCAN, Kvaser | Decodes raw CAN frames into physical signals using a companion `.dbc` database (`python-can` + `cantools`) |
| **High-Speed Tabular** | `.parquet`, `.json`, `.xlsx` | Modern data pipelines, custom DAQ, spreadsheets | Zero-copy columnar ingestion via `Polars` & `fastexcel` |
| **AiM Binary Bridge** | `.xrk`, `.drk` | AiM EVO4S / EVO5 / MXS / MXG / Solo 2 DL | `ctypes` bridge ready for the official 64-bit AiM `MatLabXRK` SDK DLL (`plugins/dlls/`) |

### 2. Distance & Time Alignment + Continuous Delta-T
- **Spatial (`Distance [m]`) & Temporal (`Time [s]`) X-Axis**: Switch with a single click between integrated lap distance (essential for comparing braking points and apex speeds on identical pieces of tarmac) and elapsed lap time.
- **Automatic Lap Splitting**: Extracts laps from native logger beacons (`.ldx`, AiM markers, MoTeC `Lap Time Running` resets), `Lap`/`Beacon` channels, or a sub-sample **Virtual GPS Start/Finish Gate** with automatic incomplete Out-Lap / In-Lap filtering.
- **Continuous Delta-T & 1:1 Lap Color Identity**: Live time-gain / time-loss trace against any user-selected Reference Lap (`REF`), with exact 1:1 color matching across the lap table, chart curves, live readouts, map markers, and G-G diagram (customizable via right-click color picker).

### 3. Bidirectional Interactive Circuit Map, Track Dominance & G-G Circle
- **GPS & Inertial Dead-Reckoning**: Projects GPS (`Lat`/`Lon`) into local flat-Earth ENU meters, or automatically reconstructs the closed circuit trajectory via **Inertial Dead-Reckoning** (`Speed + Yaw Rate / Lateral G` with loop-closure drift correction) when GPS is unavailable.
- **4 Track Coloring Modes**:
  1. **Speed Heatmap** (`Velocità`)
  2. **Throttle / Brake Heatmap** (`Gas / Freno`)
  3. **Lateral G Heatmap** (`G Laterale`)
  4. **Multi-Lap Track Dominance (`Confronto Giri — Chi Guadagna`)**: Colors every segment of the circuit with the exact trace color of whichever compared lap gains time (fastest segment pace) there, complete with a percentage dominance breakdown across the lap.
- **Bidirectional Map ↔ Chart Navigation**:
  - **Double-Click on Any Chart**: Progressively zooms (~3.3x per double-click) all linked telemetry plots around the clicked point while highlighting the corresponding track arc on the Circuit Map (*Right Double-Click* resets to full-lap view).
  - **Single Click on Track Map**: Snaps the shared crosshair across all strip charts, G-G diagram, and channel readouts to that exact track location.
  - **Click & Drag along a Corner/Section on Map**: Highlights the selected track arc, shades and auto-zooms the `[start .. end]` region across all telemetry plots, and computes live section metrics (`Length`, `Vmin`, `Vmax`, and per-lap section `ΔT`).
- **G-G Diagram (Friction Circle)**: Plots `Lateral G` vs `Longitudinal G` (automatically deriving smoothed longitudinal acceleration `dv/dt` when no inline G sensor is present) against `0.5g–2.0g` concentric grip rings.

### 4. Automatic Micro-Sectors (`Corners & Straights`) & Theoretical Best Lap
- **Physics-Based Track Segmentation**: Combines braking entry zones and adaptive lateral acceleration thresholds to segment any circuit into **Corners (`C1, C2...`)** and **Straights (`R1, R2...`)**, drawing perpendicular gate ticks and labels directly on the circuit map.
- **Interactive Custom Map Splits**: Toggle **`Piazza/Rimuovi Tagli su Mappa`** to click anywhere along the circuit and place or remove custom split gates (`S1, S2, S3...`).
- **Theoretical Best Lap (Optimal Lap)**: Sums the fastest valid split of every sector across the session, highlighting purple record splits and potential time gain. Clicking any sector header or cell in the split matrix immediately highlights and zooms that sector on both the map and telemetry charts.

### 5. Dedicated Channel Statistics & Engine-Health Window (`Min / Mean / Max`)
- Open an independent, multi-monitor-ready **Channel Statistics Window** (`📊 Dati Principali` / `Ctrl+I`):
  - **6 Vital KPI Cards**: Instant overview of `Speed`, `Engine RPM`, `Coolant Temperature`, `Oil Temperature`, `Oil Pressure` (highlighting critical minimum pressure under load), and `Battery Voltage / Lateral G`.
  - **Categorized Summary Table**: Reports **Minimum**, **Mean**, **Maximum**, **Span (`Δ`)**, and **Exact Peak Location (`Lap @ Distance m`)** grouped by *Engine/Temperatures/Pressures*, *Driver*, *Brakes*, *Chassis/Suspensions*, and *Math Channels*.
  - **Scope & Channel Filtering**: Compute statistics across the *Full Session*, *Selected Laps*, *Best Lap*, or any *Single Lap*, and toggle between *Essential Motorsport Parameters* and *All Session Channels*.
  - **Double-Click Jump-to-Peak**: Double-clicking any channel row moves the main workspace cursor and map marker directly to the track meter where that maximum occurred.

### 6. Vectorized Math Channels, Signal Filtering & PNG / CSV Reporting
- **Math Channel & Filter Builder**: Safe AST-validated `NumPy`/`SciPy` expressions (`sqrt`, `abs`, `sin`, `cos`, `tan`, `atan2`, `clip`, `where`, `derivative`, `integral`, `moving_avg`, and zero-phase 4th-order Butterworth `lowpass(x, cutoff_hz)`) plus 1-click motorsport presets (`G_Combined`, `Damper_Vel_FL`/`FR`, `Front_Roll_mm`, `Pitch_Rake_mm`).
- **High-Resolution Exports**: Export crisp `.png` snapshots of the **Entire Workspace** (`Ctrl+E`), **Telemetry Charts Only**, **Circuit Map Only**, or **Statistics Report** (`.csv` and `.png`).

---

## Quick Controls & Shortcuts

| Action | Control / Shortcut |
| :--- | :--- |
| **Open Telemetry File** | `Ctrl+O` or Drag & Drop file into window |
| **Export Full Workspace to PNG** | `Ctrl+E` (or toolbar `📷 Esporta PNG` dropdown for Charts / Map only) |
| **Open Main Data & Statistics Window** | `Ctrl+I` or toolbar `📊 Dati Principali` |
| **Zoom In on Telemetry Chart** | **Left Double-Click** on any chart (repeatable for deeper zoom) |
| **Reset Chart Zoom** | **Right Double-Click** on any chart or toolbar `🔍 Reset Zoom` |
| **Move Cursor from Circuit Map** | **Left Click** on any point of the track |
| **Select & Zoom Track Corner/Section** | **Left Click & Drag** along the circuit map (or click any Sector column) |
| **Set Reference Lap (`REF`)** | **Double-Click** a lap row in the left Lap Table |
| **Customize Lap Trace Color** | **Right-Click** a lap row → *Cambia colore Giro...* |

---

## System Architecture

```mermaid
flowchart LR
    subgraph Importers["Universal Importer Plugins"]
        LD["MoTeC M1 / i2 (.ld / .ldx)"]
        CSV["Smart CSV / AiM CSV"]
        VBO["Racelogic VBOX (.vbo)"]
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
        STATS["Channel Statistics Engine (Min / Mean / Max)"]
        MATH["Math Channels & Butterworth Filters"]
    end

    subgraph UI["Desktop Workspace (PySide6 + PyQtGraph)"]
        MW["MainWindow & PNG Exporter"]
        BRW["Lap Table & Channel Browser"]
        PLT["Synced Strip Charts & Double-Click Zoom"]
        MAP["Track Map, Dominance & Split Editor"]
        GG["G-G Friction Circle"]
        SD["Sector Split Matrix & Optimal Lap"]
        SW["Independent Statistics & KPI Window"]
    end

    LD & CSV & VBO & MDF & CAN & TAB & XRK --> REG
    REG --> MOD
    MOD --> LAP & SEC & STATS & MATH
    MATH --> MOD
    LAP & SEC --> PLT & MAP & SD
    STATS --> SW
    MOD --> BRW & GG
    BRW & PLT & MAP & GG & SD & SW --> MW
```

---

## Getting Started

### Prerequisites
- **Python 3.11+** (tested on Python 3.12)
- Windows, macOS, or Linux

### Installation

```bash
# 1. Clone the repository
git clone https://github.com/<your-username>/telemetry-data-analysis.git
cd telemetry-data-analysis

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
- Round-trip export and re-import across `.csv` (AiM), `.vbo` (Racelogic VBOX), `.ld`/`.ldx` (MoTeC M1/i2 binary), `.parquet`, and `.mf4` (ASAM MDF4).
- Vectorized Math Channels, zero-phase Butterworth filtering, AST sandboxing, and GPS-less inertial dead-reckoning track reconstruction.
- Automatic Corner/Straight (`C`/`R`) segmentation, custom map split gates, exact lap-time additivity, and Theoretical Best Lap calculation.
- Channel statistics (`Min`, `Mean`, `Max`, `Span`, peak track location) and CSV/PNG exports.
- Headless Qt6 (`pytest-qt`) UI workflows: 1:1 lap color consistency, double-click progressive chart zoom, Track Dominance coloring, and bidirectional map-to-chart cursor/section selection.

---

## Project Structure

```text
telemetry-data-analysis/
├── pyproject.toml                  # Package metadata & dependencies
├── README.md                       # Project documentation
├── docs/assets/                    # UI preview screenshots
├── src/telemetry_studio/
│   ├── main.py                     # Application entry point
│   ├── core/
│   │   ├── models.py               # Canonical Channel, Lap & ECU-smart taxonomy models
│   │   ├── lap_analyzer.py         # Distance integration, GPS gate & Delta-T engine
│   │   ├── sector_analyzer.py      # Automatic Corner/Straight & Theoretical Best engine
│   │   ├── stats_analyzer.py       # Per-lap / session Min, Mean, Max & peak locator
│   │   ├── math_engine.py          # Safe AST formula evaluator, filters & dead-reckoning
│   │   └── demo_generator.py       # 5-lap GT3 simulator & multi-format sample exporters
│   ├── importers/
│   │   ├── base.py                 # BaseImporter plugin contract
│   │   ├── registry.py             # Extension router & universal loader
│   │   ├── motec_ld_importer.py    # Pure-Python MoTeC M1 / i2 (.ld + .ldx) binary importer
│   │   ├── csv_importer.py         # Generic, AiM & MoTeC CSV importer
│   │   ├── vbo_importer.py         # Racelogic VBOX (.vbo) importer
│   │   ├── mdf_importer.py         # Automotive ASAM MDF4 (.mf4 / .mdf) importer
│   │   ├── can_importer.py         # Raw CAN (.blf / .asc) + .dbc decoder
│   │   ├── tabular_importer.py     # Polars Parquet / JSON / Excel importer
│   │   └── xrk_importer.py         # AiM (.xrk / .drk) ctypes DLL bridge
│   └── ui/
│       ├── main_window.py          # Dockable main window, workspace presets & PNG export
│       ├── theme.py                # High-contrast dark motorsport stylesheet & palette
│       ├── lap_channel_dock.py     # Lap comparison table & searchable channel tree
│       ├── plot_workspace.py       # Synced PyQtGraph strip charts & double-click zoom
│       ├── track_map_widget.py     # 2D track map, Track Dominance, section & split editor
│       ├── sector_dock.py          # Sector split matrix & Theoretical Best Lap panel
│       ├── stats_window.py         # Independent KPI & Channel Statistics (Min/Mean/Max) window
│       ├── gg_diagram_widget.py    # Lateral vs Longitudinal G friction circle
│       └── math_dialog.py          # Interactive Math Channel & filter builder
└── tests/
    └── test_importers_and_core.py  # Core, importer & headless Qt UI test suite
```
