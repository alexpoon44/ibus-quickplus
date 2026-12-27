#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""將 rime-cantonese 嘅 predict-cantonese.db（Rime::Predict/1.0）拆成 TSV。

predict-cantonese.db 係「粵語聯想詞庫」（CC-BY-4.0，rime/rime-cantonese），
入面係由語料 n-gram 抽出嚟嘅「上文 → 下文」配對。格式（見 librime-predict）：

    struct Metadata {
        char     format[32];          // "Rime::Predict/1.0"
        uint32_t db_checksum;
        OffsetPtr<char> key_trie;    // Darts-clone double array（相對自己嘅位移）
        uint32_t key_trie_size;      // unit 數（每 unit 4 bytes）
        OffsetPtr<char> value_trie;  // MARISA trie image（字串表）
        uint32_t value_trie_size;
    };

    key trie 搵到 key（UTF-8）之後，value 係一個 Array<table::Entry> 喺檔案入面嘅
    位移：uint32 size，之後 size 個 {uint32 str_id, float weight}；
    str_id 要用 value trie（MARISA）做 reverse lookup 先變返文字。

MARISA image 冇 python3-marisa（Debian 套件 python3-marisa + libmarisa0）就讀唔到，
所以呢個工具只喺「重新產生 predict.tsv」嗰陣先要行；平時 build .deb 直接用
data/upstream/rime-cantonese/derived/predict.tsv。

用法：
    PYTHONPATH=<python3-marisa>/usr/lib/python3/dist-packages \\
    LD_LIBRARY_PATH=<libmarisa0>/usr/lib/x86_64-linux-gnu \\
    python3 tools/import_rime_predict.py \\
        data/upstream/rime-cantonese/predict-cantonese.db \\
        data/upstream/rime-cantonese/derived/predict.tsv
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile


class Darts:
    """Darts-clone double array（32-bit unit），淨係讀取同列舉。"""

    def __init__(self, data: bytes, offset: int, num_units: int) -> None:
        self.offset = offset
        self.num_units = num_units
        self.units = struct.unpack_from(f"<{num_units}I", data, offset)

    @staticmethod
    def has_leaf(u: int) -> bool:
        return ((u >> 8) & 1) == 1

    @staticmethod
    def label(u: int) -> int:
        return u & (0x80000000 | 0xFF)

    @staticmethod
    def unit_offset(u: int) -> int:
        return (u >> 10) << ((u & 0x200) >> 6)

    @staticmethod
    def value(u: int) -> int:
        return u & 0x7FFFFFFF

    def lookup(self, key: bytes) -> int:
        """exactMatchSearch；搵唔到回傳 -1。"""
        pos = 0
        unit = self.units[0]
        for b in key:
            pos ^= self.unit_offset(unit) ^ b
            if pos >= self.num_units:
                return -1
            unit = self.units[pos]
            if self.label(unit) != b:
                return -1
        if not self.has_leaf(unit):
            return -1
        leaf_pos = pos ^ self.unit_offset(unit)
        if leaf_pos >= self.num_units:
            return -1
        return self.value(self.units[leaf_pos])

    def items(self):
        """列舉全部 (key, value)，深度優先。"""
        stack = [(0, b"")]
        units = self.units
        n = self.num_units
        while stack:
            pos, prefix = stack.pop()
            unit = units[pos]
            base = pos ^ self.unit_offset(unit)
            if self.has_leaf(unit) and base < n:
                yield prefix, self.value(units[base])
            for b in range(1, 256):
                q = base ^ b
                if q < n and self.label(units[q]) == b:
                    stack.append((q, prefix + bytes([b])))


def load_marisa(image: bytes):
    """用 python3-marisa 開個 MARISA image（要 mmap 檔案，所以寫落 temp）。"""
    import marisa  # Debian: python3-marisa

    fd, path = tempfile.mkstemp(suffix=".marisa")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(image)
        trie = marisa.Trie()
        trie.mmap(path)
        cache: dict[int, str] = {}

        def get(str_id: int) -> str:
            s = cache.get(str_id)
            if s is None:
                raw = trie.reverse_lookup(str_id)
                s = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
                cache[str_id] = s
            return s

        return get
    finally:
        os.unlink(path)


def read_header(data: bytes) -> tuple[int, int, int, int]:
    magic = data[:32].split(b"\0", 1)[0]
    if magic != b"Rime::Predict/1.0":
        raise SystemExit(f"唔係 Rime::Predict/1.0：{magic!r}")
    # format[32] @0；db_checksum @0x20；key_trie @0x24；key_trie_size @0x28；
    # value_trie @0x2c；value_trie_size @0x30。OffsetPtr 相對自己個位置。
    key_off, key_size, val_off, val_size = struct.unpack_from("<4I", data, 0x24)
    key_off += 0x24
    val_off += 0x2C
    if key_off + key_size * 4 > len(data) or val_off + val_size > len(data):
        raise SystemExit("trie 位移超出檔案範圍")
    return key_off, key_size, val_off, val_size


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    src, dst = sys.argv[1], sys.argv[2]
    data = open(src, "rb").read()
    key_off, key_size, val_off, val_size = read_header(data)
    darts = Darts(data, key_off, key_size)
    get_str = load_marisa(data[val_off:val_off + val_size])

    rows: list[tuple[str, str, int]] = []
    n_keys = 0
    for raw_key, arr_off in darts.items():
        try:
            key = raw_key.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if arr_off + 4 > len(data):
            continue
        (size,) = struct.unpack_from("<I", data, arr_off)
        if size == 0 or arr_off + 4 + size * 8 > len(data):
            continue
        n_keys += 1
        for i in range(size):
            str_id, weight = struct.unpack_from("<If", data, arr_off + 4 + i * 8)
            try:
                text = get_str(str_id)
            except Exception:
                continue
            if not text or text == "$":
                continue
            rows.append((key, text, int(round(weight))))

    rows.sort(key=lambda r: (r[0], -r[2], r[1]))
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    with open(dst, "w", encoding="utf-8") as f:
        f.write("# rime-cantonese predict-cantonese.db 匯出（CC-BY-4.0，rime/rime-cantonese）\n")
        f.write("# 每行：上文<TAB>下文<TAB>權重（n-gram 頻次）\n")
        for key, text, weight in rows:
            f.write(f"{key}\t{text}\t{weight}\n")
    print(f"key {n_keys} 個，配對 {len(rows)} 條 → {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
