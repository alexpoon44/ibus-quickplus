#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""core.Engine 嘅單元測試（pure Python，唔使 IBus）。

用法：python3 -m unittest discover -s tests -v
需要 build/data.db（python3 tools/build_data.py）。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from quickplus import keys as K  # noqa: E402
from quickplus.config import Config  # noqa: E402
from quickplus.core import Engine  # noqa: E402
from quickplus.db import DataDB, UserDB  # noqa: E402

DATA = os.environ.get("QUICKPLUS_DATA", os.path.join(ROOT, "build", "data.db"))


class View:
    """記錄引擎叫過乜。"""

    def __init__(self) -> None:
        self.commits: list[str] = []
        self.pre_text = ("", False)
        self.cands: list[str] = []
        self.cursor = 0
        self.lookup = False
        self.aux_text = ""
        self.modes: list[str] = []
        self.deletes: list[int] = []
        self.timers = 0
        self.beeps = 0

    def commit(self, text: str) -> None:
        self.commits.append(text)

    def preedit(self, text: str, cursor: int, visible: bool) -> None:
        self.pre_text = (text, visible)

    def candidates(self, items: list[str], cursor: int, visible: bool) -> None:
        self.cands = list(items) if visible else []
        self.cursor = cursor
        self.lookup = visible

    def aux(self, text: str) -> None:
        self.aux_text = text

    def mode(self, mode: str) -> None:
        self.modes.append(mode)

    def delete_surrounding(self, n: int) -> None:
        self.deletes.append(n)

    def schedule(self, ms: int) -> None:
        self.timers += 1

    def beep(self) -> None:
        self.beeps += 1


class CoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not os.path.exists(DATA):
            raise unittest.SkipTest(f"冇 {DATA}，先行 python3 tools/build_data.py")
        cls.data = DataDB(DATA)

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="quickplus-test-")
        self.user = UserDB(os.path.join(self.tmp, "user.db"))
        self.cfg = Config(os.path.join(self.tmp, "config.json"))
        self.view = View()
        self.eng = Engine(self.data, self.user, self.cfg, self.view)
        self.eng.focus_in()

    def tearDown(self) -> None:
        self.user.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ── 小工具 ──
    def key(self, keyval: int, state: int = 0) -> bool:
        return self.eng.key_event(keyval, state)

    def type(self, text: str) -> list[bool]:
        return [self.key(ord(c)) for c in text]

    def space(self) -> bool:
        return self.key(K.KEY_space)

    def select(self, text: str, code: str) -> None:
        """打 code，上屏 text（排第一就撳空白，否則撳對應數字）。"""
        self.type(code)
        if self.view.cands[:1] != [text]:
            self.assertIn(text, self.view.cands[:9], f"{code} 嘅候選冇 {text}：{self.view.cands[:9]}")
            self.key(ord(str(self.view.cands.index(text) + 1)))
        else:
            self.space()
        self.assertEqual(self.view.commits[-1], text)

    # ── 基本打字 ──
    def test_code_shows_preedit_and_candidates(self):
        self.type("ha")
        self.assertEqual(self.view.pre_text, ("ha", True))
        self.assertEqual(self.view.cands[0], "香")
        self.assertEqual(self.view.aux_text, "")           # 候選上面唔顯示輔助文字

    def test_space_commits_first_candidate(self):
        self.type("ha")
        self.assertTrue(self.space())
        self.assertEqual(self.view.commits, ["香"])
        self.assertEqual(self.view.pre_text, ("", False))
        self.assertFalse(self.view.lookup)

    def test_third_key_auto_commits(self):
        self.type("ha")
        self.type("e")
        self.assertEqual(self.view.commits, ["香"])
        self.assertEqual(self.view.pre_text, ("e", True))

    def test_digit_selects_candidate(self):
        self.type("ru")
        second = self.view.cands[1]
        self.assertTrue(self.key(ord("2")))
        self.assertEqual(self.view.commits, [second])

    def test_digit_passes_through_when_idle(self):
        self.assertFalse(self.key(ord("1")))
        self.assertEqual(self.view.commits, [])

    def test_enter_commits_raw_code(self):
        self.type("ha")
        self.assertTrue(self.key(K.KEY_Return))
        self.assertEqual(self.view.commits, ["ha"])

    def test_backspace_removes_code_then_passes_through(self):
        self.type("ha")
        self.assertTrue(self.key(K.KEY_BackSpace))
        self.assertEqual(self.view.pre_text, ("h", True))
        self.assertTrue(self.key(K.KEY_BackSpace))
        self.assertEqual(self.view.pre_text, ("", False))
        self.assertFalse(self.key(K.KEY_BackSpace))

    def test_escape_clears_code(self):
        self.type("ha")
        self.assertTrue(self.key(K.KEY_Escape))
        self.assertEqual(self.view.pre_text, ("", False))
        self.assertFalse(self.key(K.KEY_Escape))

    def test_release_events_are_consumed_for_handled_keys(self):
        self.assertTrue(self.key(ord("h")))
        self.assertTrue(self.key(ord("h"), K.RELEASE_MASK))
        self.assertFalse(self.key(ord("x"), K.RELEASE_MASK))     # 冇食過嘅鍵嘅 release 放行

    def test_stale_release_record_does_not_swallow_later_release(self):
        # app 無送「食咗嗰次 Enter」嘅放開事件：之後 Shift+Enter 嘅放開唔可以被食
        self.type("ha")
        self.assertTrue(self.key(K.KEY_Return))                  # 上屏「香」（食咗 Enter）
        self.assertFalse(self.key(K.KEY_Return, K.SHIFT_MASK))   # Shift+Enter：放行
        self.assertFalse(self.key(K.KEY_Return, K.SHIFT_MASK | K.RELEASE_MASK))

    # ── 智能排序 ──
    def test_context_boosts_next_char(self):
        self.eng.ctx = "香"
        self.type("e")
        self.assertEqual(self.view.cands[0], "港")
        self.eng.ctx = ""
        self.type("e")                       # 重新打（同一個候選集合）
        self.assertNotEqual(self.view.cands[0], "港")

    def test_phrase_penalty_keeps_chars_first(self):
        self.type("am")
        self.assertEqual(self.view.cands[0], "星")            # 單字行先過「日本」
        self.assertIn("日本", self.view.cands)

    def test_classic_sort_follows_table_order(self):
        self.cfg.values["sort"] = "classic"
        self.type("ba")
        self.assertEqual(self.view.cands[:3], ["脂", "睹", "貊"])

    def test_wildcard(self):
        self.type("b`")
        self.assertEqual(self.view.pre_text, ("b*", True))
        self.assertGreater(len(self.eng.cands), 20)
        self.assertTrue(all(len(self.eng.cands[i].code) == 2 for i in range(len(self.eng.cands))))

    def test_fuzzy_fallback(self):
        self.type("az")                       # 「az」本身冇字，調轉「za」有
        self.assertTrue(self.view.cands)      # 容錯候選（　、〉、︳）會出嚟

    def test_prefix_fallback_when_no_exact_match(self):
        self.type("zq")                       # 「zq」冇字，退返「z*」嘅三個符號
        self.assertEqual(self.view.cands, ["·", "【", "﹞"])

    def test_no_candidate_beeps_on_third_key(self):
        self.type("zq")
        self.eng.cands = []                   # 模擬完全冇候選
        self.type("z")
        self.assertEqual(self.view.beeps, 1)
        self.assertEqual(self.view.commits, [])
        self.assertEqual(self.eng.code, "zq")

    # ── 聯想 ──
    def test_prediction_popup_after_timer(self):
        self.select("香", "ha")
        self.assertEqual(self.view.timers, 1)
        self.assertEqual(self.view.cands, [])                 # 未到時間唔會彈
        self.eng.on_timer()
        self.assertTrue(self.view.lookup)
        self.assertEqual(self.view.cands[0], "港")
        self.assertEqual(self.view.aux_text, "")                   # 聯想上面唔顯示輔助文字

    def test_prediction_select_and_dismiss(self):
        self.select("香", "ha")
        self.eng.on_timer()
        self.assertTrue(self.key(ord("1")))
        self.assertEqual(self.view.commits, ["香", "港"])
        self.select("香", "ha")
        self.eng.on_timer()
        self.type("e")                                        # 一打碼就收埋聯想
        self.assertEqual(self.eng.preds, [])
        self.assertEqual(self.view.pre_text, ("e", True))

    def test_space_passes_through_when_idle(self):
        self.assertFalse(self.space())

    # ── 標點 ──
    def test_smart_punctuation_commits_immediately(self):
        self.assertTrue(self.key(ord(",")))
        self.assertEqual(self.view.commits, ["，"])
        self.assertFalse(self.view.lookup)

    def test_punctuation_cycle_replaces_previous(self):
        self.key(ord(","))
        self.key(ord(","))
        self.assertEqual(self.view.commits, ["，", "、"])
        self.assertEqual(self.view.deletes, [1])
        self.key(ord(","))
        self.assertEqual(self.view.commits[-1], "《")
        self.assertEqual(self.view.deletes, [1, 1])

    def test_quote_pairing(self):
        self.key(ord('"'))
        self.key(ord('"'))
        self.assertEqual(self.view.commits, ["「", "」"])
        self.key(ord("'"))
        self.key(ord("'"))
        self.assertEqual(self.view.commits[-2:], ["『", "』"])

    def test_smart_punctuation_falls_back_without_surrounding_text(self):
        self.eng.surrounding_ok = False          # app 唔支援刪除游標前文字
        self.key(ord(","))
        self.assertEqual(self.view.commits, [])
        self.assertEqual(self.view.cands[0], "，")
        self.space()
        self.assertEqual(self.view.commits, ["，"])
        self.key(ord(","))
        self.assertEqual(self.view.commits, ["，"])           # 唔會嘗試替換（避免出雙重標點）
        self.assertEqual(self.view.deletes, [])
        self.assertEqual(self.view.pre_text, (",", True))     # 第二次撳：當係一個碼，顯示候選

    def test_punctuation_commits_pending_code_first(self):
        self.type("ha")
        self.key(ord(","))
        self.assertEqual(self.view.commits, ["香", "，"])

    def test_classic_punctuation_shows_candidates(self):
        self.cfg.values["punct_mode"] = "classic"
        self.key(ord(","))
        self.assertEqual(self.view.commits, [])
        self.assertEqual(self.view.pre_text, (",", True))
        self.assertEqual(self.view.cands[0], "，")
        self.space()
        self.assertEqual(self.view.commits, ["，"])

    # ── 英文模式（完全放行） ──
    def test_shift_tap_toggles_mode(self):
        # Shift 嘅按下／放開唔會被輸入法食咗（app 要見到 Shift 先做到組合鍵）
        self.assertFalse(self.key(K.KEY_Shift_L))
        self.assertFalse(self.key(K.KEY_Shift_L, K.RELEASE_MASK))
        self.assertEqual(self.eng.mode, "en")
        self.assertFalse(self.key(ord("t")))                  # 英文模式：字母直接交返 app
        self.assertFalse(self.key(K.KEY_Down))                 # 方向鍵、Enter 都唔會食
        self.assertFalse(self.key(K.KEY_Return))
        self.assertEqual(self.view.commits, [])                # 引擎完全唔插手
        self.assertEqual(self.view.pre_text, ("", False))
        self.assertFalse(self.view.cands)
        self.assertFalse(self.key(K.KEY_Shift_L))
        self.assertFalse(self.key(K.KEY_Shift_L, K.RELEASE_MASK))
        self.assertEqual(self.eng.mode, "zh")

    def test_english_mode_passes_all_keys_through(self):
        self.eng.toggle_mode()
        keys = (ord("a"), ord("Z"), ord("1"), ord("'"), ord("."), K.KEY_grave,
                K.KEY_space, K.KEY_Return, K.KEY_BackSpace, K.KEY_Escape,
                K.KEY_Up, K.KEY_Down, K.KEY_Left, K.KEY_Page_Down)
        for keyval in keys:
            self.assertFalse(self.key(keyval), hex(keyval))
        self.assertEqual(self.view.commits, [])
        self.assertEqual(self.view.pre_text, ("", False))
        self.assertFalse(self.view.lookup)
        self.assertEqual(self.eng.mode, "en")

    def test_shift_enter_passes_through_in_english(self):
        self.eng.set_mode("en")
        self.key(K.KEY_Shift_L)
        self.assertFalse(self.key(K.KEY_Return, K.SHIFT_MASK))
        self.assertFalse(self.key(K.KEY_Return, K.SHIFT_MASK | K.RELEASE_MASK))
        self.key(K.KEY_Shift_L, K.RELEASE_MASK)
        self.assertEqual(self.eng.mode, "en")                 # Shift+Enter 唔會切換模式
        self.assertEqual(self.view.commits, [])

    def test_shift_symbol_passes_through_in_english(self):
        self.eng.set_mode("en")
        self.key(K.KEY_Shift_L)
        for keyval in (ord("!"), ord("<"), ord("?")):         # Shift+1 / Shift+, / Shift+/
            self.assertFalse(self.key(keyval, K.SHIFT_MASK))
            self.assertFalse(self.key(keyval, K.SHIFT_MASK | K.RELEASE_MASK))
        self.key(K.KEY_Shift_L, K.RELEASE_MASK)
        self.assertEqual(self.eng.mode, "en")
        self.assertEqual(self.view.commits, [])

    def test_shift_nav_and_enter_finish_pending_code(self):
        self.type("ha")
        self.key(K.KEY_Shift_L)
        self.assertFalse(self.key(K.KEY_Left, K.SHIFT_MASK))   # 上咗「香」先，再放行
        self.assertEqual(self.view.commits, ["香"])
        self.key(K.KEY_Shift_L, K.RELEASE_MASK)
        self.assertEqual(self.eng.mode, "zh")
        self.type("ha")
        self.key(K.KEY_Shift_L)
        self.assertFalse(self.key(K.KEY_Return, K.SHIFT_MASK))
        self.assertEqual(self.view.commits, ["香", "香"])
        self.key(K.KEY_Shift_L, K.RELEASE_MASK)
        self.assertEqual(self.eng.mode, "zh")

    def test_shift_plus_key_is_not_a_tap(self):
        self.key(K.KEY_Shift_L)
        self.key(ord("A"), K.SHIFT_MASK)
        self.key(K.KEY_Shift_L, K.RELEASE_MASK)
        self.assertEqual(self.eng.mode, "zh")

    def test_uppercase_letter_passthrough_in_chinese_mode(self):
        self.assertTrue(self.key(ord("A"), K.SHIFT_MASK))
        self.assertEqual(self.view.commits, ["A"])
        self.assertEqual(self.eng.mode, "zh")

    # ── Emoji ──
    def test_emoji_search_and_commit(self):
        self.key(K.KEY_grave)
        self.assertEqual(self.view.pre_text, ("`", True))
        self.type("banana")
        self.assertIn("🍌", self.view.cands)
        self.space()
        self.assertEqual(self.view.commits, ["🍌"])
        self.assertEqual(self.user.recent[0], "🍌")

    def test_emoji_escape_cancels(self):
        self.key(K.KEY_grave)
        self.type("ba")
        self.key(K.KEY_Escape)
        self.assertEqual(self.view.pre_text, ("", False))
        self.assertEqual(self.view.commits, [])

    def test_emoji_recent_does_not_hide_popular(self):
        # 用過一個 Emoji 之後再撳 `：最近嗰個排第一，但仲要補常用 Emoji 填滿
        self.key(K.KEY_grave)
        self.assertGreater(len(self.view.cands), 1)
        self.space()                                    # 揀第一個（預設常用 Emoji）
        used = self.view.commits[-1]
        self.assertEqual(self.user.recent, [used])
        self.key(K.KEY_grave)
        self.assertEqual(self.view.cands[0], used)
        self.assertGreater(len(self.view.cands), 1, self.view.cands)
        self.assertIn("😂", self.view.cands)

    def test_emoji_list_has_multiple_pages_and_navigation(self):
        # 預設 Emoji 唔止一頁：PageDown 翻頁、方向鍵郁游標、空白／數字揀當前頁
        self.key(K.KEY_grave)
        self.assertGreater(len(self.view.cands), self.cfg.page_size)      # 多過一頁
        self.assertTrue(self.key(K.KEY_Page_Down))
        self.assertEqual(self.view.cursor, self.cfg.page_size)
        second_page_first = self.view.cands[self.cfg.page_size]
        self.space()
        self.assertEqual(self.view.commits[-1], second_page_first)
        self.key(K.KEY_grave)
        self.assertTrue(self.key(K.KEY_Down))
        self.assertEqual(self.view.cursor, 1)
        self.assertTrue(self.key(K.KEY_Up))
        self.assertEqual(self.view.cursor, 0)
        self.assertTrue(self.key(K.KEY_Page_Down))
        page2_second = self.view.cands[self.cfg.page_size + 1]
        self.assertTrue(self.key(ord("2")))                  # 數字揀當前頁第 2 個
        self.assertEqual(self.view.commits[-1], page2_second)
        self.key(K.KEY_grave)
        self.key(K.KEY_Down)                                 # 方向鍵唔會再取消 Emoji 模式
        self.assertFalse(self.key(K.KEY_Return))             # Enter 先取消（兼放行）
        self.assertEqual(self.view.pre_text, ("", False))

    # ── 學習 ──
    def test_selection_boosts_candidate(self):
        self.type("ba")
        self.assertNotEqual(self.view.cands[0], "脂")
        self.key(ord("4"))                     # 「脂」而家排第 4
        self.assertEqual(self.view.commits, ["脂"])
        self.type("ba")
        self.assertEqual(self.view.cands[0], "脂")

    def test_auto_phrase_after_two_sequences(self):
        for _ in range(2):
            self.select("脂", "ba")
            self.type("ba")
            self.assertIn("賭", self.view.cands[:5])
            self.key(ord(str(self.view.cands.index("賭") + 1)))
            self.assertEqual(self.view.commits[-1], "賭")
            self.eng.focus_out()
            self.eng.focus_in()
        phrases = {text for _code, text, _n in self.user.user_phrases()}
        self.assertIn("脂賭", phrases)
        self.type("ba")
        self.assertIn("脂賭", self.view.cands)

    def test_learning_can_be_disabled(self):
        self.cfg.values["learning"] = False
        self.select("香", "ha")
        self.assertEqual(self.user.stats()["total"], 0)

    # ── 輸出轉換 ──
    def test_simplified_output(self):
        self.cfg.values["output"] = "simplified"
        self.select("国", "wm")                # 候選窗已經顯示轉換後嘅字
        self.assertEqual(self.view.commits, ["国"])
        self.type("wm")
        self.assertIn("国", self.view.cands[:9])              # 候選窗都顯示轉換後嘅字

    def test_hk_output(self):
        self.cfg.values["output"] = "hk"
        self.select("温", "et")                # 溫 → 温（香港字形）
        self.assertEqual(self.view.commits, ["温"])
        self.assertEqual(self.eng.converter.convert("什麼", "hk"), "甚麼")

    # ── 其他 ──
    def test_ctrl_combo_commits_and_passes_through(self):
        self.type("ha")
        self.assertFalse(self.key(ord("a"), K.CONTROL_MASK))
        self.assertEqual(self.view.commits, ["香"])

    def test_focus_out_commits_and_clears(self):
        self.type("eu")
        self.eng.focus_out()
        self.assertEqual(self.view.commits, ["港"])
        self.assertEqual(self.view.pre_text, ("", False))
        self.assertEqual(self.eng.ctx, "")

    def test_seed_context_from_surrounding_text(self):
        self.eng.seed_context("我喺今日")
        self.assertEqual(self.eng.ctx, "喺今日")            # 最多攞最後三個字
        self.eng.seed_context("你好，")
        self.assertEqual(self.eng.ctx, "")

    def test_paging(self):
        self.type("ru")
        self.assertGreater(len(self.eng.cands), 20)
        self.assertTrue(self.eng.page_down())
        self.assertEqual(self.view.cursor, 9)
        tenth = self.eng.cands[9].text
        self.key(ord("1"))
        self.assertEqual(self.view.commits, [tenth])

    def test_config_hot_reload(self):
        import json
        with open(self.cfg.path, "w", encoding="utf-8") as f:
            json.dump({"output": "simplified", "page_size": 5}, f)
        self.type("wm")
        self.assertIn("国", self.view.cands[:9])
        self.assertEqual(self.cfg.page_size, 5)

    def test_property_activation_changes_mode(self):
        self.eng.set_mode("en")
        self.assertEqual(self.eng.mode, "en")
        self.assertEqual(self.view.modes[-1], "en")


if __name__ == "__main__":
    unittest.main()
