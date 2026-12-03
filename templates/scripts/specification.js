/* Загружает, проверяет и сравнивает версии OpenAPI. */
let checkedConnectText=null;
let specRevision=0, updateTimer, specSaving=false, missingRefs=[];
function specChanged(){clearTimeout(updateTimer);specRevision++;clearField('specText');specPreview=null;if($('saveSpec')){$('saveSpec').disabled=true;$('specComparison').hidden=true;$('previewSpec').hidden=true;$('previewSpec').disabled=true;$('updateValidationState').hidden=true;}}
function scheduleUpdate(){specChanged();if(!specSaving&&!project?.active_job_id&&$('specText').value.trim()){const n=$('updateValidationState');n.hidden=false;n.textContent='Проверяем спецификацию...';updateTimer=setTimeout(previewUpdateSpec,350);}}
if(!isConnect){$('specText')?.addEventListener('input',scheduleUpdate);$('updateOrigin')?.addEventListener('input',scheduleUpdate);}
let relatedFiles=[];
function relatedChanged(){if(isConnect){$('specOrigin').dispatchEvent(new Event('input'));}else{scheduleUpdate();}}
function fileSizeLabel(f){return f.size<1024?`${f.size} Б`:`${(f.size/1024).toFixed(1)} КБ`;}
function suggestedPath(f){const candidates=[...new Set(missingRefs.filter(r=>r.split('/').pop()===f.name))];return candidates.length===1?candidates[0]:f.name;}
function renderRelated(){
 const root=$('relatedPaths');root.replaceChildren();$('relatedFileSummary').textContent=relatedFiles.length?`${relatedFiles.length} ${relatedFiles.length===1?'файл':relatedFiles.length>=2&&relatedFiles.length<=4?'файла':'файлов'}`:'Файлы не выбраны';$('relatedCount').textContent=relatedFiles.length?String(relatedFiles.length):'';
 relatedFiles.forEach((entry,i)=>{const f=entry.file;const card=el('div');card.className='related-card';const head=el('div');head.className='related-head';const info=el('div');info.append(el('strong',f.name),el('span',fileSizeLabel(f)));const remove=action('Удалить',()=>{relatedFiles.splice(i,1);renderRelated();relatedChanged();});remove.setAttribute('aria-label','Удалить '+f.name);head.append(info,remove);const d=el('details');d.className='related-path';d.append(el('summary','Путь: '+entry.path));const field=el('div');field.className='field accordion-content';const input=el('input');input.value=entry.path;input.maxLength=2048;input.setAttribute('aria-label','Путь файла '+f.name);input.dataset.relatedIndex=i;input.addEventListener('input',()=>{entry.path=input.value;d.querySelector('summary').textContent='Путь: '+entry.path;relatedChanged();});field.append(input);d.append(field);card.append(head,d);root.append(card);});
}
$('addRelated')?.addEventListener('click',()=>{$('relatedFiles').value='';$('relatedFiles').click();});
$('relatedFiles')?.addEventListener('change',()=>{
 const incoming=Array.from($('relatedFiles').files||[]);for(const f of incoming){const path=suggestedPath(f);const existing=relatedFiles.findIndex(e=>e.path===path);const entry={file:f,path};if(existing>=0)relatedFiles[existing]=entry;else relatedFiles.push(entry);}
 renderRelated();relatedChanged();
});
$('rootPath')?.addEventListener('input',relatedChanged);$('strictValidation')?.addEventListener('change',relatedChanged);
function rememberMissing(error){const match=String(error.message||'').match(/Не приложен связанный файл: (.+)$/);if(match){let ref=match[1];if(ref.startsWith('https://folio-bundle.invalid/'))ref=ref.slice('https://folio-bundle.invalid/'.length);missingRefs=[...new Set([...missingRefs,ref])];}}
function specWarnings(data){const raw=data?.warnings||[];missingRefs=data?.missing_refs||[];const refs=missingRefs.length||raw.some(w=>w.includes('Внешние $ref'));const rest=raw.filter(w=>!refs||!(/Внешние \$ref|Внешняя или некорректная ссылка|Метасхемы с нестандартными URI|Формальная проверка ограничена/.test(w)));return {items:[...new Set(rest.map(w=>w.startsWith('Если абсолютный адрес не указан')?'Адрес API не указан в спецификации. Для сбора запросов его можно указать позже.':w))],refs};}
function showSpecWarnings(node,data){const {items,refs}=specWarnings(data);node.replaceChildren();if(refs){const h=el('strong','Не хватает связанных файлов');node.append(h);if(missingRefs.length){const ul=el('ul');missingRefs.forEach(r=>ul.append(el('li',r)));node.append(ul);}node.append(el('p','Добавьте файлы, чтобы проверить полный контракт.'));node.append(action('Добавить файлы',()=>{$('relatedGroup').open=true;$('addRelated').click();}));}if(items.length){const group=el('div');group.className='spec-warning-list';for(const w of items){const item=el('div');item.className='spec-warning-item';const icon=el('span','!');icon.className='spec-warning-icon';icon.setAttribute('aria-hidden','true');const body=el('div');if(w==='Адрес API не указан в спецификации. Для сбора запросов его можно указать позже.'){body.append(el('strong','Не указан адрес API'),el('p','Для сбора запросов адрес можно указать позже.'));}else body.append(el('p',w));item.append(icon,body);group.append(item);}node.append(group);}node.hidden=!refs&&!items.length;return refs||items.length>0;}
async function specOptions(){
 const related=Object.create(null);if(relatedFiles.length>32)throw Error('До 32 связанных файлов');let bytes=new TextEncoder().encode($('specText')?.value||'').length;
 const entries=relatedFiles.map(e=>({file:e.file,path:e.path.trim()})),files=entries.map(e=>e.file),paths=entries.map(e=>e.path);
 for(let i=0;i<files.length;i++){bytes+=files[i].size;if(bytes>2000000)throw Error('Суммарный размер файлов превышает 2 МБ');if(!paths[i]||Object.hasOwn(related,paths[i]))throw Error('Укажите уникальные пути связанных файлов');related[paths[i]]=await files[i].text();}
 return {related_files:related,root_path:$('rootPath')?.value||'',strict_validation:!!$('strictValidation')?.checked};
}

