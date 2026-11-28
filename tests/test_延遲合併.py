"""工單 #273 測試：假時鐘模擬點名，不動正式中樞。python -X utf8 tests\\test_延遲合併.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import 延遲合併  # noqa: E402


def simulate(gap, n=3, delay=60):
    clock = [0.0]
    sent = []
    b = 延遲合併.Batcher(delay=delay, flush=lambda k, items: sent.append((k, list(items))), clock=lambda: clock[0])
    for i in range(n):
        b.add("claude", (100 + i, f"回覆{i}"))
        # 等到下一則之前，每秒檢查一次（跟背景執行緒一樣）
        for _ in range(int(gap)):
            clock[0] += 1
            b.tick()
    for _ in range(delay + 5):   # 最後一則之後再等夠久
        clock[0] += 1
        b.tick()
    return sent


def main():
    a = simulate(10)
    assert len(a) == 1 and len(a[0][1]) == 3, a
    print(f"間隔 10 秒 ×3：推送 {len(a)} 次，內含 {len(a[0][1])} 則 ✓")
    b = simulate(70)
    assert len(b) == 3, b
    print(f"間隔 70 秒 ×3：推送 {len(b)} 次 ✓")
    c = simulate(70, n=2)
    assert len(c) == 2, c
    print(f"間隔 70 秒 ×2：推送 {len(c)} 次 ✓")
    # 收件者各自計時：claude 和 codex 交錯也不互相合併
    clock, sent = [0.0], []
    bb = 延遲合併.Batcher(delay=60, flush=lambda k, it: sent.append(k), clock=lambda: clock[0])
    bb.add("claude", 1); bb.add("codex", 2)
    clock[0] = 61; bb.tick()
    assert sorted(sent) == ["claude", "codex"], sent
    print("不同收件者各自推送 ✓")
    # 參數 0＝照舊立刻推
    sent0 = []
    z = 延遲合併.Batcher(delay=0, flush=lambda k, it: sent0.append(k))
    z.add("claude", 1); z.add("claude", 2)
    assert len(sent0) == 2
    print("參數 0：每則立刻推 ✓")
    print("全部通過")


if __name__ == "__main__":
    main()
