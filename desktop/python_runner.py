"""User-initiated local Python runs. A temporary working directory is not a sandbox."""
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
import threading
import time
from datetime import datetime

from contest_tools import file_info, read_verified

TIMEOUT = 60
STREAM_LIMIT = 1024 * 1024
LIMIT_LABEL = "\n[超过 1 MiB，已截断]"
WINDOWS = os.name == "nt"


def interpreter():
    if getattr(sys, "frozen", False):
        local = Path(sys.executable).parent / "python" / "python.exe"
        if local.is_file():
            return str(local)
    else:
        return sys.executable
    for directory in os.get_exec_path():
        folder = Path(directory)
        if folder.is_absolute() and folder.name.lower() != "windowsapps":
            exe = folder / "python.exe"
            if exe.is_file():
                return str(exe.resolve())
    raise ValueError("未找到 Python，请使用含 python 目录的便携包。")


def checked_source(question, body):
    fields = {}
    for field, maximum in (("code", 100000), ("stdin", 100000), ("args", 8192), ("file_id", 32)):
        value = body.get(field, "")
        if not isinstance(value, str) or len(value) > maximum or "\0" in value:
            raise ValueError("代码或输入格式有误，代码和标准输入最多各 10 万字符")
        fields[field] = value
    if not fields["code"].strip():
        raise ValueError("请先输入 Python 代码")
    fid = fields["file_id"]
    if fid:
        meta = file_info(question, fid)
        name = meta["name"]
        if (not name or name in (".", "..") or name.endswith((" ", ".")) or
                name.casefold() == "main.py" or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or
                re.match(r"(?i)^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)", name)):
            raise ValueError("请重命名附件后再导入，脚本文件名 main.py 已保留")
        fields["filename"] = name
        fields["sha256"] = meta["sha256"]
    return fields


def environment():
    allowed = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA",
               "APPDATA", "HOMEDRIVE", "HOMEPATH", "HOME", "LANG", "LC_ALL", "SYSTEMDRIVE",
               "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PATHEXT", "COMSPEC")
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


