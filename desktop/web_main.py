"""Single-instance Windows desktop shell with the original Cairn graph UI."""

import ctypes
import os
import sys
import time
from pathlib import Path

import webview

from core import APP_TITLE, bundled_payload, data_root, ensure_runtime, migrate_legacy_storage, output_root, runtime_root, storage_root
from single_instance import SingleInstance
from web_host import DesktopHost
from window_lifecycle import install_window_lifecycle


def browser_preview():
    """Run the packaged UI on loopback with a separate local preview notebook."""
    import msvcrt
    root = storage_root() / "BrowserPreview"
    os.environ["CAIRN_DESKTOP_STORAGE_ROOT"] = str(root)
    root.mkdir(parents=True, exist_ok=True)
    address = root / "browser-url.txt"
    with (root / "browser.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        ensure_runtime(bundled_payload(), runtime_root())
        data_root().mkdir(exist_ok=True)
        output_root().mkdir(exist_ok=True)
        host = DesktopHost()
        host.start()
        try:
            address.write_text(host.url, encoding="ascii")
            while address.exists():
                time.sleep(0.5)
        finally:
            host.close()


def main(test_callback=None):
    single = SingleInstance(APP_TITLE)
    if single.already_running:
        single.focus_existing()
        single.close()
        return
    host = None
    try:
        migrate_legacy_storage(storage_root())
        ensure_runtime(bundled_payload(), runtime_root())
        data_root().mkdir(parents=True, exist_ok=True)
        output_root().mkdir(parents=True, exist_ok=True)
        host = DesktopHost()
        host.start()
        (storage_root() / "browser-url.txt").write_text(host.url, encoding="ascii")
        screen = webview.screens[0]
        width = min(1440, max(640, screen.width - 70))
        height = min(930, max(480, screen.height - 90))
        x = screen.x + (screen.width - width) // 2
        y = screen.y + (screen.height - height) // 2
        window = webview.create_window(APP_TITLE, host.url, width=width, height=height,
                                       x=x, y=y, screen=screen,
                                       min_size=(min(900, width), min(620, height)))
        def capture_primary():
            if window.get_current_url().rstrip("/") != host.url.rstrip("/"):
                return {"error": "请在工作区截图"}
            from screen_wp import grab_primary
            return grab_primary()
        window.expose(capture_primary)
        install_window_lifecycle(window, host, Path(__file__).resolve().parent / "assets" / "cairn.ico")
        single.listen(host.restore_window)
        host.service.action('check', {})
        def started():
            if test_callback:
                test_callback(window, host)
        webview.start(started, gui="edgechromium", private_mode=False,
                      icon=str(Path(__file__).resolve().parent / "assets" / "cairn.ico"),
                      storage_path=str(data_root() / "webview"))
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(None, f"桌面界面启动失败：{exc}\n请确认已安装 Microsoft Edge WebView2 Runtime。", APP_TITLE, 0x10)
        raise
    finally:
        if host:
            host.close()
            (storage_root() / "browser-url.txt").unlink(missing_ok=True)
        single.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--browser-preview"]:
        browser_preview()
    else:
        main()
