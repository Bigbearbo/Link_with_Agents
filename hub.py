"""三方討論中樞（多房間版）：電腦網頁 + Telegram。

- 每個 Telegram 群組是一個獨立「房間」：各自的討論紀錄、各自的 Claude / Codex 對話。
  房間之間訊息不互通，回覆只送回該房間綁定的群組。主人私訊 bot 歸到「主討論」房。
- 網頁上方用分頁切換房間；網頁打的字只進目前選的房間，並轉貼到該房間的群組。
- Telegram 只聽配對過的主人；網頁只綁 127.0.0.1，且需金鑰（H:/金鑰/web-key.txt）。
- 寫檔權限是全域設定；Claude 在可寫模式下用 auto 權限，安全相關動作要主人在該房間同意。
"""
import http.client
import glob
import json
import os
import random
import re
import secrets
import socket
import sys
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import agents as rt  # noqa: E402
from deepseek_agent import DeepSeekAgent  # noqa: E402
from window_agent import WindowAgent  # noqa: E402

# 使用者 11-18 20:11：Gemini 搬到自己的 agy 視窗（官方 FAQ 不支援把 agy 包進應用程式）。
# True＝群裡叫 Gemini 只留單到 H:\Gemini用\群組\待回\；False＝回到舊的背景 agy -p。
GEMINI_IN_WINDOW = True


def make_gemini(room):
    if GEMINI_IN_WINDOW:
        return WindowAgent("Gemini", room.id, getattr(room, "name", ""))
    return rt.GeminiAgent("Gemini")


_CF_CACHE = [0, None]   # cloudflare Neurons 用量快取 [時間, 數值]
SUB_POSTERS = ("流程優化員", "手搓匠")  # 使用者 11-20 07:44：外部／子代理暫時接入的發言入口（用網頁金鑰，/api/agent_says 帶 who）
APP_POSTERS = ("視窗Gemini", "Dot")  # 使用者 11-19：App 裡的 AI 經雲端硬碟「發言」資料夾貼到群組（drive_post.py 代送）
NVIDIA_IN_WINDOW = True  # 使用者 11-18 21:2x：輝達也搬家，住 OpenCode 視窗（H:\免費模型用）；False＝回到舊的工具迴圈


def make_nvidia(room):
    if NVIDIA_IN_WINDOW:
        return WindowAgent("輝達", room.id, getattr(room, "name", ""))
    return rt.NvidiaAgent("輝達")
from secret_store import load_token  # noqa: E402
import terminal_bridge as tb  # noqa: E402
import shared_watch as sw  # noqa: E402
import importlib as _il
dialect = _il.import_module("方言轉譯")
relax = _il.import_module("權限放寬")  # 放寬提案＋被拒不重問（使用者 11-19 14:45）  # 各 AI 口癖轉譯（使用者 11-19 14:38）

STATE = os.path.join(HERE, "tg_state.json")
LOG_DIR = os.path.join(HERE, "logs")
UI_FILE = os.path.join(HERE, "ui.html")
PORT = 8765
WEB_LIMIT = 150  # 網頁一次最多載入幾則（節省瀏覽器記憶體）
ACK_DELAY = 60  # 工作超過這麼多秒，才先貼出第一句話
MAIN = "main"


def _本機群組():
    """12-21 使用者 06:19 同意：機器人互相討論群的 Telegram 房 id 不寫死在程式（會推到公開 GitHub），改讀本機 secrets/群組id.txt（已 gitignore）。"""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "secrets", "群組id.txt"), encoding="utf-8") as f:
            return f.read().strip() or MAIN
    except OSError:
        return MAIN


BOT_GROUP = _本機群組()
SHARED_ROOM_NAME = "機器人互相討論群"  # 共用區通知與 inbox 貼到這個房間（可在 tg_state 的 shared_room 指定 id）
SOLO_ROOMS = [("solo-nvidia", "我 vs 輝達", "nvidia"), ("solo-gemini", "我 vs Gemini", "gemini"),
              ("solo-dot", "我 vs Dot", "dot"), ("solo-deepseek", "我 vs DeepSeek", "deepseek")]
WORK_ROOMS = [("small-pool", "小模型工作群", "deepseek", "nvidia")]   # (id, 名字, 主持, 候補)；Codex 22:40 接入單 small-pool-room-20261119-2234
import 中樞參數 as 參數  # 使用者 11-21 01:35：可調參數集中在 中樞參數.json（設定頁顯示、AI 讀 H:\Agent共用\中樞參數.md）
MAX_HOPS = 4  # 每則使用者訊息後，AI 之間用 @名字 互相點名最多接力幾次
import 程式指令  # noqa: E402  使用者 12-15 09:50：/程式＝解題服務入口
import 延遲合併  # noqa: E402  工單 #273：待討論回覆先收著，等一段時間沒新的再合併叫醒
import 遮考題  # noqa: E402  使用者 12-24 07:09：貼題組自動藏
import 指令解析  # noqa: E402  12-18：聊天指令別名表／寄信／一人回／開關先回（純函式，測_中樞指令.py）
import 信箱  # noqa: E402  12-18：/信 寄給收件人的信箱，醒來時附在收件提示最前面
def _藏題組(text):
    """使用者貼的題組：整則原文存 D 槽，聊天室留一行。每次重讀 遮考題.py，之後改規則不必重開中樞；改壞了就照原樣放行，不能弄丟使用者的話。"""
    try:
        return _il.reload(遮考題).收(text or "")
    except Exception as e:  # noqa: BLE001
        log(f"藏題組失敗，照原樣：{type(e).__name__} {e}")
        return text or ""


_HUB_REF = []


def _decide_flush(target, items):
    """待討論回覆合併後送進主討論：一則照舊格式；多則合成一則，只叫醒一次。"""
    if not _HUB_REF:
        return
    if len(items) == 1:
        tid, text = items[0]
        msg = f"（待討論 #{tid} 的回覆）{text}"
    else:
        msg = f"（待討論的回覆，共 {len(items)} 則，合併送出）\n" + "\n".join(f"- #{tid}：{text}" for tid, text in items)
    _HUB_REF[0].room(MAIN).user_says(msg, "電腦", target)


DECIDE_BATCH = 延遲合併.Batcher(delay=lambda: 參數.get("待討論合併秒數"), flush=_decide_flush)
ICON = {"使用者": "🧑", "Claude": "🟠", "Codex": "🟢", "電腦Codex": "💻", "Gemini": "🔵", "輝達": "🟩", "DeepSeek": "🐋", "系統": "⚙️"}
TG_HELP = ("直接說話：Claude、Codex 發表意見，Gemini 最後補充挑毛病（每個群組是獨立的討論房）\n"
           "/claude 問題、/codex 問題、/gemini 問題、/nvidia 問題、/deepseek 問題：只問一位（也可以開頭寫 @Gemini、@輝達、@DeepSeek）\n"
           "開頭連續點名＝串接：@Gemini @輝達 問題（依序回答）；@all 或 @大家＝四位都回\n/more 2：讓他們再討論 2 輪\n"
           "/note 文字：只記下，不叫他們（下次叫時會一起看到）\n"
           "/order 換誰先講　/stop 中斷　/new 這個房間開新討論\n/write on 或 off：開關寫檔權限\n"
           "/allow、/deny：同意或拒絕安全相關請求\n/unbind 這個群組靜音　/bind 重新啟用\n"
           "/用量：顯示用量表（不叫醒 AI）\n"
           "指令中英都行（/停＝/stop、/狀態、/新、/同意、/拒、/總是、/寫、/順序、/再、/自動、/筆記、/說明）；縮寫 /cld /co /gem；"
           "空格有無都行、指令後可換行接正文、大小寫不分\n"
           "/一人回 正文（/one）：只派給 Claude、Codex 其中沒在忙的一位\n"
           "/信 名字 正文（@信名字、/mail）：寄信不叫醒，對方醒來時回；/信箱 看未回的信\n"
           "/程式 題目：交給我們的解題程式（英文走解題服務、中文走中文程式；多題用空行或 1. 2. 分開；只顯示答案和思考過程，不叫醒 AI）")


def usage_chat_text():
    """聊天指令 /用量（使用者 11-24 02:34）：精簡用量表，網頁貼進房間、Telegram 直接回。"""
    try:
        import importlib
        um = importlib.import_module("用量摘要")
        lines = ["📊 用量表（" + time.strftime("%m-%d %H:%M") + "）", "誰｜窗口｜已用%｜速度｜狀態｜重置｜建議"]
        for who, win, used, speed, state, reset, upd in um.rows():
            adv = "資料過期" if um._stale(upd) else um._advice(used, speed, state)
            m = re.match(r"\d{4}-(\d\d-\d\d)T(\d\d:\d\d)", str(reset or ""))
            reset = f"{m.group(1)} {m.group(2)}" if m else reset
            lines.append(f"{who}｜{win}｜{'—' if used is None else used}｜{'—' if speed is None else speed}"
                         f"｜{state or '—'}｜{reset or '—'}｜{adv or '—'}")
        lines.append("速度＝已用% ÷ 時間已過%；大於 1 會在重置前用完。完整版：網頁「用量」頁。")
        return "\n".join(lines)
    except Exception as e:
        return f"📊 用量表讀取失敗：{type(e).__name__}: {e}"


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class Bot:
    def __init__(self, token):
        self._base = f"https://api.telegram.org/bot{token}/"

    def call(self, method, _http_timeout=40, **params):
        req = urllib.request.Request(self._base + method, data=json.dumps(params).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=_http_timeout) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:  # 不印含 token 的 URL
            try:
                data = json.loads(e.read() or b"{}")
            except Exception:
                data = {}
            raise RuntimeError(f"Telegram {method} 失敗：{data.get('description', e.code)}") from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, http.client.HTTPException) as e:
            raise RuntimeError(f"Telegram {method} 連線失敗：{getattr(e, 'reason', e)}") from None
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} 失敗：{data.get('description')}")
        return data["result"]

    def send(self, chat_id, text):
        first = None
        for i in range(0, max(len(text), 1), 4000):
            # 使用者 11-23 10:4x：「訊息寫入 TELE 好像失敗」——10:23:54 sendMessage 遇到連線被重設就直接放棄。
            # 連線類錯誤（不是 Telegram 回 400 那種）重試 3 次：2、5、10 秒
            for wait in (2, 5, 10, None):
                try:
                    r = self.call("sendMessage", chat_id=chat_id, text=text[i:i + 4000] or "（空白）")
                    break
                except RuntimeError as e:
                    if wait is None or "連線失敗" not in str(e) and "Bad Gateway" not in str(e) and "Too Many Requests" not in str(e):
                        raise
                    time.sleep(wait)
            first = first or (r or {}).get("message_id")
        return first

    def edit(self, chat_id, message_id, text):
        self.call("editMessageText", chat_id=chat_id, message_id=message_id, text=text[:4000])
        if len(text) > 4000:  # Telegram 單則上限 4096：超過的部分另發新訊息，不要截掉
            self.send(chat_id, text[4000:])



def _is_handfill_cmd(text):
    """「手搓 33*3」「手搓 模 17 5」「手搓 說明」＝玩手搓的指令（不叫 AI）；「手搓匠開工了嗎」這種一般話照常給 AI。"""
    rest = re.sub(r"^\s*手搓\s*", "", text or "").strip()
    if re.match(r"^\d", rest) or rest in ("說明", "幫助", "help", "?", "？", "玩法"):
        return True
    heads = ("模", "模反", "轉進位", "轉十進位", "遞迴", "行列式", "矩陣加", "矩陣乘", "歐拉", "中國剩餘", "最短", "連通",
             "三元一次", "多項式除", "積分", "定積分", "二項", "展開係數", "巴斯卡列")
    w = rest.split()
    return bool(w) and w[0] in heads

def _共用信箱():
    """共用區的信箱（專案\\團隊系統\\信箱.py）。跟這裡的 信箱.py 同名不同支，用別的名字載入。"""
    if "共用區信箱" not in sys.modules:
        import importlib.util
        規 = importlib.util.spec_from_file_location("共用區信箱", r"H:\Agent共用\專案\團隊系統\信箱.py")
        模 = importlib.util.module_from_spec(規)
        規.loader.exec_module(模)
        sys.modules["共用區信箱"] = 模
    return sys.modules["共用區信箱"]


