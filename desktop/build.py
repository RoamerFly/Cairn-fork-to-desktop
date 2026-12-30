"""Build a one-file Windows launcher, portable archive and checksums."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import importlib.metadata
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
DESKTOP = Path(__file__).resolve().parent
ZIP_PATH = DESKTOP / "build" / "cairn-runtime.zip"
DIST_PATH = DESKTOP / "dist_windows"
PORTABLE_RUNTIME = DESKTOP / "build" / "inline" / "python"
VERSION_PATH = DESKTOP / "version.txt"
IGNORED_RUNTIME = ("__pycache__", "*.pyc", ".lock")


def version() -> str:
    text = VERSION_PATH.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", text):
        raise SystemExit(f"无效版本号：{VERSION_PATH} 应只包含 主.次.修订，例如 1.0.0")
    return text


def verify_version_resources() -> str:
    current = version()
    info = (DESKTOP / "version_info.txt").read_text(encoding="utf-8")
    expected = (f"StringStruct('FileVersion','{current}')", f"StringStruct('ProductVersion','{current}')",
                "filevers=(" + current.replace(".", ",") + ",0)")
    if not all(item in info for item in expected):
        raise SystemExit(f"version_info.txt 与 version.txt（{current}）不一致，请同步版本信息。")
    return current


def package_files() -> list[tuple[Path, str]]:
    files = [
        (ROOT / "LICENSE", "LICENSE"),
        (ROOT / "Dockerfile", "Dockerfile"),
        (ROOT / "dispatch.deepseek-codex.example.yaml", "dispatch.deepseek-codex.example.yaml"),
        (DESKTOP / "cairn-desktop.compose.yaml", "compose.yaml"),
        (ROOT / "cairn" / "pyproject.toml", "cairn/pyproject.toml"),
        (ROOT / "cairn" / "uv.lock", "cairn/uv.lock"),
    ]
    source_root = ROOT / "cairn" / "src"
    files.extend(
        (path, path.relative_to(ROOT).as_posix())
        for path in source_root.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    )
    return files


def build_payload() -> Path:
    ZIP_PATH.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(ZIP_PATH, "w", ZIP_DEFLATED) as archive:
        for source, target in package_files():
            archive.write(source, target)
        notices = ["Cairn desktop dependencies\n", "Source: https://github.com/RoamerFly/Cairn-fork-to-desktop\n"]
        for name in ("pywebview", "pythonnet", "clr_loader", "proxy_tools", "bottle", "typing_extensions", "PyYAML", "cffi", "pycparser"):
            try:
                distribution = importlib.metadata.distribution(name)
            except importlib.metadata.PackageNotFoundError:
                continue
            notices.append(f"\n{name} {distribution.version}\n")
            license_text = distribution.metadata.get("License")
            if license_text:
                notices.append(license_text + "\n")
            for item in distribution.files or []:
                if item.name.lower().startswith(("license", "copying")) and ".dist-info" in str(item):
                    file = distribution.locate_file(item)
                    if file.is_file():
                        notices.append(file.read_text(encoding="utf-8", errors="replace") + "\n")
        python_license = Path(sys.base_prefix) / "LICENSE.txt"
        if python_license.is_file():
            archive.write(python_license, "licenses/Python-LICENSE.txt")
        archive.writestr("licenses/THIRD_PARTY_NOTICES.txt", "\n".join(notices))
    return ZIP_PATH


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def remove_stale_portables(dist: Path, current_name: str) -> list[str]:
    """Delete portable archives from older versions so dist stays unambiguous."""
    removed = []
    for path in sorted(dist.glob("CairnDesktop-*-便携版.zip")):
        if path.name != current_name:
            path.unlink(missing_ok=True)
            removed.append(path.name)
    return removed


def clean_build_work(build_dir: Path) -> list[str]:
    """Remove PyInstaller intermediates after a successful build."""
    removed = []
    work = build_dir / "pyinstaller"
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
        removed.append(work.name)
    spec = build_dir / "CairnDesktop.spec"
    if spec.exists():
        spec.unlink(missing_ok=True)
        removed.append(spec.name)
    return removed


def write_checksums(dist: Path, names: list[str]) -> Path:
    target = dist / "SHA256SUMS.txt"
    lines = [f"{sha256_file(dist / name)}  {name}" for name in names if (dist / name).is_file()]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def build_portable(dist: Path, current: str) -> Path:
    python_dir = dist / "python"
    if not (python_dir / "python.exe").is_file():
        raise SystemExit("便携运行时缺失：请先执行 desktop/prepare_python.ps1，或把已发布便携包中的 python 目录解压到 desktop/build/inline/python。")
    archive_path = dist / f"CairnDesktop-{current}-便携版.zip"
    staged = archive_path.with_suffix(".zip.tmp")
    with ZipFile(staged, "w", ZIP_DEFLATED) as archive:
        archive.write(dist / "CairnDesktop.exe", "CairnDesktop.exe")
        if (dist / "capture_run.py").is_file():
            archive.write(dist / "capture_run.py", "capture_run.py")
        for path in sorted(python_dir.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix.lower() == ".pyc" or path.name == ".lock":
                continue
            archive.write(path, path.relative_to(dist).as_posix())
    os.replace(staged, archive_path)
    return archive_path


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    unknown = [item for item in args if item != "--keep-work"]
    if unknown:
        raise SystemExit("未知参数：" + " ".join(unknown) + "（可用参数：--keep-work）")
    keep_work = "--keep-work" in args
    if sys.platform != "win32":
        raise SystemExit("Build the Windows EXE on Windows.")
    current = verify_version_resources()
    if not (PORTABLE_RUNTIME / "python.exe").is_file():
        raise SystemExit(
            "缺少便携 Python 运行时：" + str(PORTABLE_RUNTIME) + "\n"
            "请先运行 desktop/prepare_python.ps1，或把已发布便携包中的 python 目录解压到 desktop/build/inline/python。"
        )
    payload = build_payload()
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--windowed",
            "--name",
            "CairnDesktop",
            "--version-file",
            str(DESKTOP / "version_info.txt"),
            "--icon",
            str(DESKTOP / "assets" / "cairn.ico"),
            "--distpath",
            str(DIST_PATH),
            "--workpath",
            str(payload.parent / "pyinstaller"),
            "--specpath",
            str(payload.parent),
            "--add-data",
            f"{payload};.",
            "--add-data",
            f"{DESKTOP / 'web'};web",
            "--add-data",
            f"{DESKTOP / 'assets'};assets",
            "--add-data",
            f"{DESKTOP / 'version.txt'};.",
            "--add-data",
            f"{DESKTOP / 'capture_run.py'};.",
            "--add-data",
            f"{DESKTOP / 'puzzle_steps.py'};.",
            "--add-data",
            f"{DESKTOP / 'sandbox_task.py'};.",
            "--collect-all",
            "webview",
            str(DESKTOP / "web_main.py"),
        ],
        cwd=ROOT,
        check=True,
    )
    shutil.copyfile(DESKTOP / "capture_run.py", DIST_PATH / "capture_run.py")
    shutil.copytree(PORTABLE_RUNTIME, DIST_PATH / "python", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(*IGNORED_RUNTIME))
    portable = build_portable(DIST_PATH, current)
    stale = remove_stale_portables(DIST_PATH, portable.name)
    checksums = write_checksums(DIST_PATH, ["CairnDesktop.exe", "capture_run.py", portable.name])
    if stale:
        print("已移除旧版便携包：" + "、".join(stale))
    if keep_work:
        print("已保留构建中间文件：" + str(payload.parent / "pyinstaller"))
    else:
        removed = clean_build_work(payload.parent)
        if removed:
            print("已清理构建中间文件：" + "、".join(removed))
    print(DIST_PATH / "CairnDesktop.exe")
    print(portable)
    print(checksums)


if __name__ == "__main__":
    main()
