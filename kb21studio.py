"""KB21 Studio - reprogram the Inland KB21 numpad, record and play macros.

Each key can be
  Default  - factory behaviour
  Key      - the pad itself sends another key (stored ON the device, works on any computer)
  Macro    - the pad sends a private trigger key (F13..F24); this program swallows it and plays
             your macro (keys, text, mouse, delays, loops, run program, open URL).  12 macro keys.
Macro run modes: once / repeat while held / toggle on-off.
Profiles, tray icon, start-with-Windows, live key tester.

Run:  python kb21studio.py [--minimized]
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb21remap as dev  # noqa: E402

HERE = dev.HERE
PROFILE = os.path.join(HERE, "profile.json")
FACTORY = os.path.join(HERE, "backup-original-20261212-222958.bin")
NKEYS = 22

# ------------------------------------------------------------------ key tables
USAGE_NAMES = {}
for i, c in enumerate("abcdefghijklmnopqrstuvwxyz"):
    USAGE_NAMES[c] = 0x04 + i
for i, c in enumerate("1234567890"):
    USAGE_NAMES[c] = 0x1E + i
USAGE_NAMES.update({"enter": 0x28, "esc": 0x29, "backspace": 0x2A, "tab": 0x2B, "space": 0x2C,
                    "-": 0x2D, "=": 0x2E, "[": 0x2F, "]": 0x30, "\\": 0x31, ";": 0x33, "'": 0x34,
                    "`": 0x35, ",": 0x36, ".": 0x37, "/": 0x38, "capslock": 0x39,
                    "printscreen": 0x46, "scrolllock": 0x47, "pause": 0x48, "insert": 0x49,
                    "home": 0x4A, "pageup": 0x4B, "delete": 0x4C, "end": 0x4D, "pagedown": 0x4E,
                    "right": 0x4F, "left": 0x50, "down": 0x51, "up": 0x52, "menu": 0x65,
                    "numlock": 0x53, "kp/": 0x54, "kp*": 0x55, "kp-": 0x56, "kp+": 0x57,
                    "kpenter": 0x58, "kp.": 0x63, "kp,": 0x85,
                    "lctrl": 0, "lshift": 0, "lalt": 0, "lwin": 0})
for n in ("lctrl", "lshift", "lalt", "lwin"):
    USAGE_NAMES.pop(n)
for i in range(12):
    USAGE_NAMES[f"f{i + 1}"] = 0x3A + i
for i in range(9):
    USAGE_NAMES[f"kp{i + 1}"] = 0x59 + i
USAGE_NAMES["kp0"] = 0x62
USAGE_BY_CODE = {v: k for k, v in USAGE_NAMES.items()}

VK = {"enter": 0x0D, "esc": 0x1B, "tab": 9, "space": 0x20, "backspace": 8, "delete": 0x2E, "insert": 0x2D,
      "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26,
      "right": 0x27, "down": 0x28, "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
      "capslock": 0x14, "printscreen": 0x2C, "menu": 0x5D, "numlock": 0x90, "pause": 0x13,
      "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD, "playpause": 0xB3, "next": 0xB0,
      "prev": 0xB1, "stop": 0xB2, "scrolllock": 0x91,
      "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA, "'": 0xDE, "`": 0xC0,
      ",": 0xBC, ".": 0xBE, "/": 0xBF}
for c in "abcdefghijklmnopqrstuvwxyz0123456789":
    VK[c] = ord(c.upper())
for i in range(24):
    VK[f"f{i + 1}"] = 0x70 + i
for i in range(10):
    VK[f"kp{i}"] = 0x60 + i
VK.update({"kp*": 0x6A, "kp+": 0x6B, "kp-": 0x6D, "kp.": 0x6E, "kp/": 0x6F})
VK_NAME = {}
for k, v in VK.items():
    VK_NAME.setdefault(v, k)
VK_NAME.update({0xA0: "shift", 0xA1: "shift", 0xA2: "ctrl", 0xA3: "ctrl", 0xA4: "alt", 0xA5: "alt",
                0x5C: "win", 0x6C: "kpenter"})
EXT = {0x25, 0x26, 0x27, 0x28, 0x21, 0x22, 0x23, 0x24, 0x2D, 0x2E, 0x5B, 0x5C, 0x6F, 0xAD, 0xAE, 0xAF,
       0xB0, 0xB1, 0xB2, 0xB3, 0x2C}

TRIGGER_USAGES = [0x68 + i for i in range(12)]  # F13..F24
TRIGGER_VKS = {0x7C + i: i for i in range(12)}

# Visual guess of the physical layout: index -> (col, row, colspan, rowspan)
LAYOUT = {0: (0, 0), 1: (1, 0), 2: (2, 0), 3: (3, 0),
          11: (0, 1), 12: (1, 1), 13: (2, 1), 14: (3, 1),
          4: (0, 2), 5: (1, 2), 6: (2, 2), 7: (3, 2),
          15: (0, 3), 16: (1, 3), 17: (2, 3), 18: (3, 3),
          8: (0, 4), 9: (1, 4), 10: (2, 4), 21: (3, 4, 1, 2),
          19: (0, 5, 2, 1), 20: (2, 5)}

# ------------------------------------------------------------------ win32
u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


class KBDLL(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class MSLL(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG), ("data", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)
u32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wt.DWORD]
u32.SetWindowsHookExW.restype = ctypes.c_void_p
u32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t]
u32.CallNextHookEx.restype = ctypes.c_ssize_t
u32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
u32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
k32.GetModuleHandleW.restype = ctypes.c_void_p
MARK = 0x4B423231  # dwExtraInfo tag on our own injected input

import struct  # noqa: E402

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p), ("hIcon", ctypes.c_void_p),
                ("hCursor", ctypes.c_void_p), ("hbrBackground", ctypes.c_void_p),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wt.USHORT), ("usUsage", wt.USHORT), ("dwFlags", wt.DWORD),
                ("hwndTarget", ctypes.c_void_p)]


u32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
u32.DefWindowProcW.restype = ctypes.c_ssize_t
u32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                ctypes.c_void_p, ctypes.c_void_p]
u32.CreateWindowExW.restype = ctypes.c_void_p
u32.GetRawInputData.argtypes = [ctypes.c_void_p, wt.UINT, ctypes.c_void_p, ctypes.POINTER(wt.UINT), wt.UINT]
u32.GetRawInputDeviceInfoW.argtypes = [ctypes.c_void_p, wt.UINT, ctypes.c_void_p, ctypes.POINTER(wt.UINT)]
u32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wt.UINT, wt.UINT]

BTN = {"left": (2, 4), "right": (8, 16), "middle": (32, 64)}


def _send(inp):
    u32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def send_vk(vk, down):
    fl = (0 if down else 2) | (1 if vk in EXT else 0)
    _send(INPUT(1, _U(ki=KEYBDINPUT(vk, u32.MapVirtualKeyW(vk, 0), fl, 0, MARK))))


def send_char(ch):
    for fl in (4, 6):
        _send(INPUT(1, _U(ki=KEYBDINPUT(0, ord(ch), fl, 0, MARK))))


def send_mouse(flags, data=0):
    _send(INPUT(0, _U(mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, MARK))))


# ------------------------------------------------------------------ macro language
HELP = """Macro commands (one per line, # = comment):
  tap ctrl+shift+s        press and release a combo
  down shift / up shift   hold / release
  text Hello world        type text (any characters)
  delay 250               wait (milliseconds)
  click left [x y]        mouse click (left/right/middle), optionally at screen x y
  move 500 300            move the mouse        scroll -3   (wheel; negative = down)
  mousedown left / mouseup left
  repeat 5 ... end        loop a block (repeat 0 = until stopped)
  run notepad.exe         start a program     url https://example.com   open a link
"""


def parse_combo(s):
    vks = []
    for part in s.lower().replace(" ", "").split("+"):
        if part == "":
            part = "+"
        if part not in VK:
            raise ValueError(f"unknown key '{part}'")
        vks.append(VK[part])
    return vks


def compile_macro(text):
    """-> nested list of (cmd, arg) ; repeat -> ("repeat", n, [children])."""
    root, stack = [], []
    cur = root
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cmd, _, arg = line.partition(" ")
        cmd = cmd.lower()
        if cmd == "repeat":
            blk = ("repeat", int(arg or 0), [])
            cur.append(blk)
            stack.append(cur)
            cur = blk[2]
        elif cmd == "end":
            if not stack:
                raise ValueError(f"line {n}: 'end' without 'repeat'")
            cur = stack.pop()
        elif cmd in ("tap", "down", "up"):
            parse_combo(arg)
            cur.append((cmd, arg))
        elif cmd in ("text", "run", "url"):
            cur.append((cmd, arg))
        elif cmd in ("delay", "scroll"):
            int(arg)
            cur.append((cmd, arg))
        elif cmd in ("click", "move", "mousedown", "mouseup"):
            cur.append((cmd, arg))
        else:
            raise ValueError(f"line {n}: unknown command '{cmd}'")
    if stack:
        raise ValueError("'repeat' without matching 'end'")
    return root


class Runner:
    def __init__(self):
        self.stop = threading.Event()
        self.held = set()

    def sleep(self, s):
        return self.stop.wait(s)

    def _mouse_to(self, arg):
        p = arg.split()
        if len(p) >= 2:
            u32.SetCursorPos(int(p[-2]), int(p[-1]))

    def run(self, items):
        for it in items:
            if self.stop.is_set():
                return
            cmd, arg = it[0], it[1]
            if cmd == "repeat":
                n = arg
                k = 0
                while not self.stop.is_set() and (n == 0 or k < n):
                    self.run(it[2])
                    k += 1
                    if n == 0 and self.sleep(0.001):
                        return
            elif cmd == "tap":
                vks = parse_combo(arg)
                for v in vks:
                    send_vk(v, True)
                for v in reversed(vks):
                    send_vk(v, False)
                self.sleep(0.01)
            elif cmd == "down":
                for v in parse_combo(arg):
                    send_vk(v, True)
                    self.held.add(v)
            elif cmd == "up":
                for v in parse_combo(arg):
                    send_vk(v, False)
                    self.held.discard(v)
            elif cmd == "text":
                for ch in arg:
                    if self.stop.is_set():
                        return
                    send_char(ch)
                    time.sleep(0.004)
            elif cmd == "delay":
                if self.sleep(max(0, int(arg)) / 1000):
                    return
            elif cmd == "run":
                subprocess.Popen(arg, shell=True)
            elif cmd == "url":
                os.startfile(arg)  # noqa
            elif cmd == "move":
                self._mouse_to(arg)
            elif cmd == "scroll":
                send_mouse(0x800, int(arg) * 120)
            elif cmd == "click":
                p = arg.split()
                b = BTN.get(p[0].lower() if p else "left")
                if not b:
                    raise ValueError("bad button")
                if len(p) >= 3:
                    self._mouse_to(" ".join(p[1:]))
                send_mouse(b[0])
                send_mouse(b[1])
            elif cmd in ("mousedown", "mouseup"):
                b = BTN[arg.strip().lower() or "left"]
                send_mouse(b[0] if cmd == "mousedown" else b[1])

    def release_all(self):
        for v in list(self.held):
            send_vk(v, False)
        self.held.clear()


# ------------------------------------------------------------------ hook engine
class Engine:
    def __init__(self, on_trigger, on_key, on_raw=None):
        self.on_trigger, self.on_key, self.on_raw = on_trigger, on_key, on_raw
        self._devname = {}
        self._wp = WNDPROC(self._wndproc)
        self.recording = False
        self.rec_mouse = True
        self.rec = []
        self.t_last = 0.0
        self.down_vks = set()
        self.tid = None
        self._kp = HOOKPROC(self._kcb)
        self._mp = HOOKPROC(self._mcb)
        self.hooks = []

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        self.tid = k32.GetCurrentThreadId()
        mod = k32.GetModuleHandleW(None)
        self.hooks = [u32.SetWindowsHookExW(13, self._kp, mod, 0), u32.SetWindowsHookExW(14, self._mp, mod, 0)]
        try:
            self._make_raw_window(mod)
        except Exception as e:
            print("raw input unavailable:", e)
        msg = wt.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))

    def _make_raw_window(self, mod):
        wc = WNDCLASSW()
        wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = self._wp, mod, "KB21RawSink"
        u32.RegisterClassW(ctypes.byref(wc))
        hwnd = u32.CreateWindowExW(0, "KB21RawSink", None, 0, 0, 0, 0, 0, ctypes.c_void_p(-3), None, mod, None)
        rid = RAWINPUTDEVICE(1, 6, 0x100, hwnd)  # keyboards, even when not focused
        if not u32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(rid)):
            raise OSError("RegisterRawInputDevices failed")

    def _is_pad(self, hdev):
        if hdev not in self._devname:
            n = wt.UINT(0)
            u32.GetRawInputDeviceInfoW(hdev, 0x20000007, None, ctypes.byref(n))
            buf = ctypes.create_unicode_buffer(n.value + 1)
            u32.GetRawInputDeviceInfoW(hdev, 0x20000007, buf, ctypes.byref(n))
            self._devname[hdev] = "VID_320F" in buf.value.upper() and "PID_5084" in buf.value.upper()
        return self._devname[hdev]

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == 0xFF and self.on_raw:  # WM_INPUT
            try:
                size = wt.UINT(0)
                u32.GetRawInputData(lparam, 0x10000003, None, ctypes.byref(size), 24)
                buf = ctypes.create_string_buffer(size.value)
                if u32.GetRawInputData(lparam, 0x10000003, buf, ctypes.byref(size), 24) == size.value:
                    typ, _sz, hdev, _w = struct.unpack_from("<IIQQ", buf, 0)
                    if typ == 1:
                        make, flags, _r, vk, _m, _x = struct.unpack_from("<HHHHII", buf, 24)
                        self.on_raw(vk, make, bool(flags & 2), not (flags & 1), self._is_pad(hdev))
            except Exception as e:
                print("raw error", e)
        return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def stop(self):
        for h in self.hooks:
            if h:
                u32.UnhookWindowsHookEx(h)
        self.hooks = []
        if self.tid:
            u32.PostThreadMessageW(self.tid, 0x12, 0, 0)

    def _gap(self):
        now = time.time()
        g = int((now - self.t_last) * 1000)
        if self.rec and g >= 30:
            self.rec.append(f"delay {g}")
        self.t_last = now

    def _kcb(self, code, wparam, lparam):
        try:
            if code == 0:
                k = ctypes.cast(lparam, ctypes.POINTER(KBDLL)).contents
                if k.dwExtraInfo != MARK and not (k.flags & 0x10):
                    down = wparam in (0x100, 0x104)
                    if k.vkCode in TRIGGER_VKS:
                        slot = TRIGGER_VKS[k.vkCode]
                        if down and k.vkCode in self.down_vks:
                            return 1  # auto-repeat
                        (self.down_vks.add if down else self.down_vks.discard)(k.vkCode)
                        self.on_trigger(slot, down)
                        return 1
                    if self.recording:
                        name = VK_NAME.get(k.vkCode)
                        if name:
                            self._gap()
                            self.rec.append(f"{'down' if down else 'up'} {name}")
        except Exception as e:
            print("hook error", e)
        return u32.CallNextHookEx(None, code, wparam, lparam)

    def _mcb(self, code, wparam, lparam):
        try:
            if code == 0 and self.recording and self.rec_mouse:
                m = ctypes.cast(lparam, ctypes.POINTER(MSLL)).contents
                if m.dwExtraInfo != MARK and not (m.flags & 1):
                    names = {0x201: ("left", 1), 0x202: ("left", 0), 0x204: ("right", 1), 0x205: ("right", 0),
                             0x207: ("middle", 1), 0x208: ("middle", 0)}
                    if wparam in names:
                        b, d = names[wparam]
                        self._gap()
                        if d:
                            self.rec.append(f"move {m.x} {m.y}")
                        self.rec.append(f"mouse{'down' if d else 'up'} {b}")
                    elif wparam == 0x20A:
                        self._gap()
                        delta = ctypes.c_short((m.data >> 16) & 0xFFFF).value // 120
                        self.rec.append(f"scroll {delta}")
        except Exception as e:
            print("mouse hook error", e)
        return u32.CallNextHookEx(None, code, wparam, lparam)


def compress(lines):
    out, i = [], 0
    while i < len(lines):
        a = lines[i]
        if (a.startswith("move ") and i + 2 < len(lines) and lines[i + 1].startswith("mousedown ")
                and lines[i + 2] == "mouseup " + lines[i + 1][10:]):
            out.append(f"click {lines[i + 1][10:]} {a[5:]}")
            i += 3
        elif a.startswith("down ") and i + 1 < len(lines) and lines[i + 1] == "up " + a[5:]:
            out.append("tap " + a[5:])
            i += 2
        else:
            out.append(a)
            i += 1
    return "\n".join(out)


# ------------------------------------------------------------------ profiles
def default_profiles():
    return {"active": "Default", "profiles": {"Default": {"keys": {}}}, "settings": {"tray": True}}


def load_profile():
    try:
        d = json.load(open(PROFILE))
        if "profiles" not in d:  # migrate v1
            d = {"active": "Default", "profiles": {"Default": {"keys": d.get("keys", {})}},
                 "settings": {"tray": True}}
        d.setdefault("settings", {"tray": True})
        return d
    except Exception:
        return default_profiles()


def factory_region():
    d = open(FACTORY, "rb").read()
    return d[dev.REGION_OFF:dev.REGION_OFF + dev.REGION_LEN]


def key_label(i, fr):
    e = fr[i * 3:i * 3 + 3]
    if e[0] != 0x20:
        return "Fn"
    return USAGE_BY_CODE.get(e[2], f"usage {e[2]:02x}").upper()


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_get():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "KB21Studio")
            return True
    except OSError:
        return False


def autostart_set(on):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            exe = sys.executable.replace("python.exe", "pythonw.exe")
            winreg.SetValueEx(k, "KB21Studio", 0, winreg.REG_SZ,
                              f'"{exe}" "{os.path.abspath(__file__)}" --minimized')
        else:
            try:
                winreg.DeleteValue(k, "KB21Studio")
            except OSError:
                pass


# ------------------------------------------------------------------ GUI
COL = {"default": "#e4e7ec", "key": "#bcd7ff", "macro": "#ffd9a0", "fixed": "#c9c9c9"}


class App(tk.Tk):
    def __init__(self, minimized=False):
        super().__init__()
        self.title("KB21 Studio")
        self.geometry("1020x720")
        self.minsize(900, 680)
        try:
            ttk.Style().theme_use("vista")
        except tk.TclError:
            pass
        self.data = load_profile()
        self.fr = factory_region()
        self.q = queue.Queue()
        self.sel = None
        self.runners = {}      # key index -> (Runner, thread)
        self.tray = None
        self.engine = Engine(lambda s, d: self.q.put(("trig", s, d)), lambda v, d: None,
                             lambda vk, sc, ext, d, pad: self.q.put(("raw", vk, sc, ext, d, pad)))
        self._build()
        self.engine.start()
        self.after(40, self._pump)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._redraw()
        self.select(0)
        if minimized:
            self.after(200, self._hide)

    # ------------------------------------------------------------- model
    @property
    def keys(self):
        return self.data["profiles"][self.data["active"]]["keys"]

    def cfg(self, i):
        return self.keys.setdefault(str(i), {"mode": "default"})

    def save(self):
        json.dump(self.data, open(PROFILE, "w"), indent=1)

    def _slots(self):
        m = sorted(int(i) for i, c in self.keys.items() if c.get("mode") == "macro")
        return {k: n for n, k in enumerate(m)}

    def _summary(self, i):
        c = self.keys.get(str(i), {"mode": "default"})
        if c["mode"] == "key":
            return "→ " + (c.get("key") or "?").upper()
        if c["mode"] == "macro":
            first = (c.get("macro", "").strip().splitlines() or ["(empty)"])[0]
            return "▶ " + first[:14]
        return ""

    # ------------------------------------------------------------- UI
    def _build(self):
        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="Profile:").pack(side="left")
        self.pvar = tk.StringVar(value=self.data["active"])
        self.pbox = ttk.Combobox(top, textvariable=self.pvar, state="readonly", width=18,
                                 values=list(self.data["profiles"]))
        self.pbox.pack(side="left", padx=6)
        self.pbox.bind("<<ComboboxSelected>>", lambda e: self.switch_profile(self.pvar.get()))
        for t, f in (("New", self.p_new), ("Duplicate", self.p_dup), ("Rename", self.p_rename),
                     ("Delete", self.p_del), ("Import…", self.p_import), ("Export…", self.p_export)):
            ttk.Button(top, text=t, width=9, command=f).pack(side="left", padx=2)
        self.autostart = tk.BooleanVar(value=autostart_get())
        ttk.Checkbutton(top, text="Start with Windows", variable=self.autostart,
                        command=lambda: autostart_set(self.autostart.get())).pack(side="right")
        self.tray_var = tk.BooleanVar(value=self.data["settings"].get("tray", True))
        ttk.Checkbutton(top, text="Close to tray (keep macros running)", variable=self.tray_var,
                        command=self._tray_pref).pack(side="right", padx=12)

        bar = ttk.Frame(self, padding=10)
        bar.pack(side="bottom", fill="x")
        body = ttk.Frame(self, padding=(10, 0))
        body.pack(fill="both", expand=True)

        left = ttk.Frame(body)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Click a key to program it", foreground="#666").pack(anchor="w")
        self.cv = tk.Canvas(left, width=4 * 92 + 8, height=6 * 80 + 8, highlightthickness=0, bg="#f6f7f9")
        self.cv.pack(pady=4)
        self.cv.bind("<Button-1>", self._click)
        leg = ttk.Frame(left)
        leg.pack(anchor="w")
        for t, c in (("default", COL["default"]), ("sends key", COL["key"]), ("macro", COL["macro"])):
            tk.Label(leg, text=" " + t + " ", bg=c, font=("Segoe UI", 8)).pack(side="left", padx=2)
        self.identify = tk.BooleanVar(value=True)
        ttk.Checkbutton(left, text="Press a key on the pad to select it here", variable=self.identify).pack(anchor="w", pady=(8, 0))
        ttk.Label(left, text="Key tester ([PAD] = came from the KB21):", foreground="#666").pack(anchor="w", pady=(6, 0))
        self.log = tk.Listbox(left, height=5, font=("Consolas", 9), activestyle="none")
        self.log.pack(fill="x")

        right = ttk.Frame(body, padding=(14, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)
        self.lbl = ttk.Label(right, text="", font=("Segoe UI", 13, "bold"))
        self.lbl.pack(anchor="w")
        mf = ttk.Frame(right)
        mf.pack(anchor="w", pady=4)
        self.mode = tk.StringVar(value="default")
        for t, v in (("Default", "default"), ("Send another key", "key"), ("Macro", "macro")):
            ttk.Radiobutton(mf, text=t, value=v, variable=self.mode, command=self._mode_changed).pack(side="left", padx=(0, 12))
        kf = ttk.Frame(right)
        kf.pack(anchor="w")
        ttk.Label(kf, text="Key to send:").pack(side="left")
        self.keyname = tk.StringVar()
        self.keybox = ttk.Combobox(kf, textvariable=self.keyname, width=14,
                                   values=sorted(USAGE_NAMES, key=lambda s: (len(s), s)))
        self.keybox.pack(side="left", padx=6)
        self.keybox.bind("<<ComboboxSelected>>", lambda e: self._commit())
        self.keybox.bind("<FocusOut>", lambda e: self._commit())
        ttk.Label(kf, text="   Macro runs:").pack(side="left")
        self.runmode = tk.StringVar(value="once")
        self.runbox = ttk.Combobox(kf, textvariable=self.runmode, width=16, state="readonly",
                                   values=["once", "repeat while held", "toggle on/off"])
        self.runbox.pack(side="left", padx=6)
        self.runbox.bind("<<ComboboxSelected>>", lambda e: self._commit())

        tb = ttk.Frame(right)
        tb.pack(fill="x", pady=(8, 2))
        self.recbtn = ttk.Button(tb, text="●  Record", width=12, command=self._toggle_rec)
        self.recbtn.pack(side="left")
        self.recmouse = tk.BooleanVar(value=True)
        ttk.Checkbutton(tb, text="mouse", variable=self.recmouse).pack(side="left", padx=4)
        ttk.Button(tb, text="▶  Test", width=8, command=self._test).pack(side="left", padx=4)
        self.insbtn = ttk.Menubutton(tb, text="Insert ▾")
        m = tk.Menu(self.insbtn, tearoff=0)
        for label, snip in (("Key combo", "tap ctrl+c"), ("Type text", "text Hello!"), ("Delay", "delay 250"),
                            ("Mouse click", "click left"), ("Scroll", "scroll -3"),
                            ("Loop block", "repeat 5\n  tap down\n  delay 100\nend"),
                            ("Run program", "run notepad.exe"), ("Open URL", "url https://"),
                            ("Volume up", "tap volumeup"), ("Play/pause", "tap playpause")):
            m.add_command(label=label, command=lambda s=snip: self._insert(s))
        self.insbtn["menu"] = m
        self.insbtn.pack(side="left")
        ttk.Button(tb, text="Clear", width=7, command=lambda: (self.txt.delete("1.0", "end"), self._commit())).pack(side="left", padx=4)
        ttk.Button(tb, text="Help", width=7, command=lambda: messagebox.showinfo("Macro commands", HELP)).pack(side="right")
        self.txt = tk.Text(right, font=("Consolas", 11), undo=True, height=12, relief="solid", bd=1)
        self.txt.pack(fill="both", expand=True)
        self.txt.bind("<KeyRelease>", lambda e: self._commit())

        ttk.Button(bar, text="Apply to device", command=self.apply).pack(side="left")
        ttk.Button(bar, text="Read from device", command=self.read_device).pack(side="left", padx=6)
        ttk.Button(bar, text="Factory reset device", command=self.factory_reset).pack(side="left")
        self.status = ttk.Label(bar, text="", foreground="#444")
        self.status.pack(side="left", padx=14)

    # ------------------------------------------------------------- keypad canvas
    def _rect(self, i):
        c, r, *span = LAYOUT[i]
        cs, rs = (span + [1, 1])[:2]
        return 4 + c * 92, 4 + r * 80, 4 + (c + cs) * 92 - 6, 4 + (r + rs) * 80 - 6

    def _redraw(self):
        self.cv.delete("all")
        for i in LAYOUT:
            x0, y0, x1, y1 = self._rect(i)
            c = self.keys.get(str(i), {"mode": "default"})
            fixed = self.fr[i * 3] != 0x20
            fill = COL["fixed"] if fixed else COL[c["mode"]]
            self.cv.create_rectangle(x0, y0, x1, y1, fill=fill, outline="#2563eb" if i == self.sel else "#9aa1ab",
                                     width=3 if i == self.sel else 1)
            self.cv.create_text((x0 + x1) // 2, y0 + 22, text=key_label(i, self.fr), font=("Segoe UI", 11, "bold"))
            self.cv.create_text((x0 + x1) // 2, y0 + 48, text=self._summary(i), font=("Segoe UI", 8),
                                width=x1 - x0 - 6)

    def _click(self, e):
        for i in LAYOUT:
            x0, y0, x1, y1 = self._rect(i)
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                self.select(i)
                return

    def select(self, i):
        self.sel = i
        fixed = self.fr[i * 3] != 0x20
        c = self.cfg(i)
        self.lbl.config(text=f"Key {i}: {key_label(i, self.fr)}" + ("   (Fn - fixed)" if fixed else ""))
        self.mode.set("default" if fixed else c["mode"])
        self.keyname.set(c.get("key", ""))
        self.runmode.set(c.get("run", "once"))
        self.txt.config(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", c.get("macro", ""))
        self._mode_changed(commit=False)
        self._redraw()

    def _mode_changed(self, commit=True):
        fixed = self.sel is not None and self.fr[self.sel * 3] != 0x20
        m = "default" if fixed else self.mode.get()
        self.keybox.config(state="normal" if m == "key" else "disabled")
        self.runbox.config(state="readonly" if m == "macro" else "disabled")
        self.txt.config(state="normal" if m == "macro" else "disabled", bg="white" if m == "macro" else "#eee")
        if commit:
            self._commit()

    def _commit(self):
        if self.sel is None or self.fr[self.sel * 3] != 0x20:
            return
        c = self.cfg(self.sel)
        c["mode"] = self.mode.get()
        c["key"] = self.keyname.get().strip().lower()
        c["run"] = self.runmode.get()
        if self.txt.cget("state") == "normal":
            c["macro"] = self.txt.get("1.0", "end").rstrip("\n")
        self.save()
        self._redraw()

    def _insert(self, snip):
        if self.mode.get() != "macro":
            self.mode.set("macro")
            self._mode_changed()
        self.txt.insert("end", ("" if self.txt.get("1.0", "end").strip() == "" else "\n") + snip)
        self._commit()

    # ------------------------------------------------------------- profiles
    def switch_profile(self, name, apply=True):
        self.data["active"] = name
        self.pvar.set(name)
        self.save()
        self.select(self.sel or 0)
        if apply:
            self.apply(quiet=True)

    def _refresh_profiles(self):
        self.pbox["values"] = list(self.data["profiles"])

    def p_new(self):
        n = simpledialog.askstring("New profile", "Name:", parent=self)
        if n and n not in self.data["profiles"]:
            self.data["profiles"][n] = {"keys": {}}
            self._refresh_profiles()
            self.switch_profile(n)

    def p_dup(self):
        n = simpledialog.askstring("Duplicate profile", "New name:", parent=self)
        if n and n not in self.data["profiles"]:
            self.data["profiles"][n] = json.loads(json.dumps(self.data["profiles"][self.data["active"]]))
            self._refresh_profiles()
            self.switch_profile(n)

    def p_rename(self):
        old = self.data["active"]
        n = simpledialog.askstring("Rename profile", "New name:", initialvalue=old, parent=self)
        if n and n != old and n not in self.data["profiles"]:
            self.data["profiles"][n] = self.data["profiles"].pop(old)
            self.data["active"] = n
            self._refresh_profiles()
            self.pvar.set(n)
            self.save()

    def p_del(self):
        if len(self.data["profiles"]) < 2:
            return messagebox.showinfo("Delete", "You need at least one profile.")
        old = self.data["active"]
        if messagebox.askyesno("Delete", f"Delete profile '{old}'?"):
            del self.data["profiles"][old]
            self._refresh_profiles()
            self.switch_profile(next(iter(self.data["profiles"])))

    def p_export(self):
        f = filedialog.asksaveasfilename(defaultextension=".json", initialfile=self.data["active"] + ".kb21.json")
        if f:
            json.dump(self.data["profiles"][self.data["active"]], open(f, "w"), indent=1)

    def p_import(self):
        f = filedialog.askopenfilename(filetypes=[("KB21 profile", "*.json")])
        if f:
            try:
                p = json.load(open(f))
                assert "keys" in p
            except Exception:
                return messagebox.showerror("Import", "Not a KB21 profile file.")
            n = os.path.basename(f).replace(".kb21.json", "").replace(".json", "")
            while n in self.data["profiles"]:
                n += "*"
            self.data["profiles"][n] = p
            self._refresh_profiles()
            self.switch_profile(n)

    # ------------------------------------------------------------- events / macros
    def _pump(self):
        try:
            while True:
                ev = self.q.get_nowait()
                if ev[0] == "raw":
                    self._raw(*ev[1:])
                else:
                    self._trigger(ev[1], ev[2])
        except queue.Empty:
            pass
        self.after(30, self._pump)

    def _scan_map(self):
        """(scancode, extended) -> key index, using what the pad is currently programmed to send."""
        try:
            reg = self.build_region()
        except Exception:
            reg = self.fr
        out = {}
        for i in LAYOUT:
            u = reg[i * 3 + 2]
            if reg[i * 3] != 0x20:
                continue
            name = USAGE_BY_CODE.get(u) or (f"f{u - 0x68 + 13}" if 0x68 <= u <= 0x73 else None)
            if name == "kpenter":
                out[(0x1C, True)] = i
            elif name in VK:
                v = VK[name]
                out[(u32.MapVirtualKeyW(v, 0), v in EXT)] = i
        return out

    def _raw(self, vk, sc, ext, down, pad):
        name = VK_NAME.get(vk, hex(vk))
        self.log.insert("end", f"{'[PAD] ' if pad else '      '}{'↓' if down else '↑'} {name}")
        if pad:
            self.log.itemconfig("end", fg="#c2410c" if down else "#999")
        if self.log.size() > 80:
            self.log.delete(0)
        self.log.see("end")
        if pad and down and self.identify.get():
            i = self._scan_map().get((sc, ext))
            if i is not None:
                self.select(i)
                self.status.config(text=f"Pad key {i} ({key_label(i, self.fr)}) pressed - the pad is talking to this PC.")

    def _trigger(self, slot, down):
        inv = {v: k for k, v in self._slots().items()}
        if slot not in inv:
            return
        idx = inv[slot]
        c = self.keys[str(idx)]
        if down:
            self.status.config(text=f"▶ Key {idx} ({key_label(idx, self.fr)}) triggered its macro.")
        mode = c.get("run", "once")
        running = idx in self.runners and self.runners[idx][1].is_alive()
        if mode == "once":
            if down and not running:
                self._start(idx, c.get("macro", ""), False)
        elif mode == "repeat while held":
            if down and not running:
                self._start(idx, c.get("macro", ""), True)
            elif not down and running:
                self.runners[idx][0].stop.set()
        else:  # toggle
            if down:
                if running:
                    self.runners[idx][0].stop.set()
                else:
                    self._start(idx, c.get("macro", ""), True)

    def _start(self, idx, text, loop):
        try:
            items = compile_macro(text)
        except Exception as e:
            self.status.config(text=f"Macro error: {e}")
            return
        r = Runner()

        def work():
            try:
                while True:
                    r.run(items)
                    if not loop or r.stop.is_set() or not items:
                        break
                    if r.sleep(0.005):
                        break
            except Exception as e:
                self.q.put(("key", 0, False))
                print("macro error", e)
            finally:
                r.release_all()

        t = threading.Thread(target=work, daemon=True)
        self.runners[idx] = (r, t)
        t.start()

    def _test(self):
        if self.sel is None:
            return
        self.status.config(text="Testing in 2 s - click where it should type...")
        text = self.txt.get("1.0", "end")

        def go():
            self.status.config(text="")
            self._start(-1, text, False)
        self.after(2000, go)

    def _toggle_rec(self):
        if self.sel is None or self.mode.get() != "macro":
            return messagebox.showinfo("Record", "Select a key and choose Macro first.")
        e = self.engine
        if not e.recording:
            e.rec, e.t_last, e.rec_mouse, e.recording = [], time.time(), self.recmouse.get(), True
            self.recbtn.config(text="■  Stop")
            self.status.config(text="● Recording... do your keystrokes / clicks, then press Stop.")
        else:
            e.recording = False
            while e.rec and e.rec[-1].startswith("delay"):
                e.rec.pop()
            # drop the final click on the Stop button itself
            while e.rec and (e.rec[-1].startswith(("mouseup", "mousedown", "move"))):
                e.rec.pop()
            new = compress(e.rec)
            cur = self.txt.get("1.0", "end").rstrip("\n")
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", (cur + "\n" if cur else "") + new)
            self.recbtn.config(text="●  Record")
            self.status.config(text=f"Recorded {len(e.rec)} events.")
            self._commit()

    # ------------------------------------------------------------- device
    def build_region(self):
        reg = bytearray(self.fr)
        slots = self._slots()
        if len(slots) > len(TRIGGER_USAGES):
            raise ValueError("More than 12 macro keys - the limit is 12.")
        for i in range(NKEYS):
            if self.fr[i * 3] != 0x20:
                continue
            c = self.keys.get(str(i), {"mode": "default"})
            if c["mode"] == "key":
                name = c.get("key", "")
                if name not in USAGE_NAMES:
                    raise ValueError(f"key {i}: unknown key '{name}'")
                reg[i * 3:i * 3 + 3] = bytes([0x20, 0, USAGE_NAMES[name]])
            elif c["mode"] == "macro":
                compile_macro(c.get("macro", ""))
                reg[i * 3:i * 3 + 3] = bytes([0x20, 0, TRIGGER_USAGES[slots[i]]])
        return bytes(reg)

    def _write(self, region):
        pad = dev.Pad()
        cur = pad.read_all()
        dev.backup(cur)
        pad.write_region(region)
        after = pad.read_all()
        return after[dev.REGION_OFF:dev.REGION_OFF + dev.REGION_LEN] == region

    def apply(self, quiet=False):
        try:
            ok = self._write(self.build_region())
            self.status.config(text="✔ Applied and verified on the device." if ok else "✘ Write did not verify!")
        except SystemExit as e:
            self.status.config(text=str(e))
        except Exception as e:
            (self.status.config(text=f"Apply failed: {e}") if quiet else messagebox.showerror("Apply failed", str(e)))

    def read_device(self):
        """Import what is currently on the device into this profile (plain keys only)."""
        try:
            pad = dev.Pad()
            reg = pad.read_all()[dev.REGION_OFF:dev.REGION_OFF + dev.REGION_LEN]
        except BaseException as e:
            return messagebox.showerror("Read failed", str(e))
        n = 0
        for i in range(NKEYS):
            if self.fr[i * 3] != 0x20:
                continue
            u = reg[i * 3 + 2]
            if u != self.fr[i * 3 + 2] and u in USAGE_BY_CODE:
                self.keys[str(i)] = {"mode": "key", "key": USAGE_BY_CODE[u]}
                n += 1
        self.save()
        self.select(self.sel or 0)
        self.status.config(text=f"Imported {n} changed keys from the device.")

    def factory_reset(self):
        if messagebox.askyesno("Factory reset", "Write the original key table back to the device?\n"
                               "(Your profiles are kept.)"):
            try:
                ok = self._write(self.fr)
                self.status.config(text="Device restored to factory." if ok else "Restore did not verify!")
            except BaseException as e:
                messagebox.showerror("Reset failed", str(e))

    # ------------------------------------------------------------- tray
    def _tray_pref(self):
        self.data["settings"]["tray"] = self.tray_var.get()
        self.save()

    def _make_tray(self):
        import pystray
        from PIL import Image, ImageDraw
        im = Image.new("RGBA", (64, 64), (37, 99, 235, 255))
        d = ImageDraw.Draw(im)
        for r in range(3):
            for c in range(3):
                d.rectangle([8 + c * 17, 8 + r * 17, 20 + c * 17, 20 + r * 17], fill="white")

        def profiles_menu():
            return [pystray.MenuItem(n, (lambda n=n: self.after(0, self.switch_profile, n)),
                                     checked=(lambda item, n=n: self.data["active"] == n), radio=True)
                    for n in self.data["profiles"]]
        menu = pystray.Menu(pystray.MenuItem("Open KB21 Studio", lambda: self.after(0, self._show), default=True),
                            pystray.MenuItem("Profile", pystray.Menu(lambda: profiles_menu())),
                            pystray.MenuItem("Quit", lambda: self.after(0, self._quit)))
        self.tray = pystray.Icon("kb21", im, "KB21 Studio", menu)
        self.tray.run_detached()

    def _hide(self):
        if not self.tray:
            try:
                self._make_tray()
            except Exception as e:
                print("tray unavailable", e)
                return self.iconify()
        self.withdraw()

    def _show(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def _close(self):
        if self.tray_var.get():
            self._hide()
        else:
            self._quit()

    def _quit(self):
        for r, _ in self.runners.values():
            r.stop.set()
        self.engine.stop()
        if self.tray:
            self.tray.stop()
        self.destroy()


def single_instance():
    h = k32.CreateMutexW(None, False, "Local\\KB21StudioSingleton")
    return ctypes.get_last_error() != 183, h  # 183 = ALREADY_EXISTS


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        print(compile_macro("tap ctrl+c\nrepeat 2\n click left 10 20\nend\ntext hi"))
        print(compress(["move 5 6", "mousedown left", "mouseup left", "down a", "up a", "delay 50"]))
        print([key_label(i, factory_region()) for i in range(NKEYS)])
        sys.exit()
    ok, _mutex = single_instance()
    if not ok:
        sys.exit("KB21 Studio is already running (check the tray).")
    App(minimized="--minimized" in sys.argv).mainloop()