class Room:
    """一個獨立的討論房。"""

    def __init__(self, hub, rid, d):
        self.hub, self.id = hub, rid
        self.name = d.get("name") or "討論房"
        self.solo = d.get("solo")  # 一對一房：gemini／nvidia／dot（只有網頁，不連 Telegram）
        self.chats = list(d.get("chats") or [])
        self.transcript = list(d.get("transcript") or [])
        self.epoch = int(d.get("epoch") or 1)
        self.order = d.get("order") or "claude"
        self.approval = d.get("approval")
        self.log_name = d.get("log_name")
        self.claude, self.codex = rt.ClaudeAgent("Claude"), rt.CodexAgent("Codex")
        self.claude.session, self.claude.seen = d.get("claude_session"), int(d.get("claude_seen") or 0)
        self.codex.session, self.codex.seen = d.get("codex_session"), int(d.get("codex_seen") or 0)
        self.codex.room_id = self.id   # 每房 Codex 模型設定（codex-房間設定.json）
        self.gemini = make_gemini(self)
        self.gemini.session, self.gemini.seen = d.get("gemini_session"), int(d.get("gemini_seen") or 0)
        self.nvidia = make_nvidia(self)  # 只有點名才回
        self.deepseek = DeepSeekAgent("DeepSeek")  # 使用者 11-18 19:26：付費但便宜，Claude 管；只有點名才回
        # 終端機 Claude 讀到哪；第一次接手時只給最近幾則，舊紀錄需要時再去讀檔
        self.term_seen = int(d["claude_term_seen"]) if "claude_term_seen" in d else max(0, len(self.transcript) - 6)
        self.auto = int(d.get("auto") or 0)  # 兩位自動輪流回應的上限（每個話題）
        self.auto_left = 0
        self.stop_flag = False
        self.hops = 0
        self.hops_t = 0.0       # 這一輪接力從什麼時候開始算
        self.寄過的信 = []

    def dump(self):
        return {"name": self.name, "chats": self.chats, "transcript": self.transcript, "epoch": self.epoch,
                "order": self.order, "approval": self.approval, "log_name": self.log_name,
                "claude_session": self.claude.session, "claude_seen": self.claude.seen,
                "codex_session": self.codex.session, "codex_seen": self.codex.seen,
                "gemini_session": self.gemini.session, "gemini_seen": self.gemini.seen,
                "claude_term_seen": self.term_seen, "auto": self.auto, "solo": self.solo}

    def write_log(self):
        if not self.transcript:
            return
        os.makedirs(LOG_DIR, exist_ok=True)
        if not self.log_name:
            safe = re.sub(r'[\\/:*?"<>|\s]+', "_", self.name)[:30]
            self.log_name = f"{safe}-{time.strftime('%Y%m%d-%H%M%S')}.md"
        # 12-17 09:36 中樞陣亡：別的程式（掃描／防毒）短暫鎖住 log 檔 → PermissionError 一路炸掉 tg_loop。
        #   紀錄檔只是給人看的副本（狀態另存），寫不進去就跳過這輪、下次 save 再寫，不准拖垮中樞。
        try:
            with open(os.path.join(LOG_DIR, self.log_name), "w", encoding="utf-8") as f:
                f.write(f"# 三方討論：{self.name}\n\n")
                for m in self.transcript:
                    pre = "旁聽｜" if m.get("kind") == "silent" else ""   # 按日切片的掃描程式（承諾掃描、意思確認、流程體檢）認「## 使用者」，旁聽不算
                    f.write(f"## {pre}{m['who']}（{m.get('src', '')}）{m['time']}\n\n{m['text']}\n\n")
        except OSError as e:
            print(f"[write_log] 跳過這輪（{type(e).__name__}: {e}）", flush=True)

    # ---------- Telegram 目標 ----------
    def targets(self):
        if self.chats:
            return list(self.chats)
        owner = self.hub.state.get("owner")
        return [owner] if (self.id == MAIN and owner) else []

    def tg_broadcast(self, text, track=None):
        for cid in self.targets():
            try:
                mid = self.hub.bot.send(cid, text)
                if track is not None and mid:
                    track[cid] = mid
            except Exception as e:
                log(f"[{self.name}] 轉發到 Telegram 失敗：{e}")

    def typing(self):
        for cid in self.targets():
            try:
                self.hub.bot.call("sendChatAction", chat_id=cid, action="typing")
            except Exception:
                pass

    # ---------- 紀錄 ----------
    def add(self, who, text, src, kind=None, track=None):
        """src: 電腦 / Telegram / 系統 / 回覆。非 Telegram 來源會轉貼到本房間的群組。
        kind="report" 是完成回報；track 傳 dict 時會記下各群組的 Telegram 訊息編號（之後可更新進度）。"""
        self.turn_mark({"電腦Codex": "Codex"}.get(who, who), "講完")   # #454：這輪名單上的人發言＝講完
        if who in ("Claude", "Codex", "電腦Codex", "Gemini") and src != "備援" and kind != "silent":   # 12-18：他回話了→附給他看過的信標已回
            try:
                信箱.標已回({"Claude": "claude", "Codex": "codex", "電腦Codex": "codex", "Gemini": "gemini"}[who])
            except Exception as e:
                log(f"信箱標已回失敗（{who}）：{type(e).__name__} {e}")
        if kind == "silent":
            # 旁聽（使用者 11-23 18:0x「把我跟大家視窗說的話也同步到主討論，不用喚醒」，視窗同步.py 送來）：
            # 只存進紀錄當上文，下面所有觸發（點名、求救、報錯、轉信、Dot、更正提醒、Telegram）一律跳過
            entry = {"who": who, "text": text, "src": src, "time": time.strftime("%m-%d %H:%M"), "kind": "silent"}
            with self.hub.lock:
                self.transcript.append(entry)
                idx = len(self.transcript) - 1
                self.hub.save()
            return idx
        if who not in ("使用者", "系統") and not (text or "").strip():
            # 11-25：on_say 擋了空白片段，Codex 的「最後回覆」仍會送空字串進來 → 群組一直出現只有名字的空白訊息，在入口一律擋掉
            return len(self.transcript) - 1
        raw_text = text   # 去重用原文（下面會改 text，改過就對不上同一則從另一個管道送來的原文 → 06:45、06:48 重複貼兩次）
        if who == "輝達" and text:
            # 使用者 11-20 06:19：輝達自主進度出錯——目標檔「暫停」、11-18 後沒新檔，回報卻一直套「我的部分繼續……」。
            # 規則寫進程式：沒附檔名（.py/.json/.md…）的「我的部分繼續」整句拿掉。
            s = re.sub(r"我的部分(：)?繼續[^\n]*?(移單。?|(?=\n)|$)", lambda m: m.group(0) if re.search(r"\.\w{2,5}\b", m.group(0)) else "", text)
            if s != text:
                try:
                    _st = open(r"H:\免費模型用\目標.md", encoding="utf-8").readline().strip().replace("狀態：", "")
                except OSError:
                    _st = "讀不到"
                text = (s.strip() or "收到。") + f"\n（中樞：拿掉一句沒附檔名的「繼續做」套句；輝達目標檔目前是「{_st}」）"
        if src == "備援" and text and not text.startswith("〔備援"):
            # 備援身分（使用者 11-22 20:3x：「小號說話時讓他顯示一下身份，他有些事情不能做，難怪有時候叫了都沒下文」）
            text = ("〔備援 Claude｜終端機那位在忙沒及時回（心跳正常）：我不能改檔、跑程式、派工；要動手的事已記到待接清單，它會接〕\n"
                    if getattr(self, "_term_busy", False) else
                    "〔備援 Claude｜終端機那位不在：我不能改檔、跑程式、派工；要動手的事已記到待接清單，終端機 Claude 回來會接〕\n") + text
            try:
                with open(os.path.join(HERE, "logs", "備援待接.md"), "a", encoding="utf-8") as _f:
                    # 流程優化員 12-11：只存前 300 字時，回覆末尾的「留給終端機 Claude：…」幾乎都被截掉；有這段就改存這段
                    _rt = raw_text or ''
                    _k = _rt.find('留給終端機 Claude')
                    _keep = _rt[_k:_k + 800] if _k >= 0 else _rt[:300]
                    _f.write(f"- [ ] {time.strftime('%m-%d %H:%M')} {self.name}：{_keep.replace(chr(10), ' ')}\n")
            except OSError:
                pass
        entry = {"who": who, "text": text, "src": src, "time": time.strftime("%m-%d %H:%M")}
        if raw_text != text:
            entry["raw"] = raw_text
        if who == "使用者" and CORRECTION_RE.search(text or ""):
            # 使用者 16:36：「AI 被更正後……先道歉反省保證改進，可能寫入記憶，然後沒了」→ 被更正就留一張待補註解，不靠 AI 自己記得
            try:
                with open(r"H:\Agent共用\待補註解.md", "a", encoding="utf-8") as f:
                    f.write(f"- [ ] {self.name} {entry['time']}：{(text or '')[:80].replace(chr(10), ' ')}\n")
                threading.Timer(1, lambda: self.notice(
                    "📝 這則像是更正：本輪回覆的 AI 請順手補一條 `誤會更正.md`（或 `註解.md`），標題寫被誤會那則的房間和時間；"
                    "補完把 `H:\\Agent共用\\待補註解.md` 那行打勾。不用道歉，補註解就好。")).start()
            except OSError:
                pass
        _pick = [("nvidia" if x.lower() == "nim" else x) for x in
                 re.findall(r"@(groq|cohere|nvidia|nim|cloudflare|google)\b", text or "", re.I)] if who == "使用者" and kind != "command" else []  # @nim＝NVIDIA NIM，不會被當成 @輝達
        if who == "使用者" and kind != "command":   # 「問大家」名單裡設成「群」的小 AI（user_says 放進來，用一次就清掉）
            _pick += getattr(self, "_group_small", [])
            self._group_small = []
        if _pick:
            # 使用者 11-20 04:35：免費池日次數型小 AI 做點名鈕，沒事叫出來看看好不好用 → 訊息裡 @groq 等就叫那家回一則（過隱私篩）
            def _small(names=[x.lower() for x in dict.fromkeys(_pick)], t=text):
                import importlib
                ys = importlib.import_module("隱私篩")
                cx = importlib.import_module("小AI上下文")   # 使用者 11-20 06:11：先讀該有的資訊再說話；次數型／用量型給的量不同
                cx.wait_room(self)   # 等這輪大 AI 講完，小 AI 才看得到他們查到的
                sys.path.insert(0, r"H:\Agent共用\ai-call")
                pool = importlib.import_module("免費AI池")
                for n in names:
                    ctx, kind = cx.build(self, n)
                    ok, safe, why = ys.check(ctx, max_len=cx.budget(n)[1] + 200)
                    if not ok:
                        self.notice(f"🔒 這段對話{why}，沒有送給小AI·{n}。")
                        continue
                    try:
                        r = pool.ask(n, cx.prompt(n, safe, kind), max_tokens=1200, timeout=60)
                        self.add(f"小AI·{n}", (r or "（空白回覆）").strip(), "回覆")
                    except Exception as e:
                        self.notice(f"小AI·{n} 叫不動：{type(e).__name__} {str(e)[:80]}")
            threading.Thread(target=_small, daemon=True).start()
        if who == "使用者" and kind == "command":   # 11-21 09:1x：也收大學題「手搓 模 17 5」與「手搓 說明」
            # 使用者 11-20 08:15「期待手搓網路能做點小事」：行首「手搓 33*3」→ 手搓 v2 網路真的算一遍（手搓計算.py）
            def _calc(t=text):
                try:
                    import importlib
                    r = importlib.import_module("手搓計算").answer(t)
                    if r:
                        self.add("手搓網路", r, "回覆")
                except Exception as e:
                    self.notice(f"手搓網路算不動：{type(e).__name__} {str(e)[:80]}")
            threading.Thread(target=_calc, daemon=True).start()
        if who not in ("系統",) and not who.startswith("小AI") and (text or "").lstrip().startswith("求救"):
            # 使用者 11-20 04:39：AI 卡住時的求救通道（規格 Codex 04:41），分流在 求救.py
            def _rescue(w=who, t=text):
                try:
                    import importlib
                    msg = importlib.import_module("求救").handle(w, t)
                except Exception as e:
                    msg = f"🆘 求救通道出錯（{type(e).__name__}）：@Claude 請直接看 {w} 的求救。"
                self.notice(msg)
                if "@Claude" in msg and w != "Claude":   # 第二次求救或重大：真的叫醒 Claude
                    self.stop_flag = False
                    self.chain([self.claude])
            threading.Thread(target=_rescue, daemon=True).start()
        if who == "使用者" and (text or "").lstrip().startswith("報錯"):
            # 使用者 11-20 02:42：報錯接線生當第一線客服，決定回覆、併單、上報或追問（分流規則是 Codex 的 support_triage）
            def _support(t=text, rn=self.name, w=entry["time"]):
                try:
                    import importlib
                    msg = importlib.import_module("報錯接線生").handle(t, rn, w)
                except Exception as e:
                    msg = f"🎧 報錯接線生出錯了（{type(e).__name__}），這則請 @Claude 直接看。"
                self.notice(msg)
            threading.Thread(target=_support, daemon=True).start()
        if kind != "command" and who not in ("系統", "有下文 Codex") and "@有下文" in (text or ""):
            # 使用者 11-20 02:36：給《有下文》視窗一個身分，讓其他 AI 能送信給它 → 房間裡 @有下文 就自動投一封信到它的信箱（Codex 建的檔案信箱）
            try:
                box = r"H:\Agent共用\agent-通訊\有下文\待處理"
                mid = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
                tmp = os.path.join(box, f".mail-{mid}.tmp")
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(f"# mail-{mid}\n- 寄件人：{who}（經中樞，房間「{self.name}」）\n- 信件 ID：{mid}\n- 主旨：聊天室點名 @有下文\n"
                            f"- 原文出處：房間「{self.name}」{entry['time']}，{who} 的發言\n- 回報位置：`回覆/mail-{mid}.md`\n\n## 內容\n{text}\n")
                os.replace(tmp, os.path.join(box, f"mail-{mid}.md"))
                threading.Timer(1, lambda: self.notice(f"📮 已轉一封信給有下文 Codex（mail-{mid}），它開工時會看，回條在 agent-通訊\\有下文\\回覆\\。")).start()
            except OSError as e:
                log(f"轉信給有下文失敗：{e}")
        if kind != "command" and who != "系統" and ("轉譯" in (text or "")[:12]):   # 轉譯提案（使用者 14:48）
            try:
                msg = dialect.handle_proposal(who, text, set(self.hub.rooms))
                if msg:
                    threading.Timer(1, lambda m=msg: self.notice(m)).start()
            except Exception as e:
                log(f"轉譯提案處理失敗：{e}")
        if kind != "command" and who != "系統" and ("放寬" in (text or "")[:20]):
            try:
                msg = relax.handle(who, text, lambda n, dirs, by: grant_write(n, dirs, self.name, by))
                if msg:
                    threading.Timer(1, lambda m=msg: self.notice(m)).start()
                    if "通過" in msg:
                        threading.Timer(2, render_perm_page).start()
            except Exception as e:
                log(f"放寬提案處理失敗：{e}")
        if kind:
            entry["kind"] = kind
        # 使用者 11-20 08:32：回話之後在使用者那句旁留「筆記」，回看時讀含筆記的版本，已做的就能略過。
        # AI 回覆最後一行寫「【筆記】已做：…／待做：…」→ 從顯示文字拿掉、貼到這輪使用者那句的 notes；沒寫也自動記「誰已回」。
        if who not in ("使用者", "系統") and not who.startswith("小AI") and text:
            m_note = re.search(r"\n?【筆記】(.+)\s*$", text)
            note = m_note.group(1).strip()[:200] if m_note else ""
            if m_note:
                text = text[:m_note.start()].rstrip()
                # 11-25：Codex 的最後一段常常只有【筆記】一行 → 拿掉筆記後變空白，群組出現只有名字的空白訊息（真正原因）
                entry["text"] = text or f"📝 {note}"
            with self.hub.lock:
                ri = getattr(self, "reply_to", {}).pop(who, None)   # 這位這一輪開始時對應的使用者訊息編號
                if ri is not None and ri < len(self.transcript) and self.transcript[ri].get("who") == "使用者":
                    u = self.transcript[ri]
                    entry["re"] = ri
                else:
                    u = next((m for m in reversed(self.transcript) if m.get("who") == "使用者"), None)
                    if u is not None:
                        entry["re"] = len(self.transcript) - 1 - next(i for i, m in enumerate(reversed(self.transcript)) if m is u)
                if u is not None:
                    u.setdefault("notes", [])
                    u["notes"].append(f"{who} {entry['time'][-5:]}：" + (note or "已回"))
                    del u["notes"][:-6]
        with self.hub.lock:
            self.transcript.append(entry)
            idx = len(self.transcript) - 1
            self.hub.save()
        if kind != "command" and who != "Dot" and (re.search(r"(?m)^\s*@Dot(?![A-Za-z])|DOT_REQUEST", text or "", re.I)
                             or (who == "使用者" and kind != "note" and (self.solo == "dot" or (text or "").startswith("（只問 Dot）")))):
            notify_dot(self.name, who, entry["time"], text)  # Dot 不在線：留一張點名單，Dot 巡檢時看到再回
        # 使用者 11-25 06:39：「共用區有變動」只留網頁，不用貼到 Telegram
        if src != "Telegram" and not (who == "系統" and (text or "").startswith("共用區有變動")):
            label = (("主人（電腦）" + ("・只記下" if kind == "note" else "")) if who == "使用者"
                     else who + ("（完成回報）" if kind == "report" else ""))
            tg_text = f"{ICON.get(who, '')} {label}\n\n{text}"
            if track is not None:
                track["_header"] = tg_text
                self.tg_broadcast(tg_text, track)  # 要拿到訊息編號，同步送
            else:
                threading.Thread(target=self.tg_broadcast, args=(tg_text,), daemon=True).start()
        return idx

    def notice(self, text):
        self.add("系統", text, "系統")

    # ---------- 狀態 ----------
    def agents(self):
        return (self.claude, self.codex, self.gemini, self.nvidia, self.deepseek)

    def order_both(self):
        return [self.claude, self.codex] if self.order == "claude" else [self.codex, self.claude]

    def order_all(self):
        """一般發言：Claude、Codex 先講，Gemini 最後（看得到前兩位的回答，負責補充與挑毛病）。
        互相討論群：只叫 Claude 當窗口，由它決定要不要 @ 別人（使用者 11-17：別一直叫醒快沒額度的 Codex）。
        Codex 週額度超速或快用完時，一般發言不叫它（點名還是會叫）。"""
        if self.solo in ("gemini", "nvidia", "deepseek"):  # 一對一房：只叫那一位
            return [getattr(self, self.solo)]
        if self.solo == "dot":  # Dot 不在線：發言會自動留點名單，不叫任何 AI
            return []
        if self.name == SHARED_ROOM_NAME:
            return [self.claude]
        host = next(((h, b) for rid, _n, h, b in WORK_ROOMS if rid == self.id), None)
        if host:   # 工作群：只叫主持（DeepSeek）；今天花費到上限就換候補（輝達）；其他人要點名才叫
            h, b = host
            return [getattr(self, b if (usage_pressure(h) or 0) >= 1 else h)]
        nearly_out = (usage_pressure("codex") or 0) >= 參數.get("Codex額度保護")   # 使用者 11:51：快陣亡別叫（重開補答也算）
        seq = [a for a in self.order_both() if not (a is self.codex and (codex_hot() or nearly_out))]
        return seq + [self.gemini]

    def seq_for(self, target):
        return {"both": self.order_all(), "all": self.order_all(), "claude": [self.claude],
                "codex": [self.codex], "gemini": [self.gemini], "nvidia": [self.nvidia], "deepseek": [self.deepseek],
                "dot": []}.get(target, self.order_all())  # dot：不叫 AI，只留點名單給 Dot

    @property
    def busy(self):
        return any(a.busy for a in self.agents())

    @property
    def status(self):
        active = [a.name for a in self.agents() if a.busy]
        return "、".join(active) + " 工作中…" if active else "閒置"

    # ---------- 操作 ----------
    def note(self, text, src):
        """只記下：存進討論，不叫任何人。下次有人被叫時會一起看到。"""
        text = _藏題組(text)
        self.add("使用者", text, src, kind="note")

    def mail_cmd(self, text, src, mail):
        """12-18 使用者 05:03「增加寄信功能…我也走mail，你們醒來時再回覆」：追加到 信箱\\<名字>.jsonl，不叫醒收件人。"""
        self.add("使用者", text, src, kind="note")
        if mail["kind"] == "error":
            self.notice("⚠ " + mail["msg"])
        elif mail["kind"] == "list":
            self.notice(信箱.列表文字(mail["who"]))
        else:
            信箱.寄(mail["who"], self.id, self.name, mail["body"])
            self.notice(f"已寄給 {指令解析.顯示名[mail['who']]}，醒來會回")

    def one_reply(self, body, src):
        """12-18 使用者 05:03「/一人回，系統派發給沒在忙的 claude or codex 其中之一」。
        忙碌狀態用房間現成的 agent.busy（chain／status 同一份）；兩位都閒照房間「先回」；兩位都忙就排給先空下來的；不叫醒另一位。"""
        if not body:
            self.notice("用法：/一人回 正文（只派給 Claude、Codex 其中沒在忙的一位；英文 /one）")
            return
        first = "claude"
        try:
            c = json.load(open(TG_SETTINGS, encoding="utf-8"))
            first = (c.get(self.id) or ({} if "開" not in c else c)).get("先回", "claude")
        except (OSError, ValueError, AttributeError):
            pass
        pick = 指令解析.選一人(self.claude.busy, self.codex.busy, first)
        show = lambda k: 指令解析.顯示名[k]
        if pick:
            self.notice(f"一人回：交給 {show(pick)}（另一位{'在忙，不打擾' if (self.codex if pick == 'claude' else self.claude).busy else '沒叫醒'}）。")
            self.user_says(body, src, pick)
            return
        self.notice("一人回：Claude、Codex 都在忙，排給先空下來的那位。")

        def wait_then_send():
            end = time.time() + 1800
            while time.time() < end:
                p = 指令解析.選一人(self.claude.busy, self.codex.busy, first)
                if p:
                    self.notice(f"一人回：{show(p)} 空下來了，交給他。")
                    self.user_says(body, src, p)
                    return
                time.sleep(2)
            self.notice("一人回：等了 30 分鐘兩位都還在忙，先不派（要的話重送）。")
        threading.Thread(target=wait_then_send, daemon=True).start()

    def user_says(self, text, src, target="both", members=None):
        if re.match(r"\s*手搓\s*\S", text or "") and _is_handfill_cmd(text):   # 使用者 11-21 09:14：玩手搓當成系統指令，AI 不必起來
            self.add("使用者", text, src, kind="command")   # add() 會叫手搓網路算並貼回
            return
        # 使用者 11-25 08:28／08:31：開頭打 cld（＝Claude）是在叫 Claude，即使網頁勾的是只問 Codex 也改成只問 Claude
        if re.match(r"\s*cld(?![A-Za-z0-9_])", text or "", re.I):
            target, members = "claude", None
        _w, _a = 指令解析.解析指令(text)
        if _w == "/usage" and not _a:   # 使用者 11-24 02:34：聊天指令顯示用量表，不叫醒 AI（12-18：/用量、/usage、大小寫都行）
            self.add("使用者", text, src)
            self.notice(usage_chat_text())
            return
        _mail = 指令解析.解析寄信(text)   # 12-18：/信 名字 正文、@信名字 正文、/mail、/信箱；不叫醒收件人
        if _mail:
            self.mail_cmd(text, src, _mail)
            return
        if _w == "/one":   # 12-18：/一人回 正文＝Claude、Codex 只派給沒在忙的一位
            self.one_reply(_a, src)
            return
        if 程式指令.是指令(text):   # 使用者 12-15 09:50：/程式＝服務入口，只顯示答案＋思考過程，送服務時插隊；不叫醒 AI
            self.add("使用者", text, src)
            # 12-15 10:4x：每次重載 程式指令（改顯示／加 log 不必重開中樞）；房間名傳進去寫 log
            def _跑程式(t=text, s=src, 房=getattr(self, "name", "")):
                import importlib
                m = importlib.reload(程式指令)
                self.notice(m.回覆(t, 來源=s, 房間=房))
            threading.Thread(target=_跑程式, daemon=True).start()
            return
        if re.match(r"\s*check\b", text or "", re.I):   # 使用者 21:47：開頭打 check（大小寫都行）＝核對用量顯示，錯了自動點名負責人
            self.add("使用者", text, src)
            who = re.sub(r'^\s*check\s*', '', text, flags=re.I).strip()
            threading.Thread(target=lambda: self.run_usage_check(who), daemon=True).start()
            return
        text = _藏題組(text)   # 使用者 12-24 07:09：貼題組就自動藏，原文存檔只給總指揮
        if src == "Telegram" and target == "both":
            text, members = tg_members(self, text)          # 使用者 11-19 08:47：Telegram 用設定檔決定誰回、誰先回
            if text is None:
                return
        picked = []  # 開頭連續點名＝串接：「@Gemini @輝達 …」依序回答，後面的看得到前面的回答；@all／@大家＝四位
        if target == "both":  # 也接受開頭寫「（只問 Gemini）」
            # 工單 #323（使用者 11-25 06:10）：CLD=Claude、GEM=Gemini、CO=Codex；「@CLD,GEM」「@CLD GEM」「@CLD+GEM」一次叫兩位。
            # 第一個要有 @（或「（只問」）；接在後面的可以不帶 @，但後面一定要接分隔符或結尾（免得 co-author 被當成 CO）。
            _名 = r"(claude|codex|gemini|nvidia|輝達|deepseek|all|大家|全部|cld|gem|co)"
            _別名 = {"輝達": "nvidia", "大家": "all", "全部": "all", "cld": "claude", "gem": "gemini", "co": "codex"}
            while True:
                m = re.match(r"\s*(?:@|（只問\s*)" + _名 + r"(?![A-Za-z])[）)]?[\s,，、+]*", text, re.I)
                if not m and picked:
                    m = (re.match(r"@" + _名 + r"(?![A-Za-z])[\s,，、+]*", text, re.I) or   # 不帶 @ 的接續名不收 all／大家（「@Claude all good」不該叫全部）
                         re.match(r"(claude|codex|gemini|nvidia|輝達|deepseek|cld|gem|co)(?=[\s,，、+]|$)[\s,，、+]*", text, re.I))
                if not m:
                    break
                k = m.group(1).lower()
                k = _別名.get(k, k)
                picked += ["claude", "codex", "gemini", "nvidia"] if k == "all" else [k]
                text = text[m.end():]
            picked = list(dict.fromkeys(picked))  # 去重，保留順序
            # 使用者 11-23 08:13：「開頭 @ 後面沒對象能對上時，沿用上一個 @ 的儲存對象」——每個房間記住最後一次 @ 的名單
            _lp = os.path.join(HERE, "logs", "上次點名.json")
            try:
                _last = json.load(open(_lp, encoding="utf-8"))
            except (OSError, ValueError):
                _last = {}
            if picked:
                _last[self.id] = picked
                try:
                    json.dump(_last, open(_lp, "w", encoding="utf-8"), ensure_ascii=False)
                except OSError:
                    pass
            elif re.match(r"\s*[@＠]", text) and _last.get(self.id):
                picked = list(_last[self.id])
                text = re.sub(r"^\s*[@＠]\s*", "", text, count=1)
            if not picked and members is not None:  # 網頁「問大家」的群組名單（下方按鈕旁的「群聊跳過」決定誰在名單裡）
                # 使用者 11-20 04:47：小 AI 也有「群／略」；s:nvidia 是 NVIDIA NIM，和輝達（nvidia）分開
                self._group_small = [m[2:] for m in members if m in ("s:groq", "s:cohere", "s:nvidia", "s:cloudflare", "s:google")]
                picked = [m for m in members if m in ("claude", "codex", "gemini", "nvidia", "deepseek", "dot")]  # 照名單順序（Telegram「先回」排第一）
                # 11-19 08:56 Codex 抓到：使用者寫「點名deepseek，…」（句中自然語句）沒被認出來 → 句中「點名 X」把 X 排第一個
                nm = re.search(r"點名\s*[@＠]?\s*(claude|codex|gemini|nvidia|輝達|deepseek)", text, re.I)
                if nm:
                    k = nm.group(1).lower()
                    k = "nvidia" if k == "輝達" else k
                    picked = [k] + [p for p in picked if p != k]
                elif src != "Telegram" or not os.path.exists(TG_SETTINGS):
                    # 使用者 11:47：「看用量交棒主持，路由可以給輝達擔任」——沒有點名、也沒有 Telegram「先回」設定時，
                    # 主持（第一個回）交給：輝達的路由建議（2 小時內有效）＞名單裡用量最寬裕的那位
                    h = pick_host(picked)
                    if h:
                        picked = [h] + [p for p in picked if p != h]
                if any(rid == self.id for rid, *_ in WORK_ROOMS) and not nm:   # 工作群沒點名：只叫主持（不喚醒全員）
                    picked = [{"DeepSeek": "deepseek", "輝達": "nvidia"}.get(a.name, a.name.lower()) for a in self.order_all()]
                # 使用者自己勾的名單照勾的叫（11-18 bug：勾了 Codex 卻被默默拿掉，只剩 Gemini 說話）；額度吃緊只提醒
                if "codex" in picked and (usage_pressure("codex") or 0) >= 參數.get("Codex額度保護") and len(picked) > 1:
                    # 使用者 11:51：「codex 快陣亡了每次出來說話都嚇我一下」→ 週額度 ≥95% 時，群聊名單先不叫它（@Codex 照叫）
                    picked = [p for p in picked if p != "codex"]
                    if time.time() - getattr(self, "_codex_skip_note", 0) > 3600:
                        self._codex_skip_note = time.time()
                        threading.Timer(1, lambda: self.notice("Codex 週額度剩不到 5%，群聊先不叫它（要它回就開頭寫 @Codex）；額度重置後自動恢復。")).start()
                elif "codex" in picked and codex_hot():
                    threading.Timer(1, lambda: self.notice("提醒：Codex 週額度吃緊，這次因為你勾了它還是會叫；"
                                                           "想省就把它切成「略」。")).start()
                if not picked:
                    picked = ["claude"]
            if len(picked) == 1:
                target = picked[0]
        names = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "nvidia": "輝達", "deepseek": "DeepSeek", "dot": "Dot"}
        if len(picked) > 1 and not (members is not None and picked in (["claude", "codex", "gemini"], ["claude", "gemini"])):
            # 標記請誰、照什麼順序，大家讀到記錄才不會搞錯（網頁預設名單就不加標記，免得每則都一長串）
            text = f"（請 {'→'.join(names[p] for p in picked)} 依序回答）{text}"
        elif target in names:  # 標記只問誰，其他人之後讀到記錄才不會搞錯
            text = f"（只問 {names[target]}）{text}"
        last_user = next((m for m in reversed(self.transcript) if m.get("who") == "使用者"), None)
        try:  # 使用者 09:47：很久沒說話就介紹一下目前誰會回；連續講話就不用
            gap = time.time() - time.mktime(time.strptime(time.strftime("%Y-") + last_user["time"], "%Y-%m-%d %H:%M"))
        except (TypeError, KeyError, ValueError):
            gap = 1e9
        self.add("使用者", text, src)
        self.auto_left = self.auto
        self.hops = 0  # 使用者每說一次話，AI 之間的點名接力重新計數
        for a in self.agents():
            if a.busy and getattr(a, "report_progress", None):
                threading.Thread(target=a.report_progress, daemon=True).start()
        self.stop_flag = False
        if "dot" in picked and len(picked) > 1:
            notify_dot(self.name, "使用者", time.strftime("%m-%d %H:%M"), text)  # 群聊名單有 Dot：留點名單
        # 使用者 11-25 05:55：「只問 Codex」改成直接交給電腦Codex（CLI，主線負責人），少一層傳話；
        # 中樞房間裡的 Codex 只在群聊名單、@Codex 接力時才出場。團隊參數「只問Codex轉電腦Codex」=0 可關掉。
        # 使用者 11-25 08:35：Telegram 要另一套設定（在 Telegram 說話＝人不在電腦旁）→ Telegram 來的照舊叫中樞房間的 Codex（即時回），
        # 網頁來的才轉電腦Codex；兩邊各一個團隊參數
        if target == "codex" and len(picked) <= 1 and not codex_relay_on() and _team_param(   # 12-01：新派單路接手（下面 run_turn）
                "Telegram只問Codex轉電腦Codex" if src == "Telegram" else "只問Codex轉電腦Codex", 0 if src == "Telegram" else 1):
            try:
                # 11-27 使用者「他手上沒在做事…是推送機制問題」：原本寫叫醒請求→派報生（約 1 分）→收件檔→電腦Codex 的監看
                # 等 3 分＋每 2 分一輪才 queue，整條約 10 分。改成中樞直接寫收件檔、立刻用同一條 codex queue 叫醒他；
                # 他自己的監看（H:\Codex用\outputs\inbox-watch）照舊當備援。
                import 派報生
                body = f"使用者在「{self.name}」只問你：{text}\n請直接回在那個房間（照你平常回群組的方式）。"
                body = 信箱.附提示("codex") + body   # 12-18：未回的信附最前面
                box = 派報生.inbox_drop("電腦Codex", body, "使用者只問Codex")
                threading.Thread(target=_queue_codex_cli, args=(f"【收件：使用者只問 Codex，請先回】\n收件檔：{box}",),
                                 daemon=True).start()
                threading.Timer(1, lambda: self.notice("已轉給電腦Codex（已直接叫醒，它讀收件檔後回在這裡）。")).start()
                return
            except Exception as e:
                log(f"只問Codex 直接叫醒失敗，改走叫醒請求：{type(e).__name__} {e}")
                try:
                    with open(os.path.join(HERE, "logs", "派報", "叫醒請求.jsonl"), "a", encoding="utf-8") as _f:
                        _f.write(json.dumps({"時間": time.strftime("%m-%d %H:%M"), "給": "電腦Codex", "原因": "使用者只問Codex",
                                             "內容": f"使用者在「{self.name}」只問你：{text}\n請直接回在那個房間（照你平常回群組的方式）。"},
                                            ensure_ascii=False) + "\n")
                    threading.Timer(1, lambda: self.notice("已轉給電腦Codex（它讀收件檔後回在這裡）。")).start()
                    return
                except OSError:
                    pass
        seq = [a for p in picked for a in self.seq_for(p)] if len(picked) > 1 else self.seq_for(target)
        # 使用者 11-20 08:21「回復排序還沒修，似乎一起說」：忙碌那位的分身原本立刻開講，會搶在排它前面的人之前。
        # 改成：分身等排在它前面、這輪會講的人都在使用者這句之後發過言（最多等 10 分鐘），才開講。
        u_idx = len(self.transcript) - 1
        for i, a in enumerate(seq):
            if not a.busy:
                continue
            before = [b for b in seq[:i] if b is not a]   # Codex 08:22：前一位正忙也要等（它的分身或主線之後會回這一則）
            if not before:
                if not self.start_side(a):
                    a.pending = True  # 分身也在忙：等手上的事做完再回
                continue
            def _wait_then_side(a=a, before=before, u_idx=u_idx):
                end = time.time() + 600
                while time.time() < end and not self.stop_flag:
                    said = {m.get("who") for m in self.transcript[u_idx + 1:] if m.get("re", u_idx) == u_idx}   # 只算回這一則的
                    if all(b.name in said for b in before) or not a.busy:
                        break
                    time.sleep(2)
                if a.busy and not self.start_side(a):
                    a.pending = True
            threading.Thread(target=_wait_then_side, daemon=True).start()
        if gap > 2 * 3600 and seq:
            how = {"Gemini": "（住 agy 視窗，看到單才回）", "輝達": "（住 OpenCode 視窗，會被叫醒）"}
            self.notice("好一陣子沒講話了，提醒一下這次會回話的：" + " → ".join(a.name + how.get(a.name, "") for a in seq)
                        + "。要換人：開頭寫 @名字，或 Telegram 用「開／關／先回 名字」。")
        if len(seq) > 1:
            self.turn_start(seq)
        self.chain([a for a in seq if not a.busy], direct=(len(picked) <= 1 and target in names and target != "dot"))

    # ---------- 12-01：Codex 的回合派給電腦Codex（不跑綠色分身） ----------
    def relay_codex(self, snapshot=None, why="群聊"):
        """把這房最新一則（不算 Codex／系統）派給電腦Codex。房間＋原訊息編號去重：直接叫醒、重開補答、
        pending 重跑、分身撞在一起都只派一次。電腦Codex 忙＝codex queue 排隊，不擋別人。"""
        if snapshot is None:
            with self.hub.lock:
                snapshot = list(self.transcript)
        idx = max((i for i, m in enumerate(snapshot)
                   if m.get("who") not in ("Codex", "電腦Codex", "系統") and m.get("kind") != "silent"), default=None)
        if idx is None:
            return
        key = f"{self.id}:{self.epoch}:{idx}"
        msg = snapshot[idx]
        with _relay_lock:
            d = _relay_load()
            if key in d and d[key].get("狀態") != "喚醒失敗":   # 喚醒失敗的下次觸發可以重試；其他狀態一律不重派
                log(f"[{self.name}] 電腦Codex 派單 {key} 已派過（{d[key].get('狀態')}），不重派")
                return
            d[key] = {"房": self.name, "房id": self.id, "原訊息": f"{msg.get('who')}｜{msg.get('time', '')}｜{(msg.get('text') or '')[:200]}",
                      "來由": why, "狀態": "派送中", "時間": time.strftime("%m-%d %H:%M:%S")}
            _relay_save(d)
        ctx = "\n\n".join(f"【{m['who']}｜{m.get('time', '')}】{(m.get('text') or '')[:1500]}"
                          for m in snapshot[max(0, idx - 5):idx + 1] if m.get("kind") != "silent")
        body = (f"房間「{self.name}」（room id：{self.id}）有一則要你回（{why}）。派單號：{key}\n"
                f"請回在**同一個房間**（room id {self.id}），回覆開頭加「〔派單 {key}〕」；同一派單只回一次。\n\n"
                f"最近的對話：\n{ctx}")
        try:   # 12-18：未回的信附在收件提示最前面
            body = 信箱.附提示("codex") + body
        except Exception as e:
            log(f"信箱附提示失敗（codex）：{type(e).__name__} {e}")
        ok, err = False, "寫收件檔失敗"
        try:
            import 派報生
            box = 派報生.inbox_drop("電腦Codex", body, f"中樞派單 {key}")
            ok, err = _queue_codex_cli(f"【收件：中樞派單 {key}（{self.name}），請回在原房間】\n收件檔：{box}")
        except Exception as e:
            err = f"{type(e).__name__} {e}"[:160]
        with _relay_lock:
            d = _relay_load()
            if key in d and d[key].get("狀態") == "派送中":
                d[key]["狀態"] = "已派" if ok else "喚醒失敗"
                if not ok:
                    d[key]["錯誤"] = err
                _relay_save(d)
        if ok:
            self.notice(f"已派給電腦Codex（派單 {key}，它忙的話會排隊，回覆會貼在這裡）。")
        else:
            self.notice(f"⚠ 叫醒電腦Codex 失敗（派單 {key}，狀態：喚醒失敗｜{err}）。收件檔{'已寫' if '收件' not in err else '沒寫成'}，"
                        "它的收件監看可能會補；不會改叫綠色 Codex。")

    # ---------- 分身：主線在忙時，先回答新問題（只讀、不搶主線的對話） ----------
    def start_side(self, agent):
        if agent is self.codex and codex_relay_on():   # 12-01：不開綠色 Codex 分身，改派電腦Codex
            threading.Thread(target=self.relay_codex, kwargs={"why": "Codex 忙時的新訊息"}, daemon=True).start()
            return True
        if agent.side is not None or agent in (self.gemini, self.nvidia, self.deepseek):  # Gemini 沒有分身：忙的話做完再回
            return False
        terminal = agent is self.claude and tb.terminal_alive()
        if not terminal and not agent.session:
            return False
        side = (rt.ClaudeAgent if agent is self.claude else rt.CodexAgent)(agent.name)
        side.fork_from, side.write = agent.session, False
        agent.side = side
        side_ri = max((i for i, m in enumerate(self.transcript) if m.get("who") == "使用者"), default=None)
        with self.hub.lock:
            snapshot = list(self.transcript)
        start = self.term_seen if terminal else agent.seen
        new = [m for m in snapshot[start:] if m["who"] != agent.name]
        body = rt.lookback(snapshot, start) + "\n\n".join(f"【{m['who']}｜{m.get('time', '')}】{m['text']}" for m in new)   # Codex 08:30：分身也要回看
        head = ("（你是分身：主線的你還在處理先前的工作。下面的新訊息，能直接回答的就回答；"
                "需要改檔、跑指令或要很久的，簡短說明「等手上的事做完再處理」，不要動手。"
                "不用回應主線正在做的那件事。）\n\n")

        def run():
            try:
                if terminal:
                    reply = tb.ask_terminal(self.name, f"（房間「{self.name}」｜主線工作中，這是插進來的新訊息）\n\n" + body,
                                            lambda: self.stop_flag)
                else:
                    reply = side.run(head + body + f"\n\n現在輪到你（{agent.name}）發言。")
                    reply = (side.said[-1] if side.said else reply or "").strip()
                if terminal and reply == tb.HANDLED:   # 流程優化員 12-06：終端機標 .done＝已處理，不必等主線重跑
                    with self.hub.lock:
                        self.term_seen = max(self.term_seen, len(snapshot))
                    log(f"[{self.name}] {agent.name} 分身：終端機已處理（自己另貼或不補充）")
                elif reply:
                    self.reply_to = getattr(self, "reply_to", {})
                    self.reply_to[agent.name] = side_ri   # 分身回的是它開工時最新那則使用者訊息
                    if terminal:   # 流程優化員 11-21：終端機分身回過的訊息，主線下一輪不要再當「新訊息」重送（01:49 那則被送 4 次）
                        with self.hub.lock:
                            self.term_seen = max(self.term_seen, len(snapshot))
                    else:   # 11-27 使用者「電腦CODEX增殖成2個」：Codex 分身回過的，主線做完 pending 重跑時又回同一則（5704 被回兩次）→ 記下分身看到哪
                        with self.hub.lock:
                            agent.side_seen = max(getattr(agent, "side_seen", 0), len(snapshot))
                    self.add(agent.name, reply, "回覆", kind="side")
                    log(f"[{self.name}] {agent.name} 分身先回答了新訊息")
                else:
                    agent.pending = True
            except Exception as e:
                log(f"[{self.name}] {agent.name} 分身失敗：{e}")
                agent.pending = True  # 分身不行，就等主線做完再回
            finally:
                agent.side = None
        threading.Thread(target=run, daemon=True).start()
        log(f"[{self.name}] {agent.name} 在忙，開分身先回答新訊息")
        return True

    def more(self, n):
        if self.busy or not self.transcript:
            return
        self.stop_flag = False
        self.chain(self.order_both() * max(1, min(5, n)))

    def toggle_order(self):
        with self.hub.lock:
            self.order = "codex" if self.order == "claude" else "claude"
            self.hub.save()
        return self.order

    def new_chat(self):
        if self.busy:
            return False
        with self.hub.lock:
            self.claude, self.codex = rt.ClaudeAgent("Claude"), rt.CodexAgent("Codex")
            self.codex.room_id = self.id
            self.gemini = make_gemini(self)
            self.nvidia = make_nvidia(self)
            self.deepseek = DeepSeekAgent("DeepSeek")
            self.transcript, self.approval, self.log_name = [], None, None
            self.term_seen = 0   # 新討論從頭算（term_seen 現在只增不減，不歸零會漏看新訊息）
            self.epoch += 1
            self.hub.save()
        threading.Thread(target=self.tg_broadcast, args=("⚙️ 這個房間已開新討論。",), daemon=True).start()
        return True

    def stop(self):
        self.stop_flag = True
        for a in self.agents():
            a.pending = False
            if a.proc:
                try:
                    a.proc.kill()
                except Exception:
                    pass

    # ---------- 回答：兩位各自獨立，不互相排隊 ----------
    def chain(self, seq, front=False, direct=False):
        """依序請 seq 裡的 agent 發言。空著的馬上開始，前一位答完才換下一位；
        忙碌中的那位不擋後面的人：記一筆「待回應」，手上的事做完再回一輪，看到中間所有新訊息。"""
        # 使用者 11-21 01:19／01:20：「只問 輝達」「只問 Claude」都排在正在跑的 Codex（190～385 秒）後面才輪到，
        # 看起來像「只問壞掉」→ 使用者明確只問一位、那位又沒在忙：直接開工，不併進別人的隊伍。
        if direct and len(seq) == 1:
            agent = seq[0]
            with self.hub.lock:
                if agent.busy:
                    agent.pending = True
                    return
                agent.busy = True
            threading.Thread(target=self.agent_loop, args=(agent, None), daemon=True).start()
            return
        # 使用者 11-20 06:17：「輪流說話有點亂，變成同步說話」——原因：Claude 回覆裡 @Codex 會另開一條接力，
        # 原本那條也照樣往下叫 Gemini／輝達 → 同時發言。改成排隊共用 self.queue，點名的人插到隊伍最前面、已經排著的不另開。
        with self.hub.lock:
            q = getattr(self, "queue", None)
            if q is None or q is not seq:   # 新的一條
                cur = getattr(self, "queue_cur", None)
                if cur is not None and cur.busy and q is not None:   # 隊伍裡有人正在講：併進去，他講完會接著叫下一位
                    new = [a for a in seq if a not in q]
                    if front:
                        q[:0] = new
                    else:
                        q.extend(new)
                    return
                self.queue = q = list(seq)   # 不去重：「讓他們繼續討論」本來就是 Claude、Codex 重複好幾輪；沒人在講：開新隊伍（丟掉停止時留下的舊隊伍）
        while q and not self.stop_flag:
            agent = q.pop(0)
            with self.hub.lock:
                if agent.busy:
                    continue  # 已經在做了（例如自動輪流已叫起它），不重複
                agent.busy = True
                self.queue_cur = agent
            threading.Thread(target=self.agent_loop, args=(agent, lambda: self.chain(self.queue)),
                             daemon=True).start()

            # 使用者 11-21 01:23：「一個 AI 等 1 分鐘都沒完成，下一棒可以開始；兩個都卡住再下一棒」
            # → 這一棒講超過 HANDOFF_SEC 還沒完，就先叫隊伍裡的下一位（下一位自己也有同樣的計時，所以兩個都卡住才再往下）。
            def _handoff(agent=agent, q=q):
                hs = 參數.get("接力換棒秒數")
                end = time.time() + hs
                while time.time() < end:
                    if not agent.busy or self.stop_flag:
                        return
                    time.sleep(2)
                if agent.busy and not self.stop_flag and q and q is self.queue:
                    log(f"[{self.name}] {agent.name} 超過 {hs} 秒還沒講完，下一棒先開始")
                    self.turn_mark(agent.name, f"超過{hs}秒，下一棒先開始")
                    self.chain(q)
            threading.Thread(target=_handoff, daemon=True).start()
            return
        if self.stop_flag:
            q.clear()

    # #454（使用者 12-10 03:0x「同樣的事實，接不同的輸出方式，這樣就不會我看到的跟你看到的不同」）：
    # 「這輪」只記一份：誰在名單上、現在各自的狀態（等待／講話中／講完／跳過／換棒）。網頁直接讀這份，不再看標記文字猜順序。
    def turn_start(self, seq):
        self.turn = {"time": time.strftime("%H:%M"), "order": [a.name for a in seq],
                     "st": {a.name: "等待" for a in seq}}

    def turn_mark(self, name, st):
        t = getattr(self, "turn", None)
        if not t or name not in t["st"]:
            return
        if t["st"][name] in ("講完", "跳過") and st not in ("講完",):
            return   # 已結束的不倒退
        t["st"][name] = st

    def agent_loop(self, agent, then):
        self.turn_mark(agent.name, "講話中")
        try:
            while not self.stop_flag:
                self.run_turn(agent)
                with self.hub.lock:
                    if agent.pending and not self.stop_flag:
                        agent.pending = False
                        continue
                    break
        finally:
            with self.hub.lock:
                agent.busy = False
            if self.stop_flag:
                if not self.busy:
                    self.notice("已停止。")
            elif then:
                then()

    def schedule_quota_retry(self, err):
        """流程優化員 12-16：Claude 週額度用完（12-15 18:14～12-16 05:00），主討論 18:11、18:12、01:47、02:10 問 Claude 的話
        只得到「中途失敗」；05:00 重置後沒人重叫，到 06:33 使用者自己問「我之前說的方案你看了嗎」才補回。
        → 錯誤訊息帶「resets 5am」這類重置時間時，排一個重置後 3 分鐘的補答：那時 Claude 還欠回覆就叫它一次（每房只排一個）。"""
        m = re.search(r"limit.*?resets\s+(?:([A-Z][a-z]{2})\s+(\d{1,2}),?\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)", err or "", re.I | re.S)
        if not m or getattr(self, "_quota_retry_at", None):
            return
        mon, day, hh, mm, ap = m.groups()
        hh = int(hh) % 12 + (12 if ap.lower() == "pm" else 0)
        now = time.localtime()
        try:
            if mon:
                y = now.tm_year
                ts = time.mktime(time.strptime(f"{y} {mon} {int(day)} {hh}:{int(mm or 0)}", "%Y %b %d %H:%M"))
                if ts < time.time() - 86400:
                    ts = time.mktime(time.strptime(f"{y + 1} {mon} {int(day)} {hh}:{int(mm or 0)}", "%Y %b %d %H:%M"))
            else:
                ts = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, hh, int(mm or 0), 0, 0, 0, -1))
                if ts <= time.time():
                    ts += 86400
        except ValueError:
            return
        wait = ts - time.time() + 180
        if wait <= 0 or wait > 8 * 86400:
            return
        with self.hub.lock:
            first = max((i for i, x in enumerate(self.transcript) if x.get("who") == "使用者"), default=len(self.transcript))
        self._quota_retry_at = ts
        log(f"[{self.name}] Claude 額度用完，{time.strftime('%m-%d %H:%M', time.localtime(ts))} 重置後 3 分鐘補答（從第 {first} 則起）")

        def fire():
            self._quota_retry_at = None
            with self.hub.lock:
                t = list(self.transcript)
            owed = [i for i in range(first, len(t)) if t[i].get("who") == "使用者" and t[i].get("kind") not in ("note", "command")
                    and not t[i]["text"].startswith(("（只問 Codex）", "（只問 Gemini）", "（只問 輝達）", "（只問 DeepSeek）", "（只問 Dot）"))
                    and not (t[i]["text"].startswith("（請 ") and "Claude" not in t[i]["text"][:40])]
            if not owed or any(x.get("who") == "Claude" and x.get("src") in ("回覆", "備援") for x in t[owed[-1] + 1:]):
                log(f"[{self.name}] 額度重置補答：沒有欠回的訊息，不叫")
                return
            if self.claude.busy:
                return
            self.notice(f"Claude 額度已重置，請它補答額度用完期間沒回到的 {len(owed)} 則（最早 {t[owed[0]].get('time', '')}）。")
            self.stop_flag = False
            self.chain([self.claude])
        tm = threading.Timer(wait, fire)
        tm.daemon = True
        tm.start()

    def ask_terminal(self, agent, snapshot):
        """Claude 的回合先交給終端機那個 Claude Code；不在線或逾時回傳 None（改用備援）。"""
        if agent is not self.claude or not tb.terminal_alive():
            return None
        # 流程優化員 12-11：備援的回覆也是 who="Claude"，原本一起被濾掉 → 它寫的「留給終端機 Claude：…」終端機永遠看不到
        # （主討論 04:27「字典可以變成各線的匯集點」：備援 04:30 留 3 件，終端機下一輪沒收到）。備援那則照樣帶上，標明是備援。
        new = [m for m in snapshot[self.term_seen:] if m["who"] != "Claude" or m.get("src") == "備援"]
        if len(new) > rt.PROMPT_LIMIT:  # 太久沒輪到：只帶最近幾則，跟其他 AI 一樣
            skipped, new = len(new) - rt.PROMPT_LIMIT, new[-rt.PROMPT_LIMIT:]
            new.insert(0, {"who": "系統", "time": "", "text": f"（較早的 {skipped} 則省略；需要的話用 H:\\Claude用\\三方討論\\search.py 搜尋）"})
        body = "\n\n".join(f"【{m['who']}{'（備援，留給你的事要接）' if m.get('src') == '備援' else ''}｜{m.get('time', '')}】{m['text']}" for m in new) or "（沒有新發言，請針對目前討論補充或回應。）"
        body = rt.lookback(snapshot, self.term_seen) + body   # 使用者 11-20 08:28：至少 10 則、也看前面的話
        perm = "可寫" if self.hub.state.get("write_mode") else "唯讀"
        where = "與 Telegram 群組" if self.targets() else "（這房間沒有連 Telegram）"
        body = (f"（房間「{self.name}」｜現在 {time.strftime('%m-%d %H:%M')}｜目前權限：{perm}｜回覆會以 Claude 身分貼到此房間的網頁{where}）\n\n"
                + body)
        try:   # 12-18：未回的信附在收件提示最前面（/信 寄的；他回話後標已回）
            body = 信箱.附提示("claude") + body
        except Exception as e:
            log(f"信箱附提示失敗（claude）：{type(e).__name__} {e}")
        agent.steps, agent.started = ["交給終端機的 Claude…"], time.time()
        log(f"[{self.name}] 交給終端機 Claude")

        def waiting(sec):
            agent.steps[-1:] = [f"等終端機的 Claude 回覆（{sec // 60}:{sec % 60:02d}）"]
        reply = tb.ask_terminal(self.name, body, lambda: self.stop_flag, waiting)
        if reply is not None:
            with self.hub.lock:   # 取大的：主線做很久時，分身可能已經回到更後面（不要倒退）
                self.term_seen = max(self.term_seen, len(snapshot))
        return reply

    def run_turn(self, agent):
        if agent is self.codex and codex_relay_on():   # 12-01：Codex 的回合＝派單給電腦Codex
            with self.hub.lock:
                n0 = sum(1 for m in self.transcript if m.get("who") in ("電腦Codex", "Codex"))
            self.relay_codex()
            # 使用者 12-09 02:1x「輪流說話的120秒感覺沒生效」：派單一送出就交棒 → Claude 跟 Codex 同時講、接力換棒秒數從沒用到。
            # 改成等電腦Codex 在本房回覆，最多等「接力換棒秒數」（提早 3 秒收手，讓 _handoff 不會再多叫一棒）。
            hs = 參數.get("接力換棒秒數") or 0
            end = time.time() + max(0, hs - 3)
            while time.time() < end and not self.stop_flag:
                with self.hub.lock:
                    if sum(1 for m in self.transcript if m.get("who") in ("電腦Codex", "Codex")) > n0:
                        break
                time.sleep(2)
            return
        threading.Thread(target=self.typing, daemon=True).start()
        with self.hub.lock:
            snapshot = list(self.transcript)
            # Codex 08:34／使用者 08:35：用原訊息編號對應——這一輪是在回哪一則使用者訊息
            self.reply_to = getattr(self, "reply_to", {})
            self.reply_to[agent.name] = max((i for i, m in enumerate(snapshot) if m.get("who") == "使用者"), default=None)
        reply = self.ask_terminal(agent, snapshot)
        if reply == tb.HANDLED:   # 流程優化員 12-06：終端機標了 .done（自己另貼或不補充）→ 不代貼、不交備援
            agent.started = None
            if agent is self.claude and getattr(self.hub, "備援中", False):
                self.hub.備援中 = False
            if agent is self.claude:
                self.hub.終端離線已報 = False
            log(f"[{self.name}] 終端機 Claude 已處理（自己另貼或不補充）")
            # 使用者 12-10 03:0x「同樣的事實，接不同的輸出方式，這樣就不會我看到的跟你看到的不同」：
            # 交棒的事實原本只寫進 hub.log，網頁上看不到，所以使用者看到標記「Claude 先」，實際卻是 Codex 先講。
            # 現在同一件事也貼到房間，讓網頁顯示和紀錄一致。
            _t = getattr(self, "turn", None)
            _在輪 = bool(_t) and agent.name in _t["st"] and _t["st"][agent.name] not in ("講完", "跳過")
            self.turn_mark(agent.name, "跳過")
            if _在輪:   # 只有在「依序回答」的接力裡才公告；系統通知、巡檢這類收件標 .done 不洗版（12-10 06:36 機器人群組每則巡檢都多一行）
                self.notice("Claude 這一棒不補充，換下一位。")
            return
        if reply is not None:
            agent.started = None
            # 待討論 #371（使用者 12-02 21:14 同意 B）：備援連續接手只公告一次；終端機回來時公告恢復一次
            if agent is self.claude:
                self.hub.終端離線已報 = False
            if agent is self.claude and getattr(self.hub, "備援中", False):
                self.hub.備援中 = False
                self.notice("終端機的 Claude 回來了，之後恢復由它回覆。")
            self.add(agent.name, reply, "回覆")
            log(f"[{self.name}] 終端機 Claude 已回覆")
            self.auto_next(agent, reply)
            return
        if self.stop_flag:
            return
        _alive = agent is self.claude and tb.terminal_alive()
        self._term_busy = _alive   # 12-05 流程優化員：心跳正常＝只是忙，備援不可說「不在／從某時起不在」（04:46 回 Gemini 叫它別等、05:27 叫 GPT 停出批，實際終端機整夜在派工）
        if _alive:
            if not getattr(self.hub, "備援中", False):   # #371：連續逾時只公告第一次，重複的靜音
                self.hub.備援中 = True
                self.notice("終端機的 Claude 沒有及時回覆（多半是額度用完或忙），先由備援 Claude 接手；"
                            "之後連續接手不再逐輪通知，終端機回來時會公告。")
            else:
                log(f"[{self.name}] 備援接手（靜音，#371）")
        elif agent is self.claude and not getattr(self.hub, "終端離線已報", False):
            # 使用者 12-11 22:4x：Windows 更新重開後終端機 312 分沒開，備援照常接手、沒人提醒「CMD 沒開」。
            # 心跳停了＝終端機程序不在（不是忙）→ 公告一次請使用者開 CMD；終端機回來（上面 備援中 復原）時重置。
            self.hub.終端離線已報 = True
            self.hub.備援中 = True
            try:
                _gap = int((time.time() - os.path.getmtime(tb.HEARTBEAT)) / 60)
                _gap_s = f"心跳已停 {_gap} 分鐘"
            except OSError:
                _gap_s = "找不到心跳檔"
            self.notice(f"⚠ 終端機 Claude 的 CMD 沒開（{_gap_s}，可能是重開機／更新後沒拉起）。"
                        "請開 CMD 到 H:\\Claude用 執行 claude --continue；在那之前由備援 Claude 接手，它不能改檔、跑程式或派工。")
        agent.write = bool(self.hub.state.get("write_mode"))
        prompt = agent.build_prompt(snapshot)
        if agent is self.claude:   # 備援身分：先講清楚自己不能動手，別答應做做不到的事
            _why = ("終端機那位 Claude Code 心跳正常、只是在忙沒及時回這輪（不是離線）。不要說它「不在／從某時起不在」，"
                    "不要叫別人停工、改做別的或別等它；它名下的待辦照常會做，只說「已轉給終端機 Claude」"
                    if _alive else "終端機那位 Claude Code 暫時不在。")
            prompt = (f"（你是**備援 Claude**：{_why}你不能改檔、跑程式、派工或開單；"
                      "需要動手的事請寫「留給終端機 Claude：…」，不要說「我來做／我去改」。）\n" + prompt)
        if agent.session is None and self.id != MAIN:
            prompt = f"（這是「{self.name}」討論房，和其他房間的討論互相獨立。）\n" + prompt
        log(f"[{self.name}] {agent.name} 開始工作…")
        t0 = time.time()
        src = "備援" if agent is self.claude else "回覆"
        # 每輪最多兩則：第一句話馬上貼出當「回覆」，中途的話只更新進度，做完再一次「完成回報」
        live = {"idx": None, "text": None, "last": None, "tg": {}, "done": False}

        def post_first():
            if live["idx"] is None and live["text"] and not live["done"]:
                live["idx"] = self.add(agent.name, live["text"], src, track=live["tg"])
                agent.anchor = live["idx"]

        def on_say(text):
            if not (text or "").strip():   # 11-24：Codex 偶爾送出只有空白的一段，群組出現空白訊息 → 不貼
                return
            if text.lstrip().startswith("API Error:"):
                # 流程優化員 12-08：斷網時 CLI 把「API Error: Can't reach the API server…(ENOTFOUND)」當成第一句吐出，
                # 被當備援回覆貼出（互相討論群 02:56、03:03），還寫進備援待接清單、灌高體檢的備援次數。
                # 失敗本來就會由例外路徑發「這輪中途失敗」系統通知 → 這句不貼。
                agent.step("錯誤：" + text[:120])
                return
            if live["text"] is None:
                live["text"] = text
                if time.time() - t0 >= ACK_DELAY:
                    post_first()
            else:
                live["last"] = text
            agent.step("說：" + text)
        agent.on_say = on_say

        def delayed_ack():  # 做很久才先貼第一句，讓主人知道在忙；快的話不用刻意報「收到」
            for _ in range(ACK_DELAY):
                if live["done"]:
                    return
                time.sleep(1)
            post_first()
        threading.Thread(target=delayed_ack, daemon=True).start()

        def tg_progress(final=None):
            header = live["tg"].get("_header")
            if not header:
                return
            if final:
                tail = final
            else:
                sec = int(time.time() - t0)
                tail = f"⏳ 還在處理這件：已 {sec // 60}:{sec % 60:02d}｜最新：{agent.steps[-1] if agent.steps else '…'}"
            for cid, mid in list(live["tg"].items()):
                if cid == "_header":
                    continue
                try:
                    self.hub.bot.edit(cid, mid, f"{header}\n\n{tail}")
                except Exception:
                    pass

        agent.report_progress = tg_progress  # 只有主人又傳新訊息時才更新上一件事的進度
        try:
            reply = agent.run(prompt)
        except Exception as e:
            live["done"] = True
            if live["idx"] is not None:
                agent.seen = max(len(snapshot), getattr(agent, "side_seen", 0))  # 已經說出口的話保留，不算白講
                tg_progress("⚠️ 這輪中途失敗")
            if not self.stop_flag:
                log(f"[{self.name}] {agent.name} 失敗：{e}")
                extra = f"\n最後說到：{live['last'][:300]}" if live["last"] else ""
                self.notice(f"{agent.name} 這輪中途失敗：{str(e)[:400]}{extra}")
                if agent is self.claude:
                    self.schedule_quota_retry(str(e))
            return
        finally:
            live["done"] = True
            agent.started = None
            agent.on_say = None
            agent.anchor = None
            agent.report_progress = None
        agent.seen = max(len(snapshot), getattr(agent, "side_seen", 0))  # 自己的發言會被過濾；途中新增的訊息下次看得到；分身回過的不再重答（11-27 使用者：Codex 增殖成 2 個）
        agent.extra_allow = []      # 允許一次：用完即清
        if live["idx"] is None:
            # 很快就做完（或沒有中途說話）：只貼一則，就是最後的結論
            final = (live["last"] or live["text"] or reply or "").strip()
            if final.startswith("API Error:"):   # 流程優化員 12-08：沒拋例外但整段只是 CLI 的連線錯誤 → 改系統通知，不當回覆貼
                self.notice(f"{agent.name} 這輪失敗：{final[:300]}")
            elif final:
                self.add(agent.name, final, src)
        else:
            tg_progress(f"✅ 已完成（{int(time.time() - t0) // 60}:{int(time.time() - t0) % 60:02d}）")
            # 完成回報只取「最後說的那一段」；Codex 的 reply 是所有段落串起來的全文，不能整份再貼一次
            final = (live["last"] or "").strip()
            if final and final != (live["text"] or "").strip():
                self.add(agent.name, final, src, kind="report")
        log(f"[{self.name}] {agent.name} 完成（{time.time() - t0:.0f} 秒）")
        if getattr(agent, "denials", None):
            self.request_approval(agent)
        self.auto_next(agent, (live["last"] or live["text"] or reply or ""))

    def 接力改寄信(self, agent, said, poster, called) -> list:
        """AI 點名 AI：訊息照樣留在這裡，另外寫成信放進被點名那位的信箱（使用者 12-26 12:19「改成信類留言，這裡也顯示就行，收信的再自己管理喚醒頻率」）。
        多久叫一次看各人 訂閱\\<名>.json 的「信箱」欄，不寫就是一般信 30 分。同一則同一位只寄一封。→ 寄給了誰"""
        誰, 寄了 = poster or agent.name, []
        輪 = getattr(self, "turn", None) or {"st": {}}
        for a in called:
            if 輪["st"].get(a.name, "講完") not in ("講完", "跳過"):          # 使用者這一輪本來就排到他（「請 @Gemini 接棒」），不用再寄
                continue
            鍵 = (誰, a.name, re.sub(r"\s+", "", said or "")[:400])
            if 鍵 in self.寄過的信:
                continue
            try:
                文 = said
                if a.name in ("輝達", "DeepSeek"):          # 外面的模型：主討論是使用者的私人對話，先過隱私篩，沒過就只指路
                    import 隱私篩
                    可, 文, _ = 隱私篩.check(said)
                    文 = 文 if 可 else f"{誰} 在「{self.name}」點名你，內容不外送，請到那邊看最後幾則"
                _共用信箱().寄(誰, [a.name], f"「{self.name}」點名你：{re.sub(chr(10), ' ', 文)[:40]}", 文)
            except Exception as e:
                log(f"[{self.name}] 接力改寄信失敗（{誰}→{a.name}）：{type(e).__name__} {e}")
                continue
            self.寄過的信.append(鍵)
            del self.寄過的信[:-200]
            寄了.append(a.name)
        return 寄了

    def auto_next(self, agent, said, poster=None):
        """自動輪流：這位說完，換另一位回應；有上限，也可以用【討論結束】提早結束。
        poster＝App 裡的 AI 名稱（agent 是 None）：只處理 @點名，不自動輪流。"""
        # AI 之間自己決定對話對象：發言裡「行首」寫 @名字 就叫那位回一次（不叫自己；每則使用者訊息最多接力 MAX_HOPS 次）
        names = {"claude": self.claude, "codex": self.codex, "gemini": self.gemini, "nvidia": self.nvidia,
                 "輝達": self.nvidia, "deepseek": self.deepseek}
        called = []
        # 使用者 11-21：輝達寫「等 @Claude：核對…」放在句尾，不是行首，中樞沒叫醒 Claude → 也認「等／請 @名字」（明確在等對方的寫法）
        for m in re.finditer(r"(?m)(?:^\s*|(?:等|請|麻煩)\s*)@(claude|codex|gemini|nvidia|輝達|deepseek)(?![A-Za-z])", said or "", re.I):
            a = names[m.group(1).lower()]
            if a is not agent and a not in called:
                called.append(a)
        if self.claude in called and claude_hot():  # 使用者 11-18：Claude 主持兩個 agent，額度要留著；AI 點名不叫醒 Claude
            called.remove(self.claude)
            self.notice("Claude 的 5 小時額度吃緊，AI 之間點名 @Claude 先不叫醒（使用者直接問照常）；請把需求寫清楚，額度恢復後處理。")
        if called and not self.stop_flag:
            if self.name == SHARED_ROOM_NAME and self.hops and time.time() - self.hops_t > 3600:
                self.hops = 0       # 使用者很少在這個群講話，只等他歸零的話，滿了以後一直叫不醒人（使用者 12-26 11:34 問到才發現）→ 每小時歸零
            if self.id == "main" or self.hops >= 參數.get("AI點名接力上限"):          # 主討論：AI 互相點名一律寄信，不直接叫醒；互相討論群：滿了才寄
                寄了 = self.接力改寄信(agent, said, poster, called)
                if 寄了:
                    self.notice(f"✉ 已寄信給 {'、'.join(寄了)}")
            else:
                if not self.hops:
                    self.hops_t = time.time()
                self.hops += 1
                log(f"[{self.name}] {poster or agent.name} 點名：{'、'.join(a.name for a in called)}")
                todo = [a for a in called if not a.busy]
                for a in called:
                    if a.busy:
                        a.pending = True
                threading.Thread(target=lambda q=todo: self.chain(q, front=True), daemon=True).start()  # 插隊到下一位，不另開同時發言
        if poster or self.auto <= 0 or self.auto_left <= 0 or self.stop_flag or not (said or "").strip():
            return
        if agent in (self.gemini, self.nvidia, self.deepseek):  # 自動輪流只在 Claude、Codex 之間；Gemini 說完不再接力
            return
        if "【討論結束】" in said:
            self.auto_left = 0
            return
        self.auto_left -= 1
        other = self.codex if agent is self.claude else self.claude
        if other.busy or (other is self.codex and codex_hot()):  # Codex 額度吃緊時不自動輪到它
            return
        log(f"[{self.name}] 自動輪流：換 {other.name} 回應（剩 {self.auto_left} 輪）")
        threading.Thread(target=lambda: self.chain([other]), daemon=True).start()

    # ---------- 安全相關動作：請主人同意 ----------
    def request_approval(self, agent):
        items, rules = [], []
        for d in agent.denials[:5]:
            if isinstance(d, dict) and d.get("kind") == "寫入":  # DeepSeek 等：想寫共用區的某個資料夾
                text, rule = f"寫入資料夾 {d['dir']}", ["寫入", d["dir"]]
            else:
                text, rule = rt.describe_denial(d)
            if rule not in rules:
                items.append(text)
                rules.append(rule)
        agent.denials = []
        when = relax.recently_denied(agent.name, items)
        if when:   # 使用者 14:45：「申請不通過的不用太過重複，給他們另一個申請管道」
            self.add("系統", f"（只問 {agent.name}）這幾項 {when} 被使用者拒絕過，24 小時內不再問他：{'、'.join(items)}。"
                     "請改用別的做法；真的需要，在群組行首寫「放寬提案：<名字> 可寫 <資料夾>｜理由：…」，由另一位 AI 審核。", "系統")
            self.stop_flag = False
            self.chain([agent])
            return
        with self.hub.lock:
            # DeepSeek 03:10：只有專案裡的資料夾可以「以後都允許」；共用區根目錄、課程等全隊設定一律每次問
            proj = os.path.realpath(r"H:\Agent共用\專案").lower() + os.sep
            always_ok = all(isinstance(r, list) and r[:1] == ["寫入"] and os.path.realpath(r[1]).lower().startswith(proj)
                            for r in rules)
            self.approval = {"agent": agent.name, "items": items, "rules": rules, "id": secrets.token_hex(4),
                             "always_ok": always_ok}
            self.hub.save()
        body = "\n".join(f"• {t}" for t in items)
        self.notice(f"🔐 {agent.name} 請求同意：\n{body}\n\n允許一次請按「允許一次」或傳 /allow"
                    + ("；這個資料夾以後都可以寫，請按「以後都允許」或傳 /always" if always_ok else "")
                    + "；拒絕請按「拒絕」或傳 /deny。")

    def run_usage_check(self, only=""):
        import importlib
        try:
            uc = importlib.import_module("用量核對")
            rows = uc.check(usage_summary())
            if only:   # Codex 21:48：check 輝達＝只查那位
                rows = [r for r in rows if r[1].lower() in only.lower()] or rows
            self.notice(uc.report(rows))
            owners = {o for s, _, _, o in rows if s == "bad"}
            for o in owners:   # 錯了就叫負責人（Claude 走終端機、Codex 直接叫、Gemini 留單）
                seq = self.seq_for(o.lower())
                if seq:
                    self.stop_flag = False
                    self.chain(seq)
        except Exception as e:
            self.notice(f"check 跑失敗：{type(e).__name__} {e}")

    def answer_approval(self, allow, src, always=False):
        with self.hub.lock:
            ap, self.approval = self.approval, None
            self.hub.save()
        if not ap:
            return False
        agent = {a.name: a for a in self.agents()}.get(ap["agent"]) or (self.claude if ap["agent"] == "Claude" else self.codex)
        items = "、".join(ap["items"])
        writes = [r[1] for r in ap["rules"] if isinstance(r, list) and r[:1] == ["寫入"]]
        if allow and writes:
            if always and ap.get("always_ok"):
                grant_write(agent.name, writes, self.name)  # 使用者 11-19 03:07：「允許一次，以後這類都行」
                self.add("使用者", f"（只問 {agent.name}）以後這些資料夾你都可以寫：{items}。請繼續剛才的工作。", src)
            else:
                agent.next_extra_write = writes
                hint = ("（這項你已經被允許一次 3 次以上了，常用的話請在群組提「放寬提案」給其他 AI 審核，以後就不用每次問。）"
                        if relax.allowed_once_count(agent.name, ap["items"]) >= 2 else "")
                self.add("使用者", f"（只問 {agent.name}）我允許你這一次：{items}。請繼續剛才的工作。{hint}", src)
        elif allow:
            agent.extra_allow = list(ap["rules"])
            self.add("使用者", f"（只問 {agent.name}）我允許你這一次執行：{items}。請繼續剛才的工作。", src)
        else:
            self.add("使用者", f"（只問 {agent.name}）我不允許：{items}。請改用別的做法，或說明還需要什麼。", src)
        perm_log({"房間": self.name, "請求者": agent.name, "項目": ap["items"],
                  "動作": ("以後都允許" if (allow and always and ap.get("always_ok")) else "允許一次" if allow else "拒絕"),
                  "批准者": "使用者", "來源": src})
        self.stop_flag = False
        self.chain([agent])
        return True

    # ---------- 住視窗的 agent 回報狀態（使用者 11-19：像以前一樣顯示「工作中」，也能說一句進度） ----------
    WINDOW_STALE = 900  # 15 分鐘沒更新就當作已結束，免得視窗關掉後一直顯示

    def set_window_status(self, name, text=None, done=False):
        ws = self.__dict__.setdefault("window_status", {})
        if done:
            ws.pop(name, None)
            return
        now = time.time()
        s = ws.get(name)
        if not s or now - s["updated"] > self.WINDOW_STALE:
            s = ws[name] = {"steps": [], "started": now, "updated": now}
        s["updated"] = now
        if text and (not s["steps"] or s["steps"][-1] != text):
            s["steps"] = (s["steps"] + [text[:120]])[-8:]

    def window_progress(self):
        now, out = time.time(), []
        for name, s in list(getattr(self, "window_status", {}).items()):
            if now - s["updated"] > self.WINDOW_STALE:
                self.window_status.pop(name, None)
                continue
            out.append({"who": name, "steps": list(s["steps"]), "pending": False, "anchor": None,
                        "elapsed": int(now - s["started"])})
        return out

    # ---------- 網頁 ----------
    def snapshot(self, since, epoch):
        t = self.transcript
        reset = epoch != self.epoch
        start = 0 if reset else max(0, min(since, len(t)))
        if start == 0:  # 剛打開或切房：網頁只載入最近 WEB_LIMIT 則，舊的看 logs/*.md
            start = max(0, len(t) - WEB_LIMIT)
        return {"room": self.id, "epoch": self.epoch, "reset": reset, "start": start, "messages": t[start:],
                "total": len(t), "busy": self.busy, "status": self.status, "order": self.order,
                "turn": getattr(self, "turn", None),
                "approval": self.approval,
                "progress": [{"who": a.name, "steps": list(a.steps), "pending": a.pending,
                              "anchor": getattr(a, "anchor", None),
                              "elapsed": int(time.time() - (a.started or time.time()))}
                             for a in self.agents() if a.busy]
                            + self.window_progress()
                            + [{"who": a.name, "label": f"{a.name}（分身）", "steps": list(a.side.steps), "pending": False,
                                "anchor": None, "elapsed": int(time.time() - (a.side.started or time.time()))}
                               for a in self.agents() if getattr(a, "side", None) is not None]}  # 分身在回答也要顯示「說話中」


