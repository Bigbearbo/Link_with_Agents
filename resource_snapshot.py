"""Small Windows resource snapshots for the local hub."""
import ctypes
import json
import os
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

LOGS = Path(__file__).resolve().parent / "logs"
LATEST = LOGS / "系統資源_最新.json"
HISTORY = LOGS / "系統資源_歷史.jsonl"
HISTORY_GAP = 55 * 60


class PerformanceInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
        "CommitTotal", "CommitLimit", "CommitPeak", "PhysicalTotal", "PhysicalAvailable",
        "SystemCache", "KernelTotal", "KernelPaged", "KernelNonpaged", "PageSize",
    )] + [(name, wintypes.DWORD) for name in ("HandleCount", "ProcessCount", "ThreadCount")]


def read_counters():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    get_times = kernel.GetSystemTimes
    get_times.argtypes = (ctypes.POINTER(wintypes.FILETIME),) * 3
    get_times.restype = wintypes.BOOL
    get_info = psapi.GetPerformanceInfo
    get_info.argtypes = (ctypes.POINTER(PerformanceInfo), wintypes.DWORD)
    get_info.restype = wintypes.BOOL
    idle, kernel_time, user = (wintypes.FILETIME() for _ in range(3))
    stats = PerformanceInfo()
    stats.cb = ctypes.sizeof(stats)
    if not get_times(ctypes.byref(idle), ctypes.byref(kernel_time), ctypes.byref(user)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not get_info(ctypes.byref(stats), stats.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    as_ticks = lambda ft: (ft.dwHighDateTime << 32) | ft.dwLowDateTime
    times = [as_ticks(ft) for ft in (idle, kernel_time, user)]
    memory = {key: count * stats.PageSize for key, count in {
        "physical_total": stats.PhysicalTotal, "physical_available": stats.PhysicalAvailable,
        "commit_used": stats.CommitTotal, "commit_limit": stats.CommitLimit,
    }.items()}
    return times, memory


def cpu_delta(previous, current):
    if not previous or len(previous) != 3:
        return None
    idle, kernel, user = [b - a for a, b in zip(previous, current)]
    total = kernel + user
    if min(idle, kernel, user) < 0 or total <= 0 or idle > total:
        return None
    return round(100 * (total - idle) / total, 1)


def read_latest():
    try:
        value = json.loads(LATEST.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def read_history():
    try:
        with HISTORY.open("rb") as file:
            size = file.seek(0, os.SEEK_END)
            start = max(0, size - 32768)
            file.seek(start)
            if start:
                file.readline()
            lines = file.read(32768).splitlines()[-24:]
    except OSError:
        return []
    result = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("at"), (int, float)):
            result.append(entry)
    return result


def write():
    now = time.time()
    latest = read_latest()
    counters, memory = read_counters()
    prior_at = latest.get("at", 0)
    interval = now - prior_at
    cpu = cpu_delta(latest.get("counters"), counters) if 0 < interval <= 20 * 60 else None
    if cpu is None:
        start = time.monotonic()
        time.sleep(0.25)
        after, memory = read_counters()
        cpu = cpu_delta(counters, after)
        counters, interval = after, time.monotonic() - start
        now = time.time()
    record = {"at": now, "time": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
              "cpu": cpu, "cpu_interval_s": round(interval, 2) if cpu is not None else None, **memory}
    LOGS.mkdir(exist_ok=True)
    history = read_history()
    if not history or now - history[-1]["at"] >= HISTORY_GAP:
        with HISTORY.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
    temporary = LATEST.with_name(f".{LATEST.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(dict(record, counters=counters), ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, LATEST)


def payload():
    latest = read_latest()
    latest.pop("counters", None)
    return {"latest": latest, "history": read_history(), "stale": time.time() - latest.get("at", 0) > 25 * 60}


if __name__ == "__main__":
    write()
