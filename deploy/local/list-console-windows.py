"""列出当前可见的控制台窗口（判断桌面上到底有几个黑框）。

Get-Process 的 MainWindowHandle 对控制台程序恒为 0（窗口属于 conhost），
所以必须枚举窗口类 ConsoleWindowClass。
"""

import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]

rows = []


def cb(hwnd, _lparam):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    if buf.value == "ConsoleWindowClass" and user32.IsWindowVisible(hwnd):
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title, 256)
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rows.append((pid.value, title.value))
    return True


user32.EnumWindows(EnumWindowsProc(cb), 0)

print(f"可见控制台窗口: {len(rows)}")
for pid, title in rows:
    mark = "  <== 很可能是本项目的服务" if any(
        k in title.lower() for k in ("zebra", "uvicorn", "vite", "python", "node")
    ) else ""
    print(f"  pid={pid} title={title!r}{mark}")
