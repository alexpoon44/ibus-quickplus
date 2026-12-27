# -*- coding: utf-8 -*-
"""設定介面（GTK 3）同「啟用／停用輸入來源」。

用法：
    quickplus-setup            開設定視窗
    quickplus-setup --enable   將引擎加入 GNOME 輸入來源
    quickplus-setup --disable  將引擎由 GNOME 輸入來源移除
"""

from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gio, Gtk  # noqa: E402

from . import ENGINE_NAME, __version__  # noqa: E402
from .config import Config, data_db_path, user_db_path  # noqa: E402
from .db import DataDB, UserDB  # noqa: E402

SCHEMA = "org.gnome.desktop.input-sources"

OUTPUTS = (("traditional", "繁體"), ("simplified", "簡體"), ("hk", "香港字形"))
SORTS = (("smart", "智能（詞頻＋上文＋學習）"), ("classic", "傳統（跟字表次序）"))
PUNCTS = (("smart", "智慧（撳標點即上屏，連按換其他）"), ("classic", "傳統（標點當係一個碼）"))
ORIENTS = (("horizontal", "橫排"), ("vertical", "直排"))
TOGGLES = (
    ("prediction", "上字後顯示聯想"),
    ("learning", "學習用家習慣（常用字詞排前、記住新詞）"),
    ("fuzzy", "容錯（兩碼搵唔到字時，試相近字根同調轉次序）"),
    ("english_completion", "英文補全"),
    ("shift_toggle", "單撳 Shift 切換中／英"),
    ("emoji", "Emoji 搜尋（` 開頭）"),
    ("wildcard", "萬能鍵（` 喺碼入面）"),
)


# ── 啟用／停用 ──────────────────────────────────────────────────────────
def _gsettings():
    source = Gio.SettingsSchemaSource.get_default()
    if source is None or source.lookup(SCHEMA, True) is None:
        return None
    return Gio.Settings.new(SCHEMA)


def set_enabled(enable: bool) -> int:
    settings = _gsettings()
    if settings is None:
        print("搵唔到 GNOME 輸入來源設定（org.gnome.desktop.input-sources）。\n"
              "請自行去「設定 → 鍵盤 → 輸入來源」加「極速成」。")
        return 1
    sources = [tuple(x) for x in settings.get_value("sources").unpack()]
    entry = ("ibus", ENGINE_NAME)
    if enable:
        if entry in sources:
            print("「極速成」已經喺輸入來源入面。")
            return 0
        sources.append(entry)
        settings.set_value("sources", GLib.Variant("a(ss)", sources))
        Gio.Settings.sync()
        print("已加入「極速成」。撳 Super + 空白鍵切換。")
    else:
        if entry not in sources:
            print("「極速成」唔喺輸入來源入面。")
            return 0
        sources.remove(entry)
        settings.set_value("sources", GLib.Variant("a(ss)", sources))
        Gio.Settings.sync()
        print("已由輸入來源移除「極速成」。")
    return 0


