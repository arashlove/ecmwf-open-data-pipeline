"""
Validators run during ingest before writing. On failure: raise or exit non-zero.
"""
from typing import Optional, Set

import xarray as xr

from tools.ecmwf_open_data.params import SURFACE_PARAMS


class ValidationError(Exception):
    """Raised when validation fails."""
    pass


def validate_all_vars_present(ds: xr.Dataset, required: Optional[list] = None, allow_optional: bool = True) -> None:
    required = required or SURFACE_PARAMS
    if allow_optional:
        # When optional: only require at least one variable (some params may be skipped if cfgrib fails)
        if not ds.data_vars:
            raise ValidationError("No data variables. Have: []")
        return
    missing = [p for p in required if p not in ds.data_vars]
    if missing:
        raise ValidationError(f"Missing variables: {missing}. Have: {list(ds.data_vars)}")


def validate_steps(ds: xr.Dataset, expected_steps: Optional[set] = None) -> None:
    """Check no missing steps in expected step set (if provided)."""
    if expected_steps is None:
        return
    step_dim = None
    for name in ("step", "stepHours", "valid_time"):
        if name in ds.coords:
            step_dim = name
            break
    if step_dim is None:
        return
    steps = set(int(x) for x in ds.coords[step_dim].values)
    missing = expected_steps - steps
    if missing:
        raise ValidationError(f"Missing steps: {sorted(missing)}. Have: {sorted(steps)}")


def validate_member_count(ds: xr.Dataset, expected_min: int = 1, expected_max: Optional[int] = None) -> None:
    """Expected members: e.g. 1 for control-only, 51 for control+50 perturbed."""
    number_dim = None
    for name in ("number", "member", "ensemble"):
        if name in ds.dims:
            number_dim = name
            break
    if number_dim is None:
        if expected_min > 1:
            raise ValidationError(f"Expected at least {expected_min} members but no member dimension")
        return
    n = ds.sizes.get(number_dim, 0)
    if n < expected_min:
        raise ValidationError(f"Expected at least {expected_min} members, got {n}")
    if expected_max is not None and n > expected_max:
        raise ValidationError(f"Expected at most {expected_max} members, got {n}")


def validate_2t_range(ds: xr.Dataset, min_k: float = 150.0, max_k: float = 350.0) -> None:
    """2 m temperature in plausible range [min_k, max_k] K."""
    if "2t" not in ds.data_vars:
        return
    var = ds["2t"]
    lo, hi = float(var.min()), float(var.max())
    if lo < min_k or hi > max_k:
        raise ValidationError(f"2t out of range [{min_k}, {max_k}] K: got [{lo}, {hi}]")


def validate_wind_speed(ds: xr.Dataset, max_speed_ms: float = 200.0) -> None:
    """Wind components or speed below threshold (m/s)."""
    for name in ("10u", "10v", "100u", "100v"):
        if name not in ds.data_vars:
            continue
        var = ds[name]
        abs_max = float(abs(var).max())
        if abs_max > max_speed_ms:
            raise ValidationError(f"{name} exceeds {max_speed_ms} m/s: max absolute value {abs_max}")


def validate_sp_range(ds: xr.Dataset, min_pa: float = 3e4, max_pa: float = 1.15e5) -> None:
    """Surface pressure in plausible range (Pa). Allows high-elevation (low sp) and deep basins."""
    if "sp" not in ds.data_vars:
        return
    var = ds["sp"]
    lo, hi = float(var.min()), float(var.max())
    if lo < min_pa or hi > max_pa:
        raise ValidationError(f"sp out of range [{min_pa}, {max_pa}] Pa: got [{lo}, {hi}]")


def run_validators(
    ds: xr.Dataset,
    expected_steps: Optional[Set[int]] = None,
    expected_members_min: int = 1,
    expected_members_max: Optional[int] = None,
) -> None:
    """
    Run all ingest validators. Raises ValidationError on first failure.
    """
    validate_all_vars_present(ds)
    validate_steps(ds, expected_steps)
    validate_member_count(ds, expected_min=expected_members_min, expected_max=expected_members_max)
    validate_2t_range(ds)
    validate_wind_speed(ds)
    validate_sp_range(ds)
