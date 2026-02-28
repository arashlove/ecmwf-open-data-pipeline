"""
CLI for Stage B: ingest raw GRIB → processed NetCDF (or Zarr) for a given date/cycle.
"""
import argparse
import os
import sys
from pathlib import Path

from tools.ecmwf_open_data.ingest import ingest_date_cycle


def main():
    parser = argparse.ArgumentParser(
        description="Ingest raw ECMWF GRIB to processed NetCDF (Stage B)."
    )
    parser.add_argument("--date", required=True, help="Date YYYYMMDD")
    parser.add_argument("--cycle", default="00", help="Cycle HH")
    parser.add_argument(
        "--all_cycles",
        action="store_true",
        help="Run ingest for 00, 06, 12, 18",
    )
    parser.add_argument(
        "--raw_dir",
        default=None,
        help="Base dir for raw GRIB (default: data/ecmwf_open_data/ifs or ECMWF_RAW_DIR)",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Processed output root (default: same as raw_dir base, writes to processed/)",
    )
    parser.add_argument(
        "--zarr",
        action="store_true",
        help="Write surface_ens.zarr instead of surface_ens.nc",
    )
    parser.add_argument(
        "--grid_config",
        type=Path,
        default=None,
        help="JSON grid config (nx, ny, dx, dy, lat0, lon0, lat1, lat2). Interpolate to internal LCC grid (same as ERA5).",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable GRIB reader debug (print each open attempt and errors)",
    )
    args = parser.parse_args()

    if args.debug:
        os.environ["ECMWF_GRIB_DEBUG"] = "1"
        import tools.ecmwf_open_data.grib_reader as _gr
        _gr.DEBUG = True

    base = args.raw_dir or args.out or os.environ.get("ECMWF_RAW_DIR") or "data/ecmwf_open_data/ifs"
    base = Path(base)
    cycles = ["00", "06", "12", "18"] if args.all_cycles else [args.cycle]
    date = args.date

    for cycle in cycles:
        try:
            out_path = ingest_date_cycle(
                base,
                date=date,
                cycle=cycle,
                use_zarr=args.zarr,
                grid_config=args.grid_config,
            )
            print(f"Wrote: {out_path}")
        except Exception as e:
            print(f"Ingest failed date={date} cycle={cycle}: {e}", file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
