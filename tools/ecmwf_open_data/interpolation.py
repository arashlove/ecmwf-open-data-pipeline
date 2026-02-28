"""
Horizontal interpolation to target grid (ERA5 methodology).

Uses scipy RegularGridInterpolator with lat ascending, lon 0-360,
same as docs/era5_ingest.py surface fields (sp, t2m, etc.).
"""
from typing import Optional

import numpy as np


def interpolate_2d_to_grid(
    source_lat: np.ndarray,
    source_lon: np.ndarray,
    field_2d: np.ndarray,
    target_lat: np.ndarray,
    target_lon: np.ndarray,
    fill_value: Optional[float] = np.nan,
) -> np.ndarray:
    """
    Interpolate a 2D field from source (lat, lon) to target grid points.

    Source axes are normalized: lat ascending, lon 0-360; data reordered to match.
    Target points use target_lon wrapped to 0-360.
    Returns array of shape target_lat.shape.
    """
    from scipy.interpolate import RegularGridInterpolator

    # Source axes: 1D (nlat,) and (nlon,) or 2D (nlat, nlon)
    slat = np.asarray(source_lat)
    slon = np.asarray(source_lon, dtype=float)
    if slat.ndim == 2:
        slat = slat[:, 0]
    if slon.ndim == 2:
        slon = slon[0, :]
    slat = np.asarray(slat).ravel()
    slon = np.mod(slon.ravel(), 360.0)

    lat_sort = np.argsort(slat)
    lat_1d = slat[lat_sort]
    lon_sort = np.argsort(slon)
    lon_1d = slon[lon_sort]

    # Reorder field so rows = ascending lat, cols = ascending lon
    f = np.asarray(field_2d, dtype=float)
    if f.shape[0] == len(lat_sort) and f.shape[1] == len(lon_sort):
        f = f[np.ix_(lat_sort, lon_sort)]

    interpolator = RegularGridInterpolator(
        (lat_1d, lon_1d),
        f,
        method="linear",
        bounds_error=False,
        fill_value=fill_value,
    )
    target_lon_wrapped = np.mod(np.asarray(target_lon, dtype=float), 360.0)
    points = np.stack([target_lat, target_lon_wrapped], axis=-1)
    return interpolator(points)
