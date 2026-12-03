/* Управляет входом и состоянием сессии в браузере. */
function keyError(text='') {const n=$('adminToken'),e=$('authKeyError');e.textContent=text;e.hidden=!text;if(text)n.setAttribute('aria-invalid','true');else n.removeAttribute('aria-invalid');}
function authNotice(text='') {const e=$('authSubmitError');e.textContent=text;e.hidden=!text;}
function revealKey(show){const n=$('adminToken'),b=$('showPassword');n.type=show?'text':'password';const label=show?'Скрыть ключ':'Показать ключ';b.setAttribute('aria-pressed',String(show));b.setAttribute('aria-label',label);b.title=label;}
function expireSession(){
 if(!$('login').hidden)return;
 const panel=contextNode?.dataset.panel||'';
 const fields=panel==='settings'?['settingName','captureBodies','bodyFields']:panel==='integration'?['proxyTarget']:[];
 resumeDraft={panel,fields:fields.map(id=>{const n=$(id);return {id,value:n.value,checked:n.checked};}),bodyFieldsOpen:!!$('bodyFieldsGroup')?.open,generationOpen:!!$('generationDialog')?.open};
 showLogin(yandexIdEnabled?'Сессия завершилась. Войдите снова.':'Сессия завершилась. Войдите снова. Незавершённый ввод сохранён в этой вкладке.',true);
}
function restoreDraft(){
 const draft=resumeDraft;resumeDraft=null;if(!draft)return;
 for(const f of draft.fields){const n=$(f.id);if(n){n.value=f.value;if(n.type==='checkbox')n.checked=f.checked;}}
 if(draft.panel==='settings'){if($('bodyFieldsGroup'))$('bodyFieldsGroup').open=draft.bodyFieldsOpen;bodyPolicy();}
 if(isConnect&&$('specText')?.value.trim())$('specText').dispatchEvent(new Event('input'));
 if(draft.panel==='spec'&&$('specText')?.value.trim())scheduleUpdate();
 if(draft.panel==='import'&&$('logText')?.value.trim())importChanged();
 if(draft.generationOpen&&project?.active_job_id){panelHidden=false;showGeneration();watchJob(project.active_job_id);}
 showToast('Вход выполнен. Можно продолжить работу.');
}
async function renewOnActivity(){
 if(signingOut||!$('login').hidden||!csrf||sessionRefreshing||Date.now()-lastSessionRefresh<300000)return;
 sessionRefreshing=true;const previous=csrf;lastSessionRefresh=Date.now();
 try{sessionRefreshTask=request('/api/session');const session=await sessionRefreshTask;if(csrf===previous&&$('login').hidden){if(session.csrf!==previous){if(helpPage){csrf='';renderAccount(null);}else expireSession();}else renderAccount(session);}}
 catch(e){if(e.status===401&&csrf===previous&&$('login').hidden){if(helpPage){csrf='';renderAccount(null);}else expireSession();}}
 finally{sessionRefreshing=false;sessionRefreshTask=null;}
}
for(const name of ['pointerdown','keydown','input'])document.addEventListener(name,e=>{if(e.isTrusted)renewOnActivity();},{passive:true});
function showLogin(reason='Введите ключ доступа.',expired=false){
  document.body.classList.remove('session-checking','workspace-boot');hideToast(true);$('toastAnnouncer').textContent='';
  documentTicket++;loadedDocument=null;if(apiId){$('application').dataset.projectLoad='pending';$('application').setAttribute('aria-busy','true');$('documentSkeleton').hidden=true;$('liveDocument').removeAttribute('aria-busy');$('projectName').textContent='';}if($('liveDocument')){$('liveDocument').hidden=true;$('liveDocument').shadowRoot?.replaceChildren();}
  $('application').hidden=true;$('login').hidden=false;renderAccount(null);authShell(false);
  for(const d of document.querySelectorAll('dialog[open]')){folioCancelClose(d);d.close();}
  clearTimeout(pollTimer);clearGenerationSuccess();returnToSettings=false;currentJob=null;csrf='';issuedKey='';keyRevealed=false;renderConnectionKey();
  if($('ingestKey'))$('ingestKey').textContent='';
  contextOpener=null;panelHidden=true;generationRevision++;runDetailRevision++;specRevision++;importRevision++;clearTimeout(updateTimer);clearTimeout(importTimer);
  $('loginReason').textContent=reason;$('authChecking').hidden=true;$('authUnavailable').hidden=true;$('loginForm').hidden=!accessCodeEnabled;$('oauthLogin').hidden=!yandexIdEnabled;
  if(yandexIdEnabled){if(!expired)$('loginReason').textContent='Войдите, чтобы работать с API.';const error=new URLSearchParams(location.search).get('oauth');const notice=$('oauthError');const errors={blocked:'Доступ к аккаунту ограничен.',state:'Не удалось подтвердить вход. Попробуйте ещё раз.',denied:'Вход отменён.',provider:'Яндекс ID не ответил или не подтвердил вход. Повторите попытку.'};notice.textContent=errors[error]||'';notice.hidden=!notice.textContent;if(error)history.replaceState(null,'',location.pathname);}
  $('message').textContent='';$('retryLoad').hidden=true;
  if(expired){$('adminToken').value='';revealKey(false);keyError();authNotice();if(accessCodeEnabled)$('adminToken').focus({preventScroll:true});else $('oauthLogin').querySelector('a').focus({preventScroll:true});}
}
async function enterWorkspace(session){document.body.classList.remove('session-checking','workspace-boot');csrf=session.csrf||'';lastSessionRefresh=Date.now();$('adminToken').value='';revealKey(false);keyError();authNotice();$('login').hidden=true;if(apiId){$('application').dataset.projectLoad='pending';$('application').setAttribute('aria-busy','true');}$('application').hidden=false;authShell(true);document.title=isConnect?'Добавить API | Folio':helpPage?'Справка | Folio':'Мои API | Folio';renderAccount(session);if(!apiId&&!isConnect&&!helpPage)siteHeader.querySelector('.nav-home')?.setAttribute('aria-current','page');message('');if(location.pathname==='/login')history.replaceState(null,'','/');await reload();if($('login').hidden)restoreDraft();}
async function authenticate(){
  $('application').hidden=true;$('login').hidden=false;if(!verifiedShell)authShell(false);if(location.pathname!=='/login')document.body.classList.add('session-checking');$('authChecking').hidden=false;$('authUnavailable').hidden=true;$('loginForm').hidden=true;$('oauthLogin').hidden=true;
  try{const session=await request('/api/session');await enterWorkspace(session);}
  catch(e){if(e.status===401){showLogin();}else{document.body.classList.remove('session-checking','workspace-boot');authShell(false);$('authChecking').hidden=true;$('authUnavailable').hidden=false;$('authUnavailableMessage').textContent=serviceUnavailable?'Вход временно недоступен. Проверяем подключение.':'Не удалось проверить вход. Повторите попытку.';}}
}
$('retryAuth').addEventListener('click',authenticate);
$('adminToken').addEventListener('input',()=>{keyError();authNotice();});
$('showPassword').addEventListener('click',()=>revealKey($('adminToken').type==='password'));
$('loginForm').addEventListener('submit',async e=>{
  e.preventDefault();const n=$('adminToken'),b=$('signIn');if(b.disabled)return;keyError();authNotice();
  if(!n.value.trim()){keyError('Введите ключ доступа.');n.focus();return;}
  b.disabled=true;b.setAttribute('aria-busy','true');$('signInLabel').textContent='Входим...';b.querySelector('.auth-spinner').hidden=false;n.readOnly=true;
  try{const session=await request('/api/session','POST',{token:n.value});if(yandexIdEnabled){location.replace('/');return;}await enterWorkspace(session);}
  catch(err){revealKey(false);if(err.status===403||err.status===401){keyError('Неверный ключ доступа.');n.focus();}else if(err.status===429)authNotice('Слишком много попыток. Повторите через несколько минут.');else authNotice('Не удалось войти. Проверьте соединение.');}
  finally{b.disabled=false;b.removeAttribute('aria-busy');$('signInLabel').textContent='Войти';b.querySelector('.auth-spinner').hidden=true;n.readOnly=false;}
});
async function signOut(allSessions=false){if(signingOut)return;signingOut=true;try{if(sessionRefreshTask)await sessionRefreshTask.catch(()=>{});if(csrf)await request('/api/session','DELETE',allSessions?{all_sessions:true}:undefined);resumeDraft=null;location.href=helpPage?location.pathname:'/login'}catch(e){if(e.status===401){resumeDraft=null;location.href=helpPage?location.pathname:'/login';}else showError(e)}finally{signingOut=false;}}
$('logout')?.addEventListener('click',()=>signOut());$('retryLoad').addEventListener('click',()=>reload());
initHome();initActivity();
