# -*- coding: utf-8 -*-
"""機器人互相討論群的 Telegram 房 id：不寫死在程式（會推到公開 GitHub），讀本機 secrets/群組id.txt（已 gitignore）。
使用者 12-21 06:19 同意。讀不到時退回 "main"（照常運作，只是貼到主房）。"""
import os


def _讀():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "secrets", "群組id.txt"), encoding="utf-8") as f:
            return f.read().strip() or "main"
    except OSError:
        return "main"


BOT_GROUP = _讀()
