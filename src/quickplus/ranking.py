# -*- coding: utf-8 -*-
"""候選排序模型。

用簡單嘅機率模型：候選 t 嘅分數 = log( λ·P(t|上文) + (1-λ)·P(t) ) + 各種加分。

* P(t)        單字／詞語喺語料入面嘅頻率（data.db 嘅 freq，單位係 1e-9），
              再同用家自己嘅使用次數做平滑（學習得越多，個人習慣越準）。
* P(t|上文)   由粵語 n-gram 聯想詞庫估計；用家打過嘅上下文字對亦都計入。
* 加分        碼完全命中 > 相近字根（容錯）> 調轉次序 > 得個頭碼；
              詞語打個折（避免自動上字時搶咗單字嘅位）。

全部都係 pure function，冇 I/O，方便測試。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

LAMBDA = 0.70                 # 上文條件機率嘅比重
M_UNI = 100.0                 # 用家單字頻率嘅先驗強度（平滑參數）
M_BI = 4.0                    # 用家上下文字對嘅先驗強度
MAX_CTX = 3                   # 上文最多睇幾多個字
# 上文越長越可信：各層（上文 1／2／3 字）嘅比重，按有資料嘅層次正規化
CTX_WEIGHT = {1: 0.05, 2: 0.25, 3: 0.70}
PHRASE_PENALTY = math.log(4.0)          # 詞語相對單字嘅折扣
EXACT_BONUS = math.log(3.0)             # 碼完全命中
FUZZY_BONUS = math.log(2.0)             # 相近字根（容錯）
SWAP_BONUS = math.log(1.5)              # 兩碼調轉
PREDICT_LIMIT = 16                      # 每層上文攞幾多個聯想

# 易混淆字根（頭碼）：形狀相近但唔同鍵。對稱嘅，寫一邊就得。
_CONFUSION_PAIRS = [
    ("a", "b"), ("a", "r"), ("a", "w"),   # 日／目／口／田
    ("b", "r"),
    ("r", "w"),
    ("d", "h"), ("d", "j"), ("d", "k"),   # 木／禾／十／大
    ("h", "o"), ("h", "t"), ("h", "s"),   # 竹／八人／廿／戶
    ("j", "g"),                            # 十／土
    ("n", "s"), ("n", "e"),                # 弓／尸、 小／水
]


def _build_confusion() -> dict[str, tuple[str, ...]]:
    out: dict[str, set[str]] = {}
    for x, y in _CONFUSION_PAIRS:
        out.setdefault(x, set()).add(y)
        out.setdefault(y, set()).add(x)
    return {k: tuple(sorted(v)) for k, v in out.items()}


CONFUSION = _build_confusion()


def fuzzy_alternatives(code: str, conf: dict[str, tuple[str, ...]] = CONFUSION):
    """兩碼搵唔到字時嘅替代碼：[(替代碼, 'swap'|'similar')]。"""
    if len(code) != 2:
        return []
    x, y = code[0], code[1]
    out: list[tuple[str, str]] = []
    seen = {code}
    if y + x != code:
        out.append((y + x, "swap"))
        seen.add(y + x)
    for x2 in conf.get(x, ()):
        alt = x2 + y
        if alt not in seen:
            out.append((alt, "similar"))
            seen.add(alt)
    for y2 in conf.get(y, ()):
        alt = x + y2
        if alt not in seen:
            out.append((alt, "similar"))
            seen.add(alt)
    for x2 in conf.get(x, ()):
        for y2 in conf.get(y, ()):
            alt = x2 + y2
            if alt not in seen:
                out.append((alt, "similar"))
                seen.add(alt)
    return out


@dataclass
class CtxInfo:
    """上文（已上屏文字嘅尾部）嘅聯想統計。"""

    has: bool = False
    exact: dict[str, float] = field(default_factory=dict)       # 下文 → P(下文|上文)
    first: dict[str, float] = field(default_factory=dict)       # 首字 → ΣP
    user: dict[str, float] = field(default_factory=dict)        # 下文 → 用家 P(下文|上文)
    user_first: dict[str, float] = field(default_factory=dict)  # 首字 → 用家 ΣP
    user_total: float = 0.0                                     # 用家喺呢個上文嘅有效樣本數


def unigram(freq: int, user_count: float, user_total: float) -> float:
    """P(t)：語料頻率同用家次數嘅平滑。freq 單位 1e-9，最少當 1（避免 log 0）。"""
    p = max(freq, 1) / 1e9
    return (user_count + M_UNI * p) / (user_total + M_UNI)


def conditional(text: str, ctx: CtxInfo) -> float:
    """P(t|上文)：系統聯想同用家上下文字對嘅平滑。"""
    if len(text) == 1:
        pc_sys = ctx.first.get(text, 0.0)
        pc_user = ctx.user_first.get(text, 0.0)
    else:
        pc_sys = ctx.exact.get(text, 0.0)
        pc_user = ctx.user.get(text, 0.0)
    return (M_BI * pc_sys + ctx.user_total * pc_user) / (M_BI + ctx.user_total)


def score(text: str, freq: int, kind: int, bonus: float, ctx: CtxInfo,
          user_count: float, user_total: float) -> float:
    """候選分數（越大越前）。"""
    u = unigram(freq, user_count, user_total)
    if ctx.has:
        s = math.log(LAMBDA * conditional(text, ctx) + (1.0 - LAMBDA) * u)
    else:
        s = math.log(u)
    if kind == 1:
        s -= PHRASE_PENALTY
    return s + bonus
