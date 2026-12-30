r"""每日流程體檢（使用者 11-20 07:05「需要一個專門思考如何優化你們的工作流程子代理嗎」→ Claude 建議：不要常駐空想的代理，
改成每天一次、程式先數、AI 只看數字挑最多 3 件最該修的）。

  python 流程體檢.py [日期 YYYY-MM-DD]   → 寫 logs\流程體檢\<日期>.md，印出摘要
  hub 每小時迴圈呼叫 daily(hub)：每天 07 點後跑一次，結果貼到互相討論群（不吵主討論）。
指標（全部從現有紀錄算，不用 AI）：
  備援接手次數、輝達套句被拿掉次數、同步點逾時、誤會更正新增、求救卡／報錯、叫醒失敗、小 AI 發言數
"""
import glob, importlib, json, os, re, statistics, sys, time
from 群組id import BOT_GROUP  # 12-21：房 id 不寫死（公開 GitHub）

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "logs", "流程體檢")


def day_logs(day):
    txt = {}
    for p in glob.glob(os.path.join(HERE, "logs-按日", "*", f"{day}.md")):
        txt[os.path.basename(os.path.dirname(p))] = open(p, encoding="utf-8", errors="replace").read()
    return txt


def _reply_stats(logs):
    """每房：使用者最後一段發言之後沒有任何非系統標頭＝沒人回；延遲＝每段使用者發言(段尾)到下一個非系統標頭的分鐘數中位。"""
    # 流程優化員 12-25：①原本偶數則取後面那則當中位，[2, 7] 報成 7（實為 4.5）②一天才 2 則就下「過長」的結論
    #   → 改真中位；少於 5 則只列最長那則、不報中位；滿 5 則另附最長與幾點。
    unanswered, delays = 0, []
    for txt in logs.values():
        hs = [(g.group(1), int(g.group(2)) * 60 + int(g.group(3)))
              for g in re.finditer(r"^## (\S+?)(?:（[^）]*）)?\s*\d\d-\d\d (\d\d):(\d\d)", txt, re.M)]
        hs = [h for h in hs if not h[0].startswith("系統")]
        for i, (who, t) in enumerate(hs):
            if not who.startswith("使用者"):
                continue
            if i + 1 < len(hs) and hs[i + 1][0].startswith("使用者"):
                continue   # 連續發言只看段尾
            if i + 1 >= len(hs):
                unanswered += 1
            else:
                delays.append(((hs[i + 1][1] - t) % 1440, f"{t // 60:02d}:{t % 60:02d}"))
    if not delays:
        return unanswered, "無"
    longest = "滿 3 分 %d 則，最長 %d 分（%s 那則）" % ((sum(d >= 3 for d, _ in delays),) + max(delays))   # 中位一直是 1，滿 3 分的卻從 12-19 的 2% 升到兩三成
    if len(delays) < 5:
        return unanswered, f"只有 {len(delays)} 則，太少不算中位；{longest}"
    return unanswered, f"{statistics.median(d for d, _ in delays):g}（{len(delays)} 則，{longest}）"


def _repeat_errors(lines, least=20):
    """中樞日誌最近 24 小時，同一句錯誤（數字不看）出現滿 least 次的 → 「句子 ×次數」。
    流程優化員 12-25：累積喚醒壞了一整天、700 次，「報錯」卻是 0，因為那個指標只數使用者報的。
    日誌每行只有時分秒：從最後一行往回走，時間跳大＝跨到前一天；走滿 24 小時就停。"""
    count, last, day, end = {}, None, 0, None
    for l in reversed(lines):
        g = re.match(r"(\d\d):(\d\d):(\d\d) (.*)", l)
        if not g:
            continue
        t = int(g.group(1)) * 3600 + int(g.group(2)) * 60 + int(g.group(3))
        if last is not None and t - last > 600:   # 各執行緒寫入會差幾秒，留 10 分寬
            day += 1
        last = t
        end = t if end is None else end
        if day * 86400 + end - t > 86400:
            break
        s = g.group(4)
        if "key=" in s or not re.match(r"[^\[#｜]{0,30}?(錯誤|失敗)", s):
            continue
        s = re.sub(r"\d+", "N", s)[:70]
        count[s] = count.get(s, 0) + 1
    return [f"{s} ×{n}" for s, n in sorted(count.items(), key=lambda x: -x[1]) if n >= least]


