#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""將 data/upstream/ 嘅字庫砌成 build/data.db（SQLite）。

輸入（全部放喺 data/upstream/，授權見 debian/copyright）：
  ibus-table-chinese/quick-classic.db   古典速成字表（GPL-3.0）
  rime-cantonese/essay-cantonese.txt    粵語詞頻（CC-BY-4.0）
  rime-cantonese/derived/predict.tsv    粵語聯想詞庫（CC-BY-4.0，由 import_rime_predict.py 匯出）
  frequency-words/zh_tw_50k.txt         書面語詞頻（CC-BY-SA-4.0）
  frequency-words/en_50k.txt            英文詞頻（CC-BY-SA-4.0）
  opencc/*.txt                          繁簡／香港字形（Apache-2.0；繁→簡用 TSCharacters／TSPhrases）
  rime-cantonese/opencc/HKVariantsFull.txt  香港字形（CC-BY-4.0）
  cldr/*.xml                            Emoji 註解（Unicode-3.0）

輸出表：
  entry(code, text, base, freq, kind)   速成碼 → 候選（kind 0=單字 1=詞語 2=標點）
  predict(ctx, ppm, text)               上文 → 下文（ppm = 百萬分之一嘅條件機率）
  english(word, freq)                   英文補全
  emoji(keyword, weight, emoji)         Emoji 搜尋
  conv(kind, src, dst)                  kind: t2s（繁→簡）、hk（→香港字形）
  meta(key, value)

用法：python3 tools/build_data.py [--out build/data.db]
"""
from __future__ import annotations

import collections
import datetime
import os
import re
import sqlite3
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UP = os.path.join(ROOT, "data", "upstream")
DEFAULT_OUT = os.path.join(ROOT, "build", "data.db")

# ── 參數 ────────────────────────────────────────────────────────────────
ZHTW_WEIGHT = 0.15        # 書面語詞頻相對粵語詞頻嘅比重
PHRASE_MIN_PMW = 0.30     # 詞語最低詞頻（per million），低過就唔入表
PHRASE_PER_CODE = 60      # 每個兩碼最多保留幾多個詞語
PHRASE_MAX_LEN = 8
PREDICT_MAX_CTX = 4       # 上文最長幾多字
PREDICT_MAX_TEXT = 6      # 下文最長幾多字
PREDICT_KEEP = {1: 16, 2: 12, 3: 8, 4: 6}   # 每個上文保留幾多個下文
FREQ_FLOOR_PMW = 0.02     # 語料冇出現嘅字，按字表排名畀一個極細嘅詞頻
ENGLISH_MAX = 50000
CONV_MAX_LEN = 8            # 轉換詞語最長幾多字（候選文字唔會長過呢個）
# 最常用嘅 Emoji（由常用到少用）：同一個關鍵字入面排前啲
POPULAR_EMOJI = list("😂❤️😍😭🔥😊🙏👍🥺😅💕🙂🎉😘💯😁🥰💖✨😀😔😢🤗🤔😎😩😜🥳🫶🤭😮😤😳🥹😴🤯😇🫡🤝👀💪🙌👏🤩😏🤓🫠")

CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002ffff]")
EN_WORD = re.compile(r"^[a-z][a-z']{0,24}$")

# 標點表：key → 候選（排頭嗰個係「智慧標點」直接上屏嘅首選）。
# quick-classic 本身嘅標點排序有啲唔啱香港用法（例如 " 排咗半形喺頭），所以喺呢度寫死。
PUNCT = {
    '"': "「」“”\"",
    "'": "『』‘’'",
    ",": "，、《〈,",
    ".": "。…·．.》〉",
    "?": "？！?",
    "!": "！？!",
    ":": "：:；",
    ";": "；:：",
    "/": "／/÷",
    "<": "《〈＜",
    ">": "》〉＞",
    "[": "「〔【〖［[",
    "]": "」〕】〗］]",
    "{": "『｛{",
    "}": "』｝}",
    "\\": "、＼\\｜",
    "|": "｜＼|",
    "(": "（(",
    ")": "）)",
    "-": "——-…",
    "~": "～~",
    "^": "……^",
    "_": "——_",
    "+": "＋+",
    "=": "＝=",
    "@": "＠@",
    "#": "＃#",
    "$": "＄$¥",
    "%": "％%",
    "&": "＆&",
    "*": "＊*×",
}
# 智慧標點：撳鍵即上屏首選（Shift+鍵＝列出晒全部）。引號會開合配對。
SMART_PUNCT = set('",.?!:;')


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def is_cjk(s: str) -> bool:
    return bool(s) and all(CJK.match(c) for c in s)


# ── 1. 速成字表 ─────────────────────────────────────────────────────────
def load_quick() -> tuple[dict[str, list[tuple[str, int]]], dict[str, str]]:
    """回傳 (code → [(字, 權重)…], 字 → 首選碼)。"""
    path = os.path.join(UP, "ibus-table-chinese", "quick-classic.db")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    rows = con.execute("SELECT tabkeys, phrase, freq FROM phrases").fetchall()
    con.close()
    table: dict[str, list[tuple[str, int]]] = collections.defaultdict(list)
    for code, text, weight in rows:
        if not text or len(text) != 1:
            continue
        table[code].append((text, int(weight)))
    # 每個碼內部：權重高優先；同權重保持原表次序（穩定排序）
    for code in table:
        table[code].sort(key=lambda x: -x[1])
    # 首選碼：權重最高嗰個；同權重取最短（單碼字根優先）
    primary: dict[str, str] = {}
    best: dict[str, tuple[int, int]] = {}
    for code, items in table.items():
        for text, weight in items:
            key = (-weight, len(code))
            if text not in best or key < best[text]:
                best[text] = key
                primary[text] = code
    return table, primary


# ── 2. 詞頻 ─────────────────────────────────────────────────────────────
def load_essay() -> dict[str, int]:
    path = os.path.join(UP, "rime-cantonese", "essay-cantonese.txt")
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            word, freq = line.split("\t")[:2]
            out[word] = int(freq)
    return out


def load_freq_words(lang: str) -> dict[str, int]:
    path = os.path.join(UP, "frequency-words", f"{lang}_50k.txt")
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) != 2:
                continue
            out[parts[0]] = int(parts[1])
    return out


def to_pmw(counts: dict[str, int]) -> dict[str, float]:
    total = sum(counts.values())
    return {w: c / total * 1e6 for w, c in counts.items()}


# ── 3. 聯想 ─────────────────────────────────────────────────────────────
def load_predict() -> list[tuple[str, int, str]]:
    path = os.path.join(UP, "rime-cantonese", "derived", "predict.tsv")
    by_ctx: dict[str, list[tuple[int, str]]] = collections.defaultdict(list)
    dropped = 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                continue
            ctx, text, weight = line.rstrip("\n").split("\t")
            w = int(weight)
            if not (1 <= len(ctx) <= PREDICT_MAX_CTX and 1 <= len(text) <= PREDICT_MAX_TEXT):
                dropped += 1
                continue
            if not (is_cjk(ctx) and is_cjk(text)):
                dropped += 1
                continue
            by_ctx[ctx].append((w, text))
    rows: list[tuple[str, int, str]] = []
    for ctx, items in by_ctx.items():
        items.sort(key=lambda x: (-x[0], x[1]))
        total = sum(w for w, _ in items)       # 條件機率用「未剪枝前」嘅總權重
        keep = PREDICT_KEEP.get(len(ctx), 6)
        for w, text in items[:keep]:
            rows.append((ctx, max(1, round(w / total * 1e6)), text))
    log(f"  聯想：上文 {len(by_ctx)} 個，剪枝後 {len(rows)} 條（丟棄唔合資格 {dropped} 條）")
    return rows


# ── 4. 英文 ─────────────────────────────────────────────────────────────
def load_english() -> list[tuple[str, int]]:
    counts = load_freq_words("en")
    rows = [(w, c) for w, c in counts.items() if EN_WORD.match(w)]
    rows.sort(key=lambda x: (-x[1], x[0]))
    return rows[:ENGLISH_MAX]


# ── 5. Emoji ────────────────────────────────────────────────────────────
SKIP_EMOJI = re.compile(
    "[\U0001F3FB-\U0001F3FF"      # 膚色修飾符
    "\U0001F9B0-\U0001F9B3"       # 髮型組件
    "\U0001F1E6-\U0001F1FF"       # 區域指示符號
    "\U0001F7E0-\U0001F7EB"       # 圓形色塊
    "\U0001F004\U0001F0CF"        # 麻將牌
    "]"
)


def load_emoji() -> list[tuple[str, int, str]]:
    """回傳 (keyword, weight, emoji)。weight 越大越優先。"""
    ann: dict[str, dict[str, str]] = collections.defaultdict(dict)   # cp → {lang: text}
    tts: dict[str, dict[str, str]] = collections.defaultdict(dict)
    for lang, suffix in (("zh", ""), ("en", ""), ("zh", ".derived"), ("en", ".derived")):
        name = f"{'zh_Hant_HK' if lang == 'zh' else 'en'}{suffix}.xml"
        path = os.path.join(UP, "cldr", name)
        root = ET.parse(path).getroot()
        for node in root.iter("annotation"):
            cp = node.get("cp", "")
            text = (node.text or "").strip()
            if not cp or not text or text == "↑↑↑":
                continue
            if node.get("type") == "tts":
                tts[cp][lang] = text
            else:
                ann[cp][lang] = text
    jyut = load_jyutping()
    popular = {cp: len(POPULAR_EMOJI) - i for i, cp in enumerate(POPULAR_EMOJI)}
    best: dict[tuple[str, str], int] = {}     # (keyword, emoji) → weight
    n_emoji = 0

    def put(keyword: str, cp: str, weight: int) -> None:
        if not keyword:
            return
        key = (keyword, cp)
        if weight > best.get(key, 0):
            best[key] = weight

    for cp in set(ann) | set(tts):
        if SKIP_EMOJI.search(cp) or len(cp) < 1:
            continue
        n_emoji += 1
        bonus = popular.get(cp, 0)            # 常用嘅排前啲
        for lang, base in (("zh", 50), ("en", 40)):
            name = tts.get(cp, {}).get(lang, "").strip().lower()
            for kw in (name, ann.get(cp, {}).get(lang, "")):
                for part in kw.split("|"):
                    part = part.strip().lower()
                    if not part or part == "↑↑↑":
                        continue
                    put(part, cp, base + (40 if part == name and name else 0) + bonus)
        # 粵拼：每個中文字嘅讀音都做關鍵字（`siu → 笑）
        zh_words = [tts.get(cp, {}).get("zh", "")] + ann.get(cp, {}).get("zh", "").split("|")
        for word in zh_words:
            word = word.strip()
            if not word or word == "↑↑↑":
                continue
            readings = [jyut.get(ch) for ch in word if "\u3400" <= ch <= "\u9fff"]
            readings = [r for r in readings if r]
            for r in readings:
                put(r, cp, 30 + bonus)
            if len(readings) > 1:
                put("".join(readings), cp, 35 + bonus)
    rows = [(kw, w, cp) for (kw, cp), w in best.items()]
    rows.sort()
    log(f"  Emoji：{n_emoji} 個，關鍵字配對 {len(rows)} 條")
    return rows


def load_jyutping() -> dict[str, str]:
    """單字 → 粵拼（冇聲調），例如 笑 → siu。取第一個讀音。"""
    path = os.path.join(UP, "rime-cantonese", "jyut6ping3.chars.dict.yaml")
    out: dict[str, str] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line or line[0] in "#-." or ":" in line:
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 2 or len(parts[0]) != 1:
                continue
            reading = parts[1].split(",")[0].strip().rstrip("0123456789")
            if reading and parts[0] not in out:
                out[parts[0]] = reading
    return out


# ── 6. 繁簡／香港字形 ───────────────────────────────────────────────────
def read_opencc(name: str, first_only: bool = True) -> dict[str, str]:
    path = os.path.join(UP, "opencc", name)
    out: dict[str, str] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            src = parts[0].strip()
            dst = parts[1].split()[0] if first_only else parts[1]
            if src and dst and src != dst:
                out[src] = dst
    return out


def load_conv() -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    # 繁 → 簡：詞語優先（長啲嘅優先），再單字。
    # 注意：OpenCC 嘅 ST* 係簡→繁，TS* 先至係繁→簡。
    ts_chars = read_opencc("TSCharacters.txt")
    ts_phr = read_opencc("TSPhrases.txt")
    for src, dst in ts_phr.items():
        if 2 <= len(src) <= CONV_MAX_LEN:
            rows.append(("t2s", src, dst))
    for src, dst in ts_chars.items():
        if len(src) == 1:
            rows.append(("t2s", src, dst))
    # → 香港字形：rime-cantonese 嘅 HKVariantsFull（第一個值＝香港標準寫法）
    hk_chars: dict[str, str] = {}
    with open(os.path.join(UP, "rime-cantonese", "opencc", "HKVariantsFull.txt"), encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            src, dst = parts[0].strip(), parts[1].split()[0]
            if src and dst and src != dst:
                hk_chars[src] = dst
    for src, dst in hk_chars.items():
        if len(src) == 1:
            rows.append(("hk", src, dst))
    for name in ("HKPhrases.txt", "HKVariantsPhrases.txt"):
        for src, dst in read_opencc(name).items():
            if 2 <= len(src) <= CONV_MAX_LEN:
                rows.append(("hk", src, dst))
    return rows


# ── 主流程 ──────────────────────────────────────────────────────────────
def build(out_path: str) -> None:
    log("載入速成字表…")
    table, primary = load_quick()
    n_char = sum(len(v) for code, v in table.items() if code.isalpha())
    log(f"  字母碼 {len([c for c in table if c.isalpha()])} 個，單字條目 {n_char}，唔同字 {len(primary)}")

    log("載入詞頻…")
    yue = to_pmw(load_essay())
    zhtw = to_pmw(load_freq_words("zh_tw"))
    log(f"  粵語 {len(yue)} 詞，書面語 {len(zhtw)} 詞")

    def freq(word: str) -> float:
        return yue.get(word, 0.0) + ZHTW_WEIGHT * zhtw.get(word, 0.0)

    entries: list[tuple[str, str, int, int, int]] = []   # code, text, base, freq, kind
    # 單字
    for code, items in table.items():
        if not code.isalpha():
            continue
        for text, weight in items:
            base = round(weight / 950 * 1000)
            f = max(freq(text), FREQ_FLOOR_PMW * base / 1000)
            entries.append((code, text, base, max(1, round(f * 1000)), 0))
    # 詞語：首字頭碼 + 尾字尾碼
    phrases: dict[str, dict[str, float]] = collections.defaultdict(dict)
    for src in (yue, zhtw):
        for word in src:
            if not (2 <= len(word) <= PHRASE_MAX_LEN) or not is_cjk(word):
                continue
            if word[0] not in primary or word[-1] not in primary:
                continue
            code = primary[word[0]][0] + primary[word[-1]][-1]
            phrases[code][word] = freq(word)
    n_phr = 0
    for code, words in phrases.items():
        ranked = sorted(words.items(), key=lambda x: (-x[1], x[0]))
        for word, f in ranked[:PHRASE_PER_CODE]:
            if f < PHRASE_MIN_PMW:
                break
            entries.append((code, word, 500, max(1, round(f * 1000)), 1))
            n_phr += 1
    log(f"  詞語：{len(phrases)} 個碼有詞，入表 {n_phr} 條")
    # 標點
    for key, cands in PUNCT.items():
        for i, ch in enumerate(cands):
            entries.append((key, ch, 1000 - i * 10, 0, 2))
    log(f"  entry 總數 {len(entries)}")

    log("載入聯想…")
    predict = load_predict()
    log("載入英文…")
    english = load_english()
    log(f"  英文 {len(english)} 個")
    log("載入 Emoji…")
    emoji = load_emoji()
    log("載入繁簡／香港字形…")
    conv = load_conv()
    log(f"  轉換 {len(conv)} 條")

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    if os.path.exists(out_path):
        os.unlink(out_path)
    con = sqlite3.connect(out_path)
    con.executescript(
        """
        PRAGMA journal_mode = OFF;
        PRAGMA synchronous = OFF;
        PRAGMA page_size = 4096;
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
        CREATE TABLE entry (
            code TEXT NOT NULL,
            text TEXT NOT NULL,
            base INTEGER NOT NULL,
            freq INTEGER NOT NULL,
            kind INTEGER NOT NULL,
            PRIMARY KEY (code, text)
        ) WITHOUT ROWID;
        CREATE INDEX entry_text ON entry (text);
        CREATE TABLE predict (
            ctx TEXT NOT NULL,
            ppm INTEGER NOT NULL,
            text TEXT NOT NULL,
            PRIMARY KEY (ctx, ppm DESC, text)
        ) WITHOUT ROWID;
        CREATE TABLE english (
            word TEXT PRIMARY KEY,
            freq INTEGER NOT NULL
        ) WITHOUT ROWID;
        CREATE TABLE emoji (
            keyword TEXT NOT NULL,
            weight INTEGER NOT NULL,
            emoji TEXT NOT NULL,
            PRIMARY KEY (keyword, weight DESC, emoji)
        ) WITHOUT ROWID;
        CREATE TABLE conv (
            kind TEXT NOT NULL,
            src TEXT NOT NULL,
            dst TEXT NOT NULL,
            PRIMARY KEY (kind, src)
        ) WITHOUT ROWID;
        """
    )
    con.executemany("INSERT OR REPLACE INTO entry VALUES (?,?,?,?,?)", entries)
    con.executemany("INSERT OR REPLACE INTO predict VALUES (?,?,?)", predict)
    con.executemany("INSERT OR REPLACE INTO english VALUES (?,?)", english)
    con.executemany("INSERT OR REPLACE INTO emoji VALUES (?,?,?)", emoji)
    con.executemany("INSERT OR REPLACE INTO conv VALUES (?,?,?)", conv)
    meta = {
        "schema": "1",
        "built": datetime.date.today().isoformat(),
        "source.quick": "ibus-table-chinese quick-classic 1.8.14-1",
        "source.essay": "rime-cantonese essay-cantonese.txt",
        "source.predict": "rime-cantonese predict-cantonese.db",
        "source.zhtw": "FrequencyWords 2018 zh_tw_50k",
        "source.en": "FrequencyWords 2018 en_50k",
        "source.emoji": "Unicode CLDR annotations zh_Hant_HK + en",
        "source.conv": "OpenCC + rime-cantonese HKVariantsFull",
        "smart_punct": "".join(sorted(SMART_PUNCT)),
    }
    con.executemany("INSERT INTO meta VALUES (?,?)", list(meta.items()))
    con.commit()
    con.execute("ANALYZE")
    con.execute("VACUUM")
    con.commit()
    con.close()
    size = os.path.getsize(out_path)
    log(f"完成：{out_path}（{size/1e6:.2f} MB）")


def main() -> int:
    out = DEFAULT_OUT
    if len(sys.argv) == 3 and sys.argv[1] == "--out":
        out = sys.argv[2]
    elif len(sys.argv) != 1:
        print(__doc__)
        return 2
    build(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
