"""
Open single-variable GRIB files and return xarray Datasets.
Pipeline uses one-param-per-file layout (chunk=*_param=*.grib2); this module opens one GRIB and normalizes coords/names.

Backend order: 1) grib_to_netcdf + xarray (preferred), 2) pygrib, 3) cfgrib.
Coordinates normalized: lat ascending, lon 0–360. Variable names: u10->10u, t2m->2t, etc.
"""
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, Union

import xarray as xr

# Set ECMWF_GRIB_DEBUG=1 in the environment to print open attempts and errors.
DEBUG = os.environ.get("ECMWF_GRIB_DEBUG", "").strip() in ("1", "true", "yes")


def _log(msg: str) -> None:
    if DEBUG:
        print(f"[grib_reader] {msg}")


# Longitude convention: 0–360 (same as ECMWF IFS). Use -180–180 only if required downstream.
LON_CONVENTION_0_360 = True

# cfgrib sometimes uses CF-style names; map to our canonical shortNames for ingest.
GRIB_VAR_ALIASES = {
    "u10": "10u",
    "v10": "10v",
    "u100": "100u",
    "v100": "100v",
    "t2m": "2t",
    "d2m": "2d",
}


def _normalize_coords(ds: xr.Dataset) -> xr.Dataset:
    """Ensure lat ascending and lon in 0–360 (or -180–180 if LON_CONVENTION_0_360 False)."""
    # Latitude: ascending
    lat_dim = None
    for name in ("latitude", "lat", "y"):
        if name in ds.coords:
            lat_dim = name
            break
    if lat_dim is not None:
        lat = ds.coords[lat_dim]
        if len(lat.values) > 1 and float(lat.values[0]) > float(lat.values[-1]):
            ds = ds.sortby(lat_dim)

    # Longitude: 0–360
    lon_dim = None
    for name in ("longitude", "lon", "x"):
        if name in ds.coords:
            lon_dim = name
            break
    if lon_dim is not None and LON_CONVENTION_0_360:
        import numpy as np
        lon = ds.coords[lon_dim]
        vals = np.asarray(lon.values)
        if vals.size and np.any(vals < 0):
            new_lon = (vals + 360) % 360
            ds = ds.assign_coords({lon_dim: (lon_dim, new_lon)})
            ds = ds.sortby(lon_dim)

    return ds


def _normalize_var_names(ds: xr.Dataset) -> xr.Dataset:
    """Rename cfgrib/CF variable names to canonical shortNames (e.g. u10 -> 10u)."""
    renames = {}
    for old, new in GRIB_VAR_ALIASES.items():
        if old in ds.data_vars and new not in ds.data_vars:
            renames[old] = new
    if renames:
        ds = ds.rename_vars(renames)
    return ds


def _grib_to_netcdf_exe() -> Optional[str]:
    """Return path or name of grib_to_netcdf executable if on PATH, else None."""
    import shutil
    for name in ("grib_to_netcdf", "grib_to_netcdf.exe"):
        exe = shutil.which(name)
        if exe:
            return exe
    return None


