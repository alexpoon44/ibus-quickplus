#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""端對端測試：起一個私人 ibus-daemon，經 D-Bus 撳鍵，睇引擎有冇正確上屏。

完全隔離，唔會碰你個 session 嘅 ibus：
  * 私人 session bus（dbus-daemon --session）
  * 私人 HOME／XDG_CACHE_HOME／XDG_CONFIG_HOME…（daemon 嘅 socket 同地址檔都寫入去）
  * 獨立嘅 component 目錄（IBUS_COMPONENT_PATH）
所以可以隨時行，完咗會清走臨時目錄。

用法：
    python3 tests/e2e_ibus.py            # 全部測試
    python3 tests/e2e_ibus.py --keep     # 完咗唔好清走臨時目錄（睇 log 用）

需要：build/data.db（python3 tools/build_data.py）、ibus-daemon、python3-gi。

驗證已安裝嘅 .deb：
    QUICKPLUS_E2E_SYSTEM=1 QUICKPLUS_DATA=/usr/share/quickplus/data.db \
        python3 tests/e2e_ibus.py
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import gi

gi.require_version("IBus", "1.0")
from gi.repository import Gio, GLib, IBus  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
DATA = os.environ.get("QUICKPLUS_DATA", os.path.join(ROOT, "build", "data.db"))
# QUICKPLUS_E2E_SYSTEM=1：唔用測試自己嘅 component XML，改為畀 daemon 讀系統已安裝嘅
# /usr/share/ibus/component/quickplus.xml（用嚟驗證 .deb 裝完之後嘅效果）
SYSTEM = os.environ.get("QUICKPLUS_E2E_SYSTEM") == "1"
COMPONENT = "org.freedesktop.IBus.QuickPlus"
ENGINE = "quickplus"

SHIFT_L = 0xFFE1
CONTROL = 1 << 2
RELEASE = 1 << 30
CAPS = (int(IBus.Capabilite.PREEDIT_TEXT) | int(IBus.Capabilite.AUXILIARY_TEXT)
        | int(IBus.Capabilite.LOOKUP_TABLE) | int(IBus.Capabilite.SURROUNDING_TEXT)
        | int(IBus.Capabilite.FOCUS) | int(IBus.Capabilite.SYNC_PROCESS_KEY)
        | int(IBus.Capabilite.PROPERTY))        # 冇呢個嘅話收唔到引擎嘅 properties

COMPONENT_XML = """<?xml version="1.0" encoding="utf-8"?>
<component>
  <name>{component}</name>
  <description>極速成（測試）</description>
  <version>0.0.0</version>
  <license>MIT</license>
  <author>test</author>
  <exec>{launcher} --ibus</exec>
  <textdomain>quickplus</textdomain>
  <engines>
    <engine>
      <name>{engine}</name>
      <longname>極速成</longname>
      <description>test</description>
      <language>zh_HK</language>
      <license>MIT</license>
      <author>test</author>
      <icon>ibus-quickplus</icon>
      <layout>us</layout>
      <rank>80</rank>
      <symbol>速</symbol>
    </engine>
  </engines>
</component>
"""

LAUNCHER = """#!/usr/bin/python3
import sys
sys.path.insert(0, {src!r})
from quickplus.ibus_engine import main
sys.exit(main())
"""


