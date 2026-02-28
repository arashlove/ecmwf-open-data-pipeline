"""
CLI for Stage A: download raw GRIB for a given date/cycle (and optional members/step-chunks).
"""
import argparse
import os
from pathlib import Path

from tools.ecmwf_open_data.download import download_all
from tools.ecmwf_open_data.plan import build_plan, default_members


def _parse_step_chunks(s: str):
    """Parse --step-chunks e.g. '0-72,78-144' -> [(0,72), (78,144)]."""
    if not s or s.lower() == "default":
        return None
    out = []
    for part in s.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out.append((int(a.strip()), int(b.strip())))
        else:
            out.append((int(part), int(part)))
    return out


def main():
    parser = argparse.ArgumentParser(
        description="Download ECMWF IFS Open Data GRIB (Stage A)."
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Date YYYYMMDD (use a recent date; data is available 7–9h after run). Ignored if --latest.",
    )
    parser.add_argument(
        "--latest",
        action="store_true",
        help="Use the latest available run from the server (queries ECMWF; no --date needed).",
    )
    parser.add_argument("--cycle", default="00", help="Cycle HH (00, 06, 12, 18)")
    parser.add_argument(
        "--all_cycles",
        action="store_true",
        help="Loop over 00, 06, 12, 18 for the given date",
    )
    parser.add_argument(
        "--members",
        default="all",
        help="Comma-separated members (e.g. cf,pf001,pf002) or 'all' or 'control'",
    )
    parser.add_argument(
        "--step-chunks",
        default="default",
        help="Step chunks e.g. '0-72,78-144' or 'default'",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Base dir for raw output (default: data/ecmwf_open_data/ifs or ECMWF_RAW_DIR)",
    )
    args = parser.parse_args()

    base = args.out or os.environ.get("ECMWF_RAW_DIR") or "data/ecmwf_open_data/ifs"
    base = Path(base)

    if args.members.lower() == "control":
        members = ["cf"]
    elif args.members.lower() == "all":
        members = default_members(control_only=False)
    else:
        members = [m.strip() for m in args.members.split(",") if m.strip()]

    if args.latest:
        import datetime
        from ecmwf.opendata import Client
        client = Client()
        req = {"type": "cf", "step": 0, "param": "2t"}
        if args.cycle:
            req["time"] = int(args.cycle)
        result = client.latest(**req)
        dt = getattr(result, "datetime", result)
        if isinstance(dt, datetime.datetime):
            date = dt.strftime("%Y%m%d")
            cycle = dt.strftime("%H")
        elif isinstance(dt, str):
            # e.g. "2022-01-23 00:00:00"
            date = dt.replace("-", "").replace(" ", "")[:8]
            cycle = dt[11:13] if len(dt) >= 13 else args.cycle
        else:
            date = str(dt).replace("-", "")[:8]
            cycle = args.cycle
        print(f"Using latest available: date={date} cycle={cycle}")
    else:
        if not args.date:
            raise SystemExit("Error: give --date YYYYMMDD or use --latest for the most recent run.")
        date = args.date
        cycle = args.cycle

    step_chunks = _parse_step_chunks(args.step_chunks)
    cycles = ["00", "06", "12", "18"] if args.all_cycles else [cycle]

    for c in cycles:
        tasks = build_plan(
            date=date,
            cycle=c,
            members=members,
            step_chunks=step_chunks,
            control_only=(members == ["cf"]),
        )

        def progress(current: int, total: int, task, attempt: int):
            print(f"Downloading {current}/{total} date={date} cycle={c} member={task.member} chunk={task.chunk_label} (attempt {attempt + 1})")

        download_all(tasks, base, progress_cb=progress)
        print(f"Done: {base / 'raw' / f'date={date}' / f'cycle={c}'}")


if __name__ == "__main__":
    main()