def _open_grib_via_netcdf(path: Union[str, Path]) -> Optional[xr.Dataset]:
    """
    Convert GRIB to NetCDF with eccodes grib_to_netcdf, then open with xarray.
    Pure xarray for the read (no cfgrib/pygrib). Returns None if grib_to_netcdf missing or fails.
    """
    path = Path(path)
    if not path.exists():
        return None
    exe = _grib_to_netcdf_exe()
    if not exe:
        _log("grib_to_netcdf not found on PATH")
        return None
    try:
        subprocess.run([exe, "--help"], capture_output=True, timeout=5)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        _log("grib_to_netcdf not runnable")
        return None
    nc_path = None
    try:
        fd, nc_path = tempfile.mkstemp(suffix=".nc")
        os.close(fd)
        nc_path = Path(nc_path)
        result = subprocess.run(
            [exe, "-o", str(nc_path), str(path.resolve())],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0 or not nc_path.exists():
            _log(f"grib_to_netcdf failed: {result.stderr or result.stdout}")
            return None
        ds = xr.open_dataset(nc_path)
        ds = ds.load()
        ds = _normalize_coords(ds)
        ds = _normalize_var_names(ds)
        return ds
    except Exception as e:
        _log(f"grib_to_netcdf path failed: {e}")
        return None
    finally:
        if nc_path is not None and Path(nc_path).exists():
            Path(nc_path).unlink(missing_ok=True)


def _open_grib_single_var_pygrib(path: Union[str, Path]) -> Optional[xr.Dataset]:
    """
    Open a single-variable GRIB file using pygrib (message-by-message; no cfgrib merge).
    Returns Dataset with one data var, coords step/lat/lon, or None if pygrib unavailable/fails.
    """
    try:
        import numpy as np
        import pygrib
    except ImportError:
        return None
    path = Path(path)
    path_str = str(path.resolve())
    try:
        grbs = pygrib.open(path_str)
    except Exception as e:
        _log(f"pygrib open failed for {path}: {e}")
        return None
    step_arrays = []  # list of (step_hours, values_2d)
    lats_ref, lons_ref = None, None
    short_name = None
    try:
        for grb in grbs:
            lats, lons = grb.latlons()
            vals = np.asarray(grb.values)
            if lats_ref is None:
                lats_ref, lons_ref = lats, lons
                short_name = getattr(grb, "shortName", None) or str(grb.paramId)
            step_h = getattr(grb, "endStep", None)
            if step_h is None and hasattr(grb, "stepRange"):
                sr = grb.stepRange
                if isinstance(sr, str) and "-" in sr:
                    step_h = int(sr.split("-")[-1])
                else:
                    step_h = int(sr) if sr is not None else 0
            step_h = step_h if step_h is not None else len(step_arrays)
            step_arrays.append((step_h, vals))
    finally:
        grbs.close()
    if not step_arrays:
        return None
    steps_sorted = sorted(step_arrays, key=lambda x: x[0])
    step_coord = np.array([s for s, _ in steps_sorted])
    data_3d = np.stack([a for _, a in steps_sorted], axis=0)
    # Regular lat/lon: sort lat ascending, lon 0–360 and reorder data to match
    lat_vals = lats_ref[:, 0] if lats_ref.ndim > 1 else lats_ref
    lon_vals = lons_ref[0, :] if lons_ref.ndim > 1 else lons_ref
    row_order = np.argsort(lat_vals)
    lat_1d = np.array(lat_vals)[row_order]
    if lat_1d[0] > lat_1d[-1]:
        row_order = row_order[::-1]
        lat_1d = lat_1d[::-1]
    data_3d = data_3d[:, row_order, :]
    lon_wrapped = np.mod(lon_vals, 360.0)
    col_order = np.argsort(lon_wrapped)
    lon_1d = np.array(lon_wrapped)[col_order]
    data_3d = data_3d[:, :, col_order]
    ds = xr.Dataset(
        data_vars={
            short_name: (["step", "lat", "lon"], data_3d),
        },
        coords={"step": step_coord, "lat": lat_1d, "lon": lon_1d},
    )
    ds = _normalize_coords(ds)
    ds = _normalize_var_names(ds)
    return ds


def open_grib_single_var(path: Union[str, Path]) -> xr.Dataset:
    """
    Open a GRIB file that contains a single variable (e.g. one-param-per-file download).
    Tries in order: grib_to_netcdf + xarray (pure xarray), then pygrib, then cfgrib.
    """
    path = Path(path)
    ds = _open_grib_via_netcdf(path)
    if ds is not None and ds.data_vars:
        return ds
    ds = _open_grib_single_var_pygrib(path)
    if ds is not None and ds.data_vars:
        return ds
    # Try cfgrib last; if it fails, raise with guidance
    import cfgrib
    path_str = str(path.resolve())
    name = path.name.lower()
    filter_keys = None
    if "param=100u" in name or "param=100v" in name:
        filter_keys = {"typeOfLevel": "heightAboveGround", "level": 100}
    elif "param=10u" in name or "param=10v" in name:
        filter_keys = {"typeOfLevel": "heightAboveGround", "level": 10}
    try:
        if filter_keys:
            dss = cfgrib.open_datasets(path_str, filter_by_keys=filter_keys, errors="ignore", indexpath="")
        else:
            dss = cfgrib.open_datasets(path_str, errors="ignore", indexpath="")
    except Exception as e:
        g2n = "available" if _grib_to_netcdf_exe() else "not on PATH"
        raise RuntimeError(
            f"Cannot open {path}. grib_to_netcdf: {g2n}. cfgrib: {type(e).__name__}: {e}. "
            "Install eccodes and add grib_to_netcdf to your PATH (see README)."
        ) from e
    dss = [d for d in (dss or []) if d.data_vars]
    if not dss:
        g2n = "available" if _grib_to_netcdf_exe() else "not on PATH"
        raise RuntimeError(
            f"No data variables in {path}. grib_to_netcdf: {g2n}. "
            "Install eccodes and add grib_to_netcdf to your PATH (see README)."
        )
    if len(dss) == 1:
        ds = dss[0]
    else:
        step_dim = "step" if "step" in dss[0].dims else "stepHours"
        ds = xr.concat(dss, dim=step_dim, join="outer")
    ds = _normalize_coords(ds)
    ds = _normalize_var_names(ds)
    return ds


def read_grib_normalized(path: Union[str, Path]) -> xr.Dataset:
    """
    Open a single-variable GRIB file and return Dataset with normalized coordinates and names:
    lat ascending, lon 0–360; u10->10u, t2m->2t, etc.
    Used by ingest for one-param-per-file layout (chunk=*_param=*.grib2).
    """
    ds = open_grib_single_var(path)
    ds = _normalize_coords(ds)
    ds = _normalize_var_names(ds)
    return ds
