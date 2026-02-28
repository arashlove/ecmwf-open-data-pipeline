"""
Single source of truth for the 13 surface variables used in download and ingest.
Replace shortNames with the final 13 when provided by the product owner.
"""
from dataclasses import dataclass
from typing import List

# 13 ECMWF surface shortNames (from Open Data parameter list).
SURFACE_PARAM_SHORTNAMES: List[str] = [
    "10u",   # 10 m u wind
    "10v",   # 10 m v wind
    "100u",  # 100 m u wind
    "100v",  # 100 m v wind
    "tp",    # total precipitation
    "sp",    # surface pressure
    "tcwv",  # total column water vapour
    "tcc",   # total cloud cover
    "str",   # net thermal radiation (longwave)
    "ssr",   # surface net short-wave (solar) radiation
    "ssrd",  # surface net short-wave (solar) radiation, direct
    "strd",  # surface net thermal radiation, direct
    "2t",    # 2 m temperature
]


@dataclass(frozen=True)
class ParamMeta:
    short_name: str
    accumulated: bool


def _param_accumulated(short_name: str) -> bool:
    """Mark accumulated params (e.g. tp, radiation terms). Used for unit conversion/labeling later."""
    accumulated_params = {"tp", "ssr", "ssrd", "strd", "str"}
    return short_name.lower() in accumulated_params


# Metadata for each param: shortName + accumulated flag (for future unit conversion).
PARAM_META: List[ParamMeta] = [
    ParamMeta(short_name=p, accumulated=_param_accumulated(p))
    for p in SURFACE_PARAM_SHORTNAMES
]

# Single list of shortNames for download/ingest (same as SURFACE_PARAM_SHORTNAMES).
SURFACE_PARAMS: List[str] = list(SURFACE_PARAM_SHORTNAMES)

# Params that may be missing or unreadable (cfgrib AssertionError on wind files with some cfgrib versions). Ingest skips failed reads and allows them missing.
OPTIONAL_SURFACE_PARAMS: List[str] = ["10u", "10v", "100u", "100v"]
