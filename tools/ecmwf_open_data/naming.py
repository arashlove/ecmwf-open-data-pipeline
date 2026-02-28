"""
Path utilities for raw GRIB and processed NetCDF/Zarr.
All paths go through these helpers; no hardcoded path strings in download/ingest.
"""
from pathlib import Path
from typing import Optional, Union


def _norm_chunk(chunk: Union[str, tuple]) -> str:
    """Normalize chunk to string like '000-072'."""
    if isinstance(chunk, tuple):
        start, end = chunk
        return f"{int(start):03d}-{int(end):03d}"
    return str(chunk).strip()


def raw_dir(base: Union[str, Path], date: str, cycle: str, member: str) -> Path:
    """Path to raw/date=YYYYMMDD/cycle=HH/member=..."""
    base = Path(base)
    return base / "raw" / f"date={date}" / f"cycle={cycle}" / f"member={member}"


def raw_file(
    base: Union[str, Path],
    date: str,
    cycle: str,
    member: str,
    chunk: Union[str, tuple],
    suffix: str = "grib2",
    param: Optional[str] = None,
) -> Path:
    """Path to the GRIB file for that chunk (e.g. chunk=000-072.grib2 or chunk=000-072_param=2t.grib2)."""
    raw = raw_dir(base, date, cycle, member)
    chunk_str = _norm_chunk(chunk)
    if param:
        return raw / f"chunk={chunk_str}_param={param}.{suffix}"
    return raw / f"chunk={chunk_str}.{suffix}"


def processed_file(
    base: Union[str, Path],
    date: str,
    cycle: str,
    use_zarr: bool = False,
) -> Path:
    """Path to processed/date=YYYYMMDD/cycle=HH/surface_ens.nc (or .zarr)."""
    base = Path(base)
    ext = "zarr" if use_zarr else "nc"
    name = f"surface_ens.{ext}"
    return base / "processed" / f"date={date}" / f"cycle={cycle}" / name
