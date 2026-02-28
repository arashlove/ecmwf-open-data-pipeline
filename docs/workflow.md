# ECMWF Open Data Pipeline — Detailed Workflow

This document describes the end-to-end process of the project: what runs when, in what order, and what each stage does internally.

---

## 1. Overview

The pipeline has **two main stages**:


| Stage            | Purpose                                                                                                           | Entry point    |
| ---------------- | ----------------------------------------------------------------------------------------------------------------- | -------------- |
| **A — Download** | Fetch raw GRIB2 from ECMWF Open Data API and write to disk                                                        | `cli_download` |
| **B — Ingest**   | Read raw GRIB → extract 13 vars, normalize, validate, optionally interpolate to LCC grid → write NetCDF (or Zarr) | `cli_ingest`   |


All paths are under a **base directory** (default `data/ecmwf_open_data/ifs` or `ECMWF_RAW_DIR`). No cloud storage; everything is local.

**User inputs:** date (YYYYMMDD), cycle (00, 06, 12, 18), members (e.g. control only or all), step chunks (e.g. 0–24 for a short test). Optionally for ingest: `--grid_config` to interpolate to an internal LCC grid (ERA5-aligned).

---

## 2. Directory Layout

Paths are built by `tools/ecmwf_open_data/naming.py`:

```
<base>/
├── raw/
│   └── date=YYYYMMDD/
│       └── cycle=HH/
│           └── member=<cf|pf001|...>/
│               ├── chunk=000-024_param=2t.grib2
│               └── chunk=000-024_param=sp.grib2           (one file per param per chunk)
└── processed/
    └── date=YYYYMMDD/
        └── cycle=HH/
            └── surface_ens.nc   (or .zarr)
```

- **Raw:** one or more GRIB2 files per (date, cycle, member, chunk). Chunk label is step range (e.g. `000-024`).
- **Processed:** one NetCDF (or Zarr) per (date, cycle) containing all members and steps for that run.

---

## 3. Stage A — Download

### 3.1 Planning (`plan.py`)

Before downloading, the CLI builds a list of **download tasks**:

1. `**build_plan(date, cycle, members, step_chunks)`**
  - **Members:** default is control `cf` plus `pf001`–`pf050`; `--members control` → `["cf"]`.  
  - **Step chunks:** depend on cycle.  
    - Cycles **00 and 12:** `(0, 72)`, `(78, 144)`, `(150, 360)` (ENS: 0–144 by 3 h, 144–360 by 6 h).  
    - Cycles **06 and 18:** `(0, 72)`, `(78, 144)`.
  - Each task is a `DownloadTask`: date, cycle, member, step_start, step_end, chunk_label (e.g. `000-024`).  
  - Step lists inside a chunk follow ENS convention (e.g. 0, 3, 6, … 72 for 0–72).

### 3.2 Download (`download.py`)

1. `**download_all(tasks, base_dir, progress_cb)`**
  - Uses `ecmwf.opendata.Client`.  
  - For each task, calls `**download_task(...)**`.
2. `**download_task(task, base_dir, ...)**`
  - One GRIB2 per (chunk, param): e.g. `chunk=000-024_param=2t.grib2`, `chunk=000-024_param=10u.grib2`, …  
  - Request per param: `date`, `time` (cycle), `type` (cf/pf), `step` (list), `param` (single).  
  - Optional `.meta.json` next to each GRIB stores param, steps, member, size, timestamp.  
  - Retries (default 2) with backoff; 404-style errors suggest run not yet available.

### 3.3 CLI (`cli_download.py`)

- Parses `--date`, `--cycle`, `--members`, `--step-chunks`, `--out`, `--all_cycles`, `--latest`.  
- Builds plan via `build_plan(...)`.  
- Calls `download_all(...)`.  
- Base dir: `--out` or `ECMWF_RAW_DIR` or `data/ecmwf_open_data/ifs`.

---

## 4. Stage B — Ingest

Ingest follows one of two patterns depending on `grid_config`:
- **Without `--grid_config`:** load → process (concat all members) → validate → write. Full native grid (member × step × lat × lon) is held in memory.
- **With `--grid_config`:** load → for each member: process one member → interpolate to LCC → accumulate; then build dataset from interpolated arrays → validate → write. The full native grid is never built; only one member at a time is in memory, so peak memory stays low (e.g. ~60 MB per member plus interpolated result).

### 4.1 Load (`ingest.py`: `load_ecmwf_data`)

1. `**_grib_paths_by_member(base, date, cycle)`**
  - Scans `base/raw/date=.../cycle=.../` for `chunk=*_param=*.grib2`.  
  - Builds **by_member**: for each `member=...` directory, list of `(chunk_label, list of paths)` (one path per param per chunk).  
  - Returns **by_member**.
