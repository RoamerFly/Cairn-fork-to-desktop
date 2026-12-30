"""Inject the desktop extensions into the upstream graph page.

The upstream page is the single source of truth for graph interactions, so the
desktop only inserts scripts, partials and a few buttons at stable anchors.
Keeping the replacements here makes it possible to unit test them without
starting the local host or reading runtime resources.
"""

from __future__ import annotations

import json
from pathlib import Path

REQUIRED_ANCHORS = (
    '<!-- Detail -->',
    '</body>',
    '<p class="text-sm text-slate-700 leading-relaxed whitespace-pre-wrap break-words" x-text="selectedFactRecord().description"></p>',
    '<p class="text-sm text-slate-700 leading-relaxed whitespace-pre-wrap break-words" x-text="fact.description"></p>',
    'New Project\n      </button>\n    </div>',
    '<template x-if="!replay.active">\n        <button @click="startProjectReplay()"',
    '<input type="checkbox" x-model="newProject.bootstrap"',
    '>Log</button>',
)
WAITING_MESSAGE = "内置图界面版本与桌面扩展不兼容；请重新构建程序。"
WORKBENCH_BUTTONS = (
    '<button type="button" onclick="window.cairnGraphWorkbench&&window.cairnGraphWorkbench(\'talk\')" '
    '{size} '
    'title="打开工作台：对话、附件、Python 与 WP">工作台</button>'
    '<button type="button" onclick="window.cairnGraphWorkbench&&window.cairnGraphWorkbench(\'wp\')" '
    '{wp_size} '
    'title="写 WP 并导出 Word 或 Markdown">写 WP</button>'
)


class GraphInjectionError(RuntimeError):
    """The bundled upstream page no longer contains an expected anchor."""


def _asset(web: Path, name: str) -> str:
    return (web / name).read_text(encoding="utf-8")


def inject_graph(page: str, *, token: str, web: Path) -> str:
    missing = [marker for marker in REQUIRED_ANCHORS if marker not in page]
    if missing:
        raise GraphInjectionError(WAITING_MESSAGE)
    page = page.replace('<html lang="en">', '<html lang="zh-CN">')
    page = page.replace(
        'x-text="project.project.status"',
        'x-text="({active:\'运行中\',stopped:\'已停止\',completed:\'已完成\'})[project.project.status]"',
    )
    page = page.replace('${project.facts.length} facts', '${project.facts.length} 个事实')
    page = page.replace('${project.intents.length} intents', '${project.intents.length} 个行动')
    page = page.replace("'Stopping...' : 'Stop Active'", "'正在停止…' : '停止运行中的任务'")
    page = page.replace(
        "`Produced by ${getProducingIntent(fact.id).id} from ${getProducingIntent(fact.id).from.join(', ')}`",
        "`来源行动 ${getProducingIntent(fact.id).id} 来自 ${getProducingIntent(fact.id).from.join(', ')}`",
    )
    page = page.replace("`Trigger ${project.project.reason.trigger}`", "`触发 ${project.project.reason.trigger}`")
    page = page.replace("`Heartbeat ${formatTime(project.project.reason.last_heartbeat_at)}`",
                        "`最近心跳 ${formatTime(project.project.reason.last_heartbeat_at)}`")
    page = page.replace("`Rename ${p.title}`", "`重命名 ${p.title}`")
    page = page.replace("`Rename ${project.project.title}`", "`重命名 ${project.project.title}`")
    page = page.replace("replay.playing ? 'Pause replay' : 'Resume replay'",
                        "replay.playing ? '暂停回放' : '继续回放'")
    page = page.replace(
        '>Log</button>',
        '>Log</button>'
        '<button @click="sideTab = \'authorized\'; loadAuthorizedDirs()" class="flex-1 px-3 py-2.5 text-xs font-medium transition" :class="sideTab === \'authorized\' ? \'text-brand-600 border-b-2 border-brand-500\' : \'text-slate-400\'">授权</button>'
        '<button @click="sideTab = \'records\'; loadDesktopRecords()" class="flex-1 px-3 py-2.5 text-xs font-medium transition" :class="sideTab === \'records\' ? \'text-brand-600 border-b-2 border-brand-500\' : \'text-slate-400\'">执行记录</button>',
    )
    page = page.replace(
        '<!-- Detail -->',
        _asset(web, "records.html") + _asset(web, "authorized_panel.html") + '<!-- Detail -->',
    )
    list_buttons = WORKBENCH_BUTTONS.format(
        size='class="h-7 px-2.5 rounded-lg border border-slate-200 text-xs text-slate-600 hover:bg-slate-50 transition inline-flex items-center gap-1.5"',
        wp_size='class="h-7 px-2.5 rounded-lg border border-indigo-200 text-xs text-indigo-600 hover:bg-indigo-50 transition inline-flex items-center gap-1.5"',
    )
    page = page.replace(
        'New Project\n      </button>\n    </div>',
        'New Project\n      </button>' + list_buttons + '\n    </div>',
        1,
    )
    graph_buttons = WORKBENCH_BUTTONS.format(
        size='class="px-2.5 py-1 rounded-lg border border-slate-200 text-xs text-slate-600 hover:bg-slate-50 transition flex items-center gap-1.5"',
        wp_size='class="px-2.5 py-1 rounded-lg border border-indigo-200 text-xs text-indigo-600 hover:bg-indigo-50 transition flex items-center gap-1.5"',
    )
    replay_anchor = '<template x-if="!replay.active">\n        <button @click="startProjectReplay()"'
    page = page.replace(replay_anchor, graph_buttons + '\n      ' + replay_anchor, 1)
    bootstrap_anchor = '<label class="flex items-center gap-2 px-1 text-sm text-slate-600">\n        <input type="checkbox" x-model="newProject.bootstrap"'
    page = page.replace(bootstrap_anchor, _asset(web, "authorized_new.html") + bootstrap_anchor, 1)
    raw_fact = '<p class="text-sm text-slate-700 leading-relaxed whitespace-pre-wrap break-words" x-text="selectedFactRecord().description"></p>'
    page = page.replace(raw_fact, _asset(web, "finding.html"), 1)
    multi_fact = '<p class="text-sm text-slate-700 leading-relaxed whitespace-pre-wrap break-words" x-text="fact.description"></p>'
    page = page.replace(multi_fact, '<button type="button" @click="openDesktopOriginalFact(fact)" class="text-xs text-brand-700">查看原始事实 ↗</button>')
    page = page.replace(
        '</body>',
        _asset(web, "finding_result_modal.html")
        + _asset(web, "original_fact_modal.html")
        + f'<script>window.DESKTOP_TOKEN={json.dumps(token)}</script><script src="/desktop-assets/graph.js"></script></body>',
    )
    return page
