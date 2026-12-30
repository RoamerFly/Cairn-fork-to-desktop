# 开发与测试

桌面端由 `desktop/` 下的 Python 宿主与 `desktop/web/` 的页面组成，运行依赖仓库内的 `cairn/`（Server 与 Dispatcher）及其 Worker 镜像。使用说明见 [README](README.md)，打包与发版见 [构建与发布](BUILDING.md)。

## 原理与架构

Cairn 是任务图与调度框架。Server 把项目、事实（Fact）、行动（Intent）和提示存入 SQLite；Dispatcher 根据图状态选择 Worker、领取行动并执行。Bootstrap 负责初始化，Reason 根据已知事实规划下一步，Explore 执行行动并把结论写回为新事实。任务可以分支、并行和汇合，直到项目完成或停止。Codex、Claude Code、Pi 是执行适配器；当前桌面模板使用 Codex 调用 DeepSeek API。

Worker 镜像提供 Kali Linux、命令行工具、浏览器依赖、资料库，以及 Codex/Claude Code/Pi CLI。每个项目从同一个镜像启动独立容器，并挂载自己的工作目录。模型通过 API 调用，镜像没有 DeepSeek 模型权重。镜像安装体积约 15.3 GB（随版本变化），压缩下载体积不同；镜像层由 Docker 共享，不会每个项目都重新下载。

桌面壳与本地服务的关系：

- `web_main.py` 用 pywebview（WebView2）承载界面，加载 `web/shell.html`（已按 `shell.css`、`shell.js` 拆分），并启动一个仅监听回环地址的 `web_host.py` 服务；
- `web_host.py` 为外壳提供 `/graph`（取上游图页并经 `graph_inject.py` 注入桌面扩展）、`/desktop/*`（运行环境启停、目录选择、授权目录读写、Worker 重置、工作台问答/导出等）接口，校验 `X-Cairn-Token` 与 `Origin`，写操作拒绝非本机 Host；
- 图数据来自 `graph_data.py` 对 SQLite 与阶段归档的只读访问；创建、停止、提示等操作转发给正在运行的 Cairn API（`127.0.0.1:8000`）；
- 任务由 Docker Compose 启动的 Server + Dispatcher 执行，生命周期由 `web_service.py` 管理；本机授权目录由 `local_dirs.py` 落盘，Dispatcher 在 `cairn/src/cairn/dispatcher/runtime/containers.py` 中把目录以只读方式挂载进对应项目的 Worker 容器，并在 `AGENTS.md` 与策略提示词中说明。

## 桌面端模块

| 文件 | 职责 |
|---|---|
| `core.py` | 存储根与运行时目录、运行包解压、版本读取、子进程无窗口标志 |
| `web_main.py` | 单实例桌面入口：创建窗口、托盘、启动本地宿主 |
| `web_host.py` | 回环本地宿主：图页代理与注入、`/desktop/*` 接口、令牌/Origin 校验、运行中保护 409、Worker 容器重置与残留清理 |
| `web_service.py` | 运行环境操作：Docker 检测、构建/启动/停止 Compose 服务、日志与状态 |
| `window_lifecycle.py` | 关闭确认弹窗、最小化到托盘、退出前停止服务 |
| `single_instance.py` | Windows 命名互斥量，重复启动唤回已有窗口 |
| `graph_inject.py` | 把 `desktop/web` 中的扩展脚本与模板注入上游图页 |
| `graph_data.py` | 只读查询项目图、事实、行动与阶段归档；按项目过滤并批量查询子表，列表汇总使用 SQL 聚合 |
| `local_dirs.py` | 本机授权目录的校验、去重、上限、落盘、容器内路径映射与原生目录选择 |
| `storage_report.py` | 统计各类数据占用；仅清理超过 24 小时、位于白名单位置的应用临时文件/目录 |
| `contest.py`、`contest_tools.py` | 工作台本地对话、附件、手动操作记录、模板与用量记录 |
| `contest_export.py`、`writeup.py`、`wp_handoff.py` | 主题/项目日志、WP 模板与报告、交接材料的打包导出 |
| `screen_wp.py` | 主屏截图并写入本地报告材料 |
| `findings.py` | 按需把事实整理成结构化结果（漏洞、证据、复现步骤） |
| `puzzle_agent.py`、`puzzle_steps.py`、`sandbox_task.py` | 本地解谜流程：生成/修订 Python、受限解释器（pydantic-monty）执行、只读解析步骤 |
| `python_runner.py`、`table_analysis.py` | 用户本地 Python 运行与只读表格分析 |
| `question_source.py`、`input_sources.py` | 公开题面导入、本机路径与浏览器链接处理 |
| `capture_run.py` | 外部运行记录的采集 CLI（随便携包分发） |
| `build.py` | 打包脚本：版本校验、PyInstaller 单文件 EXE、便携 ZIP、`SHA256SUMS.txt`，成功后清理中间文件与旧版便携包（`--keep-work` 可保留） |
| `smoke_test.py`、`webview_smoke.py` | 运行包冒烟与 WebView2 界面烟雾测试 |

## 前端结构

