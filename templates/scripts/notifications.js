/* Отображает уведомления интерфейса. */
let toastTimer,toastExit;
function hideToast(immediate=false){
 clearTimeout(toastTimer);clearTimeout(toastExit);const n=$('folioToast');
 if(n.hidden)return;
 if(immediate||matchMedia('(prefers-reduced-motion: reduce)').matches){if(n.matches(':popover-open'))n.hidePopover();n.hidden=true;n.classList.remove('is-leaving');return;}
 n.classList.add('is-leaving');toastExit=setTimeout(()=>{if(n.matches(':popover-open'))n.hidePopover();n.hidden=true;n.classList.remove('is-leaving');},140);
}
function scheduleToast(){clearTimeout(toastTimer);const n=$('folioToast');if(!n.hidden&&n.dataset.kind!=='error'&&!n.matches(':hover,:focus-within'))toastTimer=setTimeout(()=>hideToast(),5000);}
// В мобильных диалогах отдельная строка уведомлений в панели действий не перекрывает содержимое.
// Вне диалога и на настольном экране сохраняется обычное плавающее уведомление.
function positionToast(){
 const n=$('folioToast');n.style.removeProperty('bottom');if(n.hidden)return;
 const dialog=Array.from(document.querySelectorAll('dialog[open]')).at(-1);
 const footer=dialog&&Array.from(dialog.querySelectorAll('.folio-dialog-actions')).find(e=>e.getClientRects().length);
 const embedded=!!footer&&matchMedia('(max-width:740px)').matches;
 if(embedded){
  if(n.matches(':popover-open'))n.hidePopover();n.removeAttribute('popover');n.classList.add('is-dialog-notice');
  if(n.parentElement!==footer)footer.prepend(n);
 }else{
  n.classList.remove('is-dialog-notice');const host=dialog||document.body;
  if(n.parentElement!==host){if(n.matches(':popover-open'))n.hidePopover();host.append(n);}
  if(!n.hasAttribute('popover'))n.setAttribute('popover','manual');
  if(!n.matches(':popover-open'))n.showPopover?.();
 }
}
window.addEventListener('resize',positionToast);
function showToast(text,kind='success'){
 if(!$('login').hidden)return;
 clearTimeout(toastTimer);clearTimeout(toastExit);const n=$('folioToast');n.classList.remove('is-leaving');n.dataset.kind=kind;$('toastText').textContent=text;n.hidden=false;positionToast();
 $('toastAnnouncer').textContent=text;scheduleToast();
}
document.addEventListener('close',()=>{const n=$('folioToast');if(!n.hidden){positionToast();scheduleToast();}else if(!n.closest('dialog[open]')){document.body.append(n);n.classList.remove('is-dialog-notice');n.setAttribute('popover','manual');}},true);
$('dismissToast').addEventListener('click',()=>hideToast());
$('folioToast').addEventListener('mouseenter',()=>clearTimeout(toastTimer));
$('folioToast').addEventListener('mouseleave',scheduleToast);
$('folioToast').addEventListener('focusin',()=>clearTimeout(toastTimer));
$('folioToast').addEventListener('focusout',()=>setTimeout(scheduleToast,0));
