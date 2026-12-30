r"""產線頁＝解題流水線五段：題庫 → 問題整理 → 任務發派 → 修程式＋測試 → 審核＋跑題
（使用者 12-30 21:58「流水線的狀態可以重新上線了」；11-20 09:17 的手搓佇列版停在 11 月底，內容整個換掉，舊碼在 git 47ac825）。
只負責畫：數字由 H:\Agent共用\專案\團隊系統\流水線.py 每 10 分鐘算好放在 流水線.json，這裡不另外算。
page(key) → HTML（右側面板 🏭）；ai_text() → 給 AI 讀的同一份（中樞每 10 分鐘寫進 AI_OUT）。
"""
import html as _h, json, time

資料 = r"H:\Agent共用_本機資料\流水線.json"
AI_OUT = r"H:\Agent共用\產線狀態.md"


def _讀():
    try:
        with open(資料, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"時": "還沒算過", "秒": 0, "段": []}


def page(key=""):
    esc, d = lambda x: _h.escape(str(x)), _讀()
    舊 = d["秒"] and time.time() - d["秒"] > 1800
    條 = "".join(f'<a class="st{" neck" if s["卡"] else ""}" href="#s{i}"><b>{i} {esc(s["名"])}</b><span>{esc(s["卡"]) if s["卡"] else "順"}</span></a>' for i, s in enumerate(d["段"], 1))
    段 = "".join(
        f'<section id="s{i}"><h3>{i} {esc(s["名"])}</h3>' + (f'<p class="bad">卡在：{esc(s["卡"])}</p>' if s["卡"] else "")
        + '<div class="tw"><table><tr>' + "".join(f"<th>{esc(h)}</th>" for h in s["頭"]) + "</tr>"
        + "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in s["列"]) + "</table></div>"
        + (f'<p class="meta">{esc(s["說"])}</p>' if s["說"] else "") + "</section>" for i, s in enumerate(d["段"], 1))
    return f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>流水線</title><style>
:root{{--bg:#f4f2ee;--card:#fff;--ink:#1d1b18;--mute:#6b665e;--line:#e4e0d8;--ok:#23805a;--bad:#c23a2e}}
@media (prefers-color-scheme:dark){{:root{{--bg:#17171a;--card:#202024;--ink:#ecebe8;--mute:#a8a49c;--line:#2f2f35;--ok:#5cc797;--bad:#ff8a7d}}}}
body{{background:var(--bg);color:var(--ink);font-family:system-ui,"Microsoft JhengHei",sans-serif;max-width:900px;margin:0 auto;padding:12px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 14px;margin:10px 0}}
h3{{margin:4px 0 8px;font-size:16px}} .meta{{color:var(--mute);font-size:12px}} .bad{{color:var(--bad);margin:4px 0 8px}}
.line{{display:grid;grid-template-columns:repeat(5,1fr);gap:8px}} @media (max-width:700px){{.line{{grid-template-columns:1fr}}}}
.st{{border:1px solid var(--line);border-radius:10px;padding:8px;color:inherit;text-decoration:none;display:block}} .st b{{display:block;margin-bottom:4px}}
.st span{{font-size:12px;color:var(--ok)}} .st.neck{{border-color:var(--bad)}} .st.neck span{{color:var(--bad)}}
.tw{{overflow-x:auto}} table{{width:100%;border-collapse:collapse;font-size:14px}} td,th{{border-top:1px solid var(--line);padding:5px 6px;text-align:left;vertical-align:top;overflow-wrap:anywhere}} th{{white-space:nowrap;color:var(--mute);font-weight:600}}
</style></head><body>
<section><h3>🏭 流水線</h3><p class="{'bad' if 舊 else 'meta'}">{esc(d["時"])} 算的，每 10 分鐘更新{"。超過半小時沒更新了" if 舊 else ""}。紅框＝那一段卡住</p><div class="line">{條}</div></section>
{段}</body></html>"""


def ai_text():
    d = _讀()
    行 = [f"# 流水線狀態（給 AI 讀；{d['時']} 產生；網頁版＝產線頁，同一份資料）"]
    for i, s in enumerate(d["段"], 1):
        行 += ["", f"## {i} {s['名']}｜{'卡：' + s['卡'] if s['卡'] else '順'}"] + ["- " + "｜".join(str(c) for c in r if c != "") for r in s["列"]]
    return "\n".join(行) + "\n"


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print(ai_text())