def metrics(day):
    md = day[5:]   # MM-DD
    logs = day_logs(day)
    allt = "\n".join(logs.values())
    m = {}
    # 12-05：舊字串「改由備援 Claude 回答」在 #371 靜音後不再出現，12-03～05 實際 56/65/23 則卻天天記 0 → 改數備援發言標頭
    m["備援 Claude 接手"] = len(re.findall(r"^## Claude（備援）", allt, re.M))
    m["輝達套句被拿掉"] = allt.count("拿掉一句沒附檔名")
    m["小 AI 發言"] = len(re.findall(r"^## 小AI·", allt, re.M))
    m["使用者發言"] = len(re.findall(r"^## 使用者", allt, re.M))
    # 12-21：使用者發言多是好事（他在指導），只報不當異常；真正該看的是「發言後有沒有被回、多久被回」
    m["使用者發言沒人回（房數）"], m["使用者發言→回覆延遲中位(分)"] = _reply_stats(logs)
    try:
        sys.path.insert(0, HERE)
        w = importlib.import_module("等待追蹤").waits()
        m["同步點逾時(>6h)"] = sum(1 for x in w if x["等了幾小時"] > 6 and x["被等的人"] != "使用者")
    except Exception:
        m["同步點逾時(>6h)"] = "讀不到"
    try:
        fix = open(r"H:\Agent共用\誤會更正.md", encoding="utf-8").read()
        m["誤會更正新增"] = len(re.findall(rf"^## .*{md}", fix, re.M))
    except OSError:
        m["誤會更正新增"] = "讀不到"
    try:
        cards = json.load(open(os.path.join(HERE, "logs", "求救卡.json"), encoding="utf-8"))
        today = [c for c in cards.values() if str(c.get("建立", "")).startswith(md)]
        m["求救卡（今天開／未解）"] = f"{len(today)}／{sum(1 for c in cards.values() if c.get('狀態') != '已解決')}"
    except (OSError, ValueError):
        m["求救卡（今天開／未解）"] = "0／0"
    try:
        m["報錯"] = sum(1 for l in open(os.path.join(HERE, "logs", "報錯.jsonl"), encoding="utf-8") if md in l or day in l)
    except OSError:
        m["報錯"] = 0
    try:
        with open(os.path.join(HERE, "logs", "hub.log"), encoding="utf-8", errors="replace") as f:
            m["中樞同一錯誤重複（近 24 小時滿 20 次）"] = "；".join(_repeat_errors(f.readlines())) or 0
    except OSError:
        m["中樞同一錯誤重複（近 24 小時滿 20 次）"] = "讀不到"
    try:
        wake = [l for l in open(os.path.join(HERE, "logs", "叫醒.log"), encoding="utf-8") if l.startswith(md)]
        m["叫醒失敗"] = sum(1 for l in wake if "叫不醒" in l or "不再自動叫" in l)   # Gemini「沒有開視窗或不支援，只留單」是設計如此，不算
        # 流程優化員 12-26：輝達的 OpenCode 視窗沒開、連線檔留著，12-26 的「叫醒失敗」全是這個 → 和真的叫不動分開報
        closed = {}
        for l in wake:
            if "視窗沒開" in l:
                who = (l.split() + ["?"] * 3)[2]
                closed[who] = closed.get(who, 0) + 1
        m["視窗沒開、只留單"] = "、".join(f"{k} {v} 次" for k, v in closed.items()) or 0
    except OSError:
        m["叫醒失敗"] = 0
    # 終端機心跳斷超過 2 分（流程優化員 11-28：07:41 --continue 重開後心跳綁舊 pid，斷 14 分沒人發現）
    try:
        n = reboot = 0
        for l in open(os.path.join(HERE, "logs", "終端機心跳.log"), encoding="utf-8"):
            if not l.startswith(md):
                continue
            g = re.search(r"斷了 (\d+) (秒|分)", l)
            if g and int(g.group(1)) * (60 if g.group(2) == "分" else 1) > 120:
                if "重開機" in l:   # 電腦重開造成的空檔另計，不算心跳故障（流程優化員 12-01）
                    reboot += 1
                else:
                    n += 1
    except OSError:
        n = reboot = 0
    m["終端機心跳斷（電腦重開）"] = reboot
    try:
        stale = time.time() - os.path.getmtime(os.path.join(HERE, "terminal", "heartbeat.txt"))
    except OSError:
        stale = None
    now = "" if stale is not None and stale <= 120 else ("（現在沒有心跳檔）" if stale is None else f"（現在已停 {stale / 60:.0f} 分）")
    m["終端機心跳斷>2分"] = f"{n}{now}" if now else n
    return m, logs


