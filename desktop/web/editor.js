function createEditor({field, call, current, files, fileData, display, run, getQuestion, create}) {
  const drafts = new Map();
  const get = field;
  const code = get('code'), versions = get('versions'), input = get('infile');
  const streams = ['stdout','stderr','dependencies'];
  let consent = false, executing = false, locked = false, selected, activeId;
  let output = 'stdout';
  const values = () => ({code:code.value, stdin:get('stdin').value, args:get('args').value, file_id:input.value});
  const revisions = () => (getQuestion()?.events || []).filter(e=>e.role==='step' && e.fields?.code);
  const showInputs = show => {
    get('inputs').hidden = !show;
    get('input-toggle').setAttribute('aria-expanded',String(show));
  };
  function pane(python) {
    get('talk-pane').hidden = python;
    get('editor').hidden = !python;
    get('python').setAttribute('aria-pressed',String(python));
    get('talk').setAttribute('aria-pressed',String(!python));
  }
  get('talk').onclick = () => pane(false);
  get('python').onclick = () => {
    if (getQuestion()) pane(true);
    else run(async () => {await create(get('title').value.trim() || 'Python'); pane(true);});
  };
  get('input-toggle').onclick = () => showInputs(get('inputs').hidden);
  function lines() {
    const count = code.value.split('\n').length;
    const numbers = get('lines');
    if (numbers.dataset.count !== String(count)) {
      numbers.textContent = Array.from({length:count},(_,i)=>i+1).join('\n');
      numbers.dataset.count = count;
    }
    numbers.scrollTop = code.scrollTop;
  }
  function controls(busy) {
    locked = busy;
    for (const name of ['python','talk','versions','source-open','addfile','infile']) get(name).disabled = busy;
    for (const name of ['code','stdin','args']) get(name).readOnly = busy;
    get('run-wp').hidden=!selected?.native;
    get('run-wp').disabled=busy;
    get('execute').disabled = busy || !code.value.trim();
    get('execute').hidden = executing;
    get('stop').hidden = !executing;
  }
  function renderOutput() {
    for (const stream of streams) get(stream).setAttribute('aria-pressed', String(output===stream));
    get('console').textContent = selected?.fields?.[output] || '';
    get('console').scrollTop = 0;
    get('outcome').textContent = executing ? '运行中…' : selected ?
      ['V'+selected.revision, selected.fields?.status, selected.fields?.elapsed].filter(Boolean).join(' · ') : '';
  }
  for (const stream of streams) get(stream).onclick = () => {output=stream; renderOutput();};
  function load(event) {
    selected = event;
    const source = event?.fields || drafts.get(activeId) || {};
    versions.value = event?.turn || '';
    code.value = source.code || '';
    input.value = event?.file_id || source.file_id || '';
    get('stdin').value = source.stdin || '';
    get('args').value = source.args || '';
    showInputs(!!(source.stdin || source.args));
    output = source.stderr && (!source.stdout || source.status!=='exit 0') ? 'stderr' : 'stdout';
    lines();
    controls(locked);
    renderOutput();
  }
  function refresh(record) {
    const changed = activeId !== record?.id;
    activeId = record?.id;
    const runs = revisions().reverse(), file = input.value;
    input.replaceChildren(new Option('无输入附件',''),...files().map(f=>new Option(f.name,f.id)));
    versions.replaceChildren(new Option('编辑中',''),...runs.map(e=>{
      const stamp=typeof e.time==='string'?e.time:'';
      return new Option(['V'+e.revision,e.fields?.status || e.fields?.operation,stamp.slice(11,19)].filter(Boolean).join('  ·  '),e.turn);
    }));
    if (!record) pane(false);
    if (changed || executing || (record?.analysis && runs[0] && !drafts.has(activeId) && !get('talk-pane').hidden)) {
      if (executing) drafts.delete(activeId);
      const latest = drafts.has(activeId) ? null : runs.find(e=>e.native);
      load(latest);
      if (changed && record) pane(!record.analysis && !!(latest || drafts.has(activeId)));
    } else {
      input.value=file;
      versions.value=selected?.turn || '';
    }
  }
  versions.onchange = () => load(revisions().find(e=>e.turn===versions.value));
  function edit() {
    drafts.set(activeId,values());
    if (selected) {
      selected = null;
      versions.value = '';
      renderOutput();
    }
    controls(locked);
  }
  code.onscroll = lines;
  code.oninput = () => {lines();edit();};
  input.onchange = get('stdin').oninput = get('args').oninput = edit;
  code.onkeydown = event => {
    if (locked) return;
    if (event.key==='Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      get('execute').click();
    } else if (event.key==='Tab' && !event.shiftKey) {
      event.preventDefault();
      code.setRangeText('    ',code.selectionStart,code.selectionEnd,'end');
      code.oninput();
    }
  };
  get('source-open').onclick = () => get('source-file').click();
  get('source-file').onchange = event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (file) run(async () => {
      if (file.size>400000) throw Error('代码最多 10 万字符');
      const source = await file.text();
      if (source.length>100000) throw Error('代码最多 10 万字符');
      code.value=source;
      code.oninput();
    });
  };
  get('addfile').onclick = () => get('data-file').click();
  get('data-file').onchange = event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (file) run(async () => {
      const result = await call('import',{...current(), ...await fileData(file)});
      display(result);
      input.value=files().at(-1).id;
      edit();
    });
  };
  function execute() {
    run(async () => {
      executing=true;
      get('stop').disabled=false;
      controls(true);
      get('outcome').textContent='运行中…';
      try {
        const record = await call('python_run',{...current(), ...values()});
        display(record);
      } finally {
        executing=false;
        renderOutput();
      }
    });
  }
  const dialog = get('trust');
  dialog.onclose = () => {
    if (dialog.returnValue==='yes') {consent=true; execute();}
  };
  get('execute').onclick = () => {
    if (consent) execute();
    else {dialog.returnValue=''; dialog.showModal();}
  };
  get('stop').onclick = async () => {
    get('stop').disabled=true;
    try { await call('python_stop',current()); }
    catch (error) {get('status').textContent=error.message; get('stop').disabled=false;}
  };
  return {controls,refresh,pane};
}
