/* Объявляет общие переменные и функции клиентской части. */
const $=id=>document.getElementById(id),el=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n};
let issuedKey='',keyRevealed=false,proxyKeyBusy=false;
let resumeDraft=null,lastSessionRefresh=0,sessionRefreshing=false,sessionRefreshTask=null,signingOut=false;
let csrf='',projects=[],project=null,logs=[],runs=[],currentJob=null,pollTimer=null,settingsLoaded=false,specLoaded=false,specPreview=null,importChecked=false;
const STATES={queued:'В очереди',running:'Выполняется',paused_budget:'Приостановлена',paused_error:'Требуется проверка',canceled:'Отменена',failed:'Ошибка',done:'Завершено',ready:'Готово',never:'Не запускалась'};
const DOC_STATES={missing:'Не создана',stale:'Требует обновления',current:'Актуальна'};
const date=value=>value?new Date(value).toLocaleString('ru-RU',{hour12:false}):'Нет данных';
const link=(text,url)=>{const n=el('a',text);n.href=url;return n};
const action=(text,fn)=>{const n=el('button',text);n.type='button';n.addEventListener('click',()=>Promise.resolve().then(fn).catch(showError));return n};
const box=(text,url,label)=>{const n=el('div');n.className='empty';n.append(el('p',text));if(url)n.append(link(label,url));return n};
function visibleScroll(node){requestAnimationFrame(()=>{node.scrollIntoView({block:'start',behavior:'auto'});node.focus({preventScroll:true});});}