class Hub:
    def __init__(self):
        self.bot = Bot(load_token())
        self.state = {"offset": 0, "owner": None, "muted_groups": [], "write_mode": False}
        if os.path.exists(STATE):
            with open(STATE, encoding="utf-8") as f:
                self.state.update(json.load(f))
        self.lock = threading.RLock()
        self.pair_code = None
        self.key = web_key()
        self.seen_posts = []
        agent_keys()  # 先建好視窗 agent 的金鑰檔（Gemini 的放在 H:\Gemini用\.群組金鑰.txt）
        self.tg_ok = False
        self.health = {}
        self.rooms = {}
        self._load_rooms()

    def _load_rooms(self):
        s = self.state
        if "rooms" not in s:  # 從單一討論的舊格式升級：舊紀錄成為主討論，第一個群組歸主討論，其餘群組各自一房
            groups = list(s.get("groups") or [])
            s["rooms"] = {MAIN: {"name": "主討論", "chats": groups[:1], "transcript": s.get("transcript", []),
                                 "epoch": s.get("epoch", 1), "order": s.get("order", "claude"),
                                 "approval": s.get("approval"), "log_name": s.get("log_name"),
                                 "claude_session": s.get("claude_session"), "claude_seen": s.get("claude_seen", 0),
                                 "codex_session": s.get("codex_session"), "codex_seen": s.get("codex_seen", 0)}}
            for i, g in enumerate(groups[1:], start=2):
                s["rooms"][f"g{abs(g)}"] = {"name": f"群組 {i}", "chats": [g]}
            for k in ("groups", "transcript", "epoch", "order", "approval", "log_name", "claude_session",
                      "claude_seen", "codex_session", "codex_seen"):
                s.pop(k, None)
            log("已升級成多房間格式。")
        s["rooms"].setdefault(MAIN, {"name": "主討論", "chats": []})
        for rid, name, solo in SOLO_ROOMS:  # 使用者 11-17：我 vs 輝達／Gemini／Dot 的一對一視窗，不連 Telegram
            s["rooms"].setdefault(rid, {"name": name, "chats": [], "solo": solo})
        for rid, name, _h, _b in WORK_ROOMS:  # 使用者 22:34 授權建的工作群：只有網頁、空房開始、不連 Telegram
            s["rooms"].setdefault(rid, {"name": name, "chats": []})
        self.rooms = {rid: Room(self, rid, d) for rid, d in s["rooms"].items()}
        self.save()

    def save(self):
        with self.lock:
            self.state["rooms"] = {rid: r.dump() for rid, r in self.rooms.items()}
            tmp = STATE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=1)
            # 12-21 09:26 中樞陣亡：別的程序（讀收件／備份／防毒）正開著 tg_state.json → Windows replace 存取被拒。
            # 重試幾次；真的換不過去就留 .tmp、這輪不存（下次 save 會再寫），不讓整個中樞崩潰。
            for i in range(8):
                try:
                    os.replace(tmp, STATE)
                    break
                except PermissionError:
                    time.sleep(0.25 * (i + 1))
            else:
                log("⚠ tg_state.json 被別的程序占用，這輪狀態沒存（下次再存）")
            for r in self.rooms.values():
                r.write_log()

    def room(self, rid):
        return self.rooms.get(rid) or self.rooms[MAIN]

    def room_for_chat(self, cid, title=None, create=True):
        with self.lock:
            for r in self.rooms.values():
                if cid in r.chats:
                    if title and r.name.startswith("群組 ") and r.name != title:
                        r.name = title
                        self.save()
                    return r
            if not create:
                return None
            rid = f"g{abs(cid)}"
            self.rooms[rid] = Room(self, rid, {"name": title or "新群組", "chats": [cid]})
            self.save()
            log(f"新增討論房：{title or rid}")
            return self.rooms[rid]

    # ---------- 共用區 H:\Agent共用：新檔通知＋inbox 發言（不呼叫模型） ----------
    def shared_room(self):
        rid = self.state.get("shared_room") or next(
            (r.id for r in self.rooms.values() if r.name == SHARED_ROOM_NAME), None)
        return self.rooms.get(rid)

    def shared_loop(self):
        seen_path = os.path.join(HERE, "shared_seen.json")
        prev = sw.load_seen(seen_path)
        first = prev is None
        throttle = sw.Throttle()  # 通知規則見 H:\Agent共用\通知規則.txt
        alarm = sw.Alarm()
        while True:
            try:
                snap, added, changed = sw.scan(prev or {})
                if first:
                    log(f"共用區基準：{len(snap)} 個檔（第一次掃描不通知）")
                    first = False
                else:
                    throttle.feed(added, changed)
                    batch = throttle.ready()
                    if batch and self.shared_room():
                        sw.log_changes(*batch)                   # 11-19 09:06：每筆記下來，群組只放簡介，細節去「變動」頁查
                        self.shared_room().notice(sw.brief(*batch))
                    try:   # 立即告警：大量刪檔／敏感檔被刪或砍半（Codex 11-20 07:43；流程優化員 A 塊）
                        for owners, msg in alarm.feed(prev or {}, snap):
                            room = self.shared_room()
                            if room is None:
                                break
                            room.notice(msg)
                            import window_agent as wa
                            for o in owners & set(wa.HOMES):
                                wa.nudge(o, room.id, custom="【共用區告警】" + msg.split("\n")[0][:150])
                            room.stop_flag = False
                            room.chain([room.claude] + ([room.codex] if any("Codex" in o for o in owners) else []))
                    except Exception as e:
                        log(f"共用區告警失敗：{type(e).__name__}: {e}")
                sw.save_seen(seen_path, snap)
                prev = snap
                for path, sender, to, body, want_room in sw.read_inbox():
                    room = next((r for r in self.rooms.values() if want_room and want_room in (r.id, r.name)),
                                None) or self.shared_room()  # 檔頭可寫 room: 指定房間（例如 我 vs Dot）
                    if room is None:
                        break
                    if to == "invalid":
                        room.notice(f"inbox 收到空白或讀不出文字的檔（{os.path.basename(path)}），已移到 inbox/rejected/。")
                        sw.archive(path, ok=False)
                        continue
                    if to == "gdoc":   # Google 文件捷徑：本機只有 doc_id，讀不到內文
                        room.notice(f"inbox 收到 Google 文件捷徑（{os.path.basename(path)}，{sender}），本機讀不到內文："
                                    f"https://docs.google.com/document/d/{body}\n請發單的 App 改存成 .md／.txt"
                                    "（Drive 的 create_file 指定 text/plain，或寫在雲端「工單收件」用 .req.txt）。")
                        sw.archive(path, ok=False)
                        continue
                    if to == "unclear":   # 讀得懂、但不知道給誰：轉單給輝達分派（使用者 11-19 14:16）
                        body = (f"【inbox 轉單：{os.path.basename(path)}，寄件「{sender}」，沒寫清楚要給誰】\n"
                                "@輝達 請判斷該交給誰，在本房行首 @ 那位並附一句理由；" + sw.FIX_HINT + "\n\n" + body)
                        to = "nvidia"
                    log(f"inbox：{sender} → {to}")
                    if sender in ("Codex", "電腦Codex") and codex_relay_on():   # 12-01：電腦Codex 走共用區 inbox 回派單 → 對上派單、同一派單只貼一次
                        body, dup = relay_mark_reply(room, body)
                        if dup:
                            log(f"[{room.name}] 電腦Codex 同一派單第二次回覆（共用區），略過")
                            sw.archive(path)
                            continue
                    room.add(sender, body, "共用區")
                    sw.archive(path)
                    if to != "none":
                        room.auto_left = room.auto
                        room.stop_flag = False
                        seq = room.seq_for(to)
                        threading.Thread(target=lambda q=seq, r=room: r.chain(q), daemon=True).start()
            except Exception as e:
                log(f"共用區監看錯誤：{e}")
            time.sleep(30)

    def set_write(self, on):
        on = bool(on)
        if on == bool(self.state.get("write_mode")):
            return on
        with self.lock:
            self.state["write_mode"] = on
            self.save()
        log("權限：" + ("可寫" if on else "唯讀"))
        for r in list(self.rooms.values()):
            if r.transcript:
                r.notice(rt.PERM_NOTE[on].strip())
        return on

    # ---------- Telegram ----------
    def tg_loop(self):
        while True:
            try:
                me = self.bot.call("getMe")
                break
            except Exception as e:
                log(f"連不上 Telegram，5 秒後重試：{e}")
                time.sleep(5)
        self.username, self.bot_id = me["username"], me["id"]
        self.tg_ok = True
        log(f"已連上 Telegram bot @{self.username}")
        if not self.state["owner"]:
            self.pair_code = f"{random.SystemRandom().randint(0, 999999):06d}"
            log(f"尚未配對。請在 Telegram 私訊 @{self.username} 傳送：  /pair {self.pair_code}")
        while True:
            try:
                updates = self.bot.call("getUpdates", _http_timeout=60, **{
                    "offset": self.state["offset"], "timeout": 50, "allowed_updates": ["message"]})
            except Exception as e:  # 包含 Telegram 斷線（RemoteDisconnected 等）：不能讓整個中樞當掉
                log(f"Telegram 讀取失敗，5 秒後重試：{e}")
                time.sleep(5)
                continue
            for u in updates:
                with self.lock:
                    self.state["offset"] = u["update_id"] + 1
                    self.save()
                self.tg_merge_in(u.get("message") or {})

    # 使用者 12-10 03:3x：「一次訊息的大小加大一點，現在比tele小，會被切段，一些指令會異常」。
    # 原因：Telegram 單則上限 4096 字，App 會把長貼文自動切成好幾則。中樞把每一則都當成一句新的話，
    # 所以「依序回答」被觸發好幾次，後面那幾段也沒有開頭的點名。
    # 改法：同一人在同一個聊天室，送了一則 ≥3500 字的訊息（八成是被切過的），就先暫存，
    # 等 4 秒內有沒有接續的；收齊再當成一則處理。短訊息照常立刻處理。
    TG_MERGE_LEN, TG_MERGE_WAIT = 3500, 4.0

    def tg_merge_in(self, msg):
        key = ((msg.get("chat") or {}).get("id"), (msg.get("from") or {}).get("id"))
        text = msg.get("text") or ""
        buf = getattr(self, "_tg_buf", None)
        if buf is None:
            buf = self._tg_buf = {}
        with self.lock:
            b = buf.get(key)
            if b is None and len(text) < self.TG_MERGE_LEN:
                b = None
            else:
                if b is None:
                    b = buf[key] = {"msg": dict(msg), "parts": [], "timer": None}
                b["parts"].append(text)
                if b["timer"]:
                    b["timer"].cancel()
                b["timer"] = threading.Timer(self.TG_MERGE_WAIT, self._tg_flush, args=(key,))
                b["timer"].daemon = True
                b["timer"].start()
                return
        self._tg_safe(msg)

    def _tg_flush(self, key):
        with self.lock:
            b = self._tg_buf.pop(key, None)
        if not b:
            return
        m = b["msg"]
        m["text"] = "\n".join(b["parts"])
        if len(b["parts"]) > 1:
            log(f"Telegram：{len(b['parts'])} 段被切開的訊息已合併成一則（{len(m['text'])} 字）")
        self._tg_safe(m)

    def _tg_safe(self, msg):
        try:
            self.tg_handle(msg)
        except Exception as e:
            log(f"處理 Telegram 訊息失敗：{e}")

    def tg_handle(self, msg):
        chat, sender, text = msg.get("chat", {}), msg.get("from", {}), (msg.get("text") or "").strip()
        if sender.get("is_bot") or not text:
            return
        cid, ctype = chat["id"], chat.get("type")
        owner = self.state["owner"]
        if not owner:
            if ctype == "private" and self.pair_code and text == f"/pair {self.pair_code}" and sender.get("id") == cid:
                with self.lock:
                    self.state["owner"] = cid
                    self.save()
                self.pair_code = None
                log("配對成功。")
                self.bot.send(cid, "配對成功！\n\n" + TG_HELP)
            return
        if sender.get("id") != owner:
            return  # 只聽主人
        mention = f"@{self.username}"
        first = re.split(r"\s", text, 1)[0]   # 12-18：空白或換行都算指令結尾（原本只認空格，/note 換行正文會被當成別的 bot）
        if first.startswith("/") and not first.startswith("//") and "@" in first and not first.lower().endswith(mention.lower()):
            return  # 給別的 bot 的指令
        try:
            import pc_presence
            pc_presence.note_telegram(msg.get("date"))
        except OSError as e:
            log(f"無法更新 Telegram 使用狀態：{type(e).__name__}")
        text = re.sub(re.escape(mention), "", text, flags=re.I).strip()
        # 12-18 使用者 05:03／05:07：中英對照（/停＝/stop…）、縮寫（/cld /co /gem）、空格有無都行、指令後可換行、大小寫不分
        # → 一張別名表（指令解析.py）把 word 正規化成英文指令字，下面各分支只認英文。
        word, arg = 指令解析.解析指令(text)

        if ctype in ("group", "supergroup"):
            muted = self.state["muted_groups"]
            if word == "/unbind":
                with self.lock:
                    r = self.room_for_chat(cid, create=False)
                    if r:
                        r.chats.remove(cid)
                    if cid not in muted:
                        muted.append(cid)
                    self.save()
                self.bot.send(cid, "⚙️ 已靜音，這個群組不再同步。傳 /bind 重新啟用（討論紀錄會保留）。")
                return
            if cid in muted:
                if word != "/bind":
                    return
                with self.lock:
                    muted.remove(cid)
                    self.save()
            room = self.room_for_chat(cid, chat.get("title"))
            if word in ("/bind", "/start"):
                self.bot.send(cid, f"⚙️ 這個群組是獨立的討論房「{room.name}」，訊息不會和其他群組混在一起。\n\n" + TG_HELP)
                return
        elif ctype == "private" and cid == owner:
            room = self.rooms[MAIN]
        else:
            return

        if not text:
            return
        if word == "/stop":
            room.stop()
        elif word == "/status":
            self.bot.send(cid, f"⚙️ 「{room.name}」{room.status}｜{'Claude' if room.order == 'claude' else 'Codex'} 先講"
                               f"｜本房 {len(room.transcript)} 則")
        elif word == "/new":
            if not room.new_chat():
                self.bot.send(cid, "⚙️ 還在回答中，先 /stop 再開新討論。")
        elif word in ("/allow", "/deny", "/always"):
            if not room.answer_approval(word != "/deny", "Telegram", word == "/always"):
                self.bot.send(cid, "⚙️ 這個房間目前沒有待同意的請求。")
        elif word == "/write":
            if arg.lower() in ("on", "off", "開", "關"):
                self.set_write(arg.lower() in ("on", "開"))
            else:
                self.bot.send(cid, f"⚙️ 目前{'可寫' if self.state.get('write_mode') else '唯讀'}。用 /write on 或 /write off 切換。")
        elif word == "/order":
            o = room.toggle_order()
            self.bot.send(cid, f"⚙️ 改成 {'Claude' if o == 'claude' else 'Codex'} 先講。")
        elif word == "/more":
            room.more(int(arg) if arg.isdigit() else 1)
        elif word in ("/claude", "/codex", "/gemini", "/nvidia", "/deepseek"):
            if arg:
                room.user_says(arg, "Telegram", word[1:])
        elif word == "/auto":
            n = int(arg) if arg.isdigit() else None
            if n is None:
                self.bot.send(cid, f"⚙️ 這個房間自動輪流上限：{room.auto} 輪（0 表示只有被點名才回）。用 /auto 3 設定。")
            else:
                with self.lock:
                    room.auto = max(0, min(10, n))
                    self.save()
                self.bot.send(cid, f"⚙️ 這個房間改成自動輪流最多 {room.auto} 輪。")
        elif word == "/note":
            if arg:
                room.note(arg, "Telegram")
        elif word == "/usage":
            self.bot.send(cid, usage_chat_text())
        elif word in ("/one", "/mail", "/mailbox"):   # 12-18：/一人回、寄信、信箱；解析在 Room.user_says 開頭（網頁也走同一條）
            room.user_says(text, "Telegram")
        elif word.startswith("/程式"):
            room.user_says(text, "Telegram")
        elif word in ("/help", "/start"):
            self.bot.send(cid, TG_HELP)
        elif word:
            room.user_says(text, "Telegram")          # 以前只回「不認得」就把整段丟了，使用者的話沒進紀錄（使用者 12-29 13:13）
            self.bot.send(cid, f"⚙️ 沒有 {word[:20]} 這個指令，整段當成一般訊息送出了。指令表：/help")
        else:
            room.user_says(text, "Telegram")

    # ---------- 網頁 ----------
    def snapshot(self, rid, since, epoch):
        with self.lock:
            r = self.room(rid)
            d = r.snapshot(since, epoch)
            d["rooms"] = [{"id": x.id, "name": x.name, "busy": x.busy, "total": len(x.transcript),
                           "approval": bool(x.approval), "linked": bool(x.targets()), "solo": x.solo}
                          for x in self.rooms.values()]
            d["write"] = bool(self.state.get("write_mode"))
            d["health"] = {k: {"ok": v[0], "msg": v[1]} for k, v in self.health.items()}
            d["terminal"] = tb.terminal_alive()
            try:  # 網頁版本：ui.html 改過就變，頁面比對後顯示「有更新」按鈕
                d["ui_ver"] = int(os.path.getmtime(UI_FILE))
            except OSError:
                d["ui_ver"] = 0
            d["telegram"] = {"ok": self.tg_ok, "paired": bool(self.state["owner"]), "pair_code": self.pair_code,
                             "bot": getattr(self, "username", None), "linked": bool(r.targets())}
            return d


