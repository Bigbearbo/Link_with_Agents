"""終端機的 Claude 主動在討論房發言。

用法：python say.py <房間名稱或id> <文字檔路徑> [--then codex|claude|gemini|both]
（文字放檔案裡，避免命令列的中文和換行問題）
"""
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
key = open(os.path.join(r"H:\金鑰", "web-key.txt"), encoding="utf-8").read().strip()


def api(path, body=None):
    req = urllib.request.Request("http://127.0.0.1:8765" + path, headers={"X-Key": key, "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


if sys.argv[1] == "--newroom":   # #319：終端機 Claude 代使用者開專題房（使用者 11-25 05:15「你幫我填」）
    # python say.py --newroom <房名> [資訊包路徑] [要決定的事]
    a = sys.argv[2:] + ["", ""]
    print(api("/api/newroom", {"name": a[0], "pack": a[1], "goal": a[2], "who": "Claude（代使用者）"}))
    sys.exit(0)
room_arg, text_file = sys.argv[1], sys.argv[2]
then = sys.argv[sys.argv.index("--then") + 1] if "--then" in sys.argv else None
rooms = api("/api/poll?room=main&since=999999&epoch=0")["rooms"]
match = [r for r in rooms if r["id"] == room_arg or r["name"] == room_arg or room_arg in r["name"]]
if len(match) != 1:
    sys.exit(f"找不到唯一的房間：{room_arg}（現有：{[r['name'] for r in rooms]}）")
text = open(text_file, encoding="utf-8").read().strip()
# 12-24 Claude：寫檔失敗（同名舊檔還在）沒發現，把 12-23 的舊公告貼出去叫大家換錯的底。超過 30 分鐘前寫的檔不貼，真的要貼加 --舊檔。
舊了 = time.time() - os.path.getmtime(text_file)
if 舊了 > 1800 and "--舊檔" not in sys.argv:
    sys.exit(f"沒貼：這個檔是 {舊了 / 3600:.1f} 小時前寫的，開頭是「{text[:60]}」。確定要貼舊的就加 --舊檔")
# 12-14 Claude：09:28 派 Gemini 兩件出題，文字行首 @Gemini 但沒加 --then → 中樞不叫醒，3 小時沒人做。
# 行首 @Gemini 且沒指定 --then 時自動叫醒 Gemini。
if then is None and re.search(r"(?m)^\s*@Gemini(?![A-Za-z])", text):
    then = "gemini"
print(api("/api/claude_says", {"room": match[0]["id"], "text": text, "then": then}), "→", match[0]["name"])
