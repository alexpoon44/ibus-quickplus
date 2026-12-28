# -*- coding: utf-8 -*-
"""輸入法核心（pure Python，唔依賴 IBus）。

Engine 收到 keyval / state 之後做嘢，再透過 View 介面通知外面：
要 commit 乜、preedit 顯示乜、候選窗顯示乜、輔助文字顯示乜。
IBus 接駁層（ibus_engine.py）同單元測試都只係實作 View。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import keys as K
from .config import Config
from .convert import Converter
from .db import DataDB, UserDB
from .ranking import (CTX_WEIGHT, EXACT_BONUS, FUZZY_BONUS, MAX_CTX, PREDICT_LIMIT,
                      SWAP_BONUS, CtxInfo, fuzzy_alternatives, score)

_CJK = re.compile("[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002ffff]")
# 會打斷上文嘅字元（標點、空白）
BREAK_CHARS = set(" \t\n\r，。！？；：、,.!?;:…—～·／/\\|~-^_+=@#$%&*()[]{}<>\"'《》〈〉「」『』“”‘’【】〔〕〖〗")
OPEN_QUOTES = {"「": "」", "『": "』", "“": "”", "‘": "’"}
CLOSE_QUOTES = set(OPEN_QUOTES.values())
QUOTE_KEYS = {'"': ("「", "」"), "'": ("『", "』")}
# 冇打關鍵字時顯示嘅預設 Emoji
POPULAR_EMOJI = ["😂", "❤️", "😍", "😭", "🔥", "😊", "🙏", "👍", "🥺", "😅",
                 "💕", "🙂", "🎉", "😘", "💯", "😁", "🥰", "💖", "✨", "😀"]


@dataclass
class Cand:
    text: str
    score: float
    kind: int = 0        # 0=單字 1=詞語 2=標點
    code: str = ""


class Engine:
    def __init__(self, data: DataDB, user: UserDB, cfg: Config, view) -> None:
        self.data = data
        self.user = user
        self.cfg = cfg
        self.view = view
        self.converter = Converter(data)
        self.punct_keys = data.punct_keys()
        self.smart_punct = data.smart_punct() | set(QUOTE_KEYS)
        self.mode = "zh"
        self.ctx = ""              # 已上屏文字嘅尾部（最多 MAX_CTX 個字）
        self.last_commit = ""
        self.last_out = ""         # 實際送去 app 嘅字串（可能已經轉換）
        self.last_kind = -1
        self.open_quote: str | None = None
        self.punct_cycle: tuple[str, int] | None = None
        self._shift_down = False
        self._shift_used = False
        self._handled: set[int] = set()
        self.surrounding_ok = True     # app 支唔支援刪除游標前文字（IBus 接駁層會更新）
        self._clear_composition()

    # ── 生命週期 ────────────────────────────────────────────────────────
    def _clear_composition(self) -> None:
        self.code = ""
        self.cands: list[Cand] = []
        self.cursor = 0
        self._cursor_moved = False
        self.preds: list[Cand] = []
        self.emoji_kw: str | None = None
        self.emoji_cands: list[str] = []
        self.en_pre = ""
        self.en_cands: list[str] = []

    def _reset_all(self) -> None:
        self._clear_composition()
        self.ctx = ""
        self.last_commit = ""
        self.last_out = ""
        self.last_kind = -1
        self.open_quote = None
        self.punct_cycle = None
        self._shift_down = False
        self._shift_used = False
        self._handled.clear()

    def focus_in(self) -> None:
        self._reset_all()
        self.view.mode(self.mode)
        self._refresh()

    def focus_out(self) -> None:
        self._finish_pending()
        self._reset_all()
        self.user.flush()
        self._refresh()

    def reset(self) -> None:
        self._finish_pending()
        self._clear_composition()
        self._shift_down = False
        self._handled.clear()
        self._refresh()

    def seed_context(self, text_before: str) -> None:
        """用游標前面嘅文字做上文（focus-in 時由 surrounding text 提供）。"""
        if self.mode != "zh" or self.code or self.emoji_kw is not None or self.last_commit:
            return
        tail = ""
        for ch in reversed(text_before):
            if ch in BREAK_CHARS or not _CJK.match(ch):
                break
            tail = ch + tail
            if len(tail) >= MAX_CTX:
                break
        self.ctx = tail

    def flush(self) -> None:
        self.user.flush()

    # ── 模式切換 ────────────────────────────────────────────────────────
    def toggle_mode(self) -> None:
        if self.mode == "zh":
            self._finish_pending()
            self.mode = "en"
        else:
            self._commit_en_pre()
            self.mode = "zh"
        self._clear_composition()
        self.view.mode(self.mode)
        self._refresh()

    def set_mode(self, mode: str) -> None:
        if mode in ("zh", "en") and mode != self.mode:
            self.toggle_mode()

    # ── 鍵盤事件 ────────────────────────────────────────────────────────
    def key_event(self, keyval: int, state: int) -> bool:
        """回傳 True = 呢個鍵由輸入法食咗；False = 放行俾 app。"""
        self.cfg.reload()
        release = bool(state & K.RELEASE_MASK)
        if keyval in (K.KEY_Shift_L, K.KEY_Shift_R):
            if not self.cfg.shift_toggle:
                return False
            if not release:
                self._shift_down = True
                self._shift_used = False
            else:
                if self._shift_down and not self._shift_used:
                    self.toggle_mode()
                self._shift_down = False
            # 唔食 Shift 嘅按下／放開：唔少 app 要親眼見到 Shift 先做到
            # Shift+Enter、Shift+符號呢類組合鍵（食咗嘅話佢哋會當 Shift 無撳過）。
            # 單撳 Shift 依然切換中／英（放開嗰陣先決定）。
            return False
        if self._shift_down:
            self._shift_used = True
        if release:
            if keyval in self._handled:
                self._handled.discard(keyval)
                return True
            return False
        if keyval in K.MODIFIER_KEYS:
            return False
        # 新一次按下：之前嗰次嘅記錄唔算數（如果 app 無送過嗰次嘅放開事件，
        # 唔可以因為咁就食咗之後嘅放開）
        self._handled.discard(keyval)
        handled = self._key_en(keyval, state) if self.mode == "en" else self._key_zh(keyval, state)
        if handled:
            self._handled.add(keyval)
        return handled

    # ── 中文模式 ────────────────────────────────────────────────────────
    def _key_zh(self, keyval: int, state: int) -> bool:
        ch = K.printable(keyval)
        if state & K.CTRL_MASK_ALL:
            self._finish_pending()
            self._dismiss_predictions()
            self._refresh()
            return False
        if self.emoji_kw is not None:
            return self._key_emoji(keyval, ch)

        shifted = bool(state & K.SHIFT_MASK)
        if shifted and keyval in K.NAV_KEYS:
            # Shift+方向鍵／翻頁／Home／End 係用嚟揀文字，唔好搶嚟郁候選窗
            self._finish_pending()
            self.preds = []
            self._refresh()
            return False

        if "a" <= ch <= "z":
            self.preds = []
            self._type_code(ch)
            return True
        if "A" <= ch <= "Z":
            # Shift+字母／CapsLock：直接出英文大楷
            self._finish_pending()
            self.preds = []
            self._commit_raw(ch)
            return True
        if ch.isdigit():
            if self._select_by_digit(int(ch)):
                return True
            if not self.code and not self.preds:
                return False                    # 冇嘢可揀：數字照出
            self.view.beep()
            return True
        if ch in self.punct_keys:
            return self._key_punct(ch)

        if keyval == K.KEY_space:
            if self.code:
                idx = self.cursor if self._cursor_moved else 0
                if not self._select(idx):
                    raw = self.code
                    self._clear_composition()
                    self._commit_raw(raw)
                return True
            self.preds = []
            return False
        if keyval == K.KEY_BackSpace:
            if self.code:
                self.code = self.code[:-1]
                self._update_candidates()
                self._refresh()
                return True
            self.preds = []
            return False
        if keyval in (K.KEY_Return, K.KEY_KP_Enter):
            if not shifted and self.code:
                raw = self.code
                self._clear_composition()
                self._commit_raw(raw)           # 原碼上屏（例如打英文）
                return True
            if shifted:
                self._finish_pending()          # Shift+Enter：上咗打緊嘅嘢先，再放行俾 app
            self.preds = []
            self.ctx = ""
            self.open_quote = None
            self._refresh()
            return False
        if keyval == K.KEY_Escape:
            if self.code or self.preds:
                self._clear_composition()
                self._refresh()
                return True
            return False
        if keyval == K.KEY_grave:
            return self._key_grave()
        if keyval in (K.KEY_Page_Up, K.KEY_KP_Page_Up):
            return self.page_up()
        if keyval in (K.KEY_Page_Down, K.KEY_KP_Page_Down):
            return self.page_down()
        if keyval in (K.KEY_Up, K.KEY_Down, K.KEY_Left, K.KEY_Right):
            if self._list():
                if keyval in (K.KEY_Up, K.KEY_Left):
                    self.cursor_up()
                else:
                    self.cursor_down()
                return True
            self.preds = []
            return False
        # 其他鍵（Tab、Home、End、Delete、功能鍵…）：有嘢打緊就上咗先，再放行
        self._finish_pending()
        self.preds = []
        self._refresh()
        return False

    def _type_code(self, ch: str) -> None:
        code = self.code
        if not code:
            self.code = ch
        elif code in self.punct_keys:
            # 標點碼後面唔可以再接字母：先上咗標點
            self._commit_top_or_raw()
            self.code = ch
        elif len(code) < 2:
            self.code = code + ch
        else:
            # 第三個鍵：自動上第一個候選，再開新碼（速成經典打法）
            if self.cands:
                self._select(0)
                self.code = ch
            else:
                self.view.beep()
                return
        self.punct_cycle = None
        self._update_candidates()
        self._refresh()

    def _key_grave(self) -> bool:
        if self.code:
            if not self.cfg.wildcard:
                return True
            if len(self.code) < 2:
                self.code += "`"
            else:
                # 已有兩碼：當第三鍵自動上字，` 變成頭碼嘅萬能鍵
                if self.cands:
                    self._select(0)
                self.code = "`"
            self._update_candidates()
            self._refresh()
            return True
        if not self.cfg.emoji:
            return False
        self.preds = []
        self.emoji_kw = ""
        self._update_emoji()
        self._refresh()
        return True

    def _key_punct(self, ch: str) -> bool:
        if self.code:
            self._commit_top_or_raw()          # 有碼打緊：先上字
        self.preds = []
        cands = self.data.punct_candidates(ch)
        if not cands:
            return False
        texts = [t for t, _ in cands]
        smart = (self.cfg.punct_mode == "smart" and ch in self.smart_punct
                 and self.surrounding_ok)      # 唔支援刪除游標前文字嘅 app：唔好連按替換
        if not smart:
            # 傳統：標點當係一個碼，顯示候選
            self.code = ch
            self.cands = [Cand(t, float(b), 2, ch) for t, b in cands]
            self.cursor = 0
            self._cursor_moved = False
            self._refresh()
            return True
        if ch in QUOTE_KEYS:
            open_q, close_q = QUOTE_KEYS[ch]
            if self.open_quote == open_q:
                text, self.open_quote = close_q, None
            else:
                text, self.open_quote = open_q, open_q
            self._commit_text(text, 2)
            self._refresh()
            return True
        idx = 0
        if (self.punct_cycle and self.punct_cycle[0] == ch and self.last_kind == 2
                and self.last_commit == texts[self.punct_cycle[1]]):
            idx = (self.punct_cycle[1] + 1) % len(texts)      # 連按同一鍵：換下一個
            self.view.delete_surrounding(len(self.last_out))
        text = texts[idx]
        self._commit_text(text, 2)
        self.punct_cycle = (ch, idx)
        return True

    def _key_emoji(self, keyval: int, ch: str) -> bool:
        if keyval == K.KEY_Escape:
            self.emoji_kw = None
            self.emoji_cands = []
            self._refresh()
            return True
        if keyval == K.KEY_BackSpace:
            if self.emoji_kw:
                self.emoji_kw = self.emoji_kw[:-1]
            else:
                self.emoji_kw = None
            self._update_emoji()
            self._refresh()
            return True
        if keyval == K.KEY_space or (ch.isdigit() and int(ch) >= 1):
            # 空白鍵揀游標處嘅 Emoji，數字鍵揀第 N 個
            if self.emoji_cands:
                idx = self.cursor if keyval == K.KEY_space else int(ch) - 1
                if 0 <= idx < len(self.emoji_cands):
                    self._commit_emoji(self.emoji_cands[idx])
                    return True
            self.view.beep()
            return True
        if ch and (ch.isalnum() or ch in "'-+_"):
            self.emoji_kw = (self.emoji_kw + ch)[:24]
            self._update_emoji()
            self._refresh()
            return True
        if keyval in (K.KEY_Return, K.KEY_KP_Enter):
            self.emoji_kw = None
            self.emoji_cands = []
            self._refresh()
            self.ctx = ""
            return False
        # 其他鍵：取消 Emoji 模式，照常處理
        self.emoji_kw = None
        self.emoji_cands = []
        return self._key_zh(keyval, state=0)

    # ── 英文模式 ────────────────────────────────────────────────────────
    def _key_en(self, keyval: int, state: int) -> bool:
        ch = K.printable(keyval)
        if state & K.CTRL_MASK_ALL:
            self._commit_en_pre()
            self._refresh()
            return False
        shifted = bool(state & K.SHIFT_MASK)
        # 字母入 preedit；單引號只有喺字中間（don't、dogs'）先入 preedit，
        # 唔係就當普通符號放行
        if ch and (ch.isalpha() or (ch == "'" and self.en_pre and self.en_pre[-1].isalpha())):
            self.en_pre = (self.en_pre + ch)[:40]
            self._update_en()
            self._refresh()
            return True
        if keyval == K.KEY_BackSpace:
            if self.en_pre:
                self.en_pre = self.en_pre[:-1]
                self._update_en()
                self._refresh()
                return True
            return False
        if keyval == K.KEY_Escape:
            if self.en_pre:
                self.en_pre = ""
                self.en_cands = []
                self._refresh()
                return True
            return False
        # 揸住 Shift 嘅方向鍵／翻頁／Enter 係 app 嘅組合鍵（揀文字、換行…）：唔搶
        if not shifted and keyval in (K.KEY_Page_Up, K.KEY_KP_Page_Up):
            return self.page_up()
        if not shifted and keyval in (K.KEY_Page_Down, K.KEY_KP_Page_Down):
            return self.page_down()
        if not shifted and keyval in (K.KEY_Up, K.KEY_Down) and self.en_cands:
            # ↑/↓ 揀補全
            if keyval == K.KEY_Up:
                self.cursor_up()
            else:
                self.cursor_down()
            return True
        if (not shifted and keyval in (K.KEY_Return, K.KEY_KP_Enter)
                and self.en_cands and self._cursor_moved):
            # 用 ↑/↓ 揀咗補全之後，Enter 上屏
            self._commit_en_word(self.en_cands[self.cursor])
            return True
        # 空白、Enter、數字、標點、其他鍵：上咗 preedit 先，再放行（唔會食咗任何符號）
        if self.en_pre:
            self._commit_en_pre()
        self._refresh()
        if keyval in (K.KEY_Return, K.KEY_KP_Enter):
            self.ctx = ""
            self.open_quote = None
        return False

    def _dismiss_predictions(self) -> None:
        """收埋聯想窗（任何其他鍵都會叫走佢）。"""
        self.preds = []

    # ── 上屏 ────────────────────────────────────────────────────────────
    def _disp(self, text: str, kind: int) -> str:
        return text if kind == 2 else self.converter.convert(text, self.cfg.output)

    def _commit_text(self, text: str, kind: int) -> None:
        out = self._disp(text, kind)
        self.view.commit(out)
        ctx_before = self.ctx
        self.last_commit, self.last_out, self.last_kind = text, out, kind
        self.punct_cycle = None
        if kind in (0, 1):
            if self.cfg.learning:
                self.user.learn(text, ctx_before, self.data)
            self._advance_ctx(text)
        else:
            if text in OPEN_QUOTES:
                self.open_quote = text
            elif text in CLOSE_QUOTES:
                self.open_quote = None
            self._advance_ctx(text)
        self._after_commit()

    def _commit_raw(self, text: str) -> None:
        self.view.commit(text)
        self.last_commit, self.last_out, self.last_kind = text, text, -1
        self.punct_cycle = None
        self.ctx = ""
        self._after_commit()

    def _commit_emoji(self, emoji: str) -> None:
        self.view.commit(emoji)
        self.user.add_recent_emoji(emoji)
        self.emoji_kw = None
        self.emoji_cands = []
        self.last_commit, self.last_out, self.last_kind = emoji, emoji, -1
        self.ctx = ""
        self._after_commit()

    def _commit_en_pre(self) -> None:
        if not self.en_pre:
            return
        word = self.en_pre
        self.en_pre = ""
        self.en_cands = []
        self.view.commit(word)
        if self.cfg.learning:
            self.user.learn_english(word)
        self.last_commit, self.last_out, self.last_kind = word, word, -1
        self.ctx = ""

    def _commit_en_word(self, word: str) -> None:
        self.en_pre = ""
        self.en_cands = []
        self.view.commit(word)
        if self.cfg.learning:
            self.user.learn_english(word)
        self.last_commit, self.last_out, self.last_kind = word, word, -1
        self.ctx = ""
        self._refresh()

    def _advance_ctx(self, text: str) -> None:
        if not text or any(c in BREAK_CHARS for c in text):
            self.ctx = ""
        else:
            self.ctx = (self.ctx + text)[-MAX_CTX:]

    def _after_commit(self) -> None:
        if (self.cfg.prediction and self.mode == "zh" and not self.code
                and self.emoji_kw is None and self.ctx):
            self.preds = []
            self._refresh()
            self.view.schedule(self.cfg.prediction_delay_ms)
        else:
            self._refresh()

    def _finish_pending(self) -> None:
        if self.mode == "en":
            self._commit_en_pre()
        elif self.emoji_kw is not None:
            self.emoji_kw = None
            self.emoji_cands = []
        elif self.code:
            self._commit_top_or_raw()

    def _commit_top_or_raw(self) -> None:
        if self.cands:
            self._select(0)
        elif self.code:
            raw = self.code
            self._clear_composition()
            self._commit_raw(raw)

    def _select(self, idx: int) -> bool:
        if not (0 <= idx < len(self.cands)):
            return False
        cand = self.cands[idx]
        self._clear_composition()
        self._commit_text(cand.text, cand.kind)
        return True

    def _select_by_digit(self, n: int) -> bool:
        items = self._list()
        if n < 1 or not items:
            return False
        ps = self.cfg.page_size
        idx = (self.cursor // ps) * ps + n - 1
        if idx >= len(items):
            return False
        return self._select_index(idx)

    def _select_index(self, idx: int) -> bool:
        if self.mode == "en":
            if 0 <= idx < len(self.en_cands):
                self._commit_en_word(self.en_cands[idx])
                return True
        elif self.emoji_kw is not None:
            if 0 <= idx < len(self.emoji_cands):
                self._commit_emoji(self.emoji_cands[idx])
                return True
        elif self.code:
            return self._select(idx)
        elif 0 <= idx < len(self.preds):
            cand = self.preds[idx]
            self.preds = []
            self._commit_text(cand.text, 1 if len(cand.text) > 1 else 0)
            return True
        return False

    # ── 候選／聯想／補全 ────────────────────────────────────────────────
    def _ctx_info(self) -> CtxInfo:
        """上文嘅聯想統計：系統 n-gram 同用家字對，逐層加權再正規化。"""
        info = CtxInfo()
        ctx = self.ctx
        if not ctx:
            return info
        sys_levels: list[tuple[float, dict[str, float]]] = []
        user_levels: list[tuple[float, dict[str, int], int]] = []
        for k in range(1, min(len(ctx), MAX_CTX) + 1):
            sub = ctx[-k:]
            rows = self.data.predict(sub, PREDICT_LIMIT)
            if rows:
                sys_levels.append((CTX_WEIGHT[k], {t: ppm / 1e6 for t, ppm in rows}))
            urows = self.user.bigram_top(sub, PREDICT_LIMIT)
            if urows:
                user_levels.append((CTX_WEIGHT[k], dict(urows), max(self.user.bigram_total(sub), 1)))
        if sys_levels:
            wsum = sum(w for w, _ in sys_levels)
            for w, table in sys_levels:
                share = w / wsum
                for text, p in table.items():
                    p *= share
                    info.exact[text] = info.exact.get(text, 0.0) + p
                    info.first[text[0]] = info.first.get(text[0], 0.0) + p
            info.has = True
        if user_levels:
            wsum = sum(w for w, _, _ in user_levels)
            for w, table, total in user_levels:
                share = w / wsum
                info.user_total += share * total
                for text, n in table.items():
                    p = share * n / total
                    info.user[text] = info.user.get(text, 0.0) + p
                    info.user_first[text[0]] = info.user_first.get(text[0], 0.0) + p
            info.has = True
        return info

    def _update_candidates(self) -> None:
        code = self.code
        self.cands = []
        self.cursor = 0
        self._cursor_moved = False
        if not code:
            return
        if code in self.punct_keys:
            self.cands = [Cand(t, float(b), 2, code) for t, b in self.data.punct_candidates(code)]
            return
        classic = self.cfg.sort == "classic"
        ctx = self._ctx_info()
        rows: list[tuple[str, int, int, int, float, int]] = []   # text, base, freq, kind, bonus, user_count
        seen: dict[str, int] = {}

        def add(text: str, base: int, freq: int, kind: int, bonus: float,
                ucount: int | None = None) -> None:
            uc = self.user.uni.get(text, 0) if ucount is None else max(ucount, self.user.uni.get(text, 0))
            idx = seen.get(text)
            if idx is None:
                seen[text] = len(rows)
                rows.append((text, base, freq, kind, bonus, uc))
            else:
                old = rows[idx]
                rows[idx] = old[:5] + (max(old[5], uc),)

        if "`" in code:
            for _c, text, base, freq, kind in self.data.entries_wildcard(code):
                add(text, base, freq, kind, 0.0)
        else:
            n_exact = 0
            for c, text, base, freq, kind in self.data.entries_prefix(code):
                exact = c == code
                n_exact += exact
                add(text, base, freq, kind, EXACT_BONUS if exact else 0.0)
            if len(code) == 2 and n_exact == 0 and self.cfg.fuzzy:
                for alt, how in fuzzy_alternatives(code):
                    bonus = SWAP_BONUS if how == "swap" else FUZZY_BONUS
                    for _c, text, base, freq, kind in self.data.entries_exact(alt):
                        add(text, base, freq, kind, bonus)
        for c, text, n in self.user.phrases_prefix(code):
            add(text, 500, 0, 1, EXACT_BONUS if c == code else 0.0, n)
        if not classic and ctx.has:
            # 聯想詞如果字表冇收錄，但個碼啱，就補做候選
            for text in sorted(ctx.exact, key=ctx.exact.get, reverse=True)[:24]:
                c = self.data.code_of(text)
                if c and c.startswith(code):
                    add(text, 500, 1000, 1 if len(text) > 1 else 0, 0.0)

        total = self.user.uni_total
        scored = []
        for text, base, freq, kind, bonus, ucount in rows:
            if classic:
                # 傳統：跟字表次序；詞語排喺所有單字後面
                s = base - (2000 if kind == 1 else 0) + (1000 if bonus >= EXACT_BONUS else 0)
            else:
                s = score(text, freq, kind, bonus, ctx, ucount, total)
            scored.append(Cand(text, s, kind, code))
        scored.sort(key=lambda c: (-c.score, c.text))
        self.cands = scored[: self.cfg.max_candidates]

    def _compute_predictions(self) -> list[Cand]:
        ctx = self._ctx_info()
        if not ctx.has:
            return []
        total = self.user.uni_total
        out = []
        for text in set(ctx.exact) | set(ctx.user):
            if not text or any(c in BREAK_CHARS for c in text):
                continue
            freq = self.data.freq_of(text)
            s = score(text, freq, 0, 0.0, ctx, self.user.uni.get(text, 0), total)
            out.append(Cand(text, s, 1 if len(text) > 1 else 0))
        out.sort(key=lambda c: (-c.score, c.text))
        return out[: self.cfg.page_size * 2]

    def on_timer(self) -> None:
        """聯想延遲計時器到咗：冇嘢打緊就彈出聯想。"""
        if self.mode != "zh" or self.code or self.emoji_kw is not None or not self.ctx:
            return
        self.preds = self._compute_predictions()
        self.cursor = 0
        self._cursor_moved = False
        self._refresh()

    def _update_en(self) -> None:
        pre = self.en_pre
        self.en_cands = []
        self.cursor = 0
        self._cursor_moved = False
        if not self.cfg.english_completion or len(pre) < 2:
            return
        low = pre.lower()
        merged: dict[str, int] = {w: f for w, f in self.data.english(low, 12)}
        for word, n in self.user.english_prefix(low):
            merged[word] = merged.get(word, 0) + n * 30_000_000     # 用家打過嘅詞行先
        if not merged:
            return
        if pre.isupper() and len(pre) > 1:
            cased = lambda w: w.upper()
        elif pre[0].isupper():
            cased = lambda w: w[:1].upper() + w[1:]
        else:
            cased = lambda w: w
        ranked = sorted(merged.items(), key=lambda kv: (-kv[1], kv[0]))[: self.cfg.page_size * 2]
        self.en_cands = [cased(w) for w, _ in ranked]

    def _update_emoji(self) -> None:
        kw = (self.emoji_kw or "").strip().lower()
        self.cursor = 0
        self._cursor_moved = False
        if not kw:
            self.emoji_cands = (self.user.recent or POPULAR_EMOJI)[: self.cfg.page_size]
            return
        best: dict[str, int] = {}
        for group in (self.data.emoji_prefix(kw, 24), self.data.emoji_substring(kw, 24)):
            for emoji, weight in group:
                if emoji not in best:
                    best[emoji] = weight
        self.emoji_cands = list(best)[: self.cfg.page_size * 2]

    # ── 候選窗操作 ──────────────────────────────────────────────────────
    def _list(self) -> list:
        if self.mode == "en":
            return self.en_cands
        if self.emoji_kw is not None:
            return self.emoji_cands
        if self.code:
            return self.cands
        return self.preds

    def page_up(self) -> bool:
        items = self._list()
        if not items:
            return False
        ps = self.cfg.page_size
        page = self.cursor // ps
        if page > 0:
            self.cursor = (page - 1) * ps
            self._cursor_moved = True
        self._refresh()
        return True

    def page_down(self) -> bool:
        items = self._list()
        if not items:
            return False
        ps = self.cfg.page_size
        last = (len(items) - 1) // ps
        page = self.cursor // ps
        if page < last:
            self.cursor = (page + 1) * ps
            self._cursor_moved = True
        self._refresh()
        return True

    def cursor_up(self) -> bool:
        items = self._list()
        if not items:
            return False
        self.cursor = (self.cursor - 1) % len(items)
        self._cursor_moved = True
        self._refresh()
        return True

    def cursor_down(self) -> bool:
        items = self._list()
        if not items:
            return False
        self.cursor = (self.cursor + 1) % len(items)
        self._cursor_moved = True
        self._refresh()
        return True

    def candidate_clicked(self, index: int) -> None:
        self._select_index(index)

    # ── 畫面 ────────────────────────────────────────────────────────────
    def _refresh(self) -> None:
        v = self.view
        if self.mode == "en":
            v.preedit(self.en_pre, len(self.en_pre), bool(self.en_pre))
            v.candidates(self.en_cands, self.cursor, bool(self.en_cands))
        elif self.emoji_kw is not None:
            pre = "`" + self.emoji_kw
            v.preedit(pre, len(pre), True)
            v.candidates(self.emoji_cands, self.cursor, bool(self.emoji_cands))
        elif self.code:
            shown = self.code.replace("`", "*")
            v.preedit(shown, len(shown), True)
            v.candidates([self._disp(c.text, c.kind) for c in self.cands], self.cursor, bool(self.cands))
        else:
            v.preedit("", 0, False)
            v.candidates([self._disp(c.text, c.kind) for c in self.preds], self.cursor, bool(self.preds))