class ProcessTree:
    """Keep child processes in a job, including when the main script exits first."""
    def __init__(self, proc, isolated=False):
        self.proc = proc
        if not WINDOWS:
            return
        import ctypes as ct
        from ctypes import wintypes as wt
        lib = ct.WinDLL("kernel32", use_last_error=True)
        lib.CreateJobObjectW.restype = wt.HANDLE
        lib.SetInformationJobObject.argtypes = (wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD)
        lib.AssignProcessToJobObject.argtypes = (wt.HANDLE, wt.HANDLE)
        lib.CloseHandle.argtypes = (wt.HANDLE,)
        self.lib = lib
        self.job = lib.CreateJobObjectW(None, None)
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, BasicLimitInformation.LimitFlags
        limits = ct.create_string_buffer(144 if ct.sizeof(ct.c_void_p) == 8 else 112)
        wt.DWORD.from_buffer(limits, 16).value = 0x2000
        if isolated:
            wt.DWORD.from_buffer(limits, 16).value |= 0x200
            ct.c_size_t.from_buffer(limits, 120 if ct.sizeof(ct.c_void_p)==8 else 100).value = 768*1024**2
        if not (self.job and lib.SetInformationJobObject(self.job, 9, limits, len(limits))
                and lib.AssignProcessToJobObject(self.job, int(proc._handle))):
            err = ct.get_last_error()
            if self.job:
                lib.CloseHandle(self.job)
            proc.kill()
            proc.wait()
            raise ValueError(f"无法管理 Python 子进程，系统错误 {err}")

    def close(self):
        if WINDOWS:
            self.lib.CloseHandle(self.job)
        else:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def execute(question, source, cancel):
    args = [x for x in source["args"].splitlines() if x]
    if source["file_id"]:
        args.append(source["filename"])
    command = ["-I", "-B", "-X", "utf8", "-u", "main.py", *args]
    inputs = source.get("filename", "无附件")
    if source.get("sha256"):
        inputs += " · SHA-256 " + source["sha256"]
    fields = dict(operation="Python", code=source["code"], input=inputs, stdin=source["stdin"],
                  args=source["args"], executed=datetime.now().astimezone().isoformat(timespec="milliseconds"),
                  command=subprocess.list2cmdline(["python", *command]), stdout="", stderr="",
                  dependencies="环境快照未完成")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    started = time.monotonic()
    try:
        exe = interpreter()
        with TemporaryDirectory(prefix="cairn-run-", ignore_cleanup_errors=True) as tmp:
            path = Path(tmp)
            if source["file_id"]:
                _, raw = read_verified(question, file_info(question, source["file_id"]))
                (path / source["filename"]).write_bytes(raw)
            (path / "main.py").write_bytes(source["code"].encode("utf8"))
            env = environment()
            runner = Path(__file__).with_name("capture_run.py")
            try:
                snapshot = subprocess.run([exe, "-I", "-B", "-X", "utf8", "-c",
                                           "import runpy,sys;print(runpy.run_path(sys.argv[1])['dependencies']())",
                                           str(runner)], cwd=tmp, env=env, stdin=subprocess.DEVNULL,
                                          capture_output=True, timeout=10, creationflags=flags)
            except subprocess.TimeoutExpired as exc:
                raise ValueError("Python 环境检查超时，请关闭占用资源的程序后重试。") from exc
            except OSError as exc:
                raise ValueError("无法启动 Python 解释器，请确认 Python 环境完整可用。") from exc
            if snapshot.returncode:
                raise ValueError("Python 环境检查失败：" + snapshot.stderr.decode("utf8", "replace")[:600])
            fields["dependencies"] = snapshot.stdout.decode("utf8", "replace").replace("\r\n", "\n").rstrip()
            if cancel.is_set():
                fields["status"] = "已停止"
                return fields
            # Pass stdin verbatim; the input file is never rewritten by the script.
            with TemporaryFile() as feed:
                feed.write(source["stdin"].encode("utf8"))
                feed.seek(0)
                proc = subprocess.Popen([exe, *command], stdin=feed, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, cwd=tmp, env=env, creationflags=flags,
                                        start_new_session=not WINDOWS)
                tree = ProcessTree(proc, source.get('isolated',False))
                overflow = threading.Event()

                def consume(pipe, name):
                    data = bytearray()
                    with pipe:
                        while True:
                            block = pipe.read1(65536)
                            if not block:
                                break
                            data.extend(block)
                            if len(data) > STREAM_LIMIT:
                                overflow.set()
                                break
                    fields[name] = bytes(data[:STREAM_LIMIT]).decode("utf8", "replace").replace("\r\n", "\n")
                    if len(data) > STREAM_LIMIT:
                        fields[name] += LIMIT_LABEL

                threads = [threading.Thread(target=consume, args=(getattr(proc, name), name), daemon=True)
                           for name in ("stdout", "stderr")]
                reason = ""
                try:
                    for thread in threads:
                        thread.start()
                    deadline = time.monotonic() + (25 if source.get('isolated') else TIMEOUT)
                    while proc.poll() is None:
                        if cancel.wait(.035):
                            reason = "已停止"
                            break
                        if overflow.is_set():
                            break
                        if time.monotonic() > deadline:
                            reason = "运行超时"
                            break
                finally:
                    tree.close()
                    proc.wait()
                    for thread in threads:
                        thread.join()
                fields["status"] = ("输出超限" if overflow.is_set() else reason or f"exit {proc.returncode}")
    except OSError:
        fields.update(status="启动失败", stderr="无法启动 Python 进程，请检查用户权限或系统资源。")
    except (ValueError, subprocess.SubprocessError) as exc:
        fields.update(status="启动失败", stderr=str(exc))
    finally:
        fields["elapsed"] = f"{time.monotonic() - started:.2f} s"
    return fields
