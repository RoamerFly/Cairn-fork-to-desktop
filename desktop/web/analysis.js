function createAnalysis({field,call,current,fileData,display,run,create,editor,getQuestion,update}) {
  const f=field, problem=f('text');
  let chosen=[], locked=true, running=false, timer, job=null, active;
  function enableScreen() {
    const available=!!window.pywebview?.api?.capture_primary;
    f('screen-option').hidden=f('code-shot').hidden=f('snap').hidden=!available;
  }
  window.addEventListener('pywebviewready',enableScreen);
  enableScreen();
  async function screenshot(panel=problem) {
    if(document.hidden || document.querySelector('dialog[open]') || !panel.getClientRects().length)
      throw Error('工作区不可见，已跳过截图');
    await new Promise(resolve=>setTimeout(resolve,300));
    if(document.hidden || document.querySelector('dialog[open]') || !panel.getClientRects().length)throw Error('请返回工作区截图');
    const shot=await window.pywebview.api.capture_primary();
    if(shot.error)throw Error(shot.error);
    return shot;
  }
  f('snap').onclick=()=>run(async()=>{
    const shot=await screenshot();
    display(await call('wp_capture',{...current(),stage:'操作过程',screenshot:shot}));
    f('status').textContent='已将主屏截图加入 WP';
  });
  f('code-shot').onclick=()=>run(async()=>{
    const shot=await screenshot(f('editor'));
    display(await call('wp_capture',{...current(),stage:'操作过程',screenshot:shot}));
    f('status').textContent='已将代码与输出截图加入 WP';
  });
  const gaps=new Map();
  function showGap(id) {
    const message=gaps.get(id);
    f('missed').hidden=!message;
    f('missed').querySelector('span').textContent=message || '';
  }
  f('retry-shot').onclick=()=>run(async()=>{
    const target=current();
    const shot=await screenshot(f('editor').hidden?problem:f('editor'));
    const q=await call('wp_capture',{...target,stage:'操作过程',screenshot:shot});
    gaps.delete(target.id);
    display(q);
    f('status').textContent='已补入当前画面，原时刻未截取。';
  });
  async function beginScreens() {
    if(!f('screen').checked)return null;
    try{return {first:await screenshot()};}catch(e){return {issue:e.message};}
  }
  async function showOutput(q,shots) {
    if(!shots)return;
    const step=q.events.findLast(e=>e.role==='step' && e.automatic && (!q.analysis?.revision || e.revision===q.analysis.revision) && e.fields?.stdout?.trim());
    if(!step)return;
    const text=step.fields.stdout.trim();
    f('abort').hidden=true;
    f('question').textContent='本地运行 · V'+String(step.revision).padStart(3,'0');
    f('public-text').textContent=step.fields.operation || '';
    f('progress').textContent=text.length>650?'实际输出（节选）':'实际输出';
    f('report').textContent=text.slice(0,650);
    f('feed').scrollTop=0;
    try{shots.middle=await screenshot();}catch(e){shots.middleError=e.message;}
  }
  async function finishScreens({first,middle,issue,middleError},completed=true) {
    const missing=[];
    if(!first)missing.push('输入');
    if(middleError){missing.push('运行输出');issue=middleError;}
    const shots=[['开始分析',first],['运行输出',middle]];
    try{shots.push([completed?'分析结果':'处理状态',await screenshot()]);}catch(e){missing.push('结束画面');issue=e.message;}
    let count=0, updated;
    for(const [stage,shot] of shots){
      if(!shot)continue;
      try{
        updated=await call('wp_capture',{...current(),stage,screenshot:shot});
        count++;
      }catch(e){missing.push(stage);issue=e.message;}
    }
    if(missing.length)gaps.set(current().id,'漏截：'+missing.join('、')+'。'+issue);
    else gaps.delete(current().id);
    showGap(current().id);
    if(updated)display(updated);
    f('status').textContent=count?'已将 '+count+' 张主屏截图加入 WP':'';
  }
  function controls(busy) {
    f('retry-shot').disabled=f('code-shot').disabled=f('snap').disabled=busy || running || !getQuestion();
    f('screen').disabled=busy || running;
    locked=busy;
    f('select-data').disabled=busy || running || !f('pending').hidden;
    sources(busy || running);
    const url=hasEnvironment(problem.value);
    f('hint').textContent=url ? (/https?:\/\/(www\.)?ctflearn\.com\/challenge\/\d+/i.test(problem.value) ?
      '将读取公开页面正文，内容和要求发给模型。' : '链接仅保存在本机，点击后才会打开。') :
      chosen.length ? '附件保存在本机，分析时会发送描述、文件名及输出。' : '';
    for(const button of f('chosen').children) button.disabled=busy || running;
  }
  function renderFiles() {
    f('chosen').replaceChildren(...chosen.map((file,i)=>{
      const button=document.createElement('button');
      button.textContent=file.name+'  ×';
      button.title='移除 '+file.name;
      button.onclick=()=>{chosen.splice(i,1);renderFiles();update();};
      return button;
    }));
  }
  f('select-data').onclick=()=>f('data').click();
  function attach(added, local=false) {
    if ((locked && !local) || running || !f('pending').hidden) {
      f('status').textContent='当前无法添加文件，请在输入框可用时重试。';return;
    }
    if(!added.length){f('status').textContent='请直接拖入文件。';return;}
    const files=[...chosen,...added];
    if(files.length>4 || files.some(x=>!x.size || x.size>12*1024*1024)){
      f('status').textContent='支持任意格式。最多 4 个文件，每个须非空且不超过 12 MiB。';
      return;
    }
    chosen=files;
    f('status').textContent='';
    renderFiles();
    update();
    return true;
  }
  f('data').onchange=e=>{attach([...e.target.files]);e.target.value='';};
  document.addEventListener('paste',e=>{
    if (document.querySelector('dialog[open]') || !problem.getClientRects().length) return;
    if (e.target !== problem && e.target.closest?.('input,textarea,[contenteditable=true]')) return;
    const data=e.clipboardData;
    if (!data) return;
    const files=Array.from(data.files || []);
    if (!files.length) {
      for (const item of data.items || []) {
        const file=item.kind==='file' && item.getAsFile();
        if (file) files.push(file);
      }
    }
    if (!files.length) return;
    e.preventDefault();
    attach(files);
  });
  const box=f('talk-pane');
  const dragging=e=>e.dataTransfer && Array.from(e.dataTransfer.types).includes('Files');
  // Stop WebView2 and browsers from navigating away from an in-progress notebook.
  for(const type of ['dragover','drop'])window.addEventListener(type,e=>{
    if(!dragging(e))return;
    e.preventDefault();
    if(type==='drop')box.classList.remove('dragging');
  });
  box.ondragover=e=>{
    if(!dragging(e))return;
    e.preventDefault();
    e.dataTransfer.dropEffect=locked || running ? 'none':'copy';
    if(!locked && !running)box.classList.add('dragging');
  };
  box.ondragleave=e=>{if(!box.contains(e.relatedTarget))box.classList.remove('dragging');};
  box.ondrop=e=>{
    if(!dragging(e))return;
    e.preventDefault();
    box.classList.remove('dragging');
    attach([...e.dataTransfer.files]);
    problem.focus();
  };
  window.addEventListener('blur',()=>box.classList.remove('dragging'));
  function hasEnvironment(value){
    return /[a-z][a-z0-9+.-]{0,24}:\/\/|\bnc\s+\S+\s+\d{1,5}\b|(?:\b(?:[\w-]+\.)+[\w-]+|localhost|\[[\da-f:]+\]):\d{1,5}\b/i.test(value);
  }
  function pathLine(text){
    const line=text.split(/\r?\n/).find(s=>/^\s*["']?[a-z]:[\\/]/i.test(s));
    return line?.trim().replace(/^["']|["']$/g,'') || '';
  }
  function webLinks(text){
    return [...new Set((text.match(/https?:\/\/[^\s<>"'，。；、）】]+/ig)||[])
      .map(s=>s.split('](')[0].replace(/[)\]]+$/,'')))].slice(0,16);
  }
  function action(row,label,fn){
    const b=document.createElement('button');
    b.textContent=label;b.onclick=fn;row.append(b);return b;
  }
  function edge(row,value,index='',busy=false){
    if(!/^https?:\/\//i.test(value))return;
    const button=action(row,'用 Edge 打开'+index,()=>run(()=>call('open_page',{value})));
    button.disabled=busy;
    try{button.title=new URL(value).host;}catch{}
  }
  function sources(busy){
    const row=f('sources'),path=pathLine(problem.value),links=webLinks(problem.value);
    row.hidden=!path && !links.length;
    const signature=JSON.stringify([busy,path,links]);
    if(row.dataset.current===signature)return;
    row.dataset.current=signature;
    row.replaceChildren();
    if(path)action(row,'读取本地路径',()=>run(()=>loadPath(path))).disabled=busy;
    links.forEach((link,i)=>edge(row,link,links.length>1?' '+(i+1):'',busy));
  }
  function fromLocal(data){
    return new File([Uint8Array.from(atob(data.data),c=>c.charCodeAt(0))],data.name);
  }
  async function addPaths(items,path){
    if(!attach(items.map(fromLocal),true))return false;
    problem.value=problem.value.split(/\r?\n/).filter(s=>pathLine(s)!==path).join('\n').trim();
    problem.dispatchEvent(new Event('input'));
    f('status').textContent='已加入附件，确认后点击发送。';
    return true;
  }
  const directory=f('directory');
  f('directory-close').onclick=()=>directory.close();
  async function loadPath(path,folder=path,parents=[]){
    if(!f('pending').hidden)throw Error('请先取消待发送的原图');
    const data=await call('local_path',{value:folder});
    if(!data.folder){await addPaths([data],path);return;}
    const list=f('directory-files'),info=f('directory-info'),add=f('directory-add');
    f('directory-path').textContent=data.folder;
    list.replaceChildren();
    const checks=[];
    const refresh=()=>{
      const n=checks.filter(b=>b.checked).length;
      info.textContent=n?'已选 '+n+' 项，最多共 4 项':data.entries.length?'选择文件，每个不超过 12 MiB':'此目录为空';
      add.disabled=!n || chosen.length+n>4;
    };
    const navigate=(value,stack)=>run(async()=>{
      try{await loadPath(path,value,stack);}catch(err){info.textContent=err.message;}
    });
    if(parents.length)action(list,'返回上一级',()=>navigate(parents.at(-1),parents.slice(0,-1)));
    for(const item of data.entries){
      const full=data.folder+'\\'+item.name;
      if(item.directory){action(list,'📁 '+item.name,()=>navigate(full,[...parents,folder]));continue;}
      const label=document.createElement('label'),box=document.createElement('input');
      box.type='checkbox';box.value=full;box.onchange=refresh;
      box.disabled=!item.size || item.size>12*1024*1024;
      label.append(box,document.createTextNode(item.name+'  ·  '+item.size.toLocaleString()+' B'));
      checks.push(box);list.append(label);
    }
    add.onclick=()=>run(async()=>{
      add.disabled=true;
      try{
        const items=[];
        for(const box of checks.filter(b=>b.checked))items.push(await call('local_file',{value:box.value}));
        if(directory.open && await addPaths(items,path)){directory.close();problem.focus();}
      }catch(err){info.textContent=err.message;add.disabled=false;}
    });
    refresh();
    if(!directory.open)directory.showModal();
  }
  function historySources(row,text){
    const path=pathLine(text);
    if(path)action(row,'读取本地路径',()=>run(()=>loadPath(path)));
    webLinks(text).forEach(link=>edge(row,link));
  }
  function pageRecord(photo){
    if(locked || running)return;
    f('manual').click();
    f('operation').value=photo?'网页截图':'网页摘录';
    f('evidence-save').textContent='保存到当前对话';
    if(photo)f('paste-proof').click();
    else f('transcript').focus();
  }
  function environments(state){
    const row=f('environments');
    const links=state?.environment_links || [];
    row.hidden=!links.length;
    row.replaceChildren();
    if(state?.status==='saved' && links.length){
      action(row,'粘贴截图',()=>pageRecord(true));
      action(row,'粘贴题面并自动分析',()=>pageRecord(false));
    }
    links.forEach((value,i)=>{
      const button=document.createElement('button');
      edge(row,value,links.length>1?' '+(i+1):'');
      const label='复制环境链接'+(links.length>1?' '+(i+1):'');
      button.textContent=label;
      button.onclick=async()=>{
        try{await navigator.clipboard.writeText(value);button.textContent='已复制';}
        catch{window.prompt('请手动复制环境链接',value);}
      };
      row.append(button);
    });
  }
  function show(q) {
    const state=q?.analysis;
    environments(state);
    running=state?.status==='running';
    const form=!state;
    f('analysis').hidden=form;
    if(state)f('talk-pane').classList.remove('empty');
    f('question').textContent=running ? (hasEnvironment(state.statement)?q.title:state.statement) : '';
    f('public-text').textContent=running ? state.public_statement || state.source_notice ||
      q.events.filter(e=>e.file).map(e=>e.file?.name || '').join('、') : '';
    const verdict=q?.events?.findLast(e=>e.role==='verdict' && e.answer===state?.answer);
    let status='';
    if(running){
      const phase=state.phase || '';
      const label=phase.startsWith('运行')?'正在本地运行':/核对|检查|整理/.test(phase)?'正在核对输出':/读取数据|公开/.test(phase)?'正在读取输入':'正在分析';
      const elapsed=Math.max(0,Math.floor((Date.now()-Date.parse(state.started))/1000))||0;
      status=f('abort').disabled?'正在停止…':[label,state.attempts?'第 '+state.attempts+' 轮':'',elapsed+' 秒'].filter(Boolean).join(' · ');
    }
    else if(state?.status==="done" && state.answer) status=({'通过':'已通过','未通过':'未通过','等待核验':'等待核验','仅本地核验':'仅本地核验'})[verdict?.state] || '分析结果 · 待核验';
    else if(state && state.status!=='done') {
      status=(state.phase || '').replace('已保存各次尝试和输出。','').replace('请查看执行记录。','');
    }
    const saved=state?.status==='saved';
    const partial=['failed','stopped'].includes(state?.status);
    if(partial){
      const runs=q.events.filter(e=>e.role==='step' && e.automatic);
      const pending=runs.filter(e=>e.unverified_count).map(e=>'V'+String(e.revision).padStart(3,'0'));
      const files=q.events.filter(e=>e.file && state.files?.includes(e.file.id));
      f('public-text').textContent=files.map(e=>(e.file?.name || '')+' · '+(e.file?.kind || '')).join('、');
      const ok=runs.filter(e=>e.fields?.status==='exit 0').length;
      status=[state.status==='failed'?'未确认结果':'已停止',state.attempts?state.attempts+' 轮分析':'',runs.length?'运行 '+runs.length+' 次，正常退出 '+ok+' 次':'尚未运行脚本'].filter(Boolean).join(' · ')+
        (state.status==='failed' && status?'。'+status:'')+(pending.length?' 待核对版本 '+pending.join('、')+'。':'')+(runs.length?' 在 Python 中选择运行版本，可引用到 WP。':'');
    }
    if(saved){
      const names=q.events.filter(e=>e.file).map(e=>(e.file?.name || '')+' · '+(e.file?.size ?? '')+' B');
      f('public-text').textContent=names.join('、');
      if(state.environment_links?.length && !state.files?.length){
        const count=q.events.filter(e=>e.role==='manual' && !e.wp_screen).length;
        status=count ? '已保存 '+count+' 条本地操作记录，可在 WP 中引用。' : '链接已保存，等待添加网页内容。';
      }
      f('question').textContent=state.statement
        .replace(/\[[^\]\r\n]*\]\(https?:\/\/[^\s)]+\)/ig,'[链接]')
        .replace(/(?:https?|wss?|tcp|udp|ssh):\/\/\S+/ig,'[链接]').slice(0,800);
    }
    f('progress').textContent=status;
    if(saved && state.files?.length){
      const preview=document.createElement('button');
      preview.textContent='查看附件';
      preview.onclick=()=>f('files').click();
      f('environments').hidden=false;
      f('environments').append(preview);
    }
    f('abort').hidden=!running;
    const report=f('report');
    report.replaceChildren();
    const actions=f('answer-actions');
    const ready=state?.status==='done' && !!(state.answer || state.report);
    actions.hidden=!ready && !partial;
    f('quick-wp').hidden=!ready;
    f('wp-done').hidden=true;
    f('write-home').hidden=ready || partial;
    f('write').textContent=partial?'整理过程 WP':ready?'编辑 WP':'写 WP';
    (ready || partial?actions:f('write-home')).prepend(f('write'));
    f('copy-answer')?.remove();
    // Keep the full report in storage and exports, including for earlier notebooks.
    if(ready) {
      const result=state.answer || state.report.split('\n\n复现步骤\n')[0];
      const [answer,...body]=result.split('\n');
      const heading=document.createElement('h3');
      heading.textContent=answer;
      if(state.answer || ready){
        const copy=document.createElement('button');
        copy.id='contest-copy-answer';
        copy.textContent='复制结果';
        copy.onclick=async()=>{
          try{await navigator.clipboard.writeText(state.answer || result);copy.textContent='已复制';}
          catch{copy.textContent='请选中复制';}
        };
        if(ready)actions.prepend(copy);else heading.append(copy);
      }
      report.append(heading,document.createTextNode(body.join('\n').trimStart()));
    }
    controls(locked);
  }
  async function poll(id) {
    if(getQuestion()?.id!==id) return;
    try {
      const q=await call('read',current());
      if(getQuestion()?.id!==id || (!running && !job)) return;
      if(q.analysis && q.analysis.status!=='running'){
        if(job!==id) display(q);
        return;
      }
      if(q.analysis) show(q);
    } catch(error) {
      f('progress').textContent=error.message;
    }
    if(job===id || running) timer=setTimeout(()=>poll(id),900);
  }
  function refresh(q) {
    showGap(q?.id);
    clearTimeout(timer);
    if(active!==q?.id) {
      active=q?.id;
      chosen=[];renderFiles();
      f('abort').disabled=false;
    }
    show(q);
    if(running && job!==active) timer=setTimeout(()=>poll(active),800);
  }
  f('abort').onclick=async()=>{
    f('abort').disabled=true;
    f('progress').textContent='正在停止…';
    try{
      await call('python_stop',current());
    }catch(error){
      f('abort').disabled=false;
      if(running) f('progress').textContent='处理中…';
      f('status').textContent=error.message;
    }
  };
  async function start(text) {
    if(text.length>8000) throw Error('任务描述与要求请控制在 8000 字以内。');
    const original=chosen.slice(), inputs=await Promise.all(chosen.map(fileData));
    const previous=getQuestion(), thinking=f('thinking').checked;
    const firstLine=text.split('\n')[0];
    const title=hasEnvironment(firstLine)?(original[0]?.name || '环境链接'):Array.from(firstLine).slice(0,48).join('');
    const topic=/^https?:\/\/(?:www\.)?ctflearn\.com\/challenge\/(\d+)\/?$/i.exec(firstLine);
    const table=original.some(x=>/\.(csv|tsv|json)$/i.test(x.name));
    const puzzle=!table && /ctflearn|flag|解题|题目|题面|新题|分析任务|任务|新任务|任务描述|二维码|练习|靶场/i.test(text);
    const ids=[];
    try {
      if(!previous || previous.events.some(e=>e.role!=='file')){
        const fallback=original.length && !problem.value.trim() ? original[0].name : title;
        await create(f('title').value.trim() || (topic ? '来源 '+topic[1] : Array.from(fallback).slice(0,80).join('')));
        problem.value=text;
        if(previous){
          await call('draft',{...current(),text});
          await call('draft',{session:previous.session,id:previous.id,text:''});
          const option=Array.from(f('picker').options).find(o=>o.value===previous.id);
          if(option)option.text=previous.title;
        }
      }
      editor.pane(false);
      for(const data of inputs) {
        const updated=await call('import',{...current(),...data,stage:true});
        ids.push(updated.events.at(-1).file.id);
      }
      job=current().id;
      running=true;
      environments(null);
      f('analysis').hidden=false;
      f('talk-pane').classList.remove('empty');
      f('answer-actions').hidden=f('wp-done').hidden=true;
      f('report').replaceChildren();
      f('public-text').textContent='';
      f('question').textContent=hasEnvironment(text)?title:text;
      f('feed').scrollTop=0;
      if(original.length)f('public-text').textContent='输入文件　'+original.map(file=>file.name).join('、');
      f('progress').textContent='处理中…';
      f('abort').disabled=false;
      f('abort').hidden=false;
      problem.value='';
      chosen=[];renderFiles();
      const capture=await beginScreens();
      timer=setTimeout(()=>poll(job),400);
      const q=await call('analyze',{...current(),text,files:ids,thinking,puzzle});
      clearTimeout(timer);
      job=null;
      running=false;
      await showOutput(q,capture);
      display(q);
      editor.pane(false);
      if(capture)await finishScreens(capture,q.analysis?.status==='done');
    } catch(error) {
      running=false;
      if(getQuestion()) display(await call('read',current()));
      if(!getQuestion()?.analysis){
        problem.value=text;
        chosen=original;renderFiles();
        problem.dispatchEvent(new Event('input'));
      }
      throw error;
    } finally {
      job=null;
      clearTimeout(timer);
    }
  }
  return {controls,refresh,start,pathLine,loadPath,historySources,hasEnvironment,beginScreens,finishScreens,hasFiles:()=>chosen.length>0,isRunning:()=>running};
}
