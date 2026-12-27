# -*- coding: utf-8 -*-
"""資料庫：系統字庫（唯讀）同用家學習資料（可寫）。

系統字庫（/usr/share/quickplus/data.db）由 tools/build_data.py 產生，
用 SQLite 係因為起動零成本、查詢有索引、唔使將成個詞庫載入記憶體。
"""

from __future__ import annotations

import datetime
import os
import sqlite3

LETTERS = "abcdefghijklmnopqrstuvwxyz"


class DataDB:
    """系統字庫（唯讀）。"""

    def __init__(self, path: str) -> None:
        self.path = path
        self.con = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        self.con.execute("PRAGMA cache_size = -4000")
        self._char_codes: dict[str, str] | None = None
        self._conv: dict[str, dict[str, str]] = {}
        self._punct: dict[str, list[tuple[str, int]]] | None = None

    def close(self) -> None:
        self.con.close()

    # ── 基本資料 ────────────────────────────────────────────────────────
    def meta(self, key: str, default: str = "") -> str:
        row = self.con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def smart_punct(self) -> set[str]:
        return set(self.meta("smart_punct"))

    # ── 速成碼表 ────────────────────────────────────────────────────────
    def entries_prefix(self, prefix: str) -> list[tuple[str, str, int, int, int]]:
        """code 以 prefix 開頭嘅全部條目（code, text, base, freq, kind）。"""
        if not prefix:
            return []
        if len(prefix) == 1:
            lo, hi = prefix, chr(ord(prefix) + 1)
        else:
            lo, hi = prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1)
        return self.con.execute(
            "SELECT code, text, base, freq, kind FROM entry "
            "WHERE code >= ? AND code < ?", (lo, hi)).fetchall()

    def entries_exact(self, code: str) -> list[tuple[str, str, int, int, int]]:
        return self.con.execute(
            "SELECT code, text, base, freq, kind FROM entry WHERE code = ?",
            (code,)).fetchall()

    def entries_codes(self, codes: list[str]) -> list[tuple[str, str, int, int, int]]:
        out = []
        for i in range(0, len(codes), 500):
            chunk = codes[i:i + 500]
            marks = ",".join("?" * len(chunk))
            out.extend(self.con.execute(
                "SELECT code, text, base, freq, kind FROM entry "
                f"WHERE code IN ({marks})", chunk).fetchall())
        return out

    def entries_wildcard(self, pattern: str) -> list[tuple[str, str, int, int, int]]:
        """萬能鍵（`）：b` = 頭碼 b 嘅兩碼字；`a = 尾碼 a；`` = 全部兩碼字。"""
        pattern = pattern.replace("*", "`")
        if pattern in ("`", "``"):
            return self.con.execute(
                "SELECT code, text, base, freq, kind FROM entry "
                "WHERE length(code) = 2 AND code GLOB '[a-z][a-z]'").fetchall()
        if pattern[0] == "`" and len(pattern) == 2 and pattern[1] in LETTERS:
            return self.entries_codes([c + pattern[1] for c in LETTERS])
        if len(pattern) == 2 and pattern[1] == "`" and pattern[0] in LETTERS:
            return [r for r in self.entries_prefix(pattern[0])
                    if len(r[0]) == 2 and r[0][1] in LETTERS]
        return []

    def punct_candidates(self, code: str) -> list[tuple[str, int]]:
        """標點碼嘅候選（text, base），按表定次序。"""
        if self._punct is None:
            self._punct = {}
            for code_, text, base in self.con.execute(
                    "SELECT code, text, base FROM entry WHERE kind = 2 ORDER BY code, base DESC"):
                self._punct.setdefault(code_, []).append((text, base))
        return self._punct.get(code, [])

    def punct_keys(self) -> set[str]:
        """所有標點碼（單鍵）。"""
        if self._punct is None:
            self.punct_candidates("")
        return set(self._punct or {})

    def char_codes(self) -> dict[str, str]:
        """單字 → 首選速成碼（字表入面排名最高嗰個）。"""
        if self._char_codes is None:
            codes: dict[str, str] = {}
            for text, code in self.con.execute(
                    "SELECT text, code FROM entry WHERE kind = 0 ORDER BY text, base DESC"):
                codes.setdefault(text, code)
            self._char_codes = codes
        return self._char_codes

    def code_of(self, text: str) -> str | None:
        """文字嘅速成碼：單字＝自己個碼；詞語＝首字頭碼＋尾字尾碼。"""
        codes = self.char_codes()
        if len(text) == 1:
            return codes.get(text)
        if len(text) < 2:
            return None
        first, last = codes.get(text[0]), codes.get(text[-1])
        if not first or not last:
            return None
        return first[0] + last[-1]

    def freq_of(self, text: str) -> int:
        row = self.con.execute("SELECT freq FROM entry WHERE text = ? LIMIT 1", (text,)).fetchone()
        return row[0] if row else 0

    def has_text(self, text: str) -> bool:
        return self.con.execute("SELECT 1 FROM entry WHERE text = ? LIMIT 1", (text,)).fetchone() is not None

    def reverse(self, text: str) -> list[tuple[str, int]]:
        """反查：文字 → [(碼, kind)]。"""
        return self.con.execute(
            "SELECT code, kind FROM entry WHERE text = ? ORDER BY base DESC", (text,)).fetchall()

    # ── 聯想 ────────────────────────────────────────────────────────────
    def predict(self, ctx: str, limit: int) -> list[tuple[str, int]]:
        """上文 → [(下文, ppm)]，按機率由高到低。"""
        return self.con.execute(
            "SELECT text, ppm FROM predict WHERE ctx = ? ORDER BY ppm DESC LIMIT ?",
            (ctx, limit)).fetchall()

    # ── 英文 ────────────────────────────────────────────────────────────
    def english(self, prefix: str, limit: int) -> list[tuple[str, int]]:
        if not prefix:
            return []
        hi = prefix[:-1] + chr(ord(prefix[-1]) + 1)
        return self.con.execute(
            "SELECT word, freq FROM english WHERE word >= ? AND word < ? "
            "ORDER BY freq DESC LIMIT ?", (prefix, hi, limit)).fetchall()

    # ── Emoji ───────────────────────────────────────────────────────────
    def emoji_prefix(self, keyword: str, limit: int) -> list[tuple[str, int]]:
        if not keyword:
            return []
        hi = keyword[:-1] + chr(ord(keyword[-1]) + 1)
        return self.con.execute(
            "SELECT emoji, MAX(weight) FROM emoji WHERE keyword >= ? AND keyword < ? "
            "GROUP BY emoji ORDER BY MAX(weight) DESC LIMIT ?", (keyword, hi, limit)).fetchall()

    def emoji_substring(self, keyword: str, limit: int) -> list[tuple[str, int]]:
        if not keyword:
            return []
        like = "%" + keyword.replace("%", r"\%").replace("_", r"\_") + "%"
        return self.con.execute(
            "SELECT emoji, MAX(weight) FROM emoji WHERE keyword LIKE ? ESCAPE '\\' "
            "GROUP BY emoji ORDER BY MAX(weight) DESC LIMIT ?", (like, limit)).fetchall()

    # ── 繁簡／香港字形 ──────────────────────────────────────────────────
    def conv_map(self, kind: str) -> dict[str, str]:
        if kind not in self._conv:
            self._conv[kind] = dict(self.con.execute(
                "SELECT src, dst FROM conv WHERE kind = ?", (kind,)).fetchall())
        return self._conv[kind]