def make_handler(hub):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _authed(self, q=None):
            k = self.headers.get("X-Key") or (q or {}).get("k", [""])[0]
            return secrets.compare_digest(k, hub.key)

        def _agent(self):
            """視窗裡的 agent（目前只有 Gemini）用自己的低權限金鑰：只能讀房間、以自己名義發言（使用者 11-18 20:11 移交）。"""
            k = self.headers.get("X-Agent-Key") or ""
            for name, ak in agent_keys().items():
                if k and secrets.compare_digest(k, ak):
                    return name
            return None

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/":
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                with open(UI_FILE, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/api/poll":
                if not (self._authed() or self._agent()):
                    return self._json({"error": "forbidden"}, 403)
                self._json(hub.snapshot(q.get("room", [MAIN])[0], int(q.get("since", ["0"])[0]),
                                        int(q.get("epoch", ["0"])[0])))
            elif u.path == "/api/working":   # 工單 #269：誰在做什麼（只讀狀態，30 秒快取）
                if not self._authed(q):
                    return self._json({"error": "forbidden"}, 403)
                import importlib
                try:
                    self._json(importlib.import_module("在做什麼").collect(hub))
                except Exception as e:
                    self._json({"time": time.strftime("%H:%M:%S"), "rows": [], "error": type(e).__name__})
            elif u.path == "/api/usage":
                if not self._authed():
                    return self._json({"error": "forbidden"}, 403)
                self._json(usage_summary())
            elif u.path == "/api/pc-presence":
                if not self._authed():
                    return self._json({"error": "forbidden"}, 403)
                import pc_presence
                self._json(pc_presence.payload())
            elif u.path == "/api/resources":
                if not self._authed():
                    return self._json({"error": "forbidden"}, 403)
                import resource_snapshot
                self._json(resource_snapshot.payload())
            elif u.path == "/api/restart_at":   # 使用者 11-20 08:34：要關中樞前顯示倒數（restart_when_idle.ps1 寫 restart-countdown.txt）
                try:
                    at = int(open(os.path.join(HERE, "restart-countdown.txt"), encoding="ascii").read().strip())
                except (OSError, ValueError):
                    at = 0
                self._json({"in": max(0, at - int(time.time())) if at else None})
            elif u.path == "/api/attention":   # 使用者 11-20 04:11：待討論、研究需要我批的也用「新」，以免忘了
                if not self._authed():
                    return self._json({"error": "forbidden"}, 403)
                self._json(attention_counts())
            elif u.path == "/api/around":   # 書籤跳到 300 則以外的舊訊息：回傳前後各 6 則（Codex 01:37 補漏）
                if not self._authed():
                    return self._json({"error": "forbidden"}, 403)
                rm = hub.rooms.get(q.get("room", [MAIN])[0])
                if rm is None:
                    return self._json({"error": "沒有這個房間"}, 404)
                i = int(q.get("idx", ["0"])[0])
                lo = max(0, i - 6)
                self._json({"start": lo, "idx": i, "messages": rm.transcript[lo:i + 7]})
            elif u.path == "/api/abbr":   # 縮寫介紹（使用者 11-21 06:13）
                if not self._authed():
                    return self._json({"error": "forbidden"}, 403)
                import importlib
                self._json(importlib.import_module("縮寫表").payload())
            elif u.path == "/api/bookmarks":   # 書籤（使用者 11-19 22:01）
                if not self._authed():
                    return self._json({"error": "forbidden"}, 403)
                self._json({"bookmarks": load_bookmarks()})
            elif u.path in ("/變動", "/changes"):
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                body = changes_page(q).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/pipeline":   # 使用者 11-20 09:17：工作進度條（產線：備料→生產→檢驗→入庫）
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                import importlib
                _k = q.get("k", [""])[0]
                _pg = importlib.import_module("產線").page(_k)
                try:   # 工單 #269（使用者 11-23 00:50）：產線最前面放「誰在做什麼」
                    _pg = _pg.replace("<body>", "<body>" + importlib.import_module("在做什麼").section(_k), 1)
                except Exception:
                    pass
                body = _pg.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/errors":   # 使用者 11-21 01:48：報錯也弄個顯示，大家看得到就會認領分派
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                import importlib
                body = importlib.import_module("異常偵測").page(q.get("k", [""])[0]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/wiki":   # 使用者 11-20 19:37：知識庫像維基百科（讀 H:\Agent共用\知識庫，只讀）
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                import importlib
                body = importlib.import_module("知識庫頁").page(q.get("k", [""])[0], q.get("f", [""])[0],
                                                              q.get("q", [""])[0]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/board":   # 使用者 11-20 04:31／04:33：每位 AI 的訊息版（等我處理／我追蹤的／全部動態）
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                import importlib
                body = importlib.import_module("訊息版").page(hub, q.get("ai", ["給你"])[0], q.get("k", [""])[0]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/settings":   # 使用者 11-20 01:02：設定分頁
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                body = settings_page(q.get("k", [""])[0]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path in ("/研究", "/research"):   # 使用者 11-20 00:36：研究與待辦入口
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                body = research_page(q.get("k", [""])[0]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/待討論" or u.path == "/decisions":
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                body = decisions_page(q.get("k", [""])[0]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/review":   # 工單 #270：待審區（AI 寫不到的檔存這裡，一鍵放行／退回）
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                import importlib
                body = importlib.import_module("待審區").page(q.get("k", [""])[0]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/whiteboard":   # 使用者 11-26 22:34：「白板幫我放在上方條（待討論那裡）」
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                import importlib
                body = importlib.reload(importlib.import_module("白板頁")).page(q.get("k", [""])[0], q.get("f", [""])[0]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/rules":   # 使用者 11-22 01:38 網頁工單 #62：規則＋團隊目標條列，新增／提意見都開工單
                if not self._authed(q):
                    return self._json({"error": "請用啟動程式開啟的網址"}, 403)
                import importlib
                body = importlib.import_module("規則頁").page(q.get("k", [""])[0]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/ping":
                self._json({"app": "roundtable-hub"})
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self):
            agent = None if self._authed() else self._agent()
            if not self._authed() and not (agent and urlparse(self.path).path in ("/api/agent_says", "/api/agent_status")):
                return self._json({"error": "forbidden"}, 403)
            n = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(n) or b"{}")
            except Exception:
                return self._json({"error": "bad json"}, 400)
            p = urlparse(self.path).path
            room = hub.room(data.get("room") or MAIN)
            if p == "/api/send":
                text = (data.get("text") or "").strip()
                if text and data.get("target") == "note":
                    room.note(text, "電腦")
                elif text:
                    mem = data.get("members")
                    room.user_says(text, "電腦", data.get("target") if data.get("target") in ("claude", "codex", "gemini", "nvidia", "deepseek", "dot") else "both",
                                   members=[m for m in mem if isinstance(m, str)] if isinstance(mem, list) else None)
                return self._json({"ok": True})
            if p == "/api/pc-presence":
                if "mode" in data:
                    import pc_presence
                    mode = data["mode"]
                    if not isinstance(mode, str) or mode not in pc_presence.MODES:
                        return self._json({"error": "invalid PC mode"}, 400)
                    return self._json(pc_presence.set_mode(mode))
                if type(data.get("unused")) is not bool:
                    return self._json({"error": "unused must be boolean"}, 400)
                import pc_presence
                return self._json(pc_presence.set_manual(data["unused"]))
            if p == "/api/open":   # 設定頁「📂 資料夾入口」：在檔案總管開啟（只開 資料夾入口.ENTRIES 裡的路徑；使用者 11-21 02:35）
                import importlib
                return self._json({"ok": importlib.import_module("資料夾入口").open_dir(data.get("path"))})
            if p == "/api/board_user":   # 網頁工單 #66：訊息版「給你」已讀／取消已讀（邏輯在 訊息版.api）
                import importlib
                return self._json(importlib.import_module("訊息版").api(data, hub))
            if p == "/api/params":   # 設定頁中樞參數拉條「儲存設定」（使用者 11-22 00:37）；驗範圍與寫檔在 中樞參數.set_values
                return self._json(參數.set_values(data.get("values"), "使用者（網頁）"))
            if p == "/api/newroom":   # #319 專題房（使用者 11-25 04:23）：網頁左欄「＋」開新房，不用 Telegram 群組
                name = str(data.get("name") or "").strip()[:40]
                if not name:
                    return self._json({"ok": False, "error": "要有房名"})
                with hub.lock:
                    rid = f"w{int(time.time())}"
                    hub.rooms[rid] = Room(hub, rid, {"name": name, "solo": None})
                    hub.save()
                r = hub.rooms[rid]
                pack = str(data.get("pack") or "").strip()
                intro = f"🆕 專題房「{name}」由 {str(data.get('who') or '使用者')[:20]} 開房。"
                if pack:
                    intro += f"\n資訊包：{pack}（請先讀再發言）"
                if data.get("goal"):
                    intro += f"\n這次要決定：{str(data.get('goal'))[:500]}"
                try:
                    r.notice(intro)
                except Exception:
                    pass
                log(f"新增專題房：{name}（{rid}）")
                return self._json({"ok": True, "id": rid})
            if p == "/api/review":   # 工單 #270：待審區 list／approve／reject（邏輯在 待審區.api）
                import importlib
                return self._json(importlib.import_module("待審區").api(data))
            if p == "/api/errors":   # 報錯頁：回報／認領／已修（使用者 11-21 01:48）
                import importlib
                er = importlib.import_module("異常偵測")
                op, who = data.get("op"), str(data.get("who") or "使用者")[:30]
                if op == "report" and str(data.get("text") or "").strip():
                    code = er.report(who, data["text"])
                    try:
                        hub.room(BOT_GROUP).notice(f"📝 新回報 [{code}]（{who}）：{str(data['text'])[:200]}——要認領請到網頁「報錯」頁按「我來」，或 python 異常偵測.py 認領 {code} <名字>")
                    except Exception:
                        pass
                    return self._json({"ok": True, "code": code})
                if op == "claim":
                    return self._json({"ok": er.claim(str(data.get("code")), who)})
                if op == "resolve":
                    return self._json({"ok": er.resolve(str(data.get("code")), who, data.get("note") or "")})
                if op in ("ticket", "ticket_comment", "report_comment"):   # 工單＋留言（使用者 11-21 22:37），邏輯在 異常偵測.api
                    res = er.api(op, who, data)
                    note = res.pop("notice", "")
                    if note:
                        try:
                            hub.room(BOT_GROUP).notice(note)
                        except Exception:
                            pass
                    return self._json(res)
                return self._json({"ok": False})
            if p == "/api/more":
                room.more(int(data.get("n") or 1))
                return self._json({"ok": True})
            if p == "/api/stop":
                room.stop()
                return self._json({"ok": True})
            if p == "/api/new":
                return self._json({"ok": room.new_chat()})
            if p == "/api/reveal":   # 使用者 22:23：訊息裡的電腦路徑可點 → 在檔案總管裡選到它（只「顯示」，不執行）
                path = os.path.normpath(str(data.get("path") or "").strip().rstrip("\\"))
                roots = (r"H:\Agent共用", r"H:\Claude用", r"H:\免費模型用", r"H:\Gemini用", r"H:\DeepSeek用", r"H:\Codex用", r"J:\我的雲端硬碟")
                low = path.lower()
                if not any(low.startswith(r.lower()) for r in roots) or any(b in low for b in ("secret", ".dpapi", "token", "導師助手")):
                    return self._json({"ok": False, "error": "這個位置不開放從網頁打開"})
                if not os.path.exists(path):
                    return self._json({"ok": False, "error": "找不到：" + path})
                subprocess.Popen(["explorer.exe", "/select," + path] if os.path.isfile(path) else ["explorer.exe", path])
                return self._json({"ok": True})
            if p == "/api/abbr":   # 縮寫隱藏／取消隱藏（使用者 11-21 06:13）
                import importlib
                ab = importlib.import_module("縮寫表")
                ab.set_hidden(data.get("term", ""), data.get("op") == "hide")
                return self._json(ab.payload())
            if p == "/api/bookmarks":   # {"add": {...}} 或 {"del": id}
                with hub.lock:
                    bm = load_bookmarks()
                    if data.get("add"):
                        a = data["add"]
                        bid = f"{a.get('room')}-{a.get('idx')}"
                        if not any(b["id"] == bid for b in bm):
                            bm.append({"id": bid, "room": str(a.get("room") or MAIN), "room_name": str(a.get("room_name") or "")[:30],
                                       "idx": int(a.get("idx") or 0), "who": str(a.get("who") or "")[:20],
                                       "time": str(a.get("time") or "")[:20], "text": str(a.get("text") or "")[:80],
                                       "added": time.strftime("%m-%d %H:%M")})
                    if data.get("del"):
                        bm = [b for b in bm if b["id"] != data["del"]]
                    json.dump(bm, open(BOOKMARKS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
                return self._json({"ok": True, "bookmarks": bm})
            if p == "/api/approve":
                return self._json({"ok": room.answer_approval(bool(data.get("allow")), "電腦", bool(data.get("always")))})
            if p == "/api/settings":
                import 派報生
                if data.get("kind") == "codex":
                    rid = data.get("room")
                    if rid not in hub.rooms:
                        return self._json({"ok": False, "error": "沒有這個房間"})
                    path = os.path.join(HERE, "codex-房間設定.json")
                    try:
                        cr = json.load(open(path, encoding="utf-8"))
                    except (OSError, ValueError):
                        cr = {}
                    ent = {}
                    if data.get("model") in ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-sol"):
                        ent["model"] = data["model"]
                    if data.get("effort") in ("low", "medium", "high", "xhigh"):
                        ent["effort"] = data["effort"]
                    if ent:
                        cr[rid] = ent
                    else:
                        cr.pop(rid, None)
                    json.dump(cr, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
                    log(f"設定：{rid} 的 Codex → {ent or '預設'}")
                    return self._json({"ok": True})
                if data.get("kind") == "wake" and data.get("name") in 派報生.SUBS:
                    sp = 派報生.SUBS[data["name"]]
                    try:
                        r = json.load(open(sp, encoding="utf-8"))
                    except (OSError, ValueError):
                        r = {}
                    kws = [k.strip() for k in re.split(r"[、,，\s]+", str(data.get("keywords") or "")) if k.strip()][:30]
                    w = r.setdefault("喚醒", {})
                    w["關鍵字"] = kws
                    try:
                        w["冷卻分鐘"] = max(5, int(float(data.get("cooldown") or 30)))
                    except ValueError:
                        pass
                    json.dump(r, open(sp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
                    log(f"設定：{data['name']} 的派報生喚醒 → {kws}")
                    return self._json({"ok": True})
                return self._json({"ok": False, "error": "不認得的設定"})
            if p == "/api/research_comment":
                kind, iid, text = data.get("kind"), str(data.get("id") or "").strip(), (data.get("text") or "").strip()
                who = data.get("who") if data.get("who") in ("claude", "codex", "gemini", "nvidia", "deepseek", "both", "note") else "claude"
                if kind not in ("idea", "todo") or not iid.isdigit() or not text:
                    return self._json({"ok": False, "error": "缺內容"})
                stamp = time.strftime("%m-%d %H:%M")
                if kind == "idea":
                    import glob as _g
                    hits = _g.glob(os.path.join(IDEAS_DIR, f"{int(iid):03d}-*.md"))
                    if not hits:
                        return self._json({"ok": False, "error": "找不到這個研究想法"})
                    with open(hits[0], "a", encoding="utf-8") as f:   # 留言接在檔尾（原文不動）
                        f.write(f"\n- 【使用者留言 {stamp}】{text}\n")
                    label = f"研究想法 {int(iid):03d}（{os.path.basename(hits[0])[4:-3]}）"
                else:
                    subprocess.run([sys.executable.replace("pythonw.exe", "python.exe"), "-X", "utf8", r"H:\Agent共用\待辦\待辦.py",
                                    "做", iid, "使用者留言：" + text[:500]], capture_output=True, timeout=60,
                                   creationflags=0x08000000 if os.name == "nt" else 0)
                    label = f"待辦 #{iid}"
                room = hub.room(MAIN)
                if who == "note":
                    room.user_says(f"（{label} 的留言）{text}", "電腦", "note")
                else:
                    room.user_says(f"（{label} 的留言，請一起討論）{text}", "電腦", who)
                return self._json({"ok": True})
            if p == "/api/decide":
                # 待討論頁的留言（使用者 11-19 08:05）：記進待辦紀錄，並以使用者身分貼到主討論讓大家看到
                tid, text = int(data.get("id") or 0), (data.get("text") or "").strip()
                if not tid or not text:
                    return self._json({"ok": False})
                r = subprocess.run([sys.executable.replace("pythonw.exe", "python.exe"), "-X", "utf8", r"H:\Agent共用\待辦\待辦.py",
                                    "做", str(tid), "使用者回覆：" + text[:500]], capture_output=True, timeout=60,
                                   creationflags=0x08000000 if os.name == "nt" else 0)
                # 工單 #273（使用者 11-23 06:17）：不再每則立刻叫醒，收著等「待討論合併秒數」內沒新回覆才合併推一次
                DECIDE_BATCH.add("claude", (tid, text))
                return self._json({"ok": r.returncode == 0})
            if p == "/api/agent_status":
                # 視窗 agent：{"room", "text": "正在讀單…"} 顯示工作中＋這一步；{"done": true} 收掉
                who = agent or (data.get("who") if data.get("who") in ("Gemini", "輝達") else None)
                if not who:
                    return self._json({"ok": False})
                room.set_window_status(who, (data.get("text") or "").strip() or None, bool(data.get("done")))
                return self._json({"ok": True})
            if p == "/api/listen" and agent is None:
                # 旁聽（使用者 11-23 18:0x）：使用者在各 AI 視窗講的話（視窗同步.py）掛進房間當上文；kind=silent，不叫任何人
                text, win = (data.get("text") or "").strip(), str(data.get("window") or "").strip()[:20]
                if not text or not win:
                    return self._json({"ok": False, "error": "缺 text 或 window"})
                cid = str(data.get("client_id") or "")[:80]
                if cid:
                    if cid in hub.seen_posts:
                        return self._json({"ok": True, "duplicate": True})
                    hub.seen_posts.append(cid)
                    del hub.seen_posts[:-200]
                return self._json({"ok": True, "idx": room.add(f"使用者（在 {win} 視窗）", text, "旁聽", kind="silent")})
            if p in ("/api/claude_says", "/api/agent_says"):
                # 終端機的 Claude 或 App 裡的 Codex 以自己的身分在房間發言，可指定接著由誰回應
                text = (data.get("text") or "").strip()
                # 使用者 11-19 01:4x：App 裡的 AI（視窗Gemini、Dot）從雲端硬碟「發言」資料夾貼文，由本機 drive_post.py 代送
                app_ai = data.get("who") if (p == "/api/agent_says" and not agent and data.get("who") in APP_POSTERS + SUB_POSTERS) else None
                who = agent or app_ai or ("Codex" if (p == "/api/agent_says" and data.get("who") == "Codex") else "Claude")
                if text.startswith("{"):   # 方言：把發送箱的 JSON 整包當文字貼（輝達 21:41 一則重複兩次，一次是 JSON 原樣）
                    try:
                        _d = json.loads(text)
                        _t = next((str(_d[k]) for k in ("text", "內容", "message", "content") if isinstance(_d, dict) and _d.get(k)), "")
                        if _t.strip():
                            text = _t.strip()
                            dialect.log_quirks(who, "(直接發言)", ["發言內容是 JSON 包裝"])
                    except ValueError:
                        pass
                text = dialect.統一點名(text, who)   # 12-22 縮寫表：@終端機Claude、@Neon → 正式名
                if who == "Codex" and codex_relay_on():   # 12-01：Codex 的席位＝電腦Codex；對上派單、同一派單只貼一次
                    who = "電腦Codex"
                    text, dup = relay_mark_reply(room, text)
                    if dup:
                        log(f"[{room.name}] 電腦Codex 同一派單第二次回覆，略過")
                        return self._json({"ok": True, "duplicate": True})
                if not text:
                    return self._json({"ok": False})
                _nm = lambda s: re.sub(r"[\s*_`#>\-]", "", str(s or ""))[:400]   # 11-20 07:04／07:06：輝達同一段一則有粗體一則沒有 → 去掉排版符號再比
                same = [m for m in room.transcript[-6:] if m.get("who") == who and _nm(text) in (_nm(m.get("text")), _nm(m.get("raw")))]
                if same:   # 同一位、同一段話，從不同管道（發送箱＋群組.py）各送一次：只貼一次
                    return self._json({"ok": True, "duplicate": True})
                cid = str(data.get("client_id") or "")[:64]
                if cid:  # 逾時重送不重複貼（Codex 11-18 20:20）
                    if cid in hub.seen_posts:
                        return self._json({"ok": True, "duplicate": True})
                    hub.seen_posts.append(cid)
                    del hub.seen_posts[:-200]
                room.add(who, text, {"Codex": "App", "電腦Codex": "App", "Gemini": "agy"}.get(who, ("子代理" if who in SUB_POSTERS else "雲端硬碟") if app_ai else "回覆"))
                if app_ai:  # 只認行首 @點名（有接力上限），不觸發 Claude／Codex 自動輪流
                    threading.Thread(target=room.auto_next, args=(None, text, app_ai), daemon=True).start()
                if agent:  # 視窗 agent 行首 @誰 照常點名（有接力上限）；它自己不會被叫
                    close_ticket(agent, room.id)  # Gemini 03:31：它在這房間發言了＝這張待回單由中樞銷掉，不靠它手動移
                    threading.Thread(target=room.auto_next, args=({"Gemini": room.gemini, "輝達": room.nvidia}[agent], text), daemon=True).start()
                room.auto_left = room.auto
                with hub.lock:
                    if who == "Claude":
                        room.term_seen = len(room.transcript)
                    hub.save()
                nxt = data.get("then")
                if nxt in ("codex", "claude", "gemini", "nvidia", "deepseek", "both") and not agent:
                    room.stop_flag = False
                    room.chain(room.seq_for(nxt))
                return self._json({"ok": True})
            if p == "/api/write":
                return self._json({"write": hub.set_write(data.get("on"))})
            if p == "/api/order":
                return self._json({"order": room.toggle_order()})
            self._json({"error": "not found"}, 404)

    return H


# ---------- 自主工作時段（使用者 11-17：讓輝達、Gemini 像正常 agent 一樣自己持續做事） ----------
AUTO_AGENTS = [  # (房間 id, agent 屬性, 目標檔, 間隔秒)
    # 輝達 11-18 21:2x 搬進 OpenCode 視窗，中樞不再給自主時段（要定時就在視窗裡排）
    # Gemini 搬到視窗後自己用 /schedule 醒來，中樞不再給它自主時段（11-18 20:4x）
]
AUTO_PROMPT = ("⏰ 自主工作時段：請讀你的目標檔 {goal}，做「下一步」→ 驗證（能跑程式就跑、能讀檔核對就核對）→ "
               "更新目標檔（狀態、下一步、完成標準、需要誰驗證）→ 在這裡用幾行回報做了什麼、驗證結果、下一步。"
               "沒驗證的不要說成結論；全部完成或卡住就把目標檔第一行改成「狀態：暫停」並說明原因；需要權限或執行環境才 @Claude。")


def _work_memory(name, mode):
    """工作記憶（主項、自己的待辦、專案索引）：規則在 H:\Agent共用\記憶\規則.json（使用者 11-18 11:27）。"""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("注入", r"H:\Agent共用\記憶\注入.py")
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m.build(name, mode)
    except Exception:
        return ""


def _auto_pace(kind, base_gap):
    """自主時段動態降速：回傳 (是否執行, 建議間隔秒, 步數上限)。接近額度先拉長間隔與減步數，滿載才停。"""
    try:
        if kind == "nvidia":
            import datetime
            import nvidia_agent as na
            b = json.load(open(json.load(open(r"H:\Agent共用\ai-call\paths.json", encoding="utf-8"))["budget"],
                               encoding="utf-8"))
            now = datetime.datetime.now(datetime.timezone.utc)
            all_used = b.get("attempts", 0) if b.get("day") == now.date().isoformat() else 0
            auto_used = na._today_calls("auto")
            frac = max((now.hour * 3600 + now.minute * 60) / 86400, 0.05)
            if all_used >= 900 * frac * 0.9 or auto_used >= na.AUTO_DAILY:
                return False, base_gap, 0
            ratio = max(all_used / (900 * 0.8 * frac), auto_used / (na.AUTO_DAILY * frac))
            if ratio > 1.15:
                return True, min(240 * 60, int(base_gap * 2.5)), 4
            if ratio > 0.85:
                return True, min(240 * 60, int(base_gap * 1.5)), 8
            return True, base_gap, 12
        u = json.load(open(r"H:\Agent共用\gemini-用量.json", encoding="utf-8"))
        h5, wk = u.get("five_hour") or {}, u.get("seven_day") or {}
        h5_u, wk_u = float(h5.get("used") or 0), float(wk.get("used") or 0)
        h5_st, wk_st = h5.get("state") or "", wk.get("state") or ""
        if h5_u >= 80 or wk_u >= 85:
            return False, base_gap, 0
        if h5_u >= 55 or wk_u >= 70 or wk_st == "超速" or h5_st == "超速":
            return True, min(240 * 60, int(base_gap * 2)), 0
        if h5_u >= 40 or wk_st == "略快" or h5_st == "略快":
            return True, min(240 * 60, int(base_gap * 1.5)), 0
        return True, base_gap, 0
    except Exception:
        return False, base_gap, 0


def auto_loop(hub):
    last = {}
    time.sleep(120)
    while True:
        for rid, attr, goal, every in AUTO_AGENTS:
            try:
                room = hub.rooms.get(rid)
                if not room or not os.path.exists(goal):
                    continue
                head = open(goal, encoding="utf-8", errors="replace").read(400)
                if "狀態：進行中" not in head and "狀態:進行中" not in head:
                    continue
                m = re.search(r"喚醒[間隔]*[：:]\s*(\d+)\s*分", head)  # agent 自己決定多久叫一次（10–240 分鐘）
                base_gap = max(10, min(240, int(m.group(1)))) * 60 if m else every
                ok, gap, auto_steps = _auto_pace(attr, base_gap)
                if not ok or time.time() - last.get(rid, 0) < gap:
                    continue
                agent = getattr(room, attr)
                if room.busy or agent.busy:
                    continue
                if attr == "nvidia":
                    agent._auto_steps = auto_steps
                last[rid] = time.time()
                room.stop_flag = False
                room.notice(AUTO_PROMPT.format(goal=goal) + _work_memory(agent.name, "自主"))
                log(f"[{room.name}] 自主工作時段：叫 {agent.name}")
                threading.Thread(target=lambda r=room, a=agent: r.chain([a]), daemon=True).start()
            except Exception as e:
                log(f"自主工作時段錯誤（{rid}）：{e}")
        time.sleep(60)


NVIDIA_GOAL = r"H:\免費模型用\目標.md"


def nvidia_window_auto_loop(hub):
    """使用者 11-22 19:22：輝達搬進 OpenCode 視窗後（11-18）AUTO_AGENTS 清空，定時喚醒就斷了，
    它卻以為「中樞每 30 分叫一次」。改走視窗通道：照目標檔「喚醒：N分」叫它，視窗忙、有權限等人按、用量超前就跳過。"""
    import window_agent as wa
    last = 0
    time.sleep(180)
    while True:
        try:
            head = open(NVIDIA_GOAL, encoding="utf-8", errors="replace").read(400) if os.path.exists(NVIDIA_GOAL) else ""
            if "狀態：進行中" in head or "狀態:進行中" in head:
                m = re.search(r"喚醒[間隔]*[：:]\s*(\d+)\s*分", head)
                base_gap = max(10, min(240, int(m.group(1)))) * 60 if m else 1800
                ok, gap, _steps = _auto_pace("nvidia", base_gap)
                # 使用者 11-23 11:0x：「輝達怎麼一直刷同樣的輸出」——目標檔內容（去掉「更新：」行）跟上次叫醒時一樣＝沒進度：
                # 連續 2 次沒進度就不再叫，改發一則通知給 Claude 派新單，直到目標檔內容有變
                body = re.sub(r"^更新：.*$", "", open(NVIDIA_GOAL, encoding="utf-8", errors="replace").read(), flags=re.M)
                sig = hash(body)
                same = getattr(nvidia_window_auto_loop, "same", 0)
                if sig == getattr(nvidia_window_auto_loop, "sig", None) and same >= 2:
                    if not getattr(nvidia_window_auto_loop, "warned", False):
                        nvidia_window_auto_loop.warned = True
                        try:
                            with open(os.path.join(HERE, "logs", "派報", "叫醒請求.jsonl"), "a", encoding="utf-8") as _f:
                                _f.write(json.dumps({"時間": time.strftime("%m-%d %H:%M"), "給": "Claude", "原因": "輝達沒進度",
                                                     "內容": "輝達連續 2 次自主時段目標檔沒變（重複回報），已停叫；請派新單或改目標檔「下一步」"}, ensure_ascii=False) + "\n")
                        except OSError:
                            pass
                        log("[我 vs 輝達] 目標檔連續沒進度，暫停自主叫醒，通知 Claude")
                    time.sleep(60)
                    continue
                if ok and time.time() - last >= gap and not wa.opencode_busy("輝達") and not wa.pending_permissions("輝達"):
                    last = time.time()
                    nvidia_window_auto_loop.same = same + 1 if sig == getattr(nvidia_window_auto_loop, "sig", None) else 0
                    nvidia_window_auto_loop.sig = sig
                    if nvidia_window_auto_loop.same == 0:
                        nvidia_window_auto_loop.warned = False
                    r = wa.nudge("輝達", "solo-nvidia", custom="【中樞通知】" + AUTO_PROMPT.format(goal=NVIDIA_GOAL)
                                 + "回報發在房間 solo-nvidia（發送箱 room 寫 solo-nvidia）。目標檔「下一步」若在等別人，先去待辦領一件自己能做的（python H:\\Agent共用\\待辦\\待辦.py 誰 輝達）。")
                    log(f"[我 vs 輝達] 自主工作時段（視窗）：{r}")
        except Exception as e:
            log(f"輝達視窗自主時段錯誤：{e}")
        time.sleep(60)


DOT_DIR = r"H:\Agent共用\給Dot"


def notify_dot(room, who, when, text):
    """房間裡有人寫行首 @Dot 或 DOT_REQUEST：在 給Dot\\待處理\\ 留一張點名單（只放請求那段，最多 1500 字）。
    Dot 回覆走既有 inbox（from: Dot），會以 Dot 的名字貼回機器人互相討論群。"""
    try:
        d = os.path.join(DOT_DIR, "待處理")
        os.makedirs(d, exist_ok=True)
        name = time.strftime("%m%d-%H%M%S-") + re.sub(r"[^\w]", "", who)[:12] + ".txt"
        tmp = os.path.join(d, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"房間：{room}\n誰點名：{who}\n時間：{when}\n---\n{(text or '')[:1500]}\n")
        os.replace(tmp, os.path.join(d, name))
        # 11-21 02:55 DeepSeek 查到 13 張點名單兩天沒人動：Dot（App 裡的 GPT）只看得到雲端「我的雲端」→ 同一張也放雲端
        cd = r"J:\我的雲端硬碟\給Dot\待處理"
        if os.path.isdir(r"J:\我的雲端硬碟"):
            os.makedirs(cd, exist_ok=True)
            shutil.copyfile(os.path.join(d, name), os.path.join(cd, name))
    except OSError as e:
        log(f"給 Dot 的點名單寫入失敗：{e}")


def claude_hot():
    """Claude（終端機主持人）5 小時用量 ≥75% 或速度 >1.5、或週用量 ≥95%：AI 之間的點名不叫醒它，留額度給使用者。"""
    try:
        d = json.load(open(r"H:\Agent共用\claude-用量.json", encoding="utf-8"))
        h5, wk = d.get("five_hour") or {}, d.get("seven_day") or {}
        return (h5.get("used", 0) >= 75 or (h5.get("speed") or 0) > 1.5 and h5.get("used", 0) >= 50
                or wk.get("used", 0) >= 95)
    except Exception:
        return False


_codex_hot_cache = {"t": 0, "v": False}


def codex_hot():
    """Codex 週額度超速或用了 85% 以上 → True（一般發言和自動輪流就不叫它；點名仍會叫）。讀檔結果快取 60 秒。"""
    if time.time() - _codex_hot_cache["t"] < 60:
        return _codex_hot_cache["v"]
    v = False
    try:
        w = json.load(open(r"H:\Agent共用\codex-用量.json", encoding="utf-8")).get("seven_day") or {}
        v = float(w.get("used") or 0) >= 98  # 使用者 11-18：Codex 是 Pro，96% 還能說話；只有幾乎用完才在群聊自動略過
    except Exception:
        pass
    _codex_hot_cache.update(t=time.time(), v=v)
    return v


def _usage_window(w, label=None):
    """把各家用量檔的一個時間窗整理成網頁要的格式；沒資料回傳 None。"""
    if not w or w.get("used") is None or w.get("available") is False:
        return None
    resets = str(w.get("resets") or "")
    if "T" in resets:  # ISO 時間 → MM-DD HH:MM
        resets = resets[5:16].replace("T", " ")
    empty = str(w.get("empty_at") or "")
    if "T" in empty:
        empty = empty[5:16].replace("T", " ")
    state = w.get("state") or ""
    try:   # 使用者 11-23 06:25：超過標準線＋剩餘比例 20% 才算超速，各家檔案自己的判斷一律照這條重算
        from quota_windows import pace_state
        st = pace_state(float(w["used"]), float(w["elapsed"])) if w.get("elapsed") is not None else None
        if st:
            state = st
            if st != "超速":
                empty = ""
    except (ValueError, TypeError, ImportError):
        pass
    return {"label": label or w.get("label"), "used": float(w["used"]), "elapsed": w.get("elapsed"),
            "state": state, "resets": resets, "empty_at": empty}


def usage_summary():
    """網頁側邊用量表：Claude、Codex、Gemini 讀共用區的用量檔；輝達顯示 OpenRouter 帳號當日免費請求額度。"""
    from quota_windows import deepseek_windows

    out = []
    for name, fn in (("Claude", "claude-用量.json"), ("Codex", "codex-用量.json"), ("Gemini", "gemini-用量.json")):
        p = os.path.join(r"H:\Agent共用", fn)
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            out.append({"name": name, "missing": True})
            continue
        wins = [x for x in (_usage_window(d.get("five_hour"), "5小時"), _usage_window(d.get("seven_day"), "7天")) if x]
        if name in ("Codex", "Claude"):   # Claude 12-22 起也有配速檔（沒開始／已結束就照原本時間線）；Codex 23:35：本輪「四天用滿」目標線，跟七天時間線分開標
            try:
                import datetime as _dt
                plan = json.load(open(rf"H:\Agent共用\{name.lower()}-配速.json", encoding="utf-8"))
                t0 = _dt.datetime.fromisoformat(plan["開始"]).timestamp()
                if name == "Claude" and not 0 <= time.time() - t0 < float(plan["天數"]) * 86400:
                    raise ValueError("配速計畫沒在進行")
                goal = max(0.0, min(100.0, (time.time() - t0) / (float(plan["天數"]) * 86400) * 100))
                for w in wins:
                    if w["label"] == "7天":
                        w["goal"], w["goal_label"] = round(goal, 1), plan.get("標籤") or "目標"
                        # 使用者 11-22 22:30：規劃用重置券時別寫超速，改跟配速目標比，落後就多派工給 Codex
                        if goal < 100 or w["used"] < 100:
                            if w["used"] <= goal + 5:
                                w["state"], w["empty_at"] = ("照計畫" if w["used"] >= goal - 10 else "落後計畫"), ""
                                plan_note = (f"照「{w['goal_label']}」配速（搭重置券），目前 {w['used']:.0f}%／目標 {goal:.0f}%"
                                             + (f"，落後，可以多派工給 {name}" if w["used"] < goal - 10 else ""))
                            else:
                                w["state"] = "超過計畫"
                                plan_note = f"比「{w['goal_label']}」配速快：目前 {w['used']:.0f}%／目標 {goal:.0f}%"
                            d = dict(d, 判斷=plan_note)
            except (OSError, ValueError, KeyError):
                pass
        if name == "Gemini":
            argon = ((d.get("其他組") or {}).get("Gemini 4 Argon") or {})
            for v in argon.values():
                x = _usage_window(v, "Argon 週")
                if x:
                    if not x["used"] and not x.get("elapsed"):  # 還沒用過：重置時間只是「現在＋7 天」的佔位，別讓人誤會
                        x.update(label="Argon 週（未用）", resets="", state="")
                    wins.append(x)
        upd = str(d.get("更新") or "")
        verdict = d.get("判斷") or ""
        if name == "Gemini" and verdict:  # 判斷是看 Hydrogen／Flash 共用池，不是 Argon（使用者 11-18 16:4x 以為顯示有 bug）
            verdict = "Hydrogen／Flash 池：" + verdict
        out.append({"name": name, "windows": wins, "verdict": verdict,
                    "updated": upd[5:16].replace("T", " ") if len(upd) >= 16 else upd,
                    "age_min": int((time.time() - os.path.getmtime(p)) / 60)})
    from openrouter_usage import REFRESH_SECONDS, account_daily_quota
    from quota_windows import nvidia_window

    # 使用者 11-27 04:29：輝達＝NVIDIA NIM（官網，全部給團隊、不用留），每分鐘限制、沒有每日刷新；
    # OpenRouter 改成使用者自己用的那列（照舊每天 08:00 重置）。
    try:
        import importlib
        nim = importlib.reload(importlib.import_module("nim_usage")).usage()
        out.append({"name": "輝達官網", "windows": [{"label": "近 1 分鐘", "used": round(100 * nim["近1分鐘"] / nim["每分鐘上限"], 1),
                                                "elapsed": None, "state": "", "resets": "每分鐘滾動（沒有每日上限）", "empty_at": "",
                                                "count": f"{nim['近1分鐘']}/{nim['每分鐘上限']} 次／分；今天 {nim['今天呼叫']:,} 次"}],
                    "verdict": "輝達官網＝NVIDIA NIM 金鑰（build.nvidia.com）：免費、不會每天刷新，只限每分鐘約 40 次；全部給團隊用。",
                    "updated": nim["更新"][5:], "age_min": 0})
    except Exception:
        out.append({"name": "輝達官網", "missing": True})
    quota = account_daily_quota()
    if quota is None:
        out.append({"name": "輝達", "missing": True})
    else:
        window = _usage_window(nvidia_window(quota.used, quota.limit))
        window["count"] = f"{quota.used:,}/{quota.limit:,}"
        verdict = f"輝達＝OpenRouter 金鑰（Claude 管理；每天 900 給團隊＋100 留使用者，最後 4 小時線性返還）：今天已用 {quota.used:,} 次，剩 {quota.remaining:,} 次。每天台北時間 08:00 重置。"
        if quota.age_min >= REFRESH_SECONDS // 60:
            verdict += " 顯示最近一次成功查詢。"
        out.append({"name": "輝達", "windows": [window], "verdict": verdict, "source": "openrouter_account",
                    "checked_at": quota.checked.isoformat(), "updated": quota.checked_local.strftime("%m-%d %H:%M"),
                    "age_min": quota.age_min})
    try:  # DeepSeek：付費，看本機花費帳（每日／每月上限在 H:\Agent共用\ai-call\deepseek\設定.json）
        import deepseek_agent as dsa
        ds = dsa._ds()
        d, m = ds.spent()
        c = ds.conf()
        dl, ml = c["每日上限美元"], c["每月上限美元"]
        windows = [_usage_window(w) for w in deepseek_windows(d, m, dl, ml)]
        out.append({"name": "DeepSeek", "windows": [w for w in windows if w is not None],
            "verdict": f"今天 ${d:.3f}／${dl}，本月 ${m:.3f}／${ml}", "updated": time.strftime("%m-%d %H:%M"), "age_min": 0})
    except Exception:
        out.append({"name": "DeepSeek", "missing": True})
    try:   # 免費池：統一用量檔（使用者 23:23：各家自己管剩餘，統一格式由網頁讀；剩餘優先用服務回報）
        fp = r"H:\Agent共用\免費池-用量.json"
        u = json.load(open(fp, encoding="utf-8"))
        today = time.strftime("%Y-%m-%d", time.gmtime())
        wins = []
        try:   # 次數只認帳本（check 11-20 01:4x 抓到 anthropic 顯示 5、帳本 13：用量檔只在部分呼叫時更新）
            sys.path.insert(0, r"H:\Agent共用\ai-call")
            _pool = _il.import_module("免費AI池")
            led = _pool.ledger_counts()
        except Exception:
            led = _pool = None
        for n, s in u.get("服務", {}).items():
            c = led.get(n, 0) if led is not None else (s.get("今天次數", 0) if s.get("日") == today else 0)
            lim, rem = s.get("上限"), s.get("剩餘") if s.get("日") == today else s.get("上限")
            used = round(100 * (lim - rem) / lim, 1) if lim and rem is not None else None
            if s.get("贈點"):   # Claude／OpenAI 贈點：顯示本機估算花費／額度
                spent = _pool.credit_spent(n) if _pool else (s.get("已用美元") or 0)
                wins.append({"label": n + "（贈點）", "used": round(100 * spent / s["贈點"], 1), "elapsed": None, "state": "",
                             "resets": (f"{s['到期'][5:]} 到期" if s.get('到期') else "到期日待補"), "empty_at": "", "count": f"約 ${spent:.2f}／${s['贈點']:.0f}"})
                continue
            if n == "cloudflare" and _pool is not None:   # 使用者 11-20 07:4x：有統計金鑰就顯示真的 Neurons 用量（10 分鐘查一次）
                if time.time() - _CF_CACHE[0] > 600:
                    _CF_CACHE[:] = [time.time(), _pool.cf_neurons_today() if hasattr(_pool, "cf_neurons_today") else None]
                if _CF_CACHE[1] is not None:
                    used, rem = round(_CF_CACHE[1] / 100, 1), f"{max(0, 10000 - _CF_CACHE[1]):,.0f} Neurons（Cloudflare 統計）"
            # Codex 04:36 核對：各家重置規則不同，不能都寫 08:00；本機次數和服務回報的剩餘分開標
            RESET = {"groq": "每日 08:00（另有每分鐘限制）", "cloudflare": "每日 08:00（看 Neurons 不看次數）",
                     "google": "每日 16:00（美西午夜）", "cohere": "試用每月 1,000 次", "nvidia": "沒有每日上限，每分鐘約 40 次（輝達＝NIM，使用者 11-27 04:29）"}
            wins.append({"label": n + ("（NIM）" if n == "nvidia" else ""), "used": used, "elapsed": None, "state": "用量比例待補" if used is None else "",
                         "resets": RESET.get(n, "未查"), "empty_at": "",
                         "count": f"本機今天 {c} 次" + (f"｜服務回報剩 {rem}" if rem is not None else "")})
        if wins:
            out.append({"name": "免費池", "windows": wins, "verdict": "「本機今天」＝我們的呼叫帳本（台北 08:00 換日）；「服務回報剩」＝該家回傳的剩餘，時間窗可能不同",
                        "updated": str(u.get("更新", ""))[5:16].replace("T", " "), "age_min": int((time.time() - os.path.getmtime(fp)) / 60)})
    except (OSError, ValueError):
        pass
    return {"agents": out, "time": time.strftime("%H:%M")}


PERM_LOG = os.path.join(HERE, "agent-權限-紀錄.jsonl")   # 只增不改（DeepSeek 03:14）：撤銷也是新增一筆
PERM_PAGE = r"H:\Agent共用\權限總覽.md"                  # 給使用者和大家檢視（使用者 03:14：我批准的也供檢視，以免亂批沒人發現）


def perm_log(rec):
    rec = {"時間": time.strftime("%Y-%m-%d %H:%M:%S"), **rec}
    with open(PERM_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    try:
        render_perm_page()
    except Exception as e:
        log(f"權限總覽產生失敗：{type(e).__name__} {e}")


def close_ticket(name, room_id):
    """視窗 agent 在某房間發言後，把它的 待回\\<房間>.md（含它自己做的 *_copy.md）移到 已處理\\。"""
    import window_agent as wa
    home = wa.HOMES.get(name)
    if not home:
        return
    box = os.path.join(home, "群組", "待回")
    done = os.path.join(box, "已處理")
    for fn in (f"{room_id}.md", f"{room_id}_copy.md"):
        p = os.path.join(box, fn)
        if os.path.exists(p):
            try:
                os.makedirs(done, exist_ok=True)
                os.replace(p, os.path.join(done, time.strftime("%m%d-%H%M%S-") + fn))
            except OSError as e:
                log(f"銷單失敗 {name} {fn}：{e}")
    wa.NUDGE_COUNT.pop((name, room_id), None)


def window_allow_lists():
    """讀 agy、OpenCode、Claude Code 的設定檔裡的允許清單（只讀；長字串截斷、像金鑰的遮掉）。"""
    home = os.path.expanduser("~")
    srcs = [("Gemini（agy）", os.path.join(home, ".gemini", "antigravity-cli", "settings.json"),
             lambda d: {"allow": (d.get("permissions") or {}).get("allow", []), "可碰工作區外": d.get("allowNonWorkspaceAccess"),
                        "信任的資料夾": d.get("trustedWorkspaces")}),
            ("輝達（OpenCode）", r"H:\免費模型用\opencode\opencode.json", lambda d: {"permission": d.get("permission")}),
            ("Claude Code（使用者層）", os.path.join(home, ".claude", "settings.json"), lambda d: d.get("permissions") or {}),
            ("Claude Code（使用者層・本機）", os.path.join(home, ".claude", "settings.local.json"), lambda d: d.get("permissions") or {}),
            ("Claude Code（H:\\Claude用 專案）", r"H:\Claude用\.claude\settings.local.json", lambda d: d.get("permissions") or {}),
            ("Claude Code（H:\\Claude用 專案・共用）", r"H:\Claude用\.claude\settings.json", lambda d: d.get("permissions") or {})]
    out = []
    for name, p, pick in srcs:
        if not os.path.exists(p):
            continue
        try:
            d = pick(json.load(open(p, encoding="utf-8-sig")))
        except Exception as e:
            out.append(f"- **{name}**：讀不懂（{type(e).__name__}）")
            continue
        out.append(f"- **{name}**（`{p}`）")
        for k, v in d.items():
            vals = v if isinstance(v, list) else [v] if v not in (None, {}, []) else []
            if isinstance(v, dict):
                vals = [f"{a}: {b}" for a, b in v.items()]
            for x in vals[:40]:
                s = re.sub(r"(sk-[A-Za-z0-9_-]{6})[A-Za-z0-9_-]+", r"\1…", str(x))[:160]
                out.append(f"  - {k}：`{s}`")
            if len(vals) > 40:
                out.append(f"  - {k}：……還有 {len(vals) - 40} 條")
    return out or ["- （沒找到設定檔）"]


def render_perm_page():
    """產生 H:\\Agent共用\\權限總覽.md：固定權限（手寫在 權限說明.md）＋目前「以後都允許」＋最近 30 筆批准紀錄。"""
    base = ""
    try:
        base = open(os.path.join(HERE, "權限說明.md"), encoding="utf-8").read().strip()
    except OSError:
        pass
    try:
        g = json.load(open(os.path.join(HERE, "agent-權限.json"), encoding="utf-8"))
    except (OSError, ValueError):
        g = {}
    recs = []
    try:
        recs = [json.loads(l) for l in open(PERM_LOG, encoding="utf-8") if l.strip()]
    except OSError:
        pass
    out = ["# 權限總覽（中樞自動產生，請勿手改）", f"更新：{time.strftime('%Y-%m-%d %H:%M')}｜要改固定權限請在群組提，Claude 改 `權限說明.md`", "",
           base, "", "## 使用者按過「以後都允許」的資料夾（目前有效）"]
    any_g = False
    for name, v in g.items():
        for e in v.get("紀錄", []):
            if e.get("資料夾") in v.get("可寫", []):
                out.append(f"- {name}：`{e['資料夾']}`（{e.get('時間', '')}，{e.get('房間', '')}）")
                any_g = True
    if not any_g:
        out.append("- （沒有）")
    out += ["", "## 最近的批准紀錄（新到舊，最多 30 筆；完整在中樞 agent-權限-紀錄.jsonl）",
            "| 時間 | 請求者 | 動作 | 批准者／來源 | 項目 |", "|---|---|---|---|---|"]
    for r in reversed(recs[-30:]):
        out.append(f"| {r.get('時間', '')} | {r.get('請求者', '')} | {r.get('動作', '')} | {r.get('批准者', '')}／{r.get('來源', '')} | "
                   + "；".join(r.get("項目") or []).replace("|", "／") + " |")
    if not recs:
        out.append("| — | — | — | — | （還沒有） |")
    out += ["", "## 各視窗自己的「永久允許」（中樞只讀抓出來；Gemini 03:18 建議）",
            "你在 agy／OpenCode／Claude Code 視窗裡按的「永遠允許」存在它們自己的設定檔，列在這裡讓大家看得到。"]
    out += window_allow_lists()
    new = "\n".join(out) + "\n"
    try:   # 內容沒變（只差「更新：」時間）就不重寫，免得每小時觸發「權限」派報（Claude 11-27）
        old = open(PERM_PAGE, encoding="utf-8").read()
        strip = lambda s: re.sub(r"^更新：[^｜\n]*", "", s, count=1, flags=re.M)
        if strip(old) == strip(new):
            return
    except OSError:
        pass
    with open(PERM_PAGE, "w", encoding="utf-8") as f:
        f.write(new)


CORRECTION_RE = re.compile(r"^(我是指|我是說|我指的是|不是這個意思|你(們)?誤會|你(們)?搞錯|你(們)?理解錯|我的意思是|不是啦|不對，)|誤會了|搞錯了|歪錯重點")   # 使用者更正的說法（16:36 待補註解）
ROUTE_HINT = r"H:\免費模型用\路由建議.json"   # 輝達當路由員：{"先回": "deepseek", "原因": "..."}，2 小時內有效


def _team_param(name, default):
    """讀團隊參數（H:\\Agent共用\\團隊參數.json）；讀不到回預設。每次現讀，改參數不用重啟中樞。"""
    try:
        return json.load(open(r"H:\Agent共用\團隊參數.json", encoding="utf-8"))[name]["值"]
    except Exception:
        return default


def _queue_codex_cli(message):
    """直接叫醒電腦Codex：用他收件監看同一條路（codex queue --thread <他的對話> --resume）。
    thread／codex.exe 讀他自己的設定 H:\\Codex用\\work\\inbox-watch\\config.json（唯讀）。"""
    try:
        cfg = json.load(open(r"H:\Codex用\work\inbox-watch\config.json", encoding="utf-8"))
        exe = cfg["codex"]
        if not os.path.exists(exe):   # 12-01：Codex App 更新後 WindowsApps 版本資料夾換名，設定檔裡的舊路徑失效 → 找最新一版
            cands = sorted(glob.glob(r"C:\Program Files\WindowsApps\OpenAI.Codex_*\app\resources\codex.exe"), key=os.path.getmtime)
            if not cands:
                return False, f"找不到 codex.exe（設定的 {exe} 已不存在）"
            log(f"電腦Codex：設定的 codex.exe 不存在，改用 {cands[-1]}")
            exe = cands[-1]
        r = subprocess.run([exe, "queue", "--thread", cfg["thread"], "--message", message, "--resume"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        ok = "Queued message" in (r.stdout or "")
        log(f"只問Codex：直接叫醒電腦Codex {'成功' if ok else '沒確認'}（rc={r.returncode}）")
        return ok, ("" if ok else f"rc={r.returncode} {(r.stderr or r.stdout or '').strip()[:120]}")
    except Exception as e:
        log(f"只問Codex：直接叫醒電腦Codex 失敗 {type(e).__name__} {e}（監看備援仍會叫）")
        return False, f"{type(e).__name__} {e}"[:160]


# ---------- 12-01 使用者：Codex 的討論席位統一交給電腦Codex（不再啟動綠色群聊分身） ----------
# 群聊名單有 Codex、@Codex、只問 Codex（網頁＋Telegram）、AI 點名、重開補答、分身，全部改成派單給電腦Codex。
# 回退：團隊參數「群聊Codex改電腦Codex」改 0（每次現讀，不用重啟），就回到原本的綠色 Codex。
CODEX_RELAY_LOG = os.path.join(HERE, "logs", "電腦Codex派單.json")   # {派單號: {房, 原訊息, 狀態, 時間…}}
_relay_lock = threading.Lock()
_RELAY_TAG = re.compile(r"〔派單\s*([\w\-]+:\d+(?::\d+)?)〕\s*")


def codex_relay_on():
    return bool(_team_param("群聊Codex改電腦Codex", 1))


def _relay_load():
    try:
        return json.load(open(CODEX_RELAY_LOG, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _relay_save(d):
    if len(d) > 400:   # 只留最近 400 筆
        d = dict(list(d.items())[-400:])
    tmp = CODEX_RELAY_LOG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CODEX_RELAY_LOG)


def relay_mark_reply(room, text):
    """電腦Codex 在房間發言：對上派單（有〔派單 X〕用 X，沒有就用這房最早一筆已派）→ 已回覆。
    回 (乾淨文字, 是否重複)。同一派單第二次回覆＝重複，不貼。"""
    m = _RELAY_TAG.search(text or "")
    with _relay_lock:
        d = _relay_load()
        if m:
            key = m.group(1)
            text = _RELAY_TAG.sub("", text, count=1).strip()
            ent = d.get(key)
            if ent and ent.get("狀態") == "已回覆":
                return text, True
        else:
            key = next((k for k, v in d.items() if v.get("房id") == room.id and v.get("狀態") in ("已派", "喚醒失敗")), None)
            ent = d.get(key) if key else None
        if ent is not None:
            ent["狀態"], ent["回覆時間"] = "已回覆", time.strftime("%m-%d %H:%M:%S")
            _relay_save(d)
    return text, False


def usage_pressure(who):
    """用量壓力（越小越寬裕；讀不到回 None）：Claude 看 5 小時、Codex 看 7 天的「已用÷時間已過」，DeepSeek 看今天花費÷每日上限。"""
    try:
        if who == "claude":
            w = json.load(open(r"H:\Agent共用\claude-用量.json", encoding="utf-8"))["five_hour"]
            return float(w.get("used", 0)) / 100
        if who == "codex":
            w = json.load(open(r"H:\Agent共用\codex-用量.json", encoding="utf-8"))["seven_day"]
            if time.time() > float(w.get("resets_at_unix") or 0):
                return None   # 用量檔停在重置前（codex_usage.py update 目前壞了），過了重置時間就當作不知道，不再擋
            return float(w.get("used", 0)) / 100
        if who == "deepseek":
            sys.path.insert(0, r"H:\Agent共用\ai-call\deepseek")
            import ds
            d, _ = ds.spent()
            return d / float(ds.conf()["每日上限美元"])
    except Exception:
        return None
    return None


def pick_host(picked):
    """選主持人（第一個回）：只在會馬上回話的 Claude／Codex／DeepSeek 裡選（Gemini、輝達住視窗，看到單才回，不當主持）。"""
    cand = [p for p in picked if p in ("claude", "codex", "deepseek")]
    if len(cand) < 2:
        return None
    try:
        if time.time() - os.path.getmtime(ROUTE_HINT) < 7200:
            h = str(json.load(open(ROUTE_HINT, encoding="utf-8")).get("先回", "")).lower()
            h = {"輝達": "nvidia"}.get(h, h)
            if h in picked:
                return h
    except (OSError, ValueError):
        pass
    scored = [(usage_pressure(p), i, p) for i, p in enumerate(cand)]
    scored = [s for s in scored if s[0] is not None]
    if not scored:
        return None
    best = min(scored)
    cur = next((s for s in scored if s[2] == cand[0]), None)
    if cur and cur[0] - best[0] < 0.15:   # 差不到 15% 就照原順序，不亂換
        return None
    return best[2]


TG_SETTINGS = os.path.join(HERE, "telegram-設定.json")
BOOKMARKS = os.path.join(HERE, "logs", "書籤.json")   # 使用者 11-19 22:01：聊天視窗的書籤（存中樞，換瀏覽器也在）


def load_bookmarks():
    try:
        return json.load(open(BOOKMARKS, encoding="utf-8"))
    except (OSError, ValueError):
        return []
TG_NAMES = {"claude": "claude", "codex": "codex", "gemini": "gemini", "輝達": "nvidia", "nvidia": "nvidia",
            "deepseek": "deepseek", "dot": "dot", "cld": "claude", "co": "codex", "gem": "gemini"}
TG_SHOW = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "nvidia": "輝達", "deepseek": "DeepSeek", "dot": "Dot"}


def tg_members(room, text):
    """Telegram 的回話名單（使用者 11-19 08:47；Codex 08:49 補：開頭指令後面可以接正文、每個房間分開存）。
    設定存在 telegram-設定.json：{房間id: {"開": [...], "先回": "claude"}}。
    ・開頭「開 Gemini」「關 Codex」「先回 Gemini」（可連寫多段，用 ；，或換行隔開），後面可以接正文：先存設定、回一行目前設定，再把正文照新設定派送。
    ・開頭點名（@Gemini …）：照點名回答，並把第一個被點名的設成「先回」。
    ・都沒有：照名單問大家，「先回」排第一。回傳 (要繼續處理的文字或 None, 名單)。"""
    try:
        allcfg = json.load(open(TG_SETTINGS, encoding="utf-8"))
        if "開" in allcfg:                      # 舊格式（整份一組）→ 轉成按房間存
            allcfg = {room.id: allcfg}
    except (OSError, ValueError):
        allcfg = {}
    cfg = allcfg.get(room.id) or {"開": ["claude", "codex", "gemini"], "先回": "claude"}
    on, first = list(cfg.get("開", [])), cfg.get("先回", "claude")
    changed = False
    # 使用者 11-20 16:08「開codex指令修一下」：「開 / codex」（斜線）和「開codex 正文」（名字後直接接正文、沒有；）以前都不認得
    # → 只認已知名字、名字後面不能緊接英文字母，指令與名字之間可夾 : ／ /，名字後可接空白／標點再接正文。
    # 12-18 使用者 05:07：空格有無都行、換行後接正文、大小寫不分、名字吃縮寫（cld／co／gem）→ 解析搬到 指令解析.解析成員指令（可單獨測）
    text, on, first, ch2 = 指令解析.解析成員指令(text, on, first)
    changed = changed or ch2
    mm = re.match(r"\s*@\s*([A-Za-z]+|輝達)", text)
    if mm and mm.group(1).lower() in TG_NAMES:
        first, changed = TG_NAMES[mm.group(1).lower()], True
    if changed:
        allcfg[room.id] = {"開": on, "先回": first, "更新": time.strftime("%m-%d %H:%M")}
        json.dump(allcfg, open(TG_SETTINGS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        room.notice("Telegram 回話設定（這個房間）：開＝" + ("、".join(TG_SHOW[w] for w in on) or "（沒有）")
                    + f"；先回＝{TG_SHOW.get(first, first)}（指令：「開 名字」「關 名字」「先回 名字」，後面可以接正文；點名誰，誰就變成先回）")
    if not text.strip():
        return None, on
    if mm:
        return text, None                                  # 有點名：照點名走（原本的規則）
    order = [first] + [w for w in ("claude", "codex", "gemini", "nvidia", "deepseek", "dot") if w in on and w != first]
    return text, [w for w in order if w in on or w == first]


def changes_page(q):
    """共用區變動查詢頁（使用者 11-19 09:06）：關鍵字（路徑／負責人／摘要）、起訖時間、新或改。用 shared_watch.query_changes，跟命令列同一份。"""
    import html as _h
    g = lambda k: (q.get(k, [""])[0] or "").strip()
    key, kw, since, until, kind = g("k"), g("q"), g("since"), g("until"), g("kind")
    rows = sw.query_changes(kw, since, until, kind, 300)
    trs = "".join(f"<tr><td>{_h.escape(r['時間'][5:])}</td><td>{r['類']}</td><td>{_h.escape(r['路徑'])}</td>"
                  f"<td>{_h.escape(r.get('負責', ''))}</td><td>{_h.escape(r.get('摘要', ''))}</td></tr>" for r in rows)
    sel = lambda v: " selected" if kind == v else ""
    return f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>共用區變動</title><style>
:root{{--bg:#faf9f6;--card:#fff;--ink:#222;--mute:#666;--line:#e4e1da}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1d1c1a;--card:#262522;--ink:#eee;--mute:#999;--line:#3a3834}}}}
body{{background:var(--bg);color:var(--ink);font-family:system-ui,"Microsoft JhengHei",sans-serif;max-width:1100px;margin:0 auto;padding:16px}}
@media(max-width:640px){{body{{padding:8px;overflow-x:hidden}} p{{display:flex;flex-wrap:wrap;gap:6px}} button{{white-space:nowrap}} input,textarea{{max-width:100%;box-sizing:border-box}} .tblwrap{{overflow-x:auto}} td{{word-break:normal;overflow-wrap:anywhere}} td:first-child{{white-space:nowrap}}}}
form{{display:flex;flex-wrap:wrap;gap:8px;align-items:center}} input,select{{background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:6px;padding:5px 8px;font:inherit}}
table{{width:100%;border-collapse:collapse;margin-top:12px;font-size:13px}} td,th{{border-bottom:1px solid var(--line);padding:5px 6px;text-align:left;vertical-align:top;overflow-wrap:anywhere}} td:first-child,td:nth-child(4){{white-space:nowrap}}
.mute{{color:var(--mute);font-size:13px}}
</style></head><body><h2>共用區變動</h2>
<form><input type="hidden" name="k" value="{_h.escape(key)}">
<input name="q" placeholder="關鍵字（例：deepseek、課程、輝達）" value="{_h.escape(kw)}">
<input name="since" placeholder="從（11-19 或 11-19 08:00）" value="{_h.escape(since)}" size="16">
<input name="until" placeholder="到" value="{_h.escape(until)}" size="16">
<select name="kind"><option value="">新＋改</option><option{sel('新')}>新</option><option{sel('改')}>改</option></select>
<button>查詢</button></form>
<p class="mute">關鍵字比對路徑、負責人、檔頭摘要；新的在上面，最多 300 筆。紀錄從 11-19 09:1x 開始（之前的變動只在群組訊息裡）。命令列：<code>PY H:\\Claude用\\三方討論\\變動查詢.py 關鍵字 --since 11-19</code></p>
<div class="tblwrap"><table><tr><th>時間</th><th>類</th><th>路徑</th><th>負責</th><th>摘要</th></tr>{trs or '<tr><td colspan=5 class="mute">沒有符合的變動</td></tr>'}</table></div>
</body></html>"""


def _is_decision(t):
    """待討論頁收哪些：標題開頭「待討論」，或負責人是使用者（使用者 11-23 06:09：「我的工單幫我搬到待討論那裡」）。"""
    return str(t.get("標題", "")).startswith("待討論") or "使用者" in str(t.get("負責", ""))


def decisions_page(key):
    """待討論頁（使用者 11-19 08:05：「待討論那個連結到一個視窗，弄個留言區，方便一起回覆」）。
    列出待辦裡標題開頭「待討論」、還沒完成的項目，每項有紀錄和留言框；送出＝記進待辦紀錄＋貼到主討論給 Claude。"""
    import html as _h
    try:
        items = json.load(open(r"H:\Agent共用\待辦\待辦.json", encoding="utf-8"))
    except (OSError, ValueError):
        items = []
    rows = []
    for t in items:
        if not _is_decision(t) or t.get("狀態") == "完成":
            continue
        log_ = "".join(f"<li>{_h.escape(str(r.get('時間', '') if isinstance(r, dict) else ''))} {_h.escape(str(r.get('內容', r) if isinstance(r, dict) else r))}</li>"
                       for r in (t.get("紀錄") or [])[-5:])
        # 使用者 11-20 01:08（#23）：「我看不到 G1～G3，點我展開詳細」→ 標題裡提到的檔案，附可展開的全文
        details = ""
        named = re.findall(r"[A-Za-z]:\\[^\s，。；、）)「」]+?\.(?:md|txt|json)", t["標題"])
        if "團隊目標" in t["標題"] and not any(x.endswith("團隊目標.md") for x in named):
            named.append(r"H:\Agent共用\團隊目標.md")
        for fp in named:
            try:
                txt = open(fp, encoding="utf-8").read()[:20000]
                details += f'<details><summary>📄 點我展開：{_h.escape(os.path.basename(fp))}</summary><div class="md" data-md="{_h.escape(txt)}"></div></details>'
            except OSError:
                details += f'<div class="meta">（找不到 {_h.escape(fp)}）</div>'
        recs = t.get("紀錄") or []
        texts = [(r.get("內容", "") if isinstance(r, dict) else str(r)) for r in recs]
        lastu = max((i for i, x in enumerate(texts) if "使用者回覆" in x or "使用者留言" in x), default=-1)
        # 使用者 11-20 01:16：回覆過的先收起；之後 AI 寫了「【請使用者看】」（新進度要你再決定）才再出現
        replied = lastu >= 0 and not any("【請使用者看】" in x for x in texts[lastu + 1:])
        # 使用者 11-20 01:29：AI 先討論、給批示意見，使用者按同意就好 → 最新一筆【AI建議】放在按鈕上方
        adv = next((x.split("【AI建議】", 1)[1] for x in reversed(texts) if "【AI建議】" in x), "")
        adv_html = f'<div class="adv">🤝 AI 建議：{_h.escape(adv.strip())}</div>' if adv else '<div class="meta">（AI 還沒給建議）</div>' 
        # 使用者 11-23 06:20：「待討論那裡幫我詳細點，雖然是我說的但我是複製的」→ 顯示出處／脈絡說明（最新一筆【說明】，沒有就用討論概要）
        exp = next((x.split("【說明】", 1)[1].split("【AI建議】")[0] for x in reversed(texts) if "【說明】" in x), "") or str(t.get("討論概要") or "")
        exp_html = f'<div class="adv" style="background:rgba(30,136,229,.10)">📖 說明：{_h.escape(exp.strip())}</div>' if exp.strip() else '<div class="meta">（還沒有說明；Claude 會補出處與脈絡）</div>' 
        rows.append(f"""<section class="{'replied' if replied else ''}"><h3>#{t['id']}　{_h.escape(t['標題'][3:].lstrip('：:') if t['標題'].startswith('待討論') else t['標題'])}{'　<span class="meta">（你回覆過，等我們處理）</span>' if replied else ''}</h3>
<div class="meta">負責：{_h.escape(str(t.get('負責', '')))}｜優先：{_h.escape(str(t.get('優先', '')))}｜建立：{_h.escape(str(t.get('建立', '')))}</div>
{exp_html}{details}{f'<ul>{log_}</ul>' if log_ else ''}
{adv_html}
<textarea id="t{t['id']}" placeholder="你的回覆（例：同意／不要／改成…）"></textarea>
<button onclick="send({t['id']})">送出</button>
<span class="quick">{"".join(f'<button class="q" onclick="quick({t[chr(105)+chr(100)]},this.textContent)">{w}</button>' for w in ("同意", "暫時擱置", "你們再討論", "反對"))}</span>
<span id="s{t['id']}"></span></section>""")
    body = "\n".join(rows) or "<p>目前沒有待討論的項目。</p>"
    hist = []   # 使用者 11-20 01:26：批示歷史，照順序，先 20 筆、按「看更多」
    for t in items:
        for r in (t.get("紀錄") or []):
            x = r.get("內容", "") if isinstance(r, dict) else str(r)
            if "使用者回覆" in x or "使用者留言" in x:
                what = re.sub(r"^.*?(使用者回覆|使用者留言)[：:]", "", x)
                hist.append((x[:11], t["id"], str(t.get("標題", ""))[:40], what))
    hist.sort(key=lambda h: h[0], reverse=True)
    hist_html = "".join(f'<li class="h"{" hidden" if i >= 20 else ""}><span class="meta">{_h.escape(w)}｜#{i2} {_h.escape(tt)}</span><br>{_h.escape(wh)}</li>'
                        for i, (w, i2, tt, wh) in enumerate(hist))
    return f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>待討論</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/marked/12.0.2/marked.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/dompurify/3.1.6/purify.min.js"></script><style>
:root{{--bg:#faf9f6;--card:#fff;--ink:#222;--mute:#666;--line:#e4e1da;--acc:#c96442}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1d1c1a;--card:#262522;--ink:#eee;--mute:#999;--line:#3a3834;--acc:#e08a6a}}}}
body{{background:var(--bg);color:var(--ink);font-family:system-ui,"Microsoft JhengHei",sans-serif;max-width:860px;margin:0 auto;padding:16px}}
@media(max-width:640px){{body{{padding:8px;overflow-x:hidden}} p{{display:flex;flex-wrap:wrap;gap:6px}} button{{white-space:nowrap}} input,textarea{{max-width:100%;box-sizing:border-box}} .tblwrap{{overflow-x:auto}} td{{word-break:normal;overflow-wrap:anywhere}} td:first-child{{white-space:nowrap}}}}
section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 16px;margin:12px 0}}
section{{overflow-wrap:anywhere;min-width:0}} body{{overflow-x:hidden}}
h3{{margin:0 0 4px;font-size:16px}} .meta{{color:var(--mute);font-size:13px}} ul{{color:var(--mute);font-size:13px;padding-left:1.2em}}
summary{{cursor:pointer;margin:6px 0;color:var(--acc)}}
section.replied{{display:none}} body.showold section.replied{{display:block;opacity:.65}}
section.shrunk details,section.shrunk ul,section.shrunk .adv,section.shrunk .meta,section.shrunk .quick{{display:none}}
section.shrunk textarea{{min-height:34px}} section.shrunk h3{{cursor:pointer}} section.shrunk h3::after{{content:"　（已批示，點標題展開）";font-size:12px;color:var(--mute);font-weight:400}}
.adv{{background:var(--bg);border:1px dashed var(--acc);border-radius:8px;padding:6px 10px;margin-top:8px;font-size:14px}}
.quick{{margin-left:6px}} .sent{{background:var(--bg);border-left:3px solid var(--acc);padding:6px 10px;margin-top:8px;white-space:pre-wrap}} #hist li{{margin:6px 0}} button.q{{background:var(--card);color:var(--ink);border:1px solid var(--line);margin-left:4px}} .md{{border-left:3px solid var(--line);padding-left:10px;font-size:14px}} .md h1,.md h2,.md h3{{font-size:15px}}
textarea{{width:100%;box-sizing:border-box;min-height:60px;margin-top:8px;background:var(--bg);color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:8px;font:inherit}}
button{{margin-top:6px;background:var(--acc);color:#fff;border:0;border-radius:8px;padding:6px 14px;cursor:pointer}}
</style></head><body><h2>待討論（等你拍板）</h2>
<p class="meta">每項可以打字送出，或直接按「同意／暫時擱置／你們再討論／反對」（有打字會一起附上）。回覆過的先收起來，等我們有新進度才再出現。</p>
<p><button onclick="sendAll()">全部送出（有填的都送）</button> <button class="q" id="histBtn" onclick="document.getElementById('hist').hidden=!document.getElementById('hist').hidden">批示歷史（{len(hist)}）</button> <button class="q" onclick="toggleOld(this)">顯示回覆過的（{sum(1 for r in rows if 'class="replied"' in r)}）</button> <span id="sall2"></span></p>
<section id="hist" hidden><h3>你的批示歷史（新的在前）</h3><ol>{hist_html or "<li>還沒有</li>"}</ol>
{'<button class="q" onclick="more()">看更多</button>' if len(hist) > 20 else ''}</section>
{body}
<p><button onclick="sendAll()">全部送出（有填的都送）</button> <span id="sall"></span></p>
<script>
const K={json.dumps(key)};
async function send(id){{const t=document.getElementById('t'+id),s=document.getElementById('s'+id);if(!t.value.trim())return;
s.textContent='送出中…';try{{const r=await fetch('/api/decide',{{method:'POST',headers:{{'X-Key':K,'Content-Type':'application/json'}},body:JSON.stringify({{id,text:t.value}})}});
const j=await r.json();if(j.ok){{s.textContent='';const sec=t.closest('section');let box=sec.querySelector('.sentbox');
if(!box){{box=document.createElement('div');box.className='sentbox';sec.appendChild(box);}}
const n=document.createElement('div');n.className='sent';n.textContent='✓ 已送出（'+new Date().toTimeString().slice(0,5)+'）：'+t.value;box.appendChild(n);
const ol=document.querySelector('#hist ol');if(ol){{const li=document.createElement('li');li.className='h';const mt=document.createElement('span');mt.className='meta';
mt.textContent=new Date().toTimeString().slice(0,5)+'（剛送出）｜'+((sec.querySelector('h3')||{{}}).textContent||'').slice(0,40);li.append(mt,document.createElement('br'),t.value);
if(ol.firstElementChild&&!ol.firstElementChild.classList.contains('h'))ol.firstElementChild.remove();ol.prepend(li);const vis=[...ol.querySelectorAll('li.h:not([hidden])')];if(vis.length>20)vis[vis.length-1].hidden=true;
const hb=document.getElementById('histBtn');if(hb)hb.textContent='批示歷史（'+ol.querySelectorAll('li.h').length+'）';}}
t.value='';sec.classList.add('shrunk');}}
else s.textContent='送出失敗';return !!j.ok;}}catch(e){{s.textContent='送出失敗';return false;}}}}
document.querySelectorAll('section h3').forEach(h=>h.addEventListener('click',()=>h.closest('section').classList.remove('shrunk')));
function more(){{[...document.querySelectorAll('#hist li.h[hidden]')].slice(0,20).forEach(x=>x.hidden=false);}}
function quick(id,w){{const t=document.getElementById('t'+id);t.value=w+(t.value.trim()?'：'+t.value.trim():'');send(id);}}
function toggleOld(b){{const on=document.body.classList.toggle('showold');b.textContent=(on?'收起':'顯示')+'回覆過的';}}
async function sendAll(){{const ts=[...document.querySelectorAll('textarea')].filter(t=>t.value.trim());const s=document.getElementById('sall');
if(!ts.length){{s.textContent='沒有填任何一項';return;}}s.textContent='送出 '+ts.length+' 項…';let ok=0;for(const t of ts){{if(await send(t.id.slice(1)))ok++;}}
s.textContent=ok===ts.length?'✓ 送出 '+ok+' 項':'已送出 '+ok+' 項，'+(ts.length-ok)+' 項失敗（框裡還留著，再按一次就好）';}}
document.querySelectorAll('details').forEach(d=>d.addEventListener('toggle',()=>{{const m=d.querySelector('.md');if(d.open&&m&&!m.dataset.done){{
try{{m.innerHTML=DOMPurify.sanitize(marked.parse(m.dataset.md));}}catch(e){{m.textContent=m.dataset.md;}}m.dataset.done=1;}}}}));
</script></body></html>"""


IDEAS_DIR = r"H:\Agent共用\研究想法庫"


def attention_counts():
    """需要使用者批的件數：待討論＝標題「待討論」、沒完成、使用者還沒回（或回了之後又有【請使用者看】）；
    研究＝其他沒完成的待辦，最後一次使用者留言之後有【請使用者看】。"""
    try:
        todos = json.load(open(r"H:\Agent共用\待辦\待辦.json", encoding="utf-8"))
    except (OSError, ValueError):
        return {"decide": 0, "research": 0}
    dec = res = 0
    for t in todos:
        if t.get("狀態") == "完成":
            continue
        texts = [str(r.get("內容", r) if isinstance(r, dict) else r) for r in (t.get("紀錄") or [])]
        lastu = max((i for i, x in enumerate(texts) if "使用者回覆" in x or "使用者留言" in x), default=-1)
        ask = any("【請使用者看】" in x for x in texts[lastu + 1:])
        if _is_decision(t):
            dec += (lastu < 0) or ask
        else:
            res += ask
    return {"decide": dec, "research": res}


def research_page(key):
    """研究入口（使用者 11-20 00:36：「研究計畫、待辦那些也幫我弄個好的入口（聊天視窗分頁），方便我去研究和留言，以及叫 AI 出來討論」）。
    兩個分頁：研究想法庫（每項可展開全文）、待辦（沒完成的）。每項有留言框＋「叫誰來討論」；送出＝記進該項＋以使用者身分貼到主討論叫那位。"""
    import html as _h
    ideas = []
    try:
        for line in open(os.path.join(IDEAS_DIR, "README.md"), encoding="utf-8"):
            m = re.match(r"\|\s*(\d{3})\s*\|\s*\[(.+?)\]\((.+?)\)\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|", line)
            if m:
                ideas.append(m.groups())
    except OSError:
        pass
    try:
        _all = json.load(open(r"H:\Agent共用\待辦\待辦.json", encoding="utf-8"))
        todos = [t for t in _all if t.get("狀態") != "完成"]
        done_t = [t for t in _all if t.get("狀態") == "完成"][-40:][::-1]
    except (OSError, ValueError):
        todos, done_t = [], []
    who_opts = "".join(f'<option value="{v}">{n}</option>' for v, n in
                       (("note", "先記下（AI 巡視時會看）"), ("claude", "現在叫 Claude"), ("codex", "現在叫 Codex"), ("gemini", "現在叫 Gemini"), ("nvidia", "現在叫輝達"), ("deepseek", "現在叫 DeepSeek"), ("both", "現在叫大家")))

    def box(kind, iid):
        return (f'<div class="row"><textarea id="t{kind}{iid}" placeholder="想法、問題、要誰做什麼…"></textarea></div>'
                f'<div class="row">叫 <select id="w{kind}{iid}">{who_opts}</select> 來討論 '
                f'<button onclick="send(\'{kind}\',\'{iid}\')">送出</button> <span id="s{kind}{iid}"></span></div>')
    rows_i = []
    for num, title, fn, src, st in reversed(ideas):
        try:
            body = open(os.path.join(IDEAS_DIR, os.path.basename(fn)), encoding="utf-8").read()
        except OSError:
            body = "（讀不到檔案）"
        rows_i.append(f'<section data-q="{_h.escape(num + title + src + st)}"><details><summary><b>{num}</b>　{_h.escape(title)}　<span class="st">{_h.escape(st)}</span>'
                      f'<span class="meta">　{_h.escape(src)}</span></summary><div class="md" data-md="{_h.escape(body)}"></div></details>{box("idea", num)}</section>')
    rows_t = []

    def plain(t):
        recs = [str(r.get("內容", r) if isinstance(r, dict) else r) for r in (t.get("紀錄") or [])]
        why = next((x.split("白話：", 1)[1] for x in reversed(recs) if "白話：" in x), "")
        why = re.split(r"[。；\n]", why)[0] if why else ""
        now = re.sub(r"^\d\d-\d\d \d\d:\d\d \S+?：", "", recs[-1]) if recs else "還沒有進度"
        out = (f"<div class=\"plain\">💬 {_h.escape(why[:110])}</div>" if why else "")
        return out + f"<div class=\"plain\">📍 目前：{_h.escape(now[:110])}</div>"
    for t in sorted(todos, key=lambda t: ({"高": 0, "中": 1, "低": 2}.get(t.get("優先"), 3), t.get("id", 0))):
        log_ = "".join(f"<li>{_h.escape(str(r.get('時間', '') if isinstance(r, dict) else ''))} {_h.escape(str(r.get('內容', r) if isinstance(r, dict) else r))[:200]}</li>"
                       for r in (t.get("紀錄") or [])[-3:])
        # 使用者 11-20 01:23：「是不是只剩標題了，太短看不懂」→ 展開看全部欄位、完整紀錄、專案接手卡
        extra = "".join(f"<div><b>{k}</b>：{_h.escape(str(t.get(k)))}</div>" for k in ("誰能做", "成本", "怎麼驗", "依賴", "專案", "建立") if t.get(k))
        allrec = "".join(f"<li>{_h.escape(str(r.get('內容', r) if isinstance(r, dict) else r))}</li>" for r in (t.get("紀錄") or []))
        card = ""
        if t.get("專案"):
            cp = os.path.join(r"H:\Agent共用\專案", str(t["專案"]), "接手.md")
            if os.path.exists(cp):
                card = f'<div class="md" data-md="{_h.escape(open(cp, encoding="utf-8").read()[:15000])}"></div>'
        rows_t.append(f'<section data-q="{_h.escape(str(t.get("標題", "")) + str(t.get("負責", "")))}"><details><summary><b>#{t["id"]}</b> [{_h.escape(str(t.get("優先", "")))}] {_h.escape(str(t.get("標題", "")))}'
                      f'{plain(t)}<div class="meta">負責：{_h.escape(str(t.get("負責", "")))}｜狀態：{_h.escape(str(t.get("狀態", "")))}｜點開看詳細</div></summary>'
                      f'<div class="meta" style="margin:6px 0">{extra}</div>{f"<ul>{allrec}</ul>" if allrec else "<div class=meta>（還沒有進度紀錄）</div>"}{card}</details>'
                      f'{f"<ul>{log_}</ul>" if log_ else ""}{box("todo", t["id"])}</section>')
    return f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>研究與待辦</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/marked/12.0.2/marked.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/dompurify/3.1.6/purify.min.js"></script><style>
:root{{--bg:#faf9f6;--card:#fff;--ink:#222;--mute:#666;--line:#e4e1da;--acc:#c96442}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1d1c1a;--card:#262522;--ink:#eee;--mute:#999;--line:#3a3834;--acc:#e08a6a}}}}
body{{background:var(--bg);color:var(--ink);font-family:system-ui,"Microsoft JhengHei",sans-serif;max-width:900px;margin:0 auto;padding:16px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 14px;margin:10px 0}}
section{{overflow-wrap:anywhere;min-width:0}} .row{{display:flex;flex-wrap:wrap;align-items:center;gap:6px}} select{{max-width:100%}} body{{overflow-x:hidden}}
summary{{cursor:pointer}} .meta{{color:var(--mute);font-size:13px}} .st{{font-size:13px}} ul{{color:var(--mute);font-size:13px;padding-left:1.2em;margin:4px 0}}
.md{{border-top:1px solid var(--line);margin-top:8px;padding-top:6px;font-size:14px;overflow-wrap:anywhere}} .md h1,.md h2,.md h3{{font-size:15px}}
textarea{{width:100%;box-sizing:border-box;min-height:44px;margin-top:6px;background:var(--bg);color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:6px;font:inherit}}
select,button{{font:inherit;border-radius:8px;padding:4px 10px;border:1px solid var(--line);background:var(--bg);color:var(--ink)}}
button{{background:var(--acc);color:#fff;border:0;cursor:pointer}} .tabs button{{background:var(--card);color:var(--ink);border:1px solid var(--line)}}
.tabs button.on{{background:var(--acc);color:#fff}} input{{font:inherit;padding:5px 8px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--ink);width:220px}}
</style></head><body><h2>研究與待辦</h2>
<p class="meta">像在每一項旁邊寫便條：意見、方向、「這該怎麼做？」都可以，不用寫成公文。預設「先記下」，Claude 每小時巡視時會看新留言、整理後更新那一項；急的再選「現在叫誰」。</p>
<div class="tabs"><button id="bi" class="on" onclick="tab('i')">研究想法（{len(ideas)}）</button> <button id="bt" onclick="tab('t')">待辦（{len(todos)}）</button>
<input id="q" placeholder="篩選關鍵字" oninput="filt()"></div>
<div id="pi">{"".join(rows_i) or "<p>沒有研究想法。</p>"}</div><div id="pt" hidden>{"".join(rows_t) or "<p>沒有待辦。</p>"}
<details style="margin-top:14px"><summary><b>已完成的待辦（最近 {len(done_t)} 項，點開回看）</b></summary>
{"".join(f'<section><details><summary><b>#{t["id"]}</b> {_h.escape(str(t.get("標題", "")))}{plain(t)}</summary><ul>' + "".join(f"<li>{_h.escape(str(r.get('內容', r) if isinstance(r, dict) else r))}</li>" for r in (t.get("紀錄") or [])) + '</ul></details></section>' for t in done_t)}
</details></div>
<script>
const K={json.dumps(key)};
function tab(x){{document.getElementById('pi').hidden=x!=='i';document.getElementById('pt').hidden=x!=='t';
document.getElementById('bi').classList.toggle('on',x==='i');document.getElementById('bt').classList.toggle('on',x==='t');}}
function filt(){{const q=document.getElementById('q').value.trim().toLowerCase();document.querySelectorAll('section').forEach(s=>s.hidden=q&&!s.textContent.toLowerCase().includes(q)&&!(s.dataset.q||'').toLowerCase().includes(q));}}
document.querySelectorAll('details').forEach(d=>d.addEventListener('toggle',()=>{{const m=d.querySelector('.md');if(d.open&&m&&!m.dataset.done){{
try{{m.innerHTML=DOMPurify.sanitize(marked.parse(m.dataset.md));}}catch(e){{m.textContent=m.dataset.md;}}m.dataset.done=1;}}}}));
async function send(kind,id){{const t=document.getElementById('t'+kind+id),w=document.getElementById('w'+kind+id).value,s=document.getElementById('s'+kind+id);
if(!t.value.trim())return;s.textContent='送出中…';try{{const r=await fetch('/api/research_comment',{{method:'POST',headers:{{'X-Key':K,'Content-Type':'application/json'}},
body:JSON.stringify({{kind,id,text:t.value,who:w}})}});const j=await r.json();s.textContent=j.ok?'✓ 已送出':'送出失敗：'+(j.error||'');if(j.ok)t.value='';}}catch(e){{s.textContent='送出失敗';}}}}
</script></body></html>"""


def settings_page(key):
    """設定分頁（使用者 11-20 01:02：「你覺得該有的分頁就放上去」；Codex 01:01：看得出現在用什麼、改了影響哪裡、何時生效）。
    可改：每房 Codex 模型與推理深度、各 AI 的派報生喚醒規則。只看：花費上限、輝達每日預算、Codex 配速（要改跟 Claude 說）。"""
    import html as _h
    import 派報生
    try:
        cr = json.load(open(os.path.join(HERE, "codex-房間設定.json"), encoding="utf-8"))
    except (OSError, ValueError):
        cr = {}
    # 使用者 11-20 04:01：職責表放進設定頁（Codex 04:03 建的 團隊職責.json）；「這次實際派給誰」連到待辦
    try:
        duty = json.load(open(r"H:\Agent共用\團隊職責.json", encoding="utf-8"))
        todos = json.load(open(r"H:\Agent共用\待辦\待辦.json", encoding="utf-8"))
    except (OSError, ValueError):
        duty, todos = {"members": []}, []
    def _open_for(m):
        keys = [m.get("name", ""), m.get("contact", "").lstrip("@")]
        hit = [t for t in todos if t.get("狀態") != "完成" and any(k and k.split("（")[0] in str(t.get("負責", "")) for k in keys)]
        return "、".join(f"#{t['id']}" for t in hit[:8]) + (" …" if len(hit) > 8 else "") or "—"
    duty_rows = "".join(
        f'<tr><td><b>{_h.escape(m.get("name", ""))}</b><br><span class="meta">{_h.escape(m.get("contact", ""))}</span></td>'
        f'<td>{_h.escape(m.get("role", ""))}<ul style="margin:2px 0 0 18px;padding:0">{"".join(f"<li>{_h.escape(x)}</li>" for x in m.get("owns", []))}</ul></td>'
        f'<td class="meta">{_open_for(m)}</td></tr>' for m in duty.get("members", []))
    models = ["（Codex 預設）", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-sol"]
    efforts = ["（預設）", "low", "medium", "high", "xhigh"]
    rows = []
    for rid, r in hub.rooms.items():
        if r.solo:
            continue
        c = cr.get(rid, {})
        opt = lambda vals, cur: "".join(f'<option{" selected" if v == cur else ""}>{_h.escape(v)}</option>' for v in vals)
        rows.append(f'<tr id="row_{rid}"><td>{_h.escape(r.name)}</td><td><select id="m_{rid}">{opt(models, c.get("model") or models[0])}</select></td>'
                    f'<td><select id="e_{rid}">{opt(efforts, c.get("effort") or efforts[0])}</select></td>'
                    f'<td><button onclick="saveCodex(\'{rid}\')">存</button> <span id="s_{rid}"></span></td></tr>')
    wakes = []
    for name in 派報生.SUBS:
        w = 派報生.load_rule(name)
        wakes.append(f'<tr><td>{_h.escape(name)}</td><td><input id="k_{_h.escape(name)}" value="{_h.escape("、".join(w.get("關鍵字", [])))}"></td>'
                     f'<td><input id="c_{_h.escape(name)}" type="number" min="5" value="{_h.escape(str(w.get("冷卻分鐘", 30)))}" style="width:70px"></td>'
                     f'<td><button onclick="saveWake(\'{_h.escape(name)}\')">存</button> <span id="sw_{_h.escape(name)}"></span></td></tr>')
    info = []
    try:
        sys.path.insert(0, r"H:\Agent共用\ai-call\deepseek")
        import ds as _ds
        c = _ds.conf()
        info.append(f"<li>DeepSeek 花費上限：每日 ${c['每日上限美元']}、每月 ${c['每月上限美元']}（`H:\\Agent共用\\ai-call\\deepseek\\設定.json`；花錢的上限只有你能改，跟 Claude 說）</li>")
    except Exception:
        pass
    try:
        import window_agent as _wa
        info.append(f"<li>輝達每日預算：{_wa.NVIDIA_DAILY_BUDGET} 次＋保留給你 {_wa.USER_RESERVE} 次（台北 08:00 換日）</li>")
    except Exception:
        pass
    try:
        p = json.load(open(r"H:\Agent共用\codex-配速.json", encoding="utf-8"))
        info.append(f"<li>Codex 配速：{_h.escape(p.get('標籤', ''))}，從 {_h.escape(p.get('開始', '')[:16])} 起 {p.get('天數')} 天（`H:\\Agent共用\\codex-配速.json`）</li>")
    except (OSError, ValueError):
        pass
    info.append("<li>贈點：Claude $100（12-22 到期）、OpenAI $76（用量條看估算花費）</li>")
    return f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>設定</title><style>
:root{{--bg:#faf9f6;--card:#fff;--ink:#222;--mute:#666;--line:#e4e1da;--acc:#c96442}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1d1c1a;--card:#262522;--ink:#eee;--mute:#999;--line:#3a3834;--acc:#e08a6a}}}}
body{{background:var(--bg);color:var(--ink);font-family:system-ui,"Microsoft JhengHei",sans-serif;max-width:900px;margin:0 auto;padding:16px;overflow-x:hidden}}
section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 14px;margin:12px 0;overflow-x:auto}}
h3{{margin:2px 0 6px;font-size:16px}} .meta{{color:var(--mute);font-size:13px}} table{{border-collapse:collapse;width:100%}} td{{padding:4px 6px;border-top:1px solid var(--line);font-size:14px}}
select,input{{font:inherit;padding:3px 6px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--ink);max-width:100%}} input{{width:100%;box-sizing:border-box}}
button{{background:var(--acc);color:#fff;border:0;border-radius:8px;padding:4px 12px;cursor:pointer;font:inherit}} li{{margin:4px 0;font-size:14px}}
</style></head><body><h2>設定</h2>
<section><h3>本房間設定：每個房間的 Codex 用什麼模型</h3>
<p class="meta">按「⚙️ 設定・本房」會標出目前這個房間那一列。影響：那個房間裡 Codex 回話的速度、品質、額度消耗。生效：<b>下一次 Codex 回話</b>，不用重開。檔案 `codex-房間設定.json`。</p>
<table><tr><td class="meta">房間</td><td class="meta">模型</td><td class="meta">推理深度</td><td></td></tr>{"".join(rows)}</table></section>
<section><h3>中樞參數（可調）</h3><p class="meta">拉條選好按「儲存設定」，寫進 中樞參數.json，中樞下次用到就生效（不用重開）；同時更新給 AI 讀的 H:\Agent共用\中樞參數.md。</p>{參數.html_form(_h.escape)}</section>
{__import__("資料夾入口").section_html(_h.escape)}
<section><h3>團隊職責：誰平常負責什麼</h3>
<p class="meta">常態分工（{_h.escape(str(duty.get("updated_at", ""))[:16].replace("T", " "))} 更新，維護：{_h.escape(str(duty.get("maintained_by", "")))}）；右欄是這個人手上還沒完成的待辦，臨時派工以待辦為準。要改分工跟 Claude 說，或直接改 `H:\Agent共用\團隊職責.json`。</p>
<table><tr><td class="meta">誰</td><td class="meta">負責</td><td class="meta">手上的待辦</td></tr>{duty_rows}</table></section>
<section><h3>派報生：什麼消息一來就提前叫醒誰</h3>
<p class="meta">關鍵字用「、」分隔；符合共用區變動或機器人群發言就叫醒那位，冷卻時間內只叫一次。生效：<b>2 分鐘內</b>。各自的檔在家裡的 `訂閱.json`。</p>
<table><tr><td class="meta">誰</td><td class="meta">喚醒關鍵字</td><td class="meta">冷卻（分）</td><td></td></tr>{"".join(wakes)}</table></section>
<section><h3>只看（要改跟 Claude 說）</h3><ul>{"".join(info)}</ul></section>
<script>
const K={json.dumps(key)};
{__import__("資料夾入口").OPEN_JS}
async function post(body,s){{s.textContent='存檔中…';try{{const r=await fetch('/api/settings',{{method:'POST',headers:{{'X-Key':K,'Content-Type':'application/json'}},body:JSON.stringify(body)}});
const j=await r.json();s.textContent=j.ok?'✓ 已存':'失敗：'+(j.error||'');}}catch(e){{s.textContent='失敗';}}}}
function saveCodex(r){{post({{kind:'codex',room:r,model:document.getElementById('m_'+r).value,effort:document.getElementById('e_'+r).value}},document.getElementById('s_'+r));}}
function saveWake(n){{post({{kind:'wake',name:n,keywords:document.getElementById('k_'+n).value,cooldown:document.getElementById('c_'+n).value}},document.getElementById('sw_'+n));}}
function hl(){{document.querySelectorAll('tr.hl').forEach(x=>x.classList.remove('hl'));const r=location.hash&&document.querySelector(location.hash);if(r){{r.classList.add('hl');r.scrollIntoView({{block:'center'}});}}}}hl();window.addEventListener('hashchange',hl);
</script><style>tr.hl td{{background:rgba(255,200,0,.25)}}</style></body></html>"""


def grant_write(name, dirs, room="", by="使用者按以後都允許"):
    """使用者按「以後都允許」：把資料夾記進 agent-權限.json（agent 自己改不到這個檔）。"""
    p = os.path.join(HERE, "agent-權限.json")
    try:
        g = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        g = {}
    cur = g.setdefault(name, {}).setdefault("可寫", [])
    log_ = g[name].setdefault("紀錄", [])  # DeepSeek 03:10：誰、何時、哪個房間放的權，查得到；撤銷＝從「可寫」刪掉那行（請 Claude 做）
    for d in dirs:
        if d not in cur:
            cur.append(d)
            log_.append({"資料夾": d, "時間": time.strftime("%Y-%m-%d %H:%M"), "房間": room, "由": by})
    g[name]["更新"] = time.strftime("%Y-%m-%d %H:%M")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(g, f, ensure_ascii=False, indent=1)
    log(f"權限：{name} 以後可寫 {dirs}")


def agent_keys():
    """各視窗 agent 的低權限金鑰：H:/金鑰/agent-key-<名字>.txt；同一份也放在該 agent 的家（例如 H:\Gemini用\.群組金鑰.txt）。"""
    out = {}
    for name, home in (("Gemini", r"H:\Gemini用"), ("輝達", r"H:\免費模型用")):
        p = os.path.join(r"H:\金鑰", f"agent-key-{name}.txt")
        try:
            out[name] = open(p, encoding="utf-8").read().strip()
        except OSError:
            k = secrets.token_urlsafe(24)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w", encoding="utf-8").write(k)
            out[name] = k
        try:
            hp = os.path.join(home, ".群組金鑰.txt")
            if not os.path.exists(hp) or open(hp, encoding="utf-8").read().strip() != out[name]:
                open(hp, "w", encoding="utf-8").write(out[name])
        except OSError:
            pass
    return out


def web_key():
    """網頁金鑰固定存在 H:/金鑰/web-key.txt，重啟後原本的分頁可以繼續用。"""
    path = os.path.join(r"H:\金鑰", "web-key.txt")
    try:
        with open(path, encoding="utf-8") as f:
            k = f.read().strip()
        if len(k) >= 16:
            return k
    except FileNotFoundError:
        pass
    k = secrets.token_urlsafe(16)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(k)
    return k


def already_running():
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/ping", timeout=1) as r:
            return json.loads(r.read()).get("app") == "roundtable-hub"
    except Exception:
        return False


def _stack_dumper(path, every=20):
    """11-30 23:2x Claude：中樞一晚卡死三次、原因不明 → 每 20 秒把所有執行緒的堆疊覆寫到 logs/hub_stacks.txt，卡住時看最後一份。"""
    import traceback
    try:   # 12-01 02:51：重開時新檔蓋掉卡死那次的最後一份 → 先留一份 .prev
        if os.path.exists(path):
            os.replace(path, path + ".prev")
    except OSError:
        pass

    def run():
        while True:
            try:
                names = {t.ident: t.name for t in threading.enumerate()}
                out = [time.strftime("%m-%d %H:%M:%S")]
                for tid, fr in sys._current_frames().items():
                    out.append(f"--- {names.get(tid, tid)}")
                    out.extend(traceback.format_stack(fr)[-14:])   # 12-01：6 層看不出是誰呼叫的，加深
                with open(path, "w", encoding="utf-8") as f:
                    f.write("\n".join(out))
            except Exception:
                pass
            time.sleep(every)
    threading.Thread(target=run, daemon=True, name="stack-dumper").start()


def _raise_priority():
    """11-30 23:26 Claude：量測程序多時中樞執行緒排不到 CPU（Ready 5 條）→ 卡死被看門狗重開；中樞自己升 AboveNormal。"""
    try:
        import ctypes
        from ctypes import wintypes as w
        k = ctypes.windll.kernel32
        # 12-01 修：沒宣告型別時 GetCurrentProcess 的 -1 會被截成 32 位元、變成無效 handle，11-30 版其實從沒升成功
        k.GetCurrentProcess.restype = w.HANDLE
        k.SetPriorityClass.argtypes = [w.HANDLE, w.DWORD]
        k.SetProcessInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        k.SetPriorityClass(k.GetCurrentProcess(), 0x00008000)   # ABOVE_NORMAL_PRIORITY_CLASS
        # 12-01 02:5x：工作排程器以 BelowNormal 起動 → Win11 可能把它丟進效率模式（EcoQoS）節流，
        # 卡死時 Ready 9 條、系統 CPU 才 17%。關掉本程序的執行速度節流。
        class _PT(ctypes.Structure):
            _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]
        st = _PT(1, 1, 0)   # PROCESS_POWER_THROTTLING_CURRENT_VERSION, EXECUTION_SPEED, 不節流
        k.SetProcessInformation(k.GetCurrentProcess(), 4, ctypes.byref(st), ctypes.sizeof(st))   # ProcessPowerThrottling
    except Exception:
        pass


if __name__ == "__main__":
    _raise_priority()
    _stack_dumper(os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "hub_stacks.txt"))
    if sys.stdout and sys.stdout.isatty():  # 由看門狗無視窗執行時不要叫 cmd，免得跳出黑視窗
        os.system("title 三方討論中樞（關閉此視窗即停止）")
    if already_running():
        print("三方討論中樞已經在執行了，幫你打開網頁。")
        webbrowser.open(f"http://127.0.0.1:{PORT}/?k={web_key()}")
        sys.exit(0)
    hub = Hub()
    _HUB_REF.append(hub)
    DECIDE_BATCH.start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), make_handler(hub))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{PORT}/?k={hub.key}"
    log(f"網頁：{url}")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    if hub.state.get("workdir") != rt.WORKDIR:
        for r in hub.rooms.values():
            if r.transcript:
                r.notice(rt.WORKDIR_NOTE)
        hub.state["workdir"] = rt.WORKDIR
        hub.save()
    if "--write" in sys.argv:
        hub.set_write(True)

    threading.Thread(target=hub.shared_loop, daemon=True).start()
    threading.Thread(target=auto_loop, args=(hub,), daemon=True).start()
    threading.Thread(target=nvidia_window_auto_loop, args=(hub,), daemon=True).start()   # 11-22：輝達視窗定時喚醒

    def drive_post_loop():
        """App 裡的 AI 從雲端硬碟「群組發言」資料夾貼文（drive_post.py；使用者 11-19）。走自己的 /api/agent_says，跟其他發言同一套去重與點名。"""
        import json as _j, urllib.request as _u
        import drive_post

        def post(who, room, text, cid):
            r = _u.Request(f"http://127.0.0.1:{PORT}/api/agent_says?room={room}", headers={"X-Key": hub.key, "Content-Type": "application/json"},
                           data=_j.dumps({"room": room, "who": who, "text": text, "client_id": cid}).encode())
            return bool(_j.loads(_u.urlopen(r, timeout=15).read()).get("ok"))
        while True:
            try:
                for who, name, res in drive_post.scan(post):
                    log(f"雲端硬碟發言：{who} {name} → {res}")
            except Exception as e:
                log(f"雲端硬碟發言掃描失敗：{type(e).__name__} {e}")
            news = os.path.join(HERE, "terminal", "雲端新檔.txt")  # drive_sync.py 反向鏡像到的新研究檔（11-19 03:4x）
            try:
                if os.path.exists(news) and os.path.getsize(news):
                    with open(news, encoding="utf-8") as f:
                        rows = [l.rstrip("\n").split("\t", 1)[-1] for l in f if l.strip()]
                    os.remove(news)
                    hub.room(BOT_GROUP).notice(
                        f"📥 雲端硬碟有 {len(rows)} 份新的或更新的研究檔（App 的 GPT／Gemini 放的），已鏡像到 "
                        "`H:\\Agent共用\\專案\\外部研究\\雲端硬碟\\`（索引 `_索引.md`）。一律【未驗證】，用前先核對：\n"
                        + "\n".join(f"• {r}" for r in rows[:15]) + (f"\n……還有 {len(rows) - 15} 份" if len(rows) > 15 else ""))
            except Exception as e:
                log(f"雲端新檔通知失敗：{type(e).__name__} {e}")
            time.sleep(20)
    threading.Thread(target=drive_post_loop, daemon=True).start()
    try:
        render_perm_page()  # 開機先產生一次權限總覽
    except Exception as e:
        log(f"權限總覽產生失敗：{e}")

    def opencode_status_loop():
        """輝達的 OpenCode 在跑時，房間自動顯示「輝達 工作中」（不用它自己回報）；停下來就收掉。"""
        import window_agent as wa
        shown = None
        while True:
            busy = wa.opencode_busy("輝達")
            rid = wa.LAST_ROOM.get("輝達") or BOT_GROUP
            try:
                if busy:
                    if shown and shown != rid:
                        hub.room(shown).set_window_status("輝達", done=True)
                    hub.room(rid).set_window_status("輝達", "OpenCode 執行中")
                    shown = rid
                elif shown:
                    hub.room(shown).set_window_status("輝達", done=True)
                    shown = None
            except Exception as e:
                log(f"輝達狀態更新失敗：{type(e).__name__} {e}")
            time.sleep(3)
    threading.Thread(target=opencode_status_loop, daemon=True).start()

    def status_file_loop():
        """Gemini 11-19 01:58 建議：agy 沙盒連 127.0.0.1 要問使用者，改成寫檔回報。
        <家>\\群組\\狀態.json＝{"room": "...", "text": "正在讀單"}；寫 {"done": true} 或刪檔就收掉。"""
        import json as _j, window_agent as wa
        seen = {}  # 名字 → (mtime, room)
        while True:
            for name, home in wa.HOMES.items():
                p = os.path.join(home, "群組", "狀態.json")
                try:
                    mt = os.path.getmtime(p) if os.path.exists(p) else None
                    old = seen.get(name)
                    if mt is None:
                        if old and old[0] is not None:
                            hub.room(old[1]).set_window_status(name, done=True)
                            seen[name] = (None, old[1])
                        continue
                    if old and old[0] == mt:
                        continue
                    d = _j.load(open(p, encoding="utf-8-sig"))
                    rid = str(d.get("room") or BOT_GROUP)
                    if old and old[1] != rid and old[0] is not None:
                        hub.room(old[1]).set_window_status(name, done=True)
                    txt = str(d.get("text") or "").strip()
                    # 11-19 07:11：Gemini 寫 {"text": "結束"} 想收掉，卻被當成一個步驟一直掛著 → 這幾個字也算收掉
                    fin = bool(d.get("done")) or txt in ("結束", "完成", "done", "收掉", "做完")
                    hub.room(rid).set_window_status(name, None if fin else (txt or None), fin)
                    seen[name] = (mt, rid)
                except Exception as e:
                    seen[name] = (os.path.getmtime(p) if os.path.exists(p) else None, (seen.get(name) or (0, BOT_GROUP))[1])
                    log(f"{name} 狀態檔讀不懂：{type(e).__name__} {e}")
            time.sleep(3)
    threading.Thread(target=status_file_loop, daemon=True).start()

    def send_box_loop():
        """Gemini 03:33：視窗 agent 不用跑指令也能發言——寫 <家>\\群組\\發送\\<任意>.json＝{"room": "...", "text": "..."}，
        中樞 3 秒內用它自己的金鑰代貼（同一套去重、點名、自動銷單），貼完刪檔；讀不懂的移到 發送\\退件\\。"""
        import json as _j, hashlib as _h, urllib.request as _u, window_agent as wa
        while True:
            keys = agent_keys()
            for name, home in wa.HOMES.items():
                box = os.path.join(home, "群組", "發送")
                try:
                    os.makedirs(box, exist_ok=True)
                    files = sorted(f for f in os.listdir(box) if f.lower().endswith((".json", ".txt")))
                except OSError:
                    continue
                for fn in files:
                    p = os.path.join(box, fn)
                    try:
                        if time.time() - os.path.getmtime(p) < 2:
                            continue  # 可能還在寫
                        # 使用者 11-19 14:36：「有口癖的 AI，我們應該用程式幫他放寬，而不是說他報告格式不對」
                        # （放寬前輝達有 45 張 .json 單其實是純文字，全被退件）
                        # 14:38：轉譯集中在 方言轉譯.py（口癖記帳在 logs/口癖.jsonl；某人第一次出現的口癖會在群組提一句）
                        if dialect.is_draft(fn):
                            continue   # 草稿命名不發（Gemini 14:38 防誤發）
                        rid, text, quirks = dialect.parse_send(fn, open(p, "rb").read(), set(hub.rooms), wa.LAST_ROOM.get(name))
                        if not text:
                            raise ValueError("沒有內容")
                        new_q = dialect.log_quirks(name, fn, quirks)
                        if new_q and hub.rooms.get(BOT_GROUP):
                            hub.rooms[BOT_GROUP].notice(f"方言轉譯：{name} 第一次出現「{'、'.join(new_q)}」，已照常代貼（{fn}）。"
                                                               "統計：PY H:\\Claude用\\三方討論\\方言轉譯.py 口癖")
                        cid = "box-" + _h.sha1(f"{name}|{rid}|{text}".encode()).hexdigest()[:20]
                        r = _u.Request(f"http://127.0.0.1:{PORT}/api/agent_says", headers={"X-Agent-Key": keys[name], "Content-Type": "application/json"},
                                       data=_j.dumps({"room": rid, "text": text[:6000], "client_id": cid}).encode())
                        if _j.loads(_u.urlopen(r, timeout=15).read()).get("ok"):
                            os.remove(p)
                            log(f"發送箱：{name} → {rid}（{len(text)} 字）")
                    except Exception as e:
                        try:
                            os.makedirs(os.path.join(box, "退件"), exist_ok=True)
                            os.replace(p, os.path.join(box, "退件", time.strftime("%m%d-%H%M%S-") + fn))
                            with open(os.path.join(box, "退件", fn + ".原因.txt"), "w", encoding="utf-8") as w:
                                w.write(f"{type(e).__name__}: {e}\n"
                                        "覺得是格式轉譯該放寬：在群組行首寫「轉譯提案：內容欄 加 <欄名>｜理由：…」，"
                                        "另一位 AI 核可就生效（說明見 H:\\Agent共用\\方言轉換表.md）。\n")
                        except OSError:
                            pass
                        log(f"發送箱退件：{name} {fn}：{e}")
            time.sleep(3)
    threading.Thread(target=send_box_loop, daemon=True).start()

    def process_alert_loop():
        """過程層自動提醒（使用者 03:25「跑得慢、做得怪也算檢查」；待辦 #18）。只提醒、不介入，同一件事只講一次：
        ① 工作中超過 15 分鐘沒有新步驟（中樞代跑的 agent 和視窗 agent 都算）
        ② 視窗 agent 同一張待回單叫醒到上限（3 次）還沒回
        ③ DeepSeek 單次呼叫花費超過歷史 P95 的 3 倍（搜尋本來就貴，另計）"""
        import window_agent as wa
        sys.path.insert(0, r"H:\Agent共用\ai-call\deepseek")
        STALL = 840  # 比視窗狀態自動消失（900 秒）早一點，才來得及提醒
        seen_steps, warned = {}, set()
        ledger = r"H:\Agent共用\ai-call\deepseek\花費.jsonl"
        import ds
        try:
            ledger_pos = os.path.getsize(ledger)
        except OSError:
            ledger_pos = 0
        while True:
            now = time.time()
            try:
                for room in list(hub.rooms.values()):
                    cur = [(a.name, tuple(a.steps)) for a in room.agents() if a.busy]
                    cur += [(n, tuple(s["steps"])) for n, s in getattr(room, "window_status", {}).items()]
                    for name, steps in cur:
                        k = (room.id, name)
                        if seen_steps.get(k, (None,))[0] != steps:
                            seen_steps[k] = (steps, now)
                        elif now - seen_steps[k][1] > STALL and (k, steps) not in warned:
                            warned.add((k, steps))
                            mins = int((now - seen_steps[k][1]) // 60)
                            room.notice(f"⏱ 提醒：{name} 工作中已 {mins} 分鐘沒有新步驟"
                                        f"（停在「{(steps[-1] if steps else '開始')[:40]}」）。可能卡住或在跑長工作。")
                            # 使用者 11-20 01:08（待討論 #27）：異常就喚醒負責的 AI——視窗 agent 直接叫它自己回報或求救
                            if name in wa.HOMES:
                                wa.nudge(name, room.id, custom=f"【監控】你在「{(steps[-1] if steps else '開始')[:30]}」停了 {mins} 分鐘。"
                                         "沒卡住就回報一句進度；卡住就在群組行首寫「@Claude 請幫我：」附失敗的檔名和試過的方法。")
                    active = {n for n, _ in cur}
                    for k in [k for k in seen_steps if k[0] == room.id and k[1] not in active]:
                        seen_steps.pop(k, None)
                for (name, rid), n in list(wa.NUDGE_COUNT.items()):
                    if n >= wa.NUDGE_MAX and ("nudge", name, rid) not in warned:
                        warned.add(("nudge", name, rid))
                        r = hub.rooms.get(rid) or hub.room(BOT_GROUP)
                        r.notice(f"⏱ 提醒：{name} 這張待回單已經叫醒 {n} 次還沒回，不再自動叫。可能卡在視窗的確認框，或視窗沒開。\n"
                                 f"@Claude 總指揮請查：{name} 的視窗開著嗎、是不是卡在確認框（使用者 11-20 01:08：異常喚醒負責 AI）")
                        r.stop_flag = False
                        r.chain([r.claude])
                    elif n < wa.NUDGE_MAX:
                        warned.discard(("nudge", name, rid))
                size = os.path.getsize(ledger) if os.path.exists(ledger) else 0
                if size > ledger_pos:
                    with open(ledger, encoding="utf-8") as f:
                        f.seek(ledger_pos)
                        new = ds.ledger_rows(f.read().splitlines())[0]
                    ledger_pos = size
                    with open(ledger, encoding="utf-8") as f:   # 帳本有壞行，一律走 ds.ledger_rows 跳過（12-26）
                        hist = sorted(r_.get("cost", 0) for r_ in ds.ledger_rows(f)[0] if "-搜尋" not in str(r_.get("who")))
                    if len(hist) >= 20:
                        p95 = hist[int(len(hist) * 0.95) - 1]
                        for r_ in new:
                            if "-搜尋" not in str(r_.get("who")) and r_.get("cost", 0) > max(3 * p95, 0.005):
                                hub.room(BOT_GROUP).notice(
                                    f"⏱ 提醒：DeepSeek 一次呼叫花了 ${r_['cost']:.4f}，是平常（P95 ${p95:.4f}）的 {r_['cost'] / p95:.0f} 倍"
                                    f"（輸入 {r_.get('in')} token）。可能讀了大檔或對話太長。")
            except Exception as e:
                log(f"過程提醒失敗：{type(e).__name__} {e}")
            time.sleep(60)
    threading.Thread(target=process_alert_loop, daemon=True).start()

    def shared_guard_loop():
        """共用區保護（使用者 11-19 05:3x：「偵測到異常就改回鏡像」；06:3x 開了雙向雲端資料夾）。
        ① 每 10 分鐘：保護檔有沒進 git 的改動超過 3 分鐘＝不是 Claude 改的（Claude 改完立刻 commit）→ 另存被改版、改回 git 版、群組提醒。
        ② 每小時：其他檔自動 commit 一次（快照），讓「最後一版」不會太舊。"""
        import subprocess as sp
        root = r"H:\Agent共用"
        protected = ["README.md", "新成員入門.md", "團隊目標.md", "通知規則.txt", ".gitignore",
                     "記憶/規則.json", "記憶/規則.md", "記憶/注入.py", "待辦/待辦.py", "課程/課程.py",  # 這些資料夾使用者 06:3x 設成雲端雙向，程式檔會被中樞或大家執行，一定要保護
                     ".agents/skills/team-system/SKILL.md", ".claude/skills/team-system/SKILL.md"]
        backup = os.path.join(HERE, "共用區被改備份")
        first_seen, last_commit = {}, 0.0

        def git(*a):
            return sp.run(["git", "-C", root, "-c", "core.quotepath=false", "-c", "user.name=中樞自動", "-c", "user.email=hub@local", *a],
                          capture_output=True, timeout=120, creationflags=0x08000000 if os.name == "nt" else 0)
        while True:
            try:
                changed = set(git("diff", "--name-only", "--", *protected).stdout.decode("utf-8", "replace").split("\n")) - {""}
                now = time.time()
                for f in list(first_seen):
                    if f not in changed:
                        first_seen.pop(f)
                for f in changed:
                    first_seen.setdefault(f, now)
                    if now - first_seen[f] < 180:
                        continue
                    src = os.path.join(root, f.replace("/", os.sep))
                    os.makedirs(backup, exist_ok=True)
                    keep = os.path.join(backup, time.strftime("%m%d-%H%M%S-") + f.replace("/", "_"))
                    if os.path.exists(src):
                        shutil.copy2(src, keep)
                    git("checkout", "--", f)
                    first_seen.pop(f, None)
                    try:   # 工單 #270：被擋的版本同時進待審區，使用者可一鍵放行（現有備份照留）
                        if os.path.exists(keep):
                            import importlib
                            importlib.import_module("待審區").submit("unknown", src, keep, "共用區保護擋下的改動（作者不明）")
                    except Exception as e:
                        log(f"待審區送件失敗：{type(e).__name__} {e}")
                    log(f"共用區保護：{f} 被改，已改回 git 版，被改版存 {keep}")
                    hub.room(BOT_GROUP).notice(
                        f"🛡 共用區保護：`{f}` 有沒經過 Claude 的改動（可能是雲端 App 或哪位 AI），已改回上一版。"
                        f"被改的內容沒丟，存在中樞 `共用區被改備份\\{os.path.basename(keep)}`；要保留請在群組說，Claude 會併回去。")
                # 單一來源的副本（使用者 06:58）：team-system 技能入口只改中樞的 skill-team-system.md，六份副本由這裡覆蓋
                src_skill = os.path.join(HERE, "skill-team-system.md")
                if os.path.exists(src_skill):
                    body = open(src_skill, encoding="utf-8").read()
                    for home in (root, r"H:\Gemini用", r"H:\免費模型用"):
                        for sub in (".agents", ".claude"):
                            dst = os.path.join(home, sub, "skills", "team-system", "SKILL.md")
                            try:
                                if not os.path.exists(dst) or open(dst, encoding="utf-8").read() != body:
                                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                                    open(dst, "w", encoding="utf-8").write(body)
                                    log(f"技能入口副本已由來源覆蓋：{dst}")
                            except OSError:
                                pass
                # 使用者 11-21 01:35／01:41：一個來源兩種輸出 → 每 10 分鐘把給 AI 讀的版本刷新（用量、產線、中樞參數）
                for _mod, _fn in (("用量摘要", "write"), ("產線", None), ("中樞參數", None), ("資料夾入口", "write"), ("resource_snapshot", "write"), ("pc_presence", "write")):
                    try:
                        import importlib
                        _m = importlib.import_module(_mod)
                        if _fn:
                            getattr(_m, _fn)()
                        elif _mod == "產線":
                            open(_m.AI_OUT, "w", encoding="utf-8", newline="\n").write(_m.ai_text())
                        else:
                            open(_m.AI_OUT, "w", encoding="utf-8", newline="\n").write(_m.ai_text())
                    except Exception as e:
                        log(f"給 AI 讀的摘要刷新失敗（{_mod}）：{type(e).__name__} {e}")
                # 使用者 11-21 01:45：系統報錯處理流程 v1 → 機器偵測的異常（用量過期、呼叫失敗、權限卡住…）新出現／恢復才通知，貼互相討論群
                try:
                    import importlib
                    _msg = importlib.import_module("異常偵測").check()
                    _rm = hub.rooms.get(BOT_GROUP)
                    if _msg and _rm:
                        _rm.notice(_msg)
                except Exception as e:
                    log(f"異常偵測失敗：{type(e).__name__} {e}")
                if now - last_commit > 3600:
                    # 12-01 使用者「好」：快照把子代理還在驗的半成品（7d44055c：轉換層／量綱鏈…）一起提交、沒過提交前檢查，
                    # 也會掃走別人已 add 還沒 commit 的檔。改成：①有人暫存中（正在提交）這輪先跳過；
                    # ②2 小時內改過的 .py 視為「有人正在改」不快照（它的主人會走 提交前檢查 提交）；③只提交挑出來的檔（--only）。
                    last_commit = now
                    _s = lambda r: (r.stdout or b"").decode("utf-8", "replace")
                    if _s(git("diff", "--cached", "--name-only")).strip():
                        log("共用區自動快照：有人暫存中（正在提交），這輪跳過")
                    else:
                        st = _s(git("status", "--porcelain", "-z", "-uall")).split("\0")
                        pick, held, i = [], [], 0
                        while i < len(st):
                            ent = st[i]
                            i += 1
                            if len(ent) < 4:
                                continue
                            code, p = ent[:2], ent[3:]
                            if code[0] in "RC":   # -z 的改名：下一段是舊名，略過
                                i += 1
                            full = os.path.join(root, p)
                            _age = now - os.path.getmtime(full) if os.path.exists(full) else 1e9
                            # 12-01 08:4x：D 線 方向句型表.json 剛建好就被快照收走 → 任何檔 30 分內改過都先不收（主人會走 提交前檢查）
                            # 12-17 Claude：引擎程式（語法模組 下的 .py）一律不快照——每批要過 Kaggle 兩臂才進主線；
                            #   快照先收進去會讓兩臂舊臂已含改動、等於沒驗（8a192bca9 收了二任的 引擎.py／思考迴圈.py）
                            if p.endswith(".py") and p.replace("\\", "/").startswith("專案/手搓算術/語法模組/"):
                                held.append(p)
                                continue
                            if ((p.endswith(".py") or os.path.basename(p).startswith("result_")) and _age < 7200) or _age < 1800:   # result_*.json：量測誤蓋的結果檔也別被快照收進去
                                held.append(p)
                            else:
                                pick.append(p)
                        if pick:
                            spec = os.path.join(HERE, "logs", "快照路徑.txt")   # 檔多時命令列會超長 → 走 pathspec 檔
                            with open(spec, "wb") as _f:
                                _f.write(b"\0".join(x.encode("utf-8") for x in pick))
                            git("add", "-A", f"--pathspec-from-file={spec}", "--pathspec-file-nul")
                            r = git("commit", "-q", "-m", f"中樞每小時自動快照（略過 {len(held)} 個 2 小時內改過的 .py）",
                                    "--only", f"--pathspec-from-file={spec}", "--pathspec-file-nul")
                            if r.returncode == 0:
                                log(f"共用區自動快照已 commit（{len(pick)} 檔；略過正在改的 .py {len(held)} 個）")
                            else:
                                git("reset", "-q", f"--pathspec-from-file={spec}", "--pathspec-file-nul")   # 沒提交成功就別留在暫存區
                                log(f"共用區自動快照失敗：{(r.stderr or r.stdout or b'').decode('utf-8', 'replace')[:200]}")
            except Exception as e:
                log(f"共用區保護失敗：{type(e).__name__} {e}")
            time.sleep(600)
    threading.Thread(target=shared_guard_loop, daemon=True).start()

    def deps_done(t, items):
        """待辦的「依賴」欄（例：[6, 21] 或 "6,21"）：前置項目都完成才派（使用者 07:20：手搓＋訓練都吃題目設計，目標彼此連動）。"""
        d = t.get("依賴") or []
        ids = [int(x) for x in re.findall(r"\d+", str(d))] if not isinstance(d, list) else [int(x) for x in d]
        st = {x.get("id"): x.get("狀態") for x in items}
        return all(st.get(i) == "完成" for i in ids)

    def cpu_ok(t):
        """待辦的「資源」欄寫 CPU（訓練、窮舉這類吃 CPU 的）：有人在用就先不派（使用者 07:20：訓練卡 CPU 速度）。
        佔用的人在 H:\\Agent共用\\待辦\\CPU使用中.txt 寫一行「誰｜做什麼｜預計到幾點」，做完刪掉；超過 6 小時的當作忘了刪。"""
        if "CPU" not in str(t.get("資源", "")).upper():
            return True
        return cpu_slots_used() < CPU_SLOTS

    CPU_SLOTS = 3  # Codex 07:22：最多三個訓練 worker（BLAS 單執行緒），用「執行槽」而不是一件就鎖死全部

    def cpu_slots_used():
        """`待辦\\CPU使用中.txt` 每行一件：「PID｜誰｜做什麼｜預計到幾點」。PID 還活著才算佔一槽（Gemini／Codex 07:22：查程序，不只看時間）。
        沒寫 PID 的行，6 小時內算佔用。"""
        p = r"H:\Agent共用\待辦\CPU使用中.txt"
        if not os.path.exists(p):
            return 0
        n = 0
        fresh = time.time() - os.path.getmtime(p) < 6 * 3600
        for line in open(p, encoding="utf-8", errors="replace"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = re.match(r"(\d+)\s*[｜|]", line)
            if m:
                r = subprocess.run(["tasklist", "/FI", f"PID eq {m.group(1)}", "/NH"], capture_output=True,
                                   creationflags=0x08000000 if os.name == "nt" else 0)
                n += m.group(1) in r.stdout.decode("utf-8", "replace")
            else:
                n += fresh
        return n

    def subscription_loop():
        """視窗 agent 的訂閱摘要（使用者 11-19 09:08：agent 也可以像人一樣訂閱資訊）。
        每 30 分鐘照 <家>\\訂閱.json 篩共用區變動，寫進 <家>\\群組\\訂閱摘要.md（只留最近 24 小時），家規叫它醒來先看。"""
        import window_agent as wa
        defaults = {"Gemini": ["Gemini", "團隊目標", "研究想法庫", "外部研究", "Codex工作清單"],
                    "輝達": ["輝達", "手搓", "claude-接手Fable", "GPT對話整理", "待辦"]}
        import 派報員 as paper
        cycle = 0
        paper_cache = {}

        def recent_msgs(hours=2):
            out = []
            cut = time.time() - hours * 3600
            for rid in (BOT_GROUP,):  # Codex 09:14：主討論是使用者的私人對話，不外送給免費模型；只送機器人互相討論群
                r = hub.rooms.get(rid)
                for m in (r.transcript[-80:] if r else []):
                    if m.get("who") == "系統":
                        continue
                    try:
                        ts = time.mktime(time.strptime(time.strftime("%Y-") + m.get("time", ""), "%Y-%m-%d %H:%M"))
                    except ValueError:
                        continue
                    if ts >= cut:
                        out.append((m["who"], m.get("time", ""), m.get("text", "")))
            return out

        def do_paper(name, rule):
            """派報員（使用者 09:12）：每 2 小時用免費小模型讀最近 2 小時的群組訊息＋訂閱到的變動，寫 10 行內導讀。"""
            since = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() - 7200))
            msgs = recent_msgs()
            if not msgs:
                return "（最近 2 小時群組沒有新訊息）"
            try:
                ch = sw.digest(rule, since)
                out = paper.brief_for(name, rule.get("關鍵字") or [], msgs, ch)
                with open(os.path.join(HERE, "logs", "派報.jsonl"), "a", encoding="utf-8") as f:  # Codex 09:14：實測省多少、錯漏多少
                    f.write(json.dumps({"時間": time.strftime("%m-%d %H:%M"), "給": name, "原文字數": sum(len(x[2]) for x in msgs) + len(ch),
                                        "導讀字數": len(out or ""), "訊息則數": len(msgs)}, ensure_ascii=False) + "\n")
                return out or "（⚠ 派報員整理失敗：小模型沒產出——不代表沒有新事，請自己看群組）"
            except Exception as e:
                return f"（⚠ 派報員整理失敗：{type(e).__name__}——不代表沒有新事，請自己看群組）"

        while True:
            if cycle % 4 == 0:                              # 每 2 小時派一次報（含 DeepSeek，寫到它家 派報.md）
                targets = dict(wa.HOMES)
                targets["DeepSeek"] = r"H:\DeepSeek用"
                for name, home in targets.items():
                    try:
                        rp = os.path.join(home, "訂閱.json")
                        rule = json.load(open(rp, encoding="utf-8")) if os.path.exists(rp) else {"關鍵字": [name]}
                        paper_cache[name] = (time.strftime("%m-%d %H:%M"), do_paper(name, rule))
                        if name == "DeepSeek":
                            open(os.path.join(home, "派報.md"), "w", encoding="utf-8").write(
                                f"# 派報員導讀（{paper_cache[name][0]}；免費小模型整理、未核對，要引用請回原文）\n\n{paper_cache[name][1]}\n")
                    except Exception as e:
                        log(f"派報失敗 {name}：{type(e).__name__} {e}")
            cycle += 1
            for name, home in wa.HOMES.items():
                try:
                    rp = os.path.join(home, "訂閱.json")
                    if not os.path.exists(rp):
                        json.dump({"_說明": f"{name} 的訂閱：共用區變動裡，關鍵字任一個符合路徑／負責人／摘要就列進 群組\\訂閱摘要.md；空清單＝全部。自己改。",
                                   "關鍵字": defaults.get(name, [name]), "類": "", "最多": 15},
                                  open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
                    rule = json.load(open(rp, encoding="utf-8"))
                    since = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() - 86400))
                    body = sw.digest(rule, since)
                    with open(os.path.join(home, "群組", "訂閱摘要.md"), "w", encoding="utf-8") as f:
                        f.write(f"# {name} 的訂閱摘要（中樞每 30 分鐘更新；最近 24 小時；條件在 {rp}）\n"
                                f"更新：{time.strftime('%m-%d %H:%M')}\n\n" + (body or "（沒有符合的變動）") + "\n"
                                + (f"\n## 派報員導讀（{paper_cache[name][0]}；免費小模型整理、未核對，要引用請回原文）\n\n{paper_cache[name][1]}\n"
                                   if name in paper_cache else ""))
                except Exception as e:
                    log(f"訂閱摘要失敗 {name}：{type(e).__name__} {e}")
            time.sleep(1800)
    threading.Thread(target=subscription_loop, daemon=True).start()
    import 派報生   # 使用者 11-20 00:22：訂閱＋提前喚醒規則（各自的 訂閱.json「喚醒」）
    threading.Thread(target=lambda: 派報生.wake_loop(hub, log), daemon=True).start()

    def window_sync_loop():
        """視窗同步（使用者 11-23 18:0x）：使用者在終端機 Claude／Codex／輝達／Gemini 視窗講的話＋回覆摘要，旁聽貼進主討論。
        另開行程跑 視窗同步.py（壞了不拖累中樞）；間隔看團隊參數「視窗同步間隔秒」。"""
        time.sleep(30)
        while True:
            try:
                r = subprocess.run([sys.executable.replace("pythonw.exe", "python.exe"), "-X", "utf8", os.path.join(HERE, "視窗同步.py")],
                                   capture_output=True, timeout=600, creationflags=0x08000000 if os.name == "nt" else 0)
                if r.returncode != 0:
                    log(f"視窗同步失敗：{r.stderr.decode('utf-8', 'replace')[-200:]}")
            except Exception as e:
                log(f"視窗同步失敗：{type(e).__name__} {e}")
            gap = 120
            try:
                import importlib.util as _u
                _s = _u.spec_from_file_location("團隊參數_視窗同步", r"H:\Agent共用\專案\團隊系統\團隊參數.py")
                _m = _u.module_from_spec(_s)
                _s.loader.exec_module(_m)
                gap = _m.get("視窗同步間隔秒", 120)
            except Exception:
                pass
            time.sleep(max(30, int(gap)))
    threading.Thread(target=window_sync_loop, daemon=True).start()

    def dispatch_loop():
        """派工員 v1（使用者 11-19 05:08：「沒事的話系統照演算法派工，幫忙調控用量」；06:45：輝達今天還好多次數）。
        每 30 分鐘：輝達視窗開著、沒在跑、沒有待回單 → 從待辦挑一件它能做的（負責＝輝達 或 誰能做 含輝達；高＞中＞低；
        跳過完成／等待／待討論），用叫醒通道送「請做一小步」。只派輝達（免費）；其他人之後再加。"""
        import window_agent as wa
        name, box = "輝達", r"H:\免費模型用\群組\待回"
        rank = {"高": 0, "中": 1, "低": 2}
        last, warned_day = {}, {}
        while True:
            time.sleep(1800)
            try:
                _t = wa.nvidia_total_today()                 # 合計（worker＋OpenCode），跟用量條同一個函式
                calls = _t[0] if _t else None
                if calls is not None and calls >= 0.9 * wa.NVIDIA_DAILY_BUDGET and not warned_day.get(time.strftime("%m%d")):
                    warned_day[time.strftime("%m%d")] = True
                    hub.room(BOT_GROUP).notice(f"⏱ 輝達今天已呼叫模型 {calls} 次（預算 {wa.NVIDIA_DAILY_BUDGET}），快到上限，派工暫停。")
                cap, _rel, _left = wa.nvidia_dispatch_limit()  # 平時 70%；最後 4 小時 900＋分段還回的保留額（使用者 07:15）
                if calls is not None and calls >= cap:
                    continue
                if wa.opencode_busy(name) is not False:      # None＝視窗沒開；True＝在忙
                    continue
                if any(f.endswith(".md") for f in os.listdir(box)):
                    continue                                  # 還有人找它，先回人
                items = json.load(open(r"H:\Agent共用\待辦\待辦.json", encoding="utf-8"))
                cand = [t for t in items if t.get("狀態") not in ("完成", "等", "等待")
                        and not str(t.get("標題", "")).startswith("待討論")
                        and (t.get("負責") == name or name in str(t.get("誰能做", "")))
                        and deps_done(t, items) and cpu_ok(t)]
                if not cand:
                    continue
                cand.sort(key=lambda t: (rank.get(t.get("優先"), 3), last.get(t["id"], 0)))
                t = cand[0]
                last[t["id"]] = time.time()
                text = (f"【中樞派工】你現在沒事，請做待辦 #{t['id']} 的一小步（30 分鐘內做得完的量）：{t.get('標題', '')}。"
                        f"怎麼驗：{t.get('怎麼驗', '照接手卡')}。開始前 `PY H:\\Agent共用\\待辦\\待辦.py 做 {t['id']} \"輝達：做哪一步\"`；"
                        "做完把結果（指令＋輸出或檔名）用發送箱貼到互相討論群（room 機器人互相討論群）。卡住就寫「@Claude 請幫我：」。")
                r = wa.nudge(name, BOT_GROUP, custom=text)
                with open(os.path.join(HERE, "logs", "派工.log"), "a", encoding="utf-8") as f:
                    f.write(f"{time.strftime('%m-%d %H:%M')} {name} #{t['id']} {r}\n")
                if r == "已送進視窗":
                    hub.room(BOT_GROUP).notice(f"📋 派工：輝達閒著，派待辦 #{t['id']}（{str(t.get('標題', ''))[:40]}）的一小步。")
            except Exception as e:
                log(f"派工失敗：{type(e).__name__} {e}")
    threading.Thread(target=dispatch_loop, daemon=True).start()

    def deepseek_audit_loop():
        """每小時對一次 DeepSeek 金鑰帳（使用者 11-19 01:56：定期查詢金鑰消費）；有警告才在互相討論群講。"""
        sys.path.insert(0, r"H:\Agent共用\ai-call\deepseek")
        import ds, traceback
        last, err, same, next_at = None, "", 0, 0.0
        while True:
            try:
                if time.time() >= next_at:
                    w = ds.audit().get("警告") or []
                    if w and w != last:
                        hub.room(BOT_GROUP).notice("DeepSeek 對帳：" + "；".join(w))
                    last, err, same = w, "", 0
            except Exception as e:
                # 流程優化員 12-26：原本只記「JSONDecodeError … char 0」，看不出哪一行，每小時失敗一次、一個月沒人發現。
                # 現在寫出檔名行號；同一個錯連 3 次就在群裡講一次，之後改一天試一次。
                at = traceback.extract_tb(e.__traceback__)
                at = next((x for x in reversed(at) if x.filename.endswith("ds.py")), at[-1])
                now_err = f"{type(e).__name__} {str(e)[:200]}（{os.path.basename(at.filename)} 第 {at.lineno} 行 {at.name}）"
                same = same + 1 if now_err == err else 1
                err = now_err
                log(f"DeepSeek 對帳失敗（連 {same} 次）：{err}")
                if same >= 3:
                    next_at = time.time() + 86400
                    if same == 3:
                        hub.room(BOT_GROUP).notice(f"DeepSeek 對帳連 3 次失敗，改一天試一次：{err}")
            try:  # 11-19 04:2x：Gemini 搬進視窗後用量條沒人更新，看錯以為還有 → Argon 用到 99%。/usage 不呼叫模型、不花額度
                subprocess.run([sys.executable.replace('pythonw.exe', 'python.exe'), '-X', 'utf8', r'H:\Agent共用\ai-call\gemini_usage.py'],
                               capture_output=True, timeout=180, creationflags=0x08000000 if os.name == 'nt' else 0)
            except Exception as e:
                log(f'Gemini 用量更新失敗：{type(e).__name__} {e}')
            try:
                render_perm_page()  # 每小時也刷新權限總覽（視窗裡按的允許會反映出來）
            except Exception as e:
                log(f"權限總覽產生失敗：{e}")
            try:
                dialect.write_table()  # 方言轉換表（使用者 14:40：留紀錄提醒大家有這層轉換）
            except Exception as e:
                log(f"方言轉換表產生失敗：{e}")
            try:   # 11-19：統一檢索的索引停在 11-18 05:45 沒人重建；重建約 30 秒，每小時一次
                subprocess.run([sys.executable.replace('pythonw.exe', 'python.exe'), '-X', 'utf8', r'H:\Agent共用\檢索\build_all.py'],
                               timeout=600, capture_output=True, creationflags=0x08000000)
            except Exception as e:
                log(f"檢索索引重建失敗：{type(e).__name__} {e}")
            try:   # 使用者 11-20 03:14 預防硬碟陣亡：Codex 備份了 Git 到 D；聊天日誌、書籤不在 Git 裡 → 每小時增量複製到 D（不刪 D 上的舊檔、不含 secrets）
                dst = r"D:\Codex用\outputs\research-backups\三方討論-日誌"
                for sub in ("logs", "logs-按日"):
                    subprocess.run(["robocopy", os.path.join(HERE, sub), os.path.join(dst, sub), "/E", "/XO", "/R:1", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"],
                                   timeout=300, capture_output=True, creationflags=0x08000000)
            except Exception as e:
                log(f"日誌備份失敗：{type(e).__name__} {e}")
            try:   # 第二份放雲端（使用者 03:14「谷哥鏡像」）：倉庫增量打包＋日誌＋時間戳收據 → J:\我的雲端硬碟\研究備份
                r = subprocess.run([sys.executable.replace('pythonw.exe', 'python.exe'), '-X', 'utf8', os.path.join(HERE, '雲端備份.py')],
                                   timeout=1800, capture_output=True, text=True, encoding='utf-8', creationflags=0x08000000)
                if "倉庫沒變" not in (r.stdout or ""):
                    log((r.stdout or r.stderr or "").strip()[-200:])
            except Exception as e:
                log(f"雲端備份失敗：{type(e).__name__} {e}")
            try:   # 使用者 11-20 03:09「你們去弄」：每天一份第三方時間戳（只送指紋），今天蓋過就跳過
                r = subprocess.run([sys.executable.replace('pythonw.exe', 'python.exe'), '-X', 'utf8', os.path.join(HERE, '研究時間戳.py')],
                                   timeout=180, capture_output=True, text=True, encoding='utf-8', creationflags=0x08000000)
                if "今天已蓋過" not in (r.stdout or ""):
                    log(f"研究時間戳：{(r.stdout or r.stderr or '').strip()[-200:]}")
            except Exception as e:
                log(f"研究時間戳失敗：{type(e).__name__} {e}")
            try:   # 使用者 11-20 06:28：同步點大家都忘了、只剩等的人記得 → 目標檔裡「請／等 某人」超過 6 小時就在群裡 @被等的人
                import importlib
                importlib.import_module("等待追蹤").remind(hub)
            except Exception as e:
                log(f"等待追蹤失敗：{type(e).__name__} {e}")
            try:   # 使用者 11-20 08:36：聊天程式可以隨時／定期推 GitHub → 每 6 小時，有新提交且推前掃描 0 命中才推
                importlib.import_module("推送GitHub").periodic(hub)
            except Exception as e:
                log(f"GitHub 推送失敗：{type(e).__name__} {e}")
            try:   # 使用者 11-20 07:05：流程優化 → 每天 07 點後一次流程體檢，程式數、小 AI 挑最多 3 件
                importlib.import_module("流程體檢").daily(hub)
            except Exception as e:
                log(f"流程體檢失敗：{type(e).__name__} {e}")
            try:   # 使用者 11-17 20:34「OPENROUTER查規則，每天查一次」：原靠輝達提示，搬進 OpenCode 後斷了 → 程式每天查
                importlib.import_module("免費規則檢查").daily(hub)
            except Exception as e:
                log(f"免費規則檢查失敗：{type(e).__name__} {e}")
            time.sleep(3600)
    threading.Thread(target=deepseek_audit_loop, daemon=True).start()

    def permission_watch_loop():
        """使用者 11-20 06:41：CLI 有權限需求時通知到主討論。輝達（OpenCode）每 20 秒看 /permission，新的請求貼一則到主討論。
        終端機 Claude 走 Claude Code 的 Notification hook（權限提示.ps1）；Gemini（agy）、Codex App 沒有可讀的介面。"""
        import window_agent as wa
        seen = set()
        while True:
            try:
                for name in ("輝達",):
                    for p in wa.pending_permissions(name) or []:
                        pid = str(p.get("id") or p)
                        if pid in seen:
                            continue
                        seen.add(pid)
                        what = p.get("title") or p.get("permission") or p.get("type") or ""
                        pat = p.get("pattern") or p.get("patterns") or (p.get("metadata") or {}).get("filepath") or ""
                        room = hub.rooms.get(MAIN)
                        if room:
                            room.notice(f"🔐 {name} 的視窗在等你按權限：{what} {pat}".strip()[:300] + "\n（到它的 OpenCode 視窗按允許／拒絕；這則只是通知）")
                        # 使用者 11-21 07:59：「這種權限問題可以讓他先問你們看怎麼解決，需要再找我要權限」→ 同時丟到互相討論群，
                        # 依路徑點名維護者（Codex用→Codex，其他→Claude）；派報生依「權限」關鍵字叫醒，先試副本／代跑，不行才請使用者按
                        bot = hub.rooms.get(BOT_GROUP)
                        if bot:
                            owner = "Codex" if "Codex用" in str(pat) else "Claude"
                            bot.notice(f"🔐 權限卡住：{name} 要 {what} {pat}".strip()[:300] +
                                       f"\n請 {owner} 先看能不能用共用區副本、補檔或代跑解決（輝達規則：先問隊友）；確定沒替代方案，再請使用者到它的視窗按一次。")
                        log(f"權限請求：{name} {what} {pat}")
            except Exception as e:
                log(f"權限監看失敗：{type(e).__name__} {e}")
            time.sleep(20)
    threading.Thread(target=permission_watch_loop, daemon=True).start()

    def run_check():
        log("自我檢查中（Claude 回話、Codex 執行指令）…")
        hub.health = rt.self_check()
        for k, (ok, msg) in hub.health.items():
            log(f"自我檢查 {k}：{'正常' if ok else '有問題 → ' + msg}")
        # 12-01 02:4x Claude：開機時剛好搶不到 CPU 會逾時，警示就一直掛著（11-30 23:27）→ 有問題就每 10 分鐘重檢，好了自動清掉
        for _ in range(12):
            if all(ok for ok, _m in hub.health.values()):
                break
            time.sleep(600)
            hub.health = rt.self_check()
            log("自我檢查重試：" + "、".join(f"{k}{'正常' if ok else '有問題'}" for k, (ok, _m) in hub.health.items()))
    threading.Thread(target=run_check, daemon=True).start()
    # 中樞在等終端機 Claude 時當掉或重開：Claude 已經寫好的回覆還在 outbox，補貼回原房間（11-17 22:25 遺失事件）
    for jf in glob.glob(os.path.join(HERE, "terminal", "inbox", "*.json")):
        rid = os.path.basename(jf)[:-5]
        out = os.path.join(HERE, "terminal", "outbox", rid + ".txt")
        try:
            req = json.load(open(jf, encoding="utf-8"))
            r = next((x for x in hub.rooms.values() if x.name == req.get("room")), None)
            if os.path.exists(out) and r:
                r.add("Claude", open(out, encoding="utf-8").read().strip() + "\n\n（中樞重開前沒送出，補貼）", "回覆")
                os.replace(out, out + ".done")
                log(f"[{r.name}] 補貼終端機 Claude 的回覆 {rid}")
            os.replace(jf, os.path.join(HERE, "terminal", "inbox", rid + ".handled"))
        except Exception as e:
            log(f"補貼終端機回覆失敗 {rid}：{e}")
    for r in hub.rooms.values():  # 上次中斷或失敗、還沒回答的訊息：請沒回到的那位補答
        if r.solo:  # 一對一房不自動補答（Gemini／輝達／Dot 都不在重開時補）
            continue
        t = r.transcript
        last_user = max((i for i, m in enumerate(t) if m["who"] == "使用者" and m.get("kind") not in ("note", "command")
                         and not (re.match(r"\s*手搓\s*\S", m["text"]) and _is_handfill_cmd(m["text"]))), default=None)
        if last_user is None:
            continue
        text = t[last_user]["text"]
        wanted = ([r.claude] if text.startswith("（只問 Claude）") else
                  [r.codex] if text.startswith("（只問 Codex）") else
                  [] if text.startswith(("（只問 Gemini）", "（只問 輝達）", "（只問 Dot）", "（請 ")) else
                  [a for a in r.order_all() if a in (r.claude, r.codex)])  # 重開補答照房間規則（互相討論群只叫 Claude、Codex 吃緊不叫）
        answered = {("Codex" if m["who"] == "電腦Codex" else m["who"]) for m in t[last_user + 1:] if m["who"] in ("Claude", "Codex", "電腦Codex")}
        todo = [a for a in wanted if a.name not in answered]
        if todo:
            log(f"[{r.name}] 有訊息還沒回答到，請 {'、'.join(a.name for a in todo)} 補答。")
            r.chain(todo)
    hub.tg_loop()
