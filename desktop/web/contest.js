const contestPage = (() => {
  const field = name => document.getElementById('contest-' + name);
  const call = (action, args = {}) => request('/desktop/contest', 'POST', {action, ...args});
  let session, question, wpFolder, agentFile, busy = false, initialized = false, pendingContext = null;
  let saving = Promise.resolve(), draftTimer, editing = false;
  const current = () => ({session: session.id, id: question.id});

  let pending = null, previewData, stepTimer, meterRequest = 0;
  const stepValues = () => Object.fromEntries(new FormData(field('step-form')));
  const files = () => (question?.events || []).filter(e => e.file && typeof e.file === 'object').map(e => e.file);
  const eventTime = value => typeof value === 'string' ? value : '';
  function formatTime(value) {
    const text = eventTime(value);
    if (!text) return '';
    const parsed = new Date(text);
    return Number.isNaN(parsed.getTime()) ? '' : parsed.toLocaleString();
  }
  const pendingKey = () => pending?.id || null;
  const price = v => '¥' + Number(v).toFixed(6);

  async function updateMeter() {
    const seq = ++meterRequest;
    try {
      const data = await call('usage', {session:session.id});
      if (seq !== meterRequest) return;
      field('model').textContent = data.model;
      const meter = field('meter');
      meter.replaceChildren();
      for (const [scope, usage] of [['对话',data.questions[question?.id]],['项目',data.session]]) {
        if (!usage) continue;
        const caption = usage.unpriced && usage.unpriced === usage.calls ? '暂无报价' : '约 ' + price(usage.cny);
        const info = element('div', scope + ' · ' + usage.tokens.toLocaleString() + ' tokens · ');
        info.append(element('strong',caption));
        meter.append(info);
        const text = element('div','命中 ' + usage.cached + ' / 未命中 ' + usage.uncached + ' / 输出 ' + usage.output +
          (usage.unpriced ? ' · 未计价 ' + usage.unpriced + ' 次' : '') +
          (usage.unknown_cache ? ' · 缓存未知 ' + usage.unknown_cache + ' 次' : ''));
        text.className = 'tip';
        meter.append(text);
      }
    } catch {
      if (seq === meterRequest) field('meter').textContent = '用量读取失败';
    }
  }

  function renderPending() {
    field('pending').hidden = !pending;
    field('pending').querySelector('span').textContent = pending ? '随提问发送原图 · ' + pending.name : '';
    field('files').textContent=files().length ? '附件（'+files().length+'）' : '附件管理';
    field('input-folder').hidden=!files().some(file=>file.local_name);

    field('step').textContent = Object.keys(question?.step_draft || {}).length ? '补录代码与输出 · 草稿' : '补录代码与输出';
  }
  function showTools(open) {
    field('tools').hidden = !open;
    field('more').setAttribute('aria-expanded', String(open));
    field('more').textContent = open ? '收起操作' : '更多操作';
  }
  field('more').onclick = () => showTools(field('tools').hidden);
  field('use-answer').onclick = () => {
    if (!field('answer').value && question?.analysis?.answer) {
      field('answer').value = question.analysis.answer;
      field('answer').focus();
      field('use-answer').hidden = true;
    }
  };
  field('answer').oninput = () => {
    field('use-answer').hidden = !!field('answer').value || !question?.analysis?.answer;
  };
  field('input-folder').onclick=()=>run(()=>call('open_inputs',current()));
  function fileJob(task) {
    return run(async () => {
      field('file-error').textContent = '';
      try { await task(); }
      catch (e) { field('file-error').textContent = e.message; throw e; }
    });
  }
  async function openPreview(id) {
    previewData = null;
    field('file-list').replaceChildren(...files().map(f => new Option(f.name, f.id)));
    field('preview').hidden = field('insert').hidden = true;
    field('image').hidden = field('attach').hidden = true;
    field('image').removeAttribute('src');
    field('hex-wrap').open = false;
    field('hex-wrap').hidden = field('insert-hex').hidden = true;
    field('meta').textContent = id ? '正在读取…' : '尚未导入附件';
    if (!id) return;
    field('file-list').value = id;
    const data = await call('preview', {...current(), file:id});
    previewData = data;
    const m = data.file;
    field('meta').textContent = m.name + ' · ' + m.size.toLocaleString() + ' B · ' + m.kind +
      (data.length ? ' · ' + data.length + ' 字符' : '') +
      (data.length > data.text?.length ? '（仅显示前 30 万字符）' : '') + '\nSHA-256 ' + m.sha256;
    field('hex-wrap').hidden = field('insert-hex').hidden = false;
    field('hex').textContent = data.hex;
    if (data.image) {
      field('image').src = data.image;
      field('image').hidden = field('attach').hidden = false;
    } else if (data.text !== undefined) {
      field('preview').value = data.text;
      field('preview').setSelectionRange(0,0);
      field('preview').hidden = field('insert').hidden = false;
      field('insert').textContent = data.length > data.text.length ? '插入选区或预览片段' : '插入选区或全文';
    } else field('hex-wrap').open = true;
  }
  field('files').onclick = () => fileJob(async () => {
    field('library').showModal();
    await openPreview(files().at(-1)?.id);
  });
  field('close-files').onclick = () => field('library').close();
  field('file-list').onchange = () => fileJob(() => openPreview(field('file-list').value));
  field('browse').onclick = () => field('file-input').click();
  field('file-input').onchange = () => {
    const selected = Array.from(field('file-input').files);
    field('file-input').value = '';
    if (!selected.length) return;
    fileJob(async () => {
      const errors = [];
      for (const file of selected) {
        try {
          display(await call('import', {...current(), ...await fileData(file)}));
        } catch (e) { errors.push(file.name + ' · ' + e.message); }
      }
      await openPreview(files().at(-1)?.id);
      field('file-error').textContent = errors.join(' / ');
    });
  };
  function insertFile(mode) {
    if (!previewData || busy) return;
    const data = previewData, input = field('text'), preview = field('preview');
    if (mode === 'image') {
      pending = data.file;
      renderPending();
    } else {
      const hex = mode === 'hex';
      const part = !hex && preview.selectionEnd > preview.selectionStart;
      const text = hex ? data.hex : part ? preview.value.slice(preview.selectionStart,preview.selectionEnd) : preview.value;
      const label = hex ? '文件头 HEX' : part ? '选区' : data.length > data.text.length ? '前 30 万字符' : '全文';
      const addition = '\n【' + data.file.name + ' · ' + label + '】\n' + text + '\n';
      if (input.value.length + addition.length > input.maxLength) {
        field('file-error').textContent = '超过 32 万字符，请缩小选区。';
        return;
      }
      input.value += addition;
    }
    field('library').close();
    input.dispatchEvent(new Event('input'));
    input.focus();
  }
  field('insert').onclick = () => insertFile('text');
  field('insert-hex').onclick = () => insertFile('hex');
  field('attach').onclick = () => insertFile('image');
  field('detach').onclick = () => {
    pending = null;
    renderPending();
    field('text').dispatchEvent(new Event('input'));
  };

  function queueStep() {
    clearTimeout(stepTimer);
    const args = {...current(), ...stepValues()};
    saving = saving.then(async () => {
      await call('step_draft',args);
      question.step_draft = Object.fromEntries(Object.entries(args).filter(([k,v]) =>
        !['session','id'].includes(k) && v.trim()));
      renderPending();
      field('step-state').textContent = '草稿已保存';
    }).catch(() => field('step-state').textContent = '保存失败，请先复制内容');
  }
  const steps = () => question.events.filter(e => e.role === 'step');
  function revisions(name) {
    const options = steps().map((e,i) => new Option('V'+(i+1)+' · '+(e.fields?.operation || e.fields?.status || eventTime(e.time)).slice(0,70), e.turn));
    field(name).replaceChildren(new Option('不关联版本',''),...options);
    field(name).selectedIndex = options.length;
  }
  field('reuse').onclick = () => {
    const saved = steps().find(e => e.turn === field('history').value)?.fields;
    if (!saved) return;
    const form = field('step-form');
    if (Object.values(stepValues()).some(v=>v.trim())) {
      field('step-state').textContent = '请先保存或清空草稿再沿用代码';
      return;
    }
    for (const k of ['input','code','command']) form.elements.namedItem(k).value = saved[k] || '';
    queueStep();
  };
  for (const [btn,input,append] of [['load-runs','runs-json',false],['append','append-file',true]]) {
    field(btn).onclick = () => field(input).click();
    field(input).onchange = () => {
      const selected = Array.from(field(input).files);
      field(input).value = '';
      if (!selected.length) return;
      run(async () => {
        if (append) await saveStepDraft();
        let count = 0;
        try {
          for (const file of selected) {
            if (file.size > 16000000) throw Error('运行记录过大，请拆分为多个文件');
            const data = JSON.parse(await file.text());
            const payload = {runs:data.runs, attachment:data.attachment, title:data.title, source:data.source};
            if (append) {
              display(await call('append_runs',{...current(), ...payload}));
              field('log').close();
            } else {
              const q = await call('import_runs',{session:session.id,title:data.title,source:data.source,
                statement:data.statement,...payload});
              field('picker').prepend(new Option(q.title,q.id));
              display(q);
            }
            count++;
          }
          field('status').textContent = '已导入 '+count+' 份运行记录';
        } catch (e) {
          if (append) field('step-state').textContent = e.message;
          throw Error('成功 '+count+' 份。'+selected[count]?.name+' · '+e.message);
        }
      });
    };
  }
  field('step').onclick = () => {
    revisions('history');
    const form = field('step-form');
    for (const input of form.querySelectorAll('[name]')) input.value = question.step_draft?.[input.name] || '';
    field('step-state').textContent = '';
    field('log').showModal();
  };
  field('step-form').oninput = () => {
    clearExport();
    field('step-state').textContent = '保存中…';
    clearTimeout(stepTimer);
    stepTimer = setTimeout(queueStep,250);
  };
  field('clear-step').onclick = () => { field('step-form').reset(); queueStep(); };
  field('close-log').onclick = () => run(async () => {
    await saveStepDraft();
    field('log').close();
  });
  async function saveStepDraft() {
    clearTimeout(stepTimer);
    const fields = stepValues();
    try {
      await call('step_draft',{...current(),...fields});
      question.step_draft = Object.fromEntries(Object.entries(fields).filter(([,v]) => v.trim()));
      renderPending();
    } catch (e) { field('step-state').textContent = e.message; throw e; }
  }
  field('log').oncancel = e => { e.preventDefault(); field('close-log').click(); };
  field('step-form').onsubmit = e => {
    e.preventDefault();
    clearTimeout(stepTimer);
    const values = stepValues();
    run(async () => {
      try {
        const q = await call('step',{...current(),...values});
        field('log').close();
        display(q);
      } catch (error) { field('step-state').textContent = error.message; throw error; }
    });
  };

  const dialog = field('evidence');
  let evidenceMode, previewURL, proofFile;
  field('now').onclick = () => {
    field('time-origin').value = '本机点击';
    field('submitted').value = new Date(Date.now()+8*3600000).toISOString().slice(0,19);
  };
  const latest = role => (question?.events || []).slice().reverse().find(e => e.role === role);
  function syncTime() {
    const local = ['未提交','仅本地核验'].includes(field('verdict-state').value);
    field('submitted').disabled = field('now').disabled = field('time-origin').disabled = local;
    if (local) field('submitted').value = '';
  }
  field('verdict-state').onchange = syncTime;
  function clearPreview() {
    ++pasteEpoch;
    if (previewURL) URL.revokeObjectURL(previewURL);
    previewURL = proofFile = null;
    field('photo-status').textContent = '';
    field('unproof').hidden = true;
    field('proof-preview').hidden = true;
    field('proof-preview').removeAttribute('src');
  }
  field('unproof').onclick = () => { clearPreview(); field('proof-input').value = ''; };
  field('proof-input').onchange = () => previewProof(field('proof-input').files[0]);
  field('pick-proof').onclick = () => field('proof-input').click();
  let pasteEpoch = 0;
  function pasteProof(file) {
    field('proof-input').value = '';
    previewProof(file);
    field('photo').scrollIntoView({block:'nearest'});
  }
  field('paste-proof').onclick = async () => {
    if (busy || !dialog.open || evidenceMode === 'statement') return;
    const epoch = ++pasteEpoch;
    const valid = () => dialog.open && epoch === pasteEpoch && !busy;
    try {
      const items = await navigator.clipboard.read();
      for (const item of items) {
        const type = item.types.find(t => ['image/png','image/jpeg','image/webp','image/gif'].includes(t));
        if (!type) continue;
        const blob = await item.getType(type);
        if (valid()) pasteProof(new File([blob], '截图.' + type.slice(6), {type}));
        return;
      }
      if (valid()) field('photo-status').textContent = '剪贴板中没有图片，请先截图再按 Ctrl+V。';
    } catch {
      if (valid()) field('photo-status').textContent = '无法读取剪贴板，请直接按 Ctrl+V 或选择文件。';
    }
  };
  document.addEventListener('paste', e => {
    if (!dialog.open || busy || evidenceMode === 'statement' || field('proof-view').open) return;
    const data = e.clipboardData;
    if (!data) return;
    const file = Array.from(data.files || []).find(x => x.type.startsWith('image/')) ||
      Array.from(data.items || []).find(x => x.kind === 'file' && x.type.startsWith('image/'))?.getAsFile();
    if (!file && evidenceMode === 'verdict' && e.target === field('receipt')) {
      e.preventDefault();
      fillReceipt(e.clipboardData.getData('text/plain'));
      return;
    }
    if (!file) return;
    e.preventDefault();
    pasteProof(file);
  });
  field('receipt-file').onchange = async () => {
    const file = field('receipt-file').files[0];
    if (!file) return;
    if (file.size > 17000000) { field('evidence-error').textContent = '回执过大'; return; }
    const id = question.id;
    const text = await file.text();
    if (dialog.open && evidenceMode === 'verdict' && question.id === id) fillReceipt(text);
  };
  function fillReceipt(text) {
      try {
        const receipt = JSON.parse(text);
        if (receipt.url !== field('url').value || !receipt.url)
          throw Error('核验页与回执不匹配，请先核对编号和网址。');
        if(receipt.state==='等待判题')receipt.state='等待核验';
        if (!Array.from(field('verdict-state').options).some(o=>o.value===receipt.state) ||
            ![receipt.answer,receipt.feedback].every(v=>typeof v==='string' && v.length<=100000) ||
            (receipt.submitted && !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$/.test(receipt.submitted)) ||
            ['未提交','仅本地核验'].includes(receipt.state))
          throw Error('请检查提交时间、核验状态、结果和反馈。');
        for (const key of ['platform_time','receipt_id']) {
          if (receipt[key] != null && (typeof receipt[key] !== 'string' || receipt[key].length>256 || /[\r\n]/.test(receipt[key])))
            throw Error('请检查平台时间与回执编号');
        }
        const time = document.createElement('input');
        time.type = 'datetime-local';
        time.value = receipt.submitted || '';
        if (receipt.submitted && !time.value) throw Error('提交时间无效。');
        const data = /^data:image\/(png|jpeg|webp|gif);base64,([A-Za-z0-9+/=]+)$/.exec(receipt.image);
        if (!data || data[2].length > 16*1024*1024) throw Error('请附带不超过 12 MiB 的截图。');
        const bytes = Uint8Array.from(atob(data[2]), c=>c.charCodeAt(0));
        const proof = new File([bytes], 'receipt.'+data[1], {type:'image/'+data[1]});
        field('proof-input').value = '';
        previewProof(proof);
        field('verdict-state').value = receipt.state;
        syncTime();
        field('answer').value = receipt.answer;
        field('answer').oninput();
        field('feedback').value = receipt.feedback;
        field('submitted').value = time.value;
        for (const [id,key] of [['kind','proof_kind'],['time-origin','time_source']]) {
          const select = field(id);
          select.value = Array.from(select.options).some(o=>o.value===receipt[key]) ? receipt[key] : '未标注';
        }
        field('platform').value = receipt.platform_time || '';
        field('receipt-id').value = receipt.receipt_id || '';
        field('server').open = !!(receipt.platform_time || receipt.receipt_id);
        field('receipt').value = '已填入回执，请核对截图和关联版本';
      } catch (err) {
        field('evidence-error').textContent = err instanceof SyntaxError ? '回执格式无效，请粘贴 JSON。' : err.message;
      }
  }
  function previewProof(file) {
    if (!file) return;
    if (!['image/jpeg','image/png','image/webp','image/gif'].includes(file.type) || file.size > 12*1024*1024) {
      field('evidence-error').textContent = '请选择不超过 12 MiB 的 JPEG、PNG、WebP 或 GIF 文件。';
      field('proof-input').value = '';
      return;
    }
    field('evidence-error').textContent = '';
    clearPreview();
    proofFile = file;
    field('photo-status').textContent = file.name + ' · ' + Math.ceil(file.size / 1024) + ' KiB';
    field('unproof').hidden = false;
    previewURL = URL.createObjectURL(file);
    field('proof-preview').onerror = () => {
      clearPreview();
      field('evidence-error').textContent = '无法显示截图，请重新选择。';
    };
    field('proof-preview').src = previewURL;
    field('proof-preview').hidden = false;
  };
  dialog.onclose = clearPreview;
  dialog.oncancel = e => { if (busy) e.preventDefault(); };
  field('evidence-close').onclick = () => dialog.close();
  for (const name of ['statement','verdict','manual']) {
    field(name).onclick = () => {
      const isText = name === 'statement';
      const isManual = name === 'manual';
      evidenceMode = name;
      field('proof-preview').alt = isManual ? '操作截图预览' : '核验截图预览';
      field('server').open = false;
      field('verdict-extra').open = false;
      field('manual-fields').hidden = !isManual;
      field('link-run').hidden = field('photo').hidden = isText;
      field('evidence-form').reset();
      field('answer').oninput();
      const history=field('saved-evidence');
      history.replaceChildren();
      if(!isText && question?.analysis) {
        for(const entry of question.events.filter(e=>e.role===name).reverse()) {
          history.append(element('p',entry.text));
          if(entry.proof) {
            const view=element('button',isManual ? '查看操作截图' : '查看核验截图');
            view.onclick=()=>showProof(entry.proof.id);
            history.append(view);
          }
        }
      }
      field('history-panel').open = false;
      field('history-panel').hidden = !history.childElementCount;
      field('history-panel').querySelector('summary').textContent = '查看历史记录（' + history.querySelectorAll('p').length + '）';
      field('evidence-heading').textContent = isText ? '原始描述' : isManual ? '记录人工操作' : '记录核验情况（仅本地保存）';
      field('statement-fields').hidden = !isText;
      field('verdict-fields').hidden = name !== 'verdict';
      field('prompt').hidden = !isText;
      field('evidence-save').textContent = isText ? '保存任务描述' : isManual ? '保存人工操作' : '保存记录';
      field('solve-pasted').hidden = !isManual || question?.analysis?.status !== 'saved' ||
        !question.analysis.environment_links?.length;
      field('source').value = latest('statement')?.source || '';
      revisions('run');
      if (/^https?:\/\//.test(field('source').value)) field('url').value = field('source').value;
      field('statement-body').value = latest('statement')?.statement || question?.analysis?.statement || '';
      field('evidence-error').textContent = '';
      syncTime();
      dialog.showModal();
      dialog.scrollTop = 0;
      if (isManual) field('operation').focus();
    };
  }
  async function fileData(file) {
    if (file.size > 12 * 1024 * 1024) throw Error('每个文件最多 12 MiB');
    return new Promise((resolve,reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(Error('读取失败'));
      reader.onload = () => resolve({name:file.name, data:reader.result.split(',')[1]});
      reader.readAsDataURL(file);
    });
  }
  function saveEvidence(insert) {
    const statement = field('statement-body').value;
    const source = field('source').value.trim();
    const prior = latest('statement');
    const entry = evidenceMode === 'statement' ? {statement,source} :
      evidenceMode === 'manual' ? {operation:field('operation').value, result:field('transcript').value,run:field('run').value} :
      {proof_kind:proofFile ? field('kind').value : '无截图', time_source:field('time-origin').value,
       platform_time:field('platform').value,receipt_id:field('receipt-id').value,
       state:field('verdict-state').value, submitted:field('submitted').value, feedback:field('feedback').value,
       answer:field('answer').value,url:field('url').value.trim(),run:field('run').value};
    const photo = proofFile;
    if (evidenceMode === 'verdict' && !photo && field('kind').value !== '未标注') {
      field('evidence-error').textContent = '已选择截图来源，请补上截图或改为未标注。';
      return;
    }
    run(async () => {
      try {
        if (insert && statement.length + field('text').value.length + (field('text').value ? 2 : 0) > field('text').maxLength)
          throw Error('任务描述和当前提问合计过长，请先单独保存任务描述。');
        if (evidenceMode !== 'statement' && photo) {
          await field('proof-preview').decode();
          entry.screenshot = await fileData(photo);
        }
        if (evidenceMode !== 'statement' || prior?.statement !== statement || prior?.source !== source)
          display(await call(evidenceMode, {...current(), ...entry}));
        dialog.close();
        if (insert) {
          const input = field('text');
          input.value += (input.value ? '\n\n' : '') + statement;
          input.dispatchEvent(new Event('input'));
          input.focus();
        }
      } catch (e) { field('evidence-error').textContent = e.message; throw e; }
    });
  }
  field('evidence-form').onsubmit = e => { e.preventDefault(); saveEvidence(false); };
  field('solve-pasted').onclick = () => run(async () => {
    const body = field('transcript').value.trim();
    if (!body) throw Error('请先在“结果或转录内容”中粘贴题面正文。');
    if (body.length > 7900) throw Error('题面超过 7900 字，请保留关键描述后重试。');
    const task = body.replace(/(?:https?|wss?|tcp|udp|ssh):\/\/\S+/ig, '[链接]');
    display(await call('manual', {...current(), operation:field('operation').value || '粘贴网页题面',
      result:body, run:field('run').value}));
    dialog.close();
    await analysis.start('分析任务：\n' + task);
    field('status').textContent = '原链接记录已保留；题面已进入自动分析。';
  }, '正在分析粘贴的题面…');
  field('prompt').onclick = () => saveEvidence(true);
  field('proof-close').onclick = () => field('proof-view').close();
  field('proof-view').onclose = () => field('proof').removeAttribute('src');
  function showProof(file) {
    run(async () => {
      const data = await call('proof', {...current(), file});
      field('proof').src = data.image;
      field('proof-view').showModal();
    });
  }
  function archiveChoice() {
    const zip = field('zip').checked;
    field('archive-options').hidden = !zip;
    if (!zip) field('originals').checked = field('proofs').checked = false;
    field('agent-format').textContent = zip ? 'ZIP' : 'Markdown';
  }
  field('zip').onchange = archiveChoice;

  const editor = createEditor({field, call, current, files, fileData, display, run, getQuestion:()=>question, create});
  const analysis = createAnalysis({field, call, current, fileData, display, run, create, editor, update:controls, getQuestion:()=>question});
  function controls() {
    analysis.controls(busy || !session);
    editor.controls(busy || !session || analysis.isRunning());
    const attached=analysis.hasFiles();
    const draft = field('text').value.trim();
    for (const name of ['load-runs','reuse','append','session','new','edit','title','create','picker','chat','note',
                         'manual','complete','statement','verdict','evidence-save','prompt','evidence-close','zip','originals','proofs',
                         'text','export','all','wp','wp-all','agent','agent-all','thinking','save','folder','input-folder','files','step','file-list','insert','insert-hex',
                         'attach','browse','detach','save-step','close-log','clear-step','close-files']) {
      field(name).disabled = busy || !session ||
        (!question && ['picker','export','all','files','step','wp','agent','agent-all','complete','manual','statement','verdict'].includes(name)) ||
        ((draft || pending || attached) && ['export','all','agent','agent-all','complete'].includes(name)) || ((pending || attached) && name === 'note') ||
        (attached && ['session','new','create','picker','files'].includes(name)) ||
        (analysis.isRunning() && ['chat','note','text','manual','verdict','statement','step','complete','files'].includes(name)) ||
        (!draft && (name==='note' || (name==='chat' && !attached)));
    }
    field('wp-all').textContent = question ? '项目模板' : '空白报告模板';
    field('picker').hidden = !question;
    field('picker').labels[0].hidden = !question;
    field('write').hidden = field('wp').hidden = field('complete').hidden = !question;
    field('quick-wp').disabled = field('write').disabled = busy || analysis.isRunning() || !question;
    field('note').hidden = !draft || !!pending || attached;
    for (const name of ['export','all','agent','agent-all','complete']) {
      field(name).title = draft || pending || attached ? '请先发送、保存为笔记或清空草稿' : name === 'complete' ? '导出所有对话、原始附件、截图和项目日志' : '';
    }
  }

  function setDraftStatus(message, failed = false) {
    field('draft').textContent = message;
    field('draft').classList.toggle('warning', failed);
  }

  function clearExport() {
    field('result').textContent = field('path').textContent = '';
    wpFolder = null;
    agentFile = false;
    field('path-info').open = false;
    field('path-info').hidden = field('folder').hidden = true;
  }

  // Coalesce edits while a write is in flight. Never let a stale write follow a send.
  async function persist() {
    if (question && question.draft === field('text').value && !question.draft) setDraftStatus('');
    while (question && (question.draft !== field('text').value || (question.draft_image || null) !== pendingKey())) {
      const text = field('text').value, image_id = pendingKey();
      setDraftStatus('保存中…');
      await call('draft', {...current(), text, image_id});
      question.draft_image = image_id;
      question.draft = text;
      field('picker').selectedOptions[0].text = question.title + (text.trim() ? ' · 草稿' : '');
      setDraftStatus(text.trim() ? '草稿已保存' : '');
    }
  }

  function queueSave() {
    if (busy || !question || analysis.isRunning()) return;
    clearTimeout(draftTimer);
    saving = saving.then(persist).catch(() => setDraftStatus('草稿保存失败，请勿退出', true));
  }
  field('text').oninput = () => {
    controls();
    clearExport();
    if (!question || busy) return;
    setDraftStatus('保存中…');
    clearTimeout(draftTimer);
    draftTimer = setTimeout(queueSave, 250);
  };
  field('text').onblur = queueSave;
  field('text').onkeydown=e=>{
    if(e.key==='Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing){
      e.preventDefault();field('chat').click();
    }
  };
  window.addEventListener('blur', queueSave);
  field('title').oninput = controls;

  async function run(job, progress = '') {
    if (busy) return;
    busy = true;
    clearTimeout(draftTimer);
    controls();
    field('status').classList.remove('warning');
    field('status').textContent = progress;
    field('error').textContent = '';
    try {
      await saving;
      await persist();
      await job();
      if (progress && field('status').textContent === progress) field('status').textContent = '';
    } catch (error) {
      field('status').classList.add('warning');
      field('status').textContent = field('error').textContent = error.message;
      if (question) field('picker').value = question.id;
      if (session) field('session').value = session.id;
    } finally {
      busy = false;
      controls();
    }
  }

  function tick() {
    if (!session) return;
    const clock = field('clock');
    if (!clock) return;
    const labels = {start:'距开始', end:'距结束', deadline:'距材料截止'};
    clock.textContent = clock.title = '';
    clock.classList.remove('warning');
    for (const [key, label] of Object.entries(labels)) {
      if (!session[key]) continue;
      const seconds = Math.ceil((Date.parse(session[key] + ':00+08:00') - Date.now()) / 1000);
      if (seconds <= 0) {
        clock.textContent = key === 'deadline' ? '已过材料截止时间' : key === 'end' ? '已结束' : '进行中';
        continue;
      }
      const days = Math.floor(seconds / 86400);
      const time = [Math.floor(seconds / 3600) % 24, Math.floor(seconds / 60) % 60, seconds % 60]
        .map(n => String(n).padStart(2, '0')).join(':');
      clock.textContent = label + '  ' + (days ? days + ' 天 ' : '') + time;
      clock.title = '北京时间 ' + session[key].replace('T', ' ');
      clock.classList.toggle('warning', seconds <= 900);
      break;
    }
  }

  function element(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  function display(record) {
    if (question?.id !== record?.id) showTools(false);
    question = record;
    editor.refresh(record);
    analysis.refresh(record);
    pending = files().find(f => f.id === record?.draft_image) || null;
    renderPending();
    updateMeter();
    const picker = field('picker');
    picker.value = record?.id || '';
    field('statement').textContent = latest('statement') ? '修改任务描述' : '原始描述';
    field('verdict').textContent = latest('verdict') ? '核验记录' : '记录核验情况';
    for (const option of ['zip','originals','proofs']) field(option).checked = false;
    archiveChoice();
    field('heading').textContent = record?.title || '新对话';
    field('text').value = record?.draft || '';
    setDraftStatus(record?.draft ? '已恢复草稿' : '');
    if (record) picker.selectedOptions[0].text = record.title + ((record.draft || '').trim() ? ' · 草稿' : '');
    clearExport();
    const list = field('events');
    list.replaceChildren();

    const names = {manual:'人工操作',statement:'原始描述', verdict:'核验记录 · 手动录入', user:'我的提问', assistant:'AI 回复', note:'操作笔记', file:'导入附件', step:'手动操作', error:'请求失败'};
    const events = record?.events || [];
    field('talk-pane').classList.toggle('empty',!events.length && !record?.analysis);
    field('text').placeholder=events.length ? '继续输入消息，或粘贴、拖入文件…' : '输入消息，或粘贴、拖入文件…';
    const end=record?.analysis?.finished;
    const autoEnd=record?.analysis?.status==='running' ? events.length - 1 : end ? events.findLastIndex(e=>e.automatic || e.report || e.role==='note' && e.text===record.analysis.phase) : -1;
    let tokens = 0, turns = 0;
    for (const [eventIndex,e] of events.entries()) {
      const row = document.createElement('article');
      row.className = e.role;
      const info = [e.native ? '本地 Python' : e.imported ? '外部运行记录' : names[e.role], formatTime(e.time), e.model];
      if (e.role === 'user') turns++;
      if ('thinking' in e) info.push(e.thinking ? '深度思考' : '普通模式');
      if ('duration_ms' in e) info.push((e.duration_ms / 1000).toFixed(2) + ' s');
      if (e.image_id) info.push('原图 · ' + (files().find(f => f.id === e.image_id)?.name || ''));
      if (e.estimate) info.push((e.estimate.peak ? '高峰' : '空闲') + '约 ' + price(e.estimate.cny));
      if (typeof e.usage?.total_tokens === 'number' && Number.isFinite(e.usage.total_tokens)) tokens += e.usage.total_tokens;
      if(e.wp_screen)continue;
      if(record?.analysis && (e.automatic || e.report || ['step','verdict'].includes(e.role) ||
          (e.role==='manual' && record.analysis.status!=='saved') ||
          (eventIndex<=autoEnd && ['file','statement','note'].includes(e.role)))) continue;
      row.append(element('strong', info.filter(Boolean).join(' · ')));
      if (e.reasoning_content) {
        const detail = document.createElement('details');
        detail.append(element('summary', '查看接口返回的分析'), element('p', e.reasoning_content));
        row.append(detail);
      } else if (e.role === 'assistant' && e.thinking) {
        row.append(element('div', '接口未返回独立分析内容'));
      }
      if (e.role === 'step') {
        const details = document.createElement('details');
        details.append(element('summary', 'V'+(e.revision || steps().indexOf(e)+1)+' · '+(e.native ? (e.fields?.status || '') : e.fields?.operation || e.fields?.status || '查看操作及输出')),
          element('p', e.text ?? ''));
        row.append(details);
      } else if (e.role === 'statement') {
        const details = document.createElement('details');
        details.append(element('summary', '查看任务描述'), element('p', e.text ?? ''));
        row.append(details);
      } else if (e.text !== undefined && e.text !== null) row.append(element('p', e.text));
      if(e.role==='user' && !e.automatic)analysis.historySources(row,e.text);
      if (e.proof) {
        const view = element('button', e.role === 'manual' ? '查看操作截图' : '查看核验截图');
        view.onclick = () => showProof(e.proof.id);
        row.append(view);
      }
      if (e.finish_reason && e.finish_reason !== 'stop') {
        row.append(element('strong', '请检查回复是否完整 · ' + e.finish_reason));
      }
      list.append(row);
    }
    field('count').textContent = turns ? turns + (record.analysis ? ' 次请求 · ' : ' 次提问 · ') + tokens + ' tokens' : '';
    const feed=field('feed');
    feed.scrollTop=list.childElementCount ? feed.scrollHeight : 0;
  }

  async function load(state) {
    state ||= await call('sessions');
    const next = state.sessions.find(s => s.id === state.active);
    const records = await call('list', {session: next.id});
    const selected = records.find(q => q.id === next.last) || records[0];
    const q = selected && await call('read', {session: next.id, id: selected.id});
    session = next;
    field('session').replaceChildren(...state.sessions.map(s => new Option(s.name, s.id)));
    field('session').value = session.id;
    field('session').title = session.name;
    field('naming').open = false;
    field('picker').replaceChildren(...records.map(r => new Option(r.title + (r.draft ? ' · 草稿' : ''), r.id)));
    field('title').value = '';
    display(q);
    tick();
    initialized = true;
  }

  field('session').onchange = () => {
    const id = field('session').value;
    field('session').value = session.id;
    run(async () => load(await call('select', {session:id})));
  };
  for (const action of ['new','edit']) {
    field(action).onclick = () => {
      editing = action === 'edit';
      field('caption').textContent = editing ? '项目信息' : '新建项目';
      field('error').textContent = '';
      for (const input of field('form').querySelectorAll('input')) {
        input.value = editing ? session[input.name] : '';
      }
      field('profile').open = editing && !!(session.team || session.player || session.student_id);
      field('dates').open = editing && !!(session.start || session.end || session.deadline);
      field('save').textContent = editing ? '保存修改' : '创建项目';
      field('dialog').showModal();
    };
  }
  field('cancel').onclick = () => field('dialog').close();
  field('form').onsubmit = event => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(field('form')));
    run(async () => {
      const state = await call(editing ? 'save_session' : 'new_session', {...values, session:session.id});
      await load(state);
      field('dialog').close();
    });
  };
  async function create(title,autoTitle=false,context=null) {
    const firstDraft = !question && field('text').value;
    const body = {session:session.id, title, auto_title:autoTitle, reuse:question?.id};
    if (context?.projectId) body.source_project = String(context.projectId).slice(0,64);
    const q = await call('create', body);
    if(!Array.from(field('picker').options).some(o=>o.value===q.id))
      field('picker').prepend(new Option(q.title, q.id));
    field('naming').open=false;
    display(q);
    if (firstDraft) field('text').value = firstDraft;
    field('title').value = '';
  }
  field('create').onclick = () => {
    const title = field('title').value.trim();
    run(async () => {
      await create(title || '新对话', !title);
      editor.pane(false);
      await persist();
    }).then(() => field('text').focus());
  };
  field('title').onkeydown = event => {if(event.key==='Enter' && !event.isComposing) field('create').click();};
  field('picker').onchange = () => {
    const id = field('picker').value;
    field('picker').value = question.id;
    run(async () => {
      const q = await call('read', {session:session.id, id});
      await call('select', {session:session.id, id});
      display(q);
    });
  };
  for (const action of ['chat','note']) {
    field(action).onclick = () => run(async () => {
      const local=analysis.pathLine(field('text').value);
      if(action==='chat' && local)return analysis.loadPath(local);
      const state=question?.analysis;
      if(action==='chat' && !pending && !analysis.hasFiles() && state?.status==='saved' &&
         state.environment_links?.length && !state.files?.length &&
         /^(?:请)?继续(?:执行|操作|分析)?[。！!…\s]*$/.test(field('text').value.trim())){
        field('text').value='';
        await persist();
        field('status').textContent='网页记录保存在本机。请在输入框粘贴需要讨论的文字并写明问题。';
        field('text').focus();
        return;
      }
      if(action==='chat' && !field('setup').hidden){
        field('setup').click();
        return;
      }
      const raw=field('text').value;
      const text=raw.trim() || '分析附件并说明结果与复现步骤';
      const explicit=/https?:\/\/|^CTFlearn\s+\d+|^(分析任务|任务|新任务|解题|题目|新题|分析附件)[：: ]/i.test(text);
      const first=!question?.events.length;
      const task=explicit || analysis.hasEnvironment(text) || analysis.hasFiles() || (first && /ctflearn|flag|二维码|解题|分析任务|base64|十六进制|hexadecim|统计|求平均/i.test(text));
      if(action==='chat' && !pending && task) {field('status').textContent='';return analysis.start(text);}
      if(!question) {
        await create(field('title').value.trim() || Array.from(text.split('\n')[0]).slice(0,48).join(''));
        field('text').value=raw;
      }
      const capture=action==='chat' && await analysis.beginScreens();
      const q = await call(action, {...current(), text:raw, with_result:true, image_id:pendingKey(), thinking:field('thinking').checked});
      display(q);
      if (q.local_notice) {
        field('status').textContent = q.local_notice;
      } else if (q.events.at(-1)?.role === 'error') {
        field('status').textContent = q.events.at(-1).text;
        field('status').classList.add('warning');
      } else {
        field('status').textContent = '';
        if(capture)await analysis.finishScreens(capture);
      }
    }, action === 'chat' ? '等待 AI 回复，请勿退出…' : '正在保存笔记…');
  }
  for (const name of ['export','all']) {
    field(name).onclick = () => run(async () => {
      clearExport();
      const result = await call(name === 'all' ? 'export_all' : 'export', current());
      field('path').textContent = result.path;
      field('path-info').hidden = field('folder').hidden = false;
      field('result').classList.toggle('warning', !!result.warnings.length);
      field('result').textContent = '已导出 ' + result.count + ' 个对话' +
        (result.warnings.length ? '，请核对总览中的 ' + result.warnings.length + ' 条提醒。' : '。');
    });
  }
  initReportWriter({field,call,current,run,fileData,display,getQuestion:()=>question,
    takeContext:()=>{const context=pendingContext;pendingContext=null;return context;}});
  for (const name of ['wp','wp-all']) {
    field(name).onclick = () => run(async () => {
      clearExport();
      const result = name === 'wp' ? await call('wp', current())
        : await call('wp_all', {session:session.id});
      wpFolder = result.folder;
      field('path').textContent = result.path;
      field('path-info').hidden = field('folder').hidden = false;
      field('result').classList.remove('warning');
      field('result').textContent = '报告模板已导出（Word 和 Markdown）';
    }, '正在生成 WP 模板…');
  }
  for (const name of ['agent','agent-all','complete']) {
    field(name).onclick = () => run(async () => {
      clearExport();
      const full = name === 'complete';
      const zip = full || field('zip').checked;
      const result = await call(name === 'agent' ? 'agent' : 'agent_all', {
        ...current(), zip, originals:full || (zip && field('originals').checked), proofs:full || (zip && field('proofs').checked)
      });
      agentFile = true;
      field('path').textContent = result.path;
      field('path-info').hidden = field('folder').hidden = false;
      field('result').classList.remove('warning');
      field('result').textContent = '已整理 ' + result.count + ' 个对话' +
        (zip ? ' · ZIP 含 ' + result.files + ' 个附件或截图' : ' · Markdown');
      if (full) {
        const logs = await call('export_all', current());
        field('path').textContent = '交接包　' + result.path + '\n项目日志　' + logs.path;
        field('result').classList.toggle('warning', !!logs.warnings.length);
        field('result').textContent += ' · 已另存项目日志' +
          (logs.warnings.length ? '，请检查 ' + logs.warnings.length + ' 条提醒' : '');
      }
      field('result').scrollIntoView({block:'nearest'});
    }, '正在整理记录…');
  }
  field('folder').onclick = () => run(() => wpFolder
    ? call('open_wp', {folder:wpFolder}) : call(agentFile ? 'open_agent' : 'open_exports'));
  function contextSnippet(context) {
    if (!context) return '';
    const lines = [];
    if (context.title) lines.push('任务：' + context.title);
    if (context.origin) lines.push('起点：' + context.origin);
    if (context.goal) lines.push('目标：' + context.goal);
    for (const item of context.materials || []) {
      if (!item || ['origin','goal'].includes(item.kind)) continue;
      const text = String(item.text || '').trim();
      if (text) lines.push(`【${item.label || '任务资料'}】\n${text}`);
    }
    return lines.join('\n\n');
  }
  async function insertContext(context) {
    await ensureLoaded();
    for (let i = 0; i < 40 && (busy || loading); i++) await new Promise(r => setTimeout(r, 100));
    const text = contextSnippet(context);
    if (!text) { field('status').textContent = '没有可引用的任务内容。'; return; }
    const box = field('text');
    const next = (box.value.trimEnd() ? box.value.trimEnd() + '\n\n' : '') + text;
    if (next.length > box.maxLength) { field('status').textContent = '输入框内容接近上限，未能加入任务引用。'; return; }
    box.value = next;
    box.dispatchEvent(new Event('input', {bubbles:true}));
    editor.pane(false);
    box.focus();
    box.selectionStart = box.selectionEnd = box.value.length;
    field('status').textContent = '已加入任务引用，可编辑后发送或存为笔记。';
  }
  let loading = null;
  function ensureLoaded() {
    if (initialized) return Promise.resolve();
    if (!loading) loading = run(async () => { await load(); editor.pane(false); setInterval(tick, 1000); })
      .finally(() => { loading = null; });
    return loading;
  }
  return {
    init() {
      if (!initialized) ensureLoaded();
      else updateMeter();
    },
    async openWriter(context=null) {
      pendingContext = context && typeof context === 'object' ? context : null;
      await ensureLoaded();
      for (let i = 0; i < 40 && (busy || loading); i++) await new Promise(r => setTimeout(r, 100));
      if (pendingContext && question && !(question.events||[]).length && !question.draft && !question.step_draft
          && (question.source_project !== pendingContext.projectId || question.title === '新对话')) {
        const title = String(pendingContext.title || '').trim().slice(0,160) || '新对话';
        try { await create(title, !pendingContext.title, pendingContext); controls(); }
        catch (e) { field('status').textContent = e.message; return; }
      }
      if (!question && session) {
        const title = String(pendingContext?.title || '').trim().slice(0,160) || '新对话';
        try { await create(title, !pendingContext?.title, pendingContext); await persist(); controls(); }
        catch (e) { field('status').textContent = e.message; return; }
      }
      for (let i = 0; i < 30 && (!question || field('write').disabled); i++) await new Promise(r => setTimeout(r, 100));
      if (question && !field('write').disabled) field('write').click();
      else field('status').textContent = '当前对话正在处理中，请稍后再打开 WP。';
    },
    insertContext,
    refresh() { if (initialized) updateMeter(); }
  };
})();