class UserDB:
    """用家學習資料：單字／詞語次數、上下文字對、自學詞語、英文詞、Emoji 記錄。

    全部載入記憶體（通常得幾千條），查詢唔使查 SQLite；
    改動會喺 flush() 先寫落碟，唔會每撳一鍵就 fsync。
    """

    DECAY = 0.92          # 每日衰減一次，舊習慣慢慢淡出
    RECENT_EMOJI = 20
    MAX_PHRASES = 5000

    def __init__(self, path: str, enabled: bool = True) -> None:
        self.path = path
        self.enabled = enabled
        self.uni: dict[str, int] = {}
        self.bi: dict[str, dict[str, int]] = {}
        self.phr: dict[str, dict[str, int]] = {}
        self.en: dict[str, int] = {}
        self.recent: list[str] = []
        self.uni_total = 0
        self._dirty: dict[str, set] = {"uni": set(), "bi": set(), "phr": set(),
                                       "en": set(), "recent": set()}
        self._known: dict[str, bool] = {}
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            self.con = sqlite3.connect(path)
            self._init_schema()
            self._load()
        except sqlite3.Error:
            self.con = sqlite3.connect(":memory:")     # 壞咗都唔好令輸入法唔郁
            self._init_schema()
        self._decay_if_needed()
        self._recount()

    # ── 建立／載入 ──────────────────────────────────────────────────────
    def _init_schema(self) -> None:
        self.con.executescript(
            """
            CREATE TABLE IF NOT EXISTS uni (text TEXT PRIMARY KEY, count INTEGER NOT NULL) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS bi (ctx TEXT NOT NULL, text TEXT NOT NULL, count INTEGER NOT NULL,
                PRIMARY KEY (ctx, text)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS phr (code TEXT NOT NULL, text TEXT NOT NULL, count INTEGER NOT NULL,
                PRIMARY KEY (code, text)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS en (word TEXT PRIMARY KEY, count INTEGER NOT NULL) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS recent_emoji (emoji TEXT PRIMARY KEY, ts INTEGER NOT NULL) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
            """
        )
        self.con.commit()

    def _load(self) -> None:
        c = self.con
        self.uni = dict(c.execute("SELECT text, count FROM uni"))
        for ctx, text, count in c.execute("SELECT ctx, text, count FROM bi"):
            self.bi.setdefault(ctx, {})[text] = count
        for code, text, count in c.execute("SELECT code, text, count FROM phr"):
            self.phr.setdefault(code, {})[text] = count
        self.en = dict(c.execute("SELECT word, count FROM en"))
        self.recent = [r[0] for r in c.execute(
            "SELECT emoji FROM recent_emoji ORDER BY ts DESC LIMIT ?", (self.RECENT_EMOJI,))]

    def _recount(self) -> None:
        self.uni_total = sum(self.uni.values())

    def _decay_if_needed(self) -> None:
        today = datetime.date.today().isoformat()
        row = self.con.execute("SELECT value FROM meta WHERE key = 'last_decay'").fetchone()
        if row and row[0] == today:
            return
        for table, store in (("uni", self.uni), ("en", self.en)):
            for key in list(store):
                store[key] = int(store[key] * self.DECAY)
                if store[key] < 1:
                    del store[key]
                self._dirty[table].add(key)
        for ctx in list(self.bi):
            for text in list(self.bi[ctx]):
                n = int(self.bi[ctx][text] * self.DECAY)
                if n < 1:
                    del self.bi[ctx][text]
                else:
                    self.bi[ctx][text] = n
                self._dirty["bi"].add((ctx, text))
            if not self.bi[ctx]:
                del self.bi[ctx]
        with self.con:
            self.con.execute("INSERT OR REPLACE INTO meta VALUES ('last_decay', ?)", (today,))
        self.flush()

    # ── 寫入 ────────────────────────────────────────────────────────────
    def flush(self) -> None:
        d = self._dirty
        if not any(d.values()):
            return
        try:
            with self.con:
                for text in d["uni"]:
                    n = self.uni.get(text, 0)
                    if n > 0:
                        self.con.execute("INSERT OR REPLACE INTO uni VALUES (?, ?)", (text, n))
                    else:
                        self.con.execute("DELETE FROM uni WHERE text = ?", (text,))
                for ctx, text in d["bi"]:
                    n = self.bi.get(ctx, {}).get(text, 0)
                    if n > 0:
                        self.con.execute("INSERT OR REPLACE INTO bi VALUES (?, ?, ?)", (ctx, text, n))
                    else:
                        self.con.execute("DELETE FROM bi WHERE ctx = ? AND text = ?", (ctx, text))
                for code, text in d["phr"]:
                    n = self.phr.get(code, {}).get(text, 0)
                    if n > 0:
                        self.con.execute("INSERT OR REPLACE INTO phr VALUES (?, ?, ?)", (code, text, n))
                    else:
                        self.con.execute("DELETE FROM phr WHERE code = ? AND text = ?", (code, text))
                for word in d["en"]:
                    n = self.en.get(word, 0)
                    if n > 0:
                        self.con.execute("INSERT OR REPLACE INTO en VALUES (?, ?)", (word, n))
                    else:
                        self.con.execute("DELETE FROM en WHERE word = ?", (word,))
                for emoji in d["recent"]:
                    self.con.execute("DELETE FROM recent_emoji")
                    self.con.executemany(
                        "INSERT INTO recent_emoji VALUES (?, ?)",
                        [(e, self.RECENT_EMOJI - i) for i, e in enumerate(self.recent)])
                    break
        except sqlite3.Error:
            pass
        for s in d.values():
            s.clear()

    # ── 查詢 ────────────────────────────────────────────────────────────
    def bigram_top(self, ctx: str, limit: int) -> list[tuple[str, int]]:
        items = self.bi.get(ctx)
        if not items:
            return []
        return sorted(items.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]

    def bigram_total(self, ctx: str) -> int:
        return sum(self.bi.get(ctx, {}).values())

    def phrases_prefix(self, prefix: str) -> list[tuple[str, str, int]]:
        out = []
        for code, items in self.phr.items():
            if code.startswith(prefix):
                out.extend((code, text, n) for text, n in items.items())
        return out

    def english_prefix(self, prefix: str) -> list[tuple[str, int]]:
        return [(w, n) for w, n in self.en.items() if w.startswith(prefix)]

    # ── 學習 ────────────────────────────────────────────────────────────
    def _bump(self, table: str, store: dict[str, int], key: str) -> int:
        n = store.get(key, 0) + 1
        store[key] = n
        self._dirty[table].add(key)
        return n

    def learn(self, text: str, ctx: str, data: DataDB) -> None:
        """上屏咗 text（前面係 ctx）：更新次數、上下文字對，同埋自學詞語。"""
        if not self.enabled or not text:
            return
        self._bump("uni", self.uni, text)
        self.uni_total += 1
        if not ctx:
            return
        for k in range(1, min(len(ctx), 3) + 1):
            sub = ctx[-k:]
            items = self.bi.setdefault(sub, {})
            n = items.get(text, 0) + 1
            items[text] = n
            self._dirty["bi"].add((sub, text))
            if n < 2:
                continue
            seq = sub + text
            if not (2 <= len(seq) <= 8):
                continue
            known = self._known.get(seq)
            if known is None:
                known = data.has_text(seq)
                self._known[seq] = known
            if known:
                continue
            code = data.code_of(seq)
            if not code or len(code) != 2:
                continue
            if code not in self.phr and len(self.phr) >= self.MAX_PHRASES:
                continue
            p = self.phr.setdefault(code, {})
            p[seq] = p.get(seq, 0) + 1
            self._dirty["phr"].add((code, seq))
            if seq not in self.uni:
                self.uni[seq] = 0
            self.uni[seq] += 1
            self.uni_total += 1
            self._dirty["uni"].add(seq)

    def learn_english(self, word: str) -> None:
        if not self.enabled or len(word) < 3 or not word.isalpha():
            return
        self._bump("en", self.en, word.lower())

    def add_recent_emoji(self, emoji: str) -> None:
        if emoji in self.recent:
            self.recent.remove(emoji)
        self.recent.insert(0, emoji)
        del self.recent[self.RECENT_EMOJI:]
        self._dirty["recent"].add(emoji)

    # ── 管理（設定介面用）───────────────────────────────────────────────
    def add_phrase(self, code: str, text: str, count: int = 5) -> None:
        self.phr.setdefault(code, {})[text] = count
        self._dirty["phr"].add((code, text))
        self.uni[text] = max(self.uni.get(text, 0), count)
        self._dirty["uni"].add(text)
        self._recount()
        self.flush()

    def remove_phrase(self, text: str) -> None:
        for code in list(self.phr):
            if text in self.phr[code]:
                del self.phr[code][text]
                self._dirty["phr"].add((code, text))
            if not self.phr[code]:
                del self.phr[code]
        self.flush()

    def user_phrases(self) -> list[tuple[str, str, int]]:
        out = []
        for code, items in self.phr.items():
            out.extend((code, text, n) for text, n in items.items())
        return sorted(out, key=lambda x: (-x[2], x[1]))

    def clear_all(self) -> None:
        self.uni.clear()
        self.bi.clear()
        self.phr.clear()
        self.en.clear()
        self.recent.clear()
        self._known.clear()
        self._recount()
        try:
            with self.con:
                for t in ("uni", "bi", "phr", "en", "recent_emoji"):
                    self.con.execute(f"DELETE FROM {t}")
        except sqlite3.Error:
            pass
        for s in self._dirty.values():
            s.clear()

    def stats(self) -> dict[str, int]:
        return {
            "uni": len(self.uni),
            "bi": sum(len(v) for v in self.bi.values()),
            "phr": sum(len(v) for v in self.phr.values()),
            "en": len(self.en),
            "total": self.uni_total,
        }

    def close(self) -> None:
        self.flush()
        self.con.close()
