"""
GeminiQuotaHUD - Win32 原生交互助手 (基于 ctypes)
提供：
1. 全局热键注册与后台监听 (默认 Alt+J)
2. 浮窗鼠标穿透开关 (WS_EX_TRANSPARENT)
3. 前台全屏应用避让探测 (检测全屏游戏或视频自动隐藏浮窗)
"""

import ctypes
from ctypes import wintypes
import sys
import threading
import winreg
from pathlib import Path
from typing import Callable, Optional
from config_manager import get_base_dir

AUTO_START_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTO_START_VALUE_NAME = "GeminiQuotaHUD"

# ── 使用 use_last_error=True 以便正确获取 Windows 错误码 ──
user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

# ── 显式声明 RegisterHotKey / UnregisterHotKey 函数签名 ──
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
user32.RegisterHotKey.restype = wintypes.BOOL

user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL

user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, ctypes.c_uint, ctypes.c_uint]
user32.GetMessageW.restype = wintypes.BOOL

user32.PostThreadMessageW.argtypes = [wintypes.DWORD, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL

user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.TranslateMessage.restype = wintypes.BOOL

user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = ctypes.c_long  # LRESULT

user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long

user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND

user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int

user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(ctypes.c_long * 4)]
user32.GetWindowRect.restype = wintypes.BOOL

user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HANDLE

kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

# Win32 常量定义
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

MONITOR_DEFAULTTONEAREST = 2


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def parse_hotkey_string(hotkey_str: str):
    """解析如 'Alt+Q', 'Ctrl+Shift+Q' 等热键字符串"""
    parts = [p.strip().lower() for p in hotkey_str.split("+")]
    modifiers = MOD_NOREPEAT
    vk = 0x51  # 默认 'Q'

    for part in parts:
        if part in ("alt", "menu"):
            modifiers |= MOD_ALT
        elif part in ("ctrl", "control"):
            modifiers |= MOD_CONTROL
        elif part in ("shift",):
            modifiers |= MOD_SHIFT
        elif part in ("win", "super"):
            modifiers |= MOD_WIN
        elif len(part) == 1 and part.isalpha():
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit():
            f_num = int(part[1:])
            if 1 <= f_num <= 12:
                vk = 0x70 + (f_num - 1)
        elif part in ("space",):
            vk = 0x20

    return modifiers, vk


def set_window_click_through(hwnd: int, enable: bool):
    """开启或关闭指定窗口句柄的鼠标穿透"""
    if not hwnd:
        return
    try:
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if enable:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TRANSPARENT | WS_EX_LAYERED)
        else:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style & ~WS_EX_TRANSPARENT)
    except Exception as e:
        print(f"[Win32Helper] 设置鼠标穿透失败: {e}")


def is_foreground_fullscreen(exclude_hwnd: int = 0) -> bool:
    """
    探测当前处于焦点的窗口是否为全屏应用 (如全屏游戏或视频播放)。
    用于自动让位隐藏 HUD，避免遮挡游戏操作。
    """
    try:
        fg_hwnd = user32.GetForegroundWindow()
        if not fg_hwnd or fg_hwnd == exclude_hwnd:
            return False

        # 过滤桌面壳层程序
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(fg_hwnd, class_buf, 256)
        cls_name = class_buf.value
        if cls_name in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            return False

        # 获取窗口矩形大小
        win_rect = RECT()
        user32.GetWindowRect(fg_hwnd, ctypes.byref(win_rect))

        # 获取该窗口所在显示器的大小
        h_monitor = user32.MonitorFromWindow(fg_hwnd, MONITOR_DEFAULTTONEAREST)
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(h_monitor, ctypes.byref(mi)):
            m = mi.rcMonitor
            # 窗口四边完全覆盖显示器边缘
            if (win_rect.left <= m.left and 
                win_rect.top <= m.top and 
                win_rect.right >= m.right and 
                win_rect.bottom >= m.bottom):
                return True
    except Exception:
        pass
    return False


