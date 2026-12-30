# 构建与发布

桌面版在 Windows x64 上构建为单文件 EXE 与便携压缩包。构建只读取源码与 `desktop/version.txt`，不读取也不会覆盖 EXE 同级的 `CairnDesktopData` 用户数据。日常使用说明见 [README](README.md)，原理与测试见 [开发与测试](DEVELOPMENT.md)。

## 准备便携 Python 运行时

便携包内嵌一套独立的 Python 3.11 运行时，用于本机解谜、数据分析与 Python 工作台。首次构建前在干净的 Windows x64 构建机执行 `desktop\prepare_python.ps1`：

- 下载 Python 3.11.9 embeddable 包并校验 SHA256，解压到 `desktop\build\inline\python`；
- 校验 `python.exe` 的数字签名；
- 用 `uv` 安装便携依赖（pydantic-monty 1.7.0、pillow 13.0.0、numpy 2.4.6、zxing-cpp 3.2.2、libarchive-c 5.3、typing_extensions、winrt-* 等，与 `requirements-dev.txt` 保持一致）；
- 写入 `python311._pth` 并通过导入自检。

已发布便携包里的 `python` 目录也可以直接复用：解压到 `desktop\build\inline\python` 即可。`desktop\build\` 整体已在 `.gitignore` 中，不随仓库分发。

## 一键构建

在 Windows 上双击 `desktop\build_windows.bat`，或在仓库根目录运行：

```powershell
desktop\build_windows.bat
```

脚本会：

1. 若不存在 `desktop\build\.venv`，用系统 `python` 或 `py -3` 创建构建虚拟环境；
2. 按 `desktop\requirements-dev.txt` 安装 PyInstaller 6.22.3、pywebview 6.2.1、PyYAML、拼图运行时依赖与 pytest，并断言 pywebview 版本；
3. 调用 `desktop\build.py` 完成打包。

构建前请退出正在运行的桌面程序（包括托盘进程），以便覆盖旧 EXE。Windows EXE 须在 Windows 上构建。也可以直接运行 `build.py`（例如 `PYTHONUTF8=1 desktop\build\.venv\Scripts\python.exe desktop\build.py`），同样会先校验版本与运行时。

## 构建产物

`build.py` 一次产出到 `desktop\dist_windows\`：

| 产物 | 说明 |
|---|---|
| `CairnDesktop.exe` | PyInstaller 单文件程序，内嵌 `desktop\web` 页面资源与 Python 模块 |
| `CairnDesktop-<版本>-便携版.zip` | 便携包，含 `CairnDesktop.exe`、`capture_run.py` 与 `python\` 运行时 |
| `SHA256SUMS.txt` | 上述两个文件的 SHA-256 校验和 |

缺少 `desktop\build\inline\python` 时 `build.py` 会直接报错并提示先运行 `prepare_python.ps1`（或从已发布便携包解压 `python` 目录），不会静默生成缺运行时的包。版本号统一由 `desktop\version.txt` 提供，并注入页面与 EXE 元数据；构建时会校验 `desktop\version_info.txt` 与之一致，不一致即中止。

发布前可核对校验和与压缩包完整性：

```powershell
Get-Content desktop\dist_windows\SHA256SUMS.txt
Get-FileHash -Algorithm SHA256 desktop\dist_windows\CairnDesktop.exe
python -m zipfile --test desktop\dist_windows\CairnDesktop-<版本>-便携版.zip
```

构建成功后会自动清理本次生成的 `desktop\build\pyinstaller\` 中间目录与 `desktop\build\CairnDesktop.spec`，并移除 `dist_windows\` 中旧版本的 `CairnDesktop-*-便携版.zip`，避免与新产物混淆；需要保留中间文件排查打包问题时给 `build.py` 加上 `--keep-work`。构建失败时不会自动清理，便于检查日志。所有残留都是可重新生成的，不进入版本库（`desktop\build\` 已忽略）。

运行包保留原项目 `LICENSE`，构建时收集第三方依赖声明至 `app/licenses/THIRD_PARTY_NOTICES.txt`，并在可用时保留 Python 许可证。原图脚本仍使用仓库自带的资源，不依赖在线 CDN。

## 运行时与分发依赖

当前 EXE 是桌面界面与运行文件的分发包，仍依赖 Docker Desktop。首次使用需要下载 Worker 镜像并构建应用镜像；启动时检测到 Worker 镜像已安装会直接复用，只有缺失才拉取。可以预先导入镜像实现离线交付，但仍需 Docker，模型 API 仍需联网。首次构建会从 GHCR 下载应用基础镜像，镜像下载由 Docker Desktop 的代理设置控制（`Settings → Resources → Proxies`），详见 [README 设置与运行](README.md#设置与运行)。

上游也提供 `runtime.execution: local`，可使用主机已配置的 Agent CLI，免下载 Kali Worker 镜像。它需要主机安装运行依赖和所需工具，并使用 CLI 自身的配置；当前桌面界面尚未接入此模式。面向普通用户的轻量分发应增加本地执行入口或精简工具镜像，不能把目前的 EXE 描述成完全免依赖的 Agent。

Windows 版需要 Microsoft Edge WebView2 Runtime（Windows 11 默认自带，Windows 10 可能需另行安装）。

## 应用图标

应用图标由图像生成工具生成，使用石标与图节点主题。源图为 `assets/cairn.png`，Windows 多尺寸图标为 `assets/cairn.ico`；构建时嵌入 EXE，运行时用于窗口、托盘与关于页。图标生成说明见 [图标来源](assets/README.md)。

## 发布前检查

1. 运行 `python -m pytest desktop cairn/tests -q`，确认全部通过；
2. 运行 `python desktop\webview_smoke.py --fixture`，确认界面烟雾测试通过；
3. 构建后核对 `SHA256SUMS.txt`、便携包 `--test` 结果，并确认 EXE 内嵌的页面资源与模块为最新源码（可在干净目录解压便携包启动一次，确认版本号与界面正常）；
4. 清理 `desktop\build\pyinstaller`、`desktop\build\CairnDesktop.spec`、`__pycache__`、`.pytest_cache` 等残留后再提交。

测试与调试细节见 [开发与测试](DEVELOPMENT.md)。