class Client:
    def __init__(self, address: str) -> None:
        os.environ["IBUS_ADDRESS"] = address
        self.bus = IBus.Bus()
        if not self.bus.is_connected():
            raise RuntimeError("連接唔到測試用 ibus-daemon")
        # IBus 1.5.32：create_input_context 直接回傳 client 側嘅 InputContext proxy
        self.ctx = self.bus.create_input_context("e2e-test")
        self.path = self.ctx.get_object_path()
        self.commits: list[str] = []
        self.preedit = ("", False)
        self.aux = ("", False)
        self.cands: list[str] = []
        self.lookup_visible = False
        self.cursor = 0
        self.deletes: list[tuple[int, int]] = []
        self.surrounding = ""
        self.prop_updates: list[tuple[str, str]] = []    # update-property 收到嘅（key、symbol）
        self.prop_states: list[tuple[str, int]] = []     # update-property 收到嘅（key、state）
        self.missing_signals: list[str] = []
        self._connect("commit-text", self._on_commit)
        self._connect("update-preedit-text-with-mode", self._on_preedit)
        self._connect("update-preedit-text", self._on_preedit_old)     # 引擎用嘅係舊版訊號（冇 mode 參數）
        self._connect("update-auxiliary-text", self._on_aux)
        self._connect("update-lookup-table", self._on_lookup)
        self._connect("delete-surrounding-text", self._on_delete)
        # client 側要求 surrounding text 嘅訊號（IBus 1.5.32 叫 "require-surrounding-text"）
        self._connect("require-surrounding-text", self._on_get_surrounding)
        self._connect("update-property", self._on_property)
        # 扮 GNOME Shell 嘅面板（org.freedesktop.IBus.Panel）：daemon 會叫佢收
        # RegisterProperties／UpdateProperty，我哋就用佢送 PropertyActivate
        # （模擬撳右上角輸入法選單）。
        self.panel = None
        try:
            conn = self.bus.get_connection()
            conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                           "RequestName", GLib.Variant("(su)", (IBus.SERVICE_PANEL, 0)),
                           GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NONE, -1, None)
            self.panel = IBus.PanelService(connection=conn, object_path=IBus.PATH_PANEL)
        except Exception:
            self.panel = None       # 舊版 IBus 冇 PanelService：property 測試會 skip

    def _connect(self, name: str, callback) -> None:
        try:
            self.ctx.connect(name, callback)
        except TypeError:           # 呢個 IBus 版本冇呢個訊號
            self.missing_signals.append(name)

    # ── 訊號 ──
    def _on_commit(self, _ctx, text) -> None:
        self.commits.append(text.get_text())

    def _on_preedit(self, _ctx, text, cursor, visible, _mode) -> None:
        self.preedit = (text.get_text(), visible)

    def _on_preedit_old(self, _ctx, text, cursor, visible) -> None:
        self.preedit = (text.get_text(), visible)

    def _on_aux(self, _ctx, text, visible) -> None:
        self.aux = (text.get_text(), visible)

    def _on_lookup(self, _ctx, table, visible) -> None:
        self.lookup_visible = visible
        self.cursor = table.get_cursor_pos() if visible else 0
        self.cands = [table.get_candidate(i).get_text()
                      for i in range(table.get_number_of_candidates())] if visible else []

    def _on_property(self, _ctx, prop) -> None:
        symbol = prop.get_symbol()
        self.prop_updates.append((prop.get_key(), symbol.get_text() if symbol else ""))
        self.prop_states.append((prop.get_key(), int(prop.get_state())))

    def _on_delete(self, _ctx, offset, nchars) -> None:
        self.deletes.append((offset, nchars))
        self._send_surrounding()

    def _on_get_surrounding(self, _ctx) -> None:
        self._send_surrounding()

    def _send_surrounding(self) -> None:
        self.ctx.set_surrounding_text(IBus.Text.new_from_string(self.surrounding),
                                      len(self.surrounding), len(self.surrounding))

    # ── 操作 ──
    def pump(self, seconds: float = 0.15) -> None:
        ctx = GLib.MainContext.default()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            while ctx.pending():
                ctx.iteration(False)
            time.sleep(0.005)

    def call(self, method: str, params=None):
        return self.ctx.call_sync(method, params, Gio.DBusCallFlags.NONE, 5000, None)

    def key(self, keyval: int, state: int = 0) -> bool:
        reply = self.call("ProcessKeyEvent", GLib.Variant("(uuu)", (keyval, 0, state)))
        self.pump(0.08)
        return bool(reply.unpack()[0])

    def type(self, text: str) -> None:
        for ch in text:
            self.key(ord(ch))

    def clear(self) -> None:
        self.key(0xFF1B)            # Escape
        self.pump(0.05)

    def activate(self, key: str, state: int = IBus.PropState.CHECKED) -> None:
        """模擬面板撳一個 property（property_activate → PropertyActivate）。"""
        if self.panel is None:
            raise RuntimeError("冇 PanelService，做唔到 property 測試")
        self.panel.property_activate(key, state)
        self.pump(0.15)

    def click_radio(self, keys: list[str], selected: str) -> None:
        """照 GNOME Shell（keyboard.js）撳 radio 選項嘅做法：成組逐個 activate，
        揀中嗰個送 CHECKED，其餘嗰啲送 UNCHECKED。"""
        for key in keys:
            self.activate(key, IBus.PropState.CHECKED if key == selected
                          else IBus.PropState.UNCHECKED)


