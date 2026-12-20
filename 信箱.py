"""收件人信箱（使用者 12-18 05:03「增加寄信功能…我也走mail，你們醒來時再回覆」）。署名 Claude。
每人一個 信箱\\<名字>.jsonl，一行一封：{"id","時","房","房id","正文","已回","已附"}。
寄信不叫醒收件人；收件人下次被叫時，未回的信附在收件提示最前面（附提示），他回話後標已回（標已回）。"""
import json
import os
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
BOX = os.path.join(HERE, "信箱")
_lock = threading.Lock()
最多附 = 10


def _path(who):
    return os.path.join(BOX, f"{who}.jsonl")


def _讀(who):
    out = []
    try:
        with open(_path(who), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    except OSError:
        pass
    return out


def _寫(who, rows):
    os.makedirs(BOX, exist_ok=True)
    tmp = _path(who) + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, _path(who))


def 寄(who, 房id, 房名, 正文):
    row = {"id": uuid.uuid4().hex[:8], "時": time.strftime("%m-%d %H:%M"), "房": 房名, "房id": 房id,
           "正文": 正文, "已回": False}
    with _lock:
        os.makedirs(BOX, exist_ok=True)
        with open(_path(who), "a", encoding="utf-8", newline="\n") as f:   # 追加
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def 未回(who):
    with _lock:
        return [r for r in _讀(who) if not r.get("已回")]


def 全部未回(only=None):
    """{名字: [未回信]}，信箱資料夾裡有的人；only 指定就只看那位。"""
    try:
        names = [f[:-6] for f in os.listdir(BOX) if f.endswith(".jsonl")]
    except OSError:
        names = []
    return {n: r for n in sorted(names) if (only is None or n == only) for r in [未回(n)] if r}


def 附提示(who):
    """收件提示最前面要附的未回信文字（沒有就空字串）；順便標「已附」，之後他回話才算已回。"""
    with _lock:
        rows = _讀(who)
        todo = [r for r in rows if not r.get("已回")]
        if not todo:
            return ""
        show = todo[:最多附]
        for r in show:
            r["已附"] = time.strftime("%m-%d %H:%M")
        _寫(who, rows)
    lines = [f"【你有 {len(todo)} 封未回的信（使用者用 /信 寄的；請在回覆裡一併回應，回覆後會標已回）】"]
    for r in show:
        lines.append(f"・{r['時']}｜{r['房']}｜{r['正文']}")
    if len(todo) > len(show):
        lines.append(f"（另有 {len(todo) - len(show)} 封較舊的未列出）")
    return "\n".join(lines) + "\n\n"


def 標已回(who):
    """他回話了：把已經附給他看過的信標已回。回傳標了幾封。"""
    with _lock:
        rows = _讀(who)
        n = 0
        for r in rows:
            if not r.get("已回") and r.get("已附"):
                r["已回"], r["回於"] = True, time.strftime("%m-%d %H:%M")
                n += 1
        if n:
            _寫(who, rows)
    return n


def 列表文字(only=None):
    box = 全部未回(only)
    if not box:
        return "信箱：沒有未回的信。"
    lines = ["信箱（未回）："]
    for who, rows in box.items():
        lines.append(f"〔{who}〕{len(rows)} 封")
        for r in rows[-5:]:
            lines.append(f"  {r['時']}｜{r['房']}｜{r['正文'][:60]}")
    return "\n".join(lines)
