"""
Stage B: Ingest raw GRIB → extract 13 vars, normalize, concatenate by step/member, validate, write NetCDF (or Zarr).

Expects one GRIB file per parameter per chunk (chunk=..._param=X.grib2). Load → merge per chunk → validate → [interpolate] → write.
When grid_config is provided, interpolates to internal LCC grid (ERA5 methodology) and writes with same grid_info and CF conventions as ERA5.
"""
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

import numpy as np
import xarray as xr

from tools.ecmwf_open_data.grib_reader import read_grib_normalized
from tools.ecmwf_open_data.grid import build_lcc_lat_lon, load_grid_config
from tools.ecmwf_open_data.interpolation import interpolate_2d_to_grid
from tools.ecmwf_open_data.naming import processed_file
from tools.ecmwf_open_data.validators import run_validators


def _chunk_label_from_path(p: Path) -> Optional[str]:
    """From chunk=000-024.grib2 or chunk=000-024_param=2t.grib2 return '000-024'."""
    name = p.name
    if not name.startswith("chunk=") or not name.endswith(".grib2"):
        return None
    mid = name[6:-6]  # strip "chunk=" and ".grib2"
    if "_param=" in mid:
        mid = mid.split("_param=")[0]
    return mid if mid else None


def _grib_paths_by_member(base: Path, date: str, cycle: str) -> dict:
    """
    Collect GRIB paths by member. Expects one file per parameter per chunk (chunk=..._param=X.grib2).
    Returns by_member[member] = list of (chunk_label, list of paths).
    """
    root = base / "raw" / f"date={date}" / f"cycle={cycle}"
    if not root.exists():
        return {}
    by_member = {}
    for member_dir in root.iterdir():
        if not member_dir.is_dir() or not member_dir.name.startswith("member="):
            continue
        member_name = member_dir.name.replace("member=", "")
        paths = sorted(member_dir.glob("chunk=*_param=*.grib2"))
        by_chunk = {}
        for p in paths:
            cl = _chunk_label_from_path(p)
            if cl is not None:
                by_chunk.setdefault(cl, []).append(p)
        if by_chunk:
            by_member[member_name] = sorted(by_chunk.items())
    return by_member


def _ensure_dims(ds: xr.Dataset) -> xr.Dataset:
    """Rename dims to member, step, lat, lon where applicable for consistent concat."""
    renames = {}
    if "latitude" in ds.dims and "lat" not in ds.dims:
        renames["latitude"] = "lat"
    if "longitude" in ds.dims and "lon" not in ds.dims:
        renames["longitude"] = "lon"
    if "number" in ds.dims and "member" not in ds.dims:
        renames["number"] = "member"
    if renames:
        ds = ds.rename_dims(renames)
    if "latitude" in ds.coords and "lat" not in ds.coords and "lat" in ds.dims:
        ds = ds.rename_vars({"latitude": "lat"})
    if "longitude" in ds.coords and "lon" not in ds.coords and "lon" in ds.dims:
        ds = ds.rename_vars({"longitude": "lon"})
    return ds


def _infer_step_dim(ds: xr.Dataset) -> str:
    for d in ("step", "stepHours", "valid_time"):
        if d in ds.dims:
            return d
    return "step"


def _interpolate_one_member_to_grid(
    one_member: xr.Dataset,
    target_lat: np.ndarray,
    target_lon: np.ndarray,
    source_lat: np.ndarray,
    source_lon: np.ndarray,
) -> Dict[str, np.ndarray]:
    """
    Interpolate a single-member Dataset (1, step, lat, lon) to target grid.
    Returns dict of var_name -> array (1, n_step, ny, nx) float32.
    """
    ny, nx = target_lat.shape
    step_dim = _infer_step_dim(one_member)
    n_lat = one_member.sizes["lat"]
    n_lon = one_member.sizes["lon"]
    out_vars = {}
    for v in one_member.data_vars:
        da = one_member[v]
        dims = list(da.dims)
        if "lat" not in dims or "lon" not in dims:
            continue
        order = [d for d in ["member", step_dim, "lat", "lon"] if d in dims]
        other = [d for d in dims if d not in order]
        full_order = ["member", step_dim] + other + ["lat", "lon"]
        if set(full_order) != set(dims):
            continue
        slab = da.transpose(*full_order).values  # (1, n_step, ..., n_lat, n_lon)
        if slab.ndim == 5:
            slab = slab[:, :, 0, :, :]
        if slab.ndim != 4 or slab.shape[2] != n_lat or slab.shape[3] != n_lon:
            if slab.ndim == 4 and slab.shape[2] == n_lon and slab.shape[3] == n_lat:
                slab = np.moveaxis(slab, (2, 3), (3, 2))
            else:
                continue
        n_step = slab.shape[1]
        out = np.zeros((1, n_step, ny, nx), dtype=np.float32)
        for s in range(n_step):
            out[0, s] = interpolate_2d_to_grid(
                source_lat,
                source_lon,
                np.asarray(slab[0, s], dtype=np.float32),
                target_lat,
                target_lon,
            ).astype(np.float32)
        out_vars[v] = out
    return out_vars


