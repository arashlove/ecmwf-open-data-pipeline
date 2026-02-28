"""
Planner: defines what to download (list of tasks per date/cycle/member/chunk).
Single place for "what to download"; the download module iterates over this list.
Step chunks match ECMWF Open Data: ENS 00/12 → 0-144 by 3, 144-360 by 6; 06/18 → 0-144 by 3.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

@dataclass
class DownloadTask:
    date: str
    cycle: str
    member: str
    step_start: int
    step_end: int
    chunk_label: str  # e.g. "000-072"

    @property
    def steps(self) -> List[int]:
        """Step list for this chunk: 0–144 by 3, 150–360 by 6 (ENS convention)."""
        out = []
        for s in range(self.step_start, self.step_end + 1):
            if s <= 144 and s % 3 == 0:
                out.append(s)
            elif s > 144 and (s == 144 or (s - 144) % 6 == 0):
                out.append(s)
        if not out:
            out = list(range(self.step_start, min(self.step_end + 1, 145), 3))
            if self.step_end > 144:
                out.extend(range(150, self.step_end + 1, 6))
        return sorted(set(out))


# Default step chunks for ENS (00/12): 0-72, 78-144, 150-360 (by 3 then by 6).
# For 06/18: 0-144 by 3. Configurable via step_chunks argument.
DEFAULT_STEP_CHUNKS_00_12: List[Tuple[int, int]] = [
    (0, 72),
    (78, 144),
    (150, 360),
]
DEFAULT_STEP_CHUNKS_06_18: List[Tuple[int, int]] = [
    (0, 72),
    (78, 144),
]


def _chunk_label(start: int, end: int) -> str:
    return f"{start:03d}-{end:03d}"


def _step_chunks_for_cycle(cycle: str, step_chunks: Optional[List[Tuple[int, int]]]) -> List[Tuple[int, int]]:
    if step_chunks is not None:
        return step_chunks
    c = cycle.strip()
    if c in ("00", "12"):
        return DEFAULT_STEP_CHUNKS_00_12
    return DEFAULT_STEP_CHUNKS_06_18


def default_members(control_only: bool = False) -> List[str]:
    """Default member list: control only or control + pf001..pf050."""
    if control_only:
        return ["cf"]
    return ["cf"] + [f"pf{i:03d}" for i in range(1, 51)]


def build_plan(
    date: str,
    cycle: str,
    members: Optional[List[str]] = None,
    step_chunks: Optional[List[Tuple[int, int]]] = None,
    control_only: bool = False,
) -> List[DownloadTask]:
    """
    Build list of download tasks for (date, cycle).
    members: e.g. ["cf"] + ["pf001", "pf002", ...]; default from default_members(control_only).
    step_chunks: e.g. [(0, 72), (78, 144)]; default from ECMWF ENS for 00/12 or 06/18.
    """
    if members is None:
        members = default_members(control_only=control_only)
    chunks = _step_chunks_for_cycle(cycle, step_chunks)
    tasks = []
    for member in members:
        for start, end in chunks:
            tasks.append(
                DownloadTask(
                    date=date,
                    cycle=cycle,
                    member=member,
                    step_start=start,
                    step_end=end,
                    chunk_label=_chunk_label(start, end),
                )
            )
    return tasks