# ── 設定視窗 ────────────────────────────────────────────────────────────
class SetupDialog(Gtk.Dialog):
    def __init__(self, show: bool = True) -> None:
        super().__init__(title="極速成設定")
        self.cfg = Config()
        self.set_default_size(560, 620)
        self.add_button("取消", Gtk.ResponseType.CANCEL)
        self.add_button("確定", Gtk.ResponseType.OK)
        self.connect("response", self._on_response)

        self.user = UserDB(user_db_path(), enabled=bool(self.cfg.get("learning")))
        self.data = None
        try:
            self.data = DataDB(data_db_path())
        except Exception:
            pass        # 冇字庫都開得設定視窗，只係唔識自動填速成碼

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.set_margin_top(12)
        root.set_margin_bottom(12)
        root.set_margin_start(12)
        root.set_margin_end(12)
        self.get_content_area().add(root)

        root.add(self._frame("輸出同排序", self._page_general()))
        root.add(self._frame("功能", self._page_toggles()))
        root.add(self._frame("用戶詞庫", self._page_phrases()))
        if show:
            self.show_all()

    # ── 版面 ──
    def _frame(self, title: str, child: Gtk.Widget) -> Gtk.Frame:
        frame = Gtk.Frame(label=title)
        frame.set_margin_bottom(4)
        frame.add(child)
        return frame

    def _grid(self) -> Gtk.Grid:
        grid = Gtk.Grid()
        grid.set_row_spacing(6)
        grid.set_column_spacing(12)
        grid.set_margin_top(8)
        grid.set_margin_bottom(8)
        grid.set_margin_start(12)
        grid.set_margin_end(12)
        return grid

    def _radios(self, grid: Gtk.Grid, row: int, label: str, items, current: str) -> list[Gtk.RadioButton]:
        """一組單選掣；回傳按 items 次序排好嘅掣。"""
        grid.attach(Gtk.Label(label=label, xalign=0), 0, row, 1, 1)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        buttons: list[Gtk.RadioButton] = []
        for value, text in items:
            group = buttons[0] if buttons else None
            btn = (Gtk.RadioButton.new_with_label_from_widget(group, text) if group
                   else Gtk.RadioButton(label=text))
            btn.set_active(value == current)
            btn._value = value
            buttons.append(btn)
            box.add(btn)
        grid.attach(box, 1, row, 1, 1)
        return buttons

    @staticmethod
    def _picked(buttons: list[Gtk.RadioButton], default: str) -> str:
        for btn in buttons:
            if btn.get_active():
                return btn._value
        return default

    def _page_general(self) -> Gtk.Grid:
        grid = self._grid()
        v = self.cfg.values
        self.output_btns = self._radios(grid, 0, "輸出字體", OUTPUTS, v["output"])
        self.sort_btns = self._radios(grid, 1, "候選排序", SORTS, v["sort"])
        self.punct_btns = self._radios(grid, 2, "標點", PUNCTS, v["punct_mode"])

        grid.attach(Gtk.Label(label="候選窗排列", xalign=0), 0, 3, 1, 1)
        self.orient = Gtk.ComboBoxText()
        for _value, text in ORIENTS:
            self.orient.append_text(text)
        self.orient.set_active([o[0] for o in ORIENTS].index(v["orientation"]))
        grid.attach(self.orient, 1, 3, 1, 1)

        grid.attach(Gtk.Label(label="每頁候選數", xalign=0), 0, 4, 1, 1)
        self.page_size = Gtk.SpinButton.new_with_range(3, 9, 1)
        self.page_size.set_value(v["page_size"])
        grid.attach(self.page_size, 1, 4, 1, 1)

        grid.attach(Gtk.Label(label="聯想延遲（毫秒）", xalign=0), 0, 5, 1, 1)
        self.delay = Gtk.SpinButton.new_with_range(0, 3000, 50)
        self.delay.set_value(v["prediction_delay_ms"])
        grid.attach(self.delay, 1, 5, 1, 1)
        return grid

    def _page_toggles(self) -> Gtk.Grid:
        grid = self._grid()
        self.toggles: dict[str, Gtk.CheckButton] = {}
        for row, (key, label) in enumerate(TOGGLES):
            btn = Gtk.CheckButton(label=label)
            btn.set_active(bool(self.cfg.values[key]))
            self.toggles[key] = btn
            grid.attach(btn, 0, row, 2, 1)
        return grid

    def _page_phrases(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)

        self.store = Gtk.ListStore(str, str, int)
        self.tree = Gtk.TreeView(model=self.store)
        for i, title in enumerate(("速成碼", "詞語", "次數")):
            col = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=i)
            col.set_expand(i == 1)
            self.tree.append_column(col)
        self.tree.set_headers_visible(True)
        scroller = Gtk.ScrolledWindow()
        scroller.set_min_content_height(160)
        scroller.add(self.tree)
        box.add(scroller)

        add = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.code_entry = Gtk.Entry()
        self.code_entry.set_placeholder_text("速成碼（1–2 個字母）")
        self.code_entry.set_max_length(2)
        self.code_entry.set_width_chars(12)
        self.text_entry = Gtk.Entry()
        self.text_entry.set_placeholder_text("詞語")
        add_btn = Gtk.Button(label="加入")
        add_btn.connect("clicked", self._on_add)
        add.add(self.code_entry)
        add.add(self.text_entry)
        add.add(add_btn)
        del_btn = Gtk.Button(label="刪除揀中")
        del_btn.connect("clicked", self._on_delete)
        add.add(del_btn)
        clear_btn = Gtk.Button(label="清空全部學習資料")
        clear_btn.connect("clicked", self._on_clear)
        add.add(clear_btn)
        box.add(add)

        self.stats = Gtk.Label(xalign=0)
        box.add(self.stats)
        self._reload_phrases()
        return box

    # ── 詞庫操作 ──
    def _reload_phrases(self) -> None:
        self.store.clear()
        for code, text, count in self.user.user_phrases():
            self.store.append([code, text, count])
        s = self.user.stats()
        self.stats.set_text(f"已學習 {s['uni']} 個字詞、{s['bi']} 組上下文字對、{s['phr']} 條自學詞語、"
                            f"{s['en']} 個英文詞（共 {s['total']} 次上屏）")

    def _on_add(self, _btn) -> None:
        code = self.code_entry.get_text().strip().lower()
        text = self.text_entry.get_text().strip()
        if not text or not (1 <= len(code) <= 2) or not code.isalpha():
            self._warn("請輸入 1–2 個字母嘅速成碼同詞語。")
            return
        if self.data is not None and not self.data.has_text(text):
            auto = self.data.code_of(text)
            if auto and auto != code:
                self._warn(f"「{text}」嘅速成碼應該係 {auto}（首字頭碼＋尾字尾碼）。")
                return
        self.user.add_phrase(code, text)
        self.code_entry.set_text("")
        self.text_entry.set_text("")
        self._reload_phrases()

    def _on_delete(self, _btn) -> None:
        model, tree_iter = self.tree.get_selection().get_selected()
        if tree_iter is None:
            return
        self.user.remove_phrase(model[tree_iter][1])
        self._reload_phrases()

    def _on_clear(self, _btn) -> None:
        confirm = Gtk.MessageDialog(
            transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.OK_CANCEL, text="清空全部學習資料？",
            secondary_text="常用字詞、上下文字對、自學詞語、英文詞同 Emoji 記錄都會冇晒，唔可以還原。")
        if confirm.run() == Gtk.ResponseType.OK:
            self.user.clear_all()
            self._reload_phrases()
        confirm.destroy()

    def _warn(self, message: str) -> None:
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.WARNING,
                                   buttons=Gtk.ButtonsType.OK, text=message)
        dialog.run()
        dialog.destroy()

    # ── 儲存 ──
    def _on_response(self, _dialog, response: int) -> None:
        if response == Gtk.ResponseType.OK:
            self._save()
        self.user.close()
        if self.data is not None:
            self.data.close()
        self.destroy()

    def _save(self) -> None:
        values = dict(self.cfg.values)
        values["output"] = self._picked(self.output_btns, OUTPUTS[0][0])
        values["sort"] = self._picked(self.sort_btns, SORTS[0][0])
        values["punct_mode"] = self._picked(self.punct_btns, PUNCTS[0][0])
        values["orientation"] = ORIENTS[max(0, self.orient.get_active())][0]
        values["page_size"] = self.page_size.get_value_as_int()
        values["prediction_delay_ms"] = self.delay.get_value_as_int()
        for key, btn in self.toggles.items():
            values[key] = btn.get_active()
        self.cfg.values.update(values)
        self.cfg.save()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--version" in argv:
        print(f"ibus-quickplus {__version__}")
        return 0
    if "--enable" in argv:
        return set_enabled(True)
    if "--disable" in argv:
        return set_enabled(False)
    if any(a in ("-h", "--help") for a in argv):
        print(__doc__)
        return 0
    SetupDialog().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
