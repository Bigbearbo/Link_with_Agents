r"""延遲合併推送（工單 #273，使用者 11-23 06:17：「待討輪回覆系統小修：改成過60秒再累積推送，以免按一個CLAUDE起來一次」）。

待討論頁每回覆一項就叫醒 Claude 一次 → 改成：同一位收件者的回覆先收著，
等「最後一則之後」N 秒內沒有新的，才合併成一則推送（N＝中樞參數「待討論合併秒數」，0＝照舊立刻推）。
只合併「連續」的；每位收件者各自計時、各自推送。

用法（hub.py）：
    batch = Batcher(delay=lambda: 參數.get("待討論合併秒數"), flush=送出函式)
    batch.add("claude", (tid, text))      # 收著
    batch.start()                         # 背景每秒檢查一次
測試：python -X utf8 tests\test_延遲合併.py（用假時鐘，不動正式服務）
"""
import threading
import time


class Batcher:
    def __init__(self, delay, flush, clock=time.time):
        self._delay = delay if callable(delay) else (lambda: delay)
        self._flush = flush          # flush(收件者, [項目, ...])
        self._clock = clock
        self._lock = threading.Lock()
        self._pending = {}           # 收件者 → {"項目": [...], "最後": 時間}
        self._thread = None

    def delay(self):
        try:
            return max(0.0, float(self._delay()))
        except Exception:
            return 60.0

    def add(self, key, item):
        if self.delay() <= 0:        # 參數設 0 → 照舊立刻推
            self._flush(key, [item])
            return
        with self._lock:
            p = self._pending.setdefault(key, {"項目": [], "最後": 0.0})
            p["項目"].append(item)
            p["最後"] = self._clock()

    def tick(self, now=None):
        """把等夠久的送出；回送出了幾批。"""
        now = self._clock() if now is None else now
        d = self.delay()
        due = []
        with self._lock:
            for k in list(self._pending):
                if now - self._pending[k]["最後"] >= d:
                    due.append((k, self._pending.pop(k)["項目"]))
        for k, items in due:
            try:
                self._flush(k, items)
            except Exception as e:
                print(f"延遲合併：送 {k} 失敗 {e}", flush=True)
        return len(due)

    def pending(self):
        with self._lock:
            return {k: len(v["項目"]) for k, v in self._pending.items()}

    def start(self, every=1.0):
        if self._thread:
            return
        def loop():
            while True:
                time.sleep(every)
                self.tick()
        self._thread = threading.Thread(target=loop, daemon=True, name="延遲合併")
        self._thread.start()
