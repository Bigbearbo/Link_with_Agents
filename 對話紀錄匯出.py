r"""對話紀錄匯出給外部模型 AI（使用者 11-21 01:51「你處理即可」：輝達要做對話紀錄註解，但不該讀整個中樞資料夾，裡面有 secrets\）。
來源：中樞 logs-按日\<房間>\<日期>.md；每則訊息先過 隱私篩.check：可送→遮掉金鑰／信箱／電話後放；不可送→換成「〔本機保留：原因〕」。
輸出：H:\Agent共用\對話紀錄匯出\<房間>\<日期>.md（只匯出主討論、機器人互相討論群）。共用區 每10分.py 會跑這支，也可手動：
  python 對話紀錄匯出.py

註解版（#220，使用者 11-22 04:59「讀取聊天紀錄上文時讀取註解版……都沒有註解的標示 未註解／註解紀錄身分」）：
  每則訊息最後加一行「〔註解版｜主討論/2026-11-28#12〕【已開單 #355（做中）｜開單：使用者】【已回覆｜Codex 05:11】」，
  沒有任何註解就寫「〔註解版｜…〕未註解」。標籤由 H:\Agent共用\檢索\註解.py 的 Annotator 算（手動標籤、待辦、註解.md、
  註解\*.md 批次註解、意思確認）；中樞的【筆記】／「已回」從 tg_state.json 帶進去（只讀）。標籤行也過隱私篩，擋到就只留標籤名和身分。
"""
import glob, importlib.util, json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import 遮考題
import 隱私篩

SRC = os.path.join(HERE, "logs-按日")
DST = r"H:\Agent共用\對話紀錄匯出"
ROOMS = ["主討論", "機器人互相討論群"]
NOTE_LIB = r"H:\Agent共用\檢索\註解.py"
STATE = os.path.join(HERE, "tg_state.json")
HEAD = re.compile(r"^## (?:旁聽｜)?(.+?)(\d\d-\d\d \d\d:\d\d)\s*$")


def load_note_lib():
    try:
        spec = importlib.util.spec_from_file_location("註解_共用", NOTE_LIB)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception as e:
        print(f"註解版：載入 註解.py 失敗（{type(e).__name__} {e}），這次匯出不加標籤")
        return None


def hub_notes(lib):
    """中樞 transcript 上的 notes（AI 回覆時寫的【筆記】或自動「已回」）→ {(房間, 發言, 時間): [(內文開頭 norm, notes)]}。"""
    out = {}
    try:
        state = json.load(open(STATE, encoding="utf-8"))
    except (OSError, ValueError):
        return out
    for r in (state.get("rooms") or {}).values():
        if r.get("name") not in ROOMS:
            continue
        for m in r.get("transcript") or []:
            if m.get("notes"):
                key = lib._norm(m.get("text") or "")[:40]
                out.setdefault((r["name"], m.get("who", ""), m.get("time", "")[:11]), []).append((key, list(m["notes"])))
    return out


def convert(text, room=None, day=None, ann=None, lib=None, seen=None):
    parts = re.split(r"(?m)^(?=## )", text)
    out, kept, held, idx, tagged = [], 0, 0, 0, 0
    for p in parts:
        if not p.startswith("## "):
            out.append(p); continue
        idx += 1
        head, _, body = p.partition("\n")
        body = 遮考題.遮(body, seen)          # 使用者貼的題組不給看（12-24 06:56）；先遮再篩，他另外說的話才留得下來
        ok, cleaned, why = 隱私篩.check(body)
        if ok:
            seg = head + "\n" + cleaned; kept += 1
        else:
            seg = f"{head}\n〔本機保留：{why}〕\n\n"; held += 1
        if ann is not None:
            m = HEAD.match(head.rstrip())
            label, when = (m.group(1), m.group(2)) if m else (head[3:].strip(), "")
            try:
                tags = ann.tags(room, day, idx, label, when, body)
            except Exception:
                tags = []
            mid = lib.msg_id(room, day, idx)
            line = lib.render_tags(mid, tags)
            if tags and not 隱私篩.check(line)[0]:
                line = lib.render_tags(mid, tags, detail=False)
            tagged += bool(tags)
            seg = seg.rstrip("\n") + "\n\n" + line + "\n\n"
        out.append(seg)
    return "".join(out), kept, held, tagged


def main():
    tot = [0, 0, 0]
    lib = load_note_lib()
    ann = None
    if lib is not None:
        try:
            ann = lib.Annotator(hub_notes(lib))
        except Exception as e:
            print(f"註解版：載入註解來源失敗（{type(e).__name__} {e}），這次匯出不加標籤")
    seen = set()          # 認出來的題目，兩間房、每一天共用
    for room in ROOMS:
        os.makedirs(os.path.join(DST, room), exist_ok=True)
        for f in sorted(glob.glob(os.path.join(SRC, room, "*.md"))):
            day = os.path.basename(f)[:-3]
            t, k, h, g = convert(open(f, encoding="utf-8").read(), room, day, ann, lib, seen)
            hdr = f"<!-- 匯出自中樞 logs-按日；已過隱私篩：金鑰／信箱／電話遮掉，學生資料、未公開研究數字等整則留本機（{k} 則匯出、{h} 則保留） -->\n"
            if ann is not None:
                hdr += (f"<!-- 註解版：每則最後一行〔註解版｜編號〕＝標籤【種類｜誰加的：細節】，沒有就寫「未註解」（本檔 {g}／{k + h} 則有註解）。"
                        f"處理了就補：python H:\\Agent共用\\檢索\\註解.py 標 <編號> <標籤> \"細節\" --身分 你的名字 -->\n")
            open(os.path.join(DST, room, os.path.basename(f)), "w", encoding="utf-8", newline="\n").write(hdr + t)
            tot[0] += k; tot[1] += h; tot[2] += g
    open(os.path.join(DST, "README.md"), "w", encoding="utf-8", newline="\n").write(
        "# 對話紀錄匯出（給外部模型的 AI 讀，例：輝達做註解）\n\n"
        "- 來源：中樞 logs-按日；只含主討論、機器人互相討論群。\n"
        "- 已過隱私篩：金鑰／信箱／電話遮掉；學生資料、未公開研究結果等整則換成「〔本機保留：原因〕」。\n"
        "- **請讀這裡，不要讀 H:\\Claude用\\三方討論\\（裡面有 secrets\\）。**\n"
        "- 註解版（#220）：每則最後一行「〔註解版｜主討論/2026-11-28#12〕【已開單 #355（做中）｜開單：使用者】【已回覆｜Codex 05:11】」，"
        "沒有任何註解就是「〔註解版｜…〕未註解」。看到未註解、而你處理了（回了、開單了、加進研究了），就補一筆：\n"
        "  `python H:\\Agent共用\\檢索\\註解.py 標 主討論/2026-11-28#12 已處理 \"做了什麼\" --身分 你的名字`\n"
        "  標籤種類：已開單 #N、已加入研究、已回覆、已處理、進行中、待討論 #N、已更正、不用處理（其餘見 註解.py 的 TAG_KINDS）；下次匯出（每 10 分）就出現。\n"
        "- 長段註解請另存（例：H:\\Agent共用\\對話紀錄匯出\\註解\\<日期>-<房間>-第N批.md，一行一條「〔註｜身分｜標題行〕內容」），會自動掛成【有註解｜身分】。\n")
    print(f"匯出 {tot[0]} 則、保留 {tot[1]} 則、有註解 {tot[2]} 則 → {DST}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