2. `**load_ecmwf_data(base, date, cycle)`**
  - Calls `_grib_paths_by_member`; raises if no members/chunks found.  
  - Returns **by_member**.

### 4.2 Process (open, merge, extract, concat)

1. **Per member** (sorted by member name):
  - For each **(chunk_label, paths)** for that member:  
    - **`_open_and_merge_chunk(paths)`** — for each path `read_grib_normalized(p)`; merge into one Dataset (one chunk).  
    - `**_extract_vars(ds)`** — keep only variables in `SURFACE_PARAMS` (the 13).  
    - `**_ensure_dims(ds)**` — rename dimensions: `latitude`→`lat`, `longitude`→`lon`, `number`→`member` (and coords) for consistent concat.  
    - Append the resulting Dataset to a list of chunk Datasets.
  - **Concat by step:** `xr.concat(chunk_dss, dim=step_dim, ...)`, then `sortby(step_dim)`. Step dimension is inferred: `step`, `stepHours`, or `valid_time`.  
  - **Expand member:** `expand_dims("member").assign_coords(member=[member_name])`.  
  - Append this one-member Dataset to **member_datasets**.
2. **Combine members:** `xr.concat(member_datasets, dim="member", ...)`, then `_extract_vars(combined)` again.

Result: one **combined** Dataset with dimensions `(member, step, lat, lon)` (and possibly `time` in some variables), 13 data variables, coordinates normalized (lat ascending, lon 0–360 from GRIB reader).

### 4.3 GRIB reading (`grib_reader.py`)

`**read_grib_normalized(path)`** — opens a single-variable GRIB (one-param-per-file layout) and returns a normalized Dataset:

1. **Backend order:** `open_grib_single_var(path)` tries: **grib_to_netcdf + xarray** (eccodes CLI), then **pygrib**, then **cfgrib** (with level filters for 10u/10v/100u/100v).
2. **Normalization:** **Latitude** ascending; **longitude** 0–360 (`LON_CONVENTION_0_360`); variable names via `GRIB_VAR_ALIASES` (e.g. u10→10u, t2m→2t).
3. **Output:** one xarray Dataset with one (or subset) data var, coords lat/lon and step/time as present, ready for merge in `_open_and_merge_chunk`.

### 4.4 Validation (`validators.py`)

`**run_validators(ds, expected_steps, expected_members_min, expected_members_max)`** runs in order:

1. **validate_all_vars_present** — at least one data variable (optional params may be missing).
2. **validate_steps** — if `expected_steps` given, all those steps present.
3. **validate_member_count** — member count within expected min/max.
4. **validate_2t_range** — 2 m temperature in e.g. [150, 350] K.
5. **validate_wind_speed** — 10u, 10v, 100u, 100v below e.g. 200 m/s.
6. **validate_sp_range** — surface pressure in e.g. [30, 115] kPa.

On failure, **ValidationError** is raised (CLI catches and exits non-zero).

### 4.5 Optional: Interpolate to internal grid

If `**grid_config`** is provided (path to JSON or dict), ingest uses a **streaming** path to avoid holding the full native grid in memory:

1. **Load grid config** — `load_grid_config(path)` or use dict. Schema: `nx`, `ny`, `dx`, `dy`, `lat0`, `lon0`, optional `lat1`, `lat2` (LCC standard parallels). Extra keys (e.g. K, A, B for vertical) are ignored for surface ingest.
2. **Build target grid** — `build_lcc_lat_lon(grid_config)` (`grid.py`): pyproj LCC, cell centers `(i - (nx-1)/2)*dx`, returns **target_lat[ny,nx]**, **target_lon[ny,nx]** (degrees).
3. **Per member (streaming):** For each member in order: load that member’s chunks → merge, extract vars, ensure dims, concat by step → **one_member** (1, step, lat, lon). Interpolate to target via **`_interpolate_one_member_to_grid(one_member, target_lat, target_lon, source_lat, source_lon)`** → arrays (1, step, ny, nx) per var. Append to lists; drop one_member. Source lat/lon taken from the first member.
4. **Build interpolated dataset:** Stack per-var lists into (member, step, y, x); build Dataset with coords member, step_dim, y, x, lat(y,x), lon(y,x) and grid_info/reference_time attrs.
5. **Validate** the interpolated dataset, then write. No full native **combined** is ever built.

### 4.6 Write

- **Output path:** `processed_file(base, date, cycle, use_zarr)` → `processed/date=.../cycle=.../surface_ens.nc` (or `.zarr`).  
- **Create parent dirs** if needed.  
- **Write:** `combined.to_netcdf(out_path, mode="w")` or `combined.to_zarr(out_path, mode="w")`.  
- Return **out_path**; CLI prints e.g. `Wrote: ...`.

