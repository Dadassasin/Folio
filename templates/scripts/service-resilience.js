/* Проверяет доступность серверной части и восстанавливает работу интерфейса. */
// Один опросчик для известных сбоев БД или сети; в нормальном режиме индикаторы не показываются.
let serviceUnavailable=false,serviceTimer=null,serviceDelay=8000,serviceChecking=false,serviceKind='database';
function scheduleServiceCheck(){clearTimeout(serviceTimer);serviceTimer=setTimeout(checkService,serviceDelay+Math.floor(Math.random()*1000));}
function markServiceUnavailable(kind){
 serviceKind=kind;
 const wasDown=serviceUnavailable;serviceUnavailable=true;document.body.dataset.serviceUnavailable=kind;
 $('serviceNoticeTitle').textContent=kind==='network'?'Соединение потеряно':'Сервис временно недоступен';
 $('serviceNoticeText').textContent=kind==='network'?'Проверьте интернет. Восстанавливаем подключение.':'Некоторые функции ограничены. Проверяем подключение.';
 $('serviceNotice').hidden=false;
 if(!wasDown){serviceDelay=8000;scheduleServiceCheck();}
 if(kind==='database')document.querySelectorAll('.home-create').forEach(n=>n.setAttribute('aria-disabled','true'));
}
async function checkService(){
 if(serviceChecking||!serviceUnavailable)return;
 serviceChecking=true;clearTimeout(serviceTimer);$('serviceRetry').disabled=true;
 try{
  const r=await fetch('/api/status',{credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(6000)});
  if(!r.ok)throw Error('unavailable');const state=await r.json();if(state.database!=='available')throw Error('unavailable');
  // Повторно проверяем доступ после сбоя; операции записи автоматически не повторяются.
  const wasAuthenticating=!$('authUnavailable').hidden;
  if(!helpPage&&$('login').hidden){
   const session=await fetch('/api/session',{credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(6000)});
   if(session.status===401){expireSession();}
   else if(!session.ok)throw Error('unavailable');
   else{const current=await session.json();if(current.csrf!==csrf){expireSession();}else renderAccount(current);}
  }
  serviceUnavailable=false;delete document.body.dataset.serviceUnavailable;document.querySelectorAll('.home-create[aria-disabled=true]').forEach(n=>n.removeAttribute('aria-disabled'));$('serviceNotice').hidden=true;serviceDelay=8000;
  if(wasAuthenticating&&!helpPage)await authenticate();
  else if(helpPage){try{const session=await request('/api/session');csrf=session.csrf||'';renderAccount(csrf?session:null);}catch{renderAccount(null);}}
  else if($('login').hidden&&!$('retryLoad').hidden)await reload();
  if(!serviceUnavailable&&$('login').hidden)showToast('Соединение восстановлено','success');
 }catch{serviceDelay=Math.min(60000,Math.round(serviceDelay*1.6));}
 finally{serviceChecking=false;$('serviceRetry').disabled=false;if(serviceUnavailable)scheduleServiceCheck();}
}
$('serviceRetry').addEventListener('click',checkService);
window.addEventListener('offline',()=>markServiceUnavailable('network'));
window.addEventListener('online',()=>{if(serviceUnavailable)checkService();});
// Кнопки сохраняют обычную машину состояний; записи блокируются в request().
// Не сохраняем сессии, данные проектов и ключи в постоянном хранилище браузера.

document.addEventListener('click',event=>{if(serviceUnavailable&&event.target.closest('.home-create')){event.preventDefault();showToast('Создание API временно недоступно','info');}},true);