def ai_pick(m, day):
    """把數字（不含對話原文）交給免費小 AI 挑最多 3 件；失敗就只留數字。"""
    try:
        sys.path.insert(0, r"H:\Agent共用\ai-call")
        pool = importlib.import_module("免費AI池")
        prompt = ("下面是一個多 AI 協作聊天系統某一天的流程指標。請用繁體中文挑出最多 3 件最該修的問題，"
                  "每件一行：「問題｜依據哪個數字｜建議的最小修法」。數字是 0 的不要提；"
                  "「使用者發言」是使用者主動指導的次數，多是好事，絕不能當問題或建議限速／緩衝，只能看「沒人回」「回覆延遲」；沒有明顯問題就回「今天沒有要修的」。\n"
                  + json.dumps(m, ensure_ascii=False))
    except Exception as e:
        return f"（AI 挑選沒跑成：{type(e).__name__}）"
    # 流程優化員 12-16：groq gpt-oss-120b 實際每日只有 100 次（429 RPD Limit 100），別的程式每 15 分鐘用一次，
    # 07:00 體檢搶不到 → HTTPError。改成依序換服務，失敗時寫出 HTTP 代碼。
    errs = []
    for name in ("groq", "google", "cohere"):
        try:
            return pool.ask(name, prompt, max_tokens=1200, timeout=60).strip()
        except Exception as e:
            errs.append(f"{name} {type(e).__name__}{' ' + str(getattr(e, 'code', '')) if getattr(e, 'code', None) else ''}")
    return f"（AI 挑選沒跑成：{'；'.join(errs)}）"


def run(day=None):
    day = day or time.strftime("%Y-%m-%d")
    m, _ = metrics(day)
    pick = ai_pick(m, day)
    os.makedirs(OUT, exist_ok=True)
    lines = [f"# 流程體檢 {day}", "", "| 指標 | 數值 |", "|---|---|"] + [f"| {k} | {v} |" for k, v in m.items()] + \
            ["", "## 小 AI 挑的（只看上面數字，僅供參考）", pick, "",
             "> 能直接修的小事由 Claude 修並記 AI自決紀錄；要使用者決定的才進待討論。連續多天為 0 的指標之後拿掉。"]
    p = os.path.join(OUT, f"{day}.md")
    open(p, "w", encoding="utf-8").write("\n".join(lines))
    return p, m, pick


def 要修的(m):
    """有問題的指標名。0 沒事；使用者發言是好事；回覆延遲中位 5 分內正常（12-31 那天 1.5 分也用急件叫醒人）"""
    def 有事(k, v):
        if v in (0, "0／0") or k == "使用者發言":
            return False
        頭 = re.match(r"\d+(?:\.\d+)?", str(v))
        return not ("延遲中位" in k and 頭 and float(頭[0]) <= 5)
    return [k for k, v in m.items() if 有事(k, v)]


def daily(hub):
    """hub 每小時呼叫：07 點後、今天還沒跑過就跑一次，摘要貼互相討論群。"""
    day = time.strftime("%Y-%m-%d")
    if time.localtime().tm_hour < 7 or os.path.exists(os.path.join(OUT, f"{day}.md")):
        return
    p, m, pick = run(day)
    room = hub.rooms.get(BOT_GROUP)
    if room and 要修的(m):          # 都正常就只存檔，不叫醒人
        nz = "、".join(f"{k} {v}" for k, v in m.items() if v not in (0, "0／0") and k != "使用者發言")
        room.notice(f"🩺 今日流程體檢：{nz or '各項都是 0'}\n{pick[:600]}\n全文 {p}。\n"
                    "@Claude 請叫「流程優化員」子代理（.claude\\agents\\flow-optimizer.md）處理：權限內可還原的直接修＋記自決紀錄，"
                    "跟使用者／權限有關的寫成提案（使用者 11-20 07:07）。")
        try:   # 系統通知不會自己叫醒人：直接請終端機 Claude 接這一輪
            room.stop_flag = False
            room.chain([room.claude])
        except Exception:
            pass


if __name__ == "__main__":
    p, m, pick = run(sys.argv[1] if len(sys.argv) > 1 else None)
    print(p)
    print(json.dumps(m, ensure_ascii=False, indent=1))
    print(pick)
