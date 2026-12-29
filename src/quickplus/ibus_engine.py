# -*- coding: utf-8 -*-
"""IBus 接駁層：將 core.Engine 嘅 View 接到 IBus.Engine。

ibus-daemon 會用 `<exec>… --ibus</exec>` 叫起呢個 process。流程：
  1. 連去 bus，開個 Factory，登記 "quickplus" 引擎。
  2. `--ibus` 模式：request_name 拎住 component 個名，等 daemon 嚟 CreateEngine。
     開發模式（冇 --ibus）：自己 register_component，配合
     `ibus-daemon --panel disable` 用。
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys

import gi

gi.require_version("IBus", "1.0")
from gi.repository import GLib, GObject, IBus  # noqa: E402

from . import COMPONENT_NAME, ENGINE_NAME, __version__  # noqa: E402
from .config import Config, data_db_path, user_db_path  # noqa: E402
from .core import Engine  # noqa: E402
from .db import DataDB, UserDB  # noqa: E402

LOG = logging.getLogger("quickplus")
SETUP_CMD = os.environ.get("QUICKPLUS_SETUP", "/usr/bin/quickplus-setup")

# 輸出字體選單：property key → config["output"] 嘅值
_OUTPUT_VALUES = {
    "Output.Traditional": "traditional",
    "Output.Simplified": "simplified",
    "Output.HK": "hk",
}
_OUTPUT_LABELS = {
    "Output.Traditional": "繁體",
    "Output.Simplified": "簡體",
    "Output.HK": "香港字形",
}

_SHARED: tuple | None = None   # (data, user, cfg)：同一個 process 入面嘅引擎實例共用
_LOOP: GLib.MainLoop | None = None
_ENGINES: list = []             # 活生生嘅引擎實例


def _shared() -> tuple[DataDB, UserDB, Config]:
    global _SHARED
    if _SHARED is None:
        cfg = Config()
        data = DataDB(data_db_path())
        user = UserDB(user_db_path(), enabled=bool(cfg.learning))
        _SHARED = (data, user, cfg)
    return _SHARED


class IBusView:
    """實作 core 嘅 View 介面。"""

    def __init__(self, engine: "QuickPlusEngine") -> None:
        self.e = engine
        self._table = None
        self._timer = 0

    # ── 上屏 ──
    def commit(self, text: str) -> None:
        LOG.debug("commit %r", text)
        self.e.commit_text(IBus.Text.new_from_string(text))

    def delete_surrounding(self, n: int) -> None:
        if n > 0:
            LOG.debug("delete_surrounding %d", n)
            self.e.delete_surrounding_text(-n, n)

    # ── 編輯區 ──
    def preedit(self, text: str, cursor: int, visible: bool) -> None:
        if not visible or not text:
            self.e.update_preedit_text(IBus.Text.new_from_string(""), 0, False)
            return
        t = IBus.Text.new_from_string(text)
        try:
            attrs = IBus.AttrList.new()
            attrs.append(IBus.Attribute(IBus.AttrType.UNDERLINE,
                                        IBus.AttrUnderline.SINGLE, 0, len(text)))
            t.set_attributes(attrs)
        except Exception:           # 冇底線都唔影響功能
            LOG.debug("set preedit attributes failed", exc_info=True)
        self.e.update_preedit_text(t, cursor, True)

    # ── 候選窗 ──
    def candidates(self, items: list[str], cursor: int, visible: bool) -> None:
        if not visible or not items:
            if self._table is not None:
                self.e.update_lookup_table(self._table, False)
            return
        cfg = self.e.core.cfg
        ps = max(1, min(int(cfg.page_size), len(items), 9))
        table = IBus.LookupTable.new(ps, max(0, min(cursor, len(items) - 1)), True, True)
        table.set_orientation(IBus.Orientation.VERTICAL if cfg.orientation == "vertical"
                              else IBus.Orientation.HORIZONTAL)
        for i, item in enumerate(items):
            table.append_candidate(IBus.Text.new_from_string(item))
            table.set_label(i, IBus.Text.new_from_string(str(i % ps + 1)))
        self._table = table
        self.e.update_lookup_table(table, True)

    # ── 其他 ──
    def mode(self, mode: str) -> None:
        self.e.update_mode_props(mode)

    def schedule(self, delay_ms: int) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(max(0, int(delay_ms)), self._on_timer)

    def _on_timer(self) -> bool:
        self._timer = 0
        self.e.core.on_timer()
        return False

    def beep(self) -> None:
        LOG.debug("beep")        # IBus 冇 bell API，淨係記錄


class QuickPlusEngine(IBus.Engine):
    __gtype_name__ = "QuickPlusEngine"

    def __init__(self, *args, **kwargs) -> None:
        # IBus.Factory 會用 g_object_new() 建立引擎。PyGObject 喺呢條路徑會「冇參數」咁叫
        # __init__，之後先至設定 engine-name／object-path／connection，所以千祈唔好
        # 自己將呢啲 construct-only 屬性塞入 super().__init__()（會出錯）。
        super().__init__(*args, **kwargs)
        _ENGINES.append(self)           # 保住 Python wrapper，唔好俾 GC 回收
        data, user, cfg = _shared()
        self.core = Engine(data, user, cfg, IBusView(self))
        self._props = self._build_props()
        LOG.info("引擎實例已建立：%s", kwargs.get("engine-name", "?"))

    # ── IBus vfuncs ─────────────────────────────────────────────────────
    def do_process_key_event(self, keyval: int, keycode: int, state: int) -> bool:
        try:
            handled = self.core.key_event(keyval, state)
            LOG.debug("key %#x state %#x → %s", keyval, state, handled)
            return handled
        except Exception:
            LOG.exception("process_key_event(%#x, %d, %#x) 出錯", keyval, keycode, state)
            return False        # 出錯就放行，唔好食咗用家個鍵

    def do_enable(self) -> None:
        LOG.info("enable")
        self.register_properties(self._props)

    def do_set_capabilities(self, capabilities: int) -> None:
        # IBus.Capabilite.SURROUNDING_TEXT = 1 << 2
        LOG.info("set_capabilities %#x", capabilities)
        self.core.surrounding_ok = bool(capabilities & (1 << 2))

    def do_focus_in(self) -> None:
        LOG.info("focus_in")
        self.core.focus_in()
        # 重新登記 properties：GNOME Shell 喺切換引擎之後先至聽「register-properties」，
        # 如果引擎早喺切換之前就登記咗，佢會漏咗，咁指示器就唔會跟住模式變。
        self.register_properties(self._props)
        try:
            self.get_surrounding_text()      # 攞游標前嘅文字做上文
        except Exception:
            LOG.debug("get_surrounding_text failed", exc_info=True)

    def do_focus_out(self) -> None:
        LOG.info("focus_out")
        self.core.focus_out()

    def do_reset(self) -> None:
        LOG.info("reset")
        self.core.reset()

    def do_page_up(self) -> None:
        self.core.page_up()

    def do_page_down(self) -> None:
        self.core.page_down()

    def do_cursor_up(self) -> None:
        self.core.cursor_up()

    def do_cursor_down(self) -> None:
        self.core.cursor_down()

    def do_candidate_clicked(self, index: int, button: int, state: int) -> None:
        self.core.candidate_clicked(index)

    def do_property_activate(self, prop_name: str, state: int) -> None:
        try:
            self._activate(prop_name, state)
        except Exception:
            LOG.exception("property_activate(%s) 出錯", prop_name)

    def do_destroy(self) -> None:
        self.core.flush()
        if self in _ENGINES:
            _ENGINES.remove(self)
        super().do_destroy()
        if not _ENGINES:
            _quit()          # 冇引擎用喇：收工。切返嚟嗰陣 daemon 會開個新 process（用到新版本）

    # ── 周邊 ────────────────────────────────────────────────────────────
    def do_set_surrounding_text(self, text, cursor_pos: int, anchor_pos: int) -> None:
        """client 回報游標前嘅文字：用佢做上文（聯想／排序更準）。"""
        try:
            before = text.get_text()[:cursor_pos]
        except Exception:
            LOG.debug("set_surrounding_text: 讀唔到文字", exc_info=True)
            return
        self.core.seed_context(before)

    def _activate(self, prop_name: str, state: int) -> None:
        # 面板撳 radio 選項嗰陣，會對成組每個成員各送一次 activate：
        # 新揀嗰個送 CHECKED，其餘嗰啲送 UNCHECKED（GNOME Shell 就係咁）。
        # 所以 radio 類嘅 property 只可以喺 CHECKED 先至做嘢，如果唔係
        # 後面嗰啲 UNCHECKED 會反過來蓋走啱啱揀好嘅值，睇落就係「冇反應」。
        if prop_name in _OUTPUT_VALUES or prop_name in ("InputMode.Zh", "InputMode.En"):
            if state != IBus.PropState.CHECKED:
                return
        if prop_name == "InputMode.Zh":
            self.core.set_mode("zh")
        elif prop_name == "InputMode.En":
            self.core.set_mode("en")
        elif prop_name in _OUTPUT_VALUES:
            cfg = self.core.cfg
            cfg.values["output"] = _OUTPUT_VALUES[prop_name]
            cfg.save()
            self._props = self._build_props()
            self.register_properties(self._props)
            self.core._refresh()
        elif prop_name == "Setup":
            subprocess.Popen([SETUP_CMD], start_new_session=True)

    def update_mode_props(self, mode: str) -> None:
        """模式轉咗：更新右上角指示器符號（速 ⇄ 英）同選單入面嘅勾選。

        GNOME Shell 嘅輸入來源指示器係睇「InputMode」呢個 property 嘅 symbol
        （1–2 個字元）嚟顯示模式，所以每次切換都要 emit update-property。

        IBus 嘅 IBusProperty.update()（面板收到 update-property 之後用嘅）係
        唔會更新 sub-props 嘅，所以 InputMode 入面兩個 radio 選項要逐個
        update-property；淨係 update 父 property 嘅話，面板記住嘅勾選會停留
        喺舊狀態，之後再撳「中文（速成）」會被當成已經勾咗而冇反應。
        """
        self._props = self._build_props()
        symbol_prop, mode_prop = self._mode_props
        # 先 update 子項（radio 勾選），最後才 update 父項（連 symbol）：
        # 面板每收到一次 update-property 都會重建選單，咁最後一次重建已經係最新。
        sub = mode_prop.get_sub_props()
        if sub is not None:
            i = 0
            while True:
                child = sub.get(i)
                if child is None:
                    break
                self.update_property(child)
                i += 1
        for prop in (symbol_prop, mode_prop):
            self.update_property(prop)

    def _build_props(self) -> IBus.PropList:
        mode = self.core.mode if hasattr(self, "core") else "zh"
        output = self.core.cfg.output if hasattr(self, "core") else "traditional"
        mode_menu = IBus.PropList()
        for key, label, value in (("InputMode.Zh", "中文（速成）", "zh"),
                                  ("InputMode.En", "English", "en")):
            mode_menu.append(IBus.Property(
                key=key, prop_type=IBus.PropType.RADIO, label=IBus.Text.new_from_string(label),
                state=IBus.PropState.CHECKED if mode == value else IBus.PropState.UNCHECKED))
        out_menu = IBus.PropList()
        for key, value in _OUTPUT_VALUES.items():
            out_menu.append(IBus.Property(
                key=key, prop_type=IBus.PropType.RADIO,
                label=IBus.Text.new_from_string(_OUTPUT_LABELS[key]),
                state=IBus.PropState.CHECKED if output == value else IBus.PropState.UNCHECKED))
        props = IBus.PropList()
        # 模式符號：中文「速」、英文「英」（1–2 個字元先至會顯示喺 GNOME 頂部指示器）
        symbol = "速" if mode == "zh" else "英"
        symbol_text = IBus.Text.new_from_string(symbol)
        symbol_prop = IBus.Property(
            key="InputSymbol", prop_type=IBus.PropType.NORMAL,
            label=symbol_text, symbol=symbol_text,
            tooltip=IBus.Text.new_from_string("極速成"))
        mode_prop = IBus.Property(
            key="InputMode", prop_type=IBus.PropType.MENU,
            label=IBus.Text.new_from_string("輸入模式"), symbol=symbol_text,
            sub_props=mode_menu)
        props.append(symbol_prop)
        props.append(mode_prop)
        self._mode_props = (symbol_prop, mode_prop)     # IBus.PropList 唔可以 iterate，要自己記住
        props.append(IBus.Property(
            key="Output", prop_type=IBus.PropType.MENU,
            label=IBus.Text.new_from_string("輸出字體"), sub_props=out_menu))
        props.append(IBus.Property(
            key="Setup", prop_type=IBus.PropType.NORMAL,
            label=IBus.Text.new_from_string("設定…"), icon="preferences-system",
            tooltip=IBus.Text.new_from_string("開啟極速成設定")))
        return props


def _build_component() -> IBus.Component:
    component = IBus.Component(
        name=COMPONENT_NAME,
        description="極速成",
        version=__version__,
        license="MIT",
        author="小粵",
        homepage="",
        command_line=f"{sys.argv[0]} --ibus",
        textdomain="quickplus",
    )
    component.add_engine(IBus.EngineDesc(
        name=ENGINE_NAME,
        longname="極速成",
        description="速成兩碼輸入法：智能排序、聯想、學習、容錯、Emoji",
        language="zh_HK",
        license="MIT",
        author="小粵",
        icon="ibus-quickplus",
        layout="us",
        rank=80,
        symbol="速",
        setup=SETUP_CMD,
        textdomain="quickplus",
        version=__version__,
    ))
    return component


def _quit(*_args) -> bool:
    if _SHARED is not None:
        try:
            _SHARED[1].close()
        except Exception:
            LOG.debug("close user db failed", exc_info=True)
    if _LOOP is not None:
        _LOOP.quit()
    return False


def main(argv: list[str] | None = None) -> int:
    global _LOOP
    argv = sys.argv if argv is None else argv
    log_file = os.environ.get("QUICKPLUS_LOG")      # 唔設就寫去 stderr
    sink = {"filename": log_file} if log_file else {"stream": sys.stderr}
    logging.basicConfig(
        level=logging.DEBUG if os.environ.get("QUICKPLUS_DEBUG") else logging.WARNING,
        format="%(asctime)s quickplus %(levelname)s: %(message)s",
        **sink,
    )
    IBus.init()
    bus = IBus.Bus()
    if not bus.is_connected():
        LOG.error("連接唔到 ibus-daemon")
        return 1
    bus.connect("disconnected", lambda *a: _quit())

    factory = IBus.Factory.new(bus.get_connection())
    factory.add_engine(ENGINE_NAME, GObject.type_from_name("QuickPlusEngine"))

    if len(argv) > 1 and argv[1] == "--ibus":
        reply = bus.request_name(COMPONENT_NAME, 0)
        # 1 = PRIMARY_OWNER，4 = ALREADY_OWNER（IBus.RequestNameReply 冇喺 typelib 入面）
        if reply not in (1, 4):
            LOG.error("request_name(%s) 失敗：%s", COMPONENT_NAME, reply)
            return 1
    else:
        # 開發模式：自己登記 component（ibus-daemon --panel disable）
        bus.register_component(_build_component())

    _LOOP = GLib.MainLoop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, _quit)
    # 定期將學習資料寫落碟
    GLib.timeout_add_seconds(5, lambda: (_SHARED[1].flush() if _SHARED else None) or True)
    LOG.info("極速成 %s 已啟動（%s）", __version__, "ibus" if len(argv) > 1 else "standalone")
    _LOOP.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
