/* Загружает и отображает готовую документацию или предварительный просмотр. */
async function loadLiveDocument(){
 const p=project;if(!p)return;const holder=$('liveDocument'),fallback=$('documentFallback');
 const preview=!p.published, key=preview?JSON.stringify(['preview',p.active_spec_id,p.log_count,p.base_url,p.name,p.capture_bodies,p.body_fields]):p.latest_run_id;
 if(loadedDocument===key&&!holder.hidden)return;const ticket=++documentTicket;const skeleton=$('documentSkeleton');fallback.hidden=true;holder.hidden=true;skeleton.hidden=false;holder.setAttribute('aria-busy','true');
 try{const res=await readResource(preview?'/api/projects/'+apiId+'/document-preview':'/projects/'+apiId+'/docs');if(res.status===401&&ticket===documentTicket&&$('login').hidden)expireSession();if(!res.ok)throw Error('Документ не загружен');const parsed=new DOMParser().parseFromString(await res.text(),'text/html');if(ticket!==documentTicket)return;
 const article=parsed.querySelector('main.article'),nav=parsed.querySelector('#sidebar');if(!article||!nav)throw Error('Не удалось открыть этот формат документа');
 const shadow=holder.shadowRoot||holder.attachShadow({mode:'open'});shadow.replaceChildren();
 for(const source of parsed.head.querySelectorAll('style')){const style=el('style',source.textContent.replace(/:root\b/g,':host'));shadow.append(style);}
 // Применяем текущие параметры стилей даже к ранее созданному HTML. Его JS не выполняется.
 const currentStyle=el('style',document.getElementById('folioDocStyle').textContent);shadow.append(currentStyle);const codeStyle=el('style',document.getElementById('folioCodeStyle').textContent);shadow.append(codeStyle);
 const hostStyle=el('style',':host{display:block;min-width:0;--header-height:64px}.folio-doc .article .ep-columns{min-width:0}');shadow.append(hostStyle);
 const sanitize=node=>{node.querySelectorAll('script,iframe,object,embed,form,link,meta').forEach(n=>n.remove());for(const n of [node,...node.querySelectorAll('*')])for(const attr of [...n.attributes])if(attr.name.startsWith('on')||(['href','src'].includes(attr.name)&&/^\s*(javascript|data):/i.test(attr.value)))n.removeAttribute(attr.name);};sanitize(article);sanitize(nav);
 // Совместимость с ранее созданными документами без изменения сохранённых артефактов.
 const oldAddress=article.querySelector('.doc-info > span > code');if(oldAddress){const address=el('div');address.className='doc-address';address.append(el('span','Адрес API'));const value=el('div');value.className='doc-address-value';const button=el('button','Копировать');button.type='button';button.className='doc-address-copy';value.append(el('code',oldAddress.textContent),button);address.append(value);oldAddress.parentElement.replaceWith(address);}article.querySelector('.first-call')?.remove();article.querySelector('.doc-info a[href$="/openapi"]')?.remove();for(const a of nav.querySelectorAll('a[href="#overview"]'))a.remove();
 nav.querySelector('.nav-group-label:first-child')?.remove();nav.querySelector('.nav-subtitle')?.remove();if(!nav.querySelector('.nav-title')){const h=el('h2','Содержание');h.className='nav-title';nav.prepend(h);}const allMethods=nav.querySelector('a[href="#methods"]');if(allMethods)allMethods.textContent='Все методы';
 const search=nav.querySelector('#filterEndpoints');if(search)search.placeholder='Поиск по API';const status=nav.querySelector('#searchStatus');if(status){status.className='doc-index-status';status.hidden=true;}
 // Исторические артефакты могли быть созданы до разделения документации и аналитики.
 article.querySelector('#analytics')?.remove();article.querySelector('.meta-line')?.remove();nav.querySelectorAll('a[href="#analytics"]').forEach(a=>a.remove());
 for(const heading of article.querySelectorAll('section > h2')){if(heading.textContent.trim()==='Соответствие OpenAPI'&&heading.parentElement.querySelector('.table-scroll[aria-label="Результаты проверки OpenAPI"]'))heading.parentElement.remove();}
 article.querySelectorAll('.doc-coverage-note').forEach(n=>n.remove());

 const layout=el('div');layout.className='embedded-layout folio-doc';const menu=el('button','Содержание документации');menu.type='button';menu.className='doc-menu-button';menu.setAttribute('aria-controls','sidebar');menu.setAttribute('aria-expanded','false');const plus=el('span','+');plus.setAttribute('aria-hidden','true');menu.append(plus);
 layout.append(menu,document.importNode(nav,true),document.importNode(article,true));shadow.append(layout);folioDocument(layout);
 holder.hidden=false;loadedDocument=key;
 }catch(e){if(ticket!==documentTicket)return;holder.hidden=true;fallback.hidden=false;$('readiness').hidden=false;$('readiness').append(el('p',preview?'Предпросмотр недоступен. Показан краткий список методов.':'Документ не загрузился. Обновите страницу или скачайте HTML.'));}finally{if(ticket===documentTicket){skeleton.hidden=true;holder.removeAttribute('aria-busy');}}
}