| 文件 | 职责 |
|---|---|
| `web/shell.html`、`shell.css`、`shell.js` | 外壳：顶栏、任务过程图 iframe、右侧工作台抽屉、遮罩与焦点隔离（`inert`）、Esc 关闭、“运行环境”弹窗；提供 `window.cairnWorkbench` 入口 |
| `web/contest.html`、`contest.css`、`contest.js`、`studio.css` | 工作台抽屉：项目/主题、对话、附件、Python、记录，导出 `openWriter(context)`、`insertContext`、`refresh` |
| `web/report.js` | WP 编辑器与导出：草稿保存、引用对话、截图与操作勾选、Word/Markdown 导出 |
| `web/editor.js`、`analysis.js` | 工作台内的代码编辑/运行与附件分析组件 |
| `web/graph.js` | 注入图页的扩展：中文文案与提示翻译、授权目录面板逻辑、工作台联动（引用任务/事实）、保留视角 |
| `web/authorized_panel.html`、`authorized_new.html` | 授权目录面板与新建任务弹窗片段 |
| `web/finding.html`、`finding_result_modal.html`、`original_fact_modal.html`、`records.html` | 图页注入的漏洞结果、原始事实弹窗与“执行记录”页 |
| `web/workbench.css` | 工作台抽屉宽度、排版与遮罩样式 |

`graph_inject.py` 负责把上述模板与脚本拼入上游 `cairn/src/cairn/server/static/index.html` 渲染出的页面，并对上游模板中的英文动态文案做替换；修改图页相关脚本时请同步检查 `desktop/test_graph_inject.py` 的锚点断言。

## 调试

- `python desktop/web_main.py` 可直接用新界面调试（需本机可导入 `cairn` 依赖或已准备运行包）；
- `python desktop/webview_smoke.py --fixture` 在真实 WebView2 窗口中以固定的离线夹具数据打开界面，检查布局、抽屉焦点隔离、Esc 关闭等，并可通过 WebView2 自身截图接口保存截图；
- 历史任务截图：`python desktop/webview_smoke.py --storage desktop/dist_windows/CairnDesktopData`，只读取已有任务，不运行新任务。输出截图仅用于本地检查，不提交到仓库；
- `CAIRN_DESKTOP_STORAGE_ROOT` 可覆盖存储根，便于用独立目录复现问题；`--browser-preview` 使用单独的 BrowserPreview 目录，不读取正式项目和配置。

## 本地检查

在仓库根目录运行（推荐先安装 `desktop/requirements-dev.txt` 与 `cairn` 依赖）：

```powershell
python -m pytest desktop cairn/tests -q
python desktop\smoke_test.py
python desktop\webview_smoke.py --fixture
python -m py_compile desktop\core.py desktop\web_main.py desktop\web_host.py desktop\web_service.py desktop\window_lifecycle.py desktop\single_instance.py desktop\graph_data.py desktop\graph_inject.py desktop\local_dirs.py desktop\storage_report.py desktop\contest.py desktop\contest_export.py desktop\contest_tools.py desktop\writeup.py desktop\wp_handoff.py desktop\screen_wp.py desktop\findings.py desktop\puzzle_agent.py desktop\puzzle_steps.py desktop\sandbox_task.py desktop\python_runner.py desktop\table_analysis.py desktop\question_source.py desktop\input_sources.py desktop\capture_run.py desktop\build.py
```

`desktop/test_*.py` 均为 `unittest` 用例，`pytest` 可统一收集；单独运行某个文件（如 `python desktop\test_web_host.py`）也可以。

## 测试覆盖

- `smoke_test.py`：运行包解压、配置生成、旧数据迁移、Compose 配置和 EXE 单实例行为。
- `test_graph_data.py`：只读查询、分支汇合、未完成目标、循环数据和节点日志关联。
- `test_web_host.py`：原资源、离线查询/快照、节点归档、界面偏好与请求边界；授权目录保存/应用、运行中 409、`reset-worker`（容器存在、不存在、Docker 不可用三种情况）、`clear_stale_worker` 残留清理、目录选择接口；静态资源 ETag/304、缺少 action/id 的 400、损坏工作台索引自愈、存储占用与确认清理接口。
- `test_storage_report.py`：占用分类不重复计数、只清理超过 24 小时的白名单临时项、新临时文件与工作区内文件不受影响。
- `test_local_dirs.py`：Windows 绝对路径校验、数量上限、去重、持久化、容器内路径映射与目录缺失标记。
- `test_graph_inject.py`：注入锚点、脚本/模板完整性与图页中文文案覆盖。
- `test_build.py`：版本一致性、页面资源打包、便携包与校验和生成、旧版便携包与 PyInstaller 中间文件清理。
- `test_contest.py`、`test_attachments.py`、`test_puzzles.py`、`test_python_runner.py`、`test_question_source.py`、`test_table_analysis.py`、`test_findings.py`、`test_core.py`、`test_web_service.py`：工作台与本地分析流程；损坏索引/对话/草稿的隔离备份、配置损坏回退、缺少参数的 400。
- `webview_smoke.py`：在真实桌面窗口中检查连线点击、节点日志、图布局引擎、回放、刷新保留视角、工作台抽屉与焦点隔离。
