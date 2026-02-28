"""
Stage A: Download raw GRIB from ECMWF Open Data (one file per date/cycle/member/chunk/param).
"""
import json
import time
from pathlib import Path
from typing import List, Optional

from tools.ecmwf_open_data.naming import raw_file
from tools.ecmwf_open_data.params import SURFACE_PARAMS
from tools.ecmwf_open_data.plan import DownloadTask


def _member_to_type_and_number(member: str) -> tuple:
    """Return (type, number) for ecmwf-opendata: cf -> ('cf', None), pf001 -> ('pf', 1)."""
    if member == "cf":
        return "cf", None
    if member.startswith("pf"):
        try:
            num = int(member[2:].lstrip("0") or "0")
            return "pf", num
        except ValueError:
            return "pf", 1
    return "cf", None


def download_task(
    task: DownloadTask,
    base_dir: Path,
    client=None,
    retries: int = 2,
    progress_cb: Optional[callable] = None,
) -> Path:
    """
    Download one chunk as one GRIB file per parameter (chunk=..._param=X.grib2).
    Returns path to the last written GRIB file.
    """
    if client is None:
        from ecmwf.opendata import Client
        client = Client()

    typ, number = _member_to_type_and_number(task.member)
    last_path = None
    for param in SURFACE_PARAMS:
        out_path = raw_file(base_dir, task.date, task.cycle, task.member, task.chunk_label, param=param)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # Skip if already downloaded (re-run after interrupt only downloads missing files)
        if out_path.exists() and out_path.stat().st_size > 0:
            last_path = out_path
            continue
        request = {
            "date": task.date,
            "time": int(task.cycle),
            "type": typ,
            "step": task.steps,
            "param": param,
        }
        if number is not None:
            request["number"] = number
        last_err = None
        for attempt in range(retries + 1):
            try:
                if progress_cb:
                    progress_cb(task, attempt)
                client.retrieve(request, str(out_path))
                meta_path = out_path.with_suffix(out_path.suffix + ".meta.json")
                meta_path.write_text(
                    json.dumps(
                        {"param": param, "steps": task.steps, "member": task.member,
                         "file_size": out_path.stat().st_size if out_path.exists() else 0,
                         "download_timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
                        indent=2,
                    )
                )
                last_path = out_path
                break
            except Exception as e:
                last_err = e
                if attempt < retries:
                    time.sleep(2 ** attempt)
        if last_path is None:
            err_str = str(last_err or "")
            if "index entries" in err_str.lower() or "no index" in err_str.lower():
                import warnings
                snippet = (err_str[:80] + "...") if len(err_str) > 80 else err_str
                warnings.warn(
                    f"Skipping param={param} (not in Open Data index: {snippet}). "
                    + ("You can derive 10m wind speed from 10u/10v if needed." if param == "10si" else ""),
                    UserWarning,
                    stacklevel=2,
                )
                continue
            msg = f"Download failed for param={param} after {retries + 1} attempts: {last_err}"
            if last_err and ("404" in err_str or getattr(getattr(last_err, "response", None), "status_code", None) == 404):
                msg += " Run may not exist; use a recent date or --latest."
            raise RuntimeError(msg) from last_err
    return last_path


def download_all(
    tasks: List[DownloadTask],
    base_dir: Path,
    progress_cb: Optional[callable] = None,
) -> List[Path]:
    """Run download_task for each task. Returns list of written paths."""
    from ecmwf.opendata import Client
    client = Client()
    paths = []
    n = len(tasks)
    for i, task in enumerate(tasks):
        def cb(t, attempt, idx=i, total=n):
            if progress_cb:
                progress_cb(idx + 1, total, t, attempt)

        p = download_task(task, base_dir, client=client, progress_cb=cb)
        paths.append(p)
    return paths
