/* Extend the upstream UI without maintaining a second graph implementation. */
const upstreamCairnApp = window.cairnApp;
function desktopError(error, fallback = '操作失败') {
  const message = String((error && error.message) || error || '');
  if (/Failed to fetch|NetworkError|Load failed/i.test(message)) return '无法连接本地服务，请稍后重试。';
  if (/Unexpected (token|end)|not valid JSON/i.test(message)) return fallback + '：服务返回了无法解析的内容';
  return message || fallback;
}
window.cairnApp = function () {
  const app = upstreamCairnApp();
  const init = app.init, api = app.api, factLabel = app.summarizeFactLabel;
  const savePrefs = app.saveLocalPrefs, saveWidth = app.saveSidePanelWidth;
  for (const name of ['intentStatusLabel','timelineEventBadge','replayProgressLabel']) {
    if (typeof app[name] !== 'function') continue;
    const original = app[name];
    app[name] = function (...args) {
      const value = original.apply(this, args);
      if (name === 'intentStatusLabel' && statusLabels[value]) return statusLabels[value];
      return translations[value] || String(value).replace(/^Replay /, '回放 ');
    };
  }
  const originalToast = app.showToast;
  if (typeof originalToast === 'function') {
    app.showToast = function (message, type = 'info') {
      return originalToast.call(this, translateToast(message), type);
    };
  }
  const originalPrimaryLabel = app.selectedIntentPrimaryActionLabel;
  if (typeof originalPrimaryLabel === 'function') {
    app.selectedIntentPrimaryActionLabel = function (...args) {
      const value = originalPrimaryLabel.apply(this, args);
      return primaryLabels[value] || value;
    };
  }
  const originalTimelineEvents = app.timelineEvents;
  if (typeof originalTimelineEvents === 'function') {
    app.timelineEvents = function (...args) {
      const events = originalTimelineEvents.apply(this, args);
      if (Array.isArray(events)) for (const entry of events) {
        if (entry && Array.isArray(entry.meta)) entry.meta = entry.meta.map(translateTimelineMeta);
      }
      return events;
    };
  }
  Object.assign(app, {
    desktopRecords: [], desktopRecordId: '', desktopRecordsLinked: false,
    desktopTokenUsage: {project: null, intent: null},
    desktopFinding: {available: false, findings: []}, desktopFindingBusy: false, desktopFindingError: '',
    desktopFindingModalOpen: false, desktopFindingIndex: 0, desktopFindingSection: 'detail',
    desktopOriginalFactOpen: false, desktopOriginalFactText: '', desktopOriginalFactId: '',
    desktopOutput: {stdout: '', stderr: ''}, desktopRecordTab: '执行输出',
    _desktopLoadSequence: 0, _desktopOutputSequence: 0, _desktopFindingSequence: 0,
    authorizedDirs: [], authorizedMounts: {}, authorizedExisting: {}, authorizedDraft: '', authorizedBusy: false, authorizedDirty: false,
    authorizedMessage: '', newAuthorized: [], newAuthorizedDraft: '', hasLastAuthorized: false,
    summarizeFactLabel(fact) {
      return fact.id === 'origin' ? '起点' : fact.id === 'goal' ? '目标' : factLabel.call(this, fact);
    },
    async init() {
      try {
        const response = await fetch('/desktop/preferences');
        if (response.ok) {
          const preferences = await response.json();
          if (preferences.layout_mode) {
            localStorage.setItem('cairn.localPrefs', JSON.stringify(preferences));
            if (Number.isFinite(Number(preferences.sidePanelWidth))) {
              localStorage.setItem('cairn.sidePanelWidth', String(preferences.sidePanelWidth));
            }
          }
        }
      } catch(e) { console.warn('读取界面偏好失败，沿用本地偏好', e); }
      await init.call(this);
      window.desktopGraphApp = this;
      this.hasLastAuthorized = this.lastAuthorized().length > 0;
      this.$watch('selectedNode', () => { this.loadDesktopRecords(); this.loadDesktopFinding(); });
      this.$watch('selectedProjectId', () => { this.loadDesktopRecords(); this.loadDesktopFinding(); this.loadAuthorizedDirs(); });
      // The shell initially hides its iframe; resize after switching tabs.
      window.addEventListener('resize', () => { if (this.cy) this.cy.resize(); });
    },
    actorName() { return this.localPrefs.actor_name === 'Human' ? '用户' : (this.localPrefs.actor_name || '用户'); },
    authorizedTarget(target) { return target === 'new' ? (this.newAuthorized ||= []) : this.authorizedDirs; },
    authorizedDraftFor(target) { return target === 'new' ? 'newAuthorizedDraft' : 'authorizedDraft'; },
    authorizedMount(path) { return this.authorizedMounts[path] || ''; },
    authorizedInitial(target) {
      const draft = String(this[this.authorizedDraftFor(target)] || '').trim().replace(/^"|"$/g, '');
      if (/^[A-Za-z]:[\\/]/.test(draft)) return draft;
      const list = this.authorizedTarget(target);
      return list.length ? list[list.length - 1] : '';
    },
    authorizedWarning(path) {
      const text = String(path || '').replace(/\//g, '\\');
      if (/^[A-Za-z]:\\?$/.test(text)) return '磁盘根目录范围过大，建议改为具体的资料文件夹。';
      if (/^[A-Za-z]:\\Users\\[^\\]+\\?$/i.test(text)) return '这是用户主目录，包含个人文件与浏览器数据，建议选择其中的具体资料文件夹。';
      if (/\\(?:AppData|Windows|Program Files|Program Files \(x86\)|ProgramData)(?:\\|$)/i.test(text)) return '这是系统或应用数据目录，建议不要授权。';
      return '';
    },
    lastAuthorized() {
      try {
        const saved = JSON.parse(localStorage.getItem('cairn.lastAuthorizedDirs') || '[]');
        return Array.isArray(saved) ? saved.filter(item => typeof item === 'string' && item.trim()) : [];
      } catch (error) { return []; }
    },
    rememberAuthorized(list) {
      const paths = (list || []).filter(item => typeof item === 'string' && item.trim());
      if (!paths.length) return;
      try { localStorage.setItem('cairn.lastAuthorizedDirs', JSON.stringify(paths.slice(0, 16))); } catch (error) { /* storage unavailable */ }
      this.hasLastAuthorized = true;
    },
    reuseLastAuthorized() {
      for (const directory of this.lastAuthorized()) this.addAuthorizedPath('new', directory);
    },
    async pickAuthorizedFolder(target) {
      try {
        const response = await fetch('/desktop/pick-folder', {method: 'POST',
          headers: {'Content-Type': 'application/json', 'X-Cairn-Token': window.DESKTOP_TOKEN},
          body: JSON.stringify({initial: this.authorizedInitial(target)})});
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || '无法打开文件夹选择器');
        if (data.path) this.addAuthorizedPath(target, data.path);
      } catch (error) { this.showToast(desktopError(error), 'error'); }
    },
    addAuthorizedPath(target, value) {
      const path = String(value || '').trim().replace(/^"|"$/g, '');
      if (!path) return;
      const list = this.authorizedTarget(target);
      if (list.some(item => item.toLowerCase() === path.toLowerCase())) {
        this.showToast('该目录已在授权列表中');
        return;
      }
      list.push(path);
      this[this.authorizedDraftFor(target)] = '';
      if (target === 'project') { this.authorizedDirty = true; this.authorizedMessage = '尚未保存'; }
    },
    addAuthorizedDraft(target) {
      const key = this.authorizedDraftFor(target);
      this.addAuthorizedPath(target, this[key]);
    },
    removeAuthorized(target, index) {
      this.authorizedTarget(target).splice(index, 1);
      if (target === 'project') { this.authorizedDirty = true; this.authorizedMessage = '尚未保存'; }
    },
    async loadAuthorizedDirs() {
      const project = this.selectedProjectId;
      this.authorizedDirs = []; this.authorizedMounts = {}; this.authorizedExisting = {}; this.authorizedDraft = '';
      this.authorizedDirty = false; this.authorizedMessage = '';
      if (!project) return;
      try {
        const response = await fetch(`/desktop/projects/${encodeURIComponent(project)}/authorized`);
        const data = await response.json();
        if (this.selectedProjectId !== project) return;
        if (!response.ok) throw new Error(data.detail || '读取授权目录失败');
        const entries = data.directories || [];
        this.authorizedDirs = entries.map(item => item.path);
        this.authorizedMounts = Object.fromEntries(entries.map(item => [item.path, item.container]));
        this.authorizedExisting = Object.fromEntries(entries.map(item => [item.path, item.exists !== false]));
        this.rememberAuthorized(this.authorizedDirs);
      } catch (error) { if (this.selectedProjectId === project) this.authorizedMessage = desktopError(error, '读取授权目录失败'); }
    },
    async saveAuthorizedDirs() {
      const project = this.selectedProjectId;
      if (!project || this.authorizedBusy) return;
      this.authorizedBusy = true;
      try {
        const response = await fetch(`/desktop/projects/${encodeURIComponent(project)}/authorized`, {
          method: 'POST', headers: {'Content-Type': 'application/json', 'X-Cairn-Token': window.DESKTOP_TOKEN},
          body: JSON.stringify({directories: this.authorizedDirs, apply: true})});
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || '保存授权目录失败');
        if (this.selectedProjectId === project) {
          const entries = data.directories || [];
          this.authorizedDirs = entries.map(item => item.path);
          this.authorizedMounts = Object.fromEntries(entries.map(item => [item.path, item.container]));
          this.authorizedExisting = Object.fromEntries(entries.map(item => [item.path, item.exists !== false]));
          this.authorizedDirty = false;
          this.authorizedMessage = data.apply_message || '已保存。';
          this.rememberAuthorized(this.authorizedDirs);
        }
        this.showToast(data.applied ? '授权目录已保存并应用' : '授权目录已保存');
      } catch (error) { this.authorizedMessage = desktopError(error); this.showToast(desktopError(error), 'error'); }
      finally { this.authorizedBusy = false; }
    },
    async resetWorkerContainer() {
      const project = this.selectedProjectId;
      if (!project || this.authorizedBusy) return;
      if (!window.confirm('重置会删除该任务的 Worker 容器，不删除工作区文件与历史记录；下次运行时按最新授权目录重建容器。确定继续？')) return;
      this.authorizedBusy = true;
      try {
        const response = await fetch(`/desktop/projects/${encodeURIComponent(project)}/reset-worker`, {
          method: 'POST', headers: {'Content-Type': 'application/json', 'X-Cairn-Token': window.DESKTOP_TOKEN}, body: '{}'});
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || '重置 Worker 容器失败');
        if (this.selectedProjectId === project) this.authorizedMessage = data.message || '';
        this.showToast(data.message || '已重置 Worker 容器');
      } catch (error) { this.authorizedMessage = desktopError(error); this.showToast(desktopError(error), 'error'); }
      finally { this.authorizedBusy = false; }
    },
    async createProject() {
      try {
        const actor = this.actorName();
        const hintContents = this.newProject.hints.filter(h => h.content?.trim());
        const body = {
          title: this.newProject.title,
          origin: this.newProject.origin,
          goal: this.newProject.goal,
          bootstrap_enabled: this.newProject.bootstrap
        };
        if (this.newAuthorized?.length) body.authorized_dirs = this.newAuthorized.slice();
        const hints = hintContents.map(h => ({ content: h.content.trim(), creator: actor }));
        if (hints.length > 0) body.hints = hints;
        const data = await this.api('POST', '/projects', body);
        if (this.newAuthorized?.length) this.rememberAuthorized(this.newAuthorized);
        this.showNewProject = false;
        this.newProject = { title:'', origin:'', goal:'', bootstrap: true, hints: [{ content:'' }] };
        this.newAuthorized = []; this.newAuthorizedDraft = '';
        await this.loadProjects();
        await this.openProject(data.project.id);
        this.showToast('任务已创建');
      } catch(e) { this.showToast(desktopError(e), 'error'); }
    },
    saveLocalPrefs() { savePrefs.call(this); this.saveDesktopPreferences(); },
    saveSidePanelWidth() { saveWidth.call(this); this.saveDesktopPreferences(); },
    applyDesktopPreferences(preferences) {
      clearTimeout(this._desktopPreferencesTimer);
      Object.assign(this.localPrefs, preferences);
      this.sidePanelWidth = preferences.sidePanelWidth;
      this.layoutMode = preferences.layout_mode;
      savePrefs.call(this);
      saveWidth.call(this);
      if (this.cy) { this.cy.resize(); this.applySelectedLayout(); }
    },
    saveDesktopPreferences() {
      clearTimeout(this._desktopPreferencesTimer);
      this._desktopPreferencesTimer = setTimeout(() => fetch('/desktop/preferences', {method:'PUT',
        headers:{'Content-Type':'application/json','X-Cairn-Token':window.DESKTOP_TOKEN},
        body:JSON.stringify({layout_mode:this.localPrefs.layout_mode,actor_name:this.localPrefs.actor_name,
          sidePanelWidth:this.sidePanelWidth})}).catch(console.warn), 250);
    },
    async api(method, path, body) {
      if (method === 'GET') return api.call(this, method, path, body);
      let response;
      try {
        response = await fetch(path, {method,
          headers: {'Content-Type': 'application/json', 'X-Cairn-Token': window.DESKTOP_TOKEN},
          body: body ? JSON.stringify(body) : undefined});
      } catch (error) { throw new Error('无法连接本地服务，请稍后重试。'); }
      if (response.status === 204) return null;
      let data;
      try { data = await response.json(); } catch (error) {
        if (response.ok) throw new Error('服务返回了无法解析的内容');
        throw new Error('操作失败（HTTP ' + response.status + '）');
      }
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '操作失败');
      return data;
    },
    async loadDesktopRecords() {
      const sequence = ++this._desktopLoadSequence;
      const project = this.selectedProjectId;
      if (!project) {
        this._desktopRecordsProject = '';
        this.desktopRecords = []; this.desktopRecordId = ''; this.desktopOutput = {stdout:'',stderr:''};
        this.desktopTokenUsage = {project:null,intent:null};
        return;
      }
      if (this._desktopRecordsProject !== project) {
        this._desktopRecordsProject = project;
        this.desktopRecords = []; this.desktopRecordId = ''; this.desktopRecordsLinked = false;
        this.desktopTokenUsage = {project:null,intent:null};
        this.desktopOutput = {stdout:'',stderr:''};
      }
      let intent = '';
      if (this.selectedNode?.type === 'intent') intent = this.selectedNode.id;
      else if (this.selectedNode?.type === 'fact') intent = this.getProducingIntent(this.selectedFactId())?.id || '';
      try {
        const response = await fetch(`/desktop/projects/${encodeURIComponent(project)}/runs?intent_id=${encodeURIComponent(intent)}`);
        if (!response.ok) throw new Error('读取阶段失败');
        const data = await response.json();
        if (sequence !== this._desktopLoadSequence) return;
        this.desktopRecords = data.records || []; this.desktopRecordsLinked = data.node_linked;
        this.desktopTokenUsage = data.token_usage || {project:null,intent:null};
        if (!this.desktopRecords.some(r => r.record_id === this.desktopRecordId)) this.desktopRecordId = this.desktopRecords[0]?.record_id || '';
        await this.loadDesktopRecord();
      } catch (e) {
        if (sequence === this._desktopLoadSequence) {
          this.desktopRecords = []; this.desktopRecordId = '';
          this.desktopTokenUsage = {project:null,intent:null};
          this.desktopOutput = {stdout:desktopError(e, '读取阶段记录失败'),stderr:''};
        }
      }
    },
    desktopFindingPath() {
      if (!this.selectedProjectId || this.selectedNode?.type !== 'fact') return '';
      const factId = this.selectedFactId();
      if (!factId || factId === 'origin' || factId === 'goal') return '';
      return `/desktop/projects/${encodeURIComponent(this.selectedProjectId)}/findings/${encodeURIComponent(factId)}`;
    },
    openDesktopOriginalFact(fact) {
      const record = fact || this.selectedFactRecord();
      if (!record) return;
      this._desktopPreviousFocus = document.activeElement;
      this.desktopOriginalFactId = record.id;
      this.desktopOriginalFactText = record.description || '';
      this.desktopOriginalFactOpen = true;
      setTimeout(() => document.querySelector('#desktop-original-modal button')?.focus(), 50);
    },
    openDesktopFindingModal() {
      if (!this.desktopFinding.available) return;
      this._desktopPreviousFocus = document.activeElement;
      this.desktopFindingIndex = 0;
      this.desktopFindingSection = 'detail';
      this.desktopFindingModalOpen = true;
      setTimeout(() => document.querySelector('#desktop-finding-modal button')?.focus(), 50);
    },
    closeDesktopModal(kind) {
      if (kind === 'finding') this.desktopFindingModalOpen = false;
      else this.desktopOriginalFactOpen = false;
      this.$nextTick(() => this._desktopPreviousFocus?.focus?.());
    },
    trapDesktopModalFocus(event) {
      const modal = event.currentTarget;
      const buttons = [...modal.querySelectorAll('button:not([disabled])')].filter(b => b.offsetParent !== null);
      if (!buttons.length) return;
      const first = buttons[0], last = buttons[buttons.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    },
    desktopSelectedFinding() {
      return this.desktopFinding.findings?.[this.desktopFindingIndex] || null;
    },
    async loadDesktopFinding() {
      const sequence = ++this._desktopFindingSequence;
      const path = this.desktopFindingPath();
      this.desktopFinding = {available:false, findings:[]};
      this.desktopFindingError = '';
      this.desktopFindingModalOpen = false;
      if (!path) return;
      try {
        const response = await fetch(path);
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || '读取漏洞结果失败');
        if (sequence === this._desktopFindingSequence) this.desktopFinding = data;
      } catch (error) {
        if (sequence === this._desktopFindingSequence) this.desktopFindingError = desktopError(error, '读取漏洞结果失败');
      }
    },
    async generateDesktopFinding() {
      const path = this.desktopFindingPath();
      if (!path || this.desktopFindingBusy) return;
      const sequence = ++this._desktopFindingSequence;
      this.desktopFindingBusy = true;
      this.desktopFindingError = '';
      try {
        const response = await fetch(path, {method:'POST', headers:{'X-Cairn-Token':window.DESKTOP_TOKEN}});
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || '整理漏洞结果失败');
        if (sequence === this._desktopFindingSequence) {
          this.desktopFinding = data;
          this.desktopFindingIndex = 0;
          this.desktopFindingSection = 'detail';
          this.loadDesktopRecords();
        }
      } catch (error) {
        if (sequence === this._desktopFindingSequence) this.desktopFindingError = desktopError(error, '读取漏洞结果失败');
      } finally { this.desktopFindingBusy = false; }
    },
    desktopSelectedRecord() { return this.desktopRecords.find(r => r.record_id === this.desktopRecordId) || null; },
    formatTokenUsage(usage) {
      if (!usage) return '未提供';
      if (usage.reported_stages === 0) return `未提供 · ${usage.total_stages || 0} 个阶段无用量记录`;
      const fmt = key => Number.isFinite(usage[key]) ? usage[key].toLocaleString('zh-CN') : '—';
      const stages = Number.isFinite(usage.reported_stages) ? ` · ${usage.reported_stages}/${usage.total_stages} 阶段已记录` : '';
      return `输入 ${fmt('input_tokens')} · 输出 ${fmt('output_tokens')} · 合计 ${fmt('total_tokens')}${stages}`;
    },
    async loadDesktopRecord() {
      const sequence = ++this._desktopOutputSequence;
      const project = this.selectedProjectId;
      this.desktopOutput = {stdout:'',stderr:''};
      if (!this.desktopRecordId) return;
      try {
        const response = await fetch(`/desktop/projects/${encodeURIComponent(project)}/runs/${encodeURIComponent(this.desktopRecordId)}`);
        let data = {};
        try { data = await response.json(); } catch (error) {
          if (sequence === this._desktopOutputSequence) this.desktopOutput = {stdout:'读取阶段记录失败：服务返回了无法解析的内容',stderr:''};
          return;
        }
        if (sequence === this._desktopOutputSequence) {
          this.desktopOutput = response.ok ? data : {stdout:data.detail || '读取阶段记录失败',stderr:''};
        }
      } catch (e) {
        if (sequence === this._desktopOutputSequence) this.desktopOutput = {stdout:desktopError(e, '读取阶段记录失败'),stderr:''};
      }
    },
    async openDesktopFolder(recordId) {
      try {
        const response = await fetch('/desktop/action', {method:'POST',
          headers:{'Content-Type':'application/json','X-Cairn-Token':window.DESKTOP_TOKEN},
          body:JSON.stringify({action:recordId?'open_run':'open_project',project_id:this.selectedProjectId,record_id:recordId})});
        if (!response.ok) {
          let detail = '无法打开文件夹（HTTP ' + response.status + '）';
          try { detail = (await response.json()).detail || detail; } catch (error) { /* keep fallback text */ }
          this.showToast(detail, 'error');
        }
      } catch (error) { this.showToast('无法连接本地服务，请稍后重试。', 'error'); }
    },
    workbenchContext() {
      const project = this.project?.project ? this.project : null;
      const id = this.selectedProjectId;
      if (!id || !project) return null;
      const facts = project.facts || [];
      const origin = (facts.find(fact => fact.id === 'origin') || {}).description || '';
      const goal = (facts.find(fact => fact.id === 'goal') || {}).description || '';
      const materials = [];
      if (origin) materials.push({kind:'origin', label:'起点事实', text:origin});
      if (goal) materials.push({kind:'goal', label:'目标事实', text:goal});
      const node = this.selectedNode;
      if (node?.type === 'fact') {
        const fact = this.selectedFactRecord?.();
        if (fact && !['origin','goal'].includes(fact.id) && fact.description)
          materials.push({kind:'fact', label:`事实 ${fact.id}`, text:fact.description});
      } else if (node?.type === 'intent') {
        const intent = this.selectedIntentRecord?.() || (project.intents || []).find(item => item.id === node.id);
        if (intent?.description) materials.push({kind:'intent', label:`行动 ${intent.id}`, text:intent.description});
      }
      const record = this.desktopSelectedRecord?.();
      const rawOutput = this.desktopRecordTab === '错误日志' ? this.desktopOutput?.stderr : this.desktopOutput?.stdout;
      if (record && rawOutput && rawOutput.trim()) {
        const trimmed = rawOutput.trim();
        const clipped = trimmed.slice(0, 6000) + (trimmed.length > 6000 ? '\n…（已截断，完整内容见阶段记录）' : '');
        materials.push({kind:'output', label:`执行输出 ${record.record_id}`, text:clipped});
      }
      if (!materials.some(item => ['fact','intent','output'].includes(item.kind))) {
        let added = 0;
        for (const fact of facts) {
          if (fact.id === 'origin' || fact.id === 'goal' || !fact.description || added >= 4) continue;
          materials.push({kind:'fact', label:`事实 ${fact.id}`, text:fact.description});
          added++;
        }
      }
      return {projectId:id, title:project.project.title || '', origin, goal, materials};
    },
    async sendToWorkbench(source) {
      const context = this.workbenchContext();
      if (!context) { this.showToast('请先打开一个任务', 'error'); return; }
      if (source === 'record' && !this.desktopSelectedRecord?.()) { this.showToast('请先选择一个执行记录', 'error'); return; }
      if (parent.cairnWorkbench) await parent.cairnWorkbench('talk', context, {insert:true});
    },
  });
  return app;
};
window.cairnGraphWorkbench = function (mode) {
  const context = window.desktopGraphApp?.workbenchContext?.() || null;
  return window.parent?.cairnWorkbench?.(mode, context);
};

