# -*- coding: utf-8 -*-
"""設定檔（JSON）：~/.config/quickplus/config.json。

改完唔使重啟引擎：每次撳鍵都會檢查 mtime，有改就即刻載入。
"""

from __future__ import annotations

import json
import os

DEFAULTS: dict[str, object] = {
    "output": "traditional",        # traditional | simplified | hk（香港字形）
    "page_size": 9,                 # 每頁候選數（1–9 揀字）
    "orientation": "horizontal",    # horizontal | vertical
    "sort": "smart",                # smart（智能）| classic（傳統字表次序）
    "prediction": True,             # 上字後顯示聯想
    "prediction_delay_ms": 350,     # 停頓幾耐先彈聯想（0＝即刻）
    "learning": True,               # 學習用家習慣
    "fuzzy": True,                  # 兩碼搵唔到字時嘅容錯
    "punct_mode": "smart",          # smart（撳標點即上屏）| classic（標點當碼）
    "english_completion": True,     # 英文補全
    "shift_toggle": True,           # 單撳 Shift 切換中英
    "emoji": True,                  # ` 開頭嘅 Emoji 搜尋
    "wildcard": True,               # ` 喺碼入面做萬能鍵
    "max_candidates": 90,           # 每個碼最多保留幾多候選
}

_CHOICES = {
    "output": ("traditional", "simplified", "hk"),
    "orientation": ("horizontal", "vertical"),
    "sort": ("smart", "classic"),
    "punct_mode": ("smart", "classic"),
}
_RANGES = {
    "page_size": (3, 9),
    "prediction_delay_ms": (0, 5000),
    "max_candidates": (9, 300),
}


def _xdg(var: str, *default: str) -> str:
    return os.environ.get(var) or os.path.join(os.path.expanduser("~"), *default)


def config_path() -> str:
    return os.environ.get("QUICKPLUS_CONFIG") or os.path.join(
        _xdg("XDG_CONFIG_HOME", ".config"), "quickplus", "config.json")


def user_db_path() -> str:
    return os.environ.get("QUICKPLUS_USERDB") or os.path.join(
        _xdg("XDG_DATA_HOME", ".local", "share"), "quickplus", "user.db")


def data_db_path() -> str:
    return os.environ.get("QUICKPLUS_DATA") or "/usr/share/quickplus/data.db"


class Config:
    """讀取設定；用 cfg.output、cfg.page_size… 直接取值。"""

    def __init__(self, path: str | None = None) -> None:
        self.path = path or config_path()
        self.values: dict[str, object] = dict(DEFAULTS)
        self._mtime: float | None = None
        self.reload(force=True)

    def __getattr__(self, name: str):
        try:
            return self.values[name]
        except KeyError:
            raise AttributeError(name) from None

    def get(self, name: str):
        return self.values[name]

    def reload(self, force: bool = False) -> None:
        try:
            st = os.stat(self.path)
        except OSError:
            self._mtime = None
            return
        if not force and st.st_mtime == self._mtime:
            return
        self._mtime = st.st_mtime
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return          # 壞檔：唔理，繼續用上次嘅值
        if not isinstance(data, dict):
            return
        for key, val in data.items():
            if key not in DEFAULTS:
                continue
            default = DEFAULTS[key]
            if isinstance(default, bool):
                if isinstance(val, bool):
                    self.values[key] = val
            elif isinstance(default, int):
                if isinstance(val, int) and not isinstance(val, bool):
                    self.values[key] = val
            elif isinstance(val, str):
                self.values[key] = val
        self._validate()

    def _validate(self) -> None:
        for key, choices in _CHOICES.items():
            if self.values[key] not in choices:
                self.values[key] = DEFAULTS[key]
        for key, (lo, hi) in _RANGES.items():
            val = self.values[key]
            if not isinstance(val, int) or not (lo <= val <= hi):
                self.values[key] = DEFAULTS[key]

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.values, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, self.path)
        self.reload(force=True)
