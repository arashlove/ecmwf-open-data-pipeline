"""
Internal LCC grid builder aligned with ERA5 ingest (docs/era5_ingest.py).

Loads grid_config (nx, ny, dx, dy, lat0, lon0, lat1, lat2) and produces
target_lat[ny,nx], target_lon[ny,nx] as cell-center coordinates in degrees.
Same convention as nwp_v1.core.grid.Grid for consistency with ERA5.
"""
from pathlib import Path
from typing import Any, Dict, Tuple

import numpy as np


def load_grid_config(path: Path) -> Dict[str, Any]:
    """Load grid config JSON (same schema as ERA5)."""
    import json
    with open(path, "r") as f:
        return json.load(f)


def build_lcc_lat_lon(grid_config: Dict[str, Any]) -> Tuple[np.ndarray, np.ndarray]:
    """
    Build target lat[ny,nx] and lon[ny,nx] for LCC grid (cell centers).

    Convention: domain center (i=(nx-1)/2, j=(ny-1)/2) is at (lat0, lon0).
    dx, dy are in meters. lat1, lat2 are standard parallels (default 30, 60).
    """
    nx = int(grid_config["nx"])
    ny = int(grid_config["ny"])
    dx = float(grid_config["dx"])
    dy = float(grid_config["dy"])
    lat0 = float(grid_config["lat0"])
    lon0 = float(grid_config["lon0"])
    lat1 = float(grid_config.get("lat1", 30.0))
    lat2 = float(grid_config.get("lat2", 60.0))

    try:
        import pyproj
    except ImportError as err:
        raise ImportError(
            "pyproj is required for LCC grid. Install with: pip install pyproj"
        ) from err

    # LCC projection: origin (0,0) at (lon0, lat0), units=m
    proj_str = (
        f"+proj=lcc +lat_0={lat0} +lon_0={lon0} "
        f"+lat_1={lat1} +lat_2={lat2} +x_0=0 +y_0=0 "
        "+datum=WGS84 +units=m +no_defs"
    )
    proj = pyproj.Proj(proj_str)

    # Cell centers: (0,0) at domain center (same as ERA5 Grid.cell_center_coords)
    lat = np.zeros((ny, nx), dtype=np.float64)
    lon = np.zeros((ny, nx), dtype=np.float64)
    for j in range(ny):
        for i in range(nx):
            x = (i - (nx - 1) / 2.0) * dx
            y = (j - (ny - 1) / 2.0) * dy
            lon[j, i], lat[j, i] = proj(x, y, inverse=True)
    return lat, lon