def load_ecmwf_data(base: Path, date: str, cycle: str) -> dict:
    """
    Discover raw GRIB paths for (date, cycle). One file per parameter per chunk (chunk=..._param=X.grib2).
    Returns by_member[member_name] = list of (chunk_label, list of paths).
    """
    by_member = _grib_paths_by_member(base, date, cycle)
    if not by_member:
        raise FileNotFoundError(f"No raw GRIB files under {base / 'raw' / f'date={date}' / f'cycle={cycle}'}")
    return by_member


def _open_and_merge_chunk(paths: List[Path]) -> xr.Dataset:
    """Open one or more GRIB paths (one per param) and merge into one Dataset (one chunk)."""
    parts = []
    first_error: Optional[str] = None
    for p in paths:
        try:
            ds = read_grib_normalized(p)
        except Exception as e:
            if first_error is None:
                first_error = str(e)
            import warnings
            warnings.warn(
                f"Skipping {p.name}; param may be missing in output.",
                UserWarning,
                stacklevel=2,
            )
            continue
        parts.append(ds)
    if not parts:
        msg = "No GRIB files could be read for this chunk."
        if first_error:
            msg += f" First error: {first_error}"
        raise RuntimeError(msg)
    return xr.merge(parts, compat="no_conflicts", join="outer")