---

## 5. The 13 surface variables

Defined in `**tools/ecmwf_open_data/params.py`** (single source of truth):


| shortName  | Description                              | Accumulated |
| ---------- | ---------------------------------------- | ----------- |
| 10u, 10v   | 10 m u/v wind                            | No          |
| 100u, 100v | 100 m u/v wind                           | No          |
| tp         | Total precipitation                      | Yes         |
| sp         | Surface pressure                         | No          |
| tcwv       | Total column water vapour                | No          |
| tcc        | Total cloud cover                        | No          |
| str        | Net thermal radiation (longwave)         | Yes         |
| ssr        | Surface net short-wave radiation         | Yes         |
| ssrd       | Surface net short-wave radiation, direct | Yes         |
| strd       | Surface thermal radiation, direct        | Yes         |
| 2t         | 2 m temperature                          | No          |


Accumulated flags are for future unit conversion; no conversion is applied in the current pipeline.

---

## 6. Grid config and ERA5 alignment

- **Config file:** JSON with at least `nx`, `ny`, `dx`, `dy`, `lat0`, `lon0`; optional `lat1`, `lat2` (LCC standard parallels). Same schema as ERA5 ingest; extra keys (K, A, B, pt) are ignored for surface-only.
- **Use:** `--grid_config config/grid_config_melbourne_tasmania.json` (or any path). Same file can be used for ERA5 and ECMWF for a common internal grid.
- **Methodology:** Same as ERA5 surface fields: RegularGridInterpolator, lat ascending, lon 0–360, linear interpolation; output with grid_info and CF conventions.
- **Alignment with docs/era5_ingest.py and imported logic (grid, XarrayOutputManager):**
  - **LCC grid:** `grid.build_lcc_lat_lon` uses pyproj LCC with cell centers at `(i - (nx-1)/2)*dx`, same convention as ERA5 `Grid.cell_center_coords`.
  - **Post-interpolation NaN check:** If any interpolated variable contains NaN/Inf, a warning is emitted with target and source lat/lon extents (ERA5 raises in pressure interpolation; we warn so ensemble users see domain issues without failing).
  - **Re-validate after interpolation:** When `--grid_config` is used, validators (2t range, sp range, wind speed) run again on the interpolated dataset before write (ERA5 validates physical ranges before write).
  - **NetCDF write:** Data variables are written with `zlib=True`, `complevel=4` (same as ERA5 XarrayOutputManager) for smaller, CF-friendly output.
  - **Memory:** When `--grid_config` is used, members are processed one at a time and interpolated before the next is loaded; the full (51 × step × 721 × 1440) native grid is never held in memory, so ingest can run on machines with limited RAM.

---

## 8. End-to-end flow summary

```
User: date, cycle, members, step-chunks
  │
  ▼
Stage A — Download
  build_plan(date, cycle, members, step_chunks)
    → List[DownloadTask]
  download_all(tasks, base_dir, progress_cb=...)
    → for each task: download_task() → GRIB2 to raw/date=.../cycle=.../member=.../
  │
  ▼
User: date, cycle [, --grid_config path] [, --zarr]
  │
  ▼
Stage B — Ingest
  load_ecmwf_data(base, date, cycle)
    → by_member (paths under raw/...)
  For each member:
    For each chunk: _open_and_merge_chunk → read_grib_normalized → _extract_vars → _ensure_dims
    Concat chunks by step_dim → expand_dims("member")
  If grid_config:
    (streaming) For each member: load → one_member → _interpolate_one_member_to_grid → append; stack → combined (member, step, y, x); run_validators(combined)
  Else:
    Concat members → combined (member, step, lat, lon [+ time]); run_validators(combined)
  Write: combined.to_netcdf(processed/.../surface_ens.nc) or .to_zarr(...)
  → "Wrote: ..."
```

---

## 9. Commands reference

From repo root after `poetry install`:

```bash
# Download (control only, short steps)
poetry run python -m tools.ecmwf_open_data.cli_download --date 20260221 --cycle 00 --members control --step-chunks 0-24

# Ingest on native 0.25° grid
poetry run python -m tools.ecmwf_open_data.cli_ingest --date 20260221 --cycle 00

# Ingest and interpolate to internal LCC grid (e.g. Melbourne/Tasmania)
poetry run python -m tools.ecmwf_open_data.cli_ingest --date 20260221 --cycle 00 --grid_config config/grid_config_melbourne_tasmania.json

```

**Output:** `data/ecmwf_open_data/ifs/processed/date=20260221/cycle=00/surface_ens.nc` — dimensions **member × step × lat × lon** (or **member × step × y × x** when using `--grid_config`), 13 variables, CF-style attributes and (with grid_config) grid_info aligned with ERA5.