class Harness:
    """起私人 session bus + 私人 ibus-daemon。"""

    def __init__(self, tmp: str) -> None:
        self.tmp = tmp
        self.home = os.path.join(tmp, "home")
        self.run = os.path.join(tmp, "run")
        for d in (os.path.join(self.home, ".cache"), os.path.join(self.home, ".config"),
                  os.path.join(self.home, ".local", "share"), self.run):
            os.makedirs(d, exist_ok=True)
        os.chmod(self.run, 0o700)
        self.launcher = os.path.join(tmp, "engine.py")
        with open(self.launcher, "w", encoding="utf-8") as f:
            f.write(LAUNCHER.format(src=SRC))
        os.chmod(self.launcher, 0o755)
        comp_dir = os.path.join(tmp, "component")
        os.makedirs(comp_dir)
        with open(os.path.join(comp_dir, "quickplus.xml"), "w", encoding="utf-8") as f:
            f.write(COMPONENT_XML.format(component=COMPONENT, engine=ENGINE, launcher=self.launcher))

        # 私人 session bus
        out = subprocess.run(
            ["dbus-daemon", "--session", "--print-address", "--print-pid", "--fork",
             f"--address=unix:path={tmp}/session-bus"],
            capture_output=True, text=True, check=True).stdout.split()
        self.session_address, self.session_pid = out[0], int(out[1])

        self.env = dict(os.environ)
        self.env.pop("IBUS_ADDRESS", None)
        self.env.update(
            HOME=self.home,
            XDG_CACHE_HOME=os.path.join(self.home, ".cache"),
            XDG_CONFIG_HOME=os.path.join(self.home, ".config"),
            XDG_DATA_HOME=os.path.join(self.home, ".local", "share"),
            XDG_RUNTIME_DIR=self.run,
            DBUS_SESSION_BUS_ADDRESS=self.session_address,
            PYTHONPATH=SRC,
            QUICKPLUS_DATA=DATA,
            QUICKPLUS_USERDB=os.path.join(tmp, "user.db"),
            QUICKPLUS_CONFIG=os.path.join(tmp, "config.json"),
            QUICKPLUS_DEBUG="1",
            # daemon 會丟走引擎嘅 stderr，所以要引擎自己寫 log 檔
            QUICKPLUS_LOG=os.path.join(tmp, "engine.log"),
        )
        if not SYSTEM:
            # 一定要喺 daemon 啟動之前設定，否則佢會讀系統嘅 component 目錄
            self.env["IBUS_COMPONENT_PATH"] = comp_dir
        self.log = open(os.path.join(tmp, "daemon.log"), "w")
        self.daemon = subprocess.Popen(
            ["ibus-daemon", "--panel", "disable", "--config", "disable",
             "--cache", "none", "--timeout", "5000"],
            env=self.env, cwd=tmp, stdout=self.log, stderr=subprocess.STDOUT)
        self.address = self._wait_address()
        self.client = self._wait_client()

    def _wait_address(self) -> str:
        bus_dir = os.path.join(self.home, ".config", "ibus", "bus")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.daemon.poll() is not None:
                raise SystemExit(f"ibus-daemon 提早死咗（{self.daemon.returncode}），睇 {self.tmp}/daemon.log")
            try:
                for name in sorted(os.listdir(bus_dir)):
                    with open(os.path.join(bus_dir, name)) as f:
                        for line in f:
                            if line.startswith("IBUS_ADDRESS="):
                                return line.split("=", 1)[1].strip()
            except OSError:
                pass
            time.sleep(0.2)
        raise SystemExit(f"等唔到測試 daemon 嘅地址，睇 {self.tmp}/daemon.log")

    def _wait_client(self) -> Client:
        deadline = time.monotonic() + 20
        last = None
        while time.monotonic() < deadline:
            try:
                client = Client(self.address)
                client.pump(0.2)
                return client
            except Exception as exc:      # daemon 未 ready
                last = exc
                time.sleep(0.2)
        raise SystemExit(f"等唔到 ibus-daemon：{last}")

    def start_engine(self) -> Client:
        c = self.client
        c.call("SetCapabilities", GLib.Variant("(u)", (CAPS,)))
        # daemon 預設 use-global-engine，所以要設全域引擎（SetEngine 會被拒）
        c.bus.set_global_engine(ENGINE)
        # 等引擎 process 出嚟（佢會 request_name）
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            c.pump(0.2)
            try:
                if c.bus.get_name_owner(COMPONENT):
                    break
            except Exception:
                pass
        else:
            raise SystemExit(f"引擎冇出嚟，睇 {self.tmp}/daemon.log")
        c.call("FocusIn")
        # 等 daemon 叫 CreateEngine
        for _ in range(40):
            c.pump(0.15)
            if c.key(ord("a")):
                c.clear()
                return c
        raise SystemExit(f"引擎冇食到鍵盤事件，睇 {self.tmp}/daemon.log")

    def close(self) -> None:
        try:
            self.client.call("FocusOut")
        except Exception:
            pass
        self.daemon.terminate()
        try:
            self.daemon.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.daemon.kill()
        for pid in (self.session_pid,):
            try:
                os.kill(pid, 15)
            except OSError:
                pass
        # 執走任何仲留住喺臨時目錄嘅 process（引擎 launcher、私人 bus）。
        # dbus-daemon --fork 之後個 PID 未必準，所以掃兩次，確認冇殘留。
        for _ in range(3):
            left = self._kill_leftovers()
            if not left:
                break
            time.sleep(0.3)
        self.log.close()

    def _kill_leftovers(self) -> int:
        left = 0
        for entry in os.listdir("/proc"):
            if not entry.isdigit() or int(entry) == os.getpid():
                continue
            try:
                with open(f"/proc/{entry}/cmdline", "rb") as f:
                    cmd = f.read().decode("utf-8", "replace")
            except OSError:
                continue
            if self.tmp in cmd:
                left += 1
                try:
                    os.kill(int(entry), 15)
                except OSError:
                    pass
        return left


