# -*- coding: utf-8 -*-
r"""遮考題：使用者貼的題組不給大家看，考試才算數（使用者 12-24 06:56「由訂閱做篩選，就能切掉題目了」）。

  Nora had 18 stickers. … How many stickers went into the drawer?
  Answer: 13 stickers                                              （連著三題以上）
  → 〔考題 100 題，題目不給看。要用請找總指揮〕

別則訊息裡照抄同一題的，也遮。對話紀錄匯出.py、最近全文 都走這裡；使用者的網頁和總指揮的收件不遮。
自測：python -B -X utf8 遮考題.py
"""
import os
import re
import time

收件夾 = r"D:\使用者貼的題組"          # 整則原文放這裡（使用者 12-24 07:18「完整的放d槽，切壞了還能搶救」），不在共用區；只有總指揮讀
備用夾 = r"H:\Claude用\Beta保留尺\收件"          # D 槽寫不進去才用
幾題算考題 = 3
_答行 = re.compile(r"(?im)^[ \t>*-]*(?:answer|ans|答案|標答|標準答案)[ \t]*[:：].*$")
_題號 = re.compile(r"^\s*(?:Q?\d+\s*[.、):：]\s*|[-*]\s+)")


def _平(s: str) -> str:
    return re.sub(r"\s+", " ", _題號.sub("", s)).strip()


def 找(文: str) -> tuple:
    """→ (開頭, 結尾, [題目])；不到三題 → None"""
    答們 = list(_答行.finditer(文))
    if len(答們) < 幾題算考題:
        return None
    題們, 前 = [], 0
    for i, m in enumerate(答們):
        塊 = 文[前:m.start()]
        段 = [x for x in re.split(r"\n\s*\n", 塊) if x.strip()]
        題 = 段[-1] if 段 else ""
        if i == 0:          # 第一題前面可能是使用者自己說的話（gpt、幫我測）：只有連著答案的那幾行算題目
            行們 = 題.rstrip("\n").split("\n")
            while len(行們) > 1 and not re.search(r"[.。?？!！]\s*$|[A-Za-z]+(?:\W+[A-Za-z]+){4}|\d", 行們[0]):          # gpt、幫我測：留；像一句話的都當題目，寧可多藏（原文在 D 槽）
                行們 = 行們[1:]
            題 = "\n".join(行們)
            開頭 = 文.rindex(題, 0, m.start()) if 題 else m.start()
        題們.append(_平(題))
        前 = m.end()
    return 開頭, 答們[-1].end(), [q for q in 題們 if len(q) > 20]


def 遮(文: str, 看過: set = None) -> str:
    """看過＝同一天已經認出來的題目，會一直加；別則照抄的也遮。"""
    看過 = set() if 看過 is None else 看過
    if 有 := 找(文):
        頭, 尾, 題們 = 有
        看過.update(題們)
        文 = f"{文[:頭]}〔考題 {len(_答行.findall(文))} 題，題目不給看。要用請找總指揮〕{文[尾:]}"
    for q in sorted(看過, key=len, reverse=True):
        if q in 文:
            文 = 文.replace(q, "〔考題原文，不給看〕")
    return 文


def 收(文: str, 夾: str = 收件夾) -> str:
    """使用者剛貼上來的話：有題組就整則存檔，聊天室只留一行（使用者 12-24 07:09「我貼題目就自動走隱藏」）。存不了就照原樣，不能弄丟他的話。"""
    if not 找(文):
        return 文
    for 放 in (夾, 備用夾) if 夾 == 收件夾 else (夾,):
        for 第 in range(1, 1000):          # 同一秒貼好幾批：編號往後加，不能因為檔名一樣就露出來
            號 = time.strftime("%m%d_%H%M%S") + (f"_{第}" if 第 > 1 else "")
            try:
                os.makedirs(放, exist_ok=True)
                with open(os.path.join(放, 號 + ".txt"), "x", encoding="utf-8", newline="\n") as f:
                    f.write(文)
                break
            except FileExistsError:
                if not os.path.isdir(放):
                    號 = ""
                    break
            except OSError:
                號 = ""
                break
        if 號:
            break
    else:
        return 文
    return 遮(文).replace("題目不給看。要用請找總指揮〕", f"已收好，編號 {號}。題目只有總指揮看得到〕")


def _自測():
    題 = "gpt\nNora had 18 stickers. She gave 5 away. How many are left?\nAnswer: 13\nTom has 3 red pens and 4 blue pens. How many pens?\nAnswer: 7\n\nAnn reads 5 pages a day. How many in 3 days?\nAnswer: 15 pages\n做完跟我說"
    看, 出 = set(), ""
    出 = 遮(題, 看)
    錯 = []
    for 說, 對 in (("題目沒了", "Nora" not in 出 and "Tom" not in 出 and "Ann reads" not in 出 and "Answer" not in 出), ("數得對", "考題 3 題" in 出), ("使用者的話留著", 出.startswith("gpt\n") and 出.endswith("做完跟我說")),
                  ("別則照抄也遮", "Nora" not in 遮("第 1 題：Nora had 18 stickers. She gave 5 away. How many are left? 程式答 12", 看)),
                  ("舉一兩個例子照舊", 遮("例：Ben has 3 pens. How many?\nAnswer: 3\n這樣") == "例：Ben has 3 pens. How many?\nAnswer: 3\n這樣"),
                  ("一般討論照舊", 遮("答案：對\n這題 5 顆，Tom has 3 pens") == "答案：對\n這題 5 顆，Tom has 3 pens"),
                  ("有題號、中文答案", "Nora" not in 遮("1. Nora had 18 stickers and lost 2 of them.\n答案：16\n2. Tom has 3 red pens and 4 blue pens.\n答案：7\n3. Ann reads 5 pages a day for 3 days.\n答案：15"))):
        if not 對:
            錯.append(說)
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        出 = 收(題, d)
        檔 = os.listdir(d)
        for 說, 對 in (("存了完整的", len(檔) == 1 and open(os.path.join(d, 檔[0]), encoding="utf-8").read() == 題), ("聊天室沒有題目", "Nora" not in 出 and "編號" in 出 and 出.startswith("gpt")),
                      ("一般的話不動", 收("這題 Tom has 3 pens 怎麼想", d) == "這題 Tom has 3 pens 怎麼想"), ("同一秒收三批都藏", all("Nora" not in 收(題, d) for _ in range(3)) and len(os.listdir(d)) == 4),
                      ("首行是中文句子也藏", "兩顆球" not in 收("甲有兩顆球。\n又拿一顆，有幾顆？\nAnswer: 3\n乙有 3 顆。\nAnswer: 3\n丙有 4 顆。\nAnswer: 4", d)),
                      ("首行是短英文句也藏", "Alpha" not in 收("gpt\nAlpha has two.\nHow many?\nAnswer: 2\nBeta has 3.\nAnswer: 3\nC has 4.\nAnswer: 4", d)),
                      ("存不了就照原樣", 收(題, os.path.join(d, 檔[0])) == 題)):
            if not 對:
                錯.append(說)
    print(f"遮考題 自測：{'全過' if not 錯 else '敗 ' + '、'.join(錯)}")
    return bool(錯)


if __name__ == "__main__":
    raise SystemExit(_自測())