if(isConnect){
  let source='file',selected=null,textDraft='',fileDraft='',revision=0,validating=false,submitting=false,validationTimer,validationFailed=false,fileTicket=0;
  const feedback=(text='',kind='')=>{const n=$('connectFeedback');n.textContent=text;n.dataset.kind=kind;n.setAttribute('role',kind==='error'?'alert':'status');n.hidden=!text;};
  function syncConnect(){
    const file=source==='file', text=$('specText').value, ready=checkedConnectText!==null&&checkedConnectText===text;
    $('uploadArea').hidden=!file||!!selected;$('selectedFile').hidden=!file||!selected;$('textArea').hidden=file;
    $('sourceFile').setAttribute('aria-pressed',String(file));$('sourceText').setAttribute('aria-pressed',String(!file&&$('sourceUrlTab')?.getAttribute('aria-pressed')!=='true'));if($('sourceUrlTab')?.getAttribute('aria-pressed')==='true')$('sourceFile').setAttribute('aria-pressed','false');
    $('validation').hidden=!ready;$('connectOptions').hidden=!ready;
    $('validateSpec').hidden=!validationFailed||validating||!text.trim();
    $('validateSpec').disabled=validating||submitting||!text.trim();
    $('connectSubmit').disabled=!ready||validating||submitting;
    $('connectSubmit').textContent=submitting?'Создаём...':'Создать проект';
    for(const id of ['sourceFile','sourceText','chooseSpec','replaceSpec','specText','specOrigin','name','baseUrl','author','toggleConnectOptions','serverChoice','relatedFiles','addRelated','rootPath','strictValidation'])$(id).disabled=submitting;
    $('relatedPaths').querySelectorAll('input,button').forEach(n=>n.disabled=submitting);$('connectForm').setAttribute('aria-busy',String(submitting||validating));
  }
  function invalidate(reset=false){clearTimeout(validationTimer);revision++;validating=false;validationFailed=false;checkedConnectText=null;feedback();if(reset){$('name').value='';$('baseUrl').value='';$('baseUrl').dataset.manual='';$('author').value='';missingRefs=[];}syncConnect();return revision;}
  function scheduleConnect(){invalidate();if($('specText').value.trim()){feedback('Проверяем спецификацию...');validationTimer=setTimeout(validateConnect,350);}}
  function setSource(next){if(source===next||submitting)return;if(source==='text')textDraft=$('specText').value;fileTicket++;source=next;$('specText').value=next==='file'?fileDraft:textDraft;scheduleConnect();if(next==='text')$('specText').focus();}
  async function validateConnect(){
    if(submitting||!$('specText').value.trim())return;
    clearTimeout(validationTimer);const text=$('specText').value,ticket=++revision;checkedConnectText=null;validating=true;validationFailed=false;feedback('Проверяем спецификацию...');syncConnect();
    try{
      if(new TextEncoder().encode(text).length>2000000)throw Error('Размер спецификации превышает 2 МБ.');
      const r=await request('/api/spec/validate','POST',{yaml:text,source_url:$('specOrigin').value,...await specOptions()});if(ticket!==revision||text!==$('specText').value)return;
      const status=r.compatibility?.validation?.status;const warnings=showSpecWarnings($('previewWarnings'),r.compatibility);const kind=status==='valid'&&!warnings?'valid':status==='invalid'||warnings?'warning':'neutral';$('validation').dataset.state=kind;$('validation').querySelector('.connect-valid-mark').dataset.icon=kind;$('validation').querySelector('.connect-preview-title strong').textContent=kind==='valid'?'Спецификация соответствует стандарту':kind==='warning'?'Есть замечания к спецификации':'Базовая проверка завершена';$('previewTitle').textContent=r.title;$('previewVersion').textContent=r.version;$('previewEndpoints').textContent=r.endpoints;
      $('name').placeholder=r.title;$('baseUrl').placeholder=r.base_url||'https://api.example.com';if(!$('baseUrl').dataset.manual)$('baseUrl').value=r.base_url||'';populateServers(r.server_inventory,'connectServerUrls','serverChoice','previewServerChoice',$('baseUrl').value);$('previewUrl').textContent=$('baseUrl').value||'Не указан';
      checkedConnectText=text;feedback();
    }catch(e){if(ticket===revision){validationFailed=true;rememberMissing(e);feedback(e.message||'Не удалось проверить спецификацию.','error');}}
    finally{if(ticket===revision){validating=false;syncConnect();}}
  }
  async function loadFile(f){
    if(!f||submitting)return;source='file';selected=f;fileDraft='';$('specText').value='';invalidate(true);const ticket=++fileTicket;$('fileName').textContent=f.name;$('fileSize').textContent=f.size<1024?`${f.size} Б`:`${(f.size/1024).toFixed(1)} КБ`;syncConnect();
    if(f.size>2000000){feedback('Размер файла превышает 2 МБ. Выберите другой файл.','error');return;}
    if(!/\.(yaml|yml|json)$/i.test(f.name)){feedback('Выберите файл YAML или JSON.','error');return;}
    validating=true;feedback('Читаем файл...');syncConnect();
    try{const text=await f.text();if(ticket!==fileTicket||source!=='file')return;fileDraft=text;$('specText').value=text;if(!text.trim()){validating=false;feedback('Файл пуст. Выберите другую спецификацию.','error');syncConnect();return;}await validateConnect();}catch(e){if(ticket===fileTicket){validating=false;feedback('Не удалось прочитать файл. Попробуйте другой.','error');syncConnect();}}
  }
  $('sourceFile').addEventListener('click',()=>setSource('file'));$('sourceText').addEventListener('click',()=>setSource('text'));
  for(const id of ['chooseSpec','replaceSpec'])$(id).addEventListener('click',()=>{$('specFile').value='';$('specFile').click();});
  $('specFile').addEventListener('change',()=>loadFile($('specFile').files[0]));
  for(const id of ['uploadArea','selectedFile']){const area=$(id);area.addEventListener('dragover',e=>{e.preventDefault();area.classList.add('dragover');});area.addEventListener('dragleave',()=>area.classList.remove('dragover'));area.addEventListener('drop',e=>{e.preventDefault();area.classList.remove('dragover');loadFile(e.dataTransfer.files[0]);});}
  $('serverChoice').addEventListener('change',()=>{$('baseUrl').dataset.manual='1';$('baseUrl').value=$('serverChoice').value;$('previewUrl').textContent=$('baseUrl').value||'Не выбран';});$('baseUrl').addEventListener('input',()=>{$('baseUrl').dataset.manual='1';$('serverChoice').value=$('baseUrl').value;$('previewUrl').textContent=$('baseUrl').value||'Не указан';});$('specOrigin').addEventListener('input',scheduleConnect);$('specText').addEventListener('input',scheduleConnect);$('validateSpec').addEventListener('click',validateConnect);
  $('toggleConnectOptions').addEventListener('click',()=>{const open=$('connectOptionsBody').hidden;$('connectOptionsBody').hidden=!open;$('toggleConnectOptions').setAttribute('aria-expanded',String(open));});
  $('connectForm').addEventListener('submit',async e=>{
    e.preventDefault();if(submitting||validating||checkedConnectText===null||checkedConnectText!==$('specText').value)return;
    submitting=true;feedback();syncConnect();let p;
    try{const payload={yaml:checkedConnectText,source_url:$('specOrigin').value,name:$('name').value,base_url:$('baseUrl').value,author:$('author').value,defer_key:true,...await specOptions()};p=await request('/api/projects','POST',payload);}catch(err){submitting=false;feedback(err.message,'error');syncConnect();return;}
    $('connectEditor').hidden=true;$('connectSuccess').hidden=false;$('connectedSummary').textContent=`${p.name}, версия ${p.version}, методов: ${p.endpoint_count}`;$('firstProject').href='/projects/'+p.api_id;$('firstGenerate').href='/projects/'+p.api_id;$('firstIntegration').href='/projects/'+p.api_id+'#integration';visibleScroll($('connectSuccess'));
    $('firstMark').innerHTML='<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 4 5 10-12"/></svg>';$('firstHeading').textContent='Всё готово для создания документации';$('firstStatus').textContent='Можно создать документацию или сначала настроить сбор запросов.';$('firstProgress').hidden=true;$('firstGenerate').href='/projects/'+p.api_id+'#generate';$('firstGenerate').textContent='Создать документацию';if(p.documentation_imported){$('firstHeading').textContent='Документация восстановлена';$('firstStatus').textContent='Пояснения импортированы из OpenAPI Folio. Новый журнал пока пуст.';$('firstGenerate').href='/projects/'+p.api_id;$('firstGenerate').textContent='Открыть документацию';}
  });
  syncConnect();
}
async function previewUpdateSpec(){
 clearTimeout(updateTimer);if(specSaving||project?.active_job_id)return;const text=$('specText').value,ticket=++specRevision,b=$('previewSpec');const state=$('updateValidationState');state.hidden=false;state.dataset.state='neutral';state.textContent='Проверяем спецификацию...';b.hidden=true;
 specPreview=null;$('saveSpec').disabled=true;$('specComparison').hidden=true;b.disabled=true;
 if(!text.trim()){state.hidden=true;return;}
 try{const r=await request('/api/projects/'+apiId+'/spec/preview','POST',{yaml:text,source_url:$('updateOrigin').value,...await specOptions()});if(ticket!==specRevision||text!==$('specText').value||!$('login').hidden)return;
 specPreview={...r,text};clearField('specText');$('contextMessage').textContent='';const comparison=$('specComparison');comparison.replaceChildren();comparison.hidden=false;const notes=el('div');notes.className='connect-warnings';comparison.append(notes);const compatibility=r.compatibility||{};const warnings=showSpecWarnings(notes,project.base_url?{...compatibility,warnings:(compatibility.warnings||[]).filter(w=>!w.startsWith('Если абсолютный адрес не указан'))}:compatibility);state.textContent=warnings?'Проверка завершена с замечаниями':r.compatibility?.validation?.status==='valid'?'Спецификация соответствует стандарту':'Базовая проверка завершена';state.dataset.state=warnings?'warning':r.compatibility?.validation?.status==='valid'?'valid':'neutral';const c=r.comparison;
 const title=el('h3','Изменения спецификации');const metrics=el('div');metrics.className='comparison-metrics';for(const [label,list] of [['Добавлено',c.added],['Изменено',c.changed],['Удалено',c.removed]]){const cell=el('div');cell.append(el('span',label),el('strong',String(list.length)));metrics.append(cell);}comparison.prepend(title,metrics);
 if(project.base_url&&!r.server_inventory?.candidates?.length){for(const item of notes.querySelectorAll('p, small, span'))if(item.textContent==='Для сбора запросов адрес можно указать позже.')item.textContent='Сохранится ранее настроенный адрес API.';}
 for(const [key,label] of [['added','Добавленные методы'],['changed','Изменённые методы'],['removed','Удалённые методы']])if(c[key].length){const group=el('section');group.className='comparison-group';group.append(el('h4',label));for(const name of c[key]){const row=el('div');row.className='comparison-method';const [verb,...parts]=name.split(' ');const heading=el('div');heading.className='comparison-method-head';heading.append(method(verb),el('code',parts.join(' ')));row.append(heading);const detail=(c.details||[]).find(x=>x.method===name);if(detail)for(const field of detail.fields)row.append(el('small',field));for(const risk of (c.potential_breaking||[]).filter(x=>x.method===name)){const warning=el('div');warning.className='comparison-risk';warning.append(el('strong',risk.reason),el('small','Возможное нарушение обратной совместимости'));row.append(warning);}group.append(row);}comparison.append(group);}
 if(c.contract_fields?.length||c.version_before!==c.version_after){const general=el('section');general.className='comparison-group';general.append(el('h4','Общие изменения'));if(c.version_before!==c.version_after){const v=el('div');v.className='comparison-version';v.append(el('span','Версия'),el('code',c.version_before||'Не указана'),el('span','Новая версия'),el('code',c.version_after||'Не указана'));general.append(v);}for(const field of c.contract_fields||[])general.append(el('p',field));comparison.append(general);}
 if(c.servers_changed&&r.server_inventory?.candidates?.length){const d=el('details');d.className='comparison-servers';d.append(el('summary','Серверы новой спецификации'));for(const server of r.server_inventory.candidates)d.append(el('p',server.url));comparison.append(d);}
 $('saveSpec').disabled=!!project?.active_job_id;
 }catch(e){if(ticket===specRevision){state.hidden=true;b.hidden=false;rememberMissing(e);fieldError('specText',e);}}finally{if(ticket===specRevision)b.disabled=!!project?.active_job_id;}
}
if(!isConnect&&$('updateUpload')){
 let fileMode=true,selectedUpdate=null,fileText='',textDraft='',readTicket=0;
 const updateSource=file=>{if(file===fileMode)return;readTicket++;if(fileMode)fileText=$('specText').value;else textDraft=$('specText').value;fileMode=file;$('updateUpload').hidden=!file||!!selectedUpdate;$('updateSelected').hidden=!file||!selectedUpdate;$('updateText').hidden=file;$('updateSourceFile').setAttribute('aria-pressed',String(file));$('updateSourceText').setAttribute('aria-pressed',String(!file));$('specText').value=file?fileText:textDraft;scheduleUpdate();};
 $('updateSourceFile').addEventListener('click',()=>updateSource(true));$('updateSourceText').addEventListener('click',()=>updateSource(false));
 for(const id of ['chooseUpdateSpec','replaceUpdateSpec'])$(id).addEventListener('click',()=>{$('specFile').value='';$('specFile').click();});
 async function readSpecFile(f){if(!f)return;const ticket=++readTicket;specChanged();$('specText').value='';selectedUpdate=f;fileText='';$('updateFileName').textContent=f.name;$('updateFileSize').textContent=fileSizeLabel(f);$('updateUpload').hidden=true;$('updateSelected').hidden=false;$('contextMessage').textContent='';$('previewSpec').disabled=true;
 try{if(f.size>2000000)throw Error('OpenAPI: до 2 МБ');if(!/\.(yaml|yml|json)$/i.test(f.name))throw Error('Выберите файл YAML или JSON.');const text=await f.text();if(ticket!==readTicket)return;if(!text.trim())throw Error('Файл пуст. Выберите другую спецификацию.');fileText=text;$('specText').value=text;await previewUpdateSpec();}catch(e){if(ticket===readTicket)fieldError('specText',e);}}
 $('specFile').addEventListener('change',()=>readSpecFile($('specFile').files[0]));
 for(const id of ['updateUpload','updateSelected']){const area=$(id);area.addEventListener('dragover',e=>{e.preventDefault();area.classList.add('dragover');});area.addEventListener('dragleave',()=>area.classList.remove('dragover'));area.addEventListener('drop',e=>{e.preventDefault();area.classList.remove('dragover');readSpecFile(e.dataTransfer.files[0]);});}
 $('updateSpec').addEventListener('folio-spec-saved',()=>{readTicket++;selectedUpdate=null;fileText='';textDraft='';fileMode=true;$('updateUpload').hidden=false;$('updateSelected').hidden=true;$('updateText').hidden=true;$('updateSourceFile').setAttribute('aria-pressed','true');$('updateSourceText').setAttribute('aria-pressed','false');$('sourceUrlTab')?.setAttribute('aria-pressed','false');if($('urlImportGroup'))$('urlImportGroup').hidden=true;for(const id of ['updateUpload','updateSelected','updateText'])$(id).classList.remove('url-mode-hidden');relatedFiles=[];missingRefs=[];renderRelated();$('rootPath').value='';$('relatedGroup').open=false;});
}
$('previewSpec')?.addEventListener('click',previewUpdateSpec);
form('updateSpec',async()=>{if(!specPreview||specPreview.text!==$('specText').value)throw Error('Дождитесь проверки новой версии');const sent=$('specText').value;specSaving=true;$('specFields').disabled=true;try{const saved=await request('/api/projects/'+apiId+'/spec','POST',{yaml:sent,source_url:$('updateOrigin').value,expected_spec_id:specPreview.base_spec_id,...await specOptions()});$('specText').value='';specChanged();specLoaded=false;$('updateSpec').dispatchEvent(new Event('folio-spec-saved'));closeContext();showToast(saved.documentation_imported?'Документация восстановлена':'Спецификация обновлена');await loadProject();}finally{specSaving=false;$('specFields').disabled=!!project?.active_job_id;}},'specText');
$('generateAfterSpec')?.addEventListener('click',async()=>{const closed=await folioClose($('contextDialog'));if(!closed)return;contextOpener=null;location.hash='overview';tab();await prepare();});
// Снимки импорта являются редактируемыми черновиками и не сохраняются автоматически.
let remoteDraftTicket=0;
function installSpecDraft(r){
 const origin=$(isConnect?'specOrigin':'updateOrigin');
 $(isConnect?'sourceText':'updateSourceText').click();
 relatedFiles=[];missingRefs=[];renderRelated();$('rootPath').value='';
 origin.value=r.source_url||'';$('specText').value=r.yaml;
 $('specText').dispatchEvent(new Event('input'));
}
function specVersionActions(v,p){
 const n=el('div');n.className='spec-version-actions';const download=link('Скачать','/projects/'+apiId+'/specs/'+v.spec_id+'/openapi');download.download='openapi-'+v.version+'.yaml';n.append(download);
 if(v.spec_id!==p.active_spec_id){const b=action('Восстановить',async()=>{
  if(project?.active_job_id||specSaving)throw Error('Дождитесь завершения генерации');
  if($('specText').value.trim()&&b.dataset.confirm!=='yes'){b.dataset.confirm='yes';b.textContent='Заменить черновик?';return;}
  const ticket=++remoteDraftTicket, before=$('specText').value, active=project.active_spec_id;
  b.disabled=true;try{const r=await request('/api/projects/'+apiId+'/spec/restore-draft','POST',{spec_id:v.spec_id});
  if(ticket!==remoteDraftTicket||before!==$('specText').value||project.active_spec_id!==active||project.active_job_id||!$('contextDialog').open)return;
  installSpecDraft(r);$('contextMessage').textContent='Старая версия загружена для сравнения. Сохраните её как новую.';
  }finally{b.disabled=false;b.dataset.confirm='';b.textContent='Восстановить';}
 });b.disabled=!!p.active_job_id;n.append(b);}
 return n;
}
$('fetchRemoteSpec')?.addEventListener('click',async()=>{
 const b=$('fetchRemoteSpec'),input=$('remoteSpecUrl'),status=$('fetchSpecStatus'),url=input.value.trim();
 if(!url||!input.checkValidity()){input.reportValidity();status.hidden=false;status.textContent='Укажите HTTPS-адрес спецификации.';return;}
 if(($('specText').value.trim()||relatedFiles.length)&&b.dataset.confirm!==url){b.dataset.confirm=url;b.textContent='Заменить черновик';return;}
 const before=$('specText').value,origin=$(isConnect?'specOrigin':'updateOrigin').value,related=JSON.stringify(relatedFiles.map(x=>[x.path,x.file.name,x.file.size,x.file.lastModified])), ticket=++remoteDraftTicket;
 b.disabled=true;status.hidden=false;status.textContent='Загружаем спецификацию...';
 try{const r=await request('/api/spec/fetch','POST',{url});
 if(ticket!==remoteDraftTicket||before!==$('specText').value||origin!==$(isConnect?'specOrigin':'updateOrigin').value||related!==JSON.stringify(relatedFiles.map(x=>[x.path,x.file.name,x.file.size,x.file.lastModified]))||url!==input.value.trim()||!$('login').hidden||(!isConnect&&(!$('contextDialog').open||project?.active_job_id||specSaving))){status.textContent='Черновик изменился. Повторите загрузку.';return;}
 if(isConnect&&$('connectEditor').hidden)return;
 installSpecDraft(r);status.textContent='Спецификация загружена'+(r.related_count?'. Связанных файлов: '+r.related_count:'')+'.';
 }catch(e){status.textContent=e.message;}finally{b.disabled=false;b.dataset.confirm='';b.textContent='Загрузить';}
});
const urlTab=$('sourceUrlTab');if(urlTab){const tabs=[ $(isConnect?'sourceFile':'updateSourceFile'),$(isConnect?'sourceText':'updateSourceText') ];const group=$('urlImportGroup');function closeUrlMode(event){group.hidden=true;urlTab.setAttribute('aria-pressed','false');for(const tab of tabs)tab.setAttribute('aria-pressed',String(tab===event.currentTarget));for(const id of isConnect?['uploadArea','selectedFile','textArea']:['updateUpload','updateSelected','updateText'])$(id).classList.remove('url-mode-hidden');}for(const tab of tabs)tab.addEventListener('click',closeUrlMode);urlTab.addEventListener('click',()=>{group.hidden=false;group.open=true;urlTab.setAttribute('aria-pressed','true');for(const tab of tabs)tab.setAttribute('aria-pressed','false');for(const id of isConnect?['uploadArea','selectedFile','textArea']:['updateUpload','updateSelected','updateText'])$(id).classList.add('url-mode-hidden');$('remoteSpecUrl').focus();});}
$('remoteSpecUrl')?.addEventListener('input',()=>{const b=$('fetchRemoteSpec');b.dataset.confirm='';b.textContent='Загрузить';});
