"""A Windows named mutex guards the GUI process, and duplicate launches focus it."""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes


MUTEX_NAME = "Local\\CairnDesktopControlCenterSingleton"
RESTORE_EVENT_NAME = "Local\\CairnDesktopControlCenterRestore"
ERROR_ALREADY_EXISTS = 183
WAIT_OBJECT_0 = 0
SW_RESTORE = 9
SW_SHOW = 5


class SingleInstance:
    def __init__(self, window_title: str):
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CreateEventW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
        kernel32.CreateEventW.restype = wintypes.HANDLE
        kernel32.SetEvent.argtypes = (wintypes.HANDLE,)
        kernel32.SetEvent.restype = wintypes.BOOL
        kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        self._kernel32 = kernel32
        self.handle = kernel32.CreateMutexW(None, True, MUTEX_NAME)
        if not self.handle:
            raise OSError(ctypes.get_last_error(), "Could not create application mutex")
        self.already_running = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
        self.restore_event = kernel32.CreateEventW(None, False, False, RESTORE_EVENT_NAME)
        if not self.restore_event:
            kernel32.CloseHandle(self.handle)
            raise OSError(ctypes.get_last_error(), "Could not create restore event")
        self._stopped = threading.Event()
        self._listener = None
        self.window_title = window_title

    def listen(self, callback) -> None:
        def wait_for_restore():
            while not self._stopped.is_set():
                if self._kernel32.WaitForSingleObject(self.restore_event, 500) == WAIT_OBJECT_0:
                    if not self._stopped.is_set():
                        callback()
        self._listener = threading.Thread(target=wait_for_restore, daemon=True, name="cairn-single-instance")
        self._listener.start()

    def focus_existing(self) -> None:
        self._kernel32.SetEvent(self.restore_event)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
        user32.FindWindowW.restype = wintypes.HWND
        user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        user32.SetForegroundWindow.restype = wintypes.BOOL
        # The first process may still be constructing its window.
        for _ in range(20):
            window = user32.FindWindowW(None, self.window_title)
            if window:
                user32.ShowWindow(window, SW_SHOW)
                user32.ShowWindow(window, SW_RESTORE)
                user32.SetForegroundWindow(window)
                return
            time.sleep(0.1)

    def close(self) -> None:
        self._stopped.set()
        if self.restore_event:
            self._kernel32.SetEvent(self.restore_event)
        if self._listener:
            self._listener.join(timeout=2)
            self._listener = None
        if self.restore_event:
            self._kernel32.CloseHandle(self.restore_event)
            self.restore_event = None
        if self.handle:
            self._kernel32.CloseHandle(self.handle)
            self.handle = None