def ingest_date_cycle(
    base: Path,
    date: str,
    cycle: str,
    use_zarr: bool = False,
    expected_steps: Optional[Set[int]] = None,
    expected_members_min: int = 1,
    expected_members_max: Optional[int] = None,
    grid_config: Optional[Union[Path, Dict[str, Any]]] = None,
) -> Path:
    """
    Ingest all raw GRIBs for (date, cycle): load → process (extract, concat) → validate → [interpolate] → write.
    Returns path to written file (surface_ens.nc or surface_ens.zarr).
    Same pattern as ERA5: load_era5_data → process → validate → write.

    If grid_config is provided (path to JSON or dict), interpolates to internal LCC grid using
    ERA5 methodology and writes with grid_info/CF conventions. Use same grid_config as ERA5 for consistency.
    """
    # 1. Load: discover raw GRIB paths (one file per param per chunk)
    print(f"Ingest date={date} cycle={cycle}: loading paths...", flush=True)
    by_member = load_ecmwf_data(base, date, cycle)
    n_members = len(by_member)
    print(f"Found {n_members} members. Processing GRIBs...", flush=True)

    if grid_config is not None:
        # Stream members: interpolate one at a time to avoid full (51, 9, 721, 1440) in memory
        cfg = load_grid_config(grid_config) if isinstance(grid_config, Path) else grid_config
        target_lat, target_lon = build_lcc_lat_lon(cfg)
        ny, nx = target_lat.shape
        reference_time = f"{date[:4]}-{date[4:6]}-{date[6:8]}T{cycle}:00:00"
        interp_arrays = {}
        member_names = []
        step_dim = None
        steps = None
        source_lat, source_lon = None, None
        for idx, member_name in enumerate(sorted(by_member.keys()), start=1):
            print(f"  member {member_name} ({idx}/{n_members})...", flush=True)
            chunk_list = by_member[member_name]
            chunk_dss = []
            for chunk_label, paths in chunk_list:
                try:
                    ds = _open_and_merge_chunk(paths)
                except RuntimeError as e:
                    raise RuntimeError(f"{member_name} chunk {chunk_label}: {e}") from e
                ds = _ensure_dims(ds)
                chunk_dss.append(ds)
            step_dim = _infer_step_dim(chunk_dss[0])
            one_member = xr.concat(chunk_dss, dim=step_dim, join="outer", coords="minimal")
            if step_dim in one_member.dims:
                one_member = one_member.sortby(step_dim)
            one_member = one_member.expand_dims("member").assign_coords(member=[member_name])
            if source_lat is None:
                source_lat = one_member.coords["lat"].values
                source_lon = one_member.coords["lon"].values
                steps = one_member.coords[step_dim].values
            interp_one = _interpolate_one_member_to_grid(
                one_member, target_lat, target_lon, source_lat, source_lon
            )
            for v, arr in interp_one.items():
                interp_arrays.setdefault(v, []).append(arr)
            member_names.append(member_name)
            del one_member, chunk_dss, interp_one
        print("Building interpolated dataset...", flush=True)
        data_vars = {
            v: (["member", step_dim, "y", "x"], np.concatenate(interp_arrays[v], axis=0))
            for v in interp_arrays
        }
        combined = xr.Dataset(
            data_vars=data_vars,
            coords={
                "member": member_names,
                step_dim: steps,
                "y": np.arange(ny),
                "x": np.arange(nx),
                "lat": (["y", "x"], target_lat),
                "lon": (["y", "x"], target_lon),
            },
            attrs={
                "grid_nx": cfg["nx"],
                "grid_ny": cfg["ny"],
                "grid_dx": cfg["dx"],
                "grid_dy": cfg["dy"],
                "grid_lat0": cfg["lat0"],
                "grid_lon0": cfg["lon0"],
                "reference_time": reference_time,
                "Conventions": "CF-1.8",
                "source": "ECMWF IFS Open Data ingested and interpolated to LCC internal grid (ERA5 methodology)",
            },
        )
        combined["lat"].attrs = {"units": "degrees_north", "long_name": "latitude"}
        combined["lon"].attrs = {"units": "degrees_east", "long_name": "longitude"}
        print("Validating interpolated output...", flush=True)
        run_validators(
            combined,
            expected_steps=expected_steps,
            expected_members_min=expected_members_min,
            expected_members_max=expected_members_max,
        )
    else:
        # No grid: build full combined in memory, validate, write
        member_datasets = []
        for idx, member_name in enumerate(sorted(by_member.keys()), start=1):
            print(f"  member {member_name} ({idx}/{n_members})...", flush=True)
            chunk_list = by_member[member_name]
            chunk_dss = []
            for chunk_label, paths in chunk_list:
                try:
                    ds = _open_and_merge_chunk(paths)
                except RuntimeError as e:
                    raise RuntimeError(f"{member_name} chunk {chunk_label}: {e}") from e
                ds = _ensure_dims(ds)
                chunk_dss.append(ds)
            step_dim = _infer_step_dim(chunk_dss[0])
            one_member = xr.concat(chunk_dss, dim=step_dim, join="outer", coords="minimal")
            if step_dim in one_member.dims:
                one_member = one_member.sortby(step_dim)
            one_member = one_member.expand_dims("member").assign_coords(member=[member_name])
            member_datasets.append(one_member)
        combined = xr.concat(member_datasets, dim="member", join="outer", coords="minimal")
        print("Validating...", flush=True)
        run_validators(
            combined,
            expected_steps=expected_steps,
            expected_members_min=expected_members_min,
            expected_members_max=expected_members_max,
        )

    # 4. Write (ERA5-aligned: CF-compliant, compression like XarrayOutputManager)
    out_path = processed_file(base, date, cycle, use_zarr=use_zarr)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"Writing {out_path.name}...", flush=True)
    if use_zarr:
        combined.to_zarr(out_path, mode="w")
    else:
        encoding = {
            v: {"zlib": True, "complevel": 4}
            for v in combined.data_vars
        }
        combined.to_netcdf(out_path, mode="w", encoding=encoding)
    return out_path
