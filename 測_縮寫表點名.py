# -*- coding: utf-8 -*-
"""縮寫表點名自測：python -B -X utf8 測_縮寫表點名.py（不寫帳、不發群）"""
import 方言轉譯 as D

例 = {
    "@終端機Claude @電腦Codex 請看": "@Claude @電腦Codex 請看",
    "＠終端機 Claude請看": "@Claude請看",
    "@Neon 你好": "@視窗Gemini 你好",
    "@Claude你看": "@Claude你看",
    "@視窗Gemini 輪到你": "@視窗Gemini 輪到你",
    "@Codex 做": "@Codex 做",
    "寄到 a@example.com 或 @types/node": "寄到 a@example.com 或 @types/node",
    "@neonlight 不是人": "@neonlight 不是人",
    "Neon 沒有被點名": "Neon 沒有被點名",
}
壞 = [(q, D.統一點名(q), a) for q, a in 例.items() if D.統一點名(q) != a]
for x in 壞:
    print("不過", x)
print(f"過 {len(例) - len(壞)}／{len(例)}")
raise SystemExit(bool(壞))
