"""中樞聊天指令解析（純函式，不依賴 hub，可單獨測：測_中樞指令.py）。署名 Claude，使用者 12-18 05:03／05:07。

規則：
1. 一張別名表把「中文／英文／縮寫」都正規化成同一個英文指令字（canon），hub 只認 canon，不在每個分支各加一遍。
2. 通用化：指令與參數之間空格可有可無；指令後可接換行再接正文；大小寫不分。
   中文指令用「最長前綴」比對（/信箱 勝過 /信）；英文先比整個字母串，不認得才退而用最長前綴（不含 cld／co／gem 這種短縮寫，免得 /costs 變 /co）。
3. 寄信：/信 名字 正文、@信名字 正文、/mail 名字 正文（名字吃縮寫）；/信箱 列未回。
4. /一人回：Claude、Codex 只派一位沒在忙的。
"""
import re

# ---- 指令別名表（全部小寫）----
指令字 = {"stop", "status", "new", "allow", "deny", "always", "write", "order", "more", "auto", "note", "help",
          "usage", "claude", "codex", "gemini", "nvidia", "deepseek", "one", "mail", "mailbox",
          "bind", "unbind", "start", "pair"}
英文縮寫 = {"cld": "claude", "co": "codex", "gem": "gemini", "nv": "nvidia", "ds": "deepseek", "mb": "mailbox"}
中文指令 = {"停": "stop", "狀態": "status", "新": "new", "同意": "allow", "拒": "deny", "總是": "always", "寫": "write",
            "順序": "order", "再": "more", "自動": "auto", "筆記": "note", "說明": "help", "用量": "usage",
            "一人回": "one", "信箱": "mailbox", "信": "mail", "輝達": "nvidia", "程式": "程式"}
_中文長到短 = sorted(中文指令, key=len, reverse=True)
_前綴用字 = sorted(指令字, key=len, reverse=True)   # 英文退而求其次的最長前綴只用全名，不含短縮寫

# ---- 人名（寄信、成員指令共用）----
人名 = {"claude": "claude", "codex": "codex", "gemini": "gemini", "nvidia": "nvidia", "輝達": "nvidia",
        "deepseek": "deepseek", "dot": "dot", "cld": "claude", "co": "codex", "gem": "gemini"}
_短名 = {"cld", "co", "gem"}   # 短縮寫後面不能緊接英文字母（免得 company 被當成 co）
_名長到短 = sorted(人名, key=len, reverse=True)
顯示名 = {"claude": "Claude", "codex": "Codex", "gemini": "Gemini", "nvidia": "輝達", "deepseek": "DeepSeek", "dot": "Dot"}


def 解析指令(text):
    """回傳 (canon 指令字如 "/stop"、參數)；不是斜線指令回 ("", "")；認不得的回 ("/原字", 參數)。
    參數已去頭尾空白（含換行）。"""
    t = (text or "").strip()
    if not t.startswith("/") or t.startswith("//"):          # // 是註解，常寫在最前面，不是指令（使用者 12-29 13:13）
        return "", ""
    body = t[1:]
    m = re.match(r"[A-Za-z]+", body)
    if m:
        w = m.group(0).lower()
        if w in 指令字:
            return "/" + w, body[m.end():].strip()
        if w in 英文縮寫:
            return "/" + 英文縮寫[w], body[m.end():].strip()
        for k in _前綴用字:           # 「/noteabc」＝「/note abc」
            if w.startswith(k):
                return "/" + k, body[len(k):].strip()
        return "/" + w, body[m.end():].strip()
    for k in _中文長到短:             # 最長前綴：/信箱 勝過 /信，/一人回 勝過其他
        if body.startswith(k):
            return "/" + 中文指令[k], body[len(k):].strip()
    first = re.split(r"\s", body, 1)[0]
    return "/" + first, body[len(first):].strip()


def 切人名(s):
    """字串開頭的人名（吃縮寫、大小寫不分、可不空格接正文）→ (標準名, 剩下的字串)；沒有回 (None, s)。"""
    s = (s or "").lstrip()
    for k in _名長到短:
        if s[:len(k)].lower() == k:
            rest = s[len(k):]
            if k in _短名 and rest[:1].isascii() and rest[:1].isalpha():
                continue
            return 人名[k], rest.lstrip(" \t,，、:：\n\r")
    return None, s


def 解析寄信(text):
    """寄信／列信箱指令。沒有回 None；有的回 {"kind": "send"|"list"|"error", "who", "body", "msg"}。
    形式：/信 X 正文、/mail X 正文、@信X 正文、@mail X 正文（空格有無、換行、大小寫都行）；/信箱 [X]、/mailbox [X]。"""
    t = (text or "").strip()
    m = re.match(r"[@＠]\s*(信箱|信|(?:mailbox|mail)(?![A-Za-z]))", t, re.I)
    if m:
        w, arg = ("/mailbox" if m.group(1).lower() in ("信箱", "mailbox") else "/mail"), t[m.end():].strip()
    else:
        w, arg = 解析指令(t)
    if w == "/mailbox":
        who, _ = 切人名(arg)
        return {"kind": "list", "who": who, "body": "", "msg": ""}
    if w != "/mail":
        return None
    who, body = 切人名(arg)
    if not who:
        return {"kind": "error", "who": None, "body": "", "msg": "寄給誰？用法：/信 claude 內容（claude／codex／gemini／輝達／deepseek，可用縮寫 cld co gem）"}
    if not body.strip():
        return {"kind": "error", "who": who, "body": "", "msg": f"要寄給 {顯示名[who]} 的內容是空的。用法：/信 {who} 內容"}
    return {"kind": "send", "who": who, "body": body.strip(), "msg": ""}


def 選一人(claude忙, codex忙, 先回="claude"):
    """/一人回：回傳 "claude"／"codex"，兩位都忙回 None（呼叫端排給先空下來的）。
    只有一位閒就是那位；兩位都閒照房間「先回」設定（不是 claude／codex 就 claude）。"""
    if not claude忙 and codex忙:
        return "claude"
    if claude忙 and not codex忙:
        return "codex"
    if not claude忙 and not codex忙:
        return 先回 if 先回 in ("claude", "codex") else "claude"
    return None


# ---- Telegram 成員指令：開／關／先回 ----
_nm = r"(?:claude|codex|gemini|nvidia|deepseek|dot|輝達|cld|gem|co)"
成員樣式 = re.compile(rf"\s*(開|關|先回)\s*[:：/／]?\s*({_nm}(?:[ \t,，、/／]+{_nm})*)(?![A-Za-z])\s*[；;。，,\n]?", re.I)


def 解析成員指令(text, on, first):
    """吃掉開頭連續的「開／關／先回 名字」，回傳 (剩下的正文, on, first, changed)。名字吃縮寫、大小寫不分、空格有無都行。"""
    on, changed = list(on), False
    while True:
        m = 成員樣式.match(text)
        if not m:
            break
        who = [人名[w.lower()] for w in re.findall(_nm, m.group(2), re.I) if w.lower() in 人名]
        if not who:
            break
        if m.group(1) == "開":
            on += [w for w in who if w not in on]
        elif m.group(1) == "關":
            on = [w for w in on if w not in who]
        else:
            first = who[0]
            on += [first] if first not in on else []
        text, changed = text[m.end():].lstrip(" ，,、；;\n\r"), True
    return text, on, first, changed
