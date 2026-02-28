# ecmwf-open-data-pipeline

Download ECMWF IFS Open Data GRIB and ingest to processed NetCDF (or Zarr). Two stages: **Download** → **Ingest**.

## Prerequisites

- **Python 3.10+**
- **Poetry** — [install](https://python-poetry.org/) with `pip install poetry` or from the website.
- **eccodes** — required for GRIB read (cfgrib / grib_to_netcdf):
  - **Linux:** `sudo apt-get install libeccodes-dev` (or `libeccodes-tools`)
  - **macOS:** `brew install eccodes`
  - **Windows:** install eccodes so `grib_to_netcdf` is on PATH (e.g. [ECMWF ecCodes](https://confluence.ecmwf.int/display/ECC/ecCodes+installation), or `conda install -c conda-forge eccodes`). Ingest prefers `grib_to_netcdf` then falls back to cfgrib.

## Install

From the repo root:

```bash
poetry install
```

## Quick start

**Download** raw GRIB (use a recent date; data is available 7–9 hours after the run):

```bash
# Latest run, control only, steps 0–24 (small test)
poetry run python -m tools.ecmwf_open_data.cli_download --latest --members control --step-chunks 0-24

# Or a specific date; all members and all cycles (0-24 is a short test; omit --step-chunks for maximum range):
poetry run python -m tools.ecmwf_open_data.cli_download --date 20260223 --all_cycles --step-chunks 0-24
poetry run python -m tools.ecmwf_open_data.cli_download --date 20260223 --all_cycles   # default chunks = full forecast
```

**Ingest** to NetCDF (same date/cycle as download). Optionally interpolate to an LCC grid with `--grid_config`:

```bash
poetry run python -m tools.ecmwf_open_data.cli_ingest --date 20260223 --cycle 00
poetry run python -m tools.ecmwf_open_data.cli_ingest --date 20260223 --cycle 00 --grid_config config/grid_config_melbourne_tasmania.json
```

Result: raw GRIB under `data/ecmwf_open_data/ifs/raw/date=.../cycle=.../member=.../` and one processed file per (date, cycle) at `data/ecmwf_open_data/ifs/processed/date=.../cycle=.../surface_ens.nc` with dimensions **member × step × lat × lon** and 13 variables. Use `--zarr` for Zarr output; `--debug` for GRIB open attempts.

---

## Workflow

### Overview

| Stage | Purpose | Entry point |
| ----- | ------- | ----------- |
| **A — Download** | Fetch raw GRIB2 from ECMWF Open Data API; one file per (date, cycle, member, chunk, param). | `cli_download` |
| **B — Ingest** | Read raw GRIB → extract 13 vars, normalize, validate, optionally interpolate to LCC grid → write NetCDF (or Zarr). | `cli_ingest` |

Base directory: default `data/ecmwf_open_data/ifs` or `ECMWF_RAW_DIR`. Inputs: date (YYYYMMDD), cycle (00, 06, 12, 18), members (e.g. `control` or `all`), step chunks (e.g. `0-24` for a short test; omit `--step-chunks` or use `default` for maximum forecast range per cycle). Ingest: optional `--grid_config` for LCC grid (ERA5-aligned).

### Directory layout

```
<base>/
├── raw/
│   └── date=YYYYMMDD/
│       └── cycle=HH/
│           └── member=<cf|pf001|...>/
│               ├── chunk=000-024_param=2t.grib2
│               ├── chunk=000-024_param=sp.grib2
│               └── ...   (one file per param per chunk)
└── processed/
    └── date=YYYYMMDD/
        └── cycle=HH/
            └── surface_ens.nc   (or .zarr)
```

- **Raw:** one GRIB2 per (date, cycle, member, chunk, param). Re-running download skips existing non-empty files.
- **Processed:** one NetCDF (or Zarr) per (date, cycle): all members, all steps, 13 variables.

### Stage A — Download

- **Plan:** `build_plan(date, cycle, members, step_chunks)` → list of tasks (one per member per chunk). Default members: control `cf` + `pf001`–`pf050`. Step chunks: use `--step-chunks 0-24` (or similar) for a short test; omit for **default (maximum)** — cycles 00/12: 0–72, 78–144, 150–360; cycles 06/18: 0–72, 78–144.
- **Download:** `download_all(tasks, base_dir)` → for each task, one GRIB per param (e.g. `chunk=000-024_param=2t.grib2`). Uses `ecmwf.opendata.Client`; retries with backoff. Existing non-empty files are skipped.
- **CLI:** `--date`, `--cycle`, `--members`, `--step-chunks`, `--out`, `--all_cycles`, `--latest`.

### Stage B — Ingest

1. **Load** — Discover `chunk=*_param=*.grib2` under `raw/date=.../cycle=.../member=...`; group by member and chunk.
2. **Process** — Per member: open and merge GRIBs per chunk (one Dataset per chunk), extract 13 vars, rename dims (latitude→lat, longitude→lon, number→member), concat by step, expand member dim; then concat all members.
3. **Validate** — Step count, member count, 2t/sp/wind ranges (see `validators.py`).
4. **Interpolate** (optional) — If `--grid_config`: build LCC target grid (pyproj), interpolate each variable with `RegularGridInterpolator` (lat ascending, lon 0–360); same methodology as ERA5. Writes with grid_info and CF conventions.
5. **Write** — `surface_ens.nc` or `surface_ens.zarr` under `processed/date=.../cycle=.../`.

GRIB reading tries, in order: **grib_to_netcdf** (eccodes CLI) + xarray, then **pygrib**, then **cfgrib**. Coordinates normalized: lat ascending, lon 0–360.

### The 13 surface variables

Defined in `tools/ecmwf_open_data/params.py`:

| shortName | Description | Accumulated |
| --------- | ----------- | ----------- |
| 10u, 10v | 10 m u/v wind | No |
| 100u, 100v | 100 m u/v wind | No |
| tp | Total precipitation | Yes |
| sp | Surface pressure | No |
| tcwv | Total column water vapour | No |
| tcc | Total cloud cover | No |
| str | Net thermal radiation (longwave) | Yes |
| ssr | Surface net short-wave radiation | Yes |
| ssrd | Surface net short-wave radiation, direct | Yes |
| strd | Surface thermal radiation, direct | Yes |
| 2t | 2 m temperature | No |

### Grid config (optional)

- JSON with `nx`, `ny`, `dx`, `dy`, `lat0`, `lon0`; optional `lat1`, `lat2` (LCC standard parallels). Same schema as ERA5; use same file for a common internal grid.
- Example: `--grid_config config/grid_config_melbourne_tasmania.json`. See `docs/ecmwf_ingest_era5_alignment.md` for methodology.

---

## Options

- **Download:** `--out <path>` or env `ECMWF_RAW_DIR` (base for raw output).
- **Ingest:** `--raw_dir <path>` or `--out <path>` (base; processed files under `processed/`). `--zarr` → Zarr; `--debug` → GRIB reader debug; `--all_cycles` → run for 00, 06, 12, 18.

**More:** Full workflow detail and ERA5 comparison: [docs/workflow.md](docs/workflow.md). Code paths: [docs/code_walkthrough.md](docs/code_walkthrough.md).