// Translate UI literals, never task descriptions, node IDs or exported records.
const translations = {
  'Detail':'详情','Hints':'提示','Log':'时间线','Replay':'回放','Snapshot':'快照',
  'Stop':'停止','Resume':'继续','Delete':'删除','Reopen':'重新打开','Intent':'行动',
  'Complete':'完成','Hint':'提示','Claim':'领取','Release':'释放','Conclude':'提交结果',
  'Fact':'事实','Origin':'起点','Goal':'目标','From':'输入事实','To':'输出事实',
  'Creator':'创建者','Worker':'执行者','Concluded':'完成时间','Created':'创建时间',
  'Produced by':'来源行动','Produced By':'来源行动','Role':'角色',
  'Project starting point':'任务起点','Project target fact':'任务目标',
  'Click a node or edge':'点击节点或连线查看详情','Shift+click for multi-select':'按住 Shift 点击可多选',
  'Fast':'快速','Normal':'正常','Slow':'慢速','Exit':'退出','Remove':'移除',
  'Cancel':'取消','Save':'保存','Settings':'设置','Server Settings':'服务设置',
  'New Project':'新建任务','New project':'新建任务','Projects':'任务列表',
  'Title':'标题','Origin fact':'起始事实','Goal fact':'目标事实','Create':'创建',
  'Create project':'创建任务','Create Project':'创建任务','Add Hint':'添加提示',
  'Description':'说明','Human':'用户','ACTIVE':'运行中','STOPPED':'已停止','COMPLETED':'已完成',
  'Intent timeout (seconds)':'行动超时（秒）','Reason timeout (seconds)':'规划超时（秒）',
  'Copy':'复制','Close':'关闭','Timeline':'时间线','Default layout':'默认布局',
  'Actor name':'操作人名称','Local preferences':'界面偏好','Local Preferences':'界面偏好',
  'Actor':'操作人','Save Local':'保存界面设置','Save Server':'保存服务设置',
  'Stored only in this browser.':'保存在本机数据目录中。','Shared backend configuration.':'此配置由所有任务共享。',
  'No projects yet':'暂无任务','Create a project to start exploring':'创建任务后即可开始探索',
  'Bootstrap':'初始化','Bootstrap Running':'初始化中','Bootstrap Pending':'等待初始化',
  'In Progress':'处理中','Unclaimed':'待领取','PROJECT':'项目','INTENT':'行动','CONCLUDE':'提交结果',
  'HINT':'提示','REASON':'规划','STOP':'停止','COMPLETE':'完成',
  'Project title':'任务标题','Origin — starting point':'起点：当前已知信息',
  'Goal — what to achieve':'目标：希望达成的结果','Your name':'你的名称',
  'Fit graph':'适应画布','Rename project':'重命名任务','Stop all active projects':'停止所有运行中的任务',
  'Active projects':'运行中的任务','Stopped projects':'已停止的任务','Completed projects':'已完成的任务',
  'What will you explore?':'描述下一步行动','What did you find? (new fact)':'描述本次行动得出的事实',
  'Why is the goal met?':'说明目标已经达成的依据',
  '+ Add':'+ 添加','Add':'添加','All':'全部','All projects':'全部任务','Actor:':'操作人：',
  'Complete Project':'完成任务','Completed By':'完成者','Conclude Intent':'提交行动结果',
  'Declare':'声明','Declare & Claim':'声明并领取','Delete Project':'删除任务',
  'From facts':'来自事实','Heartbeat':'最近心跳','Hint content':'提示内容',
  'Hint creator uses local actor:':'提示创建者使用本机操作人：','Hints (optional)':'提示（可选）',
  'Mark project as completed':'将任务标记为已完成','New Intent':'新建行动','No activity yet':'暂无动态',
  'No hints yet':'暂无提示','Reason Running':'规划进行中','Rename Project':'重命名任务',
  'Reopen Project':'重新打开任务','Restart replay':'重新回放','Run bootstrap attempt':'重新执行初始化',
  'Sequence':'顺序','Strategy advice or note...':'策略建议或备注…','This action cannot be undone.':'此操作无法撤销。',
  'This only changes the project title and is allowed in any project status.':'仅修改任务标题，任何状态下都可以使用。',
  'This will permanently remove':'这将永久删除','Time Span':'时间跨度',
  'Why is this project not actually complete?':'为什么这个任务尚未真正完成？',
  'Klay →':'Klay 横向','Klay ↓':'Klay 纵向','Dagre →':'Dagre 横向','Dagre ↓':'Dagre 纵向',
  'ELK →':'ELK 横向','ELK ↓':'ELK 纵向',
  'Execute':'执行','Reason':'规划','Event':'事件',
};
// Toast messages raised by upstream actions; patterns cover ids and counts.
const toastTranslations = {
  'Copied':'已复制','Copy failed':'复制失败','Project stopped':'任务已停止','Project resumed':'任务已继续',
  'Project renamed':'任务已重命名','Project reopened':'任务已重新打开','No timeline to replay':'暂无可回放的时间线',
  'Project created':'任务已创建','Intent declared and claimed':'行动已声明并领取','Intent declared':'行动已声明',
  'Intent claimed':'行动已领取','Heartbeat sent':'心跳已发送','Intent released':'行动已释放',
  'Intent concluded':'行动已提交结果','Project completed':'任务已完成','Hint added':'提示已添加',
  'Local preferences saved':'界面偏好已保存','Server settings saved':'服务设置已保存',
};
function translateToast(message) {
  const text = String(message ?? '');
  return toastTranslations[text]
    || text.replace(/^Deleted (.+)$/, '已删除 $1')
      .replace(/^Stopped (\d+) active projects?$/, '已停止 $1 个运行中的任务')
      .replace(/^Stopped (\d+) projects, (\d+) failed$/, '已停止 $1 个任务，$2 个失败');
}
function translateTimelineMeta(value) {
  return String(value ?? '').replace(/^goal:\s*/, '目标：')
    .replace(/^from\s+/, '来源 ').replace(/^produced\s+/, '产出 ');
}
const primaryLabels = {'Claim':'领取','Heartbeat':'发送心跳','Claimed':'已被领取'};
// intentStatusLabel uses "Concluded" as a status badge, while static detail
// labels use the same word for the conclusion timestamp ("完成时间").
const statusLabels = {'Concluded':'已提交'};
function translateRoot(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const texts = [];
  while (walker.nextNode()) texts.push(walker.currentNode);
  for (const node of texts) {
    const parent = node.parentElement;
    if (!parent || parent.closest('script,style,pre,[x-text],[x-html]')) continue;
    const literal = node.textContent.trim(), translated = translations[literal];
    if (translated) node.textContent = node.textContent.replace(literal, translated);
  }
  root.querySelectorAll?.('template').forEach(t => translateRoot(t.content));
  root.querySelectorAll?.('[placeholder],[title],[aria-label]').forEach(element => {
    for (const attr of ['placeholder','title','aria-label']) {
      const value = element.getAttribute(attr);
      if (translations[value]) element.setAttribute(attr, translations[value]);
    }
  });
}
translateRoot(document.body);
