"""聊天指令 /程式（使用者 12-15 09:50）：把題目送進我們的解題程式，只貼「答案＋思考過程」。

- 英文 → 常駐解題服務 /solve（帶插隊，排在一般／批次請求前面）
- 中文 → 中文原型 主線\\位置.py 的 接力()；用子程序跑，中樞不常駐載它
- 多題：空行或行首編號（1. 1、 (1) （1） 第1題）切開，每題各一段
hub.py 只呼叫 是指令() 與 回覆()。
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

服務目錄 = Path(r"H:\Agent共用\專案\手搓算術\語法模組")
最新樹 = Path(r"H:\Claude用\wt三批測")          # 公告的底，跟網頁 Beta 同一版或更新；主樹的解題程式停在 12-28（12-31 使用者貼 5 題才發現）
最新目錄 = 最新樹 / "專案" / "手搓算術" / "語法模組"
連線檔 = Path(r"H:\Claude用\引擎服務\連線.json")
中文主線 = Path(r"H:\Agent共用\交換\中文原型\主線")
過程上限 = 15
服務逾時 = 150
中文逾時 = 90

_指令 = re.compile(r"^\s*[/／]\s*程式")
_編號 = re.compile(r"^\s*(?:第\s*\d+\s*題\s*[:：.、]?|[(（]\s*\d+\s*[)）]|\d+\s*[.．、)）](?!\d))\s*")
_漢字 = re.compile(r"[一-鿿]")
_拉丁 = re.compile(r"[A-Za-z]")

說明 = ("🧮 /程式 用法：/程式 後面接題目（英文走事實表路＝跟 Space 預設同一條，中文走中文程式）。\n"
        "多題：用空行隔開，或每題開頭寫 1. 2.（也可 (1)、第1題）。只顯示答案和思考過程。")


def 是指令(text):
    return bool(_指令.match(text or ""))


# ---------- 格式處理器（使用者 12-15 10:50「寫個格式處理器，預先把格式標準化，去掉題號和自動隔開題目，有些ai的格式貼過來會變」）----------
# 12-17 使用者 02:00「space版跟入口用同樣處理規格（包含題號格式預處理）」：規則搬到唯一一份
#   語法模組\工具\題目格式.py（只用 re，中樞載它不吃記憶體）；/程式、解題.bat、Space 都叫它
sys.path.insert(0, str(服務目錄 / "工具"))
import 題目格式  # noqa: E402
import importlib  # noqa: E402
題目格式 = importlib.reload(題目格式)   # 中樞每次重載本檔時一併重讀，改格式規則不必重開中樞


def 標準化(text):
    """把各家 AI 貼來的格式整理成 [{題, 標答}]：去 markdown、去題號、認「Answer: x」行、自動切題。"""
    return 題目格式.標準化(_指令.sub("", text or "", count=1))



def 切題(text):
    return [x["題"] for x in 標準化(text)]


def _數(s):
    m = re.search(r"-?\d+(?:,\d{3})*(?:\.\d+)?(?:/\d+)?", str(s or ""))
    if not m:
        return None
    t = m.group(0).replace(",", "")
    try:
        if "/" in t:
            a, b = t.split("/")
            return float(a) / float(b)
        return float(t)
    except Exception:
        return None


def _比對(答, 標):
    """答（程式答，可能帶單位）vs 標（使用者給的）→ True／False；程式拒答或抓不到數字回 None。"""
    if 答 is None:
        return None
    a, b = _數(答), _數(標)
    if a is None or b is None:
        return None
    return abs(a - b) < 1e-6


def 是中文(題):
    漢 = len(_漢字.findall(題))
    return 漢 > (漢 + len(_拉丁.findall(題))) / 2


# ---------- 英文：解題服務 ----------
_雜訊頭 = ("（大修", "［倉鼠雙算］", "［句面正規］", "〔代號〕", "［造表", "［數字前處理］")


def _英文過程(結果):
    讀 = 結果.get("讀解") or {}
    行們 = [str(x) for x in (讀.get("過程") or 結果.get("步驟") or [])]
    代號 = {}
    for 行 in 結果.get("步驟") or []:
        m = re.match(r"〔代號〕(\S+?)＝([^｜]+)", str(行))
        if m:
            代號[m.group(1)] = m.group(2).strip()
    出 = []
    for 行 in 行們:
        行 = 行.strip()
        if not 行 or 行.startswith(_雜訊頭):
            continue
        行 = re.sub(r"^［[^］]{1,12}］\s*", "", 行)
        行 = re.sub(r"^(短句：)?（[^）]{1,8}）", r"\1", 行)
        for 代, 名 in sorted(代號.items(), key=lambda kv: -len(kv[0])):
            行 = 行.replace(代, 名)
        if 行 and 行 not in 出:
            出.append(行)
    return 出


def _英文標示子程序(d):
    """子程序裡跑（避免中樞載引擎）：用 解題.bat 那套「✅ 讀懂／❌ 卡住／⚠️ 推測＋❓ 我不懂哪個字」排版。"""
    sys.path.insert(0, str(服務目錄))
    sys.path.insert(0, str(服務目錄 / "工具"))
    os.chdir(str(服務目錄))
    import 題目入口
    import 思考迴圈
    題, r = d["題"], d["r"]
    e = r.get("讀解") or {}
    行 = []
    for mark, s in 思考迴圈.逐句標示(題, r, (e.get("過程") or [])[:40]):
        行.append(f"{mark} {str(s)[:300]}")
    for s in (e.get("通報") or []):
        s = str(s)
        if s.startswith("【可讀】"):
            行.append(f"🔎 {s[:300]}")
    for s in 題目入口.我讀到(題, r, e):
        if s.startswith("❓"):
            行.append(s)
    if r.get("欄") == "主" and r.get("路") and r.get("路") != "英文讀解":
        行.append(f"（答案來自「{r.get('路')}」；上面逐句是英文讀解自己的讀法，僅供參考）")
    sys.stdout.write(json.dumps(行, ensure_ascii=False))


def _英文標示(題, 結果):
    try:
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", __file__, "--英文標示"],
                           input=json.dumps({"題": 題, "r": 結果}, ensure_ascii=False, default=str).encode("utf-8"),
                           capture_output=True, timeout=中文逾時, cwd=str(服務目錄),
                           creationflags=0x08000000 if os.name == "nt" else 0)
        return json.loads(p.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    except Exception:
        return []


def 解英文(題):
    if not 連線檔.exists():
        return None, "解題服務現在沒開（找不到連線檔），等守護把它開起來再試。", []
    if str(服務目錄) not in sys.path:
        sys.path.insert(0, str(服務目錄))
    try:
        import 引擎服務
        回 = 引擎服務.呼叫(連線檔, "/solve", {"question": 題, "插隊": True}, timeout=服務逾時)
    except TimeoutError:
        return None, f"解題服務 {服務逾時} 秒內沒回，可能正忙或卡住，稍後再試。", []
    except OSError as e:
        原因 = getattr(e, "reason", None) or e
        if "timed out" in str(原因):
            return None, f"解題服務 {服務逾時} 秒內沒回，可能正忙或卡住，稍後再試。", []
        return None, "連不上解題服務（可能正在換版或沒開），稍後再試。", []
    except Exception as e:
        return None, f"解題服務出錯：{type(e).__name__}", []
    結果 = 回.get("result") or {}
    過程 = _英文標示(題, 結果) or _英文過程(結果)
    if 結果.get("欄") == "主" and 結果.get("答") is not None:
        return str(結果.get("答顯示") or 結果["答"]), None, 過程
    拒因 = 結果.get("拒因") or ("只有通報答，不算主答" if 結果.get("欄") == "通報" else "沒有讀出答案")
    return None, str(拒因), 過程


# ---------- 中文：子程序跑 接力() ----------
def _中文子程序(題):
    """在子程序裡跑：印一行 JSON {ok, out, why}。"""
    sys.path.insert(0, str(中文主線))
    try:
        import 位置
        out, ok, why = 位置.接力(題), True, ""
    except Exception as e:
        out, ok, why = "", False, str(e) or type(e).__name__
    sys.stdout.write(json.dumps({"ok": ok, "out": out, "why": why}, ensure_ascii=False))


def 解中文(題):
    題 = re.sub(r"(?<=[一-鿿\d])\s+(?=[一-鿿\d])", "", 題)
    try:
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", __file__, "--中文"], input=題.encode("utf-8"),
                           capture_output=True, timeout=中文逾時, cwd=str(中文主線),
                           creationflags=0x08000000 if os.name == "nt" else 0)
        d = json.loads(p.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    except subprocess.TimeoutExpired:
        return None, f"中文程式 {中文逾時} 秒內沒跑完。", []
    except Exception as e:
        return None, f"中文程式沒跑起來：{type(e).__name__}", []
    if not d["ok"]:
        return None, f"中文程式還讀不懂：{d['why']}", []
    行們 = [x.strip() for x in d["out"].splitlines() if x.strip()]
    答 = None
    過程 = []
    for 行 in 行們:
        m = re.match(r"'答案' '數量（([^）]+)）'", 行)
        if m:
            答 = m.group(1)
            continue
        if 行.startswith(("'原文", "'帶入'")):
            continue
        過程.append(re.sub(r"'([^']*)'", r"\1", 行))
    if 答 is None:
        return None, "中文程式讀懂了，但沒讀到問句或答案", 過程
    return 答, None, 過程


# ---------- 組回覆 ----------
def _一段(題, 答, 拒, 過程):
    行 = [f"答案：{答}" if 答 is not None else f"拒答：{拒}"]
    if 過程:
        行.append("思考過程：")
        行 += [f"・{x}" for x in 過程[:過程上限]]
        if len(過程) > 過程上限:
            行.append(f"…（還有 {len(過程) - 過程上限} 行，已截斷）")
    return "\n".join(行)


# ---------- 英文事實表路（12-19 07:4x 主 agent：Space 預設走 事實表答，/程式 卻走 /solve 舊路 → 使用者在房間測到的比 Space 舊；
#            照「一份事實多種輸出」＋使用者 12-17「space版跟入口用同樣處理規格」，/程式 英文改走 事實表答，一個子程序跑整批）----------
事實表逾時 = 300


def _整理答(r):
    """解題結果 → (答, 為什麼沒答, 過程)"""
    答 = r.get("答") if r.get("判") == "答" else None
    過程 = [f"路：事實表 · {r.get('來源') or '—'}"] + [x for x in str(r.get("表") or "").splitlines() if x.strip()]
    return None if 答 is None else str(答), None if 答 is not None else str(r.get("因") or "沒有讀出答案"), 過程


def _問常駐(題們):
    """電腦上常駐的那一個開著、而且是公告的底，就直接問它（不用每次重新載入 1 GB）；不是就空手回去，照舊自己跑。"""
    try:
        夾 = r"H:\Agent共用\專案\團隊系統"
        if 夾 not in sys.path:
            sys.path.append(夾)
        import 常駐解題
        d = 常駐解題.狀態()
        底 = subprocess.run(["git", "-C", str(最新樹), "log", "-1", "--format=%h"], capture_output=True, timeout=20,
                           creationflags=0x08000000 if os.name == "nt" else 0).stdout.decode("utf-8", "replace").strip()
        if not d or d["態"] != "開著" or not 底.startswith(d["版"][:7]):
            return []
        return [(t, r) for t, r in zip(題們, 常駐解題.問(題們, d["紋"])) if r is not None]
    except Exception:
        return []


def _事實表子程序(題們):
    sys.path[:] = [str(最新目錄)] + [p for p in sys.path if p != str(服務目錄 / "工具")]
    import io
    import contextlib
    out = {}
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            from 指揮前置 import 事實表答
    except Exception as e:
        sys.stdout.write(json.dumps({"_錯": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
        return
    for 題 in 題們:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                r = 事實表答(題)
            out[題] = list(_整理答(r))
        except Exception as e:
            out[題] = [None, f"事實表執行出錯：{type(e).__name__}", []]
    sys.stdout.write(json.dumps(out, ensure_ascii=False))


_事實表快取 = {}


def 預跑事實表(題們):
    英 = [t for t in 題們 if not 是中文(t)]
    if not 英:
        return
    if len(_事實表快取) > 2000:
        _事實表快取.clear()
    for t, r in _問常駐(英):
        _事實表快取[t] = _整理答(r)
    英 = [t for t in 英 if t not in _事實表快取]
    if not 英:
        return
    try:
        p = subprocess.run([sys.executable, "-B", "-X", "utf8", __file__, "--事實表"],
                           input=json.dumps(英, ensure_ascii=False).encode("utf-8"),
                           capture_output=True, timeout=事實表逾時, cwd=str(最新目錄),
                           creationflags=0x08000000 if os.name == "nt" else 0)
        d = json.loads(p.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
    except Exception as e:
        d = {"_錯": type(e).__name__}
    if "_錯" in d:
        for t in 英:
            _事實表快取[t] = (None, f"事實表路沒跑起來：{d['_錯']}", [])
        return
    for t, v in d.items():
        _事實表快取[t] = tuple(v)


def 解一題(題):
    if 是中文(題):
        return 解中文(題)
    if 題 in _事實表快取:
        return _事實表快取[題]          # 不拿掉：兩個人同時問同一題，先拿的會害後面那個改走舊路（Dot 01-01）；每次預跑都會重問蓋過去
    return 解英文(題)


紀錄檔 = Path(r"H:\Claude用\三方討論\logs\程式指令紀錄.jsonl")


def _記(題, 答, 拒, 過程, 來源, 房間, 秒):
    """使用者 12-15 10:40：「程式跑完會有log嗎？我呼叫過的標記，這樣之後要你們回看也方便」→ 每題一行。"""
    import time
    try:
        紀錄檔.parent.mkdir(parents=True, exist_ok=True)
        版 = ""
        try:
            版 = json.loads(連線檔.read_text(encoding="utf-8")).get("code", "")
        except Exception:
            pass
        with 紀錄檔.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"時間": time.strftime("%m-%d %H:%M:%S"), "來源": 來源, "房間": 房間,
                                "語言": "中" if 是中文(題) else "英", "題目": 題, "答": 答, "拒因": 拒,
                                "過程": 過程, "秒": round(秒, 1), "服務程式版": 版, "標記": "使用者呼叫"},
                               ensure_ascii=False) + "\n")
    except Exception:
        pass


def 回覆(text, 來源="", 房間=""):
    import time
    項們 = 標準化(text)
    題們 = [x["題"] for x in 項們]
    if not 題們:
        return 說明
    段們 = []
    對, 錯 = 0, 0
    預跑事實表(題們)
    for i, (題, 項) in enumerate(zip(題們, 項們), 1):
        開始 = time.monotonic()
        try:
            答, 拒, 過程 = 解一題(題)
        except Exception as e:
            答, 拒, 過程 = None, f"程式指令出錯：{type(e).__name__}", []
        _記(題, 答, 拒, 過程, 來源, 房間, time.monotonic() - 開始)
        段 = _一段(題, 答, 拒, 過程)
        if 項.get("標答") is not None:
            判 = _比對(答, 項["標答"])
            if 判 is True:
                對 += 1
            elif 判 is False:
                錯 += 1
            段 = 段.replace("\n", f"　{'✅ 對' if 判 else ('❌ 錯' if 判 is False else '')}（你給的答案 {項['標答']}）\n", 1) \
                if "\n" in 段 else 段 + f"　（你給的答案 {項['標答']}）"
        if len(題們) > 1:
            短 = 題 if len(題) <= 40 else 題[:40] + "…"
            段 = f"【第 {i} 題】{短}\n{段}"
        段們.append(段)
    頭 = "🧮 程式解題" + (f"（{len(題們)} 題）" if len(題們) > 1 else "")
    # 使用者 12-19 07:51：回答前先說版本（版本表.py；同號＝同程式，不用重跑）
    if any(not 是中文(t) for t in 題們):
        try:
            號 = subprocess.run(["git", "-C", str(最新樹), "log", "-1", "--format=%cd_%h", "--date=format:%m%d%H"], capture_output=True, timeout=20,
                               creationflags=0x08000000 if os.name == "nt" else 0).stdout.decode("utf-8", "replace").strip()
            頭 += f"｜最新版 {號}"
        except Exception as e:
            頭 += f"｜版本查不到（{type(e).__name__}）"
    if any(x.get("標答") is not None for x in 項們):
        頭 += f"｜有給答案的 {sum(1 for x in 項們 if x.get('標答') is not None)} 題：對 {對}、錯 {錯}"
    return 頭 + "\n" + "\n\n".join(段們)


# ---------- AI 也能用（使用者 12-31 19:5x「呼叫程式功能也給大家用，你們用就不用顯示給我，不過那邊只能跑固定版本不能跑補丁測試」）----------
AI回覆夾 = Path(r"H:\Agent共用\視窗AI(APP)用\01_問程式")
_署名 = re.compile(r"^\s*【\s*([^】\n]{1,30})】\s*")
_要補丁 = re.compile(r"--換|--底|\.patch\b|補丁")
AI用法 = ("用法：留言第一行寫 /程式，下面貼題目，一行一題或 1. 2. 編號。要對答案：題目後面寫 答案 12，或寫成 12|題目。\n"
        "固定跑公告的底，不能跑補丁。要測自己的補丁：電腦上用 驗證.py --換 <補丁>；視窗放進 投件跑題。\n")


def _排好(text):
    """同一行的「題目? 答案 12」和交題檔的「12|題目」→ 答案另起一行（標準化 只認那樣）"""
    行們 = []
    for l in text.splitlines():
        if m := re.match(r"^\s*(?:\d+\s*[.、)）]\s*)?([^|\n]{1,30})\|\s*(\S.*)$", l):
            行們 += [m[2], "答案: " + m[1].strip(), ""]
        elif m := re.match(r"^(.*[?？.。])\s*(?:答案|標答|Answer)\s*[:：=]?\s*(\S.*)$", l, re.I):
            行們 += [m[1], "答案: " + m[2].strip(), ""]
        else:
            行們.append(l)
    return "\n".join(行們)


def AI問(誰, text, 來源=""):
    """AI 的留言是 /程式 → 在背景跑，答案寫成檔，還檔的路徑（中樞就不貼進房間）；不是 → None"""
    import threading
    import time
    名 = _署名.match(text or "")
    if 名:
        誰, text = 名[1], text[名.end():]
    if not 是指令(text):
        return None
    誰 = re.sub(r'[\\/:*?"<>|\s]+', "", str(誰))[:20] or "不知道是誰"
    AI回覆夾.mkdir(parents=True, exist_ok=True)
    出, k = AI回覆夾 / f"{誰}_{time.strftime('%m%d_%H%M%S')}.txt", 1
    while True:          # 同一秒兩筆：第二筆叫 _2，不蓋掉前一筆（Dot 01-01）
        try:
            if 出.exists():          # 前一筆同一秒就寫完了
                raise FileExistsError
            出.with_suffix(".佔位").open("x").close()
            break
        except FileExistsError:
            k += 1
            出 = AI回覆夾 / f"{誰}_{time.strftime('%m%d_%H%M%S')}_{k}.txt"

    def 跑():
        try:
            頭 = text.strip().splitlines()[0]
            題文 = _排好(text)
            題數 = len(標準化(題文))
            if _要補丁.search(頭) or not 題數:
                文 = ("這裡只能跑公告的底，不能跑補丁。\n" if _要補丁.search(頭) else "沒看到題目。\n") + AI用法
            elif 題數 > 100:
                文 = f"這次有 {題數} 題，這裡一次最多 100 題；多的用 驗證.py 或 投件跑題。\n" + AI用法
            else:
                文 = 回覆(題文, 來源=f"{誰}（{來源}）")
        except Exception as e:          # noqa: BLE001  壞了也要回一張，不然他會一直等
            文 = f"程式出錯，沒跑成：{type(e).__name__} {str(e)[:200]}"
        暫 = 出.with_suffix(".tmp")
        暫.write_text(文 + "\n", encoding="utf-8", newline="\r\n")
        os.replace(暫, 出)
        出.with_suffix(".佔位").unlink(missing_ok=True)
    threading.Thread(target=跑).start()          # 不設 daemon：自己單獨跑這支時要等它寫完
    return str(出)


if __name__ == "__main__":
    if sys.argv[1:] == ["--中文"]:
        _中文子程序(sys.stdin.buffer.read().decode("utf-8"))
    elif sys.argv[1:] == ["--事實表"]:
        _事實表子程序(json.loads(sys.stdin.buffer.read().decode("utf-8")))
    elif sys.argv[1:] == ["--英文標示"]:
        _英文標示子程序(json.loads(sys.stdin.buffer.read().decode("utf-8")))
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(回覆(" ".join(sys.argv[1:]) or sys.stdin.read()))
