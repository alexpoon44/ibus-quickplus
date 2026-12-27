# -*- coding: utf-8 -*-
"""輸出轉換：繁體（唔郁）／簡體／香港字形。

用 OpenCC 嘅詞語＋單字對照表（data.db 嘅 conv 表），逐段最長匹配。
"""

from __future__ import annotations

from .db import DataDB


class Converter:
    MAXLEN = 8

    def __init__(self, data: DataDB) -> None:
        self.data = data
        self._maps: dict[str, tuple[dict[str, str], int]] = {}

    def _map(self, kind: str) -> tuple[dict[str, str], int]:
        if kind not in self._maps:
            table = self.data.conv_map("t2s" if kind == "simplified" else "hk")
            maxlen = max((len(k) for k in table if len(k) > 1), default=1)
            self._maps[kind] = (table, min(maxlen, self.MAXLEN))
        return self._maps[kind]

    def convert(self, text: str, kind: str) -> str:
        if kind == "traditional" or not text:
            return text
        table, maxlen = self._map(kind)
        out: list[str] = []
        i, n = 0, len(text)
        while i < n:
            for size in range(min(maxlen, n - i), 1, -1):
                rep = table.get(text[i:i + size])
                if rep is not None:
                    out.append(rep)
                    i += size
                    break
            else:
                out.append(table.get(text[i], text[i]))
                i += 1
        return "".join(out)
