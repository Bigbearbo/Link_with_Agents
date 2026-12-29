"""中樞聊天指令單元測試（12-18）。執行：python 測_中樞指令.py　不 import hub，寄信測試用暫存資料夾。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import 指令解析 as P  # noqa: E402
import 信箱  # noqa: E402


class 指令(unittest.TestCase):
    def test_中英對照(self):
        for zh, en in [("/停", "/stop"), ("/狀態", "/status"), ("/新", "/new"), ("/同意", "/allow"), ("/拒", "/deny"),
                       ("/總是", "/always"), ("/寫", "/write"), ("/順序", "/order"), ("/再", "/more"),
                       ("/自動", "/auto"), ("/筆記", "/note"), ("/說明", "/help"), ("/用量", "/usage"),
                       ("/一人回", "/one")]:
            self.assertEqual(P.解析指令(zh), (en, ""), zh)
            self.assertEqual(P.解析指令(en), (en, ""), en)

    def test_縮寫(self):
        self.assertEqual(P.解析指令("/cld 你好"), ("/claude", "你好"))
        self.assertEqual(P.解析指令("/co 你好"), ("/codex", "你好"))
        self.assertEqual(P.解析指令("/gem 你好"), ("/gemini", "你好"))

    def test_空格有無(self):
        self.assertEqual(P.解析指令("/筆記abc"), ("/note", "abc"))
        self.assertEqual(P.解析指令("/筆記 abc"), ("/note", "abc"))
        self.assertEqual(P.解析指令("/筆記　abc"), ("/note", "abc"))   # 全形空格
        self.assertEqual(P.解析指令("/note abc"), ("/note", "abc"))
        self.assertEqual(P.解析指令("/noteabc"), ("/note", "abc"))

    def test_數字參數(self):
        self.assertEqual(P.解析指令("/再3"), ("/more", "3"))
        self.assertEqual(P.解析指令("/more 2"), ("/more", "2"))
        self.assertEqual(P.解析指令("/自動 3"), ("/auto", "3"))
        self.assertEqual(P.解析指令("/寫開"), ("/write", "開"))

    def test_換行接正文(self):
        self.assertEqual(P.解析指令("/筆記\n第一行\n第二行"), ("/note", "第一行\n第二行"))
        self.assertEqual(P.解析指令("/cld\n問題"), ("/claude", "問題"))
        self.assertEqual(P.解析指令("/note\r\nabc"), ("/note", "abc"))

    def test_大小寫(self):
        self.assertEqual(P.解析指令("/CLD hi"), ("/claude", "hi"))
        self.assertEqual(P.解析指令("/Stop"), ("/stop", ""))
        self.assertEqual(P.解析指令("/NOTE X"), ("/note", "X"))
        self.assertEqual(P.解析指令("/Gem 問"), ("/gemini", "問"))

    def test_最長前綴(self):
        self.assertEqual(P.解析指令("/信箱"), ("/mailbox", ""))      # 不是 /信 + 「箱」
        self.assertEqual(P.解析指令("/信claude hi"), ("/mail", "claude hi"))
        self.assertEqual(P.解析指令("/一人回 問"), ("/one", "問"))
        self.assertEqual(P.解析指令("/狀態?"), ("/status", "?"))      # /狀態 勝過其他單字指令
        self.assertEqual(P.解析指令("/costs"), ("/costs", ""))         # 短縮寫不當前綴

    def test_不認得與非指令(self):
        self.assertEqual(P.解析指令("hello"), ("", ""))
        self.assertEqual(P.解析指令("/foo bar"), ("/foo", "bar"))
        self.assertEqual(P.解析指令("/胡說 八道"), ("/胡說", "八道"))
        self.assertEqual(P.解析指令("/程式 1+1"), ("/程式", "1+1"))


class 成員(unittest.TestCase):
    def run_(self, text, on=("claude", "codex", "gemini"), first="claude"):
        return P.解析成員指令(text, list(on), first)

    def test_基本(self):
        t, on, first, ch = self.run_("關 Codex")
        self.assertEqual((t, on, first, ch), ("", ["claude", "gemini"], "claude", True))

    def test_空格有無與縮寫大小寫(self):
        for s in ("開gemini", "開 Gemini", "開GEM", "開　gem", "開 : gem"):
            t, on, first, ch = self.run_(s, on=("claude",))
            self.assertIn("gemini", on, s)
        t, on, first, ch = self.run_("先回 CLD", first="codex")
        self.assertEqual(first, "claude")
        t, on, first, ch = self.run_("先回co")
        self.assertEqual(first, "codex")

    def test_換行接正文(self):
        t, on, first, ch = self.run_("關 codex\n問題在這")
        self.assertEqual((t, "codex" in on), ("問題在這", False))
        t, on, first, ch = self.run_("開 gem\n關 co\n正文")
        self.assertEqual((t, on), ("正文", ["claude", "gemini"]))

    def test_不誤判(self):
        t, on, first, ch = self.run_("開 company 的事")
        self.assertFalse(ch)
        t, on, first, ch = self.run_("開會討論")
        self.assertFalse(ch)


class 寄信解析(unittest.TestCase):
    def test_形式(self):
        for s in ("/信 claude 你好", "/信claude 你好", "/mail Claude 你好", "@信claude 你好", "@信 CLD 你好",
                  "/MAIL cld 你好", "/信 claude\n你好", "@mail claude 你好"):
            r = P.解析寄信(s)
            self.assertEqual((r["kind"], r["who"], r["body"]), ("send", "claude", "你好"), s)

    def test_縮寫與名字(self):
        self.assertEqual(P.解析寄信("/信 co 嗨")["who"], "codex")
        self.assertEqual(P.解析寄信("/信 gem 嗨")["who"], "gemini")
        self.assertEqual(P.解析寄信("/信 輝達 嗨")["who"], "nvidia")
        self.assertEqual(P.解析寄信("/信 codex hi")["who"], "codex")   # codex 不被 co 吃掉

    def test_錯誤(self):
        self.assertEqual(P.解析寄信("/信 路人 嗨")["kind"], "error")
        self.assertEqual(P.解析寄信("/信 claude")["kind"], "error")
        self.assertEqual(P.解析寄信("/信 company 嗨")["kind"], "error")   # co 後面接英文字母不算縮寫

    def test_信箱列表(self):
        self.assertEqual(P.解析寄信("/信箱")["kind"], "list")
        self.assertEqual(P.解析寄信("/mailbox codex")["who"], "codex")

    def test_非寄信(self):
        self.assertIsNone(P.解析寄信("/note hi"))
        self.assertIsNone(P.解析寄信("普通一句話"))
        self.assertIsNone(P.解析寄信("@claude 你好"))


class 一人回(unittest.TestCase):
    def test_選人(self):
        self.assertEqual(P.選一人(True, False), "codex")
        self.assertEqual(P.選一人(False, True), "claude")
        self.assertEqual(P.選一人(False, False, "codex"), "codex")      # 兩個都閒照先回
        self.assertEqual(P.選一人(False, False, "claude"), "claude")
        self.assertEqual(P.選一人(False, False, "gemini"), "claude")    # 先回不是這兩位就 claude
        self.assertIsNone(P.選一人(True, True))

    def test_指令(self):
        self.assertEqual(P.解析指令("/一人回 誰有空？"), ("/one", "誰有空？"))
        self.assertEqual(P.解析指令("/ONE\n請看這個"), ("/one", "請看這個"))


class 信箱檔(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        信箱.BOX = os.path.join(self.tmp, "信箱")

    def test_寄附回(self):
        信箱.寄("claude", "main", "主討論", "第一封")
        信箱.寄("claude", "r2", "別房", "第二封")
        self.assertEqual(len(信箱.未回("claude")), 2)
        self.assertEqual(信箱.未回("codex"), [])
        s = 信箱.附提示("claude")
        self.assertIn("第一封", s)
        self.assertIn("別房", s)
        self.assertTrue(s.startswith("【你有 2 封未回的信"))
        self.assertEqual(len(信箱.未回("claude")), 2)   # 附了還沒回
        self.assertEqual(信箱.標已回("claude"), 2)
        self.assertEqual(信箱.未回("claude"), [])
        self.assertEqual(信箱.附提示("claude"), "")

    def test_沒附過不算回(self):
        信箱.寄("codex", "main", "主討論", "x")
        self.assertEqual(信箱.標已回("codex"), 0)
        self.assertEqual(len(信箱.未回("codex")), 1)

    def test_列表(self):
        self.assertIn("沒有未回", 信箱.列表文字())
        信箱.寄("gemini", "main", "主討論", "哈囉")
        self.assertIn("gemini", 信箱.列表文字())
        self.assertIn("哈囉", 信箱.列表文字("gemini"))


class 雙斜線不是指令(unittest.TestCase):          # 使用者 12-29 13:13：註解很常寫在最前面，以前整段被當成不認得的指令丟掉
    def test_註解(self):
        for 字 in ("// 122818 136對28錯", "//stop", "//gpt 61對", " // claude 看一下"):
            self.assertEqual(P.解析指令(字), ("", ""))
            self.assertIsNone(P.解析寄信(字))

    def test_單斜線照舊(self):
        self.assertEqual(P.解析指令("/stop")[0], "/stop")
        self.assertEqual(P.解析指令("/停")[0], "/stop")


if __name__ == "__main__":
    unittest.main(verbosity=1)