def main() -> int:
    if not os.path.exists(DATA):
        print(f"搵唔到 {DATA}，先行：python3 tools/build_data.py")
        return 2
    keep = "--keep" in sys.argv
    # timeout / Ctrl-C 嗰陣都要行 finally 清理
    signal.signal(signal.SIGTERM, lambda *_a: sys.exit(143))
    tmp = tempfile.mkdtemp(prefix="quickplus-e2e-", dir="/tmp/opencode" if os.path.isdir("/tmp/opencode") else None)
    failures: list[str] = []
    h = Harness(tmp)
    try:
        c = h.start_engine()
        c.surrounding = "我喺"

        def check(name: str, ok: bool, detail: str = "") -> None:
            print(("  ✓ " if ok else "  ✗ ") + name + (f"  [{detail}]" if detail and not ok else ""))
            if not ok:
                failures.append(name)

        print("== 基本打字 ==")
        c.type("ha")
        check("preedit 顯示 ha", c.preedit == ("ha", True), str(c.preedit))
        check("候選第一個係「香」", c.cands[:1] == ["香"], str(c.cands[:5]))
        check("空白鍵上屏「香」", c.key(0x20) and c.commits[-1:] == ["香"], str(c.commits))
        c.type("eu")
        check("上文「香」令「港」排第一", c.cands[:1] == ["港"], str(c.cands[:5]))
        c.key(0x20)
        check("上屏「港」", c.commits[-1:] == ["港"], str(c.commits))

        print("== 聯想 ==")
        c.pump(0.7)
        check("停頓後彈出聯想", c.lookup_visible and "人" in c.cands, str(c.cands[:9]))
        check("聯想上面冇輔助文字", c.aux == ("", False), str(c.aux))
        c.type("of")
        check("打碼會取代聯想窗", not c.lookup_visible or c.cands[:1] == ["係"], str(c.cands[:5]))
        c.clear()

        print("== 數字揀字 ==")
        c.type("ru")
        second = c.cands[1] if len(c.cands) > 1 else ""
        c.key(ord("2"))
        check(f"按 2 揀咗第二個候選（{second}）", second and c.commits[-1:] == [second], str(c.commits))

        print("== 標點 ==")
        c.key(ord(","))
        check("撳 , 即上「，」", c.commits[-1:] == ["，"], str(c.commits))
        c.key(ord(","))
        check("連按 , 換「、」並刪走舊標點", c.commits[-1:] == ["、"] and c.deletes[-1:] == [(-1, 1)],
              f"{c.commits} {c.deletes}")
        c.key(ord('"'))
        c.key(ord('"'))
        check("引號配對「」", c.commits[-2:] == ["「", "」"], str(c.commits[-2:]))

        print("== 萬能鍵 ==")
        c.type("b`")
        check("b` 顯示 b* 同大量候選", c.preedit[0] == "b*" and len(c.cands) > 20, f"{c.preedit} {len(c.cands)}")
        c.clear()

        print("== 英文模式（完全放行） ==")
        commits_before = len(c.commits)
        shift_press = c.key(SHIFT_L)
        shift_release = c.key(SHIFT_L, RELEASE)
        check("Shift 鍵放行俾 app（唔會被輸入法食咗）",
              shift_press is False and shift_release is False, f"{shift_press} {shift_release}")
        # GNOME 頂部指示器顯示嘅係 InputMode 嘅 symbol：切去英文要變「英」
        modes = [sym for key, sym in c.prop_updates if key == "InputMode"]
        check("單撳 Shift 切去英文：InputMode symbol 變「英」（右上角指示器）", modes[-1:] == ["英"], str(modes))
        passed = [c.key(ord(ch)) for ch in ("t", "h", "1", ".", "'")]
        check("英文模式：字母／數字／標點全部放行（引擎唔食）", passed == [False] * 5, str(passed))
        check("英文模式：冇 preedit、冇候選窗（冇英文補全）",
              c.preedit == ("", False) and not c.lookup_visible, f"{c.preedit} {c.lookup_visible}")
        keys = [0xFF52, 0xFF54, 0xFF56, 0xFF0D, 0x20, 0xFF08, 0xFF1B]   # ↑ ↓ PageDown Enter 空白 Backspace Esc
        passed = [c.key(k) for k in keys]
        check("英文模式：方向鍵／翻頁／Enter／空白／Backspace／Esc 全部放行",
              passed == [False] * len(keys), str(passed))
        check("英文模式：引擎冇上過任何字", len(c.commits) == commits_before, str(c.commits[commits_before:]))
        # Shift+Enter／Shift+符號：app 要親眼見到 Shift 先做到組合鍵，所以全部放行，
        # 而且唔可以因為咁就切換咗模式
        combo = (c.key(SHIFT_L) is False
                 and c.key(0xFF0D, 1) is False and c.key(0xFF0D, 1 | RELEASE) is False
                 and c.key(ord("!"), 1) is False and c.key(ord("!"), 1 | RELEASE) is False
                 and c.key(SHIFT_L, RELEASE) is False)
        modes = [sym for key, sym in c.prop_updates if key == "InputMode"]
        check("Shift+Enter／Shift+符號放行，而且唔會切換模式", combo and modes[-1:] == ["英"],
              f"{combo} {modes}")
        c.key(SHIFT_L)
        c.key(SHIFT_L, RELEASE)
        modes = [sym for key, sym in c.prop_updates if key == "InputMode"]
        check("切返中文：InputMode symbol 變「速」", modes[-1:] == ["速"], str(modes))
        c.type("h")
        check("Shift+字母喺中文模式直接出大楷", (c.key(ord("A"), 1) or True) and c.commits[-1:] == ["A"], str(c.commits))
        c.clear()

        print("== 右上角選單：輸入模式／輸出字體 ==")
        # GNOME Shell 撳 radio 選項時，成組每個成員都會收到一次 PropertyActivate：
        # 新揀嗰個 CHECKED，其餘 UNCHECKED。引擎要淨係喺 CHECKED 先做嘢，否則
        # 後面嗰啲 UNCHECKED 會蓋走啱啱揀好嘅值，用家睇落就係「冇反應」。
        if c.panel is None:
            check("PanelService 可用", False, "IBus 版本太舊？")
        else:
            mode_keys = ["InputMode.Zh", "InputMode.En"]
            out_keys = ["Output.Traditional", "Output.Simplified", "Output.HK"]

            def output_now() -> str:
                try:
                    with open(os.path.join(h.tmp, "config.json"), encoding="utf-8") as f:
                        return json.load(f).get("output", "")
                except (OSError, ValueError):
                    return "traditional"        # 未寫過設定檔＝預設值

            c.click_radio(mode_keys, "InputMode.En")
            passed = [c.key(ord(ch)) for ch in ("t", "h")]
            check("選單揀「English」：真係切咗去英文（字母直接放行）",
                  passed == [False, False], str(passed))
            c.clear()
            check("切去英文有逐個 update InputMode 子項（面板勾選唔會停留喺舊狀態）",
                  c.prop_states[-8:].count(("InputMode.En", int(IBus.PropState.CHECKED))) >= 1,
                  str(c.prop_states[-8:]))
            c.click_radio(mode_keys, "InputMode.Zh")
            c.type("ha")
            check("再喺選單撳「中文（速成）」：切返中文", c.cands[:1] == ["香"], str(c.cands[:5]))
            c.clear()

            for key, want, label in (("Output.Traditional", "traditional", "繁體"),
                                     ("Output.Simplified", "simplified", "簡體"),
                                     ("Output.HK", "hk", "香港字形")):
                c.click_radio(out_keys, key)
                check(f"選單揀「{label}」：output 變 {want}", output_now() == want, output_now())
            c.click_radio(out_keys, "Output.Traditional")

        print("== Emoji ==")
        c.key(0x60)
        check("` 進入 Emoji 模式", c.preedit[0] == "`", str(c.preedit))
        c.type("banana")
        check("搵到 🍌", "🍌" in c.cands, str(c.cands[:9]))
        c.key(0x20)
        check("空白鍵上屏 🍌", c.commits[-1:] == ["🍌"], str(c.commits))
        c.key(0x60)
        check("用過之後再撳 `：最近嗰個排第一，仲有常用 Emoji（唔係淨返一個）",
              c.cands[:1] == ["🍌"] and len(c.cands) > 1, str(c.cands[:9]))
        check("預設 Emoji 多過一頁（PageDown 睇多啲）", len(c.cands) > 9, str(len(c.cands)))
        check("PageDown 翻到第二頁", c.key(0xFF56) is True and c.cursor == 9, f"cursor={c.cursor}")
        page2_first = c.cands[9] if len(c.cands) > 9 else ""
        check("方向鍵郁游標（↓ 再 ↑ 返原本）",
              c.key(0xFF54) is True and c.cursor == 10 and c.key(0xFF52) is True and c.cursor == 9,
              f"cursor={c.cursor}")
        check("空白鍵上屏游標處（第二頁第一個）", c.key(0x20) is True
              and page2_first and c.commits[-1:] == [page2_first], f"{page2_first} {c.commits[-1:]}")
        c.key(0x60)
        c.key(0xFF1B)                                   # Esc 收返 Emoji 模式

        print("== 組合鍵放行／離開焦點 ==")
        c.type("ha")
        check("Ctrl+A 唔會被食，而且會先上字", c.key(ord("a"), CONTROL) is False and c.commits[-1:] == ["香"],
              str(c.commits))
        c.type("eu")
        c.call("FocusOut")
        c.pump(0.4)
        # 引擎喺 focus-out 嗰陣會上字，但 IBus 1.5.32 嘅 daemon 唔會將 focus-out 之後
        # 嘅 commit 轉發俾 client，所以呢度只驗證狀態有清空、唔會留低 preedit／候選窗。
        check("失去焦點後 preedit／候選窗清空", c.preedit == ("", False) and not c.lookup_visible,
              f"{c.preedit} {c.lookup_visible}")
        c.call("FocusIn")
        c.pump(0.4)
        check("重新取得焦點後冇殘留", c.preedit == ("", False) and not c.lookup_visible,
              f"{c.preedit} {c.lookup_visible}")

        print("== Surrounding text 做上文 ==")
        c.surrounding = "今日"
        c.call("FocusOut")
        c.call("FocusIn")
        c.pump(0.3)
        c.type("of")
        # 有咗上文「今日」，「係」應該排過「你」（冇上文嘅話「你」排第一）
        check("上文「今日」由 surrounding text 帶入（「係」排第一）", c.cands[:1] == ["係"], str(c.cands[:5]))
        c.clear()
        print("  今次上屏過嘅文字：" + "".join(c.commits))
    finally:
        h.close()
        if keep:
            print(f"臨時目錄：{tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    if failures:
        print(f"\n{len(failures)} 項失敗：" + "、".join(failures))
        return 1
    print("\n全部通過")
    return 0


if __name__ == "__main__":
    sys.exit(main())
