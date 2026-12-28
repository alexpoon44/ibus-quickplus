# -*- coding: utf-8 -*-
"""X11 keysym 同 IBus 修飾鍵常數（唔使 import gi，pure Python 部分用）。"""

# ── 特殊鍵 ──────────────────────────────────────────────────────────────
KEY_BackSpace = 0xFF08
KEY_Tab = 0xFF09
KEY_Return = 0xFF0D
KEY_Escape = 0xFF1B
KEY_Delete = 0xFFFF
KEY_Home = 0xFF50
KEY_Left = 0xFF51
KEY_Up = 0xFF52
KEY_Right = 0xFF53
KEY_Down = 0xFF54
KEY_Page_Up = 0xFF55
KEY_Page_Down = 0xFF56
KEY_End = 0xFF57
KEY_KP_Enter = 0xFF8D
KEY_KP_Page_Up = 0xFFBD
KEY_KP_Page_Down = 0xFFBE

KEY_Shift_L = 0xFFE1
KEY_Shift_R = 0xFFE2
KEY_Control_L = 0xFFE3
KEY_Control_R = 0xFFE4
KEY_Caps_Lock = 0xFFE5
KEY_Alt_L = 0xFFE9
KEY_Alt_R = 0xFFEA
KEY_Super_L = 0xFFEB
KEY_Super_R = 0xFFEC
KEY_ISO_Level3_Shift = 0xFE03

KEY_space = 0x20
KEY_grave = 0x60   # `

MODIFIER_KEYS = frozenset({
    KEY_Shift_L, KEY_Shift_R, KEY_Control_L, KEY_Control_R, KEY_Caps_Lock,
    KEY_Alt_L, KEY_Alt_R, KEY_Super_L, KEY_Super_R, KEY_ISO_Level3_Shift,
})

# Shift+呢啲鍵係 app 嘅組合鍵（揀文字、郁游標…），輸入法唔應該搶嚟郁候選窗
NAV_KEYS = frozenset({
    KEY_Left, KEY_Right, KEY_Up, KEY_Down, KEY_Home, KEY_End,
    KEY_Page_Up, KEY_Page_Down, KEY_KP_Page_Up, KEY_KP_Page_Down,
})

# ── IBus.ModifierType ───────────────────────────────────────────────────
SHIFT_MASK = 1 << 0
LOCK_MASK = 1 << 1
CONTROL_MASK = 1 << 2
MOD1_MASK = 1 << 3      # Alt
MOD2_MASK = 1 << 4
MOD3_MASK = 1 << 5
MOD4_MASK = 1 << 6      # Super
MOD5_MASK = 1 << 7
HANDLED_MASK = 1 << 24
FORWARD_MASK = 1 << 25
SUPER_MASK = 1 << 26
HYPER_MASK = 1 << 27
META_MASK = 1 << 28
RELEASE_MASK = 1 << 30

# Ctrl / Alt / Super 等等：呢啲組合鍵一律唔攔
CTRL_MASK_ALL = (CONTROL_MASK | MOD1_MASK | MOD4_MASK | MOD5_MASK
                 | SUPER_MASK | HYPER_MASK | META_MASK)


def printable(keyval: int) -> str:
    """keyval 係可打印 ASCII 就回傳對應字元，否則空字串。"""
    return chr(keyval) if 0x20 <= keyval <= 0x7E else ""
