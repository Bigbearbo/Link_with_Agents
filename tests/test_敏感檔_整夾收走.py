"""OWNER.txt 跟著整夾收走不告警；單獨不見、別的敏感檔不見照樣告警。全程用暫時資料夾，不碰共用區和真的紀錄。"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import shared_watch as sw  # noqa: E402


def 告警嗎(之前: dict, 之後: dict, 還在的夾=()) -> bool:
    with tempfile.TemporaryDirectory() as 夾:
        舊 = sw.SHARED, sw.ALARM_LOG, sw.RULES_FILE, sw._untracked
        sw.SHARED, sw.ALARM_LOG, sw.RULES_FILE = 夾, os.path.join(夾, "紀錄", "告警.jsonl"), os.path.join(夾, "沒有這個檔.txt")
        sw._untracked = lambda rels: []
        sw._rules_cache.update(mtime=None, rules=None)
        try:
            os.makedirs(os.path.dirname(sw.ALARM_LOG))
            for d in 還在的夾:
                os.makedirs(os.path.join(夾, d))
            return any("敏感檔" in m for _, m in sw.Alarm().feed(之前, 之後))
        finally:
            sw.SHARED, sw.ALARM_LOG, sw.RULES_FILE, sw._untracked = 舊
            sw._rules_cache.update(mtime=None, rules=None)


def 檔(sha, 大=300):
    return (time.time() - 9e5, sha, 大)


def test_整夾收走不吵():
    assert not 告警嗎({"暫存/甲/OWNER.txt": 檔("o"), "暫存/甲/a.py": 檔("a")}, {})
    assert not 告警嗎({"交件/甲/OWNER.txt": 檔("o"), "交件/甲/a.py": 檔("a")}, {"收舊/甲/OWNER.txt": 檔("o"), "收舊/甲/a.py": 檔("a")})


def test_真的不見要叫():
    assert 告警嗎({"暫存/甲/OWNER.txt": 檔("o"), "暫存/甲/a.py": 檔("a")}, {"暫存/甲/a.py": 檔("a")}, ["暫存/甲"])          # 夾還在，只少這個檔
    assert 告警嗎({"交件/甲/OWNER.txt": 檔("o"), "交件/甲/a.py": 檔("a")}, {})          # 不在暫存，整夾不見又沒搬到哪
    assert 告警嗎({"交件/甲/OWNER.txt": 檔("o"), "交件/甲/a.py": 檔("a")}, {"別處/OWNER.txt": 檔("o")})          # OWNER 內容剛好一樣，其他檔真的沒了
    assert 告警嗎({"權限總覽.md": 檔("p")}, {}) and 告警嗎({"暫存/甲/團隊目標.md": 檔("p")}, {})
    assert 告警嗎({"權限總覽.md": 檔("p", 900)}, {"權限總覽.md": 檔("q", 100)})


if __name__ == "__main__":
    test_整夾收走不吵()
    test_真的不見要叫()
    print("兩組都過")