class GlobalHotkeyThread(threading.Thread):
    """全局热键后台监听线程"""
    def __init__(self, hotkey_str: str, on_triggered: Callable[[], None]):
        super().__init__(daemon=True)
        self.hotkey_str = hotkey_str
        self.on_triggered = on_triggered
        self.thread_id = None
        self._is_running = True
        self.hotkey_id = 1001

    def run(self):
        self.thread_id = kernel32.GetCurrentThreadId()
        modifiers, vk = parse_hotkey_string(self.hotkey_str)

        print(f"[Win32Helper] 正在注册全局热键 [{self.hotkey_str}] (modifiers=0x{modifiers:04X}, vk=0x{vk:02X}, hwnd=NULL 线程级)...")

        # 先尝试注销可能残留的同 ID 注册
        user32.UnregisterHotKey(None, self.hotkey_id)

        # 注册全局热键：hwnd=None 表示线程级注册
        success = user32.RegisterHotKey(None, self.hotkey_id, modifiers, vk)
        if not success:
            err_code = ctypes.get_last_error()
            print(f"[Win32Helper] ✗ 注册全局热键 [{self.hotkey_str}] 失败! Windows 错误码: {err_code}")
            return

        print(f"[Win32Helper] ✓ 全局热键 [{self.hotkey_str}] 注册成功！")

        msg = wintypes.MSG()
        try:
            while self._is_running and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                if msg.message == WM_HOTKEY and msg.wParam == self.hotkey_id:
                    print(f"[Win32Helper] 🔔 全局热键 [{self.hotkey_str}] 被触发!")
                    try:
                        self.on_triggered()
                    except Exception as e:
                        print(f"[Win32Helper] 热键回调执行异常: {e}")
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            user32.UnregisterHotKey(None, self.hotkey_id)
            print("[Win32Helper] 全局热键已注销。")

    def stop(self):
        self._is_running = False
        if self.thread_id:
            user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)


def get_auto_start_command() -> str:
    """
    生成写入 Windows 启动项注册表的命令行：
    - 打包单文件 .exe 运行时: "<sys.executable>"
    - 源码运行时: "<pythonw.exe>" "<main.py 绝对路径>"
    """
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'

    py_exe = Path(sys.executable).resolve()
    if py_exe.name.lower() == "pythonw.exe":
        pythonw_path = py_exe
    else:
        candidate = py_exe.parent / "pythonw.exe"
        if candidate.exists():
            pythonw_path = candidate
        else:
            base_candidate = Path(sys.base_prefix).resolve() / "pythonw.exe"
            pythonw_path = base_candidate if base_candidate.exists() else py_exe

    main_py = (get_base_dir() / "main.py").resolve()
    return f'"{pythonw_path}" "{main_py}"'


def is_auto_start_enabled() -> bool:
    """读取 HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run 中的 GeminiQuotaHUD 注册表状态"""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            AUTO_START_REG_PATH,
            0,
            winreg.KEY_READ,
        ) as key:
            val, _ = winreg.QueryValueEx(key, AUTO_START_VALUE_NAME)
            return bool(str(val).strip())
    except FileNotFoundError:
        return False
    except OSError as e:
        print(f"[Win32Helper] 读取开机自启注册表失败: {e}")
        return False


def set_auto_start(enable: bool) -> bool:
    """同步写入或删除 Windows 当前用户的开机自启注册表项 (无需管理员权限)"""
    try:
        if enable:
            cmd = get_auto_start_command()
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER,
                AUTO_START_REG_PATH,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                winreg.SetValueEx(key, AUTO_START_VALUE_NAME, 0, winreg.REG_SZ, cmd)
            print(f"[Win32Helper] ✓ 已启用开机自启: {cmd}")
        else:
            try:
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    AUTO_START_REG_PATH,
                    0,
                    winreg.KEY_SET_VALUE,
                ) as key:
                    try:
                        winreg.DeleteValue(key, AUTO_START_VALUE_NAME)
                        print("[Win32Helper] ✓ 已取消开机自启注册表项")
                    except FileNotFoundError:
                        pass
            except FileNotFoundError:
                pass
        return True
    except OSError as e:
        print(f"[Win32Helper] 更新开机自启注册表失败: {e}")
        return False
