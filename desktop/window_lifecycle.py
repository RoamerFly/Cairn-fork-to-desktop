"""Windows tray integration and orderly desktop shutdown."""

from __future__ import annotations

import json
import ctypes
import threading
import time
from pathlib import Path

from core import data_root


def install_window_lifecycle(window, host, icon_path: Path) -> None:
    from System import Action, EventHandler
    from System.Drawing import Icon
    from System.Windows.Forms import (
        ContextMenuStrip, FormWindowState, NotifyIcon, ToolStripMenuItem,
    )

    tray_ref = [None]
    tray_icon_ref = [None]
    exiting = threading.Event()
    exit_requested = threading.Lock()

    def execute_script(script):
        on_ui(lambda: window.native.webview.CoreWebView2.ExecuteScriptAsync(script))

    def raise_window():
        def show():
            native = window.native
            native.Show()
            if native.WindowState == FormWindowState.Minimized:
                native.WindowState = FormWindowState.Normal
            native.TopMost = True
            native.BringToFront()
            native.Activate()
            ctypes.windll.user32.SetForegroundWindow(native.Handle.ToInt64())
        on_ui(show)

    def dismiss_close_dialog():
        on_ui(lambda: setattr(window.native, "TopMost", False))

    def pick_folder(initial: str = "") -> str:
        """Run the native folder picker on the UI thread; return "" when cancelled."""
        result = {"path": "", "error": ""}

        def choose():
            try:
                from webview import FileDialog
                picked = window.create_file_dialog(FileDialog.FOLDER, directory=initial or "")
                if picked:
                    result["path"] = str(picked[0] if isinstance(picked, (list, tuple)) else picked)
            except Exception as exc:  # noqa: BLE001 - surface the message to the page
                result["error"] = str(exc)

        native = window.native
        if native.InvokeRequired:
            native.Invoke(Action(choose))
        else:
            choose()
        if result["error"]:
            raise RuntimeError("无法打开文件夹选择器：" + result["error"])
        return result["path"]

    def on_ui(callback):
        native = window.native
        if native.InvokeRequired:
            native.BeginInvoke(Action(callback))
        else:
            callback()

    def restore_window(_sender=None, _event=None):
        def show():
            if tray_ref[0]:
                tray_ref[0].Visible = False
            window.show()
            window.restore()
            window.native.TopMost = False
            window.native.BringToFront()
            window.native.Activate()
            ctypes.windll.user32.SetForegroundWindow(window.native.Handle.ToInt64())
        on_ui(show)

    def minimize_to_tray():
        def hide():
            if tray_ref[0] is None:
                return
            tray_ref[0].Visible = True
            window.native.TopMost = False
            window.hide()
        on_ui(hide)

    def exit_application():
        if not exit_requested.acquire(blocking=False):
            return
        raise_window()
        execute_script("window.showCloseProgress && window.showCloseProgress()")
        def shutdown():
            try:
                # Cancel a pull/build before stopping services. Do not leave the
                # shutdown dialog waiting forever for an unresponsive command.
                if host.service.busy:
                    host.service.cancel_operation()
                deadline = time.monotonic() + 20
                while host.service.busy and time.monotonic() < deadline:
                    time.sleep(0.25)
                if host.service.busy:
                    raise RuntimeError("当前操作在 20 秒内未停止。请检查运行日志。")
                if exiting.is_set():
                    return
                host.service.stop()
                if host.service.status()["server"]:
                    raise RuntimeError("服务停止后仍可访问，请在“运行环境”弹窗检查运行状态。")
            except Exception as exc:
                message = str(exc)
                script = "window.closeFailed(" + json.dumps(message, ensure_ascii=False) + ")"
                execute_script(script)
                exit_requested.release()
                return
            if exiting.is_set():
                return
            exiting.set()
            def close():
                if tray_ref[0]:
                    tray_ref[0].Visible = False
                    tray_ref[0].Dispose()
                    tray_ref[0] = None
                if tray_icon_ref[0]:
                    tray_icon_ref[0].Dispose()
                    tray_icon_ref[0] = None
                window.destroy()
            on_ui(close)
        threading.Thread(target=shutdown, daemon=True, name="cairn-desktop-shutdown").start()

    def force_exit_application():
        exiting.set()
        on_ui(window.destroy)

    def read_close_preferences():
        path = data_root() / "ui.json"
        try:
            preferences = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            preferences = {}
        if not isinstance(preferences, dict):
            preferences = {}
        behavior = preferences.get("close_behavior")
        return {"remember_close": preferences.get("remember_close") is True,
                "close_behavior": behavior if behavior in ("ask", "exit", "tray") else "ask"}

    def handle_close_request():
        if exit_requested.locked():
            raise_window()
            execute_script("window.showCloseProgress && window.showCloseProgress()")
            return False
        preferences = read_close_preferences()
        choice = preferences.get("close_behavior", "ask")
        if preferences.get("remember_close") and choice == "tray":
            minimize_to_tray()
        else:
            raise_window()
            execute_script("window.showCloseDialog && window.showCloseDialog()")
        return False

    def on_closing(_window=None):
        if exiting.is_set() or getattr(host, "test_force_close", False):
            return True
        return handle_close_request()

    def on_closed(_window=None):
        if tray_ref[0]:
            tray_ref[0].Visible = False
            tray_ref[0].Dispose()
            tray_ref[0] = None
        if tray_icon_ref[0]:
            tray_icon_ref[0].Dispose()
            tray_icon_ref[0] = None

    def initialize_tray():
        tray = NotifyIcon()
        icon = Icon(str(icon_path))
        tray.Icon = icon
        tray.Text = "Cairn 桌面版"
        menu = ContextMenuStrip()
        restore = ToolStripMenuItem("打开 Cairn")
        exit_item = ToolStripMenuItem("退出并停止服务")
        menu.Items.Add(restore)
        menu.Items.Add(exit_item)
        tray.ContextMenuStrip = menu
        restore.Click += EventHandler(restore_window)

        def prompt_exit(_sender=None, _event=None):
            tray.Visible = False
            raise_window()
            execute_script("window.showCloseDialog && window.showCloseDialog()")

        exit_item.Click += EventHandler(prompt_exit)
        tray.DoubleClick += EventHandler(restore_window)
        tray_ref[0] = tray
        tray_icon_ref[0] = icon
        # A second EXE instance restores the hidden window through Win32,
        # bypassing restore_window(). Keep the tray state in sync in that case.
        def on_visibility_changed(_sender, _event):
            if window.native.Visible:
                tray.Visible = False
        window.native.VisibleChanged += EventHandler(on_visibility_changed)

    def on_shown(_window=None):
        if tray_ref[0] is None:
            on_ui(initialize_tray)

    window.events.shown += on_shown
    window.events.closing += on_closing
    window.events.closed += on_closed
    host.minimize_to_tray = minimize_to_tray
    host.restore_window = restore_window
    host.dismiss_close_dialog = dismiss_close_dialog
    host.pick_folder = pick_folder
    host.exit_application = exit_application
    host.force_exit_application = force_exit_application
