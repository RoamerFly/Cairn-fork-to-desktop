function initReportWriter({field:f,call,current,run,fileData,display,getQuestion,takeContext}) {
  const dialog=f('writer'), body=f('body'), state=f('save-state'), live=f('live');
  let data, scope, section, timer, dirty, saving, folder, working, generation=0;
  const photos=new Map();
  const eventTime = entry => typeof entry?.time==='string' ? entry.time : '';
  function node(tag,text) {
    const el=document.createElement(tag);
    el.textContent=text;
    return el;
  }
  const zoom=f('zoom'), view=f('zoom-view'), ctx=view.getContext('2d');
  let region, source, key, start;
  function draw() {
    ctx.drawImage(source,0,0,view.width,view.height);
    f('zoom-ok').disabled=!region || region[2]-region[0]<100 || region[3]-region[1]<100;
    if(!region)return;
    const [x,y,r,b]=region.map((n,i)=>n*(i%2?view.height:view.width)/10000);
    ctx.fillStyle='#0008';
    ctx.beginPath();
    ctx.rect(0,0,view.width,view.height);
    ctx.rect(x,y,r-x,b-y);
    ctx.fill('evenodd');
    ctx.strokeStyle='#48efce';
    ctx.lineWidth=2;
    ctx.strokeRect(x,y,r-x,b-y);
  }
  function choose(id,img) {
    if(working)return;
    key=id;source=img;start=null;region=data.crops[id];
    const scale=Math.min(1250/img.naturalWidth,700/img.naturalHeight,1);
    view.width=Math.max(1,Math.round(img.naturalWidth*scale));
    view.height=Math.max(1,Math.round(img.naturalHeight*scale));
    f('zoom-remove').hidden=!region;
    draw();
    zoom.showModal();
  }
  function point(e){
    const box=view.getBoundingClientRect();
    return [(e.clientX-box.left)/box.width,(e.clientY-box.top)/box.height]
      .map(n=>Math.round(Math.min(1,Math.max(0,n))*10000));
  }
  view.onpointerdown=e=>{
    view.setPointerCapture(e.pointerId);
    start=point(e);region=null;draw();
  };
  view.onpointermove=e=>{
    if(!start)return;
    const [x,y]=point(e),[a,b]=start;
    region=[Math.min(a,x),Math.min(b,y),Math.max(a,x),Math.max(b,y)];
    draw();
  };
  view.onpointerup=e=>{view.onpointermove(e);start=null;};
  view.onpointercancel=()=>{start=null;};
  f('zoom-cancel').onclick=()=>zoom.close();
  f('zoom-ok').onclick=()=>{data.crops[key]=region;zoom.close();changed();};
  f('zoom-remove').onclick=()=>{delete data.crops[key];zoom.close();changed();};
  function preview() {
    const scroll=live.scrollTop;
    live.replaceChildren(node('h2',getQuestion()?.title || ''),node('small',data.project || ''));
    for(const line of data.info) live.append(node('p',line));
    let figure=0;
    data.fields.forEach(([title],i)=>{
      const text=data.sections[i] || '';
      const selected=data.proofs.filter(id=>(data.layout[id]?.[0] ?? 2)===i);
      if(!text.trim() && !selected.length)return;
      live.append(node('h3',title),node('p',text));
      for(const id of selected){
        const photo=photos.get(id);
        live.append(photo?.src ? photo.cloneNode() : node('small','正在读取截图…'));
        live.append(node('small','图 '+(++figure)+'　'+(data.layout[id]?.[1] || '操作记录')));
        if(photo?.naturalWidth){
          const rect=Array.isArray(data.crops[id]) ? data.crops[id] : null;
          const edit=node('button',rect?'调整局部':'框选放大');
          edit.onclick=()=>choose(id,photo);
          live.append(edit);
          if(rect){
            const [x,y,r,b]=rect.map((n,i)=>Math.round(n*(i%2?photo.naturalHeight:photo.naturalWidth)/10000));
            const detail=node('canvas','');
            const scale=Math.min(1,1200/(r-x),1600/(b-y));
            detail.width=Math.max(1,Math.round((r-x)*scale));
            detail.height=Math.max(1,Math.round((b-y)*scale));
            if(r>x && b>y)detail.getContext('2d').drawImage(photo,x,y,r-x,b-y,0,0,detail.width,detail.height);
            live.append(detail,node('small','图 '+figure+' 局部放大'));
          }
        }
      }
    });
    f('photo-count').textContent=data.proofs.length ? '已选 '+data.proofs.length+' 张' : '';
    const populated=data.sections.filter(x=>x.trim()).length;
    if(!populated && !data.proofs.length)live.append(node('p','填写左侧内容后，这里会显示报告正文。'));
    f('export-report').disabled=working || (!populated && !data.proofs.length);
    live.scrollTop=scroll;
  }
  function select(i) {
    section=i;
    const [title,prompt]=data.fields[i];
    f('section-label').textContent=title;
    body.placeholder=prompt;
    body.value=data.sections[i];
    [...f('sections').children].forEach((b,j)=>b.setAttribute('aria-pressed',String(i===j)));
    body.focus();
  }
  function save() {
    clearTimeout(timer);
    if(saving)return saving;
    saving=(async()=>{
      while(dirty){
        const draft={sections:data.sections.slice(),proofs:data.proofs.slice(),crops:{...data.crops}};
        dirty=false;
        try{
          const res=await call('report_save',{...scope,draft,revision:data.revision});
          data.revision=res.revision;
        }catch(err){dirty=true;throw err;}
        state.textContent='草稿已保存';
      }
    })().finally(()=>{saving=null;});
    return saving;
  }
  function changed() {
    dirty=true;
    state.textContent='正在保存…';
    f('show-report').hidden=true;
    clearTimeout(timer);
    timer=setTimeout(()=>save().catch(err=>state.textContent=err.message),350);
    preview();
  }
  body.oninput=()=>{data.sections[section]=body.value;changed();};
  function loadPhotos(q,seq) {
    const list=f('photo-list');
    list.replaceChildren();
    f('photos').ontoggle=()=>{
      if(seq!==generation || !f('photos').open)return;
      for(const row of list.children){
        if(row.loadPhoto){row.loadPhoto();delete row.loadPhoto;}
      }
    };
    const entries=q.events.filter(e=>e.proof);
    if(!entries.length)list.append(node('p','还没有截图。可在对话中记录核验情况或操作截图。'));
    for(const e of entries){
      const id=e.proof.id;
      const row=document.createElement('label'), box=document.createElement('input'), img=new Image();
      img.alt='截图预览';
      box.type='checkbox';box.checked=data.proofs.includes(id);
      const stamp=eventTime(e);
      row.append(box,img,node('span',(data.layout[id]?.[1] || (e.role==='manual'?'操作':'核验'))+' · '+(stamp?stamp.slice(0,16).replace('T',' '):'时间未知')));
      list.append(row);
      photos.set(id,img);
      box.onchange=()=>{
        if(box.checked && data.proofs.length>=12){box.checked=false;state.textContent='最多选择 12 张截图';return;}
        if(!box.checked)delete data.crops[id];
        data.proofs=box.checked ? [...data.proofs,id] : data.proofs.filter(x=>x!==id);
        changed();
      };
      const show=()=>call('proof',{...scope,file:id}).then(res=>{
        if(seq!==generation)return;
        img.addEventListener('load',()=>{if(seq===generation && data.proofs.includes(id))preview();},{once:true});
        img.src=res.image;
      }).catch(()=>{img.alt='无法读取';});
      if(box.checked || f('photos').open)show();
      else row.loadPhoto=show;
    }
  }
  const quote=f('quote-dialog'), list=f('quote-list'), excerpt=f('quote-text');
  let entries, insertion;
  function prepareQuotes(q, context) {
    const names={user:'我的提问',assistant:'AI 回复',note:'笔记',statement:'原始描述',
                 step:'操作记录',manual:'人工操作',verdict:'核验状态'};
    const fromEvents=q.events.filter(e=>Object.hasOwn(names,e.role) && typeof e.text==='string' && e.text.trim() && e.operation!=='插入报告截图').reverse()
      .map(e=>({...e,quoteLabel:names[e.role],source:e}));
    const fromContext=(context?.materials || []).filter(item=>item && String(item.text || '').trim())
      .map(item=>({role:'context',quoteLabel:item.label || '任务资料',text:String(item.text)}));
    entries=[...fromContext,...fromEvents];
    f('quote').hidden=!entries.length;
    list.replaceChildren(...entries.map((e,i)=>new Option((e.quoteLabel || names[e.role] || '资料')+' · '+String(e.text||'').trim().replace(/\s+/g,' ').slice(0,48),i)));
  }
  function checkQuote(){
    const over=body.value.length+insertion.length+excerpt.value.length-body.maxLength;
    f('quote-add').disabled=!excerpt.value.trim() || over>0;
    f('quote-tip').textContent=over>0 ? '请再删减 '+over+' 个字符' : '插入到「'+data.fields[section][0]+'」';
  }
  excerpt.oninput=checkQuote;
  list.onchange=()=>{
    const e=entries[list.selectedIndex];
    const fields=e.fields;
    excerpt.value=e.role==='step' && e.native ?
      ['V'+String(e.revision).padStart(3,'0')+' · 本地运行 · '+(fields.status==='exit 0'?'正常退出':fields.status),
       fields.stdout && '标准输出\n'+fields.stdout.trimEnd(),
       fields.stderr && '错误输出\n'+fields.stderr.trimEnd()].filter(Boolean).join('\n') : e.text;
    checkQuote();
  };
  f('quote').onclick=()=>{
    const pos=body.selectionEnd;
    const before=pos && body.value[pos-1]!=='\n' ? '\n' : '';
    const after=pos<body.value.length && body.value[pos]!=='\n' ? '\n' : '';
    insertion={pos,before,after,length:before.length+after.length};
    list.selectedIndex=0;
    list.onchange();
    quote.showModal();
  };
  f('quote-cancel').onclick=()=>quote.close();
  f('quote-add').onclick=()=>{
    const {pos,before,after}=insertion;
    body.setRangeText(before+excerpt.value+after,pos,pos,'end');
    quote.close();
    body.focus();
    body.oninput();
  };
  dialog.addEventListener('paste',async event=>{
    const file=Array.from(event.clipboardData?.files || []).find(x=>x.type.startsWith('image/'));
    if(!file)return;
    event.preventDefault();
    if(working)return;
    if(data.proofs.length>=12){state.textContent='最多选择 12 张截图，请先取消勾选一张';return;}
    if(file.size>12*1024*1024){state.textContent='截图不能超过 12 MB';return;}
    lock(true);
    try{
      await save();
      state.textContent='正在保存截图…';
      const q=await call('manual',{...scope,operation:'插入报告截图',screenshot:await fileData(file)});
      display(q);
      data.proofs.push(q.events.at(-1).proof.id);
      photos.clear();
      f('photos').open=true;
      loadPhotos(q,++generation);
      changed();
      await save();
      state.textContent='已插入操作步骤，截图已保存在本对话';
    }catch(err){state.textContent=err.message;}
    finally{lock(false);body.focus();}
  });
  let exportedFolder;
  f('quick-wp').onclick=()=>run(async()=>{
    const target=current(), feedback=f('wp-done');
    feedback.hidden=false;
    f('open-quick').hidden=true;
    const message=feedback.querySelector('span');
    message.textContent='正在导出…';
    try{
      const {revision}=await call('report_read',target);
      const result=await call('report_export',{...target,revision});
      exportedFolder=result.folder;
      message.textContent=(revision?'已按保存的草稿导出':'已按分析结果导出')+' Word 和 Markdown';
      f('open-quick').hidden=false;
    }catch(err){message.textContent=err.message;}
  });
  f('open-quick').onclick=()=>run(()=>call('open_wp',{folder:exportedFolder}));
  f('write').onclick=()=>openWriter();
  f('run-wp').onclick=()=>{
    const entry=getQuestion()?.events.find(e=>e.role==='step' && e.native && e.turn===f('versions').value);
    if(entry)openWriter(entry);
  };
  function openWriter(entry){
    return run(async()=>{
    const context=takeContext?.() || null;
    scope=current();
    const q=getQuestion();
    data=await call('report_read',scope);
    if(!data.crops || typeof data.crops!=='object' || Array.isArray(data.crops))data.crops={};
    let prefilled=false;
    if(context && !data.revision && !data.sections.some(Boolean)){
      const lines=[];
      if(String(context.goal || '').trim())lines.push('目标：'+String(context.goal).trim());
      if(String(context.origin || '').trim())lines.push('起点：'+String(context.origin).trim());
      if(lines.length){data.sections[0]=lines.join('\n');prefilled=true;}
    }
    working=dirty=false;
    folder=null;
    f('show-report').hidden=true;
    f('photos').open=false;
    photos.clear();
    f('wp-done').hidden=true;
    state.textContent=data.revision?'已恢复草稿':prefilled?'已带入任务目标，可补充后导出':['failed','stopped'].includes(q.analysis?.status)?'过程草稿 · 结果待核对':data.sections.some(Boolean)?'已按分析结果整理，请核对后导出':'草稿自动保存在本机';
    f('sections').replaceChildren(...data.fields.map(([title],i)=>{
      const b=node('button',title);
      b.onclick=()=>select(i);
      return b;
    }));
    prepareQuotes(q,context);
    loadPhotos(q,++generation);
    preview();
    dialog.showModal();
    select(entry?2:0);
    live.scrollTop=0;
    if(prefilled)changed();
    if(entry){
      const index=entries.findIndex(item=>item.source===entry);
      if(index>=0){
        body.setSelectionRange(body.value.length,body.value.length);
        f('quote').click();
        list.selectedIndex=index;
        list.onchange();
      }
    }
    });
  }
  function lock(value) {
    working=body.readOnly=value;
    dialog.querySelectorAll('button,input').forEach(el=>el.disabled=value);
    if(!value && dialog.open)preview();
  }
  async function finish(exporting) {
    if(working)return;
    lock(true);
    try{
      await save();
      if(!exporting){generation++;dialog.close();return;}
      state.textContent='正在导出…';
      const result=await call('report_export',{...scope,revision:data.revision});
      folder=result.folder;
      f('show-report').hidden=false;
      state.textContent='已导出 WP.docx 和 WP.md';
    }catch(err){
      state.textContent=err.message;
      if(!exporting && confirm(err.message+'\n草稿尚未保存。放弃本窗口未保存的修改并返回？')){
        generation++;
        dialog.close();
      }
    }
    finally{
      lock(false);
    }
  }
  dialog.oncancel=e=>{e.preventDefault();finish(false);};
  f('writer-close').onclick=()=>finish(false);
  f('export-report').onclick=()=>finish(true);
  f('show-report').onclick=()=>call('open_wp',{folder}).catch(err=>state.textContent=err.message);
}
