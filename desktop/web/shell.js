const token=window.DESKTOP_TOKEN||'';let initialized=false,jobPending=false,closePending=false,previousError='',lastLogRevision=-1,noticeTimer=null;
const $=id=>document.getElementById(id);
function notify(message,error=false,source=""){$("notice").dataset.source=source;$('notice').textContent=message;$('notice').classList.remove('hidden');$('notice').classList.toggle('error',error);clearTimeout(noticeTimer);if(!error)noticeTimer=setTimeout(()=>$('notice').classList.add('hidden'),5000);}
let quickSetup=false;
function openEnv(){if(!$('env-dialog').open)$('env-dialog').showModal();}
function closeEnv(){if($('env-dialog').open)$('env-dialog').close();}
let workbenchReturnFocus=null;
let aboutReturnFocus=null;
function openAbout(){const modal=$('about');if(!modal||!modal.classList.contains('hidden'))return;aboutReturnFocus=document.activeElement;modal.classList.remove('hidden');modal.setAttribute('aria-hidden','false');$('about-close')?.focus();}
function closeAbout(){const modal=$('about');if(!modal||modal.classList.contains('hidden'))return;modal.classList.add('hidden');modal.setAttribute('aria-hidden','true');const target=aboutReturnFocus&&aboutReturnFocus!==document.body?aboutReturnFocus:null;aboutReturnFocus=null;setTimeout(()=>target?.focus?.(),0);}
function lockGraph(locked){
  const frame=$('graph');
  if(!frame)return;
  frame.inert=locked;
  if(locked)frame.setAttribute('aria-hidden','true');else frame.removeAttribute('aria-hidden');
}
function setWorkbench(open){
  const drawer=$('contest');
  const wasOpen=!drawer.classList.contains('hidden');
  open=open==null?!wasOpen:!!open;
  if(open&&$('stage').classList.contains('hidden'))show('graph');
  if(open&&!wasOpen)workbenchReturnFocus=document.activeElement;
  drawer.classList.toggle('hidden',!open);
  drawer.setAttribute('aria-hidden',String(!open));
  $('workbench-backdrop')?.classList.toggle('hidden',!open);
  lockGraph(open);
  const tab=$('workbench-tab');
  tab.classList.toggle('active',open);
  tab.setAttribute('aria-pressed',String(open));
  if(open)contestPage.init();
  if(open&&!wasOpen)setTimeout(()=>$('workbench-close')?.focus(),50);
  else if(!open&&wasOpen){
    const target=workbenchReturnFocus&&workbenchReturnFocus!==document.body?workbenchReturnFocus:tab;
    workbenchReturnFocus=null;
    setTimeout(()=>target?.focus?.(),0);
  }
  if($('graph').contentWindow) $('graph').contentWindow.dispatchEvent(new Event('resize'));
  return open;
}
function toggleWorkbench(open){return setWorkbench(open);}
window.cairnWorkbench=async(mode,context=null,options={})=>{try{setWorkbench(true);if(mode==='wp')await contestPage.openWriter(context);else if(options.insert)await contestPage.insertContext(context);else contestPage.init();}catch(error){window.__wbError=error.message;notify(error.message,true);}};
function show(page,quick=false){
  if(page==='home')page='graph';
  if(page==='control'){openEnv();return;}
  closeEnv();
  if(page==='contest'){show('graph');setWorkbench(true);return;}
  if(page!=='settings')page='graph';
  quickSetup=page==='settings' && quick;
  if(page==='settings' && !quickSetup && !$('contest').classList.contains('hidden'))setWorkbench(false);
  if(page==='settings'){
    $('back-model').textContent=quickSetup?'取消':'返回任务过程图';
    $('save-model').textContent=quickSetup?'保存并返回对话':'保存设置';
    if(quickSetup){
      $('advanced-settings').open=$('model-options').open=false;
      $('settings').scrollTop=0;
    }
  }
  $('stage').classList.toggle('hidden',page!=='graph');
  $('settings').classList.toggle('hidden',page!=='settings');
  $('graph-tab').classList.toggle('active',page==='graph');
  $('settings-tab').classList.toggle('active',page==='settings');
  if(page==='graph'){
    if(!$('contest').classList.contains('hidden'))contestPage.init();
    $('graph').contentWindow.dispatchEvent(new Event('resize'));
  }else{loadPreferences();if(page==='settings'&&!quickSetup)loadStorageUsage();}
}
function backFromSettings(){if(quickSetup){$('key').value='';initialized=false;status();show('contest');return;}show('graph');}
async function request(path,method='GET',body){let r;try{r=await fetch(path,{method,headers:{'Content-Type':'application/json','X-Cairn-Token':token},body:body===undefined?undefined:JSON.stringify(body)});}catch(e){throw new Error('无法连接本地服务，请稍后重试。');}const text=await r.text();let data={};if(text){try{data=JSON.parse(text);}catch(e){throw new Error(r.ok?'服务返回了无法解析的内容':'服务返回错误（HTTP '+r.status+'）');}}if(!r.ok){const detail=data&&data.detail;const message=typeof detail==='string'?detail:Array.isArray(detail)?detail.map(item=>item&&item.msg||String(item)).join('；'):'';throw new Error(message||'操作失败（HTTP '+r.status+'）');}return data;}
async function openDockerDesktop(){try{await request('/desktop/action','POST',{action:'open_docker_desktop'});notify('已打开 Docker Desktop，请进入 Settings → Resources → Proxies 配置代理。');}catch(e){notify(e.message,true);}}
let statusRunning=null,statusAgain=false;
function status(){
  if(statusRunning){statusAgain=true;return statusRunning;}
  statusRunning=(async()=>{let result;do{statusAgain=false;result=await statusOnce();}while(statusAgain);return result;})().finally(()=>{statusRunning=null;});
  return statusRunning;
}
async function statusOnce(){try{const s=await request('/desktop/status?log_revision='+lastLogRevision);$('state').textContent=s.busy?'正在处理…':s.foreign_server?'检测到其他位置的服务':s.server?'服务运行中':s.compose_running?'服务仍在运行':s.docker?'服务已停止':'执行环境离线';$('state').classList.toggle('running',s.server);$('docker').textContent=s.docker_text;$('server').textContent=s.foreign_server?'其他位置占用端口':s.server?'运行中':'未运行';$('storage').textContent=s.storage;$('settings-storage').textContent=s.storage;$('contest-setup').hidden=!!s.key_configured;
$('model-options').querySelector('summary').textContent='模型与输出语言 · '+s.model;$('key').placeholder=s.key_configured?'留空使用已保存的密钥':'粘贴 DeepSeek API Key';$('key-state').textContent=s.key_configured?'本机已保存密钥，留空即可继续使用。':'未配置密钥。保存后可使用在线对话。';$('current-model').textContent=s.model;$('current-language').textContent={'zh-CN':'简体中文',en:'English',auto:'跟随原提示词'}[s.output_language]||'跟随原提示词';document.querySelectorAll('[data-job]').forEach(b=>b.disabled=s.busy||jobPending||(b.dataset.job==='start'&&(s.server||s.foreign_server))||(b.dataset.job==='stop'&&!s.compose_running));$('cancel-job').classList.toggle('hidden',!s.busy);const log=$('logs');if(s.log_revision!==lastLogRevision){const nearEnd=log.scrollHeight-log.scrollTop-log.clientHeight<40;log.textContent=s.logs.join('\n');lastLogRevision=s.log_revision;if(nearEnd)log.scrollTop=log.scrollHeight;}const recovering=$('notice').dataset.source==='connection';if(s.error&&(s.error!==previousError||recovering))notify(s.error,true,'service');else if(recovering||(!s.error&&$('notice').dataset.source==='service'))$('notice').classList.add('hidden');previousError=s.error;if(!initialized){$('model').value=s.model;$('output-language').value=s.output_language;initialized=true;}return s;}catch(e){$('state').textContent='状态连接中断';$('state').classList.remove('running');document.querySelectorAll('[data-job]').forEach(b=>b.disabled=true);notify('无法读取本地运行状态，正在自动重连…',true,'connection');return null;}}
async function cancelJob(){try{await request('/desktop/action','POST',{action:'cancel'});notify('已请求取消当前操作。');}catch(e){notify(e.message,true);}}
async function action(name){if(jobPending)return;jobPending=true;document.querySelectorAll('[data-job]').forEach(b=>b.disabled=true);try{await status();const body={action:name};if(name==='save'||name==='start')Object.assign(body,{api_key:$('key').value,model:$('model').value,output_language:$('output-language').value});const result=await request('/desktop/action','POST',body);if(!result.accepted){notify(result.reason||'无需操作');return;}if(name==='save'||name==='start')$('key').value='';if(name==='save')notify('正在保存设置…');else if(name==='start')notify('正在构建并启动，请查看运行日志。');else if(name==='stop')notify('正在停止服务，请稍候。');else if(name==='check')notify('正在检查运行环境，请稍候。');else if(name==='logs')notify('正在读取服务日志，请稍候。');let s,failedReads=0;do{await new Promise(resolve=>setTimeout(resolve,500));s=await status();if(!s&&++failedReads>=6)throw new Error('连续无法读取运行状态；请检查桌面程序。');if(s)failedReads=0;}while(!s||s.busy);if(name==='save'){
  if(!s.error && quickSetup && s.key_configured){
    show('contest');
    $('contest-text').focus();
    notify('设置已保存。确认内容后点击发送。');
  }else notify(s.error||'设置已保存。',!!s.error);
}}catch(e){notify(e.message,true);}finally{jobPending=false;await status();}}
async function loadPreferences(){try{const p=await request('/desktop/preferences');$('layout').value=p.layout_mode||'klay_tb';$('actor').value=p.actor_name==='Human'?'用户':p.actor_name||'用户';$('panel-width').value=p.sidePanelWidth||390;renderClosePreference(p);}catch(e){notify(e.message,true);}}
async function savePreferences(){const width=Number($('panel-width').value);if(!Number.isInteger(width)||width<260||width>1500){notify('详情面板宽度需为 260–1500 的整数。',true);return;}$('save-ui').disabled=true;try{const p=await request('/desktop/preferences','PUT',{layout_mode:$('layout').value,actor_name:$('actor').value.trim()||'用户',sidePanelWidth:width});const frame=$('graph').contentWindow;if(frame.desktopGraphApp)frame.desktopGraphApp.applyDesktopPreferences(p);notify('界面偏好已保存并应用。');}catch(e){notify(e.message,true);}finally{$('save-ui').disabled=false;}}
function renderClosePreference(p){$('close-behavior').value=p.remember_close?p.close_behavior:'ask';$('close-choice').textContent=p.remember_close&&p.close_behavior==='tray'?'已记住：关闭窗口时最小化到系统托盘。托盘菜单退出时仍会确认。':'退出程序前会弹窗确认；你可以选择退出或最小化到托盘。';}
async function saveCloseBehavior(){const button=$('save-close');button.disabled=true;try{const behavior=$('close-behavior').value;const saved=await request('/desktop/preferences','PUT',{remember_close:behavior!=='ask',close_behavior:behavior});renderClosePreference(saved);notify('关闭行为已保存。');}catch(e){notify(e.message,true);}finally{button.disabled=false;}}
async function copyLogs(){const text=$('logs').textContent||'';if(!text){notify('当前没有可复制的运行日志。');return;}try{if(navigator.clipboard?.writeText)await navigator.clipboard.writeText(text);else{const area=document.createElement('textarea');area.value=text;area.style.position='fixed';area.style.opacity='0';document.body.append(area);area.select();const copied=document.execCommand('copy');area.remove();if(!copied)throw new Error('浏览器拒绝复制');}notify('运行日志已复制到剪贴板。');}catch(e){notify('复制失败，请选中日志文本后按 Ctrl+C。',true);}}
function showCloseDialog(){if(closePending)return;$('shutdown-remember').checked=false;$('shutdown-choices').classList.remove('hidden');$('shutdown-wait').classList.add('hidden');$('shutdown-error').classList.add('hidden');$('shutdown-wait-cancel').classList.add('hidden');$('shutdown-overlay').classList.remove('hidden');document.querySelectorAll('.shutdown-option').forEach(b=>b.disabled=false);$('shutdown-cancel').disabled=false;}
function hideCloseDialog(resetTopmost=true){if(closePending)return;$('shutdown-overlay').classList.add('hidden');if(resetTopmost)request('/desktop/window','POST',{action:'dismiss'}).catch(e=>notify(e.message,true));}
function showCloseProgress(){$('shutdown-overlay').classList.remove('hidden');$('shutdown-choices').classList.add('hidden');$('shutdown-wait').classList.remove('hidden');$('shutdown-error').classList.add('hidden');$('shutdown-wait-cancel').classList.add('hidden');}
function closeFailed(message){closePending=false;showCloseProgress();$('shutdown-error').textContent='服务停止失败：'+message+'。可点击“继续使用”返回程序，或“立即退出”（服务可能仍在后台运行）。';$('shutdown-error').classList.remove('hidden');$('shutdown-wait-cancel').classList.remove('hidden');}
async function cancelCloseWait(){if(closePending)return;hideCloseDialog();}
async function closeWindowAction(choice){if(!['exit','tray'].includes(choice)||closePending)return;closePending=true;document.querySelectorAll('.shutdown-option').forEach(b=>b.disabled=true);$('shutdown-cancel').disabled=true;const remember=$('shutdown-remember').checked;try{if(remember){const saved=await request('/desktop/preferences','PUT',{remember_close:true,close_behavior:choice});renderClosePreference(saved);}if(choice==='exit')showCloseProgress();else $('shutdown-overlay').classList.add('hidden');await request('/desktop/window','POST',{action:choice});if(choice==='tray')closePending=false;}catch(e){closePending=false;showCloseDialog();$('shutdown-error').textContent=e.message;$('shutdown-error').classList.remove('hidden');notify(e.message,true);}}
async function forceCloseWindow(){try{await request('/desktop/window','POST',{action:'force_exit'});}catch(e){notify('正在退出…',true);}}
document.addEventListener('keydown',e=>{
  if(e.key!=='Escape')return;
  if(!$('shutdown-overlay').classList.contains('hidden')&&(!$('shutdown-choices').classList.contains('hidden')||!$('shutdown-error').classList.contains('hidden'))){hideCloseDialog();return;}
  if($('env-dialog').open)return;
  if(!$('about').classList.contains('hidden')){e.preventDefault();closeAbout();return;}
  const drawer=$('contest');
  if(!$('stage').classList.contains('hidden')&&!drawer.classList.contains('hidden')&&!drawer.querySelector('dialog[open]')){
    e.preventDefault();
    setWorkbench(false);
  }
});
let storageLoading=null;
function formatBytes(n){if(!Number.isFinite(n)||n<=0)return '0 B';const units=['B','KB','MB','GB','TB'];let value=n,index=0;while(value>=1024&&index<units.length-1){value/=1024;index++;}return (index===0?String(Math.round(value)):value.toFixed(value>=100?0:value>=10?1:2))+' '+units[index];}
function loadStorageUsage(force=false){
  const box=$('storage-usage');if(!box)return Promise.resolve();
  if(storageLoading&&!force)return storageLoading;
  $('storage-total').textContent='正在统计…';
  $('storage-refresh').disabled=true;
  const job=(async()=>{try{
    const data=await request('/desktop/storage');
    box.replaceChildren(...(data.categories||[]).map(item=>{const row=document.createElement('div');row.className='status-line storage-row';const name=document.createElement('span');name.textContent=item.label;const value=document.createElement('span');value.textContent=formatBytes(item.bytes)+(item.files?` · ${item.files} 个文件`:'');row.append(name,value);return row;}));
    $('storage-total').textContent=formatBytes(data.total_bytes)+(data.partial?'（部分）':'');
    $('storage-partial').hidden=!data.partial;
    const stale=data.stale_temp||{files:0,bytes:0};
    const clean=$('storage-clean');
    clean.disabled=!stale.files;
    clean.textContent=stale.files?`清理过期临时项（${stale.files} 个 · ${formatBytes(stale.bytes)}）`:'清理过期临时项';
    $('storage-temp-note').textContent=stale.files?`发现超过 24 小时的临时项 ${stale.files} 个（${formatBytes(stale.bytes)}），清理不会影响报告、对话与附件。`:'没有超过 24 小时的临时项。';
  }catch(e){$('storage-total').textContent='统计失败';$('storage-temp-note').textContent=e.message;}finally{$('storage-refresh').disabled=false;storageLoading=null;}})();
  storageLoading=job;return job;
}
async function cleanupStorage(){
  const button=$('storage-clean');if(!button||button.disabled)return;
  button.disabled=true;
  try{const result=await request('/desktop/storage/cleanup','POST',{confirm:true});notify(`已清理 ${result.removed} 个过期临时项${result.bytes?`，释放 ${formatBytes(result.bytes)}`:''}${result.failed?`；${result.failed} 个无法删除`:''}。`);}
  catch(e){notify(e.message,true);}
  await loadStorageUsage(true);
}
window.addEventListener('DOMContentLoaded',()=>show('graph'));
status();setInterval(()=>{if(!document.hidden)status();},3000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)status();});
