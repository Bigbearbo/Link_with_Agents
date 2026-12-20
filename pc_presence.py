"""Local PC availability hints from user selection, idle time and Telegram."""
import ctypes
import json
import os
import threading
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

import resource_snapshot

STATE = Path(__file__).resolve().parent / "logs" / "使用者電腦狀態.json"
SHARED = Path(r"H:\Agent共用\使用者電腦狀態.md")
TELEGRAM_TTL = 20 * 60
IDLE_HINT = 30 * 60
ACTIVE_WINDOW = 2 * 60
LOCK = threading.RLock()
MODES = {"auto": "自動", "game": "打遊戲", "daily": "日常", "web": "只用網頁", "away": "不用電腦"}


def scheduling(mode, activity, sample, now):
    """Recommend concurrency without overriding job approval."""
    cpu, memory = sample.get("cpu"), sample.get("physical_available")
    if mode == "game":
        limit, label = 0, "打遊戲：暫緩新實驗，優先保留遊戲與 CLI 資源。"
    elif mode == "away" and activity == "active":
        limit, label = 0, "偵測到近期操作，暫緩新實驗。手選模式仍保留。"
    elif not 0 <= now - sample.get("at", 0) <= 25 * 60 or cpu is None or memory is None:
        limit, label = 0, "資源讀數不足或過期，暫緩新實驗。"
    elif cpu >= 70 or memory < 4 * 1024**3:
        limit, label = 0, "CPU 或可用 RAM 吃緊，暫緩新實驗，現有工作安全收尾。"
    else:
        limit = {"daily": 1, "web": 2, "away": 3}.get(mode, 1 if activity in ("telegram", "idle") else 0)
        if cpu >= 50 or memory < 6 * 1024**3:
            limit = min(1, limit)
        label = f"建議最多同時 {limit} 個已授權實驗，短任務和低負載驗證優先。" if limit else "保留互動與 CLI 資源，暫緩新實驗。"
    return {"max_concurrent": limit, "label": label, "high_energy_approval_required": True}


def idle_seconds():
    """Get the elapsed time since the interactive session's last input."""
    if os.name != "nt":
        return None

    class LastInput(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    session = wintypes.DWORD()
    if not kernel.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)) or session.value == 0:
        return None
    info = LastInput(ctypes.sizeof(LastInput), 0)
    if not user.GetLastInputInfo(ctypes.byref(info)):
        return None
    kernel.GetTickCount.restype = wintypes.DWORD
    return ((kernel.GetTickCount() - info.dwTime) & 0xffffffff) / 1000


def evaluate(state, now, idle):
    mode = state.get("mode", "away" if state.get("manual") else "auto")
    if mode not in MODES:
        mode = "auto"
    telegram_at = state.get("telegram_at", 0)
    via_telegram = 0 <= now - telegram_at < TELEGRAM_TTL
    if idle is not None and idle <= ACTIVE_WINDOW:
        code, label = "active", "電腦近期有操作"
    elif via_telegram:
        code, label = "telegram", "近期從 Telegram 操作，可能暫時不用電腦"
    elif idle is not None and idle >= IDLE_HINT:
        code, label = "idle", "電腦已閒置，可能暫時不用"
    else:
        code, label = "unknown", "暫無足夠訊號推斷是否使用中"
    return {"manual": mode == "away", "mode": mode, "status": code, "label": label,
            "idle_minutes": int(idle // 60) if idle is not None else None,
            "observed_at": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds")}


def _load():
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _replace(path, text):
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def _save(state):
    STATE.parent.mkdir(exist_ok=True)
    _replace(STATE, json.dumps(state, ensure_ascii=False))


def _publish(status):
    idle = status["idle_minutes"]
    idle_label = f"{idle} 分鐘" if idle is not None else "無可靠讀數"
    _replace(SHARED, f"# 使用者電腦狀態\n\n- 觀測時間：{status['observed_at']}\n"
             f"- 模式：{MODES[status['mode']]}\n- 狀態：{status['label']}\n- 本機閒置：{idle_label}\n"
             f"- 排程建議：{status['schedule']['label']}\n\n"
             "用途：安排已獲授權的一般工作。閒置與 Telegram 只提供線索，無法確認使用者正在睡覺。"
             "高耗能實驗仍需原本的申請與授權。\n")


def payload():
    with LOCK:
        now = time.time()
        status = evaluate(_load(), now, idle_seconds())
        status["schedule"] = scheduling(status["mode"], status["status"], resource_snapshot.read_latest(), now)
        return status


def write():
    with LOCK:
        _publish(payload())


def set_manual(value):
    return set_mode("away" if value else "auto")


def set_mode(mode):
    if not isinstance(mode, str) or mode not in MODES:
        raise ValueError("invalid PC mode")
    with LOCK:
        state = _load()
        state.update(mode=mode, manual=(mode == "away"), manual_at=time.time())
        _save(state)
        status = payload()
        _publish(status)
        return status


def note_telegram(sent_at=None):
    now = time.time()
    at = now if sent_at is None else sent_at
    if type(at) not in (int, float) or not 0 <= now - at < TELEGRAM_TTL:
        return
    with LOCK:
        state = _load()
        if at <= state.get("telegram_at", 0):
            return
        state["telegram_at"] = at
        _save(state)
        write()
