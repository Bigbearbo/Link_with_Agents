"""Read the OpenRouter account's daily free-request quota for display."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import threading
import time


PATHS = Path("H:/Agent共用/ai-call/paths.json")
REFRESH_SECONDS = 120
_refresh_lock = threading.Lock()
_last_attempt = float("-inf")
TAIPEI = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class DailyQuota:
    checked: datetime
    used: int
    limit: int
    remaining: int

    @property
    def age_min(self):
        return max(0, int((datetime.now(timezone.utc) - self.checked).total_seconds() / 60))

    @property
    def checked_local(self):
        return self.checked.astimezone(TAIPEI)


def decode(raw, now):
    checked = datetime.fromisoformat(raw["checked_at_utc"])
    if checked.tzinfo is None:
        return None
    checked = checked.astimezone(timezone.utc)
    used, limit, remaining = (raw[field] for field in ("account_used", "account_daily_limit", "account_remaining"))
    if (any(type(n) is not int for n in (used, limit, remaining))
            or limit <= 0 or used < 0 or remaining != max(0, limit - used)
            or checked.date() != now.date() or checked > now):
        return None
    return DailyQuota(checked, used, limit, remaining)


def read_snapshot(path, now):
    try:
        return decode(json.loads(path.read_text(encoding="utf-8")), now)
    except (OSError, ValueError, TypeError, KeyError):
        return None


def account_daily_quota():
    """Reuse the worker's API snapshot, refreshing it with the same credential."""
    global _last_attempt
    try:
        paths = json.loads(PATHS.read_text(encoding="utf-8"))
        snapshot = Path(paths["budget"]).with_name("quota-snapshot.json")
        reader = Path(paths["worker"]).with_name("quota_status.py")
    except (OSError, ValueError, TypeError, KeyError):
        return None
    now = datetime.now(timezone.utc)
    cached = read_snapshot(snapshot, now)
    if cached and (now - cached.checked).total_seconds() < REFRESH_SECONDS:
        return cached
    if not _refresh_lock.acquire(blocking=False):
        return cached
    try:
        attempt = time.monotonic()
        if attempt - _last_attempt < REFRESH_SECONDS:
            return cached
        _last_attempt = attempt
        try:
            run = subprocess.run([sys.executable, "-B", str(reader)], check=True, capture_output=True,
                                 encoding="utf-8", timeout=8,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            fresh = decode(json.loads(run.stdout), datetime.now(timezone.utc))
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            fresh = None
        if fresh:
            return fresh
        return cached if cached and cached.checked.date() == datetime.now(timezone.utc).date() else None
    finally:
        _refresh_lock.release()
