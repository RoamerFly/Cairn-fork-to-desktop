"""Primary display capture for local reports in the foreground desktop app."""
import base64
import ctypes
from ctypes import wintypes
from datetime import datetime
import io
import os
from PIL import ImageGrab


def grab_primary():
    user = ctypes.windll.user32
    user.GetForegroundWindow.restype = wintypes.HWND
    user.FindWindowW.restype = wintypes.HWND
    user.MonitorFromWindow.restype = wintypes.HANDLE
    user.MonitorFromPoint.restype = wintypes.HANDLE
    user.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    previous = user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    try:
        hwnd = wintypes.HWND(user.GetForegroundWindow())
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        primary = user.MonitorFromPoint(wintypes.POINT(0, 0), 1)
        if pid.value != os.getpid() or user.MonitorFromWindow(hwnd, 2) != primary:
            return {"error": "请将 Cairn 放在主屏前台后再截图"}
        bar = wintypes.HWND(user.FindWindowW("Shell_TrayWnd", None))
        rect = wintypes.RECT()
        w, h = user.GetSystemMetrics(0), user.GetSystemMetrics(1)
        if (not bar or not user.IsWindowVisible(bar) or not user.GetWindowRect(bar, ctypes.byref(rect))
                or min(w, rect.right)-max(0, rect.left) < 12 or min(h, rect.bottom)-max(0, rect.top) < 12):
            return {"error": "请显示主屏任务栏和时钟后再截图"}
        image = ImageGrab.grab(all_screens=False)
        if user.GetForegroundWindow() != hwnd.value or image.size != (w, h):
            return {"error": "窗口或屏幕发生变化，请重新截图"}
        buf = io.BytesIO()
        image.save(buf, "PNG")
        if buf.tell() > 12 * 1024 * 1024:
            buf = io.BytesIO()
            image.convert("RGB").save(buf, "JPEG", quality=94, subsampling=0)
        ext = "png" if buf.getvalue().startswith(b"\x89PNG") else "jpg"
        return {"name": datetime.now().strftime("主屏-%Y%m%d-%H%M%S.") + ext,
                "data": base64.b64encode(buf.getvalue()).decode("ascii")}
    except OSError:
        return {"error": "无法读取主屏，请检查桌面状态"}
    finally:
        if previous:
            user.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous))
