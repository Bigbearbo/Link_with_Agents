"""One day of process-memory snapshots, sampled by the existing resource tick."""

import json
import subprocess
import time
from datetime import datetime
from pathlib import Path


HISTORY = Path(__file__).resolve().parent / "logs" / "系統資源_程序記憶體_20261205.jsonl"
INTERVAL = 600
WINDOW = 86400
POWERSHELL = r"""
$OutputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = $OutputEncoding
$rows = @(Get-Process | Where-Object {$_.Id -gt 0} |
    Sort-Object @{Expression='PrivateMemorySize64';Descending=$true},Id |
    Select-Object -First 10 | ForEach-Object {
        $start = $null
        try { $start = $_.StartTime.ToUniversalTime().ToString('o') } catch {}
        [ordered]@{ name=$_.ProcessName; pid=$_.Id; started_utc=$start;
            private_bytes=$_.PrivateMemorySize64; working_set_bytes=$_.WorkingSet64 }
    })
ConvertTo-Json -InputObject $rows -Compress
"""


def collect():
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", POWERSHELL],
        capture_output=True, encoding="utf-8", errors="strict", check=True,
        timeout=8, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    rows = json.loads(result.stdout)
    if not isinstance(rows, list) or not rows or len(rows) > 10:
        raise ValueError("程序記憶體資料不完整")
    return rows


def update(path=HISTORY, *, now=None, read_processes=collect):
    """Append at most one snapshot per 10-minute bucket of this 24-hour run."""
    now = time.time() if now is None else now
    try:
        with path.open(encoding="utf-8") as log:
            records = [json.loads(line) for line in log if line.strip()]
    except FileNotFoundError:
        records = []
    start = records[0]["at"] if records else now
    bucket = int((now - start) // INTERVAL)
    if records and (now - start >= WINDOW or bucket <= records[-1]["bucket"]):
        return records[-1]
    processes = read_processes()
    latest = {
        "at": now,
        "time": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
        "bucket": bucket,
        "processes": processes,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as log:
        log.write(json.dumps(latest, ensure_ascii=False, separators=(",", ":")) + "\n")
    return latest


def markdown_line(path=HISTORY):
    try:
        latest = update(path)
    except (OSError, ValueError, subprocess.SubprocessError):
        return "- 程序記憶體前十：這次未取得；詳見歷史取樣。"
    rows = "、".join(
        f"{row['name']}（{row['pid']}）{row['private_bytes'] / 2**20:.0f}/{row['working_set_bytes'] / 2**20:.0f}"
        for row in latest["processes"]
    )
    return f"- 程序記憶體前十（私有／工作集 MiB，{latest['time']}）：{rows}"